"""OH-6A CAS retains the registered door gun and minigun loadout."""

import pickle
from pathlib import Path

import pytest
from dcs.payloads import PayloadDirectories
from dcs.unittype import FlyingType

from game import persistency
from game.ato.flighttype import FlightType
from game.ato.loadouts import Loadout
from game.data.weapons import Pylon, Weapon
from game.dcs.aircrafttype import AircraftType
from pydcs_extensions.oh6.oh6 import OH_6A


@pytest.fixture(autouse=True)
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)
    monkeypatch.setattr(
        PayloadDirectories,
        "payload_dirs",
        classmethod(lambda cls: iter([Path("resources/customized_payloads")])),
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)
    monkeypatch.setattr(OH_6A, "payloads", None)


@pytest.mark.parametrize("task", (FlightType.CAS, FlightType.BAI))
def test_default_payload_keeps_registered_guns(task: FlightType) -> None:
    aircraft = AircraftType.named("OH-6A Cayuse")
    loadout = Loadout.default_for_task_and_aircraft(task, OH_6A)
    assert loadout.name != "Empty"
    for station, clsid in ((8, "{OH-6_M134_Minigun}"), (11, "{OH-6_M60_Door}")):
        weapon = loadout.pylons[station]
        assert weapon is not None
        assert weapon.clsid == clsid
        assert Pylon.for_aircraft(aircraft, station).can_equip(weapon)
        assert weapon.pydcs_data["clsid"] == clsid


@pytest.mark.parametrize(
    ("old", "current"),
    (
        ("{OH-6 M134 Minigun}", "{OH-6_M134_Minigun}"),
        ("{OH-6 M60 Door}", "{OH-6_M60_Door}"),
    ),
)
def test_saved_guns_migrate_cached_payload_identity(old: str, current: str) -> None:
    reference = Weapon.with_clsid(current)
    assert reference is not None
    saved = object.__new__(Weapon)
    saved.__dict__.update(
        {
            "clsid": old,
            "weapon_group": reference.weapon_group,
            "pydcs_data": {"clsid": old, "name": "Saved gun", "weight": 100},
        }
    )
    loaded = pickle.loads(pickle.dumps(saved))
    assert loaded.clsid == current
    assert loaded.pydcs_data["clsid"] == current
