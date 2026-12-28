"""Reconnaissance defaults in the planner, payload editor and DCS mission."""

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zipfile import ZipFile

import pytest
from dcs import Mission, Point, lua
from dcs.countries import USA
from dcs.payloads import PayloadDirectories
from dcs.terrain import Caucasus
from dcs.unittype import FlyingType

from game import persistency
from game.ato.flightmember import FlightMember
from game.ato.flighttype import FlightType
from game.ato.loadouts import Loadout, set_default_loadout_override
from game.ato.reconloadout import equipment, missile_count
from game.data.weapons import Pylon, Weapon, WeaponType
from game.dcs.aircrafttype import AircraftType
from game.missiongenerator.aircraft.flightgroupconfigurator import (
    FlightGroupConfigurator,
)
from game.theater.player import Player

WARTHOG = "A-10C Thunderbolt II (Suite 7)"
VIPER = "F-16CM Fighting Falcon (Block 50)"
HORNET = "F/A-18C Hornet (Lot 20)"


@pytest.fixture(autouse=True)
def presets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    persistency.setup(str(tmp_path), False, 16885)
    monkeypatch.setattr(
        PayloadDirectories,
        "payload_dirs",
        classmethod(lambda cls: iter([Path("resources/customized_payloads")])),
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)


def flight_for(name: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    aircraft = AircraftType.named(name)
    monkeypatch.setattr(aircraft.dcs_unit_type, "payloads", None)
    return SimpleNamespace(
        flight_type=FlightType.RECON,
        blue=Player.BLUE,
        unit_type=aircraft,
        package=SimpleNamespace(target=None),
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (WARTHOG, (2, True, True)),
        (VIPER, (2, True, True)),
        ("F-16V PoBIT", (2, True, True)),
        (HORNET, (2, True, False)),
        ("F-15E Strike Eagle (Suite 4+)", (2, True, False)),
        ("AV-8B Harrier II Night Attack", (2, True, True)),
        ("JF-17 Thunder", (2, True, True)),
        ("Typhoon FGR4 (SYNTAX)", (2, True, False)),
        ("Su-27 Flanker-B", (2, False, True)),
        ("Su-24MR", (2, False, False)),
        ("Super Étendard", (2, False, False)),
        ("B-52H Stratofortress", (0, True, False)),
        ("MQ-9 Reaper", (0, False, False)),
    ],
)
def test_recon_uses_compatible_stations(
    name: str, expected: tuple[int, bool, bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    flight = flight_for(name, monkeypatch)
    loadout = Loadout.default_for(flight)
    choices = list(Loadout.iter_for(flight))
    assert choices[0].pylons == loadout.pylons
    assert any(item.name == "Empty" for item in choices)
    stores = [w for w in loadout.pylons.values() if w]
    assert equipment(stores) == expected
    assert not any(w.is_training_or_non_combat for w in stores)
    for n, weapon in loadout.pylons.items():
        assert weapon is not None
        assert Pylon.for_aircraft(flight.unit_type, n).can_equip(weapon)
    if name == HORNET:
        assert loadout.name == "Retribution Ferry"
        assert any("Fuel Tank" in w.name for w in stores)
    if name == "Su-27 Flanker-B":
        assert sum(w.weapon_group.type is WeaponType.JAMMER for w in stores) == 2


def test_recon_override_only_changes_player_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flight = flight_for(VIPER, monkeypatch)
    preset = Loadout("My cameras", {}, None)
    monkeypatch.setattr(Loadout, "iter_for_aircraft", lambda _: iter([preset]))
    set_default_loadout_override(
        flight.unit_type.payload_key, FlightType.RECON, preset.name
    )
    assert Loadout.default_for(flight) is preset
    flight.blue = Player.RED
    assert Loadout.default_for(flight).name == Loadout.AUTO_RECON
    assert list(Loadout.iter_for_task(flight.unit_type, FlightType.ARMED_RECON)) == [
        preset
    ]
    assert list(Loadout.iter_for_task(flight.unit_type, FlightType.FERRY)) == [preset]


def test_recon_respects_campaign_dates_and_preserves_manual_edits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flight = flight_for(VIPER, monkeypatch)
    default = Loadout.default_for(flight)
    faction: Any = SimpleNamespace(weapons_introduction_year_overrides={})
    when = date(1990, 1, 1)
    early = default.degrade_for_date(flight.unit_type, when, faction)
    assert equipment(w for w in early.pylons.values() if w) == (2, False, True)
    assert all(w.available_on(when, faction) for w in early.pylons.values() if w)
    assert default.has_weapon_of_type(WeaponType.TGP)
    manual = default.derive_custom("Custom")
    manual.pylons.clear()
    assert not manual.degrade_for_date(flight.unit_type, when, faction).pylons


def test_recon_writes_both_sidewinders_and_pods_to_miz(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    flight = flight_for(WARTHOG, monkeypatch)
    mission = Mission(Caucasus())
    group = mission.flight_group_inflight(
        mission.country("USA"),
        "Recon",
        flight.unit_type.dcs_unit_type,
        Point(0, 0, mission.terrain),
        3000,
        160,
    )
    unit = group.units[0]
    unit.set_player()
    configurator: Any = FlightGroupConfigurator.__new__(FlightGroupConfigurator)
    configurator.flight = flight
    configurator.game = SimpleNamespace(
        settings=SimpleNamespace(restrict_weapons_by_date=False)
    )
    configurator.setup_payload(unit, FlightMember(None, Loadout.default_for(flight)))
    path = tmp_path / "recon.miz"
    mission.save(str(path))
    with ZipFile(path) as archive:
        data = lua.loads(archive.read("mission").decode())["mission"]
    country = next(
        c for c in data["coalition"]["blue"]["country"].values() if c["id"] == USA.id
    )
    player = country["plane"]["group"][1]["units"][1]
    stores = [
        Weapon.with_clsid(p["CLSID"]) for p in player["payload"]["pylons"].values()
    ]
    assert len(stores) == 3
    assert any(w and missile_count(w) == 2 and "AIM-9" in w.name for w in stores)
    assert any(w and "LITENING" in w.name for w in stores)
    assert any(w and "ALQ-" in w.name for w in stores)
