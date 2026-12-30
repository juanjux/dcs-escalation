"""DCS 2.9.34 pilot models follow the pilot assigned to each A-10C II."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

from dcs.planes import A_10C_2, F_16C_50

from game.dcs.aircrafttype import AircraftType
from game.missiongenerator.aircraft.flightgroupconfigurator import (
    FlightGroupConfigurator,
)
from game.squadrons.pilot import Pilot


def test_pilot_gender_available_once() -> None:
    for aircraft, count in [(A_10C_2, 1), (F_16C_50, 0)]:
        model: Any = SimpleNamespace(dcs_id=aircraft.id, dcs_unit_type=aircraft)
        options = [
            p for p in AircraftType.iter_props(model) if p.identifier == "PilotGender"
        ]
        assert len(options) == count


def test_model_follows_seat_and_preserves_explicit_choices() -> None:
    generator: Any = MagicMock()
    generator.flight.unit_type.dcs_id = A_10C_2.id
    generator.game.settings.restrict_props_by_date = False
    female, male = Pilot("One", female=True), Pilot("Two")
    crew = [
        SimpleNamespace(pilot=p, properties=opts, weapon_laser_code=None)
        for p, opts in [
            (female, {}),
            (male, {}),
            (female, {"PilotGender": 0}),
            (None, {}),
        ]
    ]
    generator.flight.iter_members.return_value = crew
    units = [MagicMock() for _ in crew]
    for unit in units:
        unit.unit_type.datalink_networkable.return_value = False
    generator.group.units = units
    FlightGroupConfigurator.setup_props(generator)
    units[0].set_property.assert_called_once_with("PilotGender", 1)
    units[1].set_property.assert_not_called()
    units[2].set_property.assert_called_once_with("PilotGender", 0)
    units[3].set_property.assert_not_called()
    assert crew[0].properties == {}
    generator.flight.unit_type.dcs_id = F_16C_50.id
    units[0].reset_mock()
    FlightGroupConfigurator.setup_props(generator)
    units[0].set_property.assert_not_called()


def test_old_pilot_defaults_to_standard_model() -> None:
    pilot = Pilot.__new__(Pilot)
    pilot.__setstate__({"name": "Existing"})
    assert not pilot.female
