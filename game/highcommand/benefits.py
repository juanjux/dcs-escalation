"""Non-cash rewards and borrowed aircraft within permanent squadrons."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterator

from game.highcommand.orders import Effect
from game.theater.controlpoint import ParkingType

if TYPE_CHECKING:
    from game import Game
    from game.highcommand.prizes import Prize
    from game.squadrons.squadron import Squadron
    from game.theater import Player


@dataclass
class EconomicEffect(Effect):
    percent: int = 0
    category: str = ""
    squadron_id: str = ""
    aircraft: int = 0
    losses: int = 0


def borrowed(squadron: Squadron) -> bool:
    return any(
        isinstance(e, EconomicEffect) and e.squadron_id == str(squadron.id)
        for e in getattr(
            squadron.coalition.game.high_command_for(squadron.player), "effects", ()
        )
    )


def reinforcements(game: Game, prize: Prize) -> Iterator[tuple[Squadron, int]]:
    command = game.high_command_for(prize.side)
    loans = {loan.squadron.id for loan in command.loans}
    for sq in game.coalition_for(prize.side).air_wing.iter_squadrons():
        if (
            sq.id in loans
            or borrowed(sq)
            or sq.destination is not None
            or sq.pending_deliveries != 0
        ):
            continue
        if sq.location.captured != prize.side or not sq.location.can_operate(
            sq.aircraft
        ):
            continue
        parking = ParkingType().from_squadron(sq)
        free = sq.location.unclaimed_parking(parking)
        n = prize.term("aircraft")
        if prize.kind == "aircraft":
            if game.settings.enable_squadron_aircraft_limits:
                free = min(free, sq.max_size - sq.expected_size_next_turn)
            n = min(n, free)
        if 0 < n <= free:
            yield sq, n


def return_aircraft(game: Game, side: Player, effect: Effect) -> None:
    from game.aircraftmaintenance import repairs

    assert isinstance(effect, EconomicEffect)
    for sq in game.coalition_for(side).air_wing.iter_squadrons():
        if str(sq.id) != effect.squadron_id:
            continue
        # The campaign tracks quantities, not serial numbers. Charge combat
        # losses to this loan first and never reclaim a replacement twice.
        lost = max(0, sq.destroyed_aircraft - effect.losses)
        returning = min(sq.owned_aircraft, max(0, effect.aircraft - lost))
        sq.owned_aircraft -= returning
        jobs = repairs(sq)
        del jobs[sq.owned_aircraft :]
        sq.untasked_aircraft = max(
            0, min(sq.untasked_aircraft, sq.owned_aircraft - len(jobs))
        )
        break
