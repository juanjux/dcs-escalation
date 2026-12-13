"""CurrentHill Tu-160M2 loads its declared cruise-missile racks."""

import pickle
from pathlib import Path
from zipfile import ZipFile

import pytest
from dcs import Mission, Point, lua
from dcs.countries import Russia
from dcs.payloads import PayloadDirectories
from dcs.terrain import Caucasus
from dcs.unittype import FlyingType
from dcs.weapons_data import weapon_ids

from game import persistency
from game.ato.flighttype import FlightType
from game.ato.loadouts import Loadout
from game.data.weapons import Pylon, Weapon
from game.dcs.aircrafttype import AircraftType
from pydcs_extensions.russianmilitaryassetspack.russianmilitaryassetspack import (
    CH_Tu_160M2,
)


@pytest.fixture(autouse=True)
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)
    monkeypatch.setattr(
        PayloadDirectories,
        "payload_dirs",
        classmethod(lambda cls: iter([Path("resources/customized_payloads")])),
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)
    monkeypatch.setattr(CH_Tu_160M2, "payloads", None)


def test_strike_preset_serializes_the_currenthill_missile_racks(tmp_path: Path) -> None:
    aircraft = AircraftType.named("[CH] Tu-160M2")
    loadout = Loadout.default_for_task_and_aircraft(FlightType.STRIKE, CH_Tu_160M2)
    actual = {}
    for number, weapon in loadout.pylons.items():
        assert weapon is not None
        actual[number] = weapon.clsid
    assert actual == {
        1: "{CH_Tu160M2_Kh101x6}",
        2: "{CH_Tu160M2_Kh101x6}",
    }
    mission = Mission(Caucasus())
    group = mission.flight_group_inflight(
        mission.country("Russia"),
        "Test bomber",
        CH_Tu_160M2,
        Point(0, 0, mission.terrain),
        7000,
        250,
    )
    for number, weapon in loadout.pylons.items():
        assert weapon is not None
        assert weapon.launch_range is not None
        assert Pylon.for_aircraft(aircraft, number).can_equip(weapon)
        Pylon.for_aircraft(aircraft, number).equip(group.units[0], weapon)
    output = tmp_path / "tu160.miz"
    mission.save(str(output))
    with ZipFile(output) as archive:
        saved = lua.loads(archive.read("mission").decode())["mission"]
    country = next(
        c for c in saved["coalition"]["red"]["country"].values() if c["id"] == Russia.id
    )
    unit = next(iter(country["plane"]["group"].values()))["units"][1]
    assert {n: p["CLSID"] for n, p in unit["payload"]["pylons"].items()} == {
        1: "{CH_Tu160M2_Kh101x6}",
        2: "{CH_Tu160M2_Kh101x6}",
    }


@pytest.mark.parametrize(
    ("old", "current"),
    [
        ("{Tu160M2_Kh101x6}", "{CH_Tu160M2_Kh101x6}"),
        ("{CH_Kh555x6}", "{CHAP_Kh555x6}"),
    ],
)
def test_existing_campaign_weapon_migrates_and_fits_both_pylons(
    old: str, current: str
) -> None:
    weapon = Weapon.with_clsid(current)
    assert weapon is not None
    legacy = object.__new__(Weapon)
    legacy.__dict__.update(
        {
            "clsid": old,
            "weapon_group": weapon.weapon_group,
            "pydcs_data": {"clsid": old, "name": "Old rack", "weight": 100},
        }
    )
    loaded = pickle.loads(pickle.dumps(legacy))
    assert loaded.clsid == current
    assert loaded.pydcs_data["clsid"] == current
    aircraft = AircraftType.named("[CH] Tu-160M2")
    assert all(
        Pylon.for_aircraft(aircraft, number).can_equip(loaded) for number in (1, 2)
    )


def test_unknown_saved_weapon_keeps_its_metadata() -> None:
    reference = Weapon.with_clsid("{CH_Tu160M2_Kh101x6}")
    assert reference is not None
    custom_data = {"clsid": "{UNKNOWN_MOD_RACK}", "name": "Custom rack", "weight": 100}
    saved = object.__new__(Weapon)
    saved.__dict__.update(
        {
            "clsid": custom_data["clsid"],
            "weapon_group": reference.weapon_group,
            "pydcs_data": custom_data,
        }
    )
    loaded = pickle.loads(pickle.dumps(saved))
    assert loaded.clsid == custom_data["clsid"]
    assert loaded.pydcs_data == custom_data


def test_unmigrated_registered_weapon_keeps_cached_mod_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clsid = "{VSN-Aspide}"
    reference = Weapon.with_clsid(clsid)
    assert reference is not None
    assert clsid not in weapon_ids
    monkeypatch.delitem(reference.__dict__, "pydcs_data", raising=False)
    saved_data = {"clsid": clsid, "name": "Aspide", "weight": 240}
    saved = object.__new__(Weapon)
    saved.__dict__.update(
        {
            "clsid": clsid,
            "weapon_group": reference.weapon_group,
            "pydcs_data": saved_data,
        }
    )
    loaded = pickle.loads(pickle.dumps(saved))
    assert loaded.clsid == clsid
    assert loaded.pydcs_data == saved_data
