"""Reward eligibility, redemption, side boundaries and report lifetimes."""

from datetime import datetime
import pickle
import random
from types import SimpleNamespace as NS
from typing import Any
from uuid import uuid4

import pytest

from game.espionage import report_for
from game.highcommand.intelligence import air_plan, intelligence_view, report_targets
from game.highcommand.orders import Closed, HighCommand, Order, Outcome
from game.highcommand.prizes import CannotGive, Context, KINDS
from game.theater import Player


def _base(side: Player) -> Any:
    return NS(
        name=side.value,
        captured=side,
        id=uuid4(),
        position=None,
        last_capture_turn=None,
        squadrons=[
            NS(name="Seventh", aircraft=NS(display_name="Jet"), owned_aircraft=4)
        ],
        base=NS(armor={}),
        runway_is_destroyable=False,
        total_aircraft_parking=lambda _: 8,
        ground_objects=[],
    )


@pytest.fixture
def game() -> Any:
    bases = {side: _base(side) for side in (Player.BLUE, Player.RED)}
    commands = {side: HighCommand(side=side) for side in bases}

    def coalition() -> Any:
        return NS(transfers=[], air_wing=NS(iter_squadrons=lambda: []))

    return NS(
        turn=5,
        settings=NS(espionage_enabled=True),
        blue=coalition(),
        red=coalition(),
        theater=NS(
            control_points_for=lambda side: [bases[side]], iads_network=NS(nodes=[])
        ),
        base_reports={},
        high_command_for=commands.__getitem__,
    )


def _pay(game: Any, key: str, score: int, side: Player = Player.BLUE) -> HighCommand:
    command: HighCommand = game.high_command_for(side)
    kind = next(k for k in KINDS if k.key == key)
    context = Context(
        game.settings, game.blue, 0, random.Random(1), side=side, game=game
    )
    assert kind.needs(game.settings) and kind.give
    prize = kind.prize(score, context)
    assert prize
    command.pay(game, [Closed(Order("Request", 1, 2, 6, prize), Outcome.ACHIEVED)])
    return command


def test_intelligence_requires_espionage_and_sigint_needs_a_network(game: Any) -> None:
    keys = {"recon", "enemy-plan", "sigint"}
    assert {
        k.key for k in KINDS if k.key in keys and k.needs(game.settings) and k.give
    } == keys
    sigint = next(k for k in KINDS if k.key == "sigint")
    assert (
        sigint.prize(
            9, Context(game.settings, game.blue, 0, random.Random(1), game=game)
        )
        is None
    )
    game.settings.espionage_enabled = False
    assert not any(k.needs(game.settings) for k in KINDS if k.key in keys)


@pytest.mark.parametrize("side", [Player.BLUE, Player.RED])
def test_one_credit_per_valid_report_and_no_shared_intelligence(
    game: Any, side: Player
) -> None:
    command = _pay(game, "recon", 2, side)
    ticket = command.tickets[0]
    cp = next(iter(report_targets(game, side)))
    with pytest.raises(CannotGive):
        command.spend(game, ticket, (str(game.theater.control_points_for(side)[0].id),))
    assert ticket.prize.term("sites") == 2
    pick = (str(cp.id),)
    command.spend(game, ticket, pick)
    assert ticket.prize.term("sites") == 1
    assert "1 enemy base report " in ticket.prize.line
    with pytest.raises(CannotGive):
        command.spend(game, ticket, pick)
    assert not intelligence_view(game, side.opponent)
    if side.is_blue:
        assert report_for(game, cp) is not None
    else:
        assert not game.base_reports
    next(iter(cp.squadrons)).owned_aircraft = 1
    saved = pickle.loads(pickle.dumps(command))
    assert saved.tickets[0].prize == ticket.prize
    game.turn += 1
    command.spend(game, ticket, pick)
    assert not command.tickets
    report = intelligence_view(game, side)["reports"][cp.name]
    assert report["airfield"]["free"] == 7
    assert report["previous"]["airfield"]["free"] == 4
    cp.last_capture_turn = game.turn
    assert not list(report_targets(game, side))
    assert not intelligence_view(game, side).get("reports")
    game.turn += 1
    with pytest.raises(CannotGive):
        command.spend(game, ticket, pick)


def test_sigint_snapshot_excludes_own_and_empty_nodes(game: Any) -> None:
    network = game.theater.iads_network

    def node(name: str, side: Player, empty: bool = False) -> Any:
        obj = NS(name=name, control_point=NS(captured=side))
        return NS(
            group=NS(ground_object=obj, iads_role=NS(value="EWR")), is_empty_site=empty
        )

    enemy = node("Hill", Player.RED)
    friend = node("Home", Player.BLUE)
    network.nodes = [enemy, friend, node("Empty", Player.RED, True)]
    network.effective_connections = lambda n: {
        1: friend.group,
        2: node("Relay", Player.RED).group,
    }
    network.state_map = NS(status_for=lambda site: NS(state=NS(value="Connected")))
    command = _pay(game, "sigint", 8)
    network.nodes.clear()
    game.turn += 1
    assert intelligence_view(game, Player.BLUE)["sigint"] == {
        "turn": 5,
        "sites": (("Hill", "EWR", "Connected", "Relay (EWR)"),),
    }
    assert not intelligence_view(game, Player.RED)
    assert pickle.loads(pickle.dumps(command)).intelligence == command.intelligence
    game.settings.espionage_enabled = False
    assert not intelligence_view(game, Player.BLUE)


@pytest.mark.parametrize("score,expected", [(2, 2), (10, 4)])
def test_enemy_plan_follows_late_planning_and_expires(
    game: Any, score: int, expected: int
) -> None:
    packages: list[Any] = []
    game.ato_for = lambda side: NS(packages=packages if side.is_red else [])
    _pay(game, "enemy-plan", score)
    assert not air_plan(game, Player.BLUE)
    flight = NS(
        count=2,
        unit_type=NS(display_name="Jet"),
        flight_type=NS(value="Strike"),
        departure=NS(name="North"),
    )
    for hour in (5, 4, 3, 2):
        packages.append(
            NS(
                flights=[flight],
                target=NS(name=str(hour)),
                time_over_target=datetime(2023, 1, 1, hour),
            )
        )
    rows = air_plan(game, Player.BLUE)
    assert len(rows) == expected
    assert rows[0] == ("2", "02:00:00", "2× Jet (Strike)", "North")
    assert not air_plan(game, Player.RED)
    game.turn += 1
    assert not intelligence_view(game, Player.BLUE)


def test_old_command_loads_without_intelligence() -> None:
    command = HighCommand()
    del command.intelligence
    assert (
        pickle.loads(pickle.dumps(command)).intelligence == HighCommand().intelligence
    )
