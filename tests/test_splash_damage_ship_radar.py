"""Exercise the plugin's HIT handler with Lua 5.1 and fake DCS objects."""

from typing import Any

import pytest

from tests.test_splash_damage_configuration import METADATA, PLUGIN_DIR


@pytest.fixture
def mission() -> Any:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.execute("""
        local function stub() end
        env={info=stub,warning=error}
        timer={scheduleFunction=stub,getTime=function() return 1 end}
        world={event={S_EVENT_HIT=2, S_EVENT_SHOT=1}, addEventHandler=stub}
        Object={Category={UNIT=1, STATIC=3}}
        Unit={Category={SHIP=3, GROUND_UNIT=2}}
        missionCommands={addSubMenu=stub,addCommand=stub}
        trigger={action={outText=stub}}
    """)
    script = PLUGIN_DIR / METADATA["scriptsWorkOrders"][0]["file"]
    lua.execute(script.read_text(encoding="utf-8"))
    lua.execute("""
        -- Isolate the handler from unrelated tracking and the optional hit log.
        onWpnEvent=function() end
        logEvent=function() end
        trigger.action.outText=function(s) message=s end
        splash_damage_options.shipRadarDamageEnable=true
        splash_damage_options.game_messages=true
        splash_damage_options.wave_explosions=false
        ship={getCategory=function() return Object.Category.UNIT end,
              getTypeName=function() return "Test ship" end,
              getDesc=function() return {category=Unit.Category.SHIP} end,
              enableEmission=function(self, flag) self.radar=flag end}
        event={id=world.event.S_EVENT_HIT,target=ship,
               weapon={getTypeName=function() return " AGM_88C " end}}
        function send() WpnHandler:onEvent(event) end
    """)
    return lua


def test_direct_hit_without_blast_wave(mission: Any) -> None:
    mission.execute("send()")
    assert mission.globals().ship.radar is False
    assert mission.globals().message == "BDA: Test ship radar destroyed"


def test_silent_hit(mission: Any) -> None:
    mission.execute("splash_damage_options.game_messages=false; send()")
    assert mission.globals().ship.radar is False
    assert mission.globals().message is None


@pytest.mark.parametrize(
    "setup",
    [
        "splash_damage_options.shipRadarDamageEnable=false",
        "event.weapon.getTypeName=function() return 'Mk_82' end",
        "event.id=world.event.S_EVENT_SHOT",
        "ship.getDesc=function() return {category=Unit.Category.GROUND_UNIT} end",
        "ship.getCategory=function() return Object.Category.STATIC end",
        "event.target=nil",
        "event.weapon=nil",
        "event.weapon.getTypeName=function() error('gone') end",
    ],
)
def test_unaffected(mission: Any, setup: str) -> None:
    mission.execute(setup + "; send()")
    assert mission.globals().ship.radar is None
    assert mission.globals().message is None
