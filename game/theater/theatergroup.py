from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, TYPE_CHECKING, Type

from dcs import Point
from dcs.triggers import TriggerZone
from dcs.unittype import ShipType, StaticType, UnitType as DcsUnitType, VehicleType

from game.data.radar_db import LAUNCHER_TRACKER_PAIRS, TELARS, TRACK_RADARS
from game.data.units import ANTI_AIR_UNIT_CLASSES
from game.dcs.groundunittype import GroundUnitType
from game.dcs.shipunittype import ShipUnitType
from game.dcs.unittype import UnitType
from game.point_with_heading import PointWithHeading
from game.theater.iadsnetwork.iadsrole import IadsRole
from game.utils import Heading, Distance, meters

if TYPE_CHECKING:
    from game.layout.layout import LayoutUnit
    from game.sim import GameUpdateEvents
    from game.theater.theatergroundobject import TheaterGroundObject

FIXED_POS_ARG = "--fix-pos"
FIXED_HDG_ARG = "--fix-hdg"


@dataclass
class TheaterUnit:
    """Representation of a single Unit in the Game"""

    # Every Unit has a unique ID generated from the game
    id: int
    # The name of the Unit. Not required to be unique
    name: str
    # DCS UniType of the unit
    type: Type[DcsUnitType]
    # Position and orientation of the Unit
    position: PointWithHeading
    # The parent ground object
    ground_object: TheaterGroundObject
    # Should the unit's position remain fixed?
    fixed_pos: bool = False
    # Should the unit's heading remain fixed?
    fixed_hdg: bool = False
    # State of the unit, dead or alive
    alive: bool = True
    # Turns remaining until the unit is repaired and revived.
    repair_turns_remaining: Optional[int] = None
    # Fraction of original health; older saves inherit full health.
    health: float = 1.0
    # Loaded at mission start; the piece shares its tractor's campaign loss.
    transported_by_id: int | None = None
    # Base stock may distinguish variants sharing the same native DCS model.
    ground_unit_variant: str | None = None
    # Actual payment for cancellable repair work; None on legacy saves.
    repair_cost_paid: float | None = None

    @property
    def health_fraction(self) -> float:
        return max(0.0, min(1.0, self.health)) if self.alive else 0.0

    @property
    def persistent_damage_eligible(self) -> bool:
        from game.theater.theatergroundobject import BuildingGroundObject

        return self.is_ship or (
            isinstance(self.ground_object, BuildingGroundObject) and self.is_static
        )

    @staticmethod
    def from_template(
        id: int,
        dcs_type: Type[DcsUnitType],
        t: LayoutUnit,
        go: TheaterGroundObject,
        fixed_pos: bool,
        fixed_hdg: bool,
    ) -> TheaterUnit:
        return TheaterUnit(
            id,
            t.name,
            dcs_type,
            PointWithHeading.from_point(t.position, Heading.from_degrees(t.heading)),
            go,
            fixed_pos or FIXED_POS_ARG in t.name,
            fixed_hdg or FIXED_HDG_ARG in t.name,
        )

    @property
    def unit_type(self) -> Optional[UnitType[Any]]:
        if issubclass(self.type, VehicleType):
            if self.ground_unit_variant is not None:
                return GroundUnitType.named(self.ground_unit_variant)
            return next(GroundUnitType.for_dcs_type(self.type))
        elif issubclass(self.type, ShipType):
            return next(ShipUnitType.for_dcs_type(self.type))
        # None for not available StaticTypes
        return None

    def kill(self, events: GameUpdateEvents) -> None:
        deck = (
            self.ground_object.control_point
            if self.ground_object.is_naval_control_point
            else None
        )
        afloat = deck is not None and not deck.sunk
        self.alive = False
        self.health = 1.0
        self.ground_object.invalidate_threat_poly()
        events.update_tgo(self.ground_object)
        if self.ground_object.is_iads:
            iads = self.ground_object.control_point.coalition.game.theater.iads_network
            iads.update_tgo(self.ground_object, events)
        if deck is not None and afloat and deck.sunk:
            # This death took the flight deck down; the escorts dying after it do not.
            deck.sink(events)

    def revive(self, events: GameUpdateEvents) -> None:
        self.alive = True
        self.health = 1.0
        self.repair_cost_paid = None
        self.ground_object.threat_poly()
        events.update_tgo(self.ground_object)
        if self.ground_object.is_iads:
            iads = self.ground_object.control_point.coalition.game.theater.iads_network
            iads.update_tgo(self.ground_object, events)

    @property
    def unit_name(self) -> str:
        return f"{str(self.id).zfill(4)} | {self.name}"

    @property
    def status_suffix(self) -> str:
        if self.alive:
            return ""
        if self.repair_turns_remaining is not None:
            return " [REPAIRING]"
        return " [DEAD]"

    @property
    def display_name(self) -> str:
        # Statics have no unit_type, and their name carries the objective it belongs to
        # ("Command Zaragoza-1"), which beats repeating the DCS type. Older saves named
        # them after the type anyway, so they render exactly as before.
        unit_label = self.unit_type or self.name or self.type.name
        return f"{str(self.id).zfill(4)} | {unit_label}{self.status_suffix}"

    @property
    def short_name(self) -> str:
        label = self.type.id if self.unit_type is not None else self.name
        return f"<b>{label[0:18]}</b> {self.status_suffix}"

    @property
    def is_static(self) -> bool:
        return issubclass(self.type, StaticType) or isinstance(self, SceneryUnit)

    @property
    def is_vehicle(self) -> bool:
        return issubclass(self.type, VehicleType)

    @property
    def is_ship(self) -> bool:
        return issubclass(self.type, ShipType)

    @property
    def is_anti_air(self) -> bool:
        return (
            self.unit_type is not None
            and self.unit_type.unit_class in ANTI_AIR_UNIT_CLASSES
        )

    @property
    def icon(self) -> str:
        return self.type.id

    @property
    def repairable(self) -> bool:
        if getattr(self.ground_object, "in_transit", False):
            return False
        # Only ground objects with a priced UnitType are repairable. Ships/naval are
        # not part of the repair economy (losses are permanent, and their price is 0),
        # so exclude them — otherwise a dead cruiser wrongly showed a "Repair [0M]".
        return self.unit_type is not None and not issubclass(self.type, ShipType)

    @property
    def detection_range(self) -> Distance:
        from game.theater.theatergroundobject import IadsGroundObject

        if isinstance(self.ground_object, IadsGroundObject) and getattr(
            self.ground_object, "in_transit", False
        ):
            return meters(0)
        if self.transported_by_id is not None:
            return meters(0)
        unit_range = getattr(self.type, "detection_range", None)
        return meters(unit_range if unit_range is not None and self.alive else 0)

    @property
    def threat_range(self) -> Distance:
        from game.theater.theatergroundobject import IadsGroundObject

        if isinstance(self.ground_object, IadsGroundObject) and getattr(
            self.ground_object, "in_transit", False
        ):
            return meters(0)
        if self.transported_by_id is not None:
            return meters(0)
        unit_range = getattr(self.type, "threat_range", None)
        return meters(unit_range if unit_range is not None and self.alive else 0)

    def rotate_heading_clockwise(self, rotation: Heading) -> None:
        if self.fixed_hdg:
            return
        self.position.heading += rotation

    def rotate_position_clockwise(self, position: Point, rotation: Heading) -> None:
        if self.fixed_pos:
            return
        self.position.rotate(position, rotation)


