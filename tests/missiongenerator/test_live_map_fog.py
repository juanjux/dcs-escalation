import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from dcs import Mission
from dcs.mapping import Point
from dcs.vehicles import Unarmed

from game.liveflights import LiveFlightSession, Views
from game.missiongenerator.luagenerator import LuaGenerator
from game.missiongenerator.missiondata import MissionData


@pytest.mark.parametrize("f10", [True, False])
def test_contact_sources_are_separate_from_live_positions(f10: bool) -> None:
    mission = Mission()
    position = Point(0, 0, mission.terrain)
    blue, red = mission.country("USA"), mission.country("Russia")
    mission.vehicle_group(blue, "Blue", Unarmed.Ural_375, position)
    front = mission.vehicle_group(
        red, "Front", Unarmed.Ural_375, position, group_size=2
    )
    front.hidden = f10
    armor = mission.vehicle_group(
        red, "Armor", Unarmed.Ural_375, position, group_size=3
    )
    hidden = mission.vehicle_group(
        red, "Hidden", Unarmed.Ural_375, position, group_size=2
    )
    hidden.hidden = True
    known = mission.vehicle_group(
        red, "Known", Unarmed.Ural_375, position, group_size=2
    )
    known.units[1].name = "0042 | Supply truck"
    config = {
        "registry": {
            "groups": [{"name": name} for name in ("Front", "Armor", "Hidden", "Blue")]
        },
        "frontlineMapGroups": [{"name": "Front"}] if f10 else [],
    }
    session = LiveFlightSession()
    settings = SimpleNamespace(
        map_coalition_visibility=Views.All, external_views_allowed=True
    )
    game: Any = SimpleNamespace(settings=settings)
    unit_map: Any = SimpleNamespace(
        theater_objects={known.units[1].name: object()}, scenery_objects={}
    )
    generator = LuaGenerator(game, mission, MissionData(), unit_map)
    with patch.object(generator, "inject_lua_trigger") as inject:
        generator._inject_live_map(session, config)
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.execute(
        "EscalationLiveFlights={start=function(_,g,_,_,c,f) groups=g; contacts=c; formations=f end}"
    )
    lua.execute(inject.call_args.args[0])
    assert sorted(lua.globals().groups.values()) == ["Blue", "Known"]
    assert dict(lua.globals().formations) == {"Known": True}
    assert dict(lua.globals().contacts) == {"Front": front.id, "Armor": armor.id}
    assert len(session.entries) == 5
    truck_key = session.member_keys["Known"]["0042 | Supply truck"]
    assert session.entries[truck_key].label == "Known · 0042 | Supply truck"
    assert session.entries["Armor"].label == f"Contact {armor.id}"
    assert "Hidden" not in session.entries
    session.register_surface(mission, Views.Allies, None, config)
    assert not session.can_show_enemies and not session.contacts
    assert not session.member_keys
    assert set(session.entries) == {"Blue"}
    session.register_surface(mission, Views.All, None)
    assert not session.contacts
    assert len(session.member_keys["Armor"]) == 3
    session.register_surface(mission, Views.All, None, config)
    assert set(session.member_keys) == {"Known"}
    assert len(session.entries) == 5
    settings.external_views_allowed = False
    generator._inject_live_map(session, config)
    assert not session.entries and not session.member_keys and not session.contacts


def test_live_map_starts_with_quoted_group_names(tmp_path: Path) -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    mission = Mission()
    position = Point(0, 0, mission.terrain)
    contact = 'infantry|81|17|MANPADS SA-18 Igla "Grouse"|'
    formation = r'Convoy "West"\truck'
    front = mission.vehicle_group(
        mission.country("Russia"), contact, Unarmed.Ural_375, position
    )
    mission.vehicle_group(
        mission.country("USA"), formation, Unarmed.Ural_375, position, group_size=2
    )
    settings = SimpleNamespace(
        map_coalition_visibility=Views.All, external_views_allowed=True
    )
    game: Any = SimpleNamespace(settings=settings)
    generator = LuaGenerator(game, mission, MissionData())
    config = {"registry": {"groups": [{"name": contact}]}, "frontlineMapGroups": []}
    generator._inject_live_map(LiveFlightSession(), config)

    path = tmp_path / "live.miz"
    mission.save(str(path))
    with ZipFile(path) as archive:
        lua.execute(archive.read("mission").decode())
        lua.execute(archive.read("l10n/DEFAULT/dictionary").decode())
    lua.execute("""
        function getValueDictByKey(key) return dictionary[key] or key end
        function a_do_script(code) assert(loadstring(code))() end
        EscalationLiveFlights = {start = function(_, g, _, _, c, f)
            groups, contacts, formations = g, c, f
        end}
    """)
    for action in lua.globals().mission.trig.actions.values():
        if "EscalationLiveFlights.start" in action:
            lua.execute(action)
    assert list(lua.globals().groups.values()) == [formation]
    assert dict(lua.globals().contacts) == {contact: front.id}
    assert dict(lua.globals().formations) == {formation: True}


def test_lua_exports_only_current_blue_reports_without_following_or_renewing() -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime(unpack_returned_tuples=True)
    plugins = Path("resources/plugins")
    for script in ("base/json.lua", "realisticcas/core.lua", "base/live-flights.lua"):
        lua.execute((plugins / script).read_text("utf-8"))
    lua.execute("""
        debriefing_file_location = "/test/state.json"
        timer = {getTime=function() return 0 end, scheduleFunction=function(fn) tick=fn end}
        world = {addEventHandler=function() end}
        env = {warning=error}
        os = {time=function() return now end, remove=function() end}
        results = {}
        io = {open=function() return {
            write=function(_, payload) table.insert(results, payload); return true end,
            close=function() return true end
        } end}
        Group = {getByName=function() error("Unexpected live position lookup") end}
        EscalationLiveFlights.start("test", {}, {}, {}, {Front=1, Armor=2, OtherSide=3})
        function sample(t) now=t; tick(nil,t) end
        sample(0)
        local service = RealisticCAS.new{
            clock=function() return now end, ttl=10, enabled=true,
            setVisible=function() return true end
        }
        local fog = {service=service, getContact=function(_,id,side)
            if id == 2 then error("Contact temporarily unavailable") end
            return service:getContact(id,side)
        end}
        RealisticCAS.mission = {active=true, fog=fog}
        assert(service:register(1,1) and service:register(2,1) and service:register(3,2))
        sample(2)
        local p={x=10,y=20,z=30}
        assert(service:observe(1,2,p,"test","Truck"))
        assert(service:observe(2,2,p))
        assert(service:observe(3,1,p))
        p.x=999
        sample(4)
        sample(10)
        sample(12)
        assert(service:observe(1,2,p,"test","Truck"))
        sample(14)
        RealisticCAS.mission.active=false
        sample(16)
    """)
    reports = [
        json.loads(payload)["flights"] for payload in lua.globals().results.values()
    ]
    seen = [
        {"group": "Front", "position": {"x": 10, "y": 20, "z": 30}, "contact": "Truck"}
    ]
    assert reports[:5] == [[], [], seen, seen, []]
    assert reports[5][0]["position"]["x"] == 999
    assert not reports[6]
