"""Mod anti-ship presets retain their historical task spelling."""

from copy import deepcopy
from pathlib import Path
from typing import Type

import pytest
from dcs.helicopters import helicopter_map
from dcs.payloads import PayloadDirectories
from dcs.planes import plane_map
from dcs.unittype import FlyingType

from game import persistency
from game.ato.flighttype import FlightType
from game.ato.loadouts import Loadout
from game.data.weapons import Pylon
from game.dcs.aircrafttype import AircraftType


@pytest.fixture
def payload_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    persistency.setup(str(tmp_path), prefer_liberation_payloads=False, port=16885)
    monkeypatch.setattr(
        PayloadDirectories,
        "payload_dirs",
        classmethod(lambda cls: iter([Path("resources/customized_payloads")])),
    )
    monkeypatch.setattr(FlyingType, "_payload_cache", None)


@pytest.mark.parametrize(
    ("aircraft_id", "preset_name"),
    [
        ("P3C_Orion", "Retribution Antiship"),
        ("Su-30MKA", "Retribution Antiship"),
        ("Su-30MKI", "Retribution Antiship"),
        ("Su-30MKM", "Retribution Antiship"),
        ("Su-30SM", "Retribution Antiship"),
        ("Su-35S-AG", "Retribution Antiship"),
        ("sh2f", "Antiship"),
    ],
)
def test_packaged_mod_antiship_default_loads(
    aircraft_id: str,
    preset_name: str,
    payload_environment: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aircraft = plane_map.get(aircraft_id) or helicopter_map[aircraft_id]
    monkeypatch.setattr(aircraft, "payloads", None)
    variant = next(AircraftType.for_dcs_type(aircraft))

    loadout = Loadout.default_for_task_and_aircraft(FlightType.ANTISHIP, aircraft)

    assert loadout.name == preset_name
    assert loadout.pylons
    assert all(
        weapon is not None and Pylon.for_aircraft(variant, number).can_equip(weapon)
        for number, weapon in loadout.pylons.items()
    )


@pytest.fixture
def orion(
    payload_environment: None, monkeypatch: pytest.MonkeyPatch
) -> Type[FlyingType]:
    aircraft = plane_map["P3C_Orion"]
    monkeypatch.setattr(aircraft, "payloads", None)
    aircraft.load_payloads()
    return aircraft


@pytest.mark.parametrize(
    "canonical_name", ["Retribution Anti-ship", "Liberation Anti-ship", "ANTISHIP"]
)
def test_existing_default_names_keep_precedence(
    canonical_name: str, orion: Type[FlyingType], monkeypatch: pytest.MonkeyPatch
) -> None:
    payloads = deepcopy(orion.payloads)
    assert payloads is not None
    payloads[canonical_name] = deepcopy(payloads["Retribution Antiship"])
    monkeypatch.setattr(orion, "payloads", payloads)

    chosen = Loadout.default_for_task_and_aircraft(FlightType.ANTISHIP, orion)

    assert chosen.name == canonical_name
    assert chosen.pylons


@pytest.mark.parametrize("prefer_liberation", [False, True])
def test_aliases_follow_the_product_preference(
    prefer_liberation: bool, orion: Type[FlyingType], monkeypatch: pytest.MonkeyPatch
) -> None:
    payloads = deepcopy(orion.payloads)
    assert payloads is not None
    payloads["Liberation Antiship"] = deepcopy(payloads["Retribution Antiship"])
    monkeypatch.setattr(orion, "payloads", payloads)
    monkeypatch.setattr(
        "game.ato.loadouts.prefer_liberation_payloads", lambda: prefer_liberation
    )

    chosen = Loadout.default_for_task_and_aircraft(FlightType.ANTISHIP, orion)

    assert chosen.name == (
        "Liberation Antiship" if prefer_liberation else "Retribution Antiship"
    )


def test_unknown_store_in_an_alias_is_rejected(
    orion: Type[FlyingType], monkeypatch: pytest.MonkeyPatch
) -> None:
    payloads = deepcopy(orion.payloads)
    assert payloads is not None
    payloads["Retribution Antiship"]["pylons"][1]["CLSID"] = "{UNKNOWN-STORE}"
    monkeypatch.setattr(orion, "payloads", payloads)

    chosen = Loadout.default_for_task_and_aircraft(FlightType.ANTISHIP, orion)

    assert chosen.name == "Empty"
    assert not chosen.pylons


def test_invalid_canonical_preset_falls_back_to_the_alias(
    orion: Type[FlyingType], monkeypatch: pytest.MonkeyPatch
) -> None:
    payloads = deepcopy(orion.payloads)
    assert payloads is not None
    payloads["Retribution Anti-ship"] = deepcopy(payloads["Retribution Antiship"])
    payloads["Retribution Anti-ship"]["pylons"][1]["CLSID"] = "{UNKNOWN-STORE}"
    monkeypatch.setattr(orion, "payloads", payloads)

    chosen = Loadout.default_for_task_and_aircraft(FlightType.ANTISHIP, orion)

    assert chosen.name == "Retribution Antiship"
    assert chosen.pylons


def test_explicitly_empty_canonical_preset_keeps_precedence(
    orion: Type[FlyingType], monkeypatch: pytest.MonkeyPatch
) -> None:
    payloads = deepcopy(orion.payloads)
    assert payloads is not None
    payloads["Retribution Anti-ship"] = {"name": "Retribution Anti-ship", "pylons": {}}
    monkeypatch.setattr(orion, "payloads", payloads)

    chosen = Loadout.default_for_task_and_aircraft(FlightType.ANTISHIP, orion)

    assert chosen.name == "Retribution Anti-ship"
    assert not chosen.pylons
