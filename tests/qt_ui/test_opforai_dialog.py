"""Commander status, animation lifecycle and cancellation."""

from __future__ import annotations

import os
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit, QMessageBox

from game.agent.session import _AiSession
from qt_ui.windows import opforai


@pytest.fixture(scope="module")
def app() -> Any:
    return QApplication.instance() or QApplication([])


def test_animation_runs_only_when_visible_and_active(app: Any) -> None:
    button = opforai.CommanderButton()
    snap = {"active": True, "cancelled": False, "status": "Planning packages"}
    button.set_snapshot(snap)
    assert not button._animation.isActive()
    button.show()
    app.processEvents()
    assert button._animation.isActive()
    normal = button.icon().pixmap(20, 20).toImage()
    button._angle = 180
    button._paint_icon()
    assert button.icon().pixmap(20, 20).toImage() != normal
    button._advance()
    assert button._angle > 0
    button.hide()
    assert not button._animation.isActive()
    button.show()
    snap["active"] = False
    button.set_snapshot(snap)
    assert not button._animation.isActive()
    assert "Idle" in button.text()
    button.close()


def test_live_status_cancel_and_connections(app: Any, monkeypatch: Any) -> None:
    from game.agent import service

    session = _AiSession()
    monkeypatch.setattr(opforai, "AI_SESSION", session)
    monkeypatch.setattr(
        service, "connect_url", lambda: "http://localhost/start?token=test"
    )
    monkeypatch.setattr(service, "mcp_url", lambda: "http://localhost/mcp?token=test")
    dialog = opforai.OpforAiDialog()
    assert not dialog.cancel.isEnabled()
    assert all(field.echoMode() == QLineEdit.EchoMode.Normal for field in dialog.fields)
    assert not dialog.findChildren(QCheckBox)
    assert dialog.fields[0].displayText() == "http://localhost/start?token=test"
    assert dialog.fields[1].displayText() == "http://localhost/mcp?token=test"
    previous_clipboard = app.clipboard().text()
    try:
        dialog.copy_buttons[1].click()
        assert app.clipboard().text() == dialog.fields[1].text()
    finally:
        app.clipboard().setText(previous_clipboard)
    session.touch()
    session.set_status("Planning <CAP> packages")
    dialog.refresh()
    assert dialog.status.toPlainText() == "Planning <CAP> packages"
    assert dialog.cancel.isEnabled()
    count = dialog.activity.count()
    dialog.refresh()
    assert dialog.activity.count() == count
    dialog._cancel()
    assert session.snapshot()["cancelled"]
    assert dialog.state.text() == "CANCEL REQUESTED"
    assert not dialog.cancel.isEnabled()
    dialog.close()


def test_unavailable_connections_disable_copy(app: Any, monkeypatch: Any) -> None:
    from game.agent import service

    def unavailable() -> str:
        raise RuntimeError("Server is not ready")

    monkeypatch.setattr(service, "connect_url", unavailable)
    dialog = opforai.OpforAiDialog()
    assert all(not button.isEnabled() for button in dialog.copy_buttons)
    assert all(not field.text() for field in dialog.fields)
    dialog.close()


@pytest.mark.parametrize(
    "enabled,packages,answer,warns,continues",
    [
        (True, [], QMessageBox.StandardButton.No, True, False),
        (True, [], QMessageBox.StandardButton.Yes, True, True),
        (
            True,
            [SimpleNamespace(flights=[])],
            QMessageBox.StandardButton.No,
            True,
            False,
        ),
        (
            True,
            [SimpleNamespace(flights=[object()])],
            QMessageBox.StandardButton.No,
            False,
            True,
        ),
        (False, [], QMessageBox.StandardButton.No, False, True),
    ],
)
def test_empty_external_ato_launch_warning(
    monkeypatch: Any,
    enabled: bool,
    packages: list[Any],
    answer: QMessageBox.StandardButton,
    warns: bool,
    continues: bool,
) -> None:
    from qt_ui.widgets.QTopPanel import QTopPanel

    panel: Any = SimpleNamespace(
        game=SimpleNamespace(
            settings=SimpleNamespace(opfor_ai_enabled=enabled),
            red=SimpleNamespace(ato=SimpleNamespace(packages=packages)),
        )
    )
    warning = Mock(return_value=answer)
    monkeypatch.setattr(QMessageBox, "warning", warning)
    assert QTopPanel.confirm_empty_opfor_ato(panel) is continues
    assert warning.called is warns
    if warns:
        assert warning.call_args.args[-1] == QMessageBox.StandardButton.No


@pytest.mark.parametrize(
    "answer", [QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No]
)
def test_takeoff_does_not_fill_an_empty_external_ato(
    monkeypatch: Any, answer: QMessageBox.StandardButton
) -> None:
    from game.agent import service, session
    from qt_ui.widgets.QTopPanel import QTopPanel, LuaPluginManager

    red = SimpleNamespace(ato=SimpleNamespace(packages=[]), plan_missions=Mock())
    game = SimpleNamespace(
        settings=SimpleNamespace(opfor_ai_enabled=True),
        red=red,
        ato_has_clients=lambda: False,
        opfor_ai_orders_turn=None,
        turn=17,
        conditions=SimpleNamespace(start_time=datetime(2020, 1, 1)),
        theater=SimpleNamespace(control_points_for=lambda _: []),
    )
    panel: Any = SimpleNamespace(
        game=game,
        confirm_no_client_launch=Mock(return_value=False),
    )
    panel.confirm_empty_opfor_ato = lambda: QTopPanel.confirm_empty_opfor_ato(panel)
    monkeypatch.setattr(service, "_require_game", lambda: game)
    monkeypatch.setattr(session, "AI_SESSION", SimpleNamespace(active=False))
    monkeypatch.setattr(LuaPluginManager, "load_settings", Mock())
    warning = Mock(return_value=answer)
    monkeypatch.setattr(QMessageBox, "warning", warning)
    QTopPanel.launch_mission(panel)
    warning.assert_called_once()
    assert panel.confirm_no_client_launch.called is (
        answer == QMessageBox.StandardButton.Yes
    )
    red.plan_missions.assert_not_called()
    assert red.ato.packages == []
    assert game.opfor_ai_orders_turn is None
