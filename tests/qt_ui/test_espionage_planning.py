from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from PySide6.QtWidgets import QApplication, QCheckBox

from game.ato.airtaaskingorder import AirTaskingOrder
from game.server import EventStream
from game.settings import Settings
from game.settings.settings import ESPIONAGE_PAGE, ESPIONAGE_SECTION
from game.theater import Player
from qt_ui.models import GameModel
from qt_ui.simcontroller import SimController
from qt_ui.widgets.ato import QAirTaskingOrderPanel
from qt_ui.windows.AirWingConfigurationDialog import AirWingConfigurationDialog
from qt_ui.windows.AirWingDialog import AirInventoryView, AirWingTabs
from qt_ui.windows.GameUpdateSignal import GameUpdateSignal
from qt_ui.windows.settings.QSettingsWindow import AutoSettingsGroup, QSettingsWidget


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> QApplication:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    instance = QApplication.instance() or QApplication([])
    assert isinstance(instance, QApplication)
    return instance


def test_toggle_while_planning_opfor_returns_to_own_ato(
    app: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(EventStream, "put_nowait", sent.append)
    game: Any = NS(
        settings=Settings(),
        blue=NS(ato=AirTaskingOrder()),
        red=NS(ato=AirTaskingOrder()),
    )
    model = GameModel(None, SimController(None))
    panel = QAirTaskingOrderPanel(model)
    model.set(game)
    panel.red_ato_checkbox.click()
    assert panel.ato_model is model.red_ato_model
    assert panel.red_ato_checkbox.isChecked()

    def apply() -> None:
        model.set(game)

    group = AutoSettingsGroup(ESPIONAGE_PAGE, ESPIONAGE_SECTION, game, apply)
    checkbox = group.findChild(QCheckBox)
    assert isinstance(checkbox, QCheckBox)
    checkbox.click()
    assert game.settings.espionage_enabled and model.is_ownfor
    assert panel.ato_model is model.ato_model
    assert not panel.red_ato_checkbox.isEnabled()
    assert sent[-1].deselected_flight
    red_flight: Any = NS(blue=Player.RED)
    panel.select_flight_on_map(red_flight)
    assert panel.ato_model is model.ato_model
    assert model.red_ato_model.ato is game.red.ato
    checkbox.click()
    assert panel.red_ato_checkbox.isEnabled()
    assert model.is_ownfor
    panel.close()
    group.close()


def test_map_refresh_is_reversible_and_only_sent_on_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(EventStream, "put_nowait", sent.append)
    monkeypatch.setattr(GameUpdateSignal, "get_instance", lambda: Mock())
    flight = Mock(id=uuid4())
    package = NS(flights=[flight])
    game = NS(
        settings=Settings(),
        red=NS(ato=NS(packages=[package])),
        theater=NS(controlpoints=[]),
        compute_unculled_zones=Mock(),
    )
    widget: Any = NS(game=game, _planning_fog=False)
    game.settings.espionage_enabled = True
    QSettingsWidget._publish_settings_update(widget)
    assert sent[-1].deleted_flights == {flight.id}
    assert sent[-1].updated_supply_routes
    assert not sent[-1].new_flights
    QSettingsWidget._publish_settings_update(widget)
    assert not sent[-1].deleted_flights
    game.settings.espionage_enabled = False
    QSettingsWidget._publish_settings_update(widget)
    assert sent[-1].new_flights == {flight}
    assert not sent[-1].deleted_flights
    assert game.red.ato.packages[0].flights == [flight]


@pytest.mark.parametrize("enabled", [True, False])
def test_espionage_respects_air_wing_cheat_setting(
    app: QApplication, tmp_path: Path, enabled: bool
) -> None:
    from game import persistency
    from game.factions import FACTIONS

    persistency.setup(str(tmp_path), False, 16897)
    blue = NS(
        faction=deepcopy(FACTIONS["USA 2005"]),
        air_wing=NS(size=0, iter_squadrons=lambda: []),
        ato=AirTaskingOrder(),
    )

    def coalition(player: Player) -> Any:
        assert player.is_blue
        return blue

    model = GameModel(None, SimController(None))
    game: Any = NS(
        settings=Settings(espionage_enabled=True, enable_air_wing_adjustments=enabled),
        theater=NS(),
        coalition_for=coalition,
        air_wing_for=lambda player: coalition(player).air_wing,
    )
    model.game = game
    tabs = AirWingTabs(model)
    labels = [tabs.tabText(i) for i in range(tabs.count())]
    assert ("Cheats" in labels) is enabled
    assert "Squadrons OPFOR" not in labels
    assert "Faction OPFOR" not in labels
    tabs.close()


@pytest.mark.parametrize("fog", [True, False])
def test_air_wing_cheat_edits_both_sides_without_replanning(
    app: QApplication, fog: bool
) -> None:
    def coalition(player: Player) -> Mock:
        side = Mock(player=player, game=NS(turn=1))
        side.faction.name = player.name
        side.air_wing = NS(squadrons={}, iter_squadrons=lambda: [])
        return side

    blue, red = coalition(Player.BLUE), coalition(Player.RED)
    game: Any = NS(
        turn=1,
        settings=Settings(espionage_enabled=fog, enable_air_wing_adjustments=True),
        blue=blue,
        red=red,
        coalitions=(blue, red),
        theater=NS(control_points_for=lambda player: []),
    )
    dialog = AirWingConfigurationDialog(game, True, None, cheat=True)
    assert dialog.current.coalition is blue
    assert not dialog.coalition_switch.isHidden()
    red_button = dialog.coalition_switch.group.button(1)
    assert red_button is not None
    red_button.click()
    assert dialog.current.coalition is red
    card = Mock()
    aircraft = Mock()
    dialog.current.cards[aircraft].append(card)
    dialog.accept()
    assert red.air_wing.squadrons[aircraft] == [card.apply.return_value]
    assert aircraft not in blue.air_wing.squadrons
    blue.initialize_turn.assert_not_called()
    red.initialize_turn.assert_not_called()
    assert game.settings.espionage_enabled is fog


def test_inventory_does_not_query_the_red_wing(app: QApplication) -> None:
    def coalition(player: Player) -> Any:
        assert player.is_blue
        return NS(ato=NS(packages=[]), air_wing=NS(iter_squadrons=lambda: []))

    model: Any = NS(
        game=NS(settings=Settings(espionage_enabled=True), coalition_for=coalition)
    )
    inventory = AirInventoryView(model)
    assert not inventory.enemy_info_cb.isEnabled()
    inventory.set_enemy_info(True)
    assert not inventory.enemy_info
    inventory.close()


def test_recon_index_filters_and_opens_snapshot_without_reading_live_units(
    app: QApplication,
) -> None:
    from qt_ui.windows.intel.recon import ReconReports
    from game.espionage import BaseReport, InventoryReport

    cp = NS(id=uuid4(), captured=Player.RED, last_capture_turn=None, name="Harbour")
    unknown = NS(id=uuid4(), captured=Player.RED, name="Unknown")
    report = BaseReport(
        InventoryReport(8, "Reconnaissance", (("Seven · F-5", 3),)),
        InventoryReport(8, "Reconnaissance", (("Truck", 4),)),
    )
    game: Any = NS(
        turn=10,
        settings=Settings(espionage_enabled=True),
        theater=NS(controlpoints=[unknown, cp]),
        base_reports={cp.id: report},
    )
    open_base = Mock()
    pane = ReconReports(game, open_base)
    game.base_reports.clear()
    pane.refresh("")
    assert "infiltrate a spy" in pane.hint.text()
    assert "return to a friendly or neutral base" in pane.hint.text()
    game.base_reports[cp.id] = report
    pane.refresh("other")
    assert not pane.rows.topLevelItemCount()
    pane.refresh("HAR")
    assert pane.rows.topLevelItemCount() == 1
    row = pane.rows.topLevelItem(0)
    assert row is not None
    assert [row.text(i) for i in range(6)] == [
        "Harbour",
        "Turn 8",
        "Stale · 2 turns old",
        "1",
        "3",
        "4",
    ]
    pane.rows.itemActivated.emit(row, 0)
    open_base.assert_called_once_with(cp, "Intel")
    game.base_reports[cp.id] = BaseReport(
        InventoryReport(10, "Reconnaissance", ()),
        InventoryReport(10, "Reconnaissance", ()),
        previous=report,
    )
    pane.refresh("")
    assert pane.rows.topLevelItemCount() == 2
    latest, older = pane.rows.topLevelItem(0), pane.rows.topLevelItem(1)
    assert latest and latest.text(1) == "Turn 10"
    assert older and older.text(1) == "Turn 8"
    game.settings.espionage_enabled = False
    pane.refresh("")
    assert not pane.rows.topLevelItemCount()
    pane.close()


def test_recon_tab_shows_only_awarded_data(app: QApplication) -> None:
    from game.highcommand.orders import HighCommand
    from qt_ui.windows.intel.recon import ReconReports

    command = HighCommand()
    game: Any = NS(
        turn=8,
        settings=Settings(espionage_enabled=True),
        theater=NS(controlpoints=[]),
        high_command=command,
        high_command_for=lambda side: command,
        ato_for=lambda side: NS(packages=[]),
    )
    pane = ReconReports(game, Mock())
    pane.refresh("")
    assert pane.network.isHidden() and pane.plan.isHidden()
    command.intelligence.network_turn = 7
    command.intelligence.network = (("Hill", "EWR", "Networked", "Relay"),)
    command.intelligence.plan_turn = 8
    pane.refresh("relay")
    assert not pane.network.isHidden() and not pane.plan.isHidden()
    assert pane.network.topLevelItemCount() == 1
    game.turn += 1
    pane.refresh("nothing")
    assert pane.plan.isHidden() and not pane.plan.topLevelItemCount()
    assert not pane.network.topLevelItemCount()
    game.settings.espionage_enabled = False
    pane.refresh("")
    assert pane.network.isHidden()
