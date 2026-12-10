"""Generated scenery tables must be readable by the Lua scoring script."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from dcs import Mission
from dcs.action import DoScript
from dcs.triggers import TriggerZoneQuadPoint

from game.missiongenerator.luagenerator import LuaGenerator
from game.theater.theatergroup import SceneryUnit
from game.theater.player import Player
from tests.missiongenerator.test_persistent_damage_runtime import (
    runtime as damage_runtime,
)


def generated_mission(owner: Player = Player.RED, *, quad: bool = False) -> Mission:
    generator: Any = object.__new__(LuaGenerator)
    # A long, narrow rectangle rotated 45 degrees around (100, 200).
    zone = Mock(
        spec=TriggerZoneQuadPoint,
        verticies=[
            SimpleNamespace(x=x, y=y)
            for x, y in [(0, 120), (20, 100), (200, 280), (180, 300)]
        ],
    )
    units = [
        Mock(
            spec=SceneryUnit,
            zone=zone if quad else None,
            alive=True,
            position=SimpleNamespace(x=100, y=200),
        ),
        Mock(
            spec=SceneryUnit,
            zone=None,
            alive=False,
            position=SimpleNamespace(x=500, y=200),
        ),
    ]
    units[0].name, units[1].name = "alive", "dead"
    generator.game = SimpleNamespace(
        theater=SimpleNamespace(
            ground_objects=[
                SimpleNamespace(
                    name="Factory",
                    category="factory",
                    units=units,
                    control_point=SimpleNamespace(captured=owner),
                )
            ]
        )
    )
    generator.mission = Mission()
    generator._seed_scenery_objectives()
    return generator.mission


def scenery_preamble(owner: Player = Player.RED, *, quad: bool = False) -> str:
    action = generated_mission(owner, quad=quad).triggerrules.triggers[0].actions[0]
    assert isinstance(action, DoScript)
    return str(action.text.id)


def runtime() -> Any:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime(unpack_returned_tuples=True)
    lua.execute("""
        logger={info=function() end}; dead_events={}; kill_details={}
        timer={getTime=function() return 42 end}
        mist={getHeading=function() return 0 end}
        world={event={S_EVENT_DEAD=1,S_EVENT_KILL=2,S_EVENT_UNIT_LOST=3,S_EVENT_HIT=4}}
        death_time={}; kill_events={}; unit_lost_events={}; destroyed_objects_positions={}
        function object_at(x, z, id, life)
            local p={x=x,y=0,z=z}
            return {getPoint=function() return p end,
                    getPosition=function() return {p=p} end,
                    getTypeName=function() return "scenery" end,
                    getLife=function() return life end,
                    getName=function() return id or 71000001 end}
        end
        function emit(kind, obj)
            local id=world.event["S_EVENT_"..kind]
            if kind=="KILL" or kind=="HIT" then
                handle({id=id, target=obj, initiator=object_at(0,0,"pilot")})
            else
                handle({id=id, initiator=obj})
            end
        end
    """)
    load_scenery_handler(lua)
    return lua


def load_scenery_handler(lua: Any) -> None:
    source = Path("resources/plugins/base/dcs_retribution.lua").read_text(
        encoding="utf-8"
    )
    section = source[
        source.index("SCENERY_MATCH_RADIUS =") : source.index(
            "local function ends_with"
        )
    ]
    start = source.index("local function is_player_despawn(name)")
    handler = source[start : source.index("\nif DIAG_ENABLED then", start)]
    lua.execute(
        section + handler + "\ncredit_test = credit_scenery_zone; handle = onEvent"
    )


@pytest.mark.parametrize("legacy", [False, True])
def test_generated_miz_matches_and_credits_once(tmp_path: Path, legacy: bool) -> None:
    mission = generated_mission()
    path = tmp_path / "scenery.miz"
    mission.save(str(path))
    lua = runtime()
    # The script can load before the generated data.
    assert lua.eval("scenery_zone_for(object_at(100, 200))") == (None, None)
    with ZipFile(path) as archive:
        lua.execute(archive.read("mission").decode("utf-8"))
        lua.execute(archive.read("l10n/DEFAULT/dictionary").decode("utf-8"))
    lua.execute("""
        function getValueDictByKey(key) return dictionary[key] or key end
        function a_do_script(code) assert(loadstring(code))() end
    """)
    lua.execute(lua.globals().mission.trig.actions[1])
    if legacy:
        lua.execute(
            "RETRIBUTION_SCENERY_ZONES=ESCALATION_SCENERY_ZONES; ESCALATION_SCENERY_ZONES=nil"
        )
    zone, distance = lua.eval("scenery_zone_for(object_at(100, 200))")
    assert (zone.name, zone.objective, distance) == ("alive", "Factory", 0)
    assert zone.coalition == 1
    assert lua.eval("credit_test(object_at(131, 200))") is False
    assert lua.eval("credit_test(object_at(100, 200))") is True
    assert lua.eval("credit_test(object_at(100, 200))") is False
    assert lua.eval("credit_test(object_at(500, 200))") is False
    assert list(lua.globals().dead_events.values()) == ["alive"]


def test_current_table_takes_precedence_even_when_empty() -> None:
    lua = runtime()
    lua.execute(
        "ESCALATION_SCENERY_ZONES={}; RETRIBUTION_SCENERY_ZONES={{name='old',x=0,y=0}}"
    )
    assert lua.eval("scenery_zone_for(object_at(0, 0))") == (None, None)


@pytest.mark.parametrize(
    "owner,side", [(Player.BLUE, 2), (Player.RED, 1), (Player.NEUTRAL, 0)]
)
def test_generated_zone_has_the_campaign_owner(owner: Player, side: int) -> None:
    lua = runtime()
    lua.execute(scenery_preamble(owner))
    assert lua.globals().ESCALATION_SCENERY_ZONES[1].coalition == side


def test_polygon_controls_credit_but_allows_nearby_log_labels() -> None:
    lua = runtime()
    lua.execute(scenery_preamble(quad=True))
    # Outside the rectangle, even though the center is less than 30 m away.
    zone, distance = lua.eval("scenery_zone_for(object_at(100, 222))")
    assert (zone.name, distance) == ("alive", 22)
    assert lua.eval("credit_test(object_at(100, 222))") is False
    assert lua.eval("credit_test({})") is False
    assert lua.eval("credit_test(object_at(0, 120))") is True  # vertex
    assert lua.eval("scenery_zone_for(object_at(110, 190), true)")[0].name == "alive"
    assert lua.eval("scenery_search_radius('alive')") == pytest.approx(128.06248)
    assert lua.eval("scenery_search_radius('dead')") == 30


def test_health_sampling_uses_the_same_rotated_footprint() -> None:
    lua = damage_runtime()
    load_scenery_handler(lua)
    lua.execute(scenery_preamble(quad=True))
    lua.execute("""
        logger={info=function() end}
        local entries=ESCALATION_PERSISTENT_DAMAGE
        entries[#entries+1]={name='alive',health=1,unsupported=true,x=100,z=200}
        inside=add('inside',10,100,true)
        inside.x,inside.z=160,260
        outside=add('outside',11,100,true)
        outside.x,outside.z=100,222
        scheduled[1](nil,2)
        inside.life=60
        outside.life=15
    """)
    assert lua.eval("escalationPersistentDamage.snapshot().alive") == 0.6


@pytest.mark.parametrize(
    "events",
    [
        ["KILL"],
        ["UNIT_LOST"],
        ["DEAD"],
        ["KILL", "UNIT_LOST", "KILL"],
        ["UNIT_LOST", "DEAD", "KILL", "KILL"],
        ["DEAD", "KILL", "UNIT_LOST"],
    ],
)
def test_scenery_events_credit_one_loss_and_at_most_one_kill(events: list[str]) -> None:
    lua = runtime()
    lua.execute(scenery_preamble(quad=True))
    for i, event in enumerate(events):
        obj = lua.globals().object_at(160, 260, 71000001 + i)
        lua.globals().emit(event, obj)
    assert list(lua.globals().dead_events.values()) == ["alive"]
    assert lua.globals().dirty_state
    details = list(lua.globals().kill_details.values())
    assert [(k.target, k.initiator) for k in details] == (
        [("alive", "pilot")] if "KILL" in events else []
    )
    assert not list(lua.globals().death_time.keys())


def test_neighbouring_rubble_and_unrelated_scenery_never_credit_live_zone() -> None:
    lua = runtime()
    lua.execute(scenery_preamble(quad=True))
    lua.execute("""
        ESCALATION_SCENERY_ZONES[2].x=160
        ESCALATION_SCENERY_ZONES[2].y=260
        emit("KILL",object_at(160,260))
        emit("UNIT_LOST",object_at(160,260))
        emit("KILL",object_at(100,222,71000002))
        emit("DEAD",object_at(100,222,71000002))
    """)
    assert not list(lua.globals().dead_events.values())
    assert [d.target for d in lua.globals().kill_details.values()] == [71000002]
    # The closer point zone does not own a piece outside its 30 m tolerance.
    lua.execute('emit("UNIT_LOST",object_at(135,235))')
    assert list(lua.globals().dead_events.values()) == ["alive"]


def test_only_indestructible_scenery_gets_credit_on_hit() -> None:
    lua = runtime()
    lua.execute(scenery_preamble(quad=True))
    lua.execute('emit("HIT",object_at(160,260,71000001,100))')
    assert not list(lua.globals().dead_events.values())
    lua.execute("""
        emit("HIT",object_at(160,260,71000001,1e38))
        emit("KILL",object_at(160,260))
    """)
    assert list(lua.globals().dead_events.values()) == ["alive"]
    assert [d.target for d in lua.globals().kill_details.values()] == ["alive"]


def test_late_hit_cannot_claim_an_earlier_loss() -> None:
    lua = runtime()
    lua.execute(scenery_preamble(quad=True))
    lua.execute("""
        emit("UNIT_LOST",object_at(160,260))
        emit("HIT",object_at(140,240,71000002,1e38))
    """)
    assert list(lua.globals().dead_events.values()) == ["alive"]
    assert not list(lua.globals().kill_details.values())
