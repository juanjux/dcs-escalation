import os
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from dcs.terrain import Kola
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from game.dcscamera import CameraSubject, DcsCamera
from game.liveflights import FlightSnapshot, LiveFlightSession, MonitoredFlight
from game.theater import ConflictTheater
from qt_ui.widgets.map.LiveFlightMap import LiveFlightMap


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
