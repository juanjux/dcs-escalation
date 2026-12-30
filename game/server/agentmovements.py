"""Friendly overland agents on the campaign map."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from dcs import Point
from pydantic import BaseModel

from game.server.leaflet import LeafletPoint
from game.spies.service import NM, sites, travelling_agents

if TYPE_CHECKING:
    from game import Game


class AgentMovementJs(BaseModel):
    id: UUID
    name: str
    position: LeafletPoint
    destination: str
    remaining_nm: float

    class Config:
        title = "AgentMovement"

    @classmethod
    def all_in_game(cls, game: Game) -> list[AgentMovementJs]:
        agents = [a for a in travelling_agents(game) if a.side.is_blue]
        if not agents:
            return []
        locations = sites(game)
        markers = []
        for agent in agents:
            journey = agent.journey
            assert journey is not None
            start = journey.position
            location = locations.get(agent.destination) if agent.destination else None
            markers.append(
                cls(
                    id=agent.id,
                    name=agent.name,
                    position=LeafletPoint.from_latlng(
                        Point(start.x, start.z, game.theater.terrain).latlng()
                    ),
                    destination=location.name if location else "GPS position",
                    remaining_nm=round(journey.remaining_distance / NM, 1),
                )
            )
        return markers
