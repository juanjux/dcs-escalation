import json
import os
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from typing import cast

import pytest
from dcs import Mission
from dcs.terrain import Kola
from dcs.vehicles import AirDefence
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from game.ato.flighttype import FlightType
from game.dcscamera import CameraSubject, DcsCamera
from game.liveflights import FlightSnapshot, LiveFlightSession, MonitoredFlight, Views
from game.missiongenerator.aircraft.flightdata import FlightData
from game.theater import ConflictTheater
from game.theater.controlpoint import ControlPointType
from game.theater.player import Player
from qt_ui.widgets.map.LiveFlightMap import BLUE, RED, LiveFlightMap
from qt_ui.widgets.map.liveroute import FLIGHT, PACKAGE


@pytest.fixture(autouse=True)
def isolate_label_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "qt_ui.widgets.map.livelabels.app_settings",
        lambda: QSettings(str(tmp_path / "labels.ini"), QSettings.Format.IniFormat),
    )


@pytest.mark.parametrize("side", [Player.BLUE, Player.RED])
def test_selecting_a_wingman_shows_the_native_route_and_its_own_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, side: Player
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    target = SimpleNamespace(name="Airfield")
    package = SimpleNamespace(target=target)
    points = [
        SimpleNamespace(name=name, position=SimpleNamespace(x=x, y=y))
        for name, x, y in (("START", 0, 0), ("NAV", 10000, 20000), ("LAND", 0, 0))
    ]
    formation = SimpleNamespace(
        name="Pair",
        units=[SimpleNamespace(name=name) for name in ("Lead", "Wing")],
        points=points,
    )
    country = SimpleNamespace(plane_group=[formation], helicopter_group=[])
    mission = cast(
        Mission,
        SimpleNamespace(coalition={"side": SimpleNamespace(countries={1: country})}),
    )
    flights = [
        cast(
            FlightData,
            SimpleNamespace(
                group_name=group,
                callsign=group,
                custom_name=None,
                friendly=side,
                aircraft_type=SimpleNamespace(dcs_id="C-130"),
                flight_type=FlightType.TRANSPORT,
                package=package if group != "Other" else SimpleNamespace(target=target),
            ),
        )
        for group in ("Pair", "Support", "Other")
    ]
    session = LiveFlightSession()
    session.register(flights, Views.All, mission)
    wing = session.member_keys["Pair"]["Wing"]
    theater = cast(
        ConflictTheater, SimpleNamespace(terrain=Kola(), landmap=None, controlpoints=[])
    )
    view = LiveFlightMap(theater, session)
    view.resize(1200, 750)
    view.show()
    app.processEvents()
    session.snapshot = FlightSnapshot.model_validate(
        {
            "mission_id": session.id,
            "model_time": 1,
            "flights": [
                {
                    "group": group,
                    "unit_name": unit,
                    "unit_id": i,
                    "position": {"x": 0, "z": 0, "y": i * 3048},
                }
                for i, (group, unit) in enumerate(
                    (
                        ("Pair", "Lead"),
                        ("Pair", "Wing"),
                        ("Support", "Third"),
                        ("Other", "Fourth"),
                    ),
                    1,
                )
            ],
        }
    )
    session.last_received = monotonic()
    view.refresh()
    view.selection.setCurrentIndex(view.selection.findData("Pair"))
    assert view.markers[wing].stem is not None
    marker = view.markers[wing]
    assert marker.vector is not None and marker.vector.pos() == marker.rect().center()
    QTest.mouseClick(
        view.map.viewport(),
        Qt.MouseButton.LeftButton,
        pos=view.map.mapFromScene(marker.pos()) + marker.rect().center().toPoint(),
    )
    assert view.selection.currentData() == wing
    assert view.selection.currentText().startswith("Pair-2")
    assert "20,000 ft" in view.altitude_label.text()
    assert view._camera_target() == session.snapshot.flights[1]
    overlay = view.route.path
    assert overlay is not None and len(view.route.numbers) == 2
    path = overlay.path()
    assert path.elementCount() == 3
    assert path.elementAt(1).x == 20000 and path.elementAt(1).y == -10000
    assert view.route.numbers[1].parentItem().scenePos() == QPointF(20000, -10000)
    assert view.fit_route.isVisible()
    view.fit_route.click()
    for badge in view.route.numbers:
        pos = view.map.mapFromScene(badge.parentItem().scenePos())
        assert view.map.viewport().rect().contains(pos)
    assert view.markers["Pair"].brush().color() == FLIGHT[side.is_blue]
    assert view.markers["Support"].brush().color() == PACKAGE[side.is_blue]
    assert view.markers["Other"].brush().color() == (BLUE if side.is_blue else RED)
    session.snapshot = session.snapshot.model_copy(
        update={"flights": session.snapshot.flights[1:]}
    )
    view.refresh()
    assert not view.markers["Pair"].isVisible()
    assert view.selection.currentData() == wing and view.markers[wing].isVisible()
    if side.is_blue:
        view.selection.setCurrentIndex(0)
        assert view.markers["Support"].brush().color() == BLUE
    else:
        view.hide_enemies.click()
        assert not view.markers and view.selection.currentData() is None
        session.register(flights, Views.Allies, mission)
        assert not session.member_keys and not session.entries
    assert not view.legend.isVisible() and view.route.path is None
    assert not view.fit_route.isVisible()
    assert overlay.scene() is None
    view.close()


