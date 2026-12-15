"""Catalogue membership, saved faction lists and buy-menu selections."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from game import persistency
from game.armedforces.armedforces import ArmedForces
from game.data.groups import GroupTask
from game.data.units import UnitClass
from game.dcs.groundunittype import GroundUnitType
from game.factions import Faction
from game.theater.start_generator import ModSettings
from qt_ui.windows.groundobject.buymodel import Selection

NATIVE = {
    "MLRS M142 HIMARS ATACMS HE [CH]",
    "MLRS M142 HIMARS ATACMS CM [CH]",
}
MOD = "[CH] M270A1 MLRS (ATACMS)"


@pytest.fixture(autouse=True)
def setup(tmp_path: Path) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=0)


def load_faction(name: str) -> Faction:
    return Faction.from_dict(
        json.loads(Path("resources/factions", name + ".json").read_text("utf-8"))
    )


def choices(forces: ArmedForces) -> set[str]:
    return {
        option.name
        for group in forces.groups_for_task(GroupTask.MISSILE)
        for layout in group.layouts
        for slot in Selection(group, layout).slots
        if UnitClass.MISSILE in slot.unit_group.unit_classes
        for option in slot.options
    }


@pytest.mark.parametrize("name", ["blufor_current", "usa_2020"])
@pytest.mark.parametrize("with_mod", [False, True])
def test_native_choices_are_independent_of_the_mod(name: str, with_mod: bool) -> None:
    faction = load_faction(name)
    faction.apply_mod_settings(ModSettings(usamilitaryassetspack=with_mod))
    expected = NATIVE | ({MOD} if with_mod else set())
    assert choices(ArmedForces(faction)) == expected
    assert {u.variant_id for u in faction.missiles} == expected
    assert all(u.unit_class is UnitClass.MISSILE for u in faction.missiles)
    assert not NATIVE.intersection(u.variant_id for u in faction.artillery_units)


def test_old_export_moves_only_misclassified_entries() -> None:
    source = load_faction("bluefor_modern")
    data = source.to_dict()
    data["artillery_units"].append("[CH] M142 HIMARS (ATACMS)")
    faction = Faction.from_dict(data)
    assert faction.artillery_units == source.artillery_units
    assert faction.missiles == {GroundUnitType.named("[CH] M142 HIMARS (ATACMS)")}
    assert choices(ArmedForces(faction)) == {u.variant_id for u in faction.missiles}


def test_saved_catalogue_refreshes_once_and_keeps_later_edits() -> None:
    faction = load_faction("blufor_current")
    faction.missiles = {GroundUnitType.named(MOD)}
    forces = ArmedForces(faction)
    del forces.catalog_version
    assert choices(forces) == {MOD}
    forces.migrate_catalog(faction)
    assert choices(forces) == NATIVE | {MOD}
    faction.missiles = {GroundUnitType.named(MOD)}
    faction.__dict__.pop("accessible_units", None)
    edited = ArmedForces(faction)
    edited.migrate_catalog(faction)
    assert choices(edited) == {MOD}


def test_custom_roster_keeps_its_own_choices() -> None:
    faction = load_faction("blufor_current")
    faction.name = "Custom"
    faction.missiles = {GroundUnitType.named(MOD)}
    forces = ArmedForces(faction)
    del forces.catalog_version
    forces.migrate_catalog(faction)
    assert choices(forces) == {MOD}
