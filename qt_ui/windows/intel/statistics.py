"""Selectable campaign history charts, with independent units for each metric."""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCharts import QChart, QChartView, QLineSeries, QValueAxis
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from game.espionage import planning_fog, report_for
from game.game import Game
from game.theater import Player
from qt_ui.widgets.cards import CARD_BG, card
from .model import enemy_bases
from qt_ui.widgets.controls import (
    BORDER,
    CONTROL_HEIGHT,
    IDLE_BG,
    IDLE_TEXT,
    SELECTED_TEXT,
)

METRICS = (
    ("aircraft_count", "Aircraft", "Aircraft"),
    ("vehicles_count", "Ground vehicles", "Vehicles"),
    ("money", "Money", "$M"),
    ("income", "Income", "$M / turn"),
    ("pilots", "Living pilots", "Pilots"),
    ("bases", "Bases", "Bases"),
)


def _toggle(title: str, checked: bool, accent: str = "#8FC3F0") -> QPushButton:
    button = QPushButton(title)
    button.setCheckable(True)
    button.setChecked(checked)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setMinimumHeight(CONTROL_HEIGHT)
    button.setStyleSheet(
        f"QPushButton {{ background: {IDLE_BG}; color: {IDLE_TEXT};"
        f" border: 1px solid {BORDER}; border-radius: 3px;"
        " padding: 4px 12px; font-size: 12px; }"
        f"QPushButton:checked {{ background: {accent}; color: {SELECTED_TEXT};"
        " font-weight: 600; }"
        f"QPushButton:hover {{ border-color: {accent}; }}"
    )
    return button


def history(
    game: Game, player: Player, metric: str
) -> list[tuple[int, Optional[float]]]:
    """Missing fields in old saves remain gaps, never invented zeroes."""
    if player.is_red and planning_fog(game):
        from game.spies.reports import command_history

        command = command_history(game, metric)
        if metric not in ("aircraft_count", "vehicles_count") and not command:
            return []
        totals: dict[int, float] = {}
        for cp in (
            enemy_bases(game) if metric in ("aircraft_count", "vehicles_count") else ()
        ):
            report = report_for(game, cp)
            while report is not None:
                counts = (
                    report.squadrons if metric == "aircraft_count" else report.ground
                )
                if counts.source != "Unknown":
                    totals[counts.turn] = totals.get(counts.turn, 0) + counts.total
                report = report.previous
        totals.update(command)
        return [(turn, totals.get(turn)) for turn in range(game.turn + 1)]
    return [
        (
            turn,
            getattr(
                record.allied_units if player.is_blue else record.enemy_units,
                metric,
                None,
            ),
        )
        for turn, record in enumerate(game.game_stats.data_per_turn)
    ]


