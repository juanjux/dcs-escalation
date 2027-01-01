"""PoBIT and the stock Viper share a DCS ID but have separate defaults."""

import json
import pickle
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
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
from game.missiongenerator.aircraft.flightgroupconfigurator import (
    FlightGroupConfigurator,
)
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


def test_pobit_helmet_uses_the_installed_profile_unless_overridden() -> None:
    mod = AircraftType.named(pobit.VARIANT)
    key = "HelmetMountedDevice"
    helmet = next(p for p in mod.iter_props() if p.identifier == key)
    assert helmet.default == -1 and helmet.values is not None
    assert helmet.values[3] == "Scorpion HMD" and helmet.values[4] == "Scorpion NVG"
    stock = next(
        p for p in AircraftType.named(STOCK).iter_props() if p.identifier == key
    )
    assert stock.default == 1 and stock.values is not None and 3 not in stock.values

    generator: Any = MagicMock()
    generator.flight.unit_type = mod
    generator.game.settings.restrict_props_by_date = False
    choices = [{}, {key: -1}, {key: 1}, {key: 3}, {key: 4}]
    generator.flight.iter_members.return_value = [
        SimpleNamespace(properties=props, weapon_laser_code=None) for props in choices
    ]
    units = [MagicMock() for _ in choices]
    generator.group.units = units
    for unit in units:
        unit.unit_type.datalink_networkable.return_value = False
    FlightGroupConfigurator.setup_props(generator)
    for unit in units[:2]:
        unit.set_property.assert_not_called()
    for unit, selected, native in zip(units[2:], (1, 3, 4), (1, 1, 2)):
        unit.set_property.assert_any_call("F16V_HelmetFront", selected)
        unit.set_property.assert_any_call(key, native)
    assert choices[-1] == {key: 4}


def test_catalogue_and_shared_preset_isolation() -> None:
    mod = AircraftType.named(pobit.VARIANT)
    available = {p.number: {w.clsid for w in p.allowed} for p in Pylon.iter_pylons(mod)}
    assert set(available) == set(range(1, 16))
    for clsid, stations in pobit.stations_by_clsid.items():
        assert {n for n, ids in available.items() if clsid in ids} == set(stations)
    assert available[14] == {
        pobit.AUX,
        "{POBIT_F16V_AUX_TYPE2}",
        "{POBIT_F16V_AUX_TYPE3}",
    }
    assert available[15] == {pobit.PIDS, pobit.PIDSU}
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
    for tank in (pobit.CFT, pobit.CFT2):
        tank_fuel = external_fuel(tank)
        assert tank_fuel is not None and tank_fuel.pounds == pytest.approx(3060, abs=1)


def test_pobit_presets_and_defaults_are_variant_specific() -> None:
    stock = AircraftType.named(STOCK)
    mod = AircraftType.named(pobit.VARIANT)
    aim_c = "{40EF17B7-F508-45de-8566-6FFECC0C1AB8}"
    aim_d = "{POBIT_F16V_AIM120D}"
    presets = {item.name: item for item in Loadout.iter_for_aircraft(mod)}
    roles = {task.value.casefold(): task for task in FlightType}
    names = {name for name in presets if name.startswith("PoBIT ") and name != PRESET}
    assert len(names) == 14
    for name in names:
        label = name.removeprefix("PoBIT ")
        task = roles[label.casefold()]
        original = presets[f"Retribution {label}"]
        expected = {
            n: aim_d if w.clsid == aim_c else w.clsid
            for n, w in original.pylons.items()
            if w
        }
        assert aim_d in expected.values()
        selected = Loadout.default_for_task_and_aircraft(task, F_16C_50, variant=mod)
        assert selected.name == name
        assert {n: w.clsid for n, w in selected.pylons.items() if w} == expected
        assert all(
            w.name == "AIM-120D3"
            for w in selected.pylons.values()
            if w and w.clsid == aim_d
        )

    for base in (stock, AircraftType.named("F-2A")):
        assert names.isdisjoint(item.name for item in Loadout.iter_for_aircraft(base))
        default = Loadout.default_for_task_and_aircraft(
            FlightType.BARCAP, F_16C_50, variant=base
        )
        assert default.name == "Retribution BARCAP"
        assert any(w and w.clsid == aim_c for w in default.pylons.values())

    for task, fallback in (
        (FlightType.INTERCEPTION, "PoBIT BARCAP"),
        (FlightType.ARMED_RECON, "PoBIT CAS"),
    ):
        assert (
            Loadout.default_for_task_and_aircraft(task, F_16C_50, variant=mod).name
            == fallback
        )
    set_default_loadout_override(
        mod.payload_key, FlightType.BARCAP, "Retribution BARCAP"
    )
    assert (
        Loadout.default_for_task_and_aircraft(
            FlightType.BARCAP, F_16C_50, variant=mod, use_player_override=True
        ).name
        == "Retribution BARCAP"
    )


