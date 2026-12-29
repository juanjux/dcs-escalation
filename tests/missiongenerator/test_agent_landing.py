"""Run the generated exfiltration waypoint against DCS terrain and controller doubles."""

from datetime import datetime
from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from dcs.mapping import Point
from dcs.point import MovingPoint
from dcs.task import Land, RunScript
from dcs.terrain import Caucasus

from game.ato.flighttype import FlightType
from game.missiongenerator.aircraft.waypoints.landingzone import LandingZoneBuilder
from game.missiongenerator.aircraft.waypoints.pydcswaypointbuilder import (
    PydcsWaypointBuilder,
)
from game.spies.air import AgentZone
from game.theater.player import Player


def landing_task(*, clients: int = 0, recovery: bool = True, offset: int = 0) -> Any:
    terrain = Caucasus()
    point = Point(100, 200, terrain)
    zone = AgentZone("Agent", point, Player.BLUE, uuid4(), recovery, point)
    flight = Mock(
        package=NS(target=zone),
        client_count=clients,
        flight_type=(
            FlightType.AGENT_EXFILTRATION if recovery else FlightType.AGENT_INFILTRATION
        ),
    )
    flight.coalition.game.settings.use_ai_combat_landing = False
    flight.coalition.game.settings.heli_cruise_alt_agl = 400
    group = Mock()
    group.name = 'Agent "A" · Transport'
    builder = LandingZoneBuilder(Mock(), group, flight, Mock(), datetime.min, Mock())
    waypoint = MovingPoint(Point(100 + offset, 200, terrain))
    waypoint.alt = 0
    with patch.object(PydcsWaypointBuilder, "build", return_value=waypoint):
        (task,) = builder.build().tasks
    if clients == 0 and recovery:
        assert waypoint.alt_type == "RADIO" and waypoint.alt == 122
    else:
        assert waypoint.alt == 0
    return task


def test_native_landing_for_clients_and_infiltration() -> None:
    assert isinstance(landing_task(clients=1), Land)
    assert isinstance(landing_task(recovery=False), Land)


def run_landing(terrain: str, offset: int = 0) -> Any:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.execute("""
        timer = {getTime=function() return 9 end,
            scheduleFunction=function(fn, _, t) assert(t==10) run=fn end}
        env = {info=function() end, warning=function(s) warning=s end}
        land = {SurfaceType={LAND=1}, getSurfaceType=function(p) return 1 end,
            getHeight=function(p) return 10 end}
        Object = {Category={UNIT=1, STATIC=3, SCENERY=5}}
        world = {VolumeType={SPHERE=0}, searchObjects=function() end}
        controller = {pushTask=function(_, t) assert(not task) task=t end}
        group = {isExist=function() return true end, getController=function() return controller end}
        Group = {getByName=function(name)
            assert(name=='Agent "A" · Transport') return group end}
    """)
    lua.execute(terrain)
    command = landing_task(offset=offset)
    assert isinstance(command, RunScript)
    lua.execute(command.params["action"]["params"]["command"])
    lua.execute("assert(not task) run()")
    return lua.globals()


def test_exfiltration_moves_off_slope_avoids_water_and_obstacles() -> None:
    state = run_landing("""
        function land.getHeight(p) return 200 + math.max(0, p.x - 50) * 0.2 end
        function land.getSurfaceType(p) return p.y < 190 and 2 or 1 end
        function world.searchObjects(categories, volume, check)
            if volume.params.point.z < 245 then
                check({getCategory=function() return Object.Category.STATIC end})
            end
        end
    """)
    assert state.warning is None
    assert state.task.id == "Land"
    params = state.task.params
    assert params.durationFlag and params.duration == 30
    assert params.combatLandingFlag is False
    p = params.point
    assert p.x <= 30 and p.y >= 245
    assert (p.x - 100) ** 2 + (p.y - 200) ** 2 <= 175**2


def test_exfiltration_keeps_flat_site_and_stays_within_smoke_radius() -> None:
    p = run_landing("").task.params.point
    assert (p.x, p.y) == (100, 200)
    p = run_landing("", offset=1900).task.params.point
    assert (p.x - 100) ** 2 + (p.y - 200) ** 2 < 1852**2
    flooded = run_landing("function land.getSurfaceType() return 2 end")
    assert flooded.task is None and "No clear" in flooded.warning
    unavailable = run_landing("land.getHeight=nil")
    assert "terrain check failed" in unavailable.warning
    assert unavailable.task.params.point.x == 100
