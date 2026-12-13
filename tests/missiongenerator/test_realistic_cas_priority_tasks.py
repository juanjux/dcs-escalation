"""Native CAS priority permits follow shared contacts and route ownership."""

from pathlib import Path
from typing import Any

import pytest


@pytest.fixture
def lua() -> Any:
    vm = pytest.importorskip("lupa.lua51").LuaRuntime(unpack_returned_tuples=True)
    vm.execute("""
        RealisticCAS={Sensors={finite=function(v) return type(v)=='number' and v==v and math.abs(v)<math.huge end}}
        now=0; timer={getTime=function() return now end}; logs={}
        env={info=function(s) logs[#logs+1]=s end}
        Group={Category={GROUND=2},getByName=function(n) return groups[n] end}
        Unit={getByName=function(n) return units[n] end}
        units,groups,pushed={},{},{}
        visible=true; failPush=false; throwPush=false
        function ground(name,id,kind,side,x)
          local g={getName=function()return 'g'..name end,getCategory=function()return 2 end,getID=function()return id+100 end}
          groups['g'..name]=g
          local u={getName=function()return name end,getTypeName=function()return kind end,
            getID=function()return tostring(id)end,getCoalition=function()return side end,
            getPoint=function()return {x=x or 100,y=0,z=0}end,getLife=function()return 100 end,
            isExist=function()return true end,getGroup=function()return g end,
            hasAttribute=function(_,attribute)
              return kind=='manpads' and (attribute=='MANPADS' or attribute=='SAM') or kind=='sam' and attribute=='SAM'
            end}
          units[name]=u;return u
        end
        meta={name='lead',typeName='A10',category='air',role='CAS',coalition=2,
          priority={groupName='CAS',startIndex=2,endIndex=5,endTime=100,bingo=0.25,
            zones={{x=0,z=0,radius=1000}}}}
        jet={getName=function()return 'lead'end,getTypeName=function()return 'A10'end,
          getCoalition=function()return 2 end,getFuel=function()return fuel end,
          getPlayerName=function()return player end,isActive=function()return true end,
          inAir=function()return airborne end,isExist=function()return true end,
          getLife=function()return 50 end,getPoint=function()return{x=0,y=5000,z=0}end}
        units.lead=jet;fuel=0.8;airborne=true;player=nil
        groups.CAS={isExist=function()return true end,getID=function()return 55 end,
          getUnits=function()return {jet}end,getController=function()return {
            pushTask=function(_,task)
              pushed[#pushed+1]=task
              if throwPush then error('partial push failure') end
              if failPush then return false end
            end}end}
        fog={active=true,service={isRevealed=function()return visible end}}
    """)
    vm.execute(Path("resources/plugins/realisticcas/priority.lua").read_text())
    vm.execute("""
        function create() return RealisticCAS.newCASPriority(fog,{observers={meta},debug=true}) end
        api=create()
        function share(name,id,kind,side,x)
          local u=ground(name,id,kind,side or 1,x)
          return api:accepted(meta,{unitId=tostring(id),name=name,groupName='g'..name,side=side or 1},u)
        end
        function run() api:tick() end
        function stopTask(i)
          return assert(loadstring(pushed[i].params.stopCondition.condition))()
        end
        function start() RealisticCAS.priorityReached('CAS',2) end
    """)
    return vm


def test_shared_contacts_activate_at_ingress_with_native_priorities(lua: Any) -> None:
    lua.execute(
        "share('tank',1,'other');share('igla',2,'manpads');share('tunguska',3,'sam');run()"
    )
    assert lua.eval("#pushed") == 0
    lua.execute("start();run()")
    assert lua.eval("#pushed") == 1
    assert lua.eval("pushed[1].id") == "ControlledTask"
    lua.execute("""
        local tasks=pushed[1].params.task.params.tasks
        assert(#tasks==3 and tasks[1].params.priority==2 and tasks[2].params.priority==1 and tasks[3].params.priority==0)
        for _,task in ipairs(tasks) do assert(task.id=='EngageUnit' and task.params.visible==false and type(task.params.unitId)=='number') end
        assert(not stopTask(1))
        for i=1,20 do share('tunguska',3,'sam');run() end
        assert(#pushed==1,'repeated observations churned native tasks')
    """)


def test_higher_contact_replaces_block_only_after_native_retirement(lua: Any) -> None:
    lua.execute("start();share('tank',1,'other');run();share('sam',2,'sam');run()")
    assert lua.eval("#pushed") == 1
    lua.execute("assert(stopTask(1));run()")
    assert lua.eval("#pushed") == 2
    assert lua.eval("stopTask(1)") is True
    assert lua.eval("stopTask(2)") is False


def test_fog_expiry_and_target_identity_revoke_permits(lua: Any) -> None:
    lua.execute("start();share('tank',1,'other');run();visible=false")
    assert lua.eval("stopTask(1)") is True
    lua.execute("run();assert(#pushed==1);visible=true;run()")
    assert lua.eval("#pushed") == 2
    lua.execute("ground('tank',9,'other',1)")
    assert lua.eval("stopTask(2)") is True
    lua.execute("run()")
    assert lua.eval("#pushed") == 2


@pytest.mark.parametrize("condition", ["player='human'", "airborne=false", "fuel=0.2"])
def test_native_flight_ownership_and_bingo_stop_priority(
    lua: Any, condition: str
) -> None:
    lua.execute("start();share('tank',1,'other');run();" + condition)
    assert lua.eval("stopTask(1)") is True
    lua.execute("run()")
    assert lua.eval("#pushed") == 1