def test_saved_pobit_store_refreshes_the_label_and_keeps_the_id() -> None:
    clsid = "{POBIT_F16V_AIM120D}"
    saved = object.__new__(Weapon)
    saved.__setstate__({"clsid": clsid, "pydcs_data": {"name": "AIM-120D"}})
    assert saved.name == "AIM-120D3"
    assert saved.clsid == clsid


def test_beast_loadouts_are_variant_specific_even_for_shared_stores() -> None:
    mod = AircraftType.named(pobit.VARIANT)
    available = {p.number: {w.clsid for w in p.allowed} for p in Pylon.iter_pylons(mod)}
    assert "{TER_9A_2L*GBU-12}" in available[4] - available[6]
    assert "{TER_9A_2R*GBU-12}" in available[6] - available[4]
    assert not mod.supports_payload({6: {"CLSID": "{TER_9A_2L*GBU-12}"}})
    assert "{POBIT_F16V_BRU57_2_LJDAM_ER}" in available[3] - available[4]
    assert "{POBIT_F16V_TER9_3_GBU54}" in available[4] & available[6]
    assert "{POBIT_F16V_AIM2000}" in available[1] - available[4]
    for name in (STOCK, "F-2A"):
        base = AircraftType.named(name)
        assert base.supports_payload({3: {"CLSID": "{GBU-38}"}})
        for clsid, stations in pobit.extra_stations.items():
            for station in stations:
                # The shared payload file uses a list index separate from num.
                preset = {1: {"num": station, "CLSID": clsid}}
                assert mod.supports_payload(preset)
                assert clsid in available[station]
                assert not base.supports_payload(preset)
                assert clsid not in {
                    w.clsid for w in Pylon.for_aircraft(base, station).allowed
                }


@pytest.mark.parametrize("selector", [pobit.PIDS, pobit.PIDSU])
def test_both_pids_racks_must_remain_fitted(selector: str) -> None:
    mod = AircraftType.named(pobit.VARIANT)
    for station in (3, 7):
        for clsid in (
            "{POBIT_F16V_AIM120C7}",
            "{POBIT_F16V_AIM2000}",
            "{5CE2FF2A-645A-4197-B48D-8720AC69394F}",
            "LAU_88_AGM_65H_3",
            "{AIS_ASQ_T50}",
            "<CLEAN>",
        ):
            assert not mod.supports_payload(
                {station: {"CLSID": clsid}, 15: {"CLSID": selector}}
            )
            assert mod.supports_payload({station: {"CLSID": clsid}})
    assert mod.supports_payload(
        {
            15: {"CLSID": selector},
            2: {"CLSID": "{POBIT_F16V_AIM120C7}"},
            3: {"CLSID": "{POBIT_F16V_GBU54}"},
            7: {"CLSID": ""},
        }
    )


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
        assert stations[13] == {pobit.CFT, pobit.CFT2}
        assert not mod.supports_payload({13: {"CLSID": "ALQ_184"}})
    finally:
        eject_F16I()


@pytest.mark.parametrize(
    "selector, settings, counts",
    [
        (pobit.PIDS, None, (150, 150)),
        (pobit.PIDSU, {"F16V_PIDS_L_CHAFF": 30, "F16V_PIDS_L_FLARE": 60}, (120, 180)),
        (pobit.PIDS, {"F16V_PIDS_R_CHAFF": 89, "F16V_PIDS_R_FLARE": 60}, (210, 90)),
    ],
)
def test_player_aircraft_serializes_its_optional_equipment(
    tmp_path: Path,
    selector: str,
    settings: dict[str, int] | None,
    counts: tuple[int, int],
) -> None:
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
        9: "{POBIT_F16V_AIM120D}",
        3: "{F16V_BRU61_4*GBU53}",
        4: "{GBU-38}",
        10: "{F16V_aaq13_pod}",
        13: pobit.CFT2 if selector == pobit.PIDSU else pobit.CFT,
        14: pobit.AUX,
        15: selector,
    }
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
    assert "settings" not in pylons[3]
    assert "settings" not in pylons[4]
    assert (player["payload"]["chaff"], player["payload"]["flare"]) == counts
    saved = pylons[15]["settings"]
    assert saved["F16V_PIDS_MAGAZINES"] == 1
    for side in ("L", "R"):
        assert saved[f"F16V_PIDS_{side}_FITTED"] == 1
        assert saved[f"F16V_PIDS_{side}_CHAFF"] + saved[f"F16V_PIDS_{side}_FLARE"] == 90
    for kind, total in zip(("CHAFF", "FLARE"), counts):
        assert saved[f"F16V_PIDS_BODY_{kind}"] == 60
        assert saved[f"F16V_PIDS_L_{kind}"] + saved[f"F16V_PIDS_R_{kind}"] == total - 60
