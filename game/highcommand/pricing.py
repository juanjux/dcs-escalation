"""Campaign-specific prices. Catalogue values and resale prices stay unchanged."""

from __future__ import annotations

import math
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from game import Game
    from game.theater import Player


def benefit(
    game: Game | None, side: Player | None, kind: str, category: str = ""
) -> int:
    # Turn finalization pays income and refunds before expired effects leave.
    # A second award can extend coverage but must never add up to a negative price.
    if (
        game is None
        or side is None
        or not hasattr(game, "high_command_for")
        or not hasattr(side, "opponent")
    ):
        return 0
    source = side.opponent if kind.startswith("enemy-") else side
    command = game.high_command_for(source)
    return max(
        (
            e.percent
            for e in getattr(command, "effects", ())
            if e.kind == kind and e.category == category
        ),
        default=0,
    )


def price(coalition: Any, category: str, amount: float) -> float:
    cut = benefit(
        getattr(coalition, "game", None),
        getattr(coalition, "player", None),
        "discount",
        category,
    )
    return round(amount * (100 - cut) / 100, 6) if cut else amount


def site_category(site: Any) -> str:
    from game.theater.theatergroundobject import (
        SamGroundObject,
        VehicleGroupGroundObject,
    )

    if isinstance(site, SamGroundObject):
        return "SAM batteries"
    return "ground units" if isinstance(site, VehicleGroupGroundObject) else ""


def site_price(site: Any, amount: float) -> float:
    category = site_category(site)
    return price(site.coalition, category, amount) if category else amount


def repair_turns(game: Game, side: Player, category: str, turns: int) -> int:
    if turns <= 0:
        return turns  # disabled or instant
    cut = benefit(game, side, "faster-repairs", category)
    delay = benefit(game, side, "enemy-repairs")
    if cut >= 100:
        return 0
    return max(0, turns + math.ceil(turns * delay / 100) - math.ceil(turns * cut / 100))
