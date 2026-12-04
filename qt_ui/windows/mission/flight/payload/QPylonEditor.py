import logging
import operator
from typing import Optional

from PySide6.QtWidgets import QComboBox, QWidget, QHBoxLayout, QPushButton, QMessageBox
from PySide6.QtGui import QIcon
from PySide6.QtCore import Qt, Signal

from game import Game
from game.ato.flight import Flight
from game.ato.flightmember import FlightMember
from pydcs_extensions import f16_pobit

from game.ato.loadouts import Loadout
from game.data.weapons import Pylon, Weapon
from qt_ui.blocksignals import block_signals
from qt_ui.widgets.searchablecombo import SearchableComboBox
from .QWeaponSettingsDialog import QWeaponSettingsDialog


class QPylonEditor(QWidget):
    def __init__(
        self, game: Game, flight: Flight, flight_member: FlightMember, pylon: Pylon
    ) -> None:
        super().__init__()
        self.flight = flight
        self.flight_member = flight_member
        self.pylon = pylon
        self.game = game
        self.has_added_clean_item = False
        self.show_training = False

        # Create layout
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)

        # Create combobox for weapon selection. Searchable: a Hornet pylon takes
        # most of the American inventory, and finding the TALD among sixty rocket
        # pods is scrolling rather than choosing.
        self.weapon_combo = SearchableComboBox(placeholder="Type to find a weapon…")
        current = self.flight_member.loadout.pylons.get(self.pylon.number)

        if self.game.settings.restrict_weapons_by_date:
            weapons = pylon.available_on(
                self.game.date, flight.squadron.coalition.faction
            )
        else:
            weapons = pylon.allowed
        self.allowed_weapons = sorted(weapons, key=operator.attrgetter("name"))
        self._populate_weapons(current)

        self.weapon_combo.currentIndexChanged.connect(self.on_pylon_change)
        layout.addWidget(self.weapon_combo, 1)

        # Create settings button (initially hidden)
        self.settings_button = QPushButton()
        self.settings_button.setIcon(QIcon.fromTheme("preferences-system"))
        self.settings_button.setText("⚙")  # Gear emoji as fallback
        self.settings_button.setMaximumWidth(30)
        self.settings_button.setToolTip("Configure weapon settings")
        self.settings_button.clicked.connect(self.open_settings_dialog)
        self.settings_button.setVisible(False)
        layout.addWidget(self.settings_button)

        self.update_settings_button_visibility()

    def _populate_weapons(self, current: Optional[Weapon]) -> None:
        # Rebuilding only changes the choices, never the loadout or its settings.
        with block_signals(self.weapon_combo):
            self.weapon_combo.clear()
            self.weapon_combo.addItem("None", None)
            for weapon in self.allowed_weapons:
                if self.show_training or not weapon.is_training_or_non_combat:
                    self.weapon_combo.addItem(weapon.name, weapon)
            if self.has_added_clean_item:
                self.weapon_combo.addItem("Clean", Weapon.with_clsid("<CLEAN>"))
            if current is not None:
                index = self.weapon_combo.findData(current)
                if index < 0:
                    self.weapon_combo.addItem(current.name, current)
                    index = self.weapon_combo.count() - 1
                self.weapon_combo.setCurrentIndex(index)

    def set_show_training(self, show: bool) -> None:
        self.show_training = show
        self._populate_weapons(self.weapon_combo.currentData())

    def update_settings_button_visibility(self) -> None:
        """Show/hide settings button based on whether current weapon has settings."""
        weapon = self.weapon_combo.currentData()
        if weapon is not None and weapon.has_settings():
            self.settings_button.setVisible(True)
        else:
            self.settings_button.setVisible(False)

    def open_settings_dialog(self) -> None:
        """Open the weapon settings dialog."""
        weapon = self.weapon_combo.currentData()
        if weapon is None:
            return

        stored_settings = self.flight_member.loadout.pylon_settings.get(
            self.pylon.number
        )
        current_settings = stored_settings
        # Show what the mission will fly: the seeker head matched to the target.
        targets: tuple[str, ...] = ()
        if (
            not self.flight_member.is_player
            or self.game.settings.apply_target_overrides_to_loadouts
        ):
            targets = Loadout.target_unit_ids(self.flight.package.target)
            current_settings = weapon.settings_for_target(current_settings, targets)

        dialog = QWeaponSettingsDialog(weapon, current_settings, self)
        if dialog.exec():
            # Save the settings
            settings_dict = weapon.strip_target_settings(
                {**(stored_settings or {}), **dialog.get_settings_dict()},
                targets,
                stored_settings,
            )
            self.flight_member.loadout.pylon_settings[self.pylon.number] = settings_dict
            logging.info(
                f"Updated settings for pylon {self.pylon.number}: {settings_dict}"
            )

    #: Emitted after a store is put on this pylon or taken off it. The fuel figure
    #: has to follow: a drop tank is a third of what a strike loadout carries.
    pylon_changed = Signal()

    def on_pylon_change(self) -> None:
        selected: Optional[Weapon] = self.weapon_combo.currentData()
        if self.flight.unit_type.dcs_unit_type.id == f16_pobit.DCS_ID:
            stations = {
                n: {"CLSID": w.clsid}
                for n, w in self.flight_member.loadout.pylons.items()
                if w is not None and n != self.pylon.number
            }
            if selected is not None:
                stations[self.pylon.number] = {"CLSID": selected.clsid}
            if not self.flight.unit_type.supports_payload(stations):
                QMessageBox.warning(
                    self,
                    "Incompatible stores",
                    "PIDS+ cannot be combined with LAU-88 on stations 3 and 7.",
                )
                current = self.flight_member.loadout.pylons.get(self.pylon.number)
                with block_signals(self.weapon_combo):
                    self.weapon_combo.setCurrentIndex(
                        self.weapon_combo.findData(current)
                    )
                return
        self.flight_member.loadout.pylons[self.pylon.number] = selected

        # Clear settings when weapon changes
        if self.pylon.number in self.flight_member.loadout.pylon_settings:
            del self.flight_member.loadout.pylon_settings[self.pylon.number]

        self.update_settings_button_visibility()

        if selected is None:
            logging.debug(f"Pylon {self.pylon.number} emptied")
        else:
            logging.debug(f"Pylon {self.pylon.number} changed to {selected.name}")
        self._populate_weapons(selected)
        self.pylon_changed.emit()

    def weapon_from_loadout(self, loadout: Loadout) -> Optional[Weapon]:
        weapon = loadout.pylons.get(self.pylon.number)
        if weapon is None:
            return None
        # TODO: Fix pydcs to support the <CLEAN> "weapon".
        # These are not exported in the pydcs weapon map, which causes the pydcs pylon
        # exporter to fail to include them in the supported list. Since they aren't
        # known to be compatible (and we can't show them as compatible for *every*
        # pylon, because they aren't), we won't have populated a "Clean" weapon when
        # creating the selection list, so it's not selectable. To work around this, add
        # the item to the list the first time it's encountered for the pylon.
        #
        # A similar hack exists in Pylon to support forcibly equipping this even when
        # it's not known to be compatible.
        if weapon.clsid == "<CLEAN>":
            if not self.has_added_clean_item:
                self.weapon_combo.addItem("Clean", weapon)
                self.has_added_clean_item = True
        elif weapon.is_training_or_non_combat:
            if self.weapon_combo.findData(weapon) < 0:
                self.weapon_combo.addItem(weapon.name, weapon)
        return weapon

    def matching_weapon_name(self, loadout: Loadout) -> str:
        if self.game.settings.restrict_weapons_by_date:
            # Always apply target overrides for AI, only for players if setting is enabled
            should_apply_overrides = (
                not self.flight_member.is_player
                or self.game.settings.apply_target_overrides_to_loadouts
            )
            target = self.flight.package.target if should_apply_overrides else None
            loadout = loadout.degrade_for_date(
                self.flight.unit_type,
                self.game.date,
                self.flight.squadron.coalition.faction,
                target,
            )
        weapon = self.weapon_from_loadout(loadout)
        if weapon is None:
            return "None"
        return weapon.name

    def set_flight_member(self, flight_member: FlightMember) -> None:
        self.flight_member = flight_member
        self.set_from(self.flight_member.loadout)

    def set_from(self, loadout: Loadout) -> None:
        self.weapon_combo.setCurrentText(self.matching_weapon_name(loadout))
        self._populate_weapons(self.weapon_combo.currentData())
        self.update_settings_button_visibility()
