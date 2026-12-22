"""Local DCS F10 raster charts in the live map's east/south scene coordinates."""

from __future__ import annotations

import logging
import re
import struct
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from io import BytesIO
from pathlib import Path
from threading import Event
from zipfile import BadZipFile, ZipFile

from PIL import Image
from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap, QRegion, QTransform
from PySide6.QtWidgets import QGraphicsPixmapItem, QGraphicsView

from qt_ui import liberation_install


def chart_index(terrain: str) -> Path | None:
    try:
        install = liberation_install.get_dcs_install_directory()
    except NameError:  # Standalone viewers can run without initialized preferences.
        return None
    if not install:
        return None
    directory = {"SinaiMap": "Sinai", "MarianaIslandsWWII": "MarianasWWII"}.get(
        terrain, terrain
    )
    return (
        Path(install)
        / "Mods"
        / "terrains"
        / directory
        / "RasterCharts"
        / "rasterCharts.sup5"
    )


@dataclass(frozen=True)
class Tile:
    archive: Path
    name: str
    west: float
    north: float
    span: int

    @property
    def rect(self) -> QRectF:
        return QRectF(self.west, -self.north, self.span, self.span)


def read_tiles(index: Path) -> list[Tile]:
    """Match the chart material's texture names to local DDS archive members."""
    data = index.read_bytes()
    if data[36:56] != b"landscape5::sup5File":
        raise ValueError("Unsupported DCS chart index")
    textures: dict[str, tuple[Path, str]] = {}
    for path in index.parent.rglob("*.zip"):
        try:
            with ZipFile(path) as archive:
                for name in archive.namelist():
                    textures[name.lower()] = path, name
        except (BadZipFile, OSError):
            logging.warning("Could not read DCS chart archive %s", path)

    tiles = []
    # In a SUP5 RasterChart record the local bounding box is six floats
    # (min/max XYZ), 214 bytes before the colorTexture filename. Tile names
    # and grid origins vary between terrains and even between zoom levels.
    for match in re.finditer(rb"colorTexture.{12}([\w.-]+\.tif)", data, re.S | re.I):
        offset = match.start(1) - 214
        source = textures.get(match[1].decode("ascii").lower() + ".dds")
        if offset < 0 or source is None:
            continue
        south, _, west, north, _, east = struct.unpack_from("<6f", data, offset)
        span = north - south
        if 1024 <= span <= 1048576 and span == east - west:
            tiles.append(Tile(*source, west, north, int(span)))
    if not tiles:
        raise ValueError("No compatible DCS chart tiles")
    return sorted(tiles, key=lambda tile: tile.span)


def _decode(data: bytes, size: int) -> QImage:
    # DCS stores a full mip chain in each 1024² DXT5 texture. At overview
    # scale decode just the requested mip instead of millions of extra pixels.
    if data[:4] != b"DDS " or struct.unpack_from("<II", data, 12) != (1024, 1024):
        raise ValueError("Unexpected chart texture")
    if (
        size < 1024
        and data[84:88] == b"DXT5"
        and struct.unpack_from("<I", data, 28)[0] >= 11
    ):
        header = bytearray(data[:128])
        struct.pack_into("<5I", header, 12, size, size, size * size, 0, 1)
        # DXT5 uses 16 bytes per 4x4 block, i.e. one byte per pixel.
        offset = 128 + (1024**2 - size**2) * 4 // 3
        data = bytes(header) + data[offset : offset + size**2]
    with Image.open(BytesIO(data), formats=["DDS"]) as image:
        rgba = image.convert("RGBA")
        return QImage(
            rgba.tobytes(), rgba.width, rgba.height, QImage.Format.Format_RGBA8888
        ).copy()


