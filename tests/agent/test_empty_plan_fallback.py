"""An empty ATO does not mean the external commander has issued no orders."""

from datetime import datetime, timedelta
import pickle
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

import pytest
from dcs import Mission
from dcs.lua import loads
from dcs.mapping import Point
from dcs.point import PointAction
from dcs.vehicles import Armor

from game import Game
from game import coalition
from game.coalition import Coalition
from game.agent import planner, schemas, service
from game.ato.airtaaskingorder import AirTaskingOrder
from game.ground_forces.ai_ground_planner import CombatGroupRole
from game.ground_forces.combat_stance import CombatStance
from game.missiongenerator.flotgenerator import FlotGenerator
from game.theater.player import Player
from game.utils import Heading


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch) -> Any:
    own = SimpleNamespace(stances={"enemy": CombatStance.DEFENSIVE})
    red = SimpleNamespace(
        ato=AirTaskingOrder(), plan_missions=Mock(), player=Player.RED
    )
    game = SimpleNamespace(
        turn=17,
        opfor_ai_orders_turn=None,
        settings=SimpleNamespace(
            opfor_ai_enabled=True, desired_player_mission_duration=timedelta(hours=1)
        ),
        conditions=SimpleNamespace(start_time=datetime(2020, 1, 1)),
        red=red,
        theater=SimpleNamespace(control_points_for=Mock(return_value=[own])),
    )
    red.game = game
    commander, scheduler = Mock(), Mock()
    monkeypatch.setattr(coalition, "TheaterCommander", commander)
    monkeypatch.setattr(coalition, "MissionScheduler", scheduler)
    monkeypatch.setattr(service, "_require_game", lambda: game)
    return SimpleNamespace(
        game=game, own=own, red=red, commander=commander, scheduler=scheduler
    )


def test_ground_order_keeps_an_empty_air_plan(state: Any) -> None:
    state.own.id = uuid4()
    state.own.name = "Own base"
    enemy = SimpleNamespace(id=uuid4(), name="Enemy base")
    state.own.stances = {enemy.id: CombatStance.DEFENSIVE}
    state.game.theater.find_control_point_by_id = lambda uid: (
        state.own if uid == state.own.id else enemy
    )
    assert service.set_stance("red", str(state.own.id), str(enemy.id), "defend").ok
    assert state.game.opfor_ai_orders_turn == 17
    Coalition.plan_missions(state.red, state.game.conditions.start_time)
    state.commander.assert_not_called()
    assert state.own.stances[enemy.id] is CombatStance.DEFENSIVE


def test_explicitly_clearing_an_empty_ato_counts_as_an_order(state: Any) -> None:
    state.game.coalition_for = lambda _: state.red
    assert service.clear_packages("red").ok
    Coalition.plan_missions(state.red, state.game.conditions.start_time)
    assert state.red.ato.packages == []
    state.commander.assert_not_called()


@pytest.mark.parametrize(
    "result,expected",
    [
        (schemas.OpResult(ok=True), True),
        (schemas.OpResult(ok=False, error="rejected"), False),
        ({"ok": True}, True),
        ({"ok": False}, False),
        ({"error": "rejected"}, False),
        ({"status": "moving"}, True),
        ([], False),
        ([schemas.CreateResult(ok=False, target="target")], False),
        (
            [
                schemas.CreateResult(ok=False, target="first"),
                schemas.CreateResult(ok=True, target="second"),
            ],
            True,
        ),
    ],
)
def test_only_successful_orders_mark_the_turn(
    state: Any, result: Any, expected: bool
) -> None:
    @service.opfor_order
    def order(side: str) -> Any:
        return result

    assert order("red") is result
    assert (state.game.opfor_ai_orders_turn == 17) is expected


def test_exceptions_and_blue_orders_do_not_mark_the_turn(state: Any) -> None:
    @service.opfor_order
    def order(side: str) -> Any:
        raise ValueError("rejected")

    with pytest.raises(service.SideNotAllowedError):
        order("blue")
    with pytest.raises(ValueError):
        order("red")
    assert state.game.opfor_ai_orders_turn is None


def test_reads_and_previews_do_not_mark_the_turn(
    state: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service.views, "build_packages", lambda *_: [])
    monkeypatch.setattr(planner, "validate_plan", lambda *_: schemas.OpResult(ok=True))
    monkeypatch.setattr(
        planner, "evaluate_package", lambda *_: schemas.OpResult(ok=True)
    )
    service.get_packages("red")
    service.validate_plan("red")
    service.evaluate_package("red", {})
    assert state.game.opfor_ai_orders_turn is None
    Coalition.plan_missions(state.red, state.game.conditions.start_time)
    state.commander.assert_not_called()


