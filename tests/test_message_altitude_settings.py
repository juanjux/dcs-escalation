"""The altitude display preference is available and survives save/preset loading."""

import json
import pickle

import pytest

from game.settings.choicesoption import ChoicesOption
from game.settings.settings import MessageAltitudeUnits, Settings


def test_altitude_units_default_and_general_settings_choices() -> None:
    settings = Settings()
    assert settings.message_altitude_units is MessageAltitudeUnits.NATIVE
    option = dict(Settings.fields("General", "General"))["message_altitude_units"]
    assert isinstance(option, ChoicesOption)
    assert set(option.choices.values()) == set(MessageAltitudeUnits)


@pytest.mark.parametrize("units", list(MessageAltitudeUnits))
def test_altitude_units_survive_campaign_and_preset_roundtrips(
    units: MessageAltitudeUnits,
) -> None:
    settings = Settings()
    settings.message_altitude_units = units
    assert pickle.loads(pickle.dumps(settings)).message_altitude_units is units

    preset_value = json.loads(json.dumps(units, default=Settings.default_json))
    assert (
        Settings.deserialize_state_dict({"message_altitude_units": preset_value})[
            "message_altitude_units"
        ]
        is units
    )


def test_altitude_units_old_save_defaults_to_native() -> None:
    settings = Settings.__new__(Settings)
    settings.__setstate__({})
    assert settings.message_altitude_units is MessageAltitudeUnits.NATIVE


def test_invalid_altitude_units_preset_defaults_to_native() -> None:
    state = Settings.deserialize_state_dict(
        {"message_altitude_units": {"Enum": "MessageAltitudeUnits.REMOVED"}}
    )
    assert state["message_altitude_units"] is MessageAltitudeUnits.NATIVE
