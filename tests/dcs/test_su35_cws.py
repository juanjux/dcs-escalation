"""The CWS release combines both Su-35S roles under one DCS ID."""

import io
import json
import pickle
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from dcs.payloads import PayloadDirectories
from dcs.planes import plane_map
from dcs.unittype import FlyingType

from game import persistency
from game.ato import FlightType
from game.ato.loadouts import Loadout
from game.data.weapons import Pylon, Weapon
from game.dcs.aircrafttype import AircraftType
from game.factions.faction import Faction
from game.migrator import Migrator
from game.squadrons.airwing import AirWing
from game.theater.start_generator import ModSettings
from pydcs_extensions.su35s import su35s

NAME = "Su-35S Flanker-M"
LEGACY = NAME + " (A-G)"


@pytest.fixture
def aircraft(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AircraftType:
    persistency.setup(str(tmp_path), False, 0)
    monkeypatch.setattr(
        PayloadDirectories,
        "payload_dirs",
        classmethod(lambda cls: iter([Path("resources/customized_payloads")])),
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)
    monkeypatch.setattr(su35s.Su_35S, "payloads", None)
    return AircraftType.named(NAME)


def test_cws_faction_and_mod_setting(aircraft: AircraftType) -> None:
    data = json.loads(Path("resources/factions/russia_2020.json").read_text("utf-8"))
    data["aircrafts"].append(LEGACY)
    faction = Faction.from_dict(data)
    faction.apply_mod_settings(ModSettings(su35s_flanker_m=True))
    assert [a for a in faction.aircraft if a.dcs_id.startswith("Su-35")] == [aircraft]
    assert AircraftType.named(LEGACY) is aircraft
    assert "Su-35S-AG" not in plane_map
    faction.apply_mod_settings(ModSettings())
    assert aircraft not in faction.aircraft


def test_cws_presets_and_defaults(aircraft: AircraftType) -> None:
    assert {
        FlightType.BARCAP,
        FlightType.TARCAP,
        FlightType.INTERCEPTION,
        FlightType.ESCORT,
        FlightType.SWEEP,
        FlightType.SEAD_ESCORT,
        FlightType.STRIKE,
        FlightType.OCA_AIRCRAFT,
        FlightType.OCA_RUNWAY,
        FlightType.SEAD,
        FlightType.DEAD,
        FlightType.ANTISHIP,
        FlightType.CAS,
        FlightType.BAI,
        FlightType.ARMED_RECON,
        FlightType.SEAD_SWEEP,
    } <= aircraft.task_priorities.keys()
    presets = {lo.name: lo for lo in Loadout.iter_for_aircraft(aircraft)}
    assert len(presets) == 11
    assert (
        presets["Retribution DEAD"].pylons != presets["Retribution DEAD (A-G)"].pylons
    )
    for preset in presets.values():
        assert preset.pylons
        for n, weapon in preset.pylons.items():
            assert weapon is not None and Pylon.for_aircraft(aircraft, n).can_equip(
                weapon
            )
    for task in aircraft.task_priorities:
        default = Loadout.default_for_task_and_aircraft(task, aircraft.dcs_unit_type)
        assert default.pylons and default.name in presets


@pytest.mark.parametrize("ag_first", [False, True])
def test_mixed_wing_survives_load_and_resave(
    aircraft: AircraftType, monkeypatch: pytest.MonkeyPatch, ag_first: bool
) -> None:
    old_class = type(
        "Su_35S_AG", (FlyingType,), {"__module__": su35s.__name__, "id": "Su-35S-AG"}
    )
    legacy = replace(
        aircraft, variant_id=LEGACY, display_name=LEGACY, dcs_unit_type=old_class
    )
    wing = AirWing.__new__(AirWing)
    rows = [
        (aircraft, FlightType.BARCAP, 6),
        (legacy, FlightType.STRIKE, 9),
    ]
    if ag_first:
        rows.reverse()
    wing.squadrons = defaultdict(list)
    wing.squadron_defs = defaultdict(list)
    for model, task, count in rows:
        squadron = SimpleNamespace(
            aircraft=model, primary_task=task, owned_aircraft=count
        )
        wing.squadrons[model].append(cast(Any, squadron))
        wing.squadron_defs[model].append(cast(Any, SimpleNamespace(aircraft=model)))
    flight = SimpleNamespace(squadron=wing.squadrons[legacy][0])
    with monkeypatch.context() as old:
        old.setattr(su35s, "Su_35S_AG", old_class, raising=False)
        data = pickle.dumps((wing, flight, old_class))
    for _ in range(2):
        restored, plan, model = persistency.MigrationUnpickler(io.BytesIO(data)).load()
        assert model is su35s.Su_35S
        assert list(restored.squadrons) == [aircraft]
        assert len(restored.squadron_defs[aircraft]) == 2
        by_task = {sq.primary_task: sq for sq in restored.iter_squadrons()}
        assert by_task[FlightType.BARCAP].owned_aircraft == 6
        assert by_task[FlightType.STRIKE].owned_aircraft == 9
        assert by_task[FlightType.STRIKE] is plan.squadron
        assert plan.squadron.aircraft.dcs_unit_type is su35s.Su_35S
        data = pickle.dumps((restored, plan, model))
        assert b"Su_35S_AG" not in data and LEGACY.encode() not in data
        restored.squadrons[aircraft] = []
        assert not list(restored.iter_squadrons())


@pytest.mark.parametrize(
    "pod", ["{SU30_APK-9}", "{0519A264-0AB6-11d6-9193-00A0249B6F00}"]
)
def test_only_the_obsolete_pod_is_removed_from_an_old_flight(
    aircraft: AircraftType, pod: str
) -> None:
    assert not aircraft.supports_payload({1: {"num": 5, "CLSID": pod}})
    preset = Loadout.default_for_task_and_aircraft(
        FlightType.BARCAP, aircraft.dcs_unit_type
    )
    original = preset.derive_custom("Custom")
    original.pylons[5] = Weapon.with_clsid(pod)
    assert original.pylons[5] is not None
    original.pylon_settings = {5: {"old": True}, 12: {"keep": True}}
    member = SimpleNamespace(
        loadout=original, properties={"ApplyWheelChocks": True, "su35Chaff": 80}
    )
    flight = SimpleNamespace(
        unit_type=aircraft,
        roster=SimpleNamespace(members=[member]),
        id=1,
        squadron=SimpleNamespace(
            coalition=SimpleNamespace(ato=SimpleNamespace(packages=[]))
        ),
        package=object(),
    )
    migrator = Migrator.__new__(Migrator)
    flights = SimpleNamespace(objects={1: flight}, remove=lambda _: None)
    migrator.game = cast(Any, SimpleNamespace(db=SimpleNamespace(flights=flights)))
    migrator._update_flights()
    assert member.loadout.pylons == {n: w for n, w in original.pylons.items() if n != 5}
    assert member.loadout.pylon_settings == {12: {"keep": True}}
    assert member.loadout.is_custom
    assert member.properties == {"su35Chaff": 80}
    assert 5 in original.pylons
