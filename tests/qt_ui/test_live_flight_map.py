import os
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from dcs.terrain import Kola
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from game.dcscamera import DcsCamera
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
                }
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
    token, _, unit_id, name = camera.request_file.read_text("utf-8").splitlines()
    assert (unit_id, name) == ("42", "Dodge 11")
    assert not live_map.camera_button.isEnabled()
    camera.response_file.write_text(f"{token}\nsent\n", encoding="ascii")
    live_map.refresh()
    assert live_map.camera_status.text() == "Camera sent to DCS."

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
    live_map.close()
