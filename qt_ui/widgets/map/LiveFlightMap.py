"""A native, read-only view of the aircraft reported by DCS during a turn."""

from __future__ import annotations

import re
from datetime import timedelta
from time import monotonic

from dcs import Point
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QShowEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QComboBox,
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shapely.geometry import MultiPolygon, Polygon

from game.dcscamera import CAMERA_REQUEST_SECONDS, DcsCamera
from game.liveflights import FlightSnapshot, FlightTelemetry, LiveFlightSession
from game.theater import ConflictTheater
from game.theater.controlpoint import ControlPointType
from game.utils import meters

BLUE = QColor("#73bdf8")
RED = QColor("#ee8583")
NEUTRAL = QColor("#a6b0bd")
SEA = QColor("#152735")
LAND = QColor("#2c3a41")
COAST = QColor("#49616a")
STALE_AFTER_SECONDS = 8
ORDER_NAMES = {
    "rtb": "Return to base",
    "samAvoid": "SAM avoidance",
    "resume": "Resume route",
}
CAMERA_MESSAGES = {
    "sent": "Camera sent to DCS.",
    "restricted": "DCS object export is disabled.",
    "unavailable": "This aircraft or camera view is unavailable in DCS.",
    "expired": "Camera request expired. Try again.",
}


def map_point(x: float, z: float) -> QPointF:
    # DCS Vec3 uses x for north, y for altitude and z for east.
    return QPointF(z, -x)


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


