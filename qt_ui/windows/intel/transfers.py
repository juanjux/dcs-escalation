"""Pending transfers inside Intelligence, filtered by faction."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from PySide6.QtCore import (
    QConcatenateTablesProxyModel,
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    QSize,
    Qt,
)
from PySide6.QtGui import QColor, QFont, QPainter, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QMessageBox,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from game.espionage import TransferObservation, report_for
from game.game import Game
from game.theater import Player
from qt_ui.models import TransferModel
from qt_ui.widgets.cards import CARD_BG, CARD_BORDER
from qt_ui.widgets.controls import style_button
from .groundmovements import GroundMovementEntry, GroundMovementsModel
from .model import NO_REPORT, enemy_bases


@dataclass(frozen=True)
class ReportRow:
    description: str
    player: Player = Player.RED


class TransferRow(QStyledItemDelegate):
    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        movement = isinstance(
            index.data(TransferModel.TransferRole), (GroundMovementEntry, ReportRow)
        )
        return QSize(400, 86 if movement else 62)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        painter.save()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.fillRect(option.rect, QColor("#2B506D" if selected else CARD_BG))
        rect = option.rect.adjusted(14, 8, -14, -8)
        transfer = index.data(TransferModel.TransferRole)
        if transfer is None:
            painter.restore()
            return
        font = QFont(option.font)
        font.setPixelSize(13)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#F2F7FA"))
        title = painter.fontMetrics().elidedText(
            str(index.data()), Qt.TextElideMode.ElideRight, rect.width()
        )
        painter.drawText(
            rect.adjusted(0, 0, 0, 20 - rect.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )
        font.setPixelSize(11)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor("#B7C6D2"))
        description = "\n".join(
            painter.fontMetrics().elidedText(
                line, Qt.TextElideMode.ElideRight, rect.width()
            )
            for line in transfer.description.splitlines()
        )
        painter.drawText(
            rect.adjusted(0, 24, 0, 0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            description,
        )
        painter.setPen(QColor(CARD_BORDER))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        painter.restore()


class TransferFilter(QSortFilterProxyModel):
    player = Player.BLUE

    def filterAcceptsRow(
        self, row: int, parent: QModelIndex | QPersistentModelIndex
    ) -> bool:
        model = self.sourceModel()
        index = model.index(row, 0, parent)
        transfer = index.data(TransferModel.TransferRole)
        if transfer is None:
            return False
        text = str(index.data()) + " " + transfer.description
        return (
            transfer.player == self.player
            and self.filterRegularExpression().match(text).hasMatch()
        )


class TransfersPane(QWidget):
    def __init__(self, model: TransferModel) -> None:
        super().__init__()
        self.model = model
        self.movements = GroundMovementsModel(model, self)
        self.combined = QConcatenateTablesProxyModel(self)
        self.combined.addSourceModel(model)
        self.combined.addSourceModel(self.movements)
        self.observed = QStandardItemModel(self)
        self.proxy = TransferFilter(self)
        self.proxy.setSourceModel(self.combined)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        bar = QHBoxLayout()
        self.count = QLabel()
        bar.addWidget(self.count)
        bar.addStretch()
        search = QLineEdit()
        search.setPlaceholderText("Filter transfers…")
        search.setClearButtonEnabled(True)
        search.textChanged.connect(self.proxy.setFilterFixedString)
        bar.addWidget(search)
        layout.addLayout(bar)
        self.view = QListView()
        self.view.setModel(self.proxy)
        self.view.setItemDelegate(TransferRow(self.view))
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setStyleSheet(
            f"QListView {{ background: {CARD_BG}; color: #D3DFE8; border: 1px solid {CARD_BORDER}; }}"
            "QListView::item { padding: 10px; border-bottom: 1px solid #33414F; }"
            "QListView::item:selected { background: #2B506D; color: #F2F7FA; }"
        )
        layout.addWidget(self.view, 1)
        self.empty = QLabel("No pending transfers for this faction.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
        self.cancel = style_button(QPushButton("Cancel selected transfer"), "danger")
        self.cancel.clicked.connect(self.cancel_selected)
        layout.addWidget(self.cancel, alignment=Qt.AlignmentFlag.AlignRight)
        self.view.selectionModel().selectionChanged.connect(self.refresh)
        for signal in (
            self.proxy.modelReset,
            self.proxy.rowsInserted,
            self.proxy.rowsRemoved,
            self.proxy.layoutChanged,
        ):
            signal.connect(self.refresh)
        self.refresh()

    def _reports(self, game: Game) -> None:
        self.observed.clear()

        def append(title: str, detail: str) -> None:
            row = QStandardItem(title)
            row.setEditable(False)
            row.setToolTip(f"{title}\n{detail}")
            row.setData(ReportRow(detail), TransferModel.TransferRole)
            self.observed.appendRow(row)

        # A transfer can appear at both ends. Retain separate identical
        # convoys, but count the same observation only once per turn.
        seen: dict[int, Counter[TransferObservation]] = {}
        for cp in enemy_bases(game):
            report = report_for(game, cp)
            if report is None or report.transfers is None:
                append(cp.name, NO_REPORT)
                continue
            turn = report.ground.turn
            date = f"Turn {turn} · {report.ground.status(game.turn)}"
            if not report.transfers:
                append(cp.name, f"{date}\nNo transfers observed.")
                continue
            orders = Counter(report.transfers)
            previous = seen.setdefault(turn, Counter())
            for order in (orders - previous).elements():
                append(order.title, f"{date}\n{order.description}")
            previous |= orders

    def show_side(self, player: Player, reports: Game | None = None) -> None:
        self.proxy.player = player
        if reports is not None:
            self._reports(reports)
        self.proxy.setSourceModel(
            self.observed if reports is not None else self.combined
        )
        self.proxy.invalidateFilter()
        self.refresh()

    def refresh(self) -> None:
        count = self.proxy.rowCount()
        observed = self.proxy.sourceModel() is self.observed
        self.cancel.setVisible(not observed)
        self.empty.setText(
            "No matching reports."
            if observed
            else "No pending transfers for this faction."
        )
        self.count.setText(
            "Reported transfers"
            if observed
            else f"{count} pending transfer{'s' if count != 1 else ''}"
        )
        self.empty.setVisible(count == 0)
        index = self.view.currentIndex()
        transfer = index.data(TransferModel.TransferRole) if index.isValid() else None
        self.cancel.setEnabled(transfer is not None and transfer.player.is_blue)
        movement = isinstance(transfer, GroundMovementEntry)
        self.cancel.setText(
            "Stop selected movement" if movement else "Cancel selected transfer"
        )
        self.cancel.setToolTip(
            "Stop at the current position; units remain deployed and are not returned to base."
            if movement
            else ""
        )

    def cancel_selected(self) -> None:
        index = self.view.currentIndex()
        transfer = index.data(TransferModel.TransferRole) if index.isValid() else None
        if transfer is not None and transfer.player.is_blue:
            if isinstance(transfer, GroundMovementEntry):
                try:
                    model = self.model.game_model
                    model.ground_movement_commands.stop(
                        model.get(), transfer.order_id, transfer.player
                    )
                except (ValueError, PermissionError) as exc:
                    QMessageBox.warning(self, "Cannot stop movement", str(exc))
                self.movements.refresh()
            else:
                self.model.cancel_transfer_at_index(
                    self.combined.mapToSource(self.proxy.mapToSource(index))
                )
        self.refresh()
