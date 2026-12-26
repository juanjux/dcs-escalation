"""Screen-sized labels for the live map."""

from __future__ import annotations

from collections import defaultdict

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPen, QRegion
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGraphicsItem,
    QGraphicsRectItem,
    QGraphicsSimpleTextItem,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from game.dcscamera import CameraSubject
from game.liveflights import FlightTelemetry, MonitoredFlight
from game.utils import meters
from qt_ui.uiconstants import app_settings


class LabelControls(QHBoxLayout):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.settings = app_settings()
        self.settings.beginGroup("liveMap/labels")
        self.mode = QComboBox()
        self.mode.setAccessibleName("Unit labels")
        self.mode.addItem("Labels · All", "all")
        self.mode.addItem("Labels · Selected", "selected")
        self.mode.addItem("Labels · Off", "off")
        self.mode.setCurrentIndex(
            max(0, self.mode.findData(self.settings.value("mode", "all")))
        )
        self.mode.currentIndexChanged.connect(self._save)
        self.addWidget(self.mode, 1)

        # A single widget lets the user toggle several fields without reopening
        # the menu after each click.
        button = QPushButton("Fields")
        button.setAccessibleName("Map label fields")
        menu = QMenu(button)
        action = QWidgetAction(menu)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.fields: dict[str, QCheckBox] = {}
        for key, text in (
            ("name", "Name or callsign"),
            ("aircraft", "Aircraft type"),
            ("altitude", "Altitude (ft MSL)"),
            ("mission", "Escalation mission"),
            ("target", "Package target"),
            ("bases", "Base names"),
        ):
            field = self.fields[key] = QCheckBox(text)
            field.setChecked(bool(self.settings.value(key, True, type=bool)))
            field.toggled.connect(self._save)
            layout.addWidget(field)
        action.setDefaultWidget(panel)
        menu.addAction(action)
        button.setMenu(menu)
        self.addWidget(button)

    def _save(self) -> None:
        self.settings.setValue("mode", self.mode.currentData())
        for key, field in self.fields.items():
            self.settings.setValue(key, field.isChecked())
        self.changed.emit()

    def lines(
        self, entry: MonitoredFlight, sample: FlightTelemetry, label: str
    ) -> tuple[str, str]:
        show = self.fields
        if entry.subject is CameraSubject.GROUND and entry.group:
            return (entry.name, entry.group) if show["name"].isChecked() else ("", "")
        if entry.subject is not CameraSubject.AIRCRAFT:
            # Use only the visible report for a Realistic CAS contact.
            return (label if show["name"].isChecked() else "", "")
        title = []
        if show["name"].isChecked():
            title.append(entry.name)
        if show["aircraft"].isChecked() and entry.aircraft:
            title.append(entry.aircraft.replace("_", " "))
        if show["altitude"].isChecked() and sample.position is not None:
            title.append(f"{meters(sample.position.y).feet:,.0f} ft")
        plan = []
        if show["mission"].isChecked() and entry.mission:
            plan.append(entry.mission)
        if show["target"].isChecked() and entry.target:
            plan.append(entry.target)
        return " · ".join(title), " · ".join(plan)


class UnitLabel(QGraphicsRectItem):
    def __init__(self, marker: QGraphicsItem, color: QColor) -> None:
        super().__init__(marker)
        self.setData(0, marker.data(0))
        self.setBrush(QColor(13, 27, 38, 229))
        self.title = QGraphicsSimpleTextItem(self)
        self.title.setBrush(color)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.plan = QGraphicsSimpleTextItem(self)
        self.plan.setBrush(QColor("#eef4fa"))

    def update_text(self, title: str, plan: str, selected: bool) -> None:
        self.setPen(QPen(QColor("#ffffff")) if selected else QPen(Qt.PenStyle.NoPen))
        width = 0.0
        y = 3.0
        for line, text in ((self.title, title), (self.plan, plan)):
            line.setVisible(bool(text))
            if not text:
                line.setText("")
                continue
            metrics = QFontMetrics(line.font())
            line.setText(
                metrics.elidedText(
                    " ".join(text.split()),
                    Qt.TextElideMode.ElideRight,
                    46 * metrics.averageCharWidth(),
                )
            )
            line.setPos(6, y)
            width = max(width, line.boundingRect().width())
            y += line.boundingRect().height()
        self.setRect(QRectF(0, 0, width + 12, y + 3))


class LabelSpace:
    """Keep region operations local, even on maps with thousands of groups."""

    def __init__(self) -> None:
        self.bands: dict[int, QRegion] = defaultdict(QRegion)

    @staticmethod
    def _rows(rect: QRect) -> range:
        return range(rect.top() // 64, rect.bottom() // 64 + 1)

    def reserve(self, rect: QRect) -> None:
        region = QRegion(rect)
        for row in self._rows(rect):
            self.bands[row] |= region

    def intersects(self, rect: QRect) -> bool:
        return any(
            row in self.bands and self.bands[row].intersects(rect)
            for row in self._rows(rect)
        )


def place_label(
    badge: QGraphicsRectItem,
    anchor: QPoint,
    occupied: LabelSpace,
    *,
    selected: bool = False,
) -> None:
    """Try the sides of the marker in screen pixels, keeping the selection visible."""
    rect = badge.rect().toAlignedRect()
    w, h = rect.width(), rect.height()
    for dx, dy in (
        (11, -h // 2),
        (-11 - w, -h // 2),
        (-w // 2, -11 - h),
        (-w // 2, 11),
    ):
        area = QRect(anchor + QPoint(dx, dy), rect.size())
        if not occupied.intersects(area):
            break
    else:
        if not selected:
            badge.hide()
            return
        area.moveTopLeft(anchor + QPoint(11, -h // 2))
    occupied.reserve(area.adjusted(-3, -2, 3, 2))
    badge.setPos(area.topLeft() - anchor - rect.topLeft())
    badge.show()