class FlightMapView(QGraphicsView):
    flight_clicked = Signal(str)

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
        self.camera = camera
        self._camera_installed = camera is not None and camera.installed()
        self._camera_request: tuple[str, float] | None = None
        self.complete = False
        self.samples: dict[str, FlightTelemetry] = {}
        self.markers: dict[str, QGraphicsEllipseItem] = {}
        self._displayed: FlightSnapshot | None = None
        self._initial_view = True

        self.map = FlightMapView()
        self.map.flight_clicked.connect(self._select_group)
        self._overview = self._draw_basemap()
        self.map.setSceneRect(self._overview)

        self.selection = QComboBox()
        self.selection.setAccessibleName("Flight")
        self.selection.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.selection.setMinimumContentsLength(12)
        self.selection.addItem("Select a flight", None)
        for group, flight in sorted(
            session.flights.items(), key=lambda row: row[1].label
        ):
            self.selection.addItem(flight.label, group)
        self.selection.currentIndexChanged.connect(self._selection_changed)

        self.status = QLabel("Waiting for DCS telemetry")
        self.status.setProperty("style", "mip-caption")
        self.position_label = QLabel()
        self.altitude_label = QLabel()
        self.order_label = QLabel()
        for label in (
            self.status,
            self.position_label,
            self.altitude_label,
            self.order_label,
        ):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)

        reset = QPushButton("Reset map view")
        reset.clicked.connect(self._fit_overview)
        controls = QVBoxLayout()
        controls.setSpacing(12)
        controls.addWidget(self.selection)
        controls.addWidget(self.status)
        controls.addWidget(self.position_label)
        controls.addWidget(self.altitude_label)
        controls.addWidget(self.order_label)
        if camera is not None:
            self.camera_button = QPushButton(
                "View in DCS" if self._camera_installed else "Set up DCS camera"
            )
            self.camera_button.setToolTip(
                "Jump to the selected aircraft in DCS."
                if self._camera_installed
                else "Add Escalation's camera hook to your DCS Saved Games profile."
            )
            self.camera_button.clicked.connect(self._use_camera)
            self.camera_status = QLabel()
            self.camera_status.setWordWrap(True)
            self.camera_status.setTextFormat(Qt.TextFormat.PlainText)
            controls.addWidget(self.camera_button)
            controls.addWidget(self.camera_status)
            self._refresh_camera()
        controls.addStretch()
        controls.addWidget(reset)
        sidebar = QWidget()
        sidebar.setMinimumWidth(210)
        sidebar.setMaximumWidth(310)
        sidebar.setLayout(controls)

        layout = QHBoxLayout(self)
        layout.addWidget(self.map, 1)
        layout.addWidget(sidebar)

    def _draw_basemap(self) -> QRectF:
        scene = self.map.scene()
        landmap = self.theater.landmap
        if landmap is not None:
            land = landmap.inclusion_zone_only.simplify(650, preserve_topology=True)
            if isinstance(land, (Polygon, MultiPolygon)):
                coast_pen = QPen(COAST)
                coast_pen.setCosmetic(True)
                scene.addPath(coastline_path(land), coast_pen, LAND)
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
            label.setPos(point)
            label.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            label.setTransform(label.transform().translate(6, 1))
        if bounds.isEmpty():
            return QRectF(-100000, -100000, 200000, 200000)
        margin = max(12000.0, bounds.width() * 0.06, bounds.height() * 0.06)
        return bounds.adjusted(-margin, -margin, margin, margin)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._initial_view:
            self._initial_view = False
            self._fit_overview()

    def _fit_overview(self) -> None:
        self.map.fitInView(self._overview, Qt.AspectRatioMode.KeepAspectRatio)

    def _select_group(self, group: str) -> None:
        self.selection.setCurrentIndex(self.selection.findData(group))

    def _selection_changed(self) -> None:
        marker = self.markers.get(self.selection.currentData())
        if marker is not None and marker.isVisible():
            self.map.centerOn(marker)
        self._show_selection()

    def refresh(self) -> None:
        snapshot = self.session.snapshot
        if snapshot is not None and snapshot is not self._displayed:
            self._displayed = snapshot
            self.samples = {sample.group: sample for sample in snapshot.flights}
            for group, marker in self.markers.items():
                sample = self.samples.get(group)
                marker.setVisible(sample is not None and sample.position is not None)
            for group, sample in self.samples.items():
                if sample.position is not None:
                    self._move_marker(group, sample)
            self._show_selection()

        if self.complete:
            self.status.setText("Mission ended")
        elif self.session.last_received is None:
            self.status.setText("Waiting for DCS telemetry")
        elif monotonic() - self.session.last_received >= STALE_AFTER_SECONDS:
            self.status.setText("Updates paused · showing last DCS sample")
        elif snapshot is not None:
            elapsed = timedelta(seconds=int(snapshot.model_time))
            self.status.setText(f"DCS live · T+{elapsed}")
        self._refresh_camera()

    def _move_marker(self, group: str, sample: FlightTelemetry) -> None:
        position = sample.position
        assert position is not None
        if group not in self.markers:
            flight = self.session.flights[group]
            marker = self.map.scene().addEllipse(
                -6, -6, 12, 12, QPen(SEA, 2), BLUE if flight.blue else RED
            )
            marker.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            marker.setData(0, group)
            marker.setToolTip(flight.label)
            self.markers[group] = marker
        point = map_point(position.x, position.z)
        self.markers[group].setPos(point)
        if not self.map.sceneRect().contains(point):
            area = QRectF(point, point).adjusted(-12000, -12000, 12000, 12000)
            self.map.setSceneRect(self.map.sceneRect().united(area))

    def _show_selection(self) -> None:
        group = self.selection.currentData()
        for name, marker in self.markers.items():
            selected = name == group
            marker.setPen(QPen(QColor("#ffffff") if selected else SEA, 2))
            marker.setZValue(3 if selected else 2)

        flight = self.session.flights.get(group)
        self.selection.setToolTip(flight.label if flight is not None else "")
        self.position_label.clear()
        self.altitude_label.clear()
        self.order_label.clear()
        self._refresh_camera()
        if flight is None:
            return
        sample = self.samples.get(group)
        if sample is not None and sample.position is not None:
            pos = sample.position
            coords = Point(pos.x, pos.z, self.theater.terrain).latlng()
            ns = "N" if coords.lat >= 0 else "S"
            ew = "E" if coords.lng >= 0 else "W"
            self.position_label.setText(
                f"Position  {abs(coords.lat):.4f}° {ns}  {abs(coords.lng):.4f}° {ew}"
            )
            self.altitude_label.setText(f"Altitude  {meters(pos.y).feet:,.0f} ft MSL")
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
        else:
            self.order_label.setText("No IMAC order recorded")

    def _camera_target(self) -> FlightTelemetry | None:
        received = self.session.last_received
        if (
            self.complete
            or received is None
            or monotonic() - received >= STALE_AFTER_SECONDS
        ):
            return None
        sample = self.samples.get(self.selection.currentData())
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
                self.camera_button.setText("View in DCS")
                self.camera_button.setToolTip("Jump to the selected aircraft in DCS.")
                self.camera_status.setText(
                    "Camera support installed. Reload the DCS mission to activate it."
                )
            elif (target := self._camera_target()) is not None and target.unit_name:
                token = self.camera.request(target.unit_name, target.unit_id)
                self._camera_request = (token, monotonic())
                self.camera_status.setText("Waiting for DCS camera…")
        except (OSError, ValueError) as error:
            self.camera_status.setText(str(error))
        self._refresh_camera()

    def _refresh_camera(self) -> None:
        if self.camera is None:
            return
        if self._camera_request is not None:
            token, started = self._camera_request
            status = self.camera.response(token)
            if status is not None and status in CAMERA_MESSAGES:
                self.camera_status.setText(CAMERA_MESSAGES[status])
                self._camera_request = None
            elif monotonic() - started >= CAMERA_REQUEST_SECONDS:
                self.camera_status.setText(
                    "DCS did not respond. Reload the mission if needed."
                )
                self._camera_request = None
        self.camera_button.setEnabled(
            not self.complete
            and self._camera_request is None
            and (not self._camera_installed or self._camera_target() is not None)
        )
