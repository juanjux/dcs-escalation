"""Site repairs publish once and do not rebuild closed location windows."""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any, Iterator
from unittest.mock import Mock
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from qt_ui.windows.GameUpdateSignal import GameUpdateSignal
from qt_ui.windows.groundobject import QGroundObjectMenu as menu
from game.theater.player import Player


def _drain(app: Any) -> None:
    # Deliver queued signals and then their coalesced zero-interval timer.
    for _ in range(3):
        app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def location(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(menu.EVENT_ICONS, "capture", QIcon())
    monkeypatch.setattr(GameUpdateSignal, "instance", None)
    signal = GameUpdateSignal()
    updates: list[Any] = []
    signal.gameupdated.connect(updates.append)
    events: list[Any] = []
    monkeypatch.setattr(menu.EventStream, "put_nowait", events.append)
    builds: list[Any] = []
    monkeypatch.setattr(
        menu.QGroundObjectMenu, "_build", lambda window: builds.append(window)
    )
    game = SimpleNamespace(
        blue=SimpleNamespace(budget=100),
        settings=SimpleNamespace(ground_object_repair_turns=2, building_repair_turns=2),
        theater=SimpleNamespace(iads_network=SimpleNamespace(update_tgo=Mock())),
        ato_for=lambda **kwargs: SimpleNamespace(packages=[]),
        get_destroyed_units=lambda: [],
    )
    units = [
        SimpleNamespace(
            id=index,
            unit_name=f"unit-{index}",
            alive=False,
            repairable=True,
            repair_turns_remaining=None,
            unit_type=SimpleNamespace(price=2),
        )
        for index in range(4)
    ]
    cp: Any = SimpleNamespace(name="Base", captured=Player.BLUE)
    site = Mock(
        spec=menu.BuildingGroundObject,
        id=uuid4(),
        obj_name="Site",
        control_point=cp,
        units=units,
        statics=units,
    )
    site.repair_cost.return_value = 2
    model: Any = SimpleNamespace(game=game)
    windows = []

    def create() -> Any:
        window = menu.QGroundObjectMenu(None, site, cp, model)
        windows.append(window)
        window.show()
        _drain(app)
        return window

    window = create()
    builds.clear()
    yield SimpleNamespace(
        app=app,
        signal=signal,
        updates=updates,
        events=events,
        builds=builds,
        game=game,
        units=units,
        cp=cp,
        site=site,
        model=model,
        window=window,
        create=create,
    )
    for window in windows:
        if shiboken6.isValid(window):
            window.close()
    _drain(app)


@pytest.mark.parametrize("building", [False, True])
@pytest.mark.parametrize("turns", [0, 2])
def test_individual_repair_publishes_and_rebuilds_once(
    location: Any, building: bool, turns: int
) -> None:
    state = location
    state.game.settings.ground_object_repair_turns = turns
    state.game.settings.building_repair_turns = turns
    repair = state.window._repair_building if building else state.window._repair_unit
    repair(state.units[0], 2)
    _drain(state.app)

    assert state.game.blue.budget == 98
    assert state.units[0].alive == (turns == 0)
    assert state.units[0].repair_turns_remaining == (turns or None)
    assert state.updates == [state.game]
    assert len(state.events) == 1
    assert state.site in state.events[0].updated_tgos
    state.game.theater.iads_network.update_tgo.assert_called_once_with(
        state.site, state.events[0]
    )
    assert state.builds == [state.window]


@pytest.mark.parametrize("building", [False, True])
@pytest.mark.parametrize("budget, count", [(100, 4), (5, 2)])
def test_bulk_repair_publishes_once_for_the_whole_affordable_batch(
    location: Any, building: bool, budget: int, count: int
) -> None:
    state = location
    state.game.blue.budget = budget
    repair = (
        state.window._repair_all_buildings if building else state.window._repair_all
    )
    repair()
    _drain(state.app)

    assert state.game.blue.budget == budget - count * 2
    assert sum(unit.repair_turns_remaining == 2 for unit in state.units) == count
    assert state.updates == [state.game]
    assert len(state.events) == 1
    assert state.builds == [state.window]


def test_movement_and_game_notifications_share_one_refresh(location: Any) -> None:
    state = location
    new_cp = SimpleNamespace(name="Destination")
    state.site.control_point = new_cp
    state.signal.ground_movements_changed.emit()
    state.signal.updateGame(state.game)
    state.signal.ground_movements_changed.emit()
    _drain(state.app)

    assert state.window.cp is new_cp
    assert state.builds == [state.window]


def test_cancel_building_work_refunds_once_and_refreshes(location: Any) -> None:
    state = location
    state.window._repair_building(state.units[0], 2)
    _drain(state.app)
    state.events.clear()
    state.updates.clear()
    state.builds.clear()
    # Changing the current repair price must not change the receipt.
    state.site.repair_cost.return_value = 20
    state.window._cancel_building_repair(state.units[0])
    _drain(state.app)
    assert state.game.blue.budget == 100
    assert not state.units[0].alive
    assert state.units[0].repair_turns_remaining is None
    assert len(state.events) == 1
    assert state.updates == [state.game]
    assert state.builds == [state.window]
    state.window._cancel_building_repair(state.units[0])
    assert state.game.blue.budget == 100
    assert len(state.events) == 1


def test_cancel_all_building_work_refunds_the_paid_batch(location: Any) -> None:
    state = location
    state.window._repair_all_buildings()
    state.window._cancel_all_building_repairs()
    _drain(state.app)
    assert state.game.blue.budget == 100
    assert all(unit.repair_turns_remaining is None for unit in state.units)
    assert all(not unit.alive for unit in state.units)


def test_cancel_unit_work_refunds_once_and_refreshes(location: Any) -> None:
    state = location
    state.window._repair_unit(state.units[0], 2)
    _drain(state.app)
    state.events.clear()
    state.updates.clear()
    state.builds.clear()
    state.units[0].unit_type.price = 20
    state.window._cancel_unit_repair(state.units[0])
    _drain(state.app)
    assert state.game.blue.budget == 100
    assert not state.units[0].alive
    assert state.units[0].repair_turns_remaining is None
    assert len(state.events) == 1
    assert state.updates == [state.game]
    assert state.builds == [state.window]
    state.window._cancel_unit_repair(state.units[0])
    assert state.game.blue.budget == 100
    assert len(state.events) == 1


def test_cancel_all_legacy_unit_repairs_refunds_per_unit(location: Any) -> None:
    state = location
    state.game.blue.budget = 92
    for unit in state.units:
        unit.repair_turns_remaining = 1
    state.window._cancel_all_unit_repairs()
    _drain(state.app)
    assert state.game.blue.budget == 100
    assert all(unit.repair_turns_remaining is None for unit in state.units)


def test_unit_cancel_ignores_a_stale_callback_after_capture(location: Any) -> None:
    state = location
    state.window._repair_unit(state.units[0], 2)
    state.cp.captured = Player.RED
    state.window._cancel_unit_repair(state.units[0])
    assert state.game.blue.budget == 98
    assert state.units[0].repair_turns_remaining == 2


def test_stale_building_callbacks_cannot_modify_a_captured_site(location: Any) -> None:
    state = location
    state.window._repair_building(state.units[0], 2)
    state.cp.captured = Player.RED
    state.window._cancel_building_repair(state.units[0])
    state.window._repair_building(state.units[1], 2)
    assert state.game.blue.budget == 98
    assert state.units[0].repair_turns_remaining == 2
    assert state.units[1].repair_turns_remaining is None


def test_hidden_window_refreshes_only_when_shown_again(location: Any) -> None:
    state = location
    state.window.hide()
    state.signal.updateGame(state.game)
    _drain(state.app)
    assert state.builds == []
    state.window.show()
    _drain(state.app)
    assert state.builds == [state.window]


def test_closed_windows_are_deleted_and_do_not_rebuild(location: Any) -> None:
    state = location
    closed = [state.create() for _ in range(5)]
    state.builds.clear()
    for window in closed:
        window.close()
    # Queue an update before deferred deletion, as well as after it.
    state.signal.updateGame(state.game)
    _drain(state.app)
    assert all(not shiboken6.isValid(window) for window in closed)
    assert state.builds == [state.window]
    state.builds.clear()
    state.signal.updateGame(state.game)
    _drain(state.app)
    assert state.builds == [state.window]


@pytest.mark.parametrize("replacement", [None, SimpleNamespace()])
def test_campaign_unload_or_replacement_closes_the_window(
    location: Any, replacement: Any
) -> None:
    state = location
    state.model.game = replacement
    state.signal.updateGame(replacement)
    _drain(state.app)
    assert not shiboken6.isValid(state.window)
    assert state.builds == []


def test_campaign_change_between_notification_and_timer_is_safe(location: Any) -> None:
    state = location
    state.window._refresh_movement()
    state.model.game = None
    _drain(state.app)
    assert not shiboken6.isValid(state.window)
    assert state.builds == []


@pytest.mark.parametrize("generallm_enabled", [False, True])
def test_repair_of_opfor_target_respects_the_planner(
    location: Any, generallm_enabled: bool
) -> None:
    state = location
    state.game.settings.opfor_ai_enabled = generallm_enabled
    target_package = SimpleNamespace(target=state.site)
    other_package = SimpleNamespace(target=object())
    packages = [target_package, other_package]
    state.game.ato_for = lambda **kwargs: SimpleNamespace(packages=packages)
    state.game.initialize_turn = Mock(
        side_effect=lambda events, **sides: packages.clear()
    )
    state.window._repair_unit(state.units[0], 2)
    _drain(state.app)

    if generallm_enabled:
        state.game.initialize_turn.assert_not_called()
        assert packages == [target_package, other_package]
    else:
        state.game.initialize_turn.assert_called_once_with(
            state.events[0], for_red=True, for_blue=False
        )
    assert state.units[0].repair_turns_remaining == 2
    assert state.site in state.events[0].updated_tgos
    assert state.updates == [state.game]
    assert state.builds == [state.window]
