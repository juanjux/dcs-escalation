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


class ReconReports(QWidget):
    """Only public base names and dated observations may enter this view."""

    def __init__(
        self,
        game: Game,
        open_base: Callable[[ControlPoint, str], None],
    ) -> None:
        super().__init__()
        self.game = game
        self.open_base = open_base
        self.rows = QTreeWidget()
        self.rows.setRootIsDecorated(False)
        self.rows.setHeaderLabels(
            ["Base", "Received", "Status", "Squadrons", "Aircraft", "Ground units"]
        )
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

    def refresh(self, text: str) -> None:
        self.rows.clear()
        needle = text.casefold().strip()
        entries: list[tuple[ControlPoint, BaseReport]] = []
        for cp in self.game.theater.controlpoints:
            if needle not in cp.name.casefold():
                continue
            report = report_for(self.game, cp)
            if report is not None:
                entries.append((cp, report))
                if report.previous is not None:
                    entries.append((cp, report.previous))
        entries.sort(
            key=lambda pair: (-pair[1].squadrons.turn, pair[0].name.casefold())
        )
        for cp, report in entries:
            air = report.squadrons
            values = [
                f"Turn {air.turn}",
                air.status(self.game.turn),
                str(len(air.rows)),
                str(air.total),
                str(report.ground.total),
            ]
            row = QTreeWidgetItem([cp.name, *values])
            row.setData(0, Qt.ItemDataRole.UserRole, cp.id)
            for column, value in enumerate(values, 1):
                if value == "Current" or value.startswith("Stale"):
                    row.setForeground(
                        column, QColor(PENDING if value != "Current" else "#80E1BD")
                    )
                elif value.isdigit():
                    row.setTextAlignment(column, Qt.AlignmentFlag.AlignCenter)
            self.rows.addTopLevelItem(row)

        if not entries and needle:
            hint = "No reports match this filter."
        elif entries:
            hint = "The two most recent reports per base. Double-click to review changes in the latest report."
        else:
            hint = (
                "No reports yet. Plan a Reconnaissance flight or infiltrate a spy. "
                f"For aerial reconnaissance, fly within {RECON_RADIUS_NM} nm of an enemy "
                "base below the lowest cloud layer. Then return to a friendly or neutral "
                "base, land and remain stopped for 30 seconds. The report arrives next turn."
            )
        self.hint.setText(hint)

    def _open(self, row: QTreeWidgetItem, column: int) -> None:
        key = row.data(0, Qt.ItemDataRole.UserRole)
        for cp in self.game.theater.controlpoints:
            if cp.id == key and cp.captured.is_red:
                self.open_base(cp, "Intel")
                return
