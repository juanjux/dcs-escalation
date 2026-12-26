"""Planned route of the aircraft selected on the live map."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRect, Qt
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

from game.liveflights import MonitoredFlight
from qt_ui.widgets.map.livelabels import LabelSpace, place_label

INK = QColor("#101f30")
FLIGHT = {True: QColor("#bcf3ff"), False: QColor("#ffd1c9")}
PACKAGE = {True: QColor("#3074eb"), False: QColor("#cf273f")}


def map_point(x: float, z: float) -> QPointF:
    # DCS Vec3 uses x for north, y for altitude and z for east.
    return QPointF(z, -x)


class UnitMarker(QGraphicsEllipseItem):
    """Keep the scene position exact when nearby aircraft share a screen pixel."""

    def __init__(self) -> None:
        super().__init__(-6, -6, 12, 12)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.stem: QGraphicsLineItem | None = None
        self.related = False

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
            self.stem.setPen(QPen(self.brush().color(), 1.5))
            self.stem.setLine(0, 0, offset.x(), offset.y())
            self.stem.show()
        elif self.stem is not None:
            self.stem.hide()
        self.setRect(offset.x() - 6, offset.y() - 6, 12, 12)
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