@pytest.mark.parametrize("marker", [None, 17, 18])
def test_empty_turn_never_runs_the_scripted_commander(state: Any, marker: Any) -> None:
    state.game.opfor_ai_orders_turn = marker
    state.game.turn = 18
    Coalition.plan_missions(state.red, state.game.conditions.start_time)
    assert state.red.ato.packages == []
    assert state.game.opfor_ai_orders_turn == marker
    state.commander.assert_not_called()
    state.scheduler.assert_not_called()


def test_existing_external_plan_is_preserved(state: Any) -> None:
    state.red.ato.packages.append(object())
    packages = list(state.red.ato.packages)
    Coalition.plan_missions(state.red, state.game.conditions.start_time)
    assert state.red.ato.packages == packages
    state.commander.assert_not_called()


def test_legacy_save_preserves_ground_orders_without_planning(state: Any) -> None:
    del state.game.opfor_ai_orders_turn
    Coalition.plan_missions(state.red, state.game.conditions.start_time)
    assert not hasattr(state.game, "opfor_ai_orders_turn")
    assert state.red.ato.packages == []
    assert state.own.stances == {"enemy": CombatStance.DEFENSIVE}
    state.commander.assert_not_called()


@pytest.mark.parametrize("player,enabled", [(Player.BLUE, True), (Player.RED, False)])
def test_scripted_commander_runs_for_native_control(
    state: Any, player: Player, enabled: bool
) -> None:
    state.red.player = player
    state.game.settings.opfor_ai_enabled = enabled
    Coalition.plan_missions(state.red, state.game.conditions.start_time)
    state.commander.assert_called_once_with(state.game, player)
    state.commander.return_value.plan_missions.assert_called_once()
    state.scheduler.return_value.schedule_missions.assert_called_once_with(
        state.game.conditions.start_time
    )


@pytest.mark.parametrize("marker", [None, 0, 17])
def test_order_marker_survives_save_load_and_defaults_for_old_saves(
    monkeypatch: pytest.MonkeyPatch, marker: int | None
) -> None:
    monkeypatch.setattr(Game, "on_load", lambda self: None)
    game = Game.__new__(Game)
    state: dict[str, Any] = {"theater": SimpleNamespace(conflicts=list)}
    if marker is not None:
        state["opfor_ai_orders_turn"] = marker
    game.__setstate__(state)
    assert game.opfor_ai_orders_turn == marker
    assert pickle.loads(pickle.dumps(game)).opfor_ai_orders_turn == marker


def test_external_command_preserves_the_defensive_tank_route(
    state: Any, tmp_path: Path
) -> None:
    del state.game.opfor_ai_orders_turn
    Coalition.plan_missions(state.red, state.game.conditions.start_time)
    state.commander.assert_not_called()

    mission = Mission()
    state.own.position = Point(-50000, 0, mission.terrain)
    group = mission.vehicle_group(
        mission.country("Russia"),
        "Defenders",
        Armor.T_90,
        position=Point(0, 0, mission.terrain),
        group_size=2,
    )
    generator: Any = FlotGenerator.__new__(FlotGenerator)
    generator.mission = mission
    generator.game = SimpleNamespace(settings=SimpleNamespace(perf_moving_units=True))
    generator.conflict = SimpleNamespace(
        theater=SimpleNamespace(is_on_land=lambda _: True)
    )
    generator.wpt_pointaction = PointAction.OffRoad
    generator.plan_action_for_groups(
        state.own.stances["enemy"],
        [(group, SimpleNamespace(role=CombatGroupRole.TANK))],
        [],
        Heading.from_degrees(90),
        state.own,
        SimpleNamespace(),
    )
    output = tmp_path / "defensive-front.miz"
    mission.save(str(output))
    with ZipFile(output) as archive:
        native = loads(archive.read("mission").decode("utf-8"))["mission"]
    country = next(
        country
        for country in native["coalition"]["red"]["country"].values()
        if "vehicle" in country
    )
    native_group = next(iter(country["vehicle"]["group"].values()))
    assert len(native_group["units"]) == 2
    points = native_group["route"]["points"]
    assert len(points) == 3  # Spawn, defensive hold, triggered morale fallback.
    assert points[2]["x"] == pytest.approx(0, abs=1e-6)
    assert points[2]["y"] == pytest.approx(50)
    tasks = points[2]["task"]["params"]["tasks"].values()
    assert any(task["id"] == "Hold" for task in tasks)
    assert max(abs(point["y"]) for point in points.values()) == pytest.approx(2500)
