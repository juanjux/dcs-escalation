import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from game.liveflights import LiveFlightSession, Views
from game.missiongenerator.aircraft.flightdata import FlightData
from game.theater.player import Player


def test_snapshot_tracks_the_first_active_survivor_and_last_order() -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime(unpack_returned_tuples=True)
    scripts = Path("resources/plugins/base")
    lua.execute((scripts / "json.lua").read_text("utf-8"))
    lua.execute(r"""
        debriefing_file_location = [[C:\DCS\state-123.json]]
        local function unit(active, life, x, y, z)
            return {
                isExist = function() return true end,
                isActive = function() return active end,
                getLife = function() return life end,
                getPoint = function() return {x=x, y=y, z=z} end,
                getID = function() return x end,
                getName = function() return 'Unit ' .. x end,
            }
        end
        lead = unit(true, 100, 1000, 3000, 2000)
        wing = unit(true, 100, 1100, 2900, 2100)
        members = {lead, wing}
        Group = {getByName = function(name)
            if name == 'Dodge 1' then
                return {
                    isExist = function() return true end,
                    getUnits = function() return members end,
                }
            elseif name == 'Late group' then
                return {
                    isExist = function() return true end,
                    getUnits = function() return {unit(false, 100, 7, 8, 9)} end,
                }
            end
        end}
        os = {
            time = function() return wall end,
            remove = function(path) removedPath = path end,
        }
        io = {open = function(path)
            writtenPath = path
            return {
                write = function(_, payload) samples[#samples + 1] = payload; return true end,
                close = function() return true end,
            }
        end}
        timer = {
            getTime = function() return 0 end,
            scheduleFunction = function(fn) tick = fn end,
        }
        world = {
            event = {S_EVENT_MISSION_END = 9},
            addEventHandler = function(value) handler = value end,
            removeEventHandler = function() end,
        }
        EscalationIMAC = {instance = {states = {
            ['Dodge 1'] = {lastOrder = {kind='hold', reason='waiting for support', time=4}}
        }}}
        samples = {}
        """)
    lua.execute((scripts / "live-flights.lua").read_text("utf-8"))
    lua.execute("""
        EscalationLiveFlights.start('test', {'Dodge 1', 'Late group', 'Destroyed group'})
        wall = 100
        assert(tick(nil, 5) == 6)
        lead.getLife = function() return 0 end
        assert(tick(nil, 150) == 151)
        assert(#samples == 1)
        wall = 102
        assert(tick(nil, 200) == 201)
        wing.isActive = function() return false end
        wall = 104
        assert(tick(nil, 300) == 301)
        mission_ended = true
        assert(tick(nil, 500) == nil)
        handler:onEvent({id=9})
        assert(writtenPath == removedPath)
        """)
    assert lua.globals().writtenPath == r"C:\DCS\escalation-flights-test.json"
    first, second, third = [json.loads(row) for row in lua.globals().samples.values()]
    assert first["mission_id"] == "test"
    assert first["model_time"] == 5
    order = {"kind": "hold", "reason": "waiting for support", "time": 4}
    assert first["flights"] == [
        {
            "group": "Dodge 1",
            "position": {"x": 1000, "y": 3000, "z": 2000},
            "unit_id": 1000,
            "unit_name": "Unit 1000",
            "order": order,
        }
    ]
    assert second["flights"][0]["position"] == {"x": 1100, "y": 2900, "z": 2100}
    assert second["flights"][0]["unit_name"] == "Unit 1100"
    assert third["flights"] == [{"group": "Dodge 1", "order": order}]


def test_monitor_validates_the_launch_and_retries_partial_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    monitor = LiveFlightSession()
    flights = [
        cast(
            FlightData,
            SimpleNamespace(
                group_name=group,
                friendly=side,
                custom_name=None,
                callsign=group,
                flight_type=SimpleNamespace(value="Ferry"),
                package=SimpleNamespace(target=SimpleNamespace(name="Airfield")),
            ),
        )
        for group, side in (("Own", Player.BLUE), ("Other", Player.RED))
    ]
    monitor.register(flights, Views.MyAircraft)
    assert not monitor.flights
    monitor.register(flights, Views.Allies)
    assert list(monitor.flights) == ["Own"]
    path = monitor.paths[0]
    data = {
        "mission_id": "previous",
        "model_time": 10,
        "flights": [{"group": "Own"}, {"group": "Other"}],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    assert monitor.poll() is None

    path.write_text("{", encoding="utf-8")
    stamp = path.stat().st_mtime + 2
    os.utime(path, (stamp, stamp))
    assert monitor.poll() is None
    data["mission_id"] = monitor.id
    path.write_text(json.dumps(data), encoding="utf-8")
    os.utime(path, (stamp, stamp))
    sample = monitor.poll()
    assert sample is not None
    assert [entry.group for entry in sample.flights] == ["Own"]
    assert monitor.poll() is None
