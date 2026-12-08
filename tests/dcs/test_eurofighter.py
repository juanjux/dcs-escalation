"""The Eurofighter 2.0 has the same DCS ID as 1.1.4 and different stations."""

from pathlib import Path
from zipfile import ZipFile

import pytest
from dcs import Mission, Point, lua
from dcs.countries import USA
from dcs.payloads import PayloadDirectories
from dcs.terrain import Caucasus
from dcs.unittype import FlyingType

from game import persistency
from game.ato.flighttype import FlightType
from game.ato.loadouts import Loadout, set_default_loadout_override
from game.data.weapons import Pylon, Weapon
from game.dcs.aircrafttype import AircraftType
from pydcs_extensions.eurofighter import Eurofighter


def test_campaign_defaults_and_saved_legacy_loadouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)
    monkeypatch.setattr(
        PayloadDirectories,
        "payload_dirs",
        classmethod(lambda cls: iter([Path("resources/customized_payloads")])),
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)
    monkeypatch.setattr(Eurofighter, "payloads", None)
    aircraft = AircraftType.named("Eurofighter Typhoon")
    assert aircraft.dcs_unit_type is Eurofighter
    assert {p.number for p in Pylon.iter_pylons(aircraft)} == set(range(1, 15))
    # A stock store from 1.1.4 still exists in DCS, but its old station is tank only.
    old_pylons = {1: {"num": 3, "CLSID": "{GBU-31}"}}
    payloads = Eurofighter.load_payloads()
    payloads["Legacy"] = {"name": "Legacy", "pylons": old_pylons, "tasks": {}}
    set_default_loadout_override("Eurofighter", FlightType.STRIKE, "Legacy")
    assert not aircraft.supports_payload(old_pylons)
    assert "Legacy" not in {p.name for p in Loadout.iter_for_aircraft(aircraft)}
    assert FlightType.SEAD not in aircraft.task_priorities
    for role in aircraft.task_priorities:
        loadout = Loadout.default_for_task_and_aircraft(
            role, Eurofighter, use_player_override=True
        )
        assert loadout.pylons, role
        assert aircraft.supports_payload(
            {
                n: {"CLSID": weapon.clsid}
                for n, weapon in loadout.pylons.items()
                if weapon
            }
        )
    strike = Loadout.default_for_task_and_aircraft(
        FlightType.STRIKE, Eurofighter, use_player_override=True
    )
    assert strike.name == "Eurofighter 2.0 Paveway IV"
    mission = Mission(Caucasus())
    group = mission.flight_group_inflight(
        mission.country("USA"),
        "Typhoon",
        Eurofighter,
        Point(0, 0, mission.terrain),
        3000,
        180,
    )
    unit = group.units[0]
    unit.set_player()
    unit.fuel = Eurofighter.fuel_max
    unit.set_property("IRST", True)
    unit.pylons.clear()
    for n, weapon in strike.pylons.items():
        if weapon is not None:
            Pylon.for_aircraft(aircraft, n).equip(unit, weapon)
    legacy = Weapon.with_clsid("{GBU-31}")
    assert legacy is not None
    Pylon.for_aircraft(aircraft, 3).equip(unit, legacy)
    path = tmp_path / "Eurofighter.miz"
    mission.save(str(path))
    with ZipFile(path) as archive:
        saved = lua.loads(archive.read("mission").decode())["mission"]
    country = next(
        c for c in saved["coalition"]["blue"]["country"].values() if c["id"] == USA.id
    )
    player = country["plane"]["group"][1]["units"][1]
    assert player["type"] == "Eurofighter" and player["skill"] == "Player"
    assert isinstance(player["callsign"], dict)
    assert player["payload"]["fuel"] == Eurofighter.fuel_max
    assert player["payload"]["chaff"] == 320 and player["payload"]["flare"] == 36
    assert player["AddPropAircraft"]["IRST"] is True
    assert {n: p["CLSID"] for n, p in player["payload"]["pylons"].items()} == {
        n: weapon.clsid for n, weapon in strike.pylons.items() if weapon is not None
    }


def test_saved_store_removed_in_2_0_can_still_be_loaded() -> None:
    old = Weapon.__new__(Weapon)
    known = Weapon.with_clsid("{Meteor}")
    assert known is not None
    old.__setstate__(
        {"clsid": "{EF_rb15_antiship}", "weapon_group": known.weapon_group}
    )
    assert old.clsid == "{EF_rb15_antiship}"
    assert not Pylon.for_aircraft(
        AircraftType.named("Eurofighter Typhoon"), 4
    ).can_equip(old)