def test_imac_pause_order_reset_and_resume_do_not_resend_contacts(lua: Any) -> None:
    lua.execute("""
        start();share('tank',1,'other');run()
        EscalationIMAC={instance={active=true,paused={},states={CAS={index=2,meta={recoveryIndex=5}}}}}
        local s=EscalationIMAC.instance.states.CAS
        s.order={kind='samAvoid'}
        RealisticCAS.nativeRootReset('CAS');run()
        assert(#pushed==1 and stopTask(1))
        s.order=nil;s.paused=true;run();assert(#pushed==1)
        s.paused=false;run();assert(#pushed==2 and not stopTask(2))
        s.finished=true;assert(stopTask(2));run();assert(#pushed==2)
    """)


def test_imac_overlay_can_delay_native_retirement_until_after_release(lua: Any) -> None:
    lua.execute("""
        start();share('tank',1,'other');run()
        EscalationIMAC={instance={active=true,paused={},states={CAS={index=2,meta={recoveryIndex=5}}}}}
        local s=EscalationIMAC.instance.states.CAS
        s.order={kind='hold'}
        for i=1,20 do now=i;run() end
        assert(#pushed==1 and not api:diagnostics('CAS').active)
        -- DCS can suspend the lower task's condition while Orbit owns the stack.
        s.order=nil
        for i=21,40 do now=i;run() end
        assert(#pushed==1,'resumed before the revoked native task acknowledged retirement')
        assert(stopTask(1));run()
        assert(#pushed==2 and not stopTask(2))
    """)


def test_route_and_time_limits_and_explicit_returning_are_terminal(lua: Any) -> None:
    lua.execute(
        "start();share('tank',1,'other');run();RealisticCAS.priorityReached('CAS',5)"
    )
    assert lua.eval("stopTask(1)") is True
    lua.execute("run();assert(#pushed==1)")
    lua.execute(
        "meta.priority.endTime=1;api=create();start();share('tank',1,'other');run();now=1"
    )
    assert lua.eval("stopTask(2)") is True
    lua.execute(
        "now=0;api=create();start();share('tank',1,'other');run();RealisticCAS.priorityReturning('CAS')"
    )
    assert lua.eval("stopTask(3)") is True
    lua.execute("run();assert(#pushed==3)")


def test_hidden_outside_zone_and_friendly_contacts_never_get_permits(lua: Any) -> None:
    lua.execute(
        "start();share('tank',1,'other');visible=false;run();assert(#pushed==0)"
    )
    lua.execute("visible=true;ground('tank',1,'other',1,2000);run();assert(#pushed==0)")
    lua.execute("ground('tank',1,'other',2);run();assert(#pushed==0)")


@pytest.mark.parametrize("failure", ["failPush", "throwPush"])
def test_partial_failed_publication_revokes_token_and_safely_retries(
    lua: Any, failure: str
) -> None:
    lua.execute(f"start();share('tank',1,'other');{failure}=true;run()")
    assert lua.eval("stopTask(1)") is True
    lua.execute(f"{failure}=false;now=2;run()")
    assert lua.eval("#pushed") == 2
    assert lua.eval("stopTask(1)") is True
    assert lua.eval("stopTask(2)") is False


def test_old_owner_cannot_reactivate_after_mission_restart(lua: Any) -> None:
    lua.execute(
        "start();share('tank',1,'other');run();api:stop();api=create();start();share('tank',1,'other');run()"
    )
    assert lua.eval("stopTask(1)") is True
    assert lua.eval("stopTask(2)") is False


def test_any_human_group_member_blocks_group_orders(lua: Any) -> None:
    lua.execute("""
        start();share('tank',1,'other')
        groups.CAS.getUnits=function() return {jet,{isExist=function()return true end,
          getLife=function()return 100 end,getName=function()return 'client'end,
          getFuel=function()return 0.8 end}} end
        run();assert(#pushed==0)
    """)


def test_native_stop_condition_fails_closed_when_target_object_throws(lua: Any) -> None:
    lua.execute(
        "start();share('tank',1,'other');run();units.tank.getID=function()error('stale object')end"
    )
    assert lua.eval("stopTask(1)") is True
    lua.execute("run();assert(#pushed==1)")


def test_receiver_point_failure_does_not_leave_a_live_permit(lua: Any) -> None:
    lua.execute("""
        meta.priority.zones={{maxDistance=10000}}
        start();share('tank',1,'other');run()
        jet.getPoint=function()error('position unavailable')end
    """)
    assert lua.eval("stopTask(1)") is True


def test_one_native_group_failure_does_not_starve_another(lua: Any) -> None:
    lua.execute("""
        local second={name='lead2',typeName='A10',category='air',role='CAS',coalition=2,
          priority={groupName='CAS2',startIndex=1,endIndex=5,bingo=0.25,zones={{x=0,z=0,radius=1000}}}}
        local wing={}
        for key,value in pairs(jet)do wing[key]=value end
        wing.getName=function()return 'lead2'end
        groups.CAS2={isExist=function()return true end,getID=function()return 56 end,
          getUnits=function()return {wing}end,getController=groups.CAS.getController}
        api=RealisticCAS.newCASPriority(fog,{observers={meta,second},debug=true})
        start();share('bad',1,'other')
        local u=ground('good',2,'sam',1)
        assert(api:accepted(second,{unitId='2',name='good',groupName='ggood',side=1},u))
        units.bad.getID=function()error('stale native unit')end
        run()
        assert(#pushed==1 and pushed[1].params.task.params.tasks[1].params.unitId==2)
    """)
