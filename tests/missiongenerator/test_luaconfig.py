from unittest.mock import Mock

import pytest
from dcs.lua import dumps

from game.missiongenerator.imac import inject
from game.missiongenerator.luaconfig import dump_config


def test_ordinary_config_keeps_the_pydcs_format() -> None:
    config = {"enabled": False, "entries": [{2: 0, 7: "seven"}]}
    assert dump_config(config) == dumps(config)


def test_generated_script_accepts_nested_tuples_in_lua_51() -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    generator = Mock()
    entries = [("one",), {"values": ((), (True, 3))}]
    config = {"entries": entries, "indices": {2: (4, 5)}}
    inject(generator, config)
    script = generator.inject_lua_trigger.call_args.args[0]
    lua.execute("EscalationIMAC = {start = function(t) captured = t end}")
    lua.execute(script)
    assert lua.eval("captured.entries[1][1]") == "one"
    assert lua.eval("#captured.entries[2].values[1]") == 0
    assert lua.eval("captured.entries[2].values[2][1]") is True
    assert lua.eval("captured.entries[2].values[2][2]") == 3
    assert lua.eval("captured.indices[2][1]") == 4
    assert lua.eval("captured.indices[1]") is None
    assert entries == [("one",), {"values": ((), (True, 3))}]
