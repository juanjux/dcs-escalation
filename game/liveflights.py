"""Read current DCS positions for the flights generated for a single launch."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING
from uuid import uuid4

from dcs.forcedoptions import ForcedOptions
from pydantic import BaseModel, FiniteFloat, ValidationError

from game.polldebriefingfilethread import _candidate_state_dirs, _newest_existing

if TYPE_CHECKING:
    from game.missiongenerator.aircraft.flightdata import FlightData

Views = ForcedOptions.Views


@dataclass(frozen=True)
class MonitoredFlight:
    label: str
    blue: bool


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
        self.snapshot: FlightSnapshot | None = None
        self.last_received: float | None = None
        self._last_file: tuple[Path, float] | None = None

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
            flight for flight in snapshot.flights if flight.group in self.flights
        ]
        self.snapshot = snapshot
        self.last_received = monotonic()
        return snapshot