class DcsChart:
    """One reader per view, used serially on a worker thread."""

    CACHE_BYTES = 64 * 1024 * 1024

    def __init__(self, index: Path) -> None:
        self.index = index
        self.tiles: list[Tile] = []
        self._cache: OrderedDict[tuple[Tile, int], QImage] = OrderedDict()
        self._bytes = 0

    def _image(
        self, tile: Tile, pixels: int, archives: dict[Path, ZipFile], stack: ExitStack
    ) -> QImage:
        size = min(1024, max(16, 1 << (pixels - 1).bit_length()))
        key = tile, size
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        if tile.archive not in archives:
            archives[tile.archive] = stack.enter_context(ZipFile(tile.archive))
        archive = archives[tile.archive]
        if archive.getinfo(tile.name).file_size > 8 * 1024 * 1024:
            raise ValueError("Unexpected chart texture size")
        image = _decode(archive.read(tile.name), size)
        self._cache[key] = image
        self._bytes += image.sizeInBytes()
        while self._bytes > self.CACHE_BYTES:
            self._bytes -= self._cache.popitem(last=False)[1].sizeInBytes()
        return image

    def render(self, area: QRectF, scale: float, cancel: Event) -> QImage:
        if not self.tiles:
            self.tiles = read_tiles(self.index)
        # Cap the backing store even on multi-monitor setups.
        scale = min(scale, 4096 / max(area.width(), area.height()))
        canvas = QImage(
            max(1, round(area.width() * scale)),
            max(1, round(area.height() * scale)),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        canvas.fill(Qt.GlobalColor.transparent)
        remaining = QRegion(canvas.rect())
        visible = [t for t in self.tiles if t.rect.intersects(area)]
        if not visible:
            return QImage()
        # Prefer the coarsest chart with at least one source pixel per screen
        # pixel. Coarser charts fill any gaps outside detailed coverage.
        level = max(
            (t.span for t in visible if t.span * scale <= 1024), default=visible[0].span
        )
        archives: dict[Path, ZipFile] = {}
        with ExitStack() as stack, QPainter(canvas) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            for tile in visible:
                if cancel.is_set() or remaining.isEmpty():
                    break
                if tile.span < level:
                    continue
                rect = tile.rect.translated(-area.topLeft())
                target = QRectF(
                    rect.topLeft() * scale, rect.bottomRight() * scale
                ).toRect()
                if not remaining.intersects(target):
                    continue
                try:
                    image = self._image(tile, target.width(), archives, stack)
                except (OSError, ValueError, BadZipFile, KeyError, struct.error):
                    logging.warning(
                        "Unreadable DCS chart tile %s", tile.name, exc_info=True
                    )
                    continue
                painter.setClipRegion(remaining)
                painter.drawImage(target, image)
                remaining -= QRegion(target)
        if cancel.is_set():
            return QImage()
        if remaining == QRegion(canvas.rect()):
            raise ValueError("No readable DCS chart tiles in view")
        return canvas


class ChartLayer(QObject):
    """Keep the previous chart georeferenced while a new viewport loads."""

    status = Signal(str)
    scale_changed = Signal(float)

    def __init__(self, view: QGraphicsView, index: Path) -> None:
        super().__init__(view)
        self.view = view
        self.chart = DcsChart(index)
        self.item = QGraphicsPixmapItem()
        self.item.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)
        self.item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.item.setZValue(-1)
        view.scene().addItem(self.item)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="DCS chart")
        self._cancel = Event()
        self._pending: Future[QImage] | None = None
        self._area = QRectF()
        self._scale = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._update)
        self.destroyed.connect(
            partial(self._worker.shutdown, False, cancel_futures=True)
        )

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            self._timer.start()
            self._update()
        else:
            self._timer.stop()
            self._cancel.set()
            self._area = QRectF()
            self._scale = 0.0
            self.item.setPixmap(QPixmap())
            self.status.emit("")

    def _update(self) -> None:
        if not self.view.isVisible():
            return
        area = self.view.mapToScene(self.view.viewport().rect()).boundingRect()
        scale = self.view.transform().m11()
        if area.isEmpty() or scale <= 0:
            return
        if area != self._area or scale != self._scale or self._cancel.is_set():
            self._cancel.set()
            if self._pending is not None and not self._pending.done():
                return
            if scale != self._scale:
                self.scale_changed.emit(scale)
                self.item.setOpacity(max(0.22, min(0.82, 0.022 / scale)))
            self._area, self._scale = area, scale
            self._cancel = Event()
            self._pending = self._worker.submit(
                self.chart.render, area, scale, self._cancel
            )
            self.status.emit("Loading DCS chart…")
            return
        if self._pending is None or not self._pending.done():
            return
        pending, self._pending = self._pending, None
        try:
            image = pending.result()
        except Exception:
            logging.exception("Could not display DCS chart %s", self.chart.index)
            self.item.setPixmap(QPixmap())
            self.status.emit("Chart unavailable · showing coastlines")
            return
        self.item.setPixmap(QPixmap.fromImage(image))
        if image.isNull():
            self.status.emit("Outside chart coverage")
            return
        self.item.setPos(area.topLeft())
        self.item.setTransform(
            QTransform.fromScale(
                area.width() / image.width(), area.height() / image.height()
            )
        )
        self.status.emit("")
