"""Screen-sized symbols for live DCS weapon objects."""

from __future__ import annotations

from math import atan2, degrees

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QGraphicsItem, QGraphicsLineItem, QGraphicsPathItem

from game.liveflights import Munition
from game.utils import meters
from qt_ui.widgets.map.livelabels import UnitLabel
from qt_ui.widgets.map.liveroute import INK, map_point


def _symbol(kind: str) -> QPainterPath:
    path = QPainterPath()
    if kind == "Bomb":
        path.moveTo(0, -7)
        path.lineTo(5, 0)
        path.lineTo(0, 7)
        path.lineTo(-5, 0)
    elif kind in ("Missile", "Rocket", "Torpedo"):
        size = 5 if kind == "Rocket" else 8
        path.moveTo(0, -size)
        path.lineTo(size * 0.75, size)
        path.lineTo(0, size * 0.55)
        path.lineTo(-size * 0.75, size)
    else:
        path.addEllipse(QPointF(), 3.5, 3.5)
    path.closeSubpath()
    return path


class MunitionMarker(QGraphicsPathItem):
    def __init__(self, item: Munition, color: QColor) -> None:
        super().__init__()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.setZValue(1.5)
        self.setBrush(color)
        self.setPen(QPen(INK, 1.5))
        self.source_group = item.group
        self.kind = item.kind
        self.title = item.name.rsplit(".", 1)[-1].replace("_", "-") or item.kind
        self.symbol = _symbol(item.kind)
        self.tail = QGraphicsLineItem(self)
        self.tail.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent)
        self.tail.setPen(QPen(color, 2))
        self.badge = UnitLabel(self, color)
        self.badge.update_text(self.title, "", False)
        self.previous_time: float | None = None

    def update_sample(self, item: Munition, model_time: float, source: str) -> None:
        pos = item.position
        point = map_point(pos.x, pos.z)
        if self.previous_time != model_time:
            # Direction comes from measured motion, including when a missile turns.
            previous = self.previous_time
            self.previous_time = model_time
            delta = point - self.pos()
            if (
                previous is not None
                and previous < model_time
                and delta.manhattanLength() > 0.1
            ):
                transform = QTransform().rotate(degrees(atan2(delta.x(), -delta.y())))
                self.setPath(transform.map(self.symbol))
                end = transform.map(QPointF(0, 20))
                self.tail.setLine(0, 0, end.x(), end.y())
                self.tail.show()
            else:
                # Do not suggest a heading before the second observation.
                self.setPath(self.symbol if self.kind == "Bomb" else _symbol("Other"))
                self.tail.hide()
        self.setPos(point)
        self.setToolTip(
            f"{self.kind} · {self.title}\n{meters(pos.y).feet:,.0f} ft MSL\n{source}"
        )
        self.badge.setToolTip(self.toolTip())
