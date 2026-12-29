from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel, Field

from game.espionage import flight_visible, planning_fog, visible_flight_by_id
from game.server.agentmovements import AgentMovementJs
from game.server.combat.models import FrozenCombatJs
from game.server.controlpoints.models import ControlPointJs
from game.server.flights.models import FlightJs
from game.server.frontlines.models import FrontLineJs
from game.server.iadsnetwork.models import IadsConnectionJs
from game.server.leaflet import LeafletPoint
from game.server.mapzones.models import ThreatZonesJs, UnculledZoneJs
from game.server.navmesh.models import NavMeshJs
from game.server.supplyroutes.models import SupplyRouteJs
from game.server.tgos.models import TgoJs
from game.theater import Player

if TYPE_CHECKING:
    from game import Game
    from game.sim import GameUpdateEvents
    from game.theater import ControlPoint


class MapHoverJs(BaseModel):
    owner: UUID
    target_id: UUID | None
    position: LeafletPoint | None


class GameUpdateEventsJs(BaseModel):
    updated_flight_positions: dict[UUID, LeafletPoint]
    new_combats: list[FrozenCombatJs]
    updated_combats: list[FrozenCombatJs]
    ended_combats: list[UUID]
    navmesh_updates: dict[Player, NavMeshJs]
    updated_unculled_zones: list[UnculledZoneJs]
    unculled_zones_changed: bool = False
    threat_zones_updated: dict[Player, ThreatZonesJs]
    new_flights: list[FlightJs]
    updated_flights: list[FlightJs]
    deleted_flights: set[UUID]
    selected_flight: UUID | None
    deselected_flight: bool
    saved_points_updated: bool = False
    updated_front_lines: list[FrontLineJs]
    deleted_front_lines: set[UUID]
    updated_tgos: list[TgoJs]
    deleted_tgos: set[UUID] = Field(default_factory=set)
    updated_control_points: list[ControlPointJs]
    updated_iads: list[IadsConnectionJs]
    deleted_iads: set[UUID]
    updated_supply_routes: list[SupplyRouteJs]
    agent_movements: list[AgentMovementJs] | None = None
    reset_on_map_center: LeafletPoint | None
    fly_to: LeafletPoint | None
    fly_to_zoom: int | None
    map_hover: MapHoverJs | None = None
    game_unloaded: bool
    new_turn: bool

    @classmethod
    def from_events(
        cls, events: GameUpdateEvents, game: Game | None
    ) -> GameUpdateEventsJs:
        # We still need to be able to send update events when there is no game loaded
        # because we need to send the unload event.
        new_combats = []
        updated_combats = []
        updated_navmeshes = {}
        updated_threat_zones = {}
        updated_unculled_zones = []
        updated_iads = []
        updated_supply_routes = []
        updated_front_lines = []
        if game is not None:
            from game.missiongenerator.motorpoolpopulator import MotorpoolPopulator
            from game.theater.theatergroundobject import MotorpoolGroundObject

            affected_control_points: list[ControlPoint] = []
            for tgo in events.updated_tgos:
                if not isinstance(tgo, MotorpoolGroundObject):
                    continue
                if not any(
                    existing is tgo.control_point
                    for existing in affected_control_points
                ):
                    affected_control_points.append(tgo.control_point)
            if affected_control_points:
                MotorpoolPopulator(game).populate_control_points(
                    affected_control_points
                )

            new_combats = [
                FrozenCombatJs.for_combat(c, game.theater) for c in events.new_combats
            ]
            updated_combats = [
                FrozenCombatJs.for_combat(c, game.theater)
                for c in events.updated_combats
            ]
            updated_navmeshes = {
                player: NavMeshJs.from_navmesh(mesh, game)
                for player, mesh in events.navmesh_updates.items()
            }
            updated_threat_zones = {
                player: ThreatZonesJs.from_zones(zones, game.theater)
                for player, zones in events.threat_zones_updated.items()
            }
            updated_unculled_zones = UnculledZoneJs.from_game(game)
            for node in events.updated_iads:
                updated_iads.extend(
                    IadsConnectionJs.connections_for_node(
                        node, game.theater.iads_network
                    )
                )
            if events.updated_supply_routes:
                updated_supply_routes = SupplyRouteJs.all_in_game(game)
            for route in updated_supply_routes:
                route.points = []
            updated_front_lines = [
                FrontLineJs.for_front_line(game.theater, f)
                for f in events.updated_front_lines
            ]

        selected = events.selected_flight
        if game is not None and planning_fog(game) and selected is not None:
            if visible_flight_by_id(game, selected) is None:
                selected = None

        return GameUpdateEventsJs(
            updated_flight_positions={
                f.id: position.latlng()
                for f, position in events.updated_flight_positions
                if flight_visible(game, f)
            },
            new_combats=new_combats,
            updated_combats=updated_combats,
            ended_combats=[c.id for c in events.ended_combats],
            navmesh_updates=updated_navmeshes,
            updated_unculled_zones=updated_unculled_zones,
            unculled_zones_changed=bool(events.unculled_zones_updated),
            threat_zones_updated=updated_threat_zones,
            new_flights=[
                FlightJs.for_flight(f, with_waypoints=True)
                for f in events.new_flights
                if flight_visible(game, f)
            ],
            updated_flights=[
                FlightJs.for_flight(f, with_waypoints=True)
                for f in events.updated_flights
                if flight_visible(game, f)
            ],
            deleted_flights=events.deleted_flights,
            selected_flight=selected,
            deselected_flight=events.deselected_flight,
            saved_points_updated=events.saved_points_updated,
            updated_front_lines=updated_front_lines,
            deleted_front_lines=events.deleted_front_lines,
            updated_tgos=[
                TgoJs.for_tgo(tgo)
                for tgo in sorted(events.updated_tgos, key=lambda tgo: tgo.id)
            ],
            deleted_tgos=events.deleted_tgos,
            updated_control_points=[
                ControlPointJs.for_control_point(cp)
                for cp in events.updated_control_points
            ],
            updated_iads=updated_iads,
            deleted_iads=events.deleted_iads_connections,
            updated_supply_routes=updated_supply_routes,
            agent_movements=(
                AgentMovementJs.all_in_game(game)
                if game is not None and events.agent_movements_changed
                else None
            ),
            reset_on_map_center=events.reset_on_map_center,
            fly_to=events.fly_to,
            fly_to_zoom=events.fly_to_zoom,
            map_hover=(
                MapHoverJs(
                    owner=events.map_hover[0],
                    target_id=events.map_hover[1],
                    position=(
                        LeafletPoint.from_latlng(events.map_hover[2])
                        if events.map_hover[2] is not None
                        else None
                    ),
                )
                if events.map_hover is not None
                else None
            ),
            game_unloaded=events.game_unloaded,
            new_turn=events.new_turn,
        )