class StatisticsPane(QWidget):
    def __init__(self, game: Game) -> None:
        super().__init__()
        self.game = game
        self.player = Player.BLUE
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        controls_card = card()
        control_layout = QVBoxLayout(controls_card)
        control_layout.setContentsMargins(14, 12, 14, 12)
        control_layout.setSpacing(10)
        heading = QLabel("TURN HISTORY · METRICS")
        heading.setStyleSheet("color: #B7C6D2; font-size: 11px; font-weight: 600;")
        control_layout.addWidget(heading)
        controls = QGridLayout()
        controls.setSpacing(6)
        self.checks: dict[str, QPushButton] = {}
        saved = getattr(
            game,
            "intel_statistics_metrics",
            ["aircraft_count", "vehicles_count", "money", "income"],
        )
        for index, (key, title, _) in enumerate(METRICS):
            check = _toggle(title, key in saved)
            check.setAccessibleName(f"Show {title.lower()} history")
            check.toggled.connect(self._selection_changed)
            controls.addWidget(check, index // 3, index % 3)
            self.checks[key] = check
        control_layout.addLayout(controls)
        factions = QHBoxLayout()
        factions.addWidget(QLabel("Compare factions"))
        self.sides: dict[Player, QPushButton] = {}
        for side, title, accent in (
            (Player.BLUE, "BLUFOR", "#8FC3F0"),
            (Player.RED, "OPFOR", "#E8B79E"),
        ):
            hidden = side.is_red and planning_fog(game)
            toggle = _toggle(title, not hidden, accent)
            if hidden:
                toggle.setEnabled(False)
                toggle.setToolTip("Espionage hides enemy statistics.")
            toggle.setAccessibleName(f"Show {title} in all charts")
            toggle.toggled.connect(self.redraw)
            self.sides[side] = toggle
            factions.addWidget(toggle)
        factions.addStretch()
        control_layout.addLayout(factions)
        layout.addWidget(controls_card)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        self.charts = QVBoxLayout(content)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #B7C6D2; font-size: 11px;")
        layout.addWidget(self.note)
        self.redraw()

    def _selection_changed(self) -> None:
        self.game.intel_statistics_metrics = [
            key for key, check in self.checks.items() if check.isChecked()
        ]
        self.redraw()

    def show_side(self, player: Player) -> None:
        if self.player == player:
            return
        self.player = player
        if planning_fog(self.game):
            for side, button in self.sides.items():
                button.blockSignals(True)
                button.setEnabled(side == player)
                button.setChecked(side == player)
                button.setToolTip(
                    "Only reported OPFOR figures are available." if side.is_red else ""
                )
                button.blockSignals(False)
            self.redraw()

    def redraw(self) -> None:
        limited = self.player.is_red and planning_fog(self.game)
        self.note.setText(
            "Command center reports show coalition totals. Other counts cover only surveyed bases. Gaps mean no report. "
            "Income requires a spy in a command center."
            if limited
            else "Money, income, pilots and bases are recorded from the next turn update. Older saves may have gaps."
        )
        while self.charts.count():
            item = self.charts.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.hide()
                widget.deleteLater()
        chosen = [metric for metric in METRICS if self.checks[metric[0]].isChecked()]
        sides = [
            side
            for side, toggle in self.sides.items()
            if toggle.isEnabled() and toggle.isChecked()
        ]
        if not chosen:
            self.charts.addWidget(QLabel("Select a metric above to show its history."))
        elif not sides:
            self.charts.addWidget(
                QLabel(
                    "Select the active faction above to show its history."
                    if planning_fog(self.game)
                    else "Select BLUFOR or OPFOR above to show its history."
                )
            )
            chosen = []
        for metric, title, units in chosen:
            chart = QChart()
            chart.setBackgroundBrush(QColor(CARD_BG))
            chart.setTitle(title)
            chart.setTitleBrush(QColor("#F2F7FA"))
            chart.legend().setLabelColor(QColor("#B7C6D2"))
            values: list[float] = []
            last_turn = 0
            for side in sides:
                series: Optional[QLineSeries] = None
                labelled = False
                for turn, value in history(self.game, side, metric):
                    last_turn = max(last_turn, turn)
                    if value is None:
                        series = None
                        continue
                    if series is None:
                        series = QLineSeries()
                        series.setName("BLUFOR" if side.is_blue else "OPFOR")
                        series.setPen(
                            QPen(QColor("#8FC3F0" if side.is_blue else "#E8B79E"), 2)
                        )
                        series.setPointsVisible(True)
                        chart.addSeries(series)
                        if labelled:
                            for marker in chart.legend().markers(series):
                                marker.setVisible(False)
                        labelled = True
                    series.append(turn, value)
                    values.append(value)
            if not values:
                chart.setTitle(
                    f"{title} · No info"
                    if limited
                    else f"{title} · no recorded data yet"
                )
            elif limited:
                chart.setTitle(f"{title} · reported figures")
            x = QValueAxis()
            x.setTitleText("Turn")
            x.setLabelFormat("%.0f")
            step = max(1, math.ceil(last_turn / 5))
            end = max(step, math.ceil(last_turn / step) * step)
            x.setRange(0, end)
            x.setTickCount(end // step + 1)
            y = QValueAxis()
            y.setTitleText(units)
            low, high = min([0.0] + values), max([1.0] + values)
            if limited and low >= 0:
                # Integer counts must not produce repeated fractional tick labels.
                interval = max(1, math.ceil(high / 4))
                y.setRange(0, interval * 4)
            else:
                y.setRange(low * 1.1, high * 1.1)
            y.setLabelFormat("%.0f")
            for axis, alignment in (
                (x, Qt.AlignmentFlag.AlignBottom),
                (y, Qt.AlignmentFlag.AlignLeft),
            ):
                if limited and not values:
                    axis.setVisible(False)
                axis.setLabelsColor(QColor("#B7C6D2"))
                axis.setTitleBrush(QColor("#B7C6D2"))
                axis.setGridLineColor(QColor("#33414F"))
                chart.addAxis(axis, alignment)
                for line in chart.series():
                    line.attachAxis(axis)
            view = QChartView(chart)
            view.setRenderHint(QPainter.RenderHint.Antialiasing)
            view.setMinimumHeight(290)
            self.charts.addWidget(view)
        self.charts.addStretch()
