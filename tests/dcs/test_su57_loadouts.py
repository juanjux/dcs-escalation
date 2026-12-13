"""Su-57 defaults retain the installed mod's R-77PD stores."""

import pickle
from pathlib import Path
from zipfile import ZipFile

import pytest
from dcs import Mission, Point, lua
from dcs.countries import Russia
from dcs.payloads import PayloadDirectories
from dcs.unittype import FlyingType
from dcs.weapons_data import weapon_ids

from game import persistency
from game.ato import FlightType
from game.ato.loadouts import Loadout
from game.data.weapons import Pylon, Weapon
from game.dcs.aircrafttype import AircraftType
from pydcs_extensions.su57.su57 import Su_57


@pytest.fixture(autouse=True)
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)
    monkeypatch.setattr(
        PayloadDirectories,
        "payload_dirs",
        classmethod(lambda cls: iter([Path("resources/customized_payloads")])),
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)
    monkeypatch.setattr(Su_57, "payloads", None)


@pytest.mark.parametrize(
    "task",
    [
        FlightType.BARCAP,
        FlightType.TARCAP,
        FlightType.INTERCEPTION,
        FlightType.ESCORT,
        FlightType.SWEEP,
        FlightType.STRIKE,
        FlightType.CAS,
        FlightType.ANTISHIP,
        FlightType.SEAD,
        FlightType.DEAD,
        FlightType.OCA_RUNWAY,
    ],
)
def test_default_payload_exports_live_r77pd(task: FlightType, tmp_path: Path) -> None:
    loadout = Loadout.default_for_task_and_aircraft(task, Su_57)
    assert loadout.pylons
    weapons = [weapon for weapon in loadout.pylons.values() if weapon is not None]
    assert any(weapon.clsid == "{RVV-PD}" for weapon in weapons)
    assert all(weapon.clsid != "{RVV-AE}" for weapon in weapons)
    aircraft = AircraftType.named("Su-57 Felon")
    mission = Mission()
    group = mission.flight_group_inflight(
        mission.country("Russia"),
        "Test Su-57",
        Su_57,
        Point(0, 0, mission.terrain),
        6000,
        850,
    )
    group.units[0].pylons = {}
    for number, weapon in loadout.pylons.items():
        assert weapon is not None
        pylon = Pylon.for_aircraft(aircraft, number)
        assert pylon.can_equip(weapon)
        pylon.equip(group.units[0], weapon)
    output = tmp_path / "su57.miz"
    mission.save(output)
    with ZipFile(output) as archive:
        saved = lua.loads(archive.read("mission").decode())["mission"]
    country = next(
        c for c in saved["coalition"]["red"]["country"].values() if c["id"] == Russia.id
    )
    unit = next(iter(country["plane"]["group"].values()))["units"][1]
    assert {
        number: pylon["CLSID"] for number, pylon in unit["payload"]["pylons"].items()
    } == {
        number: weapon.clsid
        for number, weapon in loadout.pylons.items()
        if weapon is not None
    }


def test_saved_r77pd_migrates_with_cached_payload() -> None:
    current = Weapon.with_clsid("{RVV-PD}")
    assert current is not None
    assert current.pydcs_data == weapon_ids["{RVV-PD}"]
    assert current.pydcs_data["weight"] == 250
    saved = object.__new__(Weapon)
    saved.__dict__.update(
        clsid="{RVV-AE}",
        weapon_group=current.weapon_group,
        pydcs_data={"clsid": "{RVV-AE}", "name": "Old R-77PD", "weight": 250},
    )
    restored = pickle.loads(pickle.dumps(saved))
    assert restored.clsid == "{RVV-PD}"
    assert restored.pydcs_data["clsid"] == "{RVV-PD}"
    aircraft = AircraftType.named("Su-57 Felon")
    assert all(
        Pylon.for_aircraft(aircraft, station).can_equip(restored)
        for station in (1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14)
    )
