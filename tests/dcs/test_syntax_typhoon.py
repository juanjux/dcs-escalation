import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from dcs import Mission, Point, lua
from dcs.countries import UK
from dcs.payloads import PayloadDirectories
from dcs.terrain import Caucasus
from dcs.unittype import FlyingType

from game import persistency
from game.ato.flighttype import FlightType
from game.ato.loadouts import Loadout
from game.data.weapons import Pylon
from game.dcs.aircrafttype import AircraftType
from game.factions.faction import Faction
from game.theater.start_generator import ModSettings
from pydcs_extensions.syntax_typhoon import SYN_TyphoonFGR4


def test_syntax_and_other_eurofighter_toggles_are_independent(tmp_path: Path) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)
    data = json.loads(Path("resources/factions/bluefor_modern.json").read_text("utf-8"))
    for flags, expected in (
        (ModSettings(syntax_typhoon=True), {"Typhoon FGR4 (SYNTAX)"}),
        (ModSettings(eurofighter=True), {"Eurofighter Typhoon"}),
    ):
        faction = Faction.from_dict(data)
        faction.apply_mod_settings(flags)
        assert {
            air.variant_id
            for air in faction.aircraft
            if air.dcs_id in {"SYN_TyphoonFGR4", "Eurofighter"}
        } == expected


def test_syntax_exports_an_installed_payload_with_aircraft_properties(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)
    payload_tables = """
local unitPayloads = {
    ["unitType"] = "SYN_TyphoonFGR4",
    ["payloads"] = {
        [1] = { ["name"] = "Strike: Example", ["pylons"] = {
            [1] = { ["num"] = 9, ["CLSID"] = "{SYN_LITENING_III}" },
            [2] = { ["num"] = 14, ["CLSID"] = "{SYN_PAVEWAY_IV}" },
        }, ["tasks"] = { [1] = 32 } },
    },
}
error("Escalation must not execute code in payload files")
return unitPayloads
"""
    (tmp_path / "SYN_TyphoonFGR4.lua").write_text(payload_tables, encoding="utf-8")
    monkeypatch.setattr(
        PayloadDirectories, "payload_dirs", classmethod(lambda cls: iter([tmp_path]))
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)
    monkeypatch.setattr(SYN_TyphoonFGR4, "payloads", None)

    air = AircraftType.named("Typhoon FGR4 (SYNTAX)")
    assert {p.number for p in Pylon.iter_pylons(air)} == set(range(1, 16))
    loadout = Loadout.default_for_task_and_aircraft(FlightType.STRIKE, SYN_TyphoonFGR4)
    assert loadout.name == "Strike: Example"

    mission = Mission(Caucasus())
    group = mission.flight_group_inflight(
        mission.country("UK"),
        "Typhoon",
        SYN_TyphoonFGR4,
        Point(0, 0, mission.terrain),
        3000,
        180,
    )
    unit = group.units[0]
    unit.set_player()
    unit.set_property("SYN_RadarFit", 1)
    for station, weapon in loadout.pylons.items():
        assert weapon is not None
        Pylon.for_aircraft(air, station).equip(unit, weapon)

    path = tmp_path / "syntax_typhoon.miz"
    mission.save(str(path))
    with ZipFile(path) as archive:
        data = lua.loads(archive.read("mission").decode())["mission"]
    country = next(
        c for c in data["coalition"]["blue"]["country"].values() if c["id"] == UK.id
    )
    player = country["plane"]["group"][1]["units"][1]
    assert player["type"] == "SYN_TyphoonFGR4"
    assert player["AddPropAircraft"]["SYN_RadarFit"] == 1
    assert {n: p["CLSID"] for n, p in player["payload"]["pylons"].items()} == {
        9: "{SYN_LITENING_III}",
        14: "{SYN_PAVEWAY_IV}",
    }
