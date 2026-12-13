"""VSN F-35 presets use the AMRAAM supported by its internal stations."""

from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest
from dcs import Mission, Point, lua
from dcs.payloads import PayloadDirectories
from dcs.planes import plane_map
from dcs.unittype import FlyingType

from game import persistency
from game.ato import FlightType
from game.ato.loadouts import Loadout
from game.data.weapons import Pylon, Weapon
from game.dcs.aircrafttype import AircraftType

UNITS = [f"VSN_F35{model}{suffix}" for model in "ABC" for suffix in ("", "_AG")]
AMRAAM_B = "{C8E06185-7CD6-4C90-959F-044679E90751}"
AMRAAM_C = "{40EF17B7-F508-45de-8566-6FFECC0C1AB8}"
INTERNAL = (4, 5, 7, 8)


@pytest.fixture(autouse=True)
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)
    monkeypatch.setattr(
        PayloadDirectories,
        "payload_dirs",
        classmethod(lambda cls: iter([Path("resources/customized_payloads")])),
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)
    for identifier in UNITS:
        monkeypatch.setattr(plane_map[identifier], "payloads", None)


@pytest.mark.parametrize("identifier", UNITS)
def test_internal_stations_keep_only_the_declared_amraam(identifier: str) -> None:
    unit = plane_map[identifier]
    aircraft = next(AircraftType.for_dcs_type(unit))
    b, c = Weapon.with_clsid(AMRAAM_B), Weapon.with_clsid(AMRAAM_C)
    assert b is not None and c is not None
    for station in INTERNAL:
        pylon = Pylon.for_aircraft(aircraft, station)
        assert pylon.can_equip(c)
        assert not pylon.can_equip(b)
    # External launchers retain both choices.
    assert Pylon.for_aircraft(aircraft, 3).can_equip(b)


@pytest.mark.parametrize("identifier", UNITS)
def test_all_bundled_presets_fit_the_internal_stations(identifier: str) -> None:
    path = Path("resources/customized_payloads") / f"{identifier}.lua"
    payloads: Any = lua.loads(path.read_text())["unitPayloads"]["payloads"]
    for preset in payloads.values():
        for assignment in preset["pylons"].values():
            if assignment["num"] in INTERNAL:
                assert assignment["CLSID"] != AMRAAM_B, preset["name"]


@pytest.mark.parametrize("identifier", UNITS)
def test_default_loadout_exports_supported_internal_missiles(
    identifier: str, tmp_path: Path
) -> None:
    unit = plane_map[identifier]
    aircraft = next(AircraftType.for_dcs_type(unit))
    task = FlightType.DEAD if identifier.endswith("_AG") else FlightType.BARCAP
    loadout = Loadout.default_for_task_and_aircraft(task, unit)
    assert loadout.name != "Empty"
    mission = Mission()
    group = mission.flight_group_inflight(
        mission.country("USA"), "Test F-35", unit, Point(0, 0, mission.terrain), 6000
    )
    group.units[0].pylons = {}
    for number, weapon in loadout.pylons.items():
        assert weapon is not None
        pylon = Pylon.for_aircraft(aircraft, number)
        assert pylon.can_equip(weapon)
        pylon.equip(group.units[0], weapon)
    output = tmp_path / "f35.miz"
    mission.save(str(output))
    with ZipFile(output) as archive:
        saved = lua.loads(archive.read("mission").decode())["mission"]
    countries = saved["coalition"]["blue"]["country"].values()
    country = next(c for c in countries if "plane" in c)
    flight = next(iter(country["plane"]["group"].values()))
    pylons = flight["units"][1]["payload"]["pylons"]
    for station in INTERNAL:
        assert pylons[station]["CLSID"] == AMRAAM_C
