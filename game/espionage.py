"""What the player can see while planning, independent of mission visibility."""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterator
from uuid import UUID

if TYPE_CHECKING:
    from game import Game
    from game.ato import Flight
    from game.coalition import Coalition
    from game.theater import TheaterGroundObject


def planning_fog(game: Game | None) -> bool:
    return getattr(getattr(game, "settings", None), "espionage_enabled", False) is True


def visible_coalitions(game: Game) -> Iterator[Coalition]:
    if planning_fog(game):
        yield game.blue
    else:
        yield from game.coalitions


def hidden_inventory(game: Game | None, tgo: TheaterGroundObject) -> bool:
    """Keep the objective on the map without listing the vehicles parked there."""
    return (
        planning_fog(game)
        and tgo.category in ("armor", "motorpool")
        and tgo.control_point.captured.is_red
    )


def flight_visible(game: Game | None, flight: Flight) -> bool:
    return not planning_fog(game) or flight.blue.is_blue


def visible_flight_by_id(game: Game, flight_id: UUID) -> Flight | None:
    try:
        flight = game.db.flights.get(flight_id)
    except KeyError:
        return None
    return flight if flight is not None and flight_visible(game, flight) else None
