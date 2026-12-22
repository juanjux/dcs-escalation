import os
import struct
import time
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import cast
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from dcs.terrain import Kola
from PySide6.QtCore import QRectF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from game.liveflights import FlightSnapshot, LiveFlightSession, MonitoredFlight
from game.theater import ConflictTheater
from qt_ui.widgets.map.dcschart import DcsChart, chart_index, read_tiles
from qt_ui.widgets.map.LiveFlightMap import LiveFlightMap, airfield_paths, map_point


def texture(color: int) -> bytes:
    """Synthetic DXT5, with a green first mip to distinguish it from level 0."""
    header = bytearray(128)
    struct.pack_into(
        "<4s7I", header, 0, b"DDS ", 124, 0xA1007, 1024, 1024, 1024**2, 0, 11
    )
    struct.pack_into("<II4s", header, 76, 32, 4, b"DXT5")
    data = bytes(header)
    for level in range(11):
        size = max(4, 1024 >> level)
        block = struct.pack("<QHHI", 255, 0x07E0 if level == 1 else color, 0, 0)
        data += block * (size**2 // 16)
    return data


@pytest.fixture
def chart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(
        "qt_ui.liberation_install.get_dcs_install_directory", lambda: str(tmp_path)
    )
    index = chart_index("Kola")
    assert index is not None
    index.parent.mkdir(parents=True)
    data = bytes(36) + b"landscape5::sup5File"
    with ZipFile(index.with_suffix(".zip"), "w", ZIP_DEFLATED) as archive:
        for size, name, color in [
            (32768, b"detail.tif", 0xF800),
            (65536, b"region.tif", 0x001F),
        ]:
            data += struct.pack("<6f", 0, 0, -32768, size, 0, -32768 + size)
            data += (
                bytes(166)
                + b"colorTexture"
                + bytes(8)
                + struct.pack("<I", len(name))
                + name
            )
            archive.writestr(name.decode().upper() + ".dds", texture(color))
    index.write_bytes(data)
    return index


def test_dcs_axes_levels_coverage_and_mip_cache(chart: Path) -> None:
    reader = DcsChart(chart)
    detail, region = read_tiles(chart)
    assert detail.rect == QRectF(-32768, -32768, 32768, 32768)
    assert region.rect == QRectF(-32768, -65536, 65536, 65536)
    image = reader.render(region.rect, 1 / 64, Event())
    assert image.pixelColor(10, 990).name() == "#0000ff"
    # Zoom in across the edge of the detailed chart. Fill the east from
    # the regional chart without painting over the detailed western half.
    area = QRectF(-512, -1024, 1024, 1024)
    image = reader.render(area, 1 / 32, Event())
    assert image.pixelColor(5, 16).name() == "#ff0000"
    assert image.pixelColor(25, 16).name() == "#0000ff"
    image = reader.render(region.rect, 1 / 128, Event())
    assert image.pixelColor(10, 10).name() == "#00ff00"
    chart.with_suffix(".zip").unlink()
    assert reader.render(region.rect, 1 / 128, Event()) == image
    assert reader.render(QRectF(100000, 0, 100, 100), 1, Event()).isNull()
    cancelled = Event()
    cancelled.set()
    assert reader.render(region.rect, 1 / 128, cancelled).isNull()


def test_missing_or_unrecognized_chart(chart: Path) -> None:
    assert (
        chart_index("SinaiMap")
        == chart.parents[2] / "Sinai/RasterCharts/rasterCharts.sup5"
    )
    chart.with_suffix(".zip").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="No compatible"):
        read_tiles(chart)
    chart.write_bytes(b"unrecognized")
    with pytest.raises(ValueError, match="Unsupported"):
        read_tiles(chart)


def test_chart_toggle_keeps_view_and_selectable_telemetry(
    chart: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(
        "game.liveflights._candidate_state_dirs", lambda: [chart.parent]
    )
    session = LiveFlightSession()
    session.flights = {"Test": MonitoredFlight("Test", True)}
    session.snapshot = FlightSnapshot.model_validate(
        {
            "mission_id": session.id,
            "model_time": 1,
            "flights": [
                {"group": "Test", "position": {"x": 5000, "y": 3048, "z": -5000}}
            ],
        }
    )
    terrain = Kola()
    theater = cast(
        ConflictTheater,
        SimpleNamespace(terrain=terrain, landmap=None, controlpoints=[]),
    )
    view = LiveFlightMap(theater, session)
    view.resize(960, 600)
    view.show()
    app.processEvents()
    view.refresh()
    assert view.chart is not None
    assert view.background.currentIndex() == 0
    transform = view.map.viewportTransform()
    # Cancel an in-flight load and request the very same viewport again.
    view.background.setCurrentIndex(1)
    view.background.setCurrentIndex(0)
    view.background.setCurrentIndex(1)
    deadline = time.monotonic() + 5
    while view.chart.item.pixmap().isNull() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert not view.chart.item.pixmap().isNull()
    assert view.map.viewportTransform() == transform
    QTest.mouseClick(
        view.map.viewport(),
        Qt.MouseButton.LeftButton,
        pos=view.map.mapFromScene(map_point(5000, -5000)),
    )
    view.background.setCurrentIndex(0)
    assert view.chart.item.pixmap().isNull()
    assert view.selection.currentData() == "Test"
    assert "10,000 ft" in view.altitude_label.text()
    view.close()

    chart.unlink()
    without_chart = LiveFlightMap(theater, session)
    assert without_chart.chart is None
    without_chart.refresh()
    assert without_chart.markers["Test"].isVisible()
    without_chart.close()


def test_airfield_geometry_uses_dcs_coordinates() -> None:
    terrain = Kola()
    strips, parking = airfield_paths(terrain)
    kallax = terrain.airports["Kallax"]
    stand = kallax.parking_slots[0].position
    assert parking.contains(map_point(stand.x, stand.y))
    center = map_point(kallax.position.x, kallax.position.y)
    assert strips.intersects(QRectF(center, center).adjusted(-100, -100, 100, 100))
