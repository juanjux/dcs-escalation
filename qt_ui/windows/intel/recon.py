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

from game.espionage import RECON_RADIUS_NM, report_for
from game.game import Game
from game.theater import ControlPoint
from qt_ui.windows.basemenu.header import PENDING


class ReconReports(QWidget):
    def __init__(
        self, game: Game, open_base: Callable[[ControlPoint, str], None]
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
        for cp in sorted(self.game.theater.controlpoints, key=lambda base: base.name):
            report = report_for(self.game, cp)
            if report is None or needle not in cp.name.casefold():
                continue
            air = report.squadrons
            row = QTreeWidgetItem(
                [
                    cp.name,
                    f"Turn {air.turn}",
                    air.status(self.game.turn),
                    str(len(air.rows)),
                    str(air.total),
                    str(report.ground.total),
                ]
            )
            row.setData(0, Qt.ItemDataRole.UserRole, cp.id)
            row.setForeground(
                2, QColor(PENDING if air.age(self.game.turn) else "#80E1BD")
            )
            for column in range(3, 6):
                row.setTextAlignment(column, Qt.AlignmentFlag.AlignCenter)
            self.rows.addTopLevelItem(row)
        if self.rows.topLevelItemCount():
            self.hint.setText(
                "Double-click a base to review the last observed squadrons and ground units."
            )
        elif needle:
            self.hint.setText("No base reports match this filter.")
        else:
            self.hint.setText(
                "No reports yet. Plan a Reconnaissance flight over an enemy base. "
                f"Pass within {RECON_RADIUS_NM} nm below the lowest cloud layer, then land "
                "and stop for 30 seconds. The report arrives next turn."
            )

    def _open(self, row: QTreeWidgetItem, column: int) -> None:
        key = row.data(0, Qt.ItemDataRole.UserRole)
        for cp in self.game.theater.controlpoints:
            if cp.id == key and report_for(self.game, cp) is not None:
                self.open_base(cp, "Intel")
                return
