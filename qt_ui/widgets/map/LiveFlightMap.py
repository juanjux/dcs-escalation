"""Live DCS positions, camera and IMAC controls during a turn."""

from __future__ import annotations

import logging
import lzma
import re
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic

from dcs import Point
from dcs.mapping import LatLng
from dcs.terrain.terrain import Terrain
from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCloseEvent,
    QHideEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QShowEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from shapely import from_wkb
from shapely.errors import GEOSException
from shapely.geometry import MultiPolygon, Polygon

from game import airportdata
from game.dcscamera import (
    CAMERA_RENEW_SECONDS,
    CAMERA_REQUEST_SECONDS,
    CameraRequest,
    CameraSubject,
    DcsCamera,
)
from game.liveflights import (
    STALE_AFTER_SECONDS,
    FlightSnapshot,
    FlightTelemetry,
    LiveFlightSession,
)
from game.theater import ConflictTheater
from game.theater.controlpoint import ControlPointType
from game.utils import meters
from qt_ui.widgets.map.dcschart import ChartLayer, chart_index
from qt_ui.widgets.map.livelabels import (
    LabelControls,
    LabelSpace,
    UnitLabel,
    place_label,
)
from qt_ui.widgets.map.livemunitions import MunitionMarker
from qt_ui.widgets.map.liveroute import (
    FLIGHT,
    PACKAGE,
    FlightRoute,
    UnitMarker,
    map_point,
)

BLUE = QColor("#73bdf8")
RED = QColor("#ee8583")
NEUTRAL = QColor("#a6b0bd")
SEA = QColor("#152735")
LAND = QColor("#2c3a41")
COAST = QColor("#49616a")
IMAC_STATES = {
    "automatic": "IMAC enabled for this flight",
    "manual": "Manual control · IMAC paused",
    "coalition_paused": "IMAC paused for all BLUE flights",
    "player": "Player in control",
    "finished": "IMAC finished for this flight",
    "releasing": "IMAC paused · Releasing current order",
    "stopped": "IMAC stopped",
}
ORDER_NAMES = {
    "rtb": "Return to base",
    "samAvoid": "SAM avoidance",
    "resume": "Resume route",
}
CAMERA_MESSAGES = {
    "following": "Following in DCS.",
    "sent": "Overhead view sent to DCS.",
    "stopped": "Camera released.",
    "restricted": "DCS object export is disabled.",
    "unavailable": "This object or camera view is unavailable in DCS.",
    "expired": "Camera request expired. Try again.",
}
SUBJECT_LABELS = {
    CameraSubject.AIRCRAFT: "Aircraft",
    CameraSubject.GROUND: "Ground units",
    CameraSubject.SHIP: "Ships",
    CameraSubject.BUILDING: "Buildings and statics",
}


@dataclass(frozen=True)
class PendingImacRequest:
    token: str
    group: str
    sent: float


def coastline_land(theater: ConflictTheater) -> Polygon | MultiPolygon | None:
    """Keep geographic water separate from placement and movement restrictions."""
    path = getattr(theater, "landmap_path", None)
    if path is not None:
        coastlines = path.with_name("coastlines.wkb.xz")
        try:
            land = from_wkb(lzma.decompress(coastlines.read_bytes()))
            if isinstance(land, (Polygon, MultiPolygon)) and not land.is_empty:
                return land
        except FileNotFoundError:
            pass
        except (OSError, EOFError, lzma.LZMAError, GEOSException):
            logging.warning(
                "Could not load coastlines from %s", coastlines, exc_info=True
            )

    # Older or custom theaters may only have placement data. Exclusion
    # polygons can cover entire mountain ranges, so only subtract known sea.
    landmap = theater.landmap
    if landmap is None:
        return None
    land = landmap.inclusion_zones - landmap.sea_zones
    return land.simplify(650, preserve_topology=True)


def coastline_path(land: Polygon | MultiPolygon) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    for polygon in land.geoms if isinstance(land, MultiPolygon) else (land,):
        if polygon.is_empty:
            continue
        for ring in (polygon.exterior, *polygon.interiors):
            points = iter(ring.coords)
            path.moveTo(map_point(*next(points)))
            for x, z in points:
                path.lineTo(map_point(x, z))
            path.closeSubpath()
    return path


