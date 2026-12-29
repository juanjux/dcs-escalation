"""Exercise generated helicopter waypoints with DCS terrain and controller doubles."""

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from dcs.mapping import Point
from dcs.point import MovingPoint
from dcs.task import Land, RunScript
from dcs.terrain import Caucasus

from game.ato.flightplans.airassault import AirAssaultFlightPlan
from game.ato.flighttype import FlightType
from game.ato.flightwaypointtype import FlightWaypointType
from game.missiongenerator.aircraft.waypoints.landingzone import LandingZoneBuilder
from game.missiongenerator.aircraft.waypoints.pydcswaypointbuilder import (
    PydcsWaypointBuilder,
)
from game.plugins import LuaPluginManager
from game.spies.air import AgentZone
from game.theater.player import Player


def test_base_loads_landing_script_once() -> None:
    base = next(
        p for p in LuaPluginManager.plugins() if p.definition.identifier == "base"
    )
    files = [order.filename for order in base.definition.work_orders]
    assert files.count("helicopter_landing.lua") == 1


def landing_tasks(
    *,
    clients: int = 0,
    role: FlightType = FlightType.AGENT_EXFILTRATION,
    offset: int = 0,
    dropoff: bool = False,
    helo: bool = True,
    count: int = 1,
    target_offset: int = 0,
    remain: bool = False,
) -> Any:
    terrain = Caucasus()
    point = Point(100, 200, terrain)
    assault = role is FlightType.AIR_ASSAULT
    zone = AgentZone(
        "Agent",
        point,
        Player.BLUE,
        uuid4(),
        role is FlightType.AGENT_EXFILTRATION,
        point,
    )
    flight = Mock(
        package=NS(target=NS() if assault else zone),
        client_count=clients,
        flight_type=role,
        is_helo=helo,
        count=count,
    )
    flight.coalition.game.settings.use_ai_combat_landing = assault
    flight.coalition.game.settings.heli_cruise_alt_agl = 400
    if assault:
        flight.flight_plan = Mock(spec=AirAssaultFlightPlan)
        flight.flight_plan.layout = NS(
            targets=[NS(position=Point(100 + target_offset, 200, terrain))],
            remain=remain,
        )
        flight.flight_plan.ctld_target_zone_radius.meters = 2500
    group = Mock()
    group.name = 'Agent "A" · Transport'
    kind = (
        FlightWaypointType.DROPOFF_ZONE if dropoff else FlightWaypointType.PICKUP_ZONE
    )
    builder = LandingZoneBuilder(
        Mock(waypoint_type=kind), group, flight, Mock(), datetime.min, Mock()
    )
    waypoint = MovingPoint(Point(100 + offset, 200, terrain))
    waypoint.alt = 61 if assault else 0
    with patch.object(PydcsWaypointBuilder, "build", return_value=waypoint):
        tasks = builder.build().tasks
    if assault:
        assert waypoint.alt == 61
    elif clients == 0 and helo and role is not FlightType.TRANSPORT:
        assert waypoint.alt_type == "RADIO" and waypoint.alt == 122
    else:
        assert waypoint.alt == 0
    return tasks


def test_native_landing_for_clients_and_other_flights() -> None:
    assert isinstance(landing_tasks(clients=1)[0], Land)
    assert isinstance(landing_tasks(role=FlightType.AIR_ASSAULT, helo=False)[0], Land)
    assert isinstance(landing_tasks(role=FlightType.TRANSPORT)[0], Land)
    land, split = landing_tasks(role=FlightType.AIR_ASSAULT, clients=1, dropoff=True)
    assert isinstance(land, Land) and isinstance(split, RunScript)


def run_landing(terrain: str, **kwargs: Any) -> Any:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.execute(Path("resources/plugins/base/helicopter_landing.lua").read_text())
    lua.execute("""
        timer = {getTime=function() return 9 end,
            scheduleFunction=function(fn, _, t) assert(t==10) run=fn end}
        env = {info=function() end, warning=function(s) warning=s end}
        land = {SurfaceType={LAND=1}, getSurfaceType=function(p) return 1 end,
            getHeight=function(p) return 10 end}
        Object = {Category={UNIT=1, STATIC=3, SCENERY=5}}
        world = {VolumeType={SPHERE=0}, searchObjects=function() end}
        controller = {pushTask=function(_, t) assert(not task) task=t end}
        trigger = {action={setUserFlag=function(flag, value) assert(value) released=flag end}}
        group = {isExist=function() return true end, getController=function() return controller end}
        Group = {getByName=function(name)
            assert(name=='Agent "A" · Transport') return group end}
    """)
    lua.execute(terrain)
    (command,) = landing_tasks(**kwargs)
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


def test_infiltration_searches_at_the_planned_lz_not_the_base() -> None:
    p = run_landing(
        "", role=FlightType.AGENT_INFILTRATION, offset=9260
    ).task.params.point
    assert (p.x, p.y) == (9360, 200)


