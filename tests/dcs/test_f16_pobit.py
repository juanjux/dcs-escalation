"""PoBIT and the stock Viper share one DCS ID and one preset file."""

import json
import pickle
from pathlib import Path
from zipfile import ZipFile

import pytest
from dcs import Mission, Point, lua
from dcs.countries import USA
from dcs.payloads import PayloadDirectories
from dcs.planes import F_16C_50
from dcs.terrain import Caucasus
from dcs.unittype import FlyingType

from game import persistency
from game.ato.flighttype import FlightType
from game.ato.loadouts import Loadout, set_default_loadout_override
from game.data.fueltanks import external_fuel
from game.data.weapons import Pylon, Weapon
from game.dcs.aircrafttype import AircraftType
from game.factions.faction import Faction
from game.theater.start_generator import ModSettings
from pydcs_extensions import f16_pobit as pobit

STOCK = "F-16CM Fighting Falcon (Block 50)"
PRESET = "PoBIT Familiarization"


@pytest.fixture(autouse=True)
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)
    monkeypatch.setattr(
        PayloadDirectories,
        "payload_dirs",
        classmethod(lambda cls: iter([Path("resources/customized_payloads")])),
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)
    monkeypatch.setattr(F_16C_50, "payloads", None)


def test_campaign_switch_and_shared_dcs_id() -> None:
    faction = Faction.from_dict(
        json.loads(
            Path("resources/factions/blufor_current.json").read_text(encoding="utf-8")
        )
    )
    stock = AircraftType.named(STOCK)
    mod = AircraftType.named(pobit.VARIANT)
    assert mod.flyable and mod.dcs_unit_type is stock.dcs_unit_type is F_16C_50
    assert stock in faction.all_aircrafts
    for enabled in (False, True, False):
        faction.apply_mod_settings(ModSettings(f16_pobit=enabled))
        assert stock in faction.aircraft
        assert (mod in faction.all_aircrafts) == enabled
    faction.aircraft.discard(stock)
    faction.apply_mod_settings(ModSettings(f16_pobit=True))
    assert mod not in faction.aircraft
    assert pickle.loads(pickle.dumps(mod)).variant_id == pobit.VARIANT


def test_catalogue_and_shared_preset_isolation() -> None:
    mod = AircraftType.named(pobit.VARIANT)
    available = {p.number: {w.clsid for w in p.allowed} for p in Pylon.iter_pylons(mod)}
    assert set(available) == set(range(1, 16))
    for clsid, stations in pobit.stations_by_clsid.items():
        assert {n for n, ids in available.items() if clsid in ids} == set(stations)
    assert available[14] == {pobit.AUX}
    assert available[15] == {pobit.PIDS}
    assert "{POBIT_F16V_APKWS_M151_BRU42_2R}" in available[7]
    assert "{POBIT_F16V_APKWS_M151_BRU42_2R}" not in available[3]
    assert PRESET in {load.name for load in Loadout.iter_for_aircraft(mod)}
    set_default_loadout_override(mod.payload_key, FlightType.FERRY, PRESET)
    assert (
        Loadout.default_for_task_and_aircraft(
            FlightType.FERRY, F_16C_50, variant=mod, use_player_override=True
        ).name
        == PRESET
    )
    for name in (STOCK, "F-2A"):
        base = AircraftType.named(name)
        assert not any(
            w.clsid in pobit.stations_by_clsid
            for p in Pylon.iter_pylons(base)
            for w in p.allowed
        )
        assert PRESET not in {load.name for load in Loadout.iter_for_aircraft(base)}
        set_default_loadout_override(base.payload_key, FlightType.FERRY, PRESET)
        assert (
            Loadout.default_for_task_and_aircraft(
                FlightType.FERRY, F_16C_50, variant=base, use_player_override=True
            ).name
            != PRESET
        )
    assert not mod.supports_payload(
        {15: {"CLSID": pobit.PIDS}, 3: {"CLSID": "LAU_88_AGM_65H_3"}}
    )
    tank_fuel = external_fuel(pobit.CFT)
    assert tank_fuel is not None and tank_fuel.pounds == pytest.approx(3060, abs=1)


def test_pobit_and_idf_keep_their_own_stations() -> None:
    from pydcs_extensions.f16i_idf.f16i_idf import inject_F16I, eject_F16I

    mod = AircraftType.named(pobit.VARIANT)
    try:
        inject_F16I()
        stations = {
            p.number: {w.clsid for w in p.allowed} for p in Pylon.iter_pylons(mod)
        }
        assert set(stations) == set(range(1, 16))
        assert not (stations[4] | stations[6]) & pobit.idf_stores
        assert stations[13] == {pobit.CFT}
        assert not mod.supports_payload({13: {"CLSID": "ALQ_184"}})
    finally:
        eject_F16I()


def test_player_aircraft_serializes_its_optional_equipment(tmp_path: Path) -> None:
    mod = AircraftType.named(pobit.VARIANT)
    mission = Mission(Caucasus())
    group = mission.flight_group_inflight(
        mission.country("USA"),
        "PoBIT",
        mod.dcs_unit_type,
        Point(0, 0, mission.terrain),
        3000,
        180,
    )
    unit = group.units[0]
    unit.set_player()
    unit.pylons.clear()
    payload = {
        1: "{POBIT_F16V_AIM120C7}",
        3: "{F16V_BRU61_4*GBU53}",
        10: "{F16V_aaq13_pod}",
        13: pobit.CFT,
        14: pobit.AUX,
        15: pobit.PIDS,
    }
    settings = {"F16V_PIDS_L_CHAFF": 30, "F16V_PIDS_L_FLARE": 60}
    for station, clsid in payload.items():
        weapon = Weapon.with_clsid(clsid)
        assert weapon is not None
        Pylon.for_aircraft(mod, station).equip(
            unit, weapon, settings if station == 15 else None
        )
    path = tmp_path / "PoBIT.miz"
    mission.save(str(path))
    with ZipFile(path) as archive:
        saved = lua.loads(archive.read("mission").decode())["mission"]
    usa = next(
        c for c in saved["coalition"]["blue"]["country"].values() if c["id"] == USA.id
    )
    player = usa["plane"]["group"][1]["units"][1]
    assert player["type"] == "F-16C_50" and player["skill"] == "Player"
    pylons = player["payload"]["pylons"]
    assert {n: p["CLSID"] for n, p in pylons.items()} == payload
    assert pylons[15]["settings"] == settings
