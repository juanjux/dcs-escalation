"""Live unit symbols, velocity vectors and the selected aircraft's route."""

from __future__ import annotations

from math import sqrt

from PySide6.QtCore import QLineF, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsRectItem,
    QGraphicsSimpleTextItem,
    QGraphicsView,
)

from game.dcscamera import CameraSubject
from game.liveflights import MonitoredFlight
from qt_ui.widgets.map.livelabels import LabelSpace, place_label

INK = QColor("#101f30")
FLIGHT = {True: QColor("#bcf3ff"), False: QColor("#ffd1c9")}
PACKAGE = {True: QColor("#3074eb"), False: QColor("#cf273f")}


def map_point(x: float, z: float) -> QPointF:
    # DCS Vec3 uses x for north, y for altitude and z for east.
    return QPointF(z, -x)


class VelocityVector(QGraphicsLineItem):
    """Horizontal motion from consecutive observations in DCS simulation time."""

    def __init__(self, marker: QGraphicsItem) -> None:
        super().__init__(marker)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent)
        self.outline = QGraphicsLineItem(self)
        self.outline.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent)
        self.outline.setPen(QPen(INK, 3.5))
        self.previous: tuple[QPointF, float] | None = None
        self.hide()

    def reset(self) -> None:
        self.previous = None
        self.hide()

    def observe(self, point: QPointF, model_time: float) -> None:
        previous = self.previous
        if previous is not None and model_time == previous[1]:
            return
        self.previous = point, model_time
        self.hide()
        if previous is None or model_time < previous[1]:
            return
        last_point, last_time = previous
        line = QLineF(QPointF(), point - last_point)
        speed = line.length() / (model_time - last_time)
        if speed < 0.5:
            return
        # Leave room for the symbol. Compress the speed scale so both slow
        # helicopters and fast missiles have readable vectors at any zoom.
        line.setLength(8 + min(72.0, 1.4 * sqrt(speed)))
        self.setLine(line)
        self.outline.setLine(line)
        self.show()

    def reserve(self, anchor: QPoint, space: LabelSpace) -> None:
        if self.isVisible():
            end = anchor + self.line().p2().toPoint()
            space.reserve(QRect(anchor, end).normalized().adjusted(-2, -2, 2, 2))


class UnitMarker(QGraphicsPathItem):
    """Keep the scene position exact when nearby units share a screen pixel."""

    def __init__(self, subject: CameraSubject) -> None:
        super().__init__()
        self.symbol = QPainterPath()
        if subject is CameraSubject.GROUND:
            self.symbol.addRect(-6, -6, 12, 12)
        else:
            self.symbol.addEllipse(-6, -6, 12, 12)
        self.setPath(self.symbol)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.vector = (
            VelocityVector(self) if subject is CameraSubject.AIRCRAFT else None
        )
        self.stem: QGraphicsLineItem | None = None
        self.related = False

    def rect(self) -> QRectF:
        return self.path().boundingRect()

    def separate(self, anchor: QPoint, space: LabelSpace) -> QPoint:
        offset = QPoint()
        if self.related:
            box = QRect(anchor, anchor).adjusted(-7, -7, 7, 7)
            if space.intersects(box):
                for d in (20, 40, 60):
                    for x, y in (
                        (0, -d),
                        (0, d),
                        (-d, 0),
                        (d, 0),
                        (-d, -d),
                        (d, d),
                        (-d, d),
                        (d, -d),
                    ):
                        if not space.intersects(box.translated(x, y)):
                            offset = QPoint(x, y)
                            break
                    if not offset.isNull():
                        break
        if not offset.isNull():
            if self.stem is None:
                self.stem = QGraphicsLineItem(self)
                self.stem.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent)
            self.stem.setPen(QPen(self.brush().color(), 1.5, Qt.PenStyle.DashLine))
            self.stem.setLine(0, 0, offset.x(), offset.y())
            self.stem.show()
        elif self.stem is not None:
            self.stem.hide()
        self.setPath(self.symbol.translated(offset.x(), offset.y()))
        if self.vector is not None:
            self.vector.setPos(QPointF(offset))
        return anchor + offset


class FlightRoute:
    def __init__(self, view: QGraphicsView) -> None:
        self.view = view
        self.flight: MonitoredFlight | None = None
        self.path: QGraphicsPathItem | None = None
        self.numbers: list[QGraphicsRectItem] = []

    def select(self, flight: MonitoredFlight | None) -> None:
        if self.flight is flight:
            return
        self.flight = flight
        if self.path is not None:
            self.view.scene().removeItem(self.path)
            self.path = None
            self.numbers.clear()
        if not flight or not flight.route:
            return
        color = FLIGHT[flight.blue]
        line = QPainterPath()
        # A flight can return to its departure point or reuse a waypoint.
        visits: dict[tuple[float, float], list[int]] = {}
        for index, point in enumerate(flight.route):
            pos = map_point(point.x, point.z)
            if index:
                line.lineTo(pos)
            else:
                line.moveTo(pos)
            visits.setdefault((point.x, point.z), []).append(index)
        outline = QPen(INK, 5)
        outline.setCosmetic(True)
        self.path = self.view.scene().addPath(line, outline)
        self.path.setZValue(1)
        stroke = QPen(color, 2.5)
        stroke.setCosmetic(True)
        QGraphicsPathItem(line, self.path).setPen(stroke)
        for (x, z), indices in visits.items():
            dot = QGraphicsEllipseItem(-4, -4, 8, 8, self.path)
            dot.setPos(map_point(x, z))
            dot.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            dot.setBrush(color)
            dot.setPen(QPen(INK, 1))
            badge = QGraphicsRectItem(dot)
            badge.setPen(QPen(color, 1))
            badge.setBrush(INK)
            text = QGraphicsSimpleTextItem("/".join(map(str, indices)), badge)
            text.setBrush(color)
            bounds = text.boundingRect()
            badge.setRect(bounds.adjusted(-4, -1, 4, 1))
            dot.setToolTip(
                "\n".join(f"WP {i}  {flight.route[i].name}".strip() for i in indices)
            )
            self.numbers.append(badge)
        area = line.boundingRect().adjusted(-12000, -12000, 12000, 12000)
        self.view.setSceneRect(self.view.sceneRect().united(area))

    def layout(self, space: LabelSpace) -> None:
        for badge in self.numbers:
            anchor = self.view.mapFromScene(badge.parentItem().scenePos())
            box = badge.rect().toAlignedRect()
            box.moveCenter(anchor)
            if space.intersects(box):
                place_label(badge, anchor, space)
            else:
                badge.setPos(-badge.rect().center())
                badge.show()
                space.reserve(box.adjusted(-2, -2, 2, 2))