def test_assault_pickup_avoids_the_depot_even_without_a_static_object() -> None:
    for terrain in ("", "land.getHeight=nil"):
        state = run_landing(terrain, role=FlightType.AIR_ASSAULT, count=2)
        assert state.task.id == "Land" and state.released is None
        p = state.task.params.point
        assert (p.x - 100) ** 2 + (p.y - 200) ** 2 == pytest.approx(50**2)


def test_assault_dropoff_reserves_space_and_defers_escort_release() -> None:
    # The only level ground is at the edge of the CTLD zone.
    state = run_landing(
        "function land.getHeight(p) return math.max(0, 330 - p.x)^2 / 2800 end",
        role=FlightType.AIR_ASSAULT,
        count=2,
        dropoff=True,
    )
    before_landing = state.released
    assert state.task.id == "ComboTask" and before_landing is None
    steps = state.task.params.tasks
    assert steps[1].id == "Land" and steps[1].params.combatLandingFlag
    assert steps[1].params.durationFlag and steps[1].params.duration == 30
    p = steps[1].params.point
    assert (p.x, p.y) == pytest.approx((300, 200))
    assert steps[2].id == "WrappedAction" and steps[2].params.action.id == "Script"
    state.loadstring(steps[2].params.action.params.command)()
    assert state.released.startswith("split-")


def test_assault_prefers_level_ground_inside_both_ctld_zones() -> None:
    def dropoff(terrain: str) -> Any:
        state = run_landing(
            terrain,
            role=FlightType.AIR_ASSAULT,
            count=2,
            dropoff=True,
            target_offset=2580,
        )
        return state.task.params.tasks[1].params.point

    p = dropoff("")
    assert (p.x - 100) ** 2 + (p.y - 200) ** 2 == pytest.approx(200**2)
    assert (p.x - 2680) ** 2 + (p.y - 200) ** 2 <= 2400**2
    # A flat patch in the drop-off circle beats a hillside in the overlap.
    p = dropoff("function land.getHeight(p) return math.max(0, p.x - 130) end")
    assert (p.x, p.y) == (100, 200)


def test_assault_does_not_land_outside_the_zone_or_strand_the_escort() -> None:
    state = run_landing(
        "function land.getSurfaceType(p) return p.x > 400 and 1 or 2 end",
        role=FlightType.AIR_ASSAULT,
        dropoff=True,
    )
    assert state.task is None and "No clear" in state.warning
    assert state.released.startswith("split-")


CTLD = """
    function timer.scheduleFunction(fn, _, t)
        if t==10 then run=fn else monitor=fn end
    end
    ctld = {callbacks={}, addCallback=function(fn) transfer=fn end,
            inAir=function(u) return u.airborne end}
    function helicopter(name)
        return {isExist=function() return true end, getLife=function() return 58 end,
            getName=function() return name end,
            getPoint=function() return {x=220, y=205, z=200} end}
    end
    lead, wing = helicopter("Lead"), helicopter("Wing")
    function group:getUnits() return {lead, wing} end
    function confirm(unit, action, t)
        timer.getTime=function() return t end
        transfer({unit=unit,action=action})
    end
"""


@pytest.mark.parametrize("dropoff", [False, True])
def test_stalled_landing_waits_for_both_ctld_transfers(dropoff: bool) -> None:
    state = run_landing(CTLD, role=FlightType.AIR_ASSAULT, count=2, dropoff=dropoff)
    landing = state.task.params.tasks[1] if dropoff else state.task
    assert landing.id == "ControlledTask" and landing.params.task.id == "Land"
    flag = landing.params.stopCondition.userFlag
    assert landing.params.stopCondition.userFlagValue and flag
    action = "dropped_troops" if dropoff else "load_troops"
    state.confirm(state.lead, action, 144)
    state.confirm(state.wing, "load_troops" if dropoff else "dropped_troops", 145)
    assert state.monitor(None, 184) == 186 and state.released is None
    state.confirm(state.wing, action, 186)
    assert state.monitor(None, 215) == 217 and state.released is None
    assert state.monitor(None, 216) is None
    assert state.released == flag
    if dropoff:
        # The following waypoint action still owns the escort release.
        state.loadstring(state.task.params.tasks[2].params.action.params.command)()
        assert state.released != flag


def test_landing_release_ignores_departed_groups_and_remain_orders() -> None:
    state = run_landing(CTLD, role=FlightType.AIR_ASSAULT, count=2)
    for unit in (state.lead, state.wing):
        state.confirm(unit, "load_troops", 144)
    state.lead.airborne = True
    assert state.monitor(None, 180) is None and state.released is None
    staying = run_landing(CTLD, role=FlightType.AIR_ASSAULT, dropoff=True, remain=True)
    assert staying.task.params.tasks[1].id == "Land" and staying.monitor is None
    agent = run_landing(CTLD)
    assert agent.task.id == "Land" and agent.monitor is None
