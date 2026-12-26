import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from dcs import Mission
from dcs.ships import Dry_cargo_ship_1
from dcs.statics import Fortification
from dcs.terrain import Caucasus
from dcs.vehicles import Unarmed

from game.dcscamera import CameraSubject
from game.liveflights import LiveFlightSession, Views
from game.missiongenerator.aircraft.flightdata import FlightData
from game.theater.player import Player


@pytest.mark.parametrize("formation", [False, True])
def test_snapshot_tracks_active_survivors_and_last_order(formation: bool) -> None:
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
        StaticObject = {getByName = function(name)
            if name == "Hangar" then
                return {
                    isExist = function() return true end,
                    getPoint = function() return {x = 70, y = 90, z = 60} end,
                }
            end
        end}
        land = {getHeight = function(point) return 50 end}
        samples = {}
        """)
    lua.execute((scripts / "live-flights.lua").read_text("utf-8"))
    lua.globals().formation = formation
    lua.execute("""
        EscalationLiveFlights.start(
            'test', {'Dodge 1', 'Late group', 'Destroyed group'},
            {'Hangar', 'Missing static'}, {Bridge = {15, 25}}, {},
            formation and {['Dodge 1'] = true} or nil
        )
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
    if formation:
        assert first["flights"].pop(1) == {
            "group": "Dodge 1",
            "position": {"x": 1100, "y": 2900, "z": 2100},
            "unit_id": 1100,
            "unit_name": "Unit 1100",
            "order": order,
        }
    assert first["flights"] == [
        {
            "group": "Dodge 1",
            "position": {"x": 1000, "y": 3000, "z": 2000},
            "unit_id": 1000,
            "unit_name": "Unit 1000",
            "order": order,
        },
        {
            "group": "Hangar",
            "unit_name": "Hangar",
            "position": {"x": 70, "y": 90, "z": 60},
        },
        {
            "group": "Bridge",
            "unit_name": "Bridge",
            "position": {"x": 15, "y": 50, "z": 25},
        },
    ]
    assert len(second["flights"]) == 3
    assert second["flights"][0]["position"] == {"x": 1100, "y": 2900, "z": 2100}
    assert second["flights"][0]["unit_name"] == "Unit 1100"
    assert third["flights"][0] == {"group": "Dodge 1", "order": order}


def test_surface_registration_respects_mission_visibility() -> None:
    terrain = Caucasus()
    mission = Mission(terrain)
    position = terrain.airports["Batumi"].position
    blue = mission.country("USA")
    red = mission.country("Russia")
    mission.vehicle_group(blue, "Blue ground", Unarmed.Ural_375, position)
    hidden = mission.vehicle_group(red, "Hidden ground", Unarmed.Ural_375, position)
    hidden.hidden = True
    mission.ship_group(red, "Red ship", Dry_cargo_ship_1, position)
    static = mission.static_group(blue, "Blue hangar", Fortification.Hangar_A, position)
    name = str(static.units[0].name)

    monitor = LiveFlightSession()
    monitor.register_surface(mission, Views.Allies, None)
    assert {key: entry.subject for key, entry in monitor.surface.items()} == {
        "Blue ground": CameraSubject.GROUND,
        name: CameraSubject.BUILDING,
    }
    monitor.register_surface(mission, Views.All, None)
    assert monitor.surface["Red ship"].subject is CameraSubject.SHIP
    assert "Hidden ground" not in monitor.surface
    monitor.register_surface(mission, Views.MyAircraft, None)
    assert not monitor.surface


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
                aircraft_type=SimpleNamespace(dcs_id="C-130"),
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
    own = monitor.flights["Own"]
    assert own.label == "Own · Ferry · Airfield"
    assert own.aircraft == "C-130"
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
