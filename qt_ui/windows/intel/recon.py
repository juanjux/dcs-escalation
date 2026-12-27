"""Index of base reports available to the player during planning."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from game.espionage import BaseReport, RECON_RADIUS_NM, report_for
from game.game import Game
from game.theater import ControlPoint
from qt_ui.windows.basemenu.header import PENDING

NO_INFO = "No info"
COLUMNS = {
    "Economy": ["Income", "Buildings", "Balance"],
    "Air forces": ["Report", "Squadrons", "Aircraft"],
    "Ground forces": ["Report", "Ground units"],
    "Statistics": ["Aircraft losses", "Ground losses"],
    "Transfers": ["Origin", "Destination", "Units"],
    "Recon": ["Received", "Status", "Squadrons", "Aircraft", "Ground units"],
}


class ReconReports(QWidget):
    """Only public base names and dated observations may enter this view."""

    def __init__(
        self,
        game: Game,
        open_base: Callable[[ControlPoint, str], None],
        section: str = "Recon",
    ) -> None:
        super().__init__()
        self.section = section
        self.game = game
        self.open_base = open_base
        self.rows = QTreeWidget()
        self.rows.setRootIsDecorated(False)
        self.rows.setHeaderLabels(["Base", *COLUMNS[section]])
        self.rows.header().setStretchLastSection(False)
        self.rows.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.rows.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.rows.setStyleSheet("QTreeWidget::item { padding: 8px; }")
        self.rows.itemActivated.connect(self._open)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        layout.addWidget(self.hint)
        layout.addWidget(self.rows)

    def _columns(self, report: BaseReport | None) -> list[str]:
        if report is not None:
            air, ground = report.squadrons, report.ground
            if self.section == "Air forces":
                return [air.status(self.game.turn), str(len(air.rows)), str(air.total)]
            if self.section == "Ground forces":
                return [ground.status(self.game.turn), str(ground.total)]
            if self.section == "Recon":
                return [
                    f"Turn {air.turn}",
                    air.status(self.game.turn),
                    str(len(air.rows)),
                    str(air.total),
                    str(ground.total),
                ]
        return [NO_INFO] * len(COLUMNS[self.section])

    def refresh(self, text: str) -> None:
        self.rows.clear()
        needle = text.casefold().strip()
        log = self.section == "Recon"
        entries: list[tuple[ControlPoint, BaseReport | None]] = []
        for cp in self.game.theater.controlpoints:
            if (
                not cp.captured.is_red
                or (not log and cp.is_fleet)
                or needle not in cp.name.casefold()
            ):
                continue
            report = report_for(self.game, cp)
            if not log or report is not None:
                entries.append((cp, report))
            if log and report is not None and report.previous:
                entries.append((cp, report.previous))
        entries.sort(key=lambda pair: pair[0].name.casefold())
        if log:
            entries.sort(key=lambda pair: -pair[1].squadrons.turn if pair[1] else 0)
        for cp, report in entries:
            values = self._columns(report)
            row = QTreeWidgetItem([cp.name, *values])
            row.setData(0, Qt.ItemDataRole.UserRole, cp.id)
            for column, value in enumerate(values, 1):
                if value == NO_INFO:
                    row.setForeground(column, QColor("#A6B8C6"))
                elif value == "Current" or value.startswith("Stale"):
                    row.setForeground(
                        column, QColor(PENDING if value != "Current" else "#80E1BD")
                    )
                elif value.isdigit():
                    row.setTextAlignment(column, Qt.AlignmentFlag.AlignCenter)
            self.rows.addTopLevelItem(row)

        if not entries and needle:
            hint = (
                "No reports match this filter."
                if log
                else "No bases match this filter."
            )
        elif not log:
            hint = (
                "Espionage is enabled. Send a reconnaissance flight to identify "
                "squadrons and ground units. Double-click a base for details."
            )
            if self.section not in ("Air forces", "Ground forces"):
                hint += " These figures require other sources. Spy deployment is not available yet."
        elif entries:
            hint = "The two most recent reports per base. Double-click to review changes in the latest report."
        else:
            hint = (
                "No reports yet. Plan a Reconnaissance flight over an enemy base. "
                f"Pass within {RECON_RADIUS_NM} nm below the lowest cloud layer, then land "
                "and stop for 30 seconds. The report arrives next turn."
            )
        self.hint.setText(hint)

    def _open(self, row: QTreeWidgetItem, column: int) -> None:
        key = row.data(0, Qt.ItemDataRole.UserRole)
        for cp in self.game.theater.controlpoints:
            if cp.id == key and cp.captured.is_red:
                self.open_base(cp, "Intel")
                return
