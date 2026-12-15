"""Shared, non-mutating validation of armor and SAM movement requests."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, TYPE_CHECKING
from uuid import UUID

from game.dcs.groundunittype import GroundUnitType
from game.groundmovement.journey import GroundJourney, GroundRoute
from game.groundmovement.mobility import MobilityMode, movement_mobility
from game.groundmovement.orders import (
    DestinationKind,
    GroundPosition,
    MovementDestination,
    TransportManifest,
    plan_transport,
)
from game.groundmovement.routing import CampaignGroundRouter
from game.groundmovement.samdefense import transit_defense_warning
from game.groundmovement.settings import distance_per_turn, enabled
from game.groundmovement.territory import require_friendly_position
from game.theater.player import Player
from game.theater.theatergroundobject import VehicleGroupGroundObject, IadsGroundObject

MovementGroup = VehicleGroupGroundObject | IadsGroundObject

if TYPE_CHECKING:
    from game import Game


@dataclass(frozen=True)
class ArmorMovementUnit:
    id: int
    name: str
    unit_type: str
    mobility: str
    can_tow: bool
    reserved: bool
    selectable: bool


@dataclass(frozen=True)
class ArmorMovementOptions:
    source_id: UUID
    enabled: bool
    units: tuple[ArmorMovementUnit, ...]
    available_tractors: int
    towed_pieces: int
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class ArmorMovementPreview:
    source_id: UUID
    manifest: TransportManifest
    remaining_unit_ids: tuple[int, ...]
    destination: MovementDestination
    route: GroundRoute
    road_distance_m: float
    offroad_distance_m: float
    travel_turns: float
    arrival_in_turns: int
    first_turn_stop: GroundPosition
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class ArmorMovementPlan:
    """Inputs captured on the campaign thread for an independent route search."""

    source_id: UUID
    manifest: TransportManifest
    remaining_unit_ids: tuple[int, ...]
    destination: MovementDestination
    origin: GroundPosition
    router: CampaignGroundRouter | None
    road_budget: float
    offroad_budget: float
    local_delivery: bool
    transit_warning: str | None

    def calculate(self) -> ArmorMovementPreview:
        if self.local_delivery:
            route = GroundRoute((), stationary_at=self.origin)
        else:
            assert self.router is not None
            route = self.router.plan(
                self.origin,
                self.destination.position,
                self.road_budget,
                self.offroad_budget,
            )
        road = sum(s.length for s in route.segments if s.on_road)
        offroad = sum(s.length for s in route.segments if not s.on_road)
        turns = road / self.road_budget + offroad / self.offroad_budget
        warnings = [
            "Road planning uses the same authored campaign corridors as supply convoys, "
            "not the complete DCS road network. Off-road access must stay on mapped "
            "land and clear exclusion zones."
        ]
        if self.local_delivery:
            warnings = [
                "The selected units are already at the base and will join its stock immediately."
            ]
        elif road == 0:
            warnings.append("This route contains only validated off-road travel")
        if self.transit_warning:
            warnings.append(self.transit_warning)
        return ArmorMovementPreview(
            self.source_id,
            self.manifest,
            self.remaining_unit_ids,
            self.destination,
            route,
            road,
            offroad,
            turns,
            0 if self.local_delivery else max(1, math.ceil(turns - 1e-9)),
            GroundJourney(route).preview(
                self.road_budget,
                self.offroad_budget,
                can_stop=self.router.can_stop if self.router is not None else None,
            )[-1],
            tuple(warnings),
        )


def armor_source(game: Game, source_id: UUID, owner: Player) -> MovementGroup:
    if owner not in (Player.BLUE, Player.RED):
        raise ValueError("Ground movement needs a BLUE or RED owner")
    try:
        source = game.db.tgos.get(source_id)
    except KeyError as exc:
        raise ValueError("Ground movement source does not exist") from exc
    if not source.is_friendly(owner):
        raise PermissionError("The ground movement source belongs to another side")
    if not isinstance(source, (VehicleGroupGroundObject, IadsGroundObject)):
        raise ValueError("This operation requires an armor group or SAM/radar site")
    return source


def _unit_types(source: MovementGroup) -> dict[int, GroundUnitType]:
    result = {}
    for unit in source.units:
        if not unit.alive or not unit.is_vehicle:
            continue
        unit_type = unit.unit_type
        if isinstance(unit_type, GroundUnitType):
            if unit.id in result:
                raise ValueError("The armor group contains duplicate unit identities")
            result[unit.id] = unit_type
    return result


def _sam_warnings(source: IadsGroundObject) -> list[str]:
    warnings = []
    if any(
        u.alive and (not u.is_vehicle or not isinstance(u.unit_type, GroundUnitType))
        for u in source.units
    ):
        warnings.append(
            "This site contains fixed structures or unsupported units and cannot relocate"
        )
    if any(u.repair_turns_remaining is not None for u in source.units):
        warnings.append(
            "Finish or cancel pending repairs before relocating the whole site"
        )
    if not any(u.alive for u in source.units):
        warnings.append("There are no surviving units to relocate")
    return warnings


def _reserved(game: Game) -> set[int]:
    orders = getattr(game, "ground_movements", None)
    return orders.reserved_unit_ids if orders is not None else set()


def armor_movement_options(
    game: Game, source_id: UUID, owner: Player
) -> ArmorMovementOptions:
    source = armor_source(game, source_id, owner)
    reserved = _reserved(game)
    unit_types = _unit_types(source)
    available = {i: unit for i, unit in unit_types.items() if i not in reserved}
    is_sam = isinstance(source, IadsGroundObject)
    tractors = sum(movement_mobility(unit).can_tow for unit in available.values())
    pieces = sum(
        movement_mobility(unit).mode is MobilityMode.TOWED
        for unit in available.values()
    )
    warnings = []
    if not enabled(game.settings):
        warnings.append("Ground Movement and Motor Pool must both be enabled")
    if pieces > tractors:
        warnings.append(
            f"{pieces} towed pieces need {pieces} tractors; only {tractors} are available. "
            + (
                "The entire battery needs transport."
                if is_sam
                else "Select a smaller detachment."
            )
        )
    unsupported = sorted(
        {
            unit.display_name
            for unit in available.values()
            if movement_mobility(unit).mode
            in (MobilityMode.UNKNOWN, MobilityMode.FIXED)
        }
    )
    if unsupported:
        warnings.append("Mobility is not available for: " + ", ".join(unsupported))
    sam_warnings = []
    if isinstance(source, IadsGroundObject):
        sam_warnings = _sam_warnings(source)
        if len(available) != len(unit_types):
            sam_warnings.append("Some battery units are already reserved for movement")
        warnings.extend(sam_warnings)
        warnings.append(
            "SAM/radar sites relocate as a whole. IADS connections are recalculated "
            "from nearby friendly power stations, comms and command centres when "
            "the site stops or arrives."
        )
        restriction = transit_defense_warning(
            unit.dcs_unit_type.id for unit in unit_types.values()
        )
        if restriction:
            warnings.append(restriction)
    sam_ready = not is_sam or (
        not unsupported
        and pieces <= tractors
        and not sam_warnings
        and len(available) == len(unit_types)
    )
    return ArmorMovementOptions(
        source.id,
        enabled(game.settings) and sam_ready,
        tuple(
            ArmorMovementUnit(
                i,
                unit.display_name,
                unit.variant_id,
                movement_mobility(unit).mode.value,
                movement_mobility(unit).can_tow,
                i in reserved,
                i not in reserved
                and movement_mobility(unit).mode
                in (MobilityMode.SELF_PROPELLED, MobilityMode.TOWED),
            )
            for i, unit in sorted(unit_types.items())
        ),
        tractors,
        pieces,
        tuple(warnings),
    )


def movement_destination(
    game: Game,
    owner: Player,
    kind: DestinationKind,
    *,
    position: GroundPosition | None = None,
    base_id: UUID | None = None,
    opposing_base_id: UUID | None = None,
) -> MovementDestination:
    if kind is DestinationKind.POSITION:
        if position is None or base_id is not None or opposing_base_id is not None:
            raise ValueError("A map destination requires only its position")
        require_friendly_position(game, owner, position)
        CampaignGroundRouter.for_game(game, owner).validate_destination(position)
        return MovementDestination(kind, position)
    if kind not in (DestinationKind.BASE, DestinationKind.FRONTLINE):
        raise ValueError("Unknown ground movement destination")
    if position is not None or base_id is None:
        raise ValueError(
            "Base and frontline positions are resolved from their base IDs"
        )
    base = next((cp for cp in game.theater.controlpoints if cp.id == base_id), None)
    if base is None:
        raise ValueError("The destination base does not exist")
    if not base.is_friendly(owner):
        raise PermissionError("The destination base belongs to another side")
    if base.is_fleet:
        raise ValueError("Ground units cannot be delivered to a fleet")
    if not base.can_deploy_ground_units:
        raise ValueError("The destination base cannot host ground units")
    if kind is DestinationKind.FRONTLINE:
        opponent = next(
            (cp for cp in game.theater.controlpoints if cp.id == opposing_base_id), None
        )
        if (
            opponent is None
            or opponent.is_friendly(owner)
            or opponent.captured.is_neutral
        ):
            raise ValueError("A frontline destination requires an opposing enemy base")
        if opponent not in base.front_lines:
            raise ValueError("There is no active front between those bases")
    elif opposing_base_id is not None:
        raise ValueError("A base destination cannot include an opposing base")
    # Frontline reinforcements enter the supporting base's stock. Deployment caps
    # select the deployed force and its reserve; the motor pool is not new stock.
    return MovementDestination(
        kind,
        CampaignGroundRouter.for_game(game, owner).base_access_position(base),
        base.id,
        opposing_base_id,
    )


def preview_armor_movement(
    game: Game,
    source_id: UUID,
    owner: Player,
    selected: Iterable[int],
    destination: MovementDestination,
) -> ArmorMovementPreview:
    return prepare_armor_movement(
        game, source_id, owner, selected, destination
    ).calculate()


def prepare_armor_movement(
    game: Game,
    source_id: UUID,
    owner: Player,
    selected: Iterable[int],
    destination: MovementDestination,
) -> ArmorMovementPlan:
    source = armor_source(game, source_id, owner)
    if not enabled(game.settings):
        raise ValueError("Ground Movement and Motor Pool must both be enabled")
    if isinstance(source, IadsGroundObject):
        if destination.kind is not DestinationKind.POSITION:
            raise ValueError(
                "SAM sites relocate to friendly positions; they cannot join bases or fronts"
            )
        warnings = _sam_warnings(source)
        if warnings:
            raise ValueError("; ".join(warnings))
    canonical = movement_destination(
        game,
        owner,
        destination.kind,
        position=(
            destination.position
            if destination.kind is DestinationKind.POSITION
            else None
        ),
        base_id=destination.target_id,
        opposing_base_id=destination.opposing_base_id,
    )
    if destination != canonical:
        raise ValueError("The destination position is stale; request a new preview")
    reserved = _reserved(game)
    all_units = _unit_types(source)
    units = {i: unit for i, unit in all_units.items() if i not in reserved}
    manifest = plan_transport(units, selected)
    if isinstance(source, IadsGroundObject) and set(manifest.unit_ids) != set(
        all_units
    ):
        raise ValueError(
            "SAM relocation requires every surviving unit; partial moves are not supported"
        )
    road_budget = distance_per_turn(game.settings, on_road=True)
    offroad_budget = distance_per_turn(game.settings, on_road=False)
    origin = GroundPosition(source.position.x, source.position.y)
    base_origin = GroundPosition(
        source.control_point.position.x, source.control_point.position.y
    )
    local_delivery = destination.kind in (
        DestinationKind.BASE,
        DestinationKind.FRONTLINE,
    ) and (
        origin == destination.position
        or (destination.target_id == source.control_point.id and origin == base_origin)
    )
    restriction = (
        transit_defense_warning(unit.dcs_unit_type.id for unit in all_units.values())
        if isinstance(source, IadsGroundObject)
        else None
    )
    return ArmorMovementPlan(
        source.id,
        manifest,
        tuple(sorted(set(all_units) - set(manifest.unit_ids))),
        destination,
        origin,
        None if local_delivery else CampaignGroundRouter.for_game(game, owner),
        road_budget,
        offroad_budget,
        local_delivery,
        restriction,
    )