def airfield_paths(terrain: Terrain) -> tuple[QPainterPath, QPainterPath]:
    """Use the same airport offsets as the kneeboard's runway diagrams."""
    path = QPainterPath()
    parking = QPainterPath()
    imagery = airportdata.load(terrain.name)
    for airport in terrain.airports.values():
        for slot in airport.parking_slots:
            parking.addEllipse(map_point(slot.position.x, slot.position.y), 17, 17)
        entry = imagery.for_airport(airport) if imagery is not None else None
        if entry is None:
            continue
        for runway in entry.runways:
            if runway.status != "active" or not any(
                runway.matches_heading(strip.main.heading, 30)
                for strip in airport.runways
            ):
                continue
            for draw, lat, lng in (
                (path.moveTo, runway.endpoint_a_lat, runway.endpoint_a_lng),
                (path.lineTo, runway.endpoint_b_lat, runway.endpoint_b_lng),
            ):
                point = Point.from_latlng(
                    LatLng(
                        lat - entry.imagery_offset_lat, lng - entry.imagery_offset_lng
                    ),
                    terrain,
                )
                draw(map_point(point.x, point.y))
    return path, parking


class FlightMapView(QGraphicsView):
    flight_clicked = Signal(str)
    zoom_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(SEA)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self._pressed_at = QPointF()

    def wheelEvent(self, event: QWheelEvent) -> None:
        scale = 1.25 if event.angleDelta().y() > 0 else 0.8
        if 0.00005 < self.transform().m11() * scale < 1:
            self.scale(scale, scale)
            self.zoom_changed.emit()
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._pressed_at = event.position()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if (
            event.button() != Qt.MouseButton.LeftButton
            or (event.position() - self._pressed_at).manhattanLength() > 4
        ):
            return
        for item in self.items(event.position().toPoint()):
            group = item.data(0)
            if isinstance(group, str):
                self.flight_clicked.emit(group)
                return
        self.flight_clicked.emit("")


