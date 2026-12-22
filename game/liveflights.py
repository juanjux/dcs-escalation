"""Read current DCS positions for the flights generated for a single launch."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING
from uuid import uuid4

from dcs.forcedoptions import ForcedOptions
from pydantic import BaseModel, FiniteFloat, ValidationError

from game.dcscamera import CameraSubject
from game.polldebriefingfilethread import _candidate_state_dirs, _newest_existing

if TYPE_CHECKING:
    from dcs import Mission

    from game.missiongenerator.aircraft.flightdata import FlightData
    from game.unitmap import UnitMap

Views = ForcedOptions.Views


@dataclass(frozen=True)
class MonitoredFlight:
    label: str
    blue: bool
    subject: CameraSubject = CameraSubject.AIRCRAFT


class FlightPosition(BaseModel):
    x: FiniteFloat
    y: FiniteFloat
    z: FiniteFloat


class ImacOrder(BaseModel):
    kind: str
    reason: str
    time: FiniteFloat


class FlightTelemetry(BaseModel):
    group: str
    position: FlightPosition | None = None
    unit_name: str | None = None
    unit_id: int | None = None
    order: ImacOrder | None = None


class FlightSnapshot(BaseModel):
    mission_id: str
    model_time: FiniteFloat
    flights: list[FlightTelemetry]


class LiveFlightSession:
    def __init__(self) -> None:
        self.id = uuid4().hex
        self.paths = [
            directory / f"escalation-flights-{self.id}.json"
            for directory in _candidate_state_dirs()
        ]
        self.flights: dict[str, MonitoredFlight] = {}
        self.surface: dict[str, MonitoredFlight] = {}
        self.scenery: dict[str, tuple[float, float]] = {}
        self.snapshot: FlightSnapshot | None = None
        self.last_received: float | None = None
        self._last_file: tuple[Path, float] | None = None

    @property
    def entries(self) -> dict[str, MonitoredFlight]:
        return self.flights | self.surface

    def register(self, flights: list[FlightData], visibility: Views) -> None:
        # Under fog of war, no enemy positions are exported. The two stricter
        # modes cannot identify which client aircraft the desktop user is flying.
        if visibility not in (Views.All, Views.Allies, Views.OnlyAllies):
            self.flights.clear()
            return
        self.flights = {
            flight.group_name: MonitoredFlight(
                f"{flight.custom_name or flight.callsign} · {flight.flight_type.value}"
                f" · {flight.package.target.name}",
                flight.friendly.is_blue,
            )
            for flight in flights
            if flight.group_name
            and (visibility is Views.All or flight.friendly.is_blue)
        }

    def register_surface(
        self, mission: Mission, visibility: Views, unit_map: UnitMap | None
    ) -> None:
        self.surface.clear()
        self.scenery.clear()
        if visibility not in (Views.All, Views.Allies, Views.OnlyAllies):
            return
        sides = ("blue", "red") if visibility is Views.All else ("blue",)
        for side in sides:
            blue = side == "blue"
            for country in mission.coalition[side].countries.values():
                for subject, groups in (
                    (CameraSubject.GROUND, country.vehicle_group),
                    (CameraSubject.SHIP, country.ship_group),
                ):
                    for group in groups:
                        if group.hidden or not group.units:
                            continue
                        name = str(group.name)
                        self.surface[name] = MonitoredFlight(name, blue, subject)
                for static_group in country.static_group:
                    if static_group.hidden or static_group.dead:
                        continue
                    for static in static_group.units:
                        name = str(static.name)
                        self.surface[name] = MonitoredFlight(
                            name, blue, CameraSubject.BUILDING
                        )
        if unit_map is None:
            return
        for name, mapping in unit_map.scenery_objects.items():
            unit = mapping.ground_unit
            owner = unit.ground_object.control_point.captured
            if owner.is_neutral or (not owner.is_blue and visibility is not Views.All):
                continue
            self.scenery[name] = (unit.position.x, unit.position.y)
            self.surface[name] = MonitoredFlight(
                f"{unit.ground_object.name} · {unit.name}",
                owner.is_blue,
                CameraSubject.BUILDING,
            )

    def poll(self) -> FlightSnapshot | None:
        newest = _newest_existing(self.paths)
        if newest is None or newest == self._last_file:
            return None
        try:
            snapshot = FlightSnapshot.model_validate_json(newest[0].read_bytes())
        except (OSError, ValidationError):
            # DCS may still be writing this snapshot. Keep the last complete one
            # and retry even if its file timestamp has not changed.
            return None
        self._last_file = newest
        if snapshot.mission_id != self.id:
            return None
        snapshot.flights = [
            flight
            for flight in snapshot.flights
            if flight.group in self.flights or flight.group in self.surface
        ]
        self.snapshot = snapshot
        self.last_received = monotonic()
        return snapshot
