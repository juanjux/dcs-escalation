import os

from game.data.weapons import Weapon
from pydcs_extensions import f16_pobit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_magazines_are_shared_on_each_side() -> None:
    from PySide6.QtWidgets import QApplication, QComboBox

    from qt_ui.windows.mission.flight.payload.QWeaponSettingsDialog import (
        QWeaponSettingsDialog,
    )

    app = QApplication.instance() or QApplication([])
    weapon = Weapon.with_clsid(f16_pobit.PIDSU)
    assert weapon is not None
    dialog = QWeaponSettingsDialog(weapon)
    left = dialog.setting_widgets["F16V_PIDS_L_FLARE"]
    assert isinstance(left, QComboBox)
    assert [left.itemData(i) for i in range(left.count())] == [0, 30, 60, 90]
    left.setCurrentIndex(left.findData(90))
    app.processEvents()
    assert dialog.get_settings_dict() == {
        "F16V_PIDS_L_CHAFF": 0,
        "F16V_PIDS_L_FLARE": 90,
        "F16V_PIDS_R_CHAFF": 30,
        "F16V_PIDS_R_FLARE": 60,
    }
    dialog.close()
