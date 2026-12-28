"""Manage the player's service without exposing hostile personnel."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from dcs.mapping import LatLng, Point
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)

from game.groundmovement.orders import GroundPosition
from game.server import EventStream
from game.spies.air import agent_task, radius_nm, schedule, transports
from game.spies.reports import report, stages
from game.spies.service import (
    CAP,
    PRICE,
    Agent,
    buy,
    is_base,
    move,
    owner,
    service,
    sites,
)
from game.theater import ControlPoint
from game.theater.player import Player
from qt_ui.models import GameModel
from qt_ui.widgets.searchablecombo import SearchableComboBox
from qt_ui.windows.GameUpdateSignal import GameUpdateSignal


class EspionageTab(QWidget):
    title_changed = Signal(str)

    def __init__(self, cp: ControlPoint, game_model: GameModel):
        super().__init__()
        self.cp = cp
        self.model = game_model
        assert game_model.game is not None
        self.game = game_model.game
        self.net = service(self.game)
        self.locations = sites(self.game)
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.summary = QLabel()
        header.addWidget(self.summary, 1)
        self.recruit = QPushButton(f"Recruit here · ${PRICE}M")
        self.recruit.setVisible(cp.captured.is_blue)
        self.recruit.clicked.connect(self._buy)
        header.addWidget(self.recruit)
        layout.addLayout(header)
        self.roster = QTreeWidget()
        self.roster.setRootIsDecorated(False)
        self.roster.setStyleSheet("QTreeWidget::item { padding: 6px 8px; }")
        self.roster.setUniformRowHeights(True)
        self.roster.setHeaderLabels(
            ["Agent", "Experience", "Assignment", "Location / destination"]
        )
        for col in range(3):
            self.roster.header().setSectionResizeMode(
                col, QHeaderView.ResizeMode.ResizeToContents
            )
        self.roster.itemSelectionChanged.connect(self._select)
        layout.addWidget(self.roster, 1)

        row = QHBoxLayout()
        self.target = SearchableComboBox(
            placeholder="Search sites or choose GPS position"
        )
        self.target.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.target.addItem("GPS position", None)
        for obj in sorted(self.locations.values(), key=lambda o: o.name):
            kind = "Base" if is_base(obj) else obj.category
            side = "Allied" if owner(obj).is_blue else "Enemy"
            self.target.addItem(f"{obj.name} · {kind} · {side}", str(obj.id))
        self.target.setCurrentIndex(self.target.findData(str(cp.id)))
        self.target.currentIndexChanged.connect(self._select)
        row.addWidget(self.target, 2)
        self.gps = QLineEdit()
        self.gps.setPlaceholderText("Latitude, longitude (decimal)")
        row.addWidget(self.gps, 2)
        self.walk = QPushButton("Move overland")
        self.walk.clicked.connect(self._move)
        row.addWidget(self.walk)
        layout.addLayout(row)
        air = QHBoxLayout()
        self.planes = SearchableComboBox(placeholder="Search transport squadrons")
        self.planes.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        air.addWidget(self.planes, 1)
        self.fly = QPushButton()
        self.fly.clicked.connect(self._fly)
        air.addWidget(self.fly)
        layout.addLayout(air)
        self.hint = QLabel()
        self.message = QLabel()
        for label in (self.hint, self.message):
            label.setWordWrap(True)
            layout.addWidget(label)

    def _coordinates(self, a: Agent) -> str:
        pos = Point(a.position.x, a.position.z, self.game.theater.terrain).latlng()
        return f"{pos.lat:.4f}, {pos.lng:.4f}"

    def _assignment(self, a: Agent) -> tuple[str, str]:
        site = self.locations.get(a.site) if a.site else None
        dest = self.locations.get(a.destination) if a.destination else None
        if a.extraction is not None:
            action = "Exfiltration planned" if a.flight else "Exfiltrate this turn"
            return action, f"{site.name if site else ''} · {self._coordinates(a)}"
        if a.journey or a.flight:
            return (
                "In transit" if a.journey else "Infiltration planned",
                self._coordinates(a) + " → " + (dest.name if dest else "GPS"),
            )
        if not site:
            return "In the field", self._coordinates(a)
        if owner(site).is_blue:
            active = a in self.net.at(Player.BLUE, site.id)[:CAP]
            return ("Counterintelligence" if active else "Idle"), site.name
        d = report(self.game, Player.BLUE, site)
        task = "Informant" if a.pilot else "Infiltrating"
        return f"{task} · {d.level if d else 0}/{len(stages(site))}", site.name

    def refresh(self, focus: Agent | None = None) -> None:
        local = self.net.at(Player.BLUE, self.cp.id)
        idle = max(0, len(local) - CAP)
        suffix = f" · {idle} idle" if idle else ""
        self.title_changed.emit(f"Espionage  {len(local)}{suffix}")
        self.summary.setText(
            f"{self.cp.name} · {min(len(local), CAP)}/{CAP} active{suffix}    |    All allied agents"
        )
        self.recruit.setEnabled(self.game.blue.budget >= PRICE)
        agents = sorted(
            (a for a in self.net.agents if a.side.is_blue),
            key=lambda a: (a.extraction is None, a.site != self.cp.id, a.name),
        )
        self.roster.blockSignals(True)
        self.roster.clear()
        for a in agents:
            item = QTreeWidgetItem(
                [a.name, f"{a.rank} · {a.xp} XP", *self._assignment(a)]
            )
            if a.extraction is not None or item.text(2) == "Idle":
                item.setForeground(2, QColor("#F4B969"))
            elif a.pilot or (a.stationed and a.owner == Player.RED):
                item.setForeground(2, QColor("#80E1BD"))
            item.setToolTip(3, item.text(3))
            item.setData(0, Qt.ItemDataRole.UserRole, str(a.id))
            self.roster.addTopLevelItem(item)
            if a is (focus or agents[0]):
                self.roster.setCurrentItem(item)
        self.roster.blockSignals(False)
        selected = self.roster.currentItem()
        if selected is not None:
            self.roster.scrollToItem(selected)
        self._select()

    def _selected(self) -> Agent | None:
        row = self.roster.currentItem()
        if row is None:
            return None
        key = row.data(0, Qt.ItemDataRole.UserRole)
        return next(
            (a for a in self.net.agents if a.side.is_blue and str(a.id) == key), None
        )

    def _destination(self) -> Any:
        key = self.target.currentData()
        return self.locations.get(UUID(key)) if key else None

    def _select(self) -> None:
        a = self._selected()
        dest = self._destination()
        self.message.clear()
        free = bool(a and not a.pilot and not a.flight and a.extraction is None)
        self.target.setEnabled(free)
        self.target.setVisible(free)
        self.walk.setVisible(free)
        gps = self.target.currentIndex() == 0
        full = bool(
            dest
            and owner(dest).is_red
            and self.net.reserved(Player.BLUE, dest.id, a) >= CAP
        )
        self.walk.setEnabled(
            free
            and not full
            and (gps or (dest is not None and a is not None and a.site != dest.id))
        )
        self.gps.setVisible(gps and free)
        recovery = bool(a and a.extraction is not None)
        self.planes.clear()
        self.options = transports(self.game, a) if a else []
        for sq in self.options:
            self.planes.addItem(
                f"{sq.name} · {sq.aircraft.display_name} · {sq.location.name}"
            )
        if not self.options:
            self.planes.addItem(
                "No available transport helicopter"
                if recovery
                else "No available transport at this agent’s base"
            )
        can_plan = bool(a and not a.pilot and not a.flight)
        self.planes.setVisible(can_plan)
        self.fly.setVisible(can_plan)
        self.planes.setEnabled(bool(self.options))
        self.fly.setEnabled(
            bool(
                self.options
                and (recovery or (dest and not full and owner(dest).is_red))
            )
        )
        self.fly.setText(f"Plan {agent_task(recovery)}")
        if a and a.flight:
            text = "Flight scheduled. Edit the flight in the ATO to assign a player or delete it to cancel."
        elif recovery:
            text = f"This turn only. Land a transport helicopter within {radius_nm(recovery)} nm of the orange smoke at the coordinates shown."
        elif a and a.pilot:
            text = "This pilot supplies intelligence while continuing to fly. Informants cannot be reassigned."
        elif full:
            text = "Two agents are already infiltrating this site or on their way."
        else:
            text = (
                "The two most experienced agents at each allied site provide counterintelligence. "
                "Move at 150% of ground group speed or insert from a local transport. "
                f"Fly a transport plane or land a helicopter anywhere within {radius_nm(recovery)} nm of the enemy site."
            )
        self.hint.setText(text)

    def _done(
        self, a: Agent, text: str, previous: UUID | None = None, flight: Any = None
    ) -> None:
        with EventStream.event_context() as events:
            if flight:
                events.new_flight(flight)
            for key in {a.site, previous}:
                if key and (site := self.locations.get(key)):
                    if is_base(site):
                        events.update_control_point(site)
                    else:
                        events.update_tgo(site)
        self.refresh(a)
        self.message.setText(text)

    def _buy(self) -> None:
        try:
            a = buy(self.game, Player.BLUE, self.cp)
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        GameUpdateSignal.get_instance().updateBudget(self.game)
        self._done(a, f"{a.name} recruited at {self.cp.name}.")

    def _move(self) -> None:
        a = self._selected()
        if not a:
            return
        dest = self._destination()
        previous = a.site
        gps = None
        if dest is None:
            try:
                lat, lon = map(float, self.gps.text().split(","))
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise ValueError
                p = Point.from_latlng(LatLng(lat, lon), self.game.theater.terrain)
                gps = GroundPosition(p.x, p.y)
            except ValueError:
                self.message.setText(
                    "Enter latitude and longitude in decimal degrees, separated by a comma."
                )
                return
        try:
            turns = move(self.game, a, dest, gps=gps)
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self._done(a, f"{a.name} dispatched · {turns} turn(s) to arrival.", previous)

    def _fly(self) -> None:
        a = self._selected()
        if not a or not self.options:
            return
        try:
            flight = schedule(
                self.game,
                a,
                self.options[self.planes.currentIndex()],
                self._destination(),
                add_package=self.model.ato_model_for(Player.BLUE).add_package,
            )
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        self._done(
            a,
            f"{flight.flight_type} · {flight.package.target.name} added to the ATO.",
            flight=flight,
        )
