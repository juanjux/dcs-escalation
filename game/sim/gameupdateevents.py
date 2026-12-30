from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import UUID

from dcs import Point
from dcs.mapping import LatLng

if TYPE_CHECKING:
    from game import Game
    from game.ato import Flight, Package
    from game.navmesh import NavMesh
    from game.sim.combat import FrozenCombat
    from game.theater import ControlPoint, FrontLine, TheaterGroundObject, Player
    from game.threatzones import ThreatZones
    from game.theater.iadsnetwork.iadsnetwork import IadsNetworkNode


@dataclass
class GameUpdateEvents:
    simulation_complete = False
    new_combats: list[FrozenCombat] = field(default_factory=list)
    updated_combats: list[FrozenCombat] = field(default_factory=list)
    ended_combats: list[FrozenCombat] = field(default_factory=list)
    updated_flight_positions: list[tuple[Flight, Point]] = field(default_factory=list)
    navmesh_updates: dict[Player, NavMesh] = field(default_factory=dict)
    unculled_zones_updated: list[Point] = field(default_factory=list)
    threat_zones_updated: dict[Player, ThreatZones] = field(default_factory=dict)
    new_flights: set[Flight] = field(default_factory=set)
    updated_flights: set[Flight] = field(default_factory=set)
    deleted_flights: set[UUID] = field(default_factory=set)
    selected_flight: UUID | None = None
    deselected_flight: bool = False
    saved_points_updated: bool = False
    updated_front_lines: set[FrontLine] = field(default_factory=set)
    deleted_front_lines: set[UUID] = field(default_factory=set)
    updated_tgos: set[TheaterGroundObject] = field(default_factory=set)
    deleted_tgos: set[UUID] = field(default_factory=set)
    updated_control_points: set[ControlPoint] = field(default_factory=set)
    updated_iads: set[IadsNetworkNode] = field(default_factory=set)
    deleted_iads_connections: set[UUID] = field(default_factory=set)
    updated_supply_routes: bool = False
    agent_movements_changed: bool = False
    reset_on_map_center: LatLng | None = None
    #: Somewhere the player asked to be shown, rather than somewhere the campaign
    #: has moved to, and how close to look at it. The map keeps its own zoom when
    #: there is none.
    fly_to: LatLng | None = None
    fly_to_zoom: int | None = None
    #: Transient button hover: owner, optional object identity, and position.
    #: A position of None clears only this owner's highlight.
    map_hover: tuple[UUID, UUID | None, LatLng | None] | None = None
    game_unloaded: bool = False
    new_turn: bool = False
    shutting_down: bool = False

    @property
    def empty(self) -> bool:
        return self == GameUpdateEvents()

    def complete_simulation(self) -> GameUpdateEvents:
        self.simulation_complete = True
        return self

    def new_combat(self, combat: FrozenCombat) -> GameUpdateEvents:
        self.new_combats.append(combat)
        return self

    def update_combat(self, combat: FrozenCombat) -> GameUpdateEvents:
        self.updated_combats.append(combat)
        return self

    def end_combat(self, combat: FrozenCombat) -> GameUpdateEvents:
        self.ended_combats.append(combat)
        return self

    def update_flight_position(
        self, flight: Flight, new_position: Point
    ) -> GameUpdateEvents:
        self.updated_flight_positions.append((flight, new_position))
        return self

    def update_navmesh(self, player: Player, navmesh: NavMesh) -> GameUpdateEvents:
        self.navmesh_updates[player] = navmesh
        return self

    def update_unculled_zones(self, zones: list[Point]) -> GameUpdateEvents:
        self.unculled_zones_updated = zones
        return self

    def update_threat_zones(
        self, player: Player, zones: ThreatZones
    ) -> GameUpdateEvents:
        self.threat_zones_updated[player] = zones
        return self

    def new_flight(self, flight: Flight) -> GameUpdateEvents:
        self.new_flights.add(flight)
        return self

    def update_flight(self, flight: Flight) -> GameUpdateEvents:
        self.updated_flights.add(flight)
        return self

    def update_flights_in_package(self, package: Package) -> GameUpdateEvents:
        self.updated_flights.update({f for f in package.flights})
        return self

    def delete_flight(self, flight: Flight) -> GameUpdateEvents:
        self.deleted_flights.add(flight.id)
        return self

    def delete_flights_in_package(self, package: Package) -> GameUpdateEvents:
        self.deleted_flights.update({f.id for f in package.flights})
        return self

    def select_flight(self, flight: Flight) -> GameUpdateEvents:
        self.selected_flight = flight.id
        self.deselected_flight = False
        return self

    def deselect_flight(self) -> GameUpdateEvents:
        self.deselected_flight = True
        self.selected_flight = None
        return self

    def update_front_line(self, front_line: FrontLine) -> GameUpdateEvents:
        self.updated_front_lines.add(front_line)
        return self

    def delete_front_line(self, front_line: FrontLine) -> GameUpdateEvents:
        self.deleted_front_lines.add(front_line.id)
        return self

    def update_tgo(self, tgo: TheaterGroundObject) -> GameUpdateEvents:
        from game.groundmovement.presentation import empty_movement_group
        from game.theater.theatergroundobject import VehicleGroupGroundObject

        if (
            isinstance(tgo, VehicleGroupGroundObject)
            and tgo.absorbed_into_frontline is not None
        ) or empty_movement_group(tgo):
            return self.delete_tgo(tgo)
        if tgo.id not in self.deleted_tgos:
            self.updated_tgos.add(tgo)
        return self

    def delete_tgo(self, tgo: TheaterGroundObject) -> GameUpdateEvents:
        self.updated_tgos.discard(tgo)
        self.deleted_tgos.add(tgo.id)
        return self

    def update_motorpools_at(self, *control_points: ControlPoint) -> GameUpdateEvents:
        """Reconcile changed depots on the game thread before publishing them."""
        from game.missiongenerator.motorpoolpopulator import (
            MotorpoolPopulator,
            motorpools_at,
        )
        from game.theater.player import Player

        for cp in control_points:
            if not getattr(cp, "ground_objects", None) or cp.captured is Player.NEUTRAL:
                continue
            pools = motorpools_at(cp)
            if not pools:
                continue
            game = getattr(cp.coalition, "game", None)
            if game is not None:
                MotorpoolPopulator(game).populate_control_points([cp])
            self.updated_tgos.update(pools)
        return self

    def update_control_point(self, control_point: ControlPoint) -> GameUpdateEvents:
        self.updated_control_points.add(control_point)
        return self

    def update_iads_node(self, iads_node: IadsNetworkNode) -> GameUpdateEvents:
        self.updated_iads.add(iads_node)
        return self

    def delete_iads_connection(self, connection_id: UUID) -> GameUpdateEvents:
        self.deleted_iads_connections.add(connection_id)
        return self.update_supply_routes()

    def update_supply_routes(self) -> GameUpdateEvents:
        self.updated_supply_routes = True
        return self

    def game_loaded(self, game: Game | None) -> GameUpdateEvents:
        if game is None:
            self.game_unloaded = True
            self.reset_on_map_center = None
        else:
            self.reset_on_map_center = (
                game.theater.terrain.map_view_default.position.latlng()
            )
            self.game_unloaded = False
        return self

    def look_at(self, latlng: LatLng, zoom: int | None = None) -> GameUpdateEvents:
        """Point the map at this, wherever it was looking, and how close."""
        self.fly_to = latlng
        self.fly_to_zoom = zoom
        return self

    def begin_new_turn(self) -> GameUpdateEvents:
        self.new_turn = True
        return self

    def shut_down(self) -> GameUpdateEvents:
        self.shutting_down = True
        return self
