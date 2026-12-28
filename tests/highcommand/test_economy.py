from types import SimpleNamespace as NS
from typing import Any
from uuid import uuid4
import pickle
import random

import pytest

from game.highcommand.pricing import price, repair_turns
from game.highcommand.benefits import borrowed
from game.highcommand.loans import require_owned_aircraft
from game.highcommand.orders import HighCommand, Ticket
from game.highcommand.prizes import CannotGive, Context, kind_of
from game.income import Income
from game.theater import Player
from tests.highcommand.test_prizes import _prize, _kind, _settings, _faction


def _game() -> Any:
    commands = {side: HighCommand(side=side) for side in (Player.BLUE, Player.RED)}
    return NS(
        turn=5,
        settings=_settings(),
        high_command_for=commands.__getitem__,
        theater=NS(
            control_points_for=lambda side: [NS(income_per_turn=100, ground_objects=[])]
        ),
    )


def apply(game: Any, key: str, category: str = "") -> None:
    prize = _prize(key, 5)
    if category:
        from dataclasses import replace

        prize = replace(
            prize, terms=tuple(dict(dict(prize.terms), on=category).items())
        )
    kind = kind_of(prize)
    assert kind and kind.give
    kind.give(game, prize, ())


@pytest.mark.parametrize(
    "category", ["aircraft", "SAM batteries", "ground units", "building repairs"]
)
def test_discount_stays_on_its_side_and_expires(category: str) -> None:
    game = _game()
    blue = NS(player=Player.BLUE, game=game)
    red = NS(player=Player.RED, game=game)
    apply(game, "discount", category)
    apply(game, "discount", category)
    assert price(blue, category, 10) == 6.5
    assert price(red, category, 10) == 10
    assert price(blue, "unrelated", 10) == 10
    cmd = game.high_command_for(Player.BLUE)
    game.turn = 8
    assert len(cmd.end_effects(game)) == 2
    assert price(blue, category, 10) == 10


def test_site_purchase_applies_discounts_and_refunds_the_amount_paid() -> None:
    from unittest.mock import Mock

    from game.resale import ground_object_sale_value
    from game.theater.theatergroundobject import SamGroundObject
    from qt_ui.windows.groundobject.buymodel import buy

    game = _game()
    game.settings.ground_object_repair_turns = 4
    game.theater.heading_to_conflict_from = lambda _: "north"
    apply(game, "discount", "SAM batteries")
    apply(game, "faster-repairs", "units")
    coalition = NS(game=game, player=Player.BLUE, budget=100.0)
    site: Any = Mock(
        spec=SamGroundObject, coalition=coalition, position=None, sellable=True, value=0
    )
    unit = NS(repairable=True, unit_type=NS(price=10))
    site.units = [unit]
    selection: Any = NS(groups=[], price=10)
    buy(selection, site, game, refund=0)
    assert coalition.budget == 93.5
    assert not unit.alive and unit.repair_turns_remaining == 2
    game.turn += 3
    game.high_command_for(Player.BLUE).end_effects(game)
    assert ground_object_sale_value(game, site) == 6.5


def test_income_and_repair_effects_follow_their_beneficiary() -> None:
    g = _game()
    base = Income(g, Player.RED).total
    apply(g, "enemy-income")
    apply(g, "enemy-repairs")
    apply(g, "faster-repairs", "units")
    assert Income(g, Player.RED).total == pytest.approx(0.55 * base)
    assert repair_turns(g, Player.RED, "units", 4) == 6
    assert repair_turns(g, Player.BLUE, "units", 4) == 2
    assert repair_turns(g, Player.BLUE, "buildings", 4) == 4
    for t in (0, -1):
        assert repair_turns(g, Player.RED, "units", t) == t
    g.turn += 3
    g.high_command_for(Player.BLUE).end_effects(g)
    assert Income(g, Player.RED).total == base


def test_loan_losses_and_parking_do_not_consume_owned_inventory() -> None:
    g = _game()
    cmd = g.high_command_for(Player.BLUE)
    g.settings.enable_squadron_aircraft_limits = True
    location = NS(
        captured=Player.BLUE, can_operate=lambda a: True, unclaimed_parking=lambda _: 6
    )
    sq: Any = NS(
        id=uuid4(),
        name="S",
        location=location,
        destination=None,
        pending_deliveries=0,
        max_size=10,
        expected_size_next_turn=9,
        owned_aircraft=9,
        untasked_aircraft=3,
        destroyed_aircraft=1,
        aircraft=NS(helicopter=False, lha_capable=False, flyable=True),
        player=Player.BLUE,
        coalition=NS(game=g),
    )
    g.coalition_for = lambda side: NS(air_wing=NS(iter_squadrons=lambda: [sq]))
    ticket = Ticket(_prize("loaned-aircraft", 7), "Site", 5)
    cmd.tickets.append(ticket)
    with pytest.raises(CannotGive):
        cmd.spend(g, ticket, (str(sq.id),))
    location.unclaimed_parking = lambda _: 7
    cmd.spend(g, ticket, (str(sq.id),))
    assert borrowed(sq) and sq.owned_aircraft == 16
    with pytest.raises(ValueError):
        require_owned_aircraft(sq)
    sq.owned_aircraft -= 3
    sq.destroyed_aircraft += 3
    g.turn = 9
    cmd.effects = pickle.loads(pickle.dumps(cmd.effects))
    cmd.end_effects(g)
    assert not borrowed(sq) and sq.owned_aircraft == 9
    ticket = Ticket(_prize("aircraft", 7), "Site", 9)
    cmd.tickets.append(ticket)
    cmd.spend(g, ticket, (str(sq.id),))
    assert sq.owned_aircraft == 10


def test_squadron_draw_varies_but_stays_near_the_score_and_replays() -> None:
    def draw(score: int, seed: int) -> str:
        prize = _kind("squadron").prize(
            score, Context(_settings(), _faction(), 10, random.Random(seed))
        )
        assert prize is not None
        return str(prize.term("type"))

    assert {draw(7, i) for i in range(50)} == {"F-5E", "F-16C"}
    assert {draw(10, i) for i in range(50)} == {"F-15E", "F-16C"}
    assert draw(8, 3) == draw(8, 3)
