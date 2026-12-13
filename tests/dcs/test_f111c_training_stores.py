"""F-111C loadout choices match its declared practice-bomb stations."""

from pathlib import Path

import pytest
from dcs.weapons_data import Weapons

from game import persistency
from game.data.weapons import Pylon, Weapon
from game.dcs.aircrafttype import AircraftType


@pytest.fixture(autouse=True)
def setup(tmp_path: Path) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)


@pytest.mark.parametrize("station", (4, 5, 8, 9))
def test_f111c_practice_stations_exclude_undeclared_bdu45(station: int) -> None:
    aircraft = AircraftType.named("F-111C Aardvark")
    pylon = Pylon.for_aircraft(aircraft, station)
    for data in (
        Weapons.BDU_45___500lb_Practice_Bomb,
        Weapons.BDU_45B___500lb_Practice_Bomb,
    ):
        clsid = data["clsid"]
        assert isinstance(clsid, str)
        weapon = Weapon.with_clsid(clsid)
        assert weapon is not None
        assert not pylon.can_equip(weapon)
    bdu33_clsid = Weapons.BRU_41A___6_x_BDU_33___25lb_Practice_Bomb_LD["clsid"]
    assert isinstance(bdu33_clsid, str)
    bdu33 = Weapon.with_clsid(bdu33_clsid)
    assert bdu33 is not None
    assert pylon.can_equip(bdu33)
