"""Live DCS telemetry and per-flight IMAC controls for a single launch."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic, time
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from dcs.forcedoptions import ForcedOptions
from pydantic import BaseModel, Field, FiniteFloat, ValidationError

from game.dcscamera import CameraSubject
from game.dcsfiles import replace_file
from game.polldebriefingfilethread import _candidate_state_dirs, _newest_existing

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dcs import Mission
    from dcs.unit import Unit

    from game.missiongenerator.aircraft.flightdata import FlightData
    from game.unitmap import UnitMap

Views = ForcedOptions.Views
STALE_AFTER_SECONDS = 8


@dataclass(frozen=True)
class MapWaypoint:
    x: float
    z: float
    name: str


@dataclass(frozen=True)
class MonitoredFlight:
    name: str
    blue: bool
    subject: CameraSubject = CameraSubject.AIRCRAFT
    aircraft: str = ""
    mission: str = ""
    target: str = ""
    group: str = ""
    package_id: int | None = None
    route: tuple[MapWaypoint, ...] = ()

    @property
    def label(self) -> str:
        if self.subject is CameraSubject.GROUND and self.group:
            return f"{self.group} · {self.name}"
        return " · ".join(filter(None, (self.name, self.mission, self.target)))


class FlightPosition(BaseModel):
    x: FiniteFloat
    y: FiniteFloat
    z: FiniteFloat


class Munition(BaseModel):
    id: int
    group: str
    kind: str
    name: str
    position: FlightPosition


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
    imac_control: str | None = None
    contact: str | None = None


class ImacReceipt(BaseModel):
    token: str
    applied: bool


class FlightSnapshot(BaseModel):
    mission_id: str
    model_time: FiniteFloat
    flights: list[FlightTelemetry]
    munitions: list[Munition] = Field(default_factory=list)
    control_stamp: int | None = None
    control_ack: ImacReceipt | None = None

    @property
    def control_available(self) -> bool:
        return (
            self.control_stamp is not None
            and 0 <= time() - self.control_stamp < STALE_AFTER_SECONDS
        )


class LiveFlightSession:
    def __init__(self) -> None:
        self.id = uuid4().hex
        self.paths = [
            directory / f"escalation-flights-{self.id}.json"
            for directory in _candidate_state_dirs()
        ]
        self.flights: dict[str, MonitoredFlight] = {}
        self.member_keys: dict[str, dict[str, str]] = {}
        self.surface: dict[str, MonitoredFlight] = {}
        self.contacts: dict[str, int] = {}
        self.can_show_enemies = True
        self.scenery: dict[str, tuple[float, float]] = {}
        self.snapshot: FlightSnapshot | None = None
        self.last_received: float | None = None
        self._last_file: tuple[Path, float] | None = None
        self._control_path: Path | None = None

    def request_imac(self, group: str, action: Literal["pause", "resume"]) -> str:
        """Send an explicit state change using the timestamp of the last DCS sample."""
        snapshot = self.snapshot
        entry = self.flights.get(group)
        if (
            self._control_path is None
            or snapshot is None
            or not snapshot.control_available
        ):
            raise ValueError("Waiting for fresh DCS telemetry.")
        expected = {"pause": "automatic", "resume": "manual"}[action]
        if (
            not entry
            or not entry.blue
            or not any(
                sample.group == group
                and sample.position is not None
                and sample.imac_control == expected
                for sample in snapshot.flights
            )
        ):
            raise ValueError("IMAC control is unavailable for this flight.")
        token = uuid4().hex
        data = {
            "mission_id": self.id,
            "token": token,
            "stamp": snapshot.control_stamp,
            "group": group,
            "action": action,
        }
        replace_file(self._control_path, json.dumps(data).encode("utf-8"))
        return token

    @property
    def entries(self) -> dict[str, MonitoredFlight]:
        entries = self.flights | self.surface
        for group, members in self.member_keys.items():
            if group not in self.flights:
                # Surface entries already have individual unit names.
                continue
            flight = self.flights[group]
            for number, key in enumerate(members.values(), 1):
                entries[key] = replace(flight, name=f"{flight.name}-{number}")
        return entries

    def map_samples(self, snapshot: FlightSnapshot) -> dict[str, FlightTelemetry]:
        samples = {}
        for sample in snapshot.flights:
            members = self.member_keys.get(sample.group)
            if members and sample.unit_name:
                # DCS renumbers the surviving array when a member disappears.
                key = members.get(sample.unit_name)
                if key is not None:
                    samples[key] = sample
            else:
                samples[sample.group] = sample
        return samples

    def _index_members(self, group: str, units: Sequence[Unit]) -> dict[str, str]:
        # Keep the first slot on the group key for single-unit samples.
        keys = {
            str(unit.name): group if i == 1 else f"{group}\x1f{i}"
            for i, unit in enumerate(units, 1)
        }
        if len(keys) > 1:
            self.member_keys[group] = keys
        return keys

    def _clear_surface(self) -> None:
        for group in self.surface:
            self.member_keys.pop(group, None)
        self.surface.clear()
        self.contacts.clear()
        self.scenery.clear()

    def register(
        self,
        flights: list[FlightData],
        visibility: Views,
        mission: Mission | None = None,
    ) -> None:
        self.can_show_enemies = visibility is Views.All
        self._clear_surface()
        self.member_keys.clear()
        # Under fog of war, no enemy positions are exported. The two stricter
        # modes cannot identify which client aircraft the desktop user is flying.
        if visibility not in (Views.All, Views.Allies, Views.OnlyAllies):
            self.flights.clear()
            return
        self.flights = {
            flight.group_name: MonitoredFlight(
                flight.custom_name or flight.callsign,
                flight.friendly.is_blue,
                aircraft=flight.aircraft_type.dcs_id,
                mission=flight.flight_type.value,
                target=flight.package.target.name,
                group=flight.group_name,
                # Packages can share a target. Identity only matters within this launch.
                package_id=id(flight.package),
            )
            for flight in flights
            if flight.group_name
            and (visibility is Views.All or flight.friendly.is_blue)
        }
        if mission is None:
            return
        # Record exactly the route sent to DCS, including air starts and any
        # points omitted for AI. Keep the plan out of the repeating telemetry.
        for coalition in mission.coalition.values():
            for country in coalition.countries.values():
                for group in country.plane_group + country.helicopter_group:
                    name = str(group.name)
                    if name not in self.flights:
                        continue
                    route = tuple(
                        MapWaypoint(p.position.x, p.position.y, str(p.name or ""))
                        for p in group.points
                    )
                    self.flights[name] = replace(self.flights[name], route=route)
                    self._index_members(name, group.units)

    def _register_vehicles(
        self, name: str, blue: bool, units: Sequence[Unit], unit_map: UnitMap | None
    ) -> None:
        keys = self._index_members(name, units)
        for i, unit in enumerate(units, 1):
            unit_name = str(unit.name)
            # Campaign sites already name each component by ID and model.
            label = (
                unit_name
                if unit_map is not None and unit_name in unit_map.theater_objects
                else f"{unit.type} #{i}"
            )
            self.surface[keys[unit_name]] = MonitoredFlight(
                label, blue, CameraSubject.GROUND, group=name
            )

    def register_surface(
        self,
        mission: Mission,
        visibility: Views,
        unit_map: UnitMap | None,
        realistic_cas: dict[str, Any] | None = None,
    ) -> None:
        self.can_show_enemies = visibility is Views.All
        self._clear_surface()
        if visibility not in (Views.All, Views.Allies, Views.OnlyAllies):
            return
        managed: set[str] = set()
        f10_contacts: set[str] = set()
        if realistic_cas:
            # Use Realistic CAS ownership, including optional armor groups
            # and the exemption for known SAM sites.
            managed = {row["name"] for row in realistic_cas["registry"]["groups"]}
            f10_contacts = {row["name"] for row in realistic_cas["frontlineMapGroups"]}
        sides = ("blue", "red") if visibility is Views.All else ("blue",)
        for side in sides:
            blue = side == "blue"
            for country in mission.coalition[side].countries.values():
                for subject, groups in (
                    (CameraSubject.GROUND, country.vehicle_group),
                    (CameraSubject.SHIP, country.ship_group),
                ):
                    for group in groups:
                        if not group.units:
                            continue
                        name = str(group.name)
                        if (
                            not blue
                            and subject is CameraSubject.GROUND
                            and name in managed
                        ):
                            # F10 hides native icons in favor of contact reports.
                            # Preserve hidden flags belonging to other features.
                            if not group.hidden or name in f10_contacts:
                                self.contacts[name] = group.id
                                self.surface[name] = MonitoredFlight(
                                    f"Contact {group.id}", False, subject
                                )
                            continue
                        if group.hidden:
                            continue
                        if subject is CameraSubject.GROUND:
                            self._register_vehicles(name, blue, group.units, unit_map)
                            continue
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

    def munition_source(self, group: str) -> MonitoredFlight | None:
        if group in self.flights:
            return self.flights[group]
        source = self.surface.get(group)
        if (
            source is None
            or source.subject not in (CameraSubject.GROUND, CameraSubject.SHIP)
            or group in self.contacts
            or (source.group and source.group != group)
        ):
            return None
        return source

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
            if (flight.group in self.flights or flight.group in self.surface)
            and (flight.group not in self.contacts or flight.contact is not None)
        ]
        snapshot.munitions = [
            item
            for item in snapshot.munitions
            if self.munition_source(item.group) is not None
        ]
        self._control_path = newest[0].with_suffix(".imac.json")
        self.snapshot = snapshot
        self.last_received = monotonic()
        return snapshot
