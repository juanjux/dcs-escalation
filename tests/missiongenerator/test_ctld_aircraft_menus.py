"""Execute the CTLD group menu regression scenarios under Lua 5.1."""

from pathlib import Path

import pytest


def test_ctld_aircraft_menus() -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.execute(
        Path(__file__).with_name("ctld_aircraft_menus_test.lua").read_text("utf-8")
    )