def test_label_fields_use_the_ato_and_remember_display_preferences(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    session = LiveFlightSession()
    session.register(
        [
            cast(
                FlightData,
                SimpleNamespace(
                    group_name="DCS SEAD",
                    callsign="Dodge 9",
                    custom_name="Viper · Nine",
                    friendly=Player.BLUE,
                    aircraft_type=SimpleNamespace(dcs_id="F-16C_50"),
                    flight_type=FlightType.DEAD,
                    package=SimpleNamespace(target=SimpleNamespace(name="INSECT")),
                ),
            )
        ],
        Views.All,
    )
    session.flights["Ford"] = MonitoredFlight("Ford", True)
    theater = cast(
        ConflictTheater, SimpleNamespace(terrain=Kola(), landmap=None, controlpoints=[])
    )
    view = LiveFlightMap(theater, session)
    view.resize(1200, 700)
    view.show()
    app.processEvents()
    session.snapshot = FlightSnapshot.model_validate(
        {
            "mission_id": session.id,
            "model_time": 10,
            "flights": [
                {"group": group, "position": {"x": 0, "y": 3048, "z": 0}}
                for group in session.flights
            ],
        }
    )
    view.refresh()
    badge = view.unit_labels["DCS SEAD"]
    other = view.unit_labels["Ford"]
    assert badge.title.text() == "Viper · Nine · F-16C 50 · 10,000 ft"
    assert badge.plan.text() == "DEAD · INSECT"
    assert badge.isVisible() and other.isVisible()
    assert (
        not badge.rect()
        .translated(badge.pos())
        .intersects(other.rect().translated(other.pos()))
    )
    marker = view.markers["DCS SEAD"]
    QTest.mouseClick(
        view.map.viewport(),
        Qt.MouseButton.LeftButton,
        pos=view.map.mapFromScene(marker.pos())
        + (badge.pos() + badge.rect().center()).toPoint(),
    )
    assert view.selection.currentData() == "DCS SEAD"
    controls = view.label_controls
    controls.mode.setCurrentIndex(controls.mode.findData("selected"))
    assert badge.isVisible() and not other.isVisible()
    controls.fields["target"].click()
    assert badge.plan.text() == "DEAD"
    controls.fields["mission"].click()
    assert not badge.plan.isVisible()
    controls.fields["target"].click()
    assert badge.plan.text() == "INSECT"
    for field in ("name", "aircraft", "altitude"):
        controls.fields[field].click()
    assert not badge.title.isVisible() and badge.plan.isVisible()
    controls.mode.setCurrentIndex(controls.mode.findData("off"))
    assert marker.isVisible() and not badge.isVisible()
    assert view.selection.currentText() == "Viper · Nine · DEAD · INSECT"
    controls.settings.sync()
    view.close()
    restored = LiveFlightMap(theater, session)
    assert restored.label_controls.mode.currentData() == "off"
    assert not restored.label_controls.fields["mission"].isChecked()
    assert restored.label_controls.fields["target"].isChecked()
    restored.close()


def test_fog_hides_enemies_and_releases_the_camera(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    session = LiveFlightSession()
    session.flights = {
        "Blue": MonitoredFlight("Blue", True),
        "Red": MonitoredFlight("Red", False),
    }
    session.surface = {"Ship": MonitoredFlight("Ship", False, CameraSubject.SHIP)}
    base = SimpleNamespace(
        name="Red base",
        position=SimpleNamespace(x=1000, y=1000),
        cptype=ControlPointType.AIRBASE,
        captured=Player.RED,
    )
    theater = cast(
        ConflictTheater,
        SimpleNamespace(terrain=Kola(), landmap=None, controlpoints=[base]),
    )
    camera = DcsCamera(tmp_path)
    camera.install()
    view = LiveFlightMap(theater, session, camera=camera)
    view.show()
    app.processEvents()
    session.paths[0].write_text(
        json.dumps(
            {
                "mission_id": session.id,
                "model_time": 10,
                "flights": [
                    {
                        "group": g,
                        "unit_name": g,
                        "unit_id": i,
                        "position": {"x": 1000, "y": 500, "z": 5000},
                    }
                    for i, g in enumerate(session.entries, 1)
                ],
            }
        ),
        encoding="utf-8",
    )
    session.poll()
    view.refresh()
    view.selection.setCurrentIndex(view.selection.findData("Red"))
    view.camera_button.click()
    assert camera.request_file.exists()
    view.hide_enemies.click()
    assert not camera.request_file.exists()
    assert view.selection.currentData() is None
    assert view.selection.findData("Red") == -1
    assert not view.selection.toolTip() and not view.position_label.text()
    assert set(view.markers) == {"Blue"}
    assert set(view.unit_labels) == {"Blue"}
    assert all(not item.isVisible() for item in view._enemy_bases)
    assert not view._base_labels[0].isVisible()
    view.subject.setCurrentIndex(view.subject.findData(CameraSubject.SHIP))
    assert view.selection.findData("Ship") == -1
    assert "Ship" not in view.markers
    view.hide_enemies.click()
    assert view.markers["Ship"].isVisible()
    assert view.unit_labels["Ship"].isVisible()
    view.subject.setCurrentIndex(0)
    assert not view.unit_labels["Ship"].isVisible()
    view.selection.setCurrentIndex(view.selection.findData("Blue"))
    view.hide_enemies.click()
    assert view.selection.currentData() == "Blue"
    view.close()

    session.can_show_enemies = False
    restricted = LiveFlightMap(theater, session)
    restricted.refresh()
    assert (
        restricted.hide_enemies.isChecked() and not restricted.hide_enemies.isEnabled()
    )
    assert restricted.selection.findData("Red") == -1
    restricted.close()


def test_aircraft_vectors_follow_horizontal_motion_in_simulation_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    monkeypatch.setattr("qt_ui.widgets.map.LiveFlightMap.monotonic", lambda: 100)
    theater = cast(
        ConflictTheater, SimpleNamespace(terrain=Kola(), landmap=None, controlpoints=[])
    )
    session = LiveFlightSession()
    session.flights = {"Pair": MonitoredFlight("Ford", True)}
    session.last_received = 100
    view = LiveFlightMap(theater, session)
    view.show()
    app.processEvents()

    def observe(t: int, x: int, z: int) -> None:
        session.snapshot = FlightSnapshot.model_validate(
            {
                "mission_id": session.id,
                "model_time": t,
                "flights": [
                    {"group": "Pair", "position": {"x": x, "y": t * 100, "z": z}}
                ],
            }
        )
        view.refresh()

    observe(1, 0, 0)
    marker = view.markers["Pair"]
    assert not marker.path().contains(QPointF(5, 5))
    vector = marker.vector
    assert vector is not None and not vector.isVisible()
    observe(2, 0, 100)
    assert vector.isVisible() and vector.line().x2() > 0
    slow = vector.line().length()
    view.map.scale(2, 2)
    observe(6, 400, 100)
    assert vector.line().y2() == -slow and vector.line().x2() == 0
    observe(7, 400, -300)
    assert vector.line().x2() < -slow
    observe(7, 400, -300)
    assert vector.isVisible() and vector.line().x2() < -slow
    observe(8, 400, -300)
    assert not vector.isVisible()  # Vertical movement only.
    observe(9, 400, -500)
    assert vector.isVisible()
    session.last_received = 90
    view.refresh()
    assert marker.isVisible() and not vector.isVisible()
    session.last_received = 100
    observe(12, 400, -1100)
    assert not vector.isVisible()
    observe(13, 400, -1300)
    assert vector.isVisible()
    observe(1, 0, 0)
    assert not vector.isVisible()
    observe(2, 0, 10000)
    assert vector.line().length() == 80
    view.complete = True
    view.refresh()
    assert not vector.isVisible()
    view.close()


def test_munitions_overlay_respects_selection_layers_visibility_and_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    monkeypatch.setattr("qt_ui.widgets.map.LiveFlightMap.monotonic", lambda: 100)
    theater = cast(
        ConflictTheater, SimpleNamespace(terrain=Kola(), landmap=None, controlpoints=[])
    )
    session = LiveFlightSession()
    session.flights = {"Pair": MonitoredFlight("Ford", True)}
    session.surface = {
        "Site": MonitoredFlight("Vehicle", False, CameraSubject.GROUND, group="Site"),
        "Front": MonitoredFlight("Contact 42", False, CameraSubject.GROUND),
    }
    session.contacts = {"Front": 42}
    view = LiveFlightMap(theater, session)
    view.resize(1200, 750)
    view.show()
    app.processEvents()
    view.map.scale(50, 50)
    session.last_received = 100
    session.snapshot = FlightSnapshot.model_validate(
        {
            "mission_id": session.id,
            "model_time": 10,
            "flights": [
                {"group": "Pair", "position": {"x": 0, "y": 1200, "z": 0}},
                {
                    "group": "Front",
                    "contact": "Truck",
                    "position": {"x": 0, "y": 0, "z": 10},
                },
            ],
            "munitions": [
                {
                    "id": i,
                    "group": group,
                    "kind": kind,
                    "name": "weapons.example.Test_1",
                    "position": {"x": i * 5000, "y": 3048, "z": 2000},
                }
                for i, (group, kind) in enumerate(
                    [("Pair", "Bomb"), ("Site", "Missile"), ("Front", "Rocket")], 1
                )
            ],
        }
    )
    view.refresh()
    assert set(view.munitions) == {1, 2}
    bomb, missile = view.munitions.values()
    assert bomb.brush().color() == BLUE and missile.brush().color() == RED
    assert bomb.pos() == QPointF(2000, -5000)
    assert "10,000 ft" in bomb.toolTip() and "Test-1" in bomb.toolTip()
    assert not missile.vector.isVisible()
    view.selection.setCurrentIndex(view.selection.findData("Pair"))
    view.label_controls.mode.setCurrentIndex(1)
    assert bomb.badge.isVisible() and not missile.badge.isVisible()
    view.label_controls.mode.setCurrentIndex(2)
    assert not bomb.badge.isVisible() and bomb.isVisible()
    view.subject.setCurrentIndex(view.subject.findData(CameraSubject.GROUND))
    assert view.munitions == {1: bomb, 2: missile}
    session.snapshot = session.snapshot.model_copy(deep=True)
    session.snapshot.model_time = 12
    session.snapshot.munitions[0].position.x += 200
    session.snapshot.munitions[1].position.z = 5000
    view.refresh()
    assert missile.vector.isVisible() and missile.vector.line().x2() > 0
    assert bomb.vector.isVisible() and bomb.vector.line().y2() < 0
    assert missile.vector.line().length() > bomb.vector.line().length()
    view.hide_enemies.click()
    assert set(view.munitions) == {1} and missile.scene() is None
    assert view.show_munitions.text() == "Munitions · 1"
    view.show_munitions.click()
    assert not view.munitions and bomb.scene() is None
    view.show_munitions.click()
    assert set(view.munitions) == {1}
    session.last_received = 90
    view.refresh()
    assert not view.munitions
    session.last_received = 100
    view.refresh()
    assert set(view.munitions) == {1}
    last = session.snapshot
    session.snapshot = session.snapshot.model_copy(update={"munitions": []})
    view.refresh()
    assert not view.munitions
    session.snapshot = last
    view.refresh()
    assert set(view.munitions) == {1}
    view.complete = True
    view.refresh()
    assert not view.munitions
    view.close()


def test_ground_components_keep_their_own_position_camera_and_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    mission = Mission()
    position = mission.terrain.airports["Batumi"].position
    site = mission.vehicle_group(
        mission.country("Russia"), "Site", AirDefence.Kub_1S91_str, position
    )
    site.add_unit(mission.vehicle("Launcher", AirDefence.Kub_2P25_ln))
    session = LiveFlightSession()
    session.register_surface(mission, Views.All, None)
    key = session.member_keys["Site"]["Launcher"]
    theater = cast(
        ConflictTheater,
        SimpleNamespace(terrain=mission.terrain, landmap=None, controlpoints=[]),
    )
    view = LiveFlightMap(theater, session)
    view.resize(1200, 750)
    view.subject.setCurrentIndex(view.subject.findData(CameraSubject.GROUND))
    view.show()
    app.processEvents()
    assert view.selection.count() == 1
    session.snapshot = FlightSnapshot.model_validate(
        {
            "mission_id": session.id,
            "model_time": 1,
            "flights": [
                {
                    "group": "Site",
                    "unit_name": unit.name,
                    "unit_id": unit.id,
                    "position": {"x": 0, "z": i * 10, "y": 2},
                }
                for i, unit in enumerate(site.units)
            ],
        }
    )
    session.last_received = monotonic()
    view.refresh()
    assert view.selection.count() == 3
    view.selection.setCurrentIndex(view.selection.findData(key))
    assert view.markers[key].pos() == QPointF(10, 0)
    assert view.markers["Site"].brush().color() == FLIGHT[False]
    assert view._camera_target() == session.snapshot.flights[1]
    assert AirDefence.Kub_2P25_ln.id in view.unit_labels[key].title.text()
    assert view.unit_labels[key].plan.text() == "Site"
    assert view.fit_group.isVisible() and not view.fit_route.isVisible()
    radar = view.markers["Site"]
    assert radar.vector is None
    assert radar.path().contains(radar.rect().center() + QPointF(5, 5))
    QTest.mouseClick(
        view.map.viewport(),
        Qt.MouseButton.LeftButton,
        pos=view.map.mapFromScene(radar.pos())
        + radar.rect().center().toPoint()
        + QPoint(5, 5),
    )
    assert view.selection.currentData() == "Site"
    view.selection.setCurrentIndex(view.selection.findData(key))
    view.fit_group.click()
    for marker in view.markers.values():
        assert view.map.viewport().rect().contains(view.map.mapFromScene(marker.pos()))
    assert view.map.transform().m11() <= 1
    session.snapshot = session.snapshot.model_copy(
        update={"flights": session.snapshot.flights[1:]}
    )
    view.refresh()
    assert list(view.markers) == [key] and view.selection.currentData() == key
    assert view.selection.currentText().endswith("#2")
    assert view._camera_target() == session.snapshot.flights[0]
    view.hide_enemies.click()
    assert view.selection.count() == 1 and not view.markers
    assert not view.fit_group.isVisible() and not view.legend.isVisible()
    assert not view.order_label.text() and view._camera_target() is None
    view.close()


def test_only_fresh_realistic_cas_reports_appear_in_the_ground_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    monkeypatch.setattr("qt_ui.widgets.map.LiveFlightMap.monotonic", lambda: 100)
    session = LiveFlightSession()
    session.surface = {
        "Secret": MonitoredFlight("Contact 42", False, CameraSubject.GROUND)
    }
    session.contacts = {"Secret": 42}
    theater = cast(
        ConflictTheater, SimpleNamespace(terrain=Kola(), landmap=None, controlpoints=[])
    )
    camera = DcsCamera(tmp_path)
    camera.install()
    view = LiveFlightMap(theater, session, camera=camera)
    view.show()
    app.processEvents()
    view.subject.setCurrentIndex(view.subject.findData(CameraSubject.GROUND))
    assert view.selection.count() == 1
    session.last_received = 100
    session.snapshot = FlightSnapshot.model_validate(
        {
            "mission_id": session.id,
            "model_time": 10,
            "flights": [
                {
                    "group": "Secret",
                    "contact": "Truck",
                    "position": {"x": 1000, "y": 500, "z": 5000},
                }
            ],
        }
    )
    view.refresh()
    view.selection.setCurrentIndex(1)
    assert view.selection.currentText() == "Contact 42 · Truck"
    assert "Last reported" in view.position_label.text()
    assert not view.camera_button.isEnabled()
    assert view.markers["Secret"].toolTip() == view.selection.currentText()
    assert view.markers["Secret"].path().contains(QPointF(5, 5))
    assert view.unit_labels["Secret"].title.text() == "Contact 42 · Truck"
    session.last_received = 90
    view.refresh()
    assert view.selection.count() == 1 and not view.markers
    assert not view.unit_labels
    session.last_received = 100
    view.refresh()
    assert view.selection.count() == 2
    view.selection.setCurrentIndex(1)
    session.snapshot = session.snapshot.model_copy(update={"flights": []})
    view.refresh()
    assert not view.markers and not view.position_label.text()
    assert view.selection.count() == 1 and not view.selection.toolTip()
    view.close()


def test_selecting_a_live_marker_shows_altitude_and_imac_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    session = LiveFlightSession()
    session.flights = {"Dodge 1": MonitoredFlight("Dodge 1 · Ferry", True)}
    session.surface = {
        "Hangar": MonitoredFlight("Hangar", True, CameraSubject.BUILDING)
    }
    theater = cast(
        ConflictTheater,
        SimpleNamespace(terrain=Kola(), landmap=None, controlpoints=[]),
    )
    camera = DcsCamera(tmp_path)
    camera.install()
    live_map = LiveFlightMap(theater, session, camera=camera)
    live_map.resize(1000, 700)
    live_map.show()
    app.processEvents()

    snapshot = FlightSnapshot.model_validate(
        {
            "mission_id": session.id,
            "model_time": 10,
            "flights": [
                {
                    "group": "Dodge 1",
                    "position": {"x": 3000, "y": 3048, "z": 5000},
                    "unit_name": "Dodge 11",
                    "unit_id": 42,
                    "order": {"kind": "rtb", "reason": "BINGO", "time": 8},
                },
                {
                    "group": "Hangar",
                    "position": {"x": 1800, "y": 123, "z": 3600},
                    "unit_name": "Hangar",
                },
            ],
        }
    )
    path = session.paths[0]
    path.write_text(snapshot.model_dump_json(), encoding="utf-8")
    session.poll()
    live_map.refresh()
    marker = live_map.markers["Dodge 1"]
    QTest.mouseClick(
        live_map.map.viewport(),
        Qt.MouseButton.LeftButton,
        pos=live_map.map.mapFromScene(marker.pos()),
    )
    assert live_map.selection.currentData() == "Dodge 1"
    assert "Position" in live_map.position_label.text()
    assert "10,000 ft MSL" in live_map.altitude_label.text()
    assert "Return to base · T+0:00:08\nBINGO" in live_map.order_label.text()
    assert not live_map.imac_button.isVisible()
    assert live_map.camera_button.isEnabled()
    live_map.camera_button.click()
    token, _, _, unit_id, subject, name, _ = camera.request_file.read_text(
        "utf-8"
    ).splitlines()
    assert (unit_id, subject, name) == ("42", "aircraft", "Dodge 11")
    assert not live_map.camera_button.isEnabled()
    camera.response_file.write_text(f"{token}\nfollowing\n", encoding="ascii")
    live_map.refresh()
    assert live_map.camera_status.text() == "Following in DCS."
    assert live_map.stop_camera_button.isVisible()
    live_map.stop_camera_button.click()
    assert not camera.request_file.exists()

    pos = snapshot.flights[0].position
    assert pos is not None
    pos.x += 999
    stamp = path.stat().st_mtime + 2
    path.write_text(snapshot.model_dump_json(), encoding="utf-8")
    os.utime(path, (stamp, stamp))
    session.poll()
    live_map.refresh()
    assert marker.pos().y() == -3999

    snapshot.flights[0].position = None
    path.write_text(snapshot.model_dump_json(), encoding="utf-8")
    os.utime(path, (stamp + 2, stamp + 2))
    session.poll()
    live_map.refresh()
    assert not marker.isVisible()
    assert live_map.position_label.text() == "Position unavailable"
    assert "BINGO" in live_map.order_label.text()
    assert not live_map.camera_button.isEnabled()

    live_map.subject.setCurrentIndex(live_map.subject.findData(CameraSubject.BUILDING))
    live_map.selection.setCurrentIndex(live_map.selection.findData("Hangar"))
    assert live_map.markers["Hangar"].isVisible()
    assert not live_map.order_label.text()
    assert live_map.camera_button.text() == "View from above in DCS"
    live_map.camera_button.click()
    assert camera.request_file.read_text("utf-8").splitlines()[4:] == [
        "building",
        "Hangar",
        "1800.000,123.000,3600.000",
    ]
    live_map.close()


def test_imac_control_waits_for_dcs_even_when_selection_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    clock = 100
    monkeypatch.setattr("game.liveflights.time", lambda: clock)
    monkeypatch.setattr("qt_ui.widgets.map.LiveFlightMap.monotonic", lambda: clock)
    session = LiveFlightSession()
    session.flights = {
        name: MonitoredFlight(name, name != "Red") for name in ("One", "Two", "Red")
    }
    theater = cast(
        ConflictTheater,
        SimpleNamespace(terrain=Kola(), landmap=None, controlpoints=[]),
    )
    view = LiveFlightMap(theater, session)
    view.show()
    app.processEvents()
    path = session.paths[0]
    request = path.with_suffix(".imac.json")

    def update(mode: str, ack: str | None = None) -> None:
        nonlocal clock
        clock += 2
        snapshot = {
            "mission_id": session.id,
            "model_time": clock,
            "control_stamp": clock,
            "control_ack": {"token": ack, "applied": True} if ack else None,
            "flights": [
                {
                    "group": name,
                    "position": {"x": 3000, "y": 3048, "z": 5000},
                    "imac_control": mode if name == "One" else "automatic",
                }
                for name in session.flights
            ],
        }
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        os.utime(path, (clock, clock))
        assert session.poll() is not None
        view.refresh()

    update("automatic")
    view.selection.setCurrentIndex(view.selection.findData("One"))
    assert view.imac_button.isVisible()
    assert view.imac_button.text() == "Pause IMAC"
    view.imac_button.click()
    data = json.loads(request.read_bytes())
    assert data["action"] == "pause" and data["group"] == "One"
    assert "Waiting for DCS" in view.imac_status.text()
    assert "Manual control" not in view.imac_status.text()
    view.selection.setCurrentIndex(view.selection.findData("Two"))
    assert not view.imac_button.isEnabled()
    update("manual", data["token"])
    assert view.imac_button.isEnabled()
    assert view.imac_button.text() == "Pause IMAC"
    view.selection.setCurrentIndex(view.selection.findData("One"))
    assert view.imac_button.text() == "Resume IMAC"
    assert "Manual control" in view.imac_status.text()
    view.imac_button.click()
    assert json.loads(request.read_bytes())["action"] == "resume"
    clock += 10
    view.refresh()
    assert "did not confirm" in view.imac_status.text()
    assert not view.imac_button.isEnabled()
    update("coalition_paused")
    assert "all BLUE flights" in view.imac_status.text()
    assert not view.imac_button.isVisible()
    view.selection.setCurrentIndex(view.selection.findData("Red"))
    assert not view.imac_button.isVisible()
    view.selection.setCurrentIndex(view.selection.findData("Two"))
    assert view.imac_button.isVisible()
    view.complete = True
    view.refresh()
    assert not view.imac_button.isVisible()
    view.close()
