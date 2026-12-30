"""DCS 2.9.34 A-10C II probe option and per-flight tanker support."""

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest
from dcs import lua
from dcs.planes import A_10C_2, F_16C_50

from game.ato import prerefuel
from game.ato.flight import Flight
from game.ato.flightplans.packagerefueling import PackageRefuelingFlightPlan
from game.dcs.aircrafttype import AircraftType, PROBE_ADAPTER_PROPERTY as PRA
from game.missiongenerator.aircraft.flightgroupconfigurator import (
    FlightGroupConfigurator,
)
from game.missiongenerator.kneeboard import SupportPage
from game.radio.channels import CommonRadioChannelAllocator
from game.radio.radios import MHz
from tests.test_radio_channel_allocation import scenario


def test_probe_property_is_unique_and_off_by_default() -> None:
    for aircraft, count in [(A_10C_2, 1), (F_16C_50, 0)]:
        model: Any = NS(dcs_id=aircraft.id, dcs_unit_type=aircraft)
        options = [p for p in AircraftType.iter_props(model) if p.identifier == PRA]
        assert len(options) == count
        if count:
            assert options[0].default is False
            assert options[0].control == "checkbox"
            assert options[0].weight_when_on == 45
            model.dcs_unit_type = NS(properties={PRA: options[0]})
            assert [
                p for p in AircraftType.iter_props(model) if p.identifier == PRA
            ] == options


@pytest.mark.parametrize(
    "identifier, expected",
    [("KC130", True), ("KC135MPRS", True), ("S-3B Tanker", True), ("Unknown", False)],
)
def test_probe_is_additive_only_on_a10c_ii(identifier: str, expected: bool) -> None:
    tanker: Any = NS(dcs_id=identifier)
    jet: Any = NS(dcs_id=A_10C_2.id)
    boom: Any = NS(dcs_id="KC-135")
    assert not prerefuel.compatible(jet, tanker)
    assert prerefuel.compatible(jet, tanker, True) is expected
    assert prerefuel.compatible(jet, boom, True)
    jet.dcs_id = F_16C_50.id
    assert not prerefuel.compatible(jet, tanker, True)


def test_one_adapter_is_enough_for_planning_but_only_equips_that_aircraft(
    tmp_path: Path,
) -> None:
    s = scenario(A_10C_2)
    flight: Any = Flight.__new__(Flight)
    flight.squadron = NS(aircraft=NS(dcs_id=A_10C_2.id))
    crew = [NS(properties={}, weapon_laser_code=None, pilot=None) for _ in range(2)]
    flight.roster = NS(members=crew)
    assert not flight.probe_adapter
    crew[1].properties[PRA] = True
    assert flight.probe_adapter
    generator: Any = MagicMock()
    generator.game.settings.restrict_props_by_date = False
    generator.group.units = s.flight.units
    generator.flight = flight
    generator.no_datalink_set.return_value = False
    FlightGroupConfigurator.setup_props(generator)
    path = tmp_path / "adapter.miz"
    s.mission.save(path)
    with ZipFile(path) as archive:
        mission = lua.loads(archive.read("mission").decode())["mission"]
    adapters = [
        unit.get("AddPropAircraft", {}).get("AirRefuelingProbeAdapter", False)
        for country in mission["coalition"]["blue"]["country"].values()
        for group in country.get("plane", {}).get("group", {}).values()
        for unit in group["units"].values()
    ]
    assert adapters == [False, True]
    crew[1].properties[PRA] = False
    assert not flight.probe_adapter


@pytest.mark.parametrize("adapter", [False, True])
def test_tanker_list_and_radio_presets_agree(adapter: bool) -> None:
    s = scenario(A_10C_2)
    s.flight.aircraft_type.dcs_id = A_10C_2.id
    s.flight.probe_adapter = adapter
    boom, drogue = s.data.tankers
    boom.aircraft_type = NS(dcs_id="KC-135")
    drogue.aircraft_type = NS(dcs_id="KC130")
    drogue.freq = MHz(312)
    freqs = CommonRadioChannelAllocator._inter_flight_frequencies(s.flight, s.data)
    sections = SupportPage._build_sections(
        s.flight, [], [], s.data.awacs, s.data.tankers, datetime(2026, 1, 1, 10)
    )
    names = [row[0] for row in sections[-1].rows]
    assert boom.freq in freqs and boom.callsign in names
    assert (drogue.freq in freqs) is adapter
    assert (drogue.callsign in names) is adapter


def test_package_hold_only_counts_receivers_that_can_use_the_drogue() -> None:
    from tests.test_tanker_plan_identity import _flight

    tanker = _flight("KC130", 1)
    tanker.unit_type = NS(dcs_id="KC130")
    receiver = _flight("A-10C II", 2)
    receiver.unit_type = NS(dcs_id="A-10C_2")
    plan: Any = PackageRefuelingFlightPlan.__new__(PackageRefuelingFlightPlan)
    plan.flight = tanker
    tanker.package = NS(flights=[tanker])
    alone = plan.patrol_duration
    tanker.package.flights.append(receiver)
    assert plan.patrol_duration == alone
    receiver.probe_adapter = True
    assert plan.patrol_duration == alone + timedelta(minutes=9)
