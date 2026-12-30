from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel

from game.server.agentmovements import AgentMovementJs
from game.server.controlpoints.models import ControlPointJs
from game.server.flights.models import FlightJs
from game.server.frontlines.models import FrontLineJs
from game.server.highcommand.models import HighCommandMarkJs
from game.server.iadsnetwork.models import IadsNetworkJs
from game.server.leaflet import LeafletPoint
from game.server.mapzones.models import (
    ThreatZoneContainerJs,
    UnculledZoneJs,
    MapZonesJs,
)
from game.server.navmesh.models import NavMeshesJs
from game.server.supplyroutes.models import SupplyRouteJs
from game.server.tgos.models import TgoJs

if TYPE_CHECKING:
    from game import Game


class MapLayersJs(BaseModel):
    """The web client's map-layer panel state, persisted with the save.

    `state` is an opaque JSON string the client owns end to end; the backend only
    stores and returns it so the user's layer choices survive turns and reloads.
    """

    state: str | None = None


class WindLevelJs(BaseModel):
    """The turn's wind at one of the three levels DCS models. It is the same
    everywhere on the map at that level."""

    altitude_m: int
    #: Where the wind blows to, in degrees, as DCS keeps it.
    blows_to: float
    speed_mps: float

    class Config:
        title = "WindLevel"

    @staticmethod
    def for_game(game: Game) -> list[WindLevelJs]:
        wind = game.conditions.weather.wind
        return [
            WindLevelJs(
                altitude_m=altitude,
                blows_to=at.direction or 0,
                speed_mps=at.speed or 0,
            )
            for altitude, at in (
                (0, wind.at_0m),
                (2000, wind.at_2000m),
                (8000, wind.at_8000m),
            )
        ]


class GameJs(BaseModel):
    control_points: list[ControlPointJs]
    tgos: list[TgoJs]
    supply_routes: list[SupplyRouteJs]
    front_lines: list[FrontLineJs]
    flights: list[FlightJs]
    iads_network: IadsNetworkJs
    threat_zones: ThreatZoneContainerJs
    navmeshes: NavMeshesJs
    map_center: LeafletPoint | None
    unculled_zones: list[UnculledZoneJs]
    map_zones: MapZonesJs
    high_command: list[HighCommandMarkJs]
    agent_movements: list[AgentMovementJs]

    class Config:
        title = "Game"

    @staticmethod
    def from_game(game: Game) -> GameJs:
        return GameJs(
            control_points=ControlPointJs.all_in_game(game),
            tgos=TgoJs.all_in_game(game),
            supply_routes=SupplyRouteJs.all_in_game(game),
            front_lines=FrontLineJs.all_in_game(game),
            flights=FlightJs.all_in_game(game, with_waypoints=True),
            iads_network=IadsNetworkJs.from_network(game.theater.iads_network),
            threat_zones=ThreatZoneContainerJs.for_game(game),
            navmeshes=NavMeshesJs.from_game(game),
            map_center=LeafletPoint.from_latlng(
                game.theater.terrain.map_view_default.position.latlng()
            ),
            unculled_zones=UnculledZoneJs.from_game(game),
            map_zones=MapZonesJs.from_game(game),
            high_command=HighCommandMarkJs.all_in_game(game),
            agent_movements=AgentMovementJs.all_in_game(game),
        )
