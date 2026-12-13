"""Mission messages use the requested altitude unit for each recipient."""

from pathlib import Path

import pytest

HELPER = Path("resources/plugins/base/message_altitudes.lua")


@pytest.mark.parametrize(
    ("mode", "side", "expected"),
    [
        ("native", 2, "18000 ft"),
        ("native", 1, "5486 m"),
        ("native", "blue", "18000 ft"),
        ("native", "red", "5486 m"),
        ("feet", 2, "18000 ft"),
        ("feet", 1, "18000 ft"),
        ("meters", 2, "5486 m"),
        ("meters", 1, "5486 m"),
    ],
)
def test_message_altitude_formatter(mode: str, side: object, expected: str) -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.execute(HELPER.read_text(encoding="utf-8"))
    lua.globals().dcsRetribution = lua.table_from({"messageAltitudeUnits": mode})
    assert lua.globals().EscalationAltitude.format(5486.4, side) == expected


def test_missing_setting_defaults_to_native() -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.execute(HELPER.read_text(encoding="utf-8"))
    assert lua.globals().EscalationAltitude.format(304.8, 2) == "1000 ft"
    assert lua.globals().EscalationAltitude.format(304.8, 1) == "305 m"