class LiveFlightMap(QWidget):
    def __init__(
        self,
        theater: ConflictTheater,
        session: LiveFlightSession,
        *,
        camera: DcsCamera | None = None,
    ) -> None:
        super().__init__()
        self.theater = theater
        self.session = session
        self.entries = session.entries
        self.camera = camera
        self._camera_installed = camera is not None and camera.installed()
        self._camera_request: CameraRequest | None = None
        self._camera_group: str | None = None
        self._camera_updated = 0.0
        self._camera_pending = False
        self.complete = False
        self.samples: dict[str, FlightTelemetry] = {}
        self.markers: dict[str, UnitMarker] = {}
        self.munitions: dict[int, MunitionMarker] = {}
        self.unit_labels: dict[str, UnitLabel] = {}
        self._displayed: FlightSnapshot | None = None
        self._contacts_stale = True
        self._imac_pending: PendingImacRequest | None = None
        self._imac_error: tuple[str, str] | None = None
        self._initial_view = True

        self.map = FlightMapView()
        self.route = FlightRoute(self.map)
        self.map.flight_clicked.connect(self._select_group)
        self.hide_enemies = QCheckBox("Hide enemy units")
        self.hide_enemies.setChecked(not session.can_show_enemies)
        self.hide_enemies.setEnabled(session.can_show_enemies)
        self.hide_enemies.setToolTip(
            "Hide enemy markers and remove them from the object list. "
            "Realistic CAS contacts require a current report even when unchecked."
            if session.can_show_enemies
            else "Enemy positions are disabled by the campaign map settings."
        )
        self._enemy_bases: list[QGraphicsItem] = []
        self._base_labels: list[QGraphicsRectItem] = []
        self._airfield_detail: QGraphicsPathItem | None = None
        self._overview = self._draw_basemap()
        self.map.setSceneRect(self._overview)

        self.selection = QComboBox()
        self.selection.setAccessibleName("Map selection")
        self.selection.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.selection.setMinimumContentsLength(12)
        self.subject = QComboBox()
        self.subject.setAccessibleName("Object type")
        self.subject.addItem(
            SUBJECT_LABELS[CameraSubject.AIRCRAFT], CameraSubject.AIRCRAFT
        )
        surface_types = {entry.subject for entry in session.surface.values()}
        for kind, caption in SUBJECT_LABELS.items():
            if kind in surface_types:
                self.subject.addItem(caption, kind)
        self._labels = self._visible_labels()
        self._populate_selection()
        self.hide_enemies.toggled.connect(self._visibility_changed)
        self.selection.currentIndexChanged.connect(self._selection_changed)
        self.subject.currentIndexChanged.connect(self._subject_changed)

        self.status = QLabel("Waiting for DCS telemetry")
        self.legend = QLabel()
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self.legend.hide()
        self.status.setProperty("style", "mip-caption")
        self.position_label = QLabel()
        self.altitude_label = QLabel()
        self.order_label = QLabel()
        self.imac_status = QLabel()
        for label in (
            self.status,
            self.position_label,
            self.altitude_label,
            self.order_label,
            self.imac_status,
        ):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)

        reset = QPushButton("Reset map view")
        reset.clicked.connect(self._fit_overview)
        controls = QVBoxLayout()
        controls.setSpacing(12)
        controls.addWidget(self.subject)
        self.subject.setVisible(bool(surface_types))
        controls.addWidget(self.selection)
        controls.addWidget(self.legend)
        controls.addWidget(self.status)
        controls.addWidget(self.position_label)
        controls.addWidget(self.altitude_label)
        controls.addWidget(self.order_label)
        controls.addWidget(self.imac_status)
        self.imac_button = QPushButton()
        self.imac_button.clicked.connect(self._change_imac)
        controls.addWidget(self.imac_button)
        self._refresh_imac()
        if camera is not None:
            self.camera_button = QPushButton()
            self.camera_button.clicked.connect(self._use_camera)
            self.stop_camera_button = QPushButton("Stop following")
            self.stop_camera_button.clicked.connect(self._stop_camera)
            self.camera_status = QLabel()
            self.camera_status.setWordWrap(True)
            self.camera_status.setTextFormat(Qt.TextFormat.PlainText)
            controls.addWidget(self.camera_button)
            controls.addWidget(self.stop_camera_button)
            controls.addWidget(self.camera_status)
            self._refresh_camera()
        controls.addStretch()
        controls.addWidget(self.hide_enemies)
        self.label_controls = LabelControls()
        self.show_munitions = QCheckBox("Munitions")
        self.show_munitions.setToolTip(
            "Show in-flight munitions on every layer. Hover for type, altitude and source."
        )
        self.show_munitions.setChecked(
            bool(self.label_controls.settings.value("showMunitions", True, type=bool))
        )
        self.show_munitions.toggled.connect(self._munitions_changed)
        controls.addWidget(self.show_munitions)
        controls.addLayout(self.label_controls)
        self.label_controls.changed.connect(self._layout_labels)
        self.map.zoom_changed.connect(self._layout_labels)
        self.chart: ChartLayer | None = None
        index = chart_index(theater.terrain.name)
        if index is not None and index.is_file():
            self.chart = ChartLayer(self.map, index)
            self.chart.scale_changed.connect(self._chart_detail)
            self.background = QComboBox()
            self.background.setAccessibleName("Map background")
            self.background.addItems(["Coastlines", "DCS F10 · Chart"])
            self.background.setToolTip(
                "Map background from the local DCS terrain installation"
            )
            self.background.currentIndexChanged.connect(self._background_changed)
            self.chart_status = QLabel()
            self.chart_status.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            self.chart_status.setProperty("style", "mip-caption")
            self.chart_status.setWordWrap(True)
            self.chart.status.connect(self.chart_status.setText)
            controls.addWidget(self.chart_status)
            controls.addWidget(self.background)
        self.fit_route = QPushButton("Fit route")
        self.fit_route.setToolTip(
            "Show the selected aircraft and its full planned route"
        )
        self.fit_route.clicked.connect(self._fit_route)
        self.fit_route.hide()
        self.fit_group = QPushButton("Fit group")
        self.fit_group.setToolTip("Show all visible vehicles in the selected group")
        self.fit_group.clicked.connect(self._fit_group)
        self.fit_group.hide()
        map_buttons = QHBoxLayout()
        map_buttons.addWidget(reset)
        map_buttons.addWidget(self.fit_route)
        map_buttons.addWidget(self.fit_group)
        controls.addLayout(map_buttons)
        sidebar = QWidget()
        sidebar.setMinimumWidth(210)
        sidebar.setMaximumWidth(310)
        sidebar.setLayout(controls)

        layout = QHBoxLayout(self)
        layout.addWidget(self.map, 1)
        layout.addWidget(sidebar)

    def _draw_basemap(self) -> QRectF:
        scene = self.map.scene()
        land = coastline_land(self.theater)
        if land is not None:
            coast_pen = QPen(COAST)
            coast_pen.setCosmetic(True)
            scene.addPath(coastline_path(land), coast_pen, LAND).setZValue(-2)
        bounds = QRectF()
        for base in self.theater.controlpoints:
            if base.cptype is ControlPointType.OFF_MAP:
                continue
            point = map_point(base.position.x, base.position.y)
            bounds = bounds.united(QRectF(point, point).adjusted(-1, -1, 1, 1))
            color = (
                NEUTRAL
                if base.captured.is_neutral
                else (BLUE if base.captured.is_blue else RED)
            )
            dot = scene.addRect(-3, -3, 6, 6, QPen(Qt.PenStyle.NoPen), color)
            dot.setPos(point)
            dot.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            label = scene.addSimpleText(base.name)
            label.setBrush(NEUTRAL)
            badge = QGraphicsRectItem(label.boundingRect().adjusted(-3, -1, 3, 1), dot)
            badge.setPen(QPen(Qt.PenStyle.NoPen))
            label.setParentItem(badge)
            self._base_labels.append(badge)
            if not base.captured.is_blue and not base.captured.is_neutral:
                self._enemy_bases.append(dot)
                dot.setVisible(not self.hide_enemies.isChecked())
        if bounds.isEmpty():
            return QRectF(-100000, -100000, 200000, 200000)
        margin = max(12000.0, bounds.width() * 0.06, bounds.height() * 0.06)
        return bounds.adjusted(-margin, -margin, margin, margin)

    def _background_changed(self, index: int) -> None:
        assert self.chart is not None
        enabled = index == 1
        self.chart.set_enabled(enabled)
        for badge in self._base_labels:
            badge.setBrush(SEA if enabled else Qt.BrushStyle.NoBrush)
        if not enabled:
            self._chart_detail(0)

    def _chart_detail(self, scale: float) -> None:
        # Show airport geometry when the printed symbols grow larger than
        # the runways they represent. All dimensions below are scene meters.
        if self._airfield_detail is None and scale >= 0.02:
            strips, parking = airfield_paths(self.theater.terrain)
            runway = self.map.scene().addPath(strips, QPen(SEA, 65))
            runway.setZValue(-0.5)
            center = QGraphicsPathItem(strips, runway)
            center.setPen(QPen(QColor("white"), 9, Qt.PenStyle.DashLine))
            stands = QGraphicsPathItem(parking, runway)
            stands.setPen(QPen(SEA, 6))
            stands.setBrush(QColor("#ffdd8a"))
            self._airfield_detail = runway
        if self._airfield_detail is not None:
            self._airfield_detail.setVisible(scale >= 0.02)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._initial_view:
            self._initial_view = False
            self._fit_overview()
        if self.chart is not None and self.background.currentIndex() == 1:
            self.chart.set_enabled(True)

    def hideEvent(self, event: QHideEvent) -> None:
        if self.chart is not None:
            self.chart.set_enabled(False)
        super().hideEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._stop_camera()
        super().closeEvent(event)

    def _fit_overview(self) -> None:
        self.map.fitInView(self._overview, Qt.AspectRatioMode.KeepAspectRatio)
        self._layout_labels()

    def _fit_route(self) -> None:
        if self.route.path is None:
            return
        bounds = self.route.path.boundingRect()
        marker = self.markers.get(self.selection.currentData())
        if marker is not None and marker.isVisible():
            bounds = bounds.united(
                QRectF(marker.pos(), marker.pos()).adjusted(-1, -1, 1, 1)
            )
        margin = max(1000, max(bounds.width(), bounds.height()) * 0.08)
        self.map.fitInView(
            bounds.adjusted(-margin, -margin, margin, margin),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        self._layout_labels()

    def _fit_group(self) -> None:
        selected = self.selection.currentData()
        bounds = QRectF()
        for key, marker in self.markers.items():
            if marker.isVisible() and (key == selected or marker.related):
                point = marker.pos()
                bounds = bounds.united(QRectF(point, point).adjusted(-1, -1, 1, 1))
        if bounds.isEmpty():
            return
        # Stay within the map's wheel zoom limit, even for one vehicle.
        viewport = self.map.viewport().size()
        margin = max(
            min(viewport.width(), viewport.height()) / 2,
            max(bounds.width(), bounds.height()) * 0.18,
        )
        self.map.fitInView(
            bounds.adjusted(-margin, -margin, margin, margin),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        self._layout_labels()

    def _select_group(self, group: str) -> None:
        self.selection.setCurrentIndex(max(0, self.selection.findData(group)))

    def _visible_labels(self) -> dict[str, str]:
        labels = {}
        for group, entry in self.entries.items():
            if self.hide_enemies.isChecked() and not entry.blue:
                continue
            if group in self.session.contacts:
                sample = self.samples.get(group)
                if (
                    self._contacts_stale
                    or not sample
                    or not sample.contact
                    or sample.position is None
                ):
                    continue
                labels[group] = f"{entry.label} · {sample.contact}"
            elif entry.subject is CameraSubject.GROUND:
                # Do not list inactive or destroyed vehicles from the mission file.
                sample = self.samples.get(group)
                if sample is not None and sample.position is not None:
                    labels[group] = entry.label
            else:
                labels[group] = entry.label
        return labels

    def _visibility_changed(self) -> None:
        for item in self._enemy_bases:
            item.setVisible(not self.hide_enemies.isChecked())
        self._sync_visibility()

    def _munitions_changed(self, enabled: bool) -> None:
        self.label_controls.settings.setValue("showMunitions", enabled)
        self._refresh_munitions()
        self._layout_labels()

    def _sync_visibility(self) -> None:
        labels = self._visible_labels()
        if self._labels != labels:
            self._labels = labels
            if self._camera_group is not None and self._camera_group not in labels:
                self._stop_camera()
            for group in self.markers.keys() - labels.keys():
                self.unit_labels.pop(group)
                self.map.scene().removeItem(self.markers.pop(group))
            self._populate_selection()
        self._refresh_markers()
        self._refresh_munitions()
        self._show_selection()

    def _populate_selection(self) -> None:
        kind = CameraSubject(self.subject.currentData())
        previous = self.selection.currentData()
        self.selection.blockSignals(True)
        self.selection.clear()
        self.selection.addItem(
            (
                "Select an aircraft"
                if kind is CameraSubject.AIRCRAFT
                else "Select an object"
            ),
            None,
        )
        for group, label in sorted(self._labels.items(), key=lambda row: row[1]):
            if self.entries[group].subject is kind:
                self.selection.addItem(label, group)
        if previous is not None:
            self.selection.setCurrentIndex(max(0, self.selection.findData(previous)))
        self.selection.blockSignals(False)

    def _subject_changed(self) -> None:
        self._populate_selection()
        self._refresh_markers()
        self._show_selection()

    def _selection_changed(self) -> None:
        marker = self.markers.get(self.selection.currentData())
        if marker is not None and marker.isVisible():
            self.map.centerOn(marker)
        self._show_selection()

    def refresh(self) -> None:
        snapshot = self.session.snapshot
        stale = (
            self.complete
            or self.session.last_received is None
            or monotonic() - self.session.last_received >= STALE_AFTER_SECONDS
        )
        if snapshot is not None and (
            snapshot is not self._displayed or stale != self._contacts_stale
        ):
            self._displayed = snapshot
            self._contacts_stale = stale
            self.samples = self.session.map_samples(snapshot)
            self._sync_visibility()

        if self.complete:
            self.status.setText("Mission ended")
        elif self.session.last_received is None:
            self.status.setText("Waiting for DCS telemetry")
        elif stale:
            self.status.setText("Updates paused · showing last DCS sample")
        elif snapshot is not None:
            elapsed = timedelta(seconds=int(snapshot.model_time))
            self.status.setText(f"DCS live · T+{elapsed}")
        self._refresh_imac()
        self._refresh_camera()

    def _refresh_munitions(self) -> None:
        snapshot = self._displayed
        visible: set[int] = set()
        if (
            snapshot is not None
            and self.show_munitions.isChecked()
            and not self._contacts_stale
            and not self.complete
        ):
            for item in snapshot.munitions:
                source = self.session.munition_source(item.group)
                if source is None or (
                    not source.blue and self.hide_enemies.isChecked()
                ):
                    continue
                visible.add(item.id)
                marker = self.munitions.get(item.id)
                if marker is None:
                    marker = MunitionMarker(item, BLUE if source.blue else RED)
                    self.map.scene().addItem(marker)
                    self.munitions[item.id] = marker
                label = (
                    source.group
                    if source.subject is CameraSubject.GROUND
                    else source.name
                )
                marker.update_sample(item, snapshot.model_time, label)
                self._extend_map(marker.pos())
        for key in self.munitions.keys() - visible:
            self.map.scene().removeItem(self.munitions.pop(key))
        self.show_munitions.setText(
            f"Munitions · {len(visible)}" if visible else "Munitions"
        )

    def _refresh_markers(self) -> None:
        kind = CameraSubject(self.subject.currentData())
        for group, marker in self.markers.items():
            sample = self.samples.get(group)
            marker.setVisible(
                self.entries[group].subject is kind
                and sample is not None
                and sample.position is not None
            )
            if marker.vector is not None and (
                not marker.isVisible() or self._contacts_stale
            ):
                marker.vector.reset()
        for group, sample in self.samples.items():
            if (
                group in self._labels
                and sample.position is not None
                and self.entries[group].subject is kind
            ):
                self._move_marker(group, sample)

    def _move_marker(self, group: str, sample: FlightTelemetry) -> None:
        position = sample.position
        assert position is not None
        if group not in self.markers:
            flight = self.entries[group]
            marker = UnitMarker(flight.subject)
            self.map.scene().addItem(marker)
            marker.setData(0, group)
            if marker.vector is not None:
                marker.vector.setData(0, group)
            self.markers[group] = marker
            self.unit_labels[group] = UnitLabel(marker, BLUE if flight.blue else RED)
        marker = self.markers[group]
        marker.setToolTip(self._labels[group])
        point = map_point(position.x, position.z)
        if (
            marker.vector is not None
            and self._displayed is not None
            and not self._contacts_stale
        ):
            marker.vector.observe(point, self._displayed.model_time)
        marker.setPos(point)
        self._extend_map(point)

    def _extend_map(self, point: QPointF) -> None:
        if not self.map.sceneRect().contains(point):
            area = QRectF(point, point).adjusted(-12000, -12000, 12000, 12000)
            self.map.setSceneRect(self.map.sceneRect().united(area))

    def _layout_labels(self) -> None:
        selected = self.selection.currentData()
        mode = self.label_controls.mode.currentData()
        occupied = LabelSpace()
        anchors = {}
        for group in sorted(self.markers, key=lambda g: -self.markers[g].zValue()):
            marker = self.markers[group]
            if marker.isVisible():
                point = self.map.mapFromScene(marker.pos())
                if marker.related or marker.stem is not None:
                    point = marker.separate(point, occupied)
                anchors[group] = point
                if mode != "off" or selected is not None:
                    occupied.reserve(QRect(point, point).adjusted(-8, -8, 8, 8))
        for track in self.munitions.values():
            point = self.map.mapFromScene(track.pos())
            occupied.reserve(QRect(point, point).adjusted(-7, -7, 7, 7))
            track.vector.reserve(point, occupied)
        for group, anchor in anchors.items():
            vector = self.markers[group].vector
            if vector is not None:
                vector.reserve(anchor, occupied)
        self.route.layout(occupied)
        # Reserve space for the selected object first, then units, then bases.
        for group in anchors:
            badge = self.unit_labels[group]
            if mode == "off" or (mode == "selected" and group != selected):
                badge.hide()
                continue
            title, plan = self.label_controls.lines(
                self.entries[group], self.samples[group], self._labels[group]
            )
            if not title and not plan:
                badge.hide()
                continue
            badge.update_text(title, plan, group == selected)
            place_label(badge, anchors[group], occupied, selected=group == selected)
            if self.markers[group].related and badge.isVisible():
                badge.setPos(badge.pos() + self.markers[group].rect().center())
        selected_sample = self.samples.get(selected)
        for track in self.munitions.values():
            if (
                mode == "all"
                or (
                    mode == "selected"
                    and selected_sample
                    and selected_sample.group == track.source_group
                )
            ) and self.label_controls.fields["name"].isChecked():
                place_label(track.badge, self.map.mapFromScene(track.pos()), occupied)
            else:
                track.badge.hide()
        bases = mode == "all" and self.label_controls.fields["bases"].isChecked()
        for base in self._base_labels:
            dot = base.parentItem()
            if bases and dot.isVisible():
                place_label(base, self.map.mapFromScene(dot.pos()), occupied)
            else:
                base.hide()

    def _show_selection(self) -> None:
        group = self.selection.currentData()
        flight = self.entries.get(group)
        self.route.select(
            flight if flight and flight.subject is CameraSubject.AIRCRAFT else None
        )
        self.fit_route.setVisible(self.route.path is not None)
        ground_group = (
            flight.group if flight and flight.subject is CameraSubject.GROUND else ""
        )
        self.fit_group.setVisible(bool(ground_group))
        package = flight.package_id if flight else None
        self.legend.setVisible(
            package is not None or ground_group in self.session.member_keys
        )
        if flight and flight.package_id is not None:
            self.legend.setText(
                f'<font color="{FLIGHT[flight.blue].name()}">●</font> Same flight'
                f' &nbsp; <font color="{PACKAGE[flight.blue].name()}">●</font> Same package'
            )
        elif flight and ground_group in self.session.member_keys:
            self.legend.setText(
                f'<font color="{FLIGHT[flight.blue].name()}">■</font> Same ground group'
            )
        for name, marker in self.markers.items():
            selected = name == group
            entry = self.entries[name]
            color = BLUE if entry.blue else RED
            related = (
                not selected
                and flight is not None
                and flight.blue == entry.blue
                and flight.subject is entry.subject
                and (
                    (package is not None and package == entry.package_id)
                    or (bool(ground_group) and ground_group == entry.group)
                )
            )
            if related and flight is not None:
                color = (FLIGHT if entry.group == flight.group else PACKAGE)[entry.blue]
            marker.related = related
            marker.setBrush(color)
            if marker.vector is not None:
                marker.vector.setPen(QPen(color, 2))
            self.unit_labels[name].title.setBrush(
                color.lighter(145) if color == PACKAGE[entry.blue] else color
            )
            marker.setPen(QPen(QColor("#ffffff") if selected else SEA, 2))
            marker.setZValue(4 if selected else 3 if related else 2)
        self._layout_labels()

        self.selection.setToolTip(self._labels.get(group, ""))
        self.position_label.clear()
        self.altitude_label.clear()
        self.order_label.clear()
        self._refresh_imac()
        self._refresh_camera()
        if flight is None:
            return
        sample = self.samples.get(group)
        if sample is not None and sample.position is not None:
            pos = sample.position
            coords = Point(pos.x, pos.z, self.theater.terrain).latlng()
            ns = "N" if coords.lat >= 0 else "S"
            ew = "E" if coords.lng >= 0 else "W"
            caption = "Last reported position\n" if sample.contact else "Position  "
            self.position_label.setText(
                f"{caption}{abs(coords.lat):.4f}° {ns}  {abs(coords.lng):.4f}° {ew}"
            )
            if flight.subject is CameraSubject.AIRCRAFT:
                self.altitude_label.setText(
                    f"Altitude  {meters(pos.y).feet:,.0f} ft MSL"
                )
            elif ground_group:
                self.order_label.setText(f"{flight.name}\n{ground_group}")
        else:
            self.position_label.setText("Position unavailable")

        if sample is not None and sample.order is not None:
            order = sample.order
            kind = ORDER_NAMES.get(
                order.kind, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", order.kind).capitalize()
            )
            issued = timedelta(seconds=int(order.time))
            self.order_label.setText(
                f"Last IMAC order  {kind} · T+{issued}\n{order.reason}"
            )
        elif flight.subject is CameraSubject.AIRCRAFT:
            self.order_label.setText("No IMAC order recorded")

    def _change_imac(self) -> None:
        sample = self.samples.get(self.selection.currentData())
        if (
            self.complete
            or self._imac_pending is not None
            or sample is None
            or sample.imac_control not in ("automatic", "manual")
        ):
            return
        group = sample.group
        pause = sample.imac_control == "automatic"
        self._imac_error = None
        try:
            token = self.session.request_imac(group, "pause" if pause else "resume")
            self._imac_pending = PendingImacRequest(token, group, monotonic())
        except (OSError, ValueError) as error:
            self._imac_error = group, str(error)
        self._refresh_imac()

    def _refresh_imac(self) -> None:
        snapshot = self._displayed
        request = self._imac_pending
        if request is not None:
            receipt = snapshot.control_ack if snapshot is not None else None
            if self.complete:
                self._imac_pending = None
            elif receipt is not None and receipt.token == request.token:
                if not receipt.applied:
                    self._imac_error = request.group, "DCS declined the change."
                self._imac_pending = None
            elif monotonic() - request.sent >= STALE_AFTER_SECONDS:
                self._imac_error = request.group, "DCS did not confirm the change."
                self._imac_pending = None

        sample = self.samples.get(self.selection.currentData())
        group = sample.group if sample else ""
        entry = self.session.flights.get(group)
        mode = sample.imac_control if sample and entry and entry.blue else None
        label = IMAC_STATES.get(mode or "", "")
        self.imac_button.setVisible(
            mode in ("automatic", "manual") and not self.complete
        )
        pending = self._imac_pending
        if pending and pending.group == group:
            label += "\nWaiting for DCS confirmation…"
        elif self._imac_error and self._imac_error[0] == group:
            label += "\n" + self._imac_error[1]
        self.imac_status.setVisible(bool(label))
        self.imac_status.setText(label.strip())
        self.imac_button.setText("Resume IMAC" if mode == "manual" else "Pause IMAC")
        self.imac_button.setToolTip(
            "Allow IMAC to issue orders to this flight again."
            if mode == "manual"
            else "Release IMAC orders for this flight. Give manual orders in DCS via F10."
        )
        self.imac_button.setEnabled(
            not self.complete
            and pending is None
            and mode in ("automatic", "manual")
            and sample is not None
            and sample.position is not None
            and snapshot is not None
            and snapshot.control_available
        )

    def _camera_target(self) -> FlightTelemetry | None:
        received = self.session.last_received
        if (
            self.complete
            or received is None
            or monotonic() - received >= STALE_AFTER_SECONDS
        ):
            return None
        sample = self.samples.get(self.selection.currentData())
        if sample is not None and sample.group in self.session.contacts:
            return None
        if sample is not None and sample.position is not None and sample.unit_name:
            return sample
        return None

    def _use_camera(self) -> None:
        if self.camera is None:
            return
        try:
            if not self._camera_installed:
                self.camera.install()
                self._camera_installed = True
                self.camera_status.setText(
                    "Camera support installed. Reload the DCS mission to activate it."
                )
            elif (target := self._camera_target()) is not None and target.unit_name:
                subject = self.entries[target.group].subject
                position = target.position
                self._camera_request = self.camera.request(
                    target.unit_name,
                    target.unit_id,
                    subject,
                    (
                        (position.x, position.y, position.z)
                        if position is not None and subject is CameraSubject.BUILDING
                        else None
                    ),
                )
                self._camera_updated = monotonic()
                self._camera_group = self.selection.currentData()
                self._camera_pending = True
                self.camera_status.setText("Waiting for DCS camera…")
        except (OSError, ValueError) as error:
            self.camera_status.setText(str(error))
        self._refresh_camera()

    def _refresh_camera(self) -> None:
        if self.camera is None:
            return
        if self.complete:
            self._release_camera()
        elif self._camera_request is not None:
            self._poll_camera(self._camera_request)
        if not self._camera_installed:
            self.camera_button.setText("Set up DCS camera")
            self.camera_button.setToolTip(
                "Add Escalation's camera hook to your DCS Saved Games profile."
            )
        elif self.subject.currentData() == CameraSubject.BUILDING:
            self.camera_button.setText("View from above in DCS")
            self.camera_button.setToolTip("Show the selected object from above.")
        else:
            self.camera_button.setText("Follow in DCS")
            self.camera_button.setToolTip(
                "Follow the selected unit. Use the DCS camera controls to orbit it."
            )
        target = self._camera_target()
        request = self._camera_request
        self.camera_button.setEnabled(
            not self.complete
            and not self._camera_pending
            and (
                not self._camera_installed
                or (
                    target is not None
                    and (request is None or request.unit_name != target.unit_name)
                )
            )
        )
        self.stop_camera_button.setVisible(
            request is not None and request.subject is not CameraSubject.BUILDING
        )

    def _poll_camera(self, request: CameraRequest) -> None:
        assert self.camera is not None
        status = self.camera.response(request)
        elapsed = monotonic() - self._camera_updated
        if status == "following":
            self._camera_pending = False
            self.camera_status.setText(CAMERA_MESSAGES[status])
            if elapsed >= CAMERA_RENEW_SECONDS:
                try:
                    if not self.camera.renew(request):
                        self._release_camera("Camera released.")
                except OSError as error:
                    self._release_camera(str(error))
                self._camera_updated = monotonic()
        elif status is not None and status in CAMERA_MESSAGES:
            self._release_camera(CAMERA_MESSAGES[status])
        elif elapsed >= CAMERA_REQUEST_SECONDS:
            self._release_camera("DCS did not respond. Reload the mission if needed.")

    def _release_camera(self, status: str = "Camera released.") -> None:
        request = self._camera_request
        self._camera_request = None
        self._camera_group = None
        self._camera_pending = False
        if self.camera is not None and request is not None:
            try:
                self.camera.stop(request)
            except OSError:
                status = "Stopping camera. The request will expire shortly."
            self.camera_status.setText(status)

    def _stop_camera(self) -> None:
        self._release_camera()
        self._refresh_camera()