class SceneryUnit(TheaterUnit):
    """Special TheaterUnit for handling scenery ground objects"""

    # Scenery Objects are identified by a special trigger zone
    zone: TriggerZone

    @property
    def display_name(self) -> str:
        return f"{str(self.id).zfill(4)} | {self.name}{self.status_suffix}"

    @property
    def short_name(self) -> str:
        return f"<b>{self.name[0:18]}</b> {self.status_suffix}"

    @property
    def icon(self) -> str:
        return "missing"

    @property
    def repairable(self) -> bool:
        return False


@dataclass
class TheaterGroup:
    """Logical group for multiple TheaterUnits at a specific position"""

    # Every Theater Group has a unique ID generated from the game
    id: int  # Unique ID
    # The name of the Group. Not required to be unique
    name: str
    # Position and orientation of the Group
    position: PointWithHeading
    # All TheaterUnits within the group
    units: list[TheaterUnit]
    # The parent ground object
    ground_object: TheaterGroundObject

    @staticmethod
    def from_template(
        id: int,
        name: str,
        units: list[TheaterUnit],
        go: TheaterGroundObject,
    ) -> TheaterGroup:
        return TheaterGroup(
            id,
            name,
            PointWithHeading.from_point(go.position, go.heading),
            units,
            go,
        )

    @property
    def group_name(self) -> str:
        return f"{str(self.id).zfill(4)} | {self.name}"

    @property
    def unit_count(self) -> int:
        return len(self.units)

    @property
    def alive_units(self) -> int:
        return sum(unit.alive for unit in self.units)

    def max_detection_range(self) -> Distance:
        """Calculate the maximum detection range of the TheaterGroup"""
        ranges = (u.detection_range for u in self.units if u.is_anti_air)
        return max(ranges, default=meters(0))

    def max_threat_range(
        self, radar_only: bool = False, *, include_relocating: bool = False
    ) -> Distance:
        """Calculate the maximum threat range of the TheaterGroup.
        This also checks for Launcher and Tracker Pairs and if they are functioning or not. Allows to also use only radar emitting units for the calculation with the parameter.

        include_relocating is for nominal map coverage only. Planning and mission
        generation must retain the default operational ranges during transit.
        """
        max_non_radar = meters(0)
        max_telar_range = meters(0)
        max_tel_range = meters(0)
        live_trs = set()
        launchers: dict[Type[VehicleType], Distance] = {}
        for unit in self.units:
            if not unit.alive or not unit.is_anti_air:
                continue
            threat_range = (
                meters(getattr(unit.type, "threat_range", 0) or 0)
                if include_relocating
                else unit.threat_range
            )
            if unit.type in TRACK_RADARS:
                live_trs.add(unit.type)
            elif unit.type in TELARS:
                max_telar_range = max(max_telar_range, threat_range)
            elif (
                issubclass(unit.type, VehicleType)
                and unit.type in LAUNCHER_TRACKER_PAIRS
            ):
                launchers[unit.type] = threat_range
            else:
                max_non_radar = max(max_non_radar, threat_range)
        for launcher, threat_range in launchers.items():
            for tr in LAUNCHER_TRACKER_PAIRS[launcher]:
                if tr in live_trs:
                    max_tel_range = max(max_tel_range, threat_range)
        if radar_only:
            return max(max_tel_range, max_telar_range)
        return max(max_tel_range, max_telar_range, max_non_radar)


class IadsGroundGroup(TheaterGroup):
    # IADS GroundObject Groups have a specific Role for the system
    iads_role: IadsRole = IadsRole.NO_BEHAVIOR

    @staticmethod
    def from_group(group: TheaterGroup) -> IadsGroundGroup:
        return IadsGroundGroup(
            group.id,
            group.name,
            group.position,
            group.units,
            group.ground_object,
        )


def excluded_from_ewr(group: IadsGroundGroup) -> bool:
    """Honor catalog exclusions even when a group came from an older save."""
    return group.iads_role is IadsRole.EWR and any(
        isinstance(unit_type := getattr(unit, "unit_type", None), GroundUnitType)
        and not unit_type.allow_ewr_role
        for unit in getattr(group, "units", ())
    )


def participates_in_iads(group: IadsGroundGroup) -> bool:
    return group.iads_role.participate and not excluded_from_ewr(group)
