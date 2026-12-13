"""An RTB notification also retires CAS tasks when no prerequisites are registered."""

from pathlib import Path

import pytest


@pytest.mark.parametrize("mode", ["enabled", "disabled", "error"])
def test_returning_hook_is_optional_and_independent_of_prerequisites(mode: str) -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.globals().mode = mode
    lua.execute("""
        notifications={};warnings={}
        env={warning=function(message) warnings[#warnings+1]=message end}
        if mode~='disabled' then
          RealisticCAS={priorityReturning=function(name)
            notifications[#notifications+1]=name
            if mode=='error' then error('priority callback failed') end
          end}
        end
    """)
    lua.execute(Path("resources/plugins/base/flight-outcomes.lua").read_text())
    lua.execute("EscalationFlightOutcomes.returning('CAS')")
    assert lua.eval("#notifications") == (0 if mode == "disabled" else 1)
    assert lua.eval("#warnings") == (1 if mode == "error" else 0)
    if mode != "disabled":
        assert lua.eval("notifications[1]") == "CAS"
