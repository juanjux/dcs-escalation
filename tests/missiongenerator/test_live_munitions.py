import json
import os
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from game.dcscamera import CameraSubject
from game.liveflights import LiveFlightSession, MonitoredFlight
from game.polldebriefingfilethread import PollDebriefingFileThread


def test_surface_only_session_polls_twice_per_debrief_check() -> None:
    sim = Mock(miz_generated_at=0)
    sim.live_flights.flights = {}
    sim.live_flights.surface = {
        "Ship": MonitoredFlight("Ship", True, CameraSubject.SHIP)
    }
    watcher = PollDebriefingFileThread(Mock(), sim)
    with (
        patch("game.polldebriefingfilethread._candidate_state_dirs", return_value=[]),
        patch(
            "game.polldebriefingfilethread._candidate_state_files", return_value=[]
        ) as files,
        patch.object(watcher._stop_event, "wait", side_effect=[False, False]),
        patch.object(watcher, "stopped", side_effect=[False, True]),
    ):
        watcher.run()
    files.assert_called_once()
    assert sim.live_flights.poll.call_count == 2


def test_shots_follow_only_eligible_groups_and_expire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    session = LiveFlightSession()
    session.flights = {"Pair": MonitoredFlight("Pair", True)}
    session.surface = {
        "Battery": MonitoredFlight(
            "Radar", False, CameraSubject.GROUND, group="Battery"
        ),
        "Ship": MonitoredFlight("Ship", True, CameraSubject.SHIP),
        "Front": MonitoredFlight("Contact 42", False, CameraSubject.GROUND),
    }
    session.contacts = {"Front": 42}
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.globals().debriefing_file_location = (tmp_path / "state.json").as_posix()
    lua.globals().missionId = session.id
    for name in ("json.lua", "live-flights.lua"):
        lua.execute((Path("resources/plugins/base") / name).read_text("utf-8"))
    lua.execute("""
        world = {
            event={S_EVENT_SHOT=1, S_EVENT_MISSION_END=12},
            addEventHandler=function(value) handler=value end
        }
        timer = {getTime=function() return 0 end, scheduleFunction=function(f) tick=f end}
        env = {warning=error}
        wall=100
        os.time=function() return wall end
        Group = {getByName=function() return nil end}
        Weapon={Category={SHELL=0, MISSILE=1, ROCKET=2, BOMB=3, TORPEDO=4}}
        EscalationLiveFlights.start(missionId, {"Pair","Battery","Ship"}, {}, {}, {Front=42})
        function shoot(group, kind)
            local unit = {getGroup=function() return {getName=function() return group end} end}
            local w = {
                getDesc=function() return {category=kind} end,
                getTypeName=function() return "Test_"..kind end,
                isExist=function() return true end,
                getPoint=function() return {x=wall,y=200,z=500} end
            }
            handler:onEvent({id=1,initiator=unit,weapon=w})
            return w
        end
        handler:onEvent({id=1,initiator={},weapon={}})
        shoot("Front",1)
        shoot("Excluded",2)
        bad=shoot("Pair",2)
        bad.getPoint=function() return {x=0/0,y=0,z=0} end
        bomb=shoot("Pair",3)
        missile=shoot("Battery",1)
        second=shoot("Battery",1)
        rocket=shoot("Pair",2)
        shell=shoot("Ship",0)
        torpedo=shoot("Ship",4)
        tick(nil, 10)
    """)
    path = session.paths[0]
    raw = json.loads(path.read_bytes())
    assert [w["kind"] for w in raw["munitions"]] == [
        "Bomb",
        "Missile",
        "Missile",
        "Rocket",
        "Shell",
        "Torpedo",
    ]
    assert {w["group"] for w in raw["munitions"]} == {"Pair", "Battery", "Ship"}
    # Verify the desktop also rejects unexpected sources before rendering.
    for group in ("Excluded", "Front"):
        raw["munitions"].append(dict(raw["munitions"][0], group=group))
    path.write_text(json.dumps(raw), encoding="utf-8")
    first = session.poll()
    assert first and len({w.id for w in first.munitions}) == 6
    assert len(first.munitions) == 6
    survivor = first.munitions[2].id
    lua.execute("""
        bomb.isExist=function() return false end
        missile.getPoint=function() error("vanished") end
        rocket.isExist=function() error("destroyed") end
        shell.isExist=bomb.isExist
        torpedo.isExist=bomb.isExist
        wall=101
        tick(nil, 11)
    """)
    os.utime(path, (102, 102))
    next_sample = session.poll()
    assert next_sample and len(next_sample.munitions) == 1
    assert next_sample.munitions[0].id == survivor
    assert next_sample.munitions[0].position.x == 101
    lua.execute("second.isExist=bomb.isExist; wall=104; tick(nil, 14)")
    os.utime(path, (104, 104))
    empty = session.poll()
    assert empty and not empty.munitions
