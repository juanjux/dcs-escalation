"""Native avoidance task contracts; actual DCS manoeuvres need the probe missions."""

import unittest

import test_afac_marking
from test_contact_core import PLUGIN


class AfacNavigationTests(unittest.TestCase):
    def setUp(self):
        test_afac_marking.AfacMarkingTests.setUp(self)
        for name in ("afac-safety.lua", "afac-navigation.lua"):
            self.rt.execute((PLUGIN / name).read_text("utf-8"))
        self.rt.execute("""
        local meta=config.observers[1].afac
        meta.zone={radius=20000,points={{x=0,z=0}}}
        meta.navigation={speed=55,altitude=2000,altType='BARO',searchWaypoint=2,exitWaypoint=4,
          points={{x=-2000,z=0},{x=2000,z=0}}}
        meta.navigation.route={}
        for index=1,5 do
          meta.navigation.route[index]={x=index*1000,y=0,alt=2000,speed=100,
            type='Turning Point',action='Turning Point',alt_type='BARO',ETA_locked=true,
            task={id='ComboTask',params={tasks={}}}}
        end
        meta.navigation.route[5].type='Land';meta.navigation.route[5].action='Landing'
        meta.navigation.route[5].airdromeId=12
        meta.navigation.route[4].x=-40000;meta.navigation.route[5].x=-50000
        config.afacAvoidance={}
        config.airDefenseThreats={{name='gun',groupName='red',coalition=1,typeName='ZSU_57_2',
          radius=7000,ceiling=4000,known=false}}
        observer.point={x=-15000,y=2000,z=0}
        function observer:getDesc() return {Hmax=9000} end
        function blue:getUnits()return {observer}end
        gun=unit('gun',red,'ZSU_57_2',0,0)
        enemyReads=0
        function gun:getPoint()enemyReads=enemyReads+1;return self.point end
        assigned={};switches={};failSet=false
        function blue.controller:setTask(task)
          if failSet then error('set failed')end
          assigned[#assigned+1]=task
        end
        function blue.controller:pushTask()error('must replace the active native mission')end
        function blue.controller:popTask()error('must not pop the native task stack')end
        function blue.controller:setCommand(command)switches[#switches+1]=command end
        function known()assert(fog:observe('red',2,gun.point,'test intelligence'))end
        function beginNavigation()nav=RealisticCAS.newAFACNavigation(fog,config)end
        function tick()now=now+1;nav:tick()end
        function finalOrbit(task)
          for _,p in ipairs(task.params.route.points)do
            for _,action in ipairs(p.task.params.tasks)do
              if action.id=='ControlledTask' and action.params.task.id=='Orbit' then return action end
            end
          end
          error('orbit missing')
        end
        function orbit(task)return finalOrbit(task).params.task end
        function jump(task)
          for _,t in ipairs(task.params.route.points[1].task.params.tasks)do
            if t.params.action.id=='SwitchWaypoint' then return t.params.action.params.goToWaypointIndex end
          end
        end
        """)

    def test_area_first_lap_discovers_and_second_lap_can_mark(self):
        for orbit_enabled in (False, True):
            with self.subTest(orbit=orbit_enabled):
                self.setUp()
                self.rt.globals().orbitEnabled = orbit_enabled
                self.rt.execute("""
                config.airDefenseThreats={}
                config.afacMarking.orbitMarkedTarget=orbitEnabled
                observer.point.x=-2000
                begin(true);advance(25)
                assert(#afac_discoveries==1 and not red.hidden)
                assert(#made==0 and #smokes==0 and #assigned==0)
                observer.point.x=2000;advance(10)
                assert(#made==0 and #smokes==0 and #assigned==0)
                observer.point.x=-2000;advance(5)
                assert(#made==1 and #smokes==1 and #afac_marks==1)
                assert(#assigned==(orbitEnabled and 1 or 0))
                """)

    def test_mark_orbit_keeps_the_spot_and_resumes_search_on_completion(self):
        for ending, reason in (
            ("expiry", "mark complete"),
            ("destroyed", "target destroyed"),
        ):
            with self.subTest(ending=ending):
                self.setUp()
                self.rt.globals().ending = ending
                self.rt.globals().reason = reason
                self.rt.execute("""
                observer.point.x=0
                config.airDefenseThreats={}
                config.observers[1].afac.stationSeconds=1200
                config.afacMarking.orbitMarkedTarget=true
                config.afacMarking.markSeconds=600
                begin();advance(25)
                assert(#assigned==1 and orbit(assigned[1]).params.point.x==target.point.x)
                local entry=assigned[1].params.route.points[2]
                assert(entry.x>observer.point.x and entry.x<target.point.x)
                local state=marker.coordinator:get('observer')
                assert(state.state=='mark' and state.markEnds>600 and #made==1)
                local updates=made[1].updates
                target.point.x=5200;advance(10)
                assert(#assigned==1 and #made==1 and not made[1].dead)
                assert(made[1].point.x==5200 and made[1].updates>updates)
                if ending=='expiry' then
                  advance(state.markEnds-now-2)
                  assert(not made[1].dead)
                else
                  target.life=0
                end
                advance(4)
                assert(marker.coordinator:get('observer').reason==reason)
                assert(made[1].dead and #assigned==2)
                assert(jump(assigned[2])==config.observers[1].afac.navigation.searchWaypoint)
                """)

    def test_mark_orbit_leaves_native_route_in_place_when_unavailable(self):
        for scenario in ("disabled", "player", "obstructed"):
            with self.subTest(scenario=scenario):
                self.setUp()
                self.rt.globals().scenario = scenario
                self.rt.execute("""
                observer.point.x=0
                config.airDefenseThreats={}
                config.afacMarking.orbitMarkedTarget=scenario~='disabled'
                if scenario=='player' then
                  observer.player='Pilot';config.observers[1].allowPlayer=true
                elseif scenario=='obstructed' then
                  land.isVisible=function(a)return a.x==observer.point.x end
                end
                begin();advance(25)
                assert(marker.coordinator:get('observer').state=='mark')
                assert(#assigned==0 and #made==1 and not made[1].dead)
                """)

    def test_mark_orbit_yields_to_bingo_or_lost_observation(self):
        for scenario in ("bingo", "los"):
            with self.subTest(scenario=scenario):
                self.setUp()
                self.rt.globals().scenario = scenario
                self.rt.execute("""
                observer.point.x=0
                config.airDefenseThreats={}
                config.afacMarking.orbitMarkedTarget=true
                begin();advance(25)
                assert(#assigned==1 and #made==1 and not made[1].dead)
                if scenario=='bingo' then observer.fuel=.1
                else land.isVisible=function()return false end end
                advance(4)
                assert(made[1].dead and #assigned==2)
                local n=config.observers[1].afac.navigation
                assert(jump(assigned[2])==(scenario=='bingo' and n.exitWaypoint or n.searchWaypoint))
                """)

    def test_mark_orbit_ends_when_a_sam_threatens_its_path(self):
        for scenario in ("discovered", "moved"):
            with self.subTest(scenario=scenario):
                self.setUp()
                self.rt.globals().scenario = scenario
                self.rt.execute("""
                assert(fog:stop())
                local sam=group('sam-group',3)
                fog=start({'red','sam-group'})
                local gun=unit('sam',sam,'test-sam',scenario=='moved' and 15000 or 5000,0)
                gun.point.z=3000
                config.airDefenseThreats={{name='sam',groupName='sam-group',coalition=1,
                  typeName='test-sam',radius=1500,ceiling=4000,known=scenario=='moved'}}
                config.afacMarking.orbitMarkedTarget=true
                observer.point.x=0
                begin();advance(25)
                assert(#assigned==1 and #made==1 and not made[1].dead)
                local entry=assigned[1].params.route.points[2]
                assert(loadstring(entry.task.params.tasks[1].params.action.params.command))()
                if scenario=='discovered' then
                  assert(fog:observe('sam-group',2,gun.point,'test intelligence'))
                else
                  gun.point.x=5000
                end
                advance(1)
                assert(detector.afacNavigation:clear('blue',observer.point))
                assert(#assigned==2 and made[1].dead)
                local state=marker.coordinator:get('observer')
                assert(state.state=='search' and state.reason=='air-defence threat to marking orbit')
                advance(5)
                assert(#made==1)
                """)

    def test_hidden_threats_are_not_read_and_do_not_change_routes(self):
        self.rt.execute("""
        beginNavigation();tick()
        assert(enemyReads==0 and #assigned==0 and #switches==0)
        known();tick()
        assert(enemyReads==1 and #assigned==1)
        assert(assigned[1].id=='Mission' and assigned[1].params.airborne)
        assert(orbit(assigned[1]).params.altitude==4500)
        """)

    def test_sam_avoidance_message_uses_recipient_altitude_units(self):
        helper = PLUGIN.parent / "base" / "message_altitudes.lua"
        for mode, side, suffix in (
            ("native", 2, "14764 ft MSL."),
            ("native", 1, "4500 m MSL."),
            ("feet", 1, "14764 ft MSL."),
            ("meters", 2, "4500 m MSL."),
        ):
            with self.subTest(mode=mode, side=side):
                self.setUp()
                self.rt.execute(helper.read_text(encoding="utf-8"))
                self.rt.globals().altitudeMode = mode
                self.rt.globals().messageSide = side
                self.rt.globals().expectedSuffix = suffix
                self.rt.execute("""
                dcsRetribution={messageAltitudeUnits=altitudeMode}
                if messageSide==1 then
                  assert(fog:stop())
                  blue.side=1;red.side=2
                  config.observers[1].coalition=1
                  config.airDefenseThreats[1].coalition=2
                  fog=start({'red'})
                  assert(fog:observe('red',1,gun.point,'test intelligence'))
                else known() end
                beginNavigation();tick()
                assert(#assigned==1 and #messages>0)
                local msg=messages[#messages]
                assert(msg.side==messageSide)
                assert(msg.text:find(expectedSuffix,1,true),msg.text)
                """)

    def test_high_altitude_afac_does_not_abort_or_descend_for_known_sa18(self):
        from game.missiongenerator.afacthreats import envelope

        igla = envelope("SA-18 Igla manpad")
        self.assertIsNotNone(igla)
        self.rt.globals().iglaCeiling = igla["ceiling"]
        self.rt.execute("""
        local meta=config.observers[1].afac
        meta.navigation.altitude=6096
        observer.point.y=6096
        gun.point.y=2133.6;gun.typeName='SA-18 Igla manpad'
        local threat=config.airDefenseThreats[1]
        threat.typeName='SA-18 Igla manpad';threat.ceiling=iglaCeiling;threat.radius=5200
        config.afacAvoidance.clouds={base=5118}
        known();beginNavigation();tick()
        assert(#assigned==0 and not RealisticCAS.afacReturn.blue)
        for i=1,15 do tick()end
        assert(#assigned==0 and not RealisticCAS.afacAbort.blue)
        """)

    def test_below_cloud_patrol_preserves_coverage_and_recovery(self) -> None:
        for scenario in ("clear", "local", "broad", "terrain", "thin", "area", "new"):
            with self.subTest(scenario=scenario):
                self.setUp()
                self.rt.globals().scenario = scenario
                self.rt.execute("""
                local n=config.observers[1].afac.navigation
                n.altitude=6000
                observer.point={x=-12000,y=6000,z=0}
                if scenario~='area' then
                  n.searchPath={{x=-10000,z=4000},{x=10000,z=4000},
                    {x=10000,z=-4000},{x=-10000,z=-4000}}
                  n.exitWaypoint=8
                  for _=1,4 do table.insert(n.route,3,n.route[2])end
                end
                config.afacAvoidance.clouds={base=3000,top=4500,
                  visualTransmission=scenario=='thin' and .8 or .05}
                if scenario=='local' or scenario=='broad' then
                  local t=config.airDefenseThreats[1]
                  t.radius=scenario=='local' and 1500 or 25000
                  known()
                elseif scenario=='new' then
                  config.airDefenseThreats[1].radius=12000
                elseif scenario=='terrain' then
                  land.getHeight=function()return 2900 end
                end
                beginNavigation();tick()
                assert(not RealisticCAS.afacAbort.blue and not RealisticCAS.afacReturn.blue)
                if scenario=='broad' or scenario=='terrain' or scenario=='thin' then
                  assert(#assigned==0)
                  return
                end
                assert(#assigned==1 and RealisticCAS.afacStations.blue==0)
                local points=assigned[1].params.route.points
                local count=n.searchPath and #n.searchPath or #n.points
                for i=2,count+1 do
                  assert(points[i].alt==2850 and points[i].alt_type=='BARO')
                  if scenario=='local' then assert(math.abs(points[i].y)>4000)end
                end
                assert(points[#points].type=='Land' and points[#points].airdromeId==12)
                for i=2,count+1 do
                  local task=points[i].task.params.tasks[1]
                  assert(loadstring(task.params.action.params.command))()
                end
                local search=RealisticCAS.AFACSearch
                assert(not search.lapComplete('blue'))
                assert(loadstring(points[2].task.params.tasks[1].params.action.params.command))()
                assert(search.lapComplete('blue'))
                assert(switches[1].params.fromWaypointIndex==count+1)
                assert(switches[1].params.goToWaypointIndex==2)
                for _=1,6 do tick()end
                assert(#assigned==1)
                if scenario=='new' then
                  observer.point.x=-18000;observer.point.y=2850
                  known();tick()
                  assert(#assigned==2 and orbit(assigned[2]).params.altitude==6000)
                  assert(not RealisticCAS.afacReturn.blue)
                  return
                end
                observer.fuel=.1;tick()
                assert(RealisticCAS.afacReturn.blue=='BINGO fuel')
                assert(assigned[#assigned].params.route.points[#points].airdromeId==12)
                """)

    def test_cloud_avoidance_message_uses_requested_altitude_unit(self):
        helper = PLUGIN.parent / "base" / "message_altitudes.lua"
        self.rt.execute(helper.read_text(encoding="utf-8"))
        self.rt.execute("""
        dcsRetribution={messageAltitudeUnits='feet'}
        local n=config.observers[1].afac.navigation
        n.altitude=6000
        observer.point={x=-12000,y=6000,z=0}
        n.searchPath={{x=-10000,z=4000},{x=10000,z=4000},
          {x=10000,z=-4000},{x=-10000,z=-4000}}
        n.exitWaypoint=8
        for _=1,4 do table.insert(n.route,3,n.route[2])end
        config.afacAvoidance.clouds={base=3000,top=4500,visualTransmission=.05}
        beginNavigation();tick()
        assert(#assigned==1 and #messages>0)
        local msg=messages[#messages]
        assert(msg.side==2 and msg.text:find('9350 ft MSL.',1,true),msg.text)
        """)

    def test_missing_tracking_radar_does_not_block_with_a_live_search_radar(self):
        self.rt.execute("""
        search=unit('search',red,'CH_HQ22_SR',0,0)
        config.airDefenseThreats[1].known=true
        config.airDefenseThreats[1].radius=170000
        config.airDefenseThreats[1].ceiling=27000
        config.airDefenseThreats[1].needsRadar=true
        config.airDefenseThreats[1].radars={'tracking'}
        beginNavigation();tick()
        assert(#assigned==0 and nav:clear('blue',{x=0,y=2000,z=0}))
        tracking=unit('tracking',red,'CH_HQ22_STR',0,0)
        for i=1,15 do tick()end
        assert(not nav:clear('blue',{x=0,y=2000,z=0}))
        tracking.life=0
        assert(nav:clear('blue',{x=0,y=2000,z=0}))
        """)

    def test_empty_tracking_radar_list_does_not_block(self):
        self.rt.execute("""
        config.airDefenseThreats[1].known=true
        config.airDefenseThreats[1].needsRadar=true
        config.airDefenseThreats[1].radars={}
        beginNavigation();tick()
        assert(#assigned==0 and nav:clear('blue',{x=0,y=2000,z=0}))
        """)

    def test_friendly_nasams_never_blocks_departure_or_marking(self):
        self.rt.execute("""
        local friendly=group('friendly-nasams',40,2,0)
        local launcher=unit('nasams',friendly,'CH_NASAMS3_LN_AMRAAM_ER',-15000,0)
        config.airDefenseThreats[2]={name='nasams',groupName='friendly-nasams',coalition=2,
          typeName='CH_NASAMS3_LN_AMRAAM_ER',radius=50000,known=true,
          initialPoint={x=-15000,z=0}}
        beginNavigation();tick()
        assert(#assigned==0 and enemyReads==0)
        assert(nav:clear('blue',observer.point))
        nav:fire('friendly-nasams','nasams',launcher.point);tick()
        assert(#assigned==0 and not RealisticCAS.afacReturn.blue)
        """)

    def test_pre_station_route_detours_a_threat_before_reaching_the_zone(self):
        self.rt.execute("""
        local meta=config.observers[1].afac
        meta.zone={radius=10000,points={{x=50000,z=0}}}
        meta.navigation.points={{x=48000,z=0},{x=52000,z=0}}
        meta.navigation.route[2].x=48000;meta.navigation.route[3].x=52000
        observer.point.x=-50000;RealisticCAS.afacStations.blue=nil
        config.airDefenseThreats[1].ceiling=nil
        known();beginNavigation();tick()
        assert(#assigned==1 and not RealisticCAS.afacReturn.blue)
        local route=assigned[1].params.route.points
        assert(route[2].x<20000 and route[3].x>40000)
        assert(orbit(assigned[1]).params.point.x>40000)
        assert(not RealisticCAS.afacStations.blue)
        for i=1,7 do tick()end
        assert(#assigned==1 and not RealisticCAS.afacReturn.blue)
        """)

    def test_return_detours_a_known_threat_and_rechecks_after_waypoint_progress(self):
        self.rt.execute("""
        local n=config.observers[1].afac.navigation
        observer.point.x=-20000;n.route[4].x=25000
        beginNavigation();now=601;known();tick()
        local points=assigned[1].params.route.points
        assert(jump(assigned[1])<4 and points[4].x==25000)
        assert(points[5].airdromeId==12 and n.route[4].x==25000)
        observer.point.x=25000
        local actions=points[4].task.params.tasks
        assert(loadstring(actions[#actions].params.action.params.command))()
        tick();assert(#assigned==2)
        assert(RealisticCAS.afacNavigation.blue.exitWaypoint==4)
        """)

    def test_low_level_radio_return_does_not_hold_without_threats(self):
        self.rt.execute("""
        local n=config.observers[1].afac.navigation
        config.airDefenseThreats={};observer.point={x=0,y=500,z=0}
        n.route[4].x=20000;n.route[4].alt=60.95999804928006;n.route[4].alt_type='RADIO'
        beginNavigation();now=601;tick()
        assert(#assigned==1 and jump(assigned[1])==4)
        local route=assigned[1].params.route.points
        assert(route[4].alt_type=='RADIO' and route[4].alt==n.route[4].alt)
        assert(route[5].type=='Land' and route[5].airdromeId==12)
        for i=1,15 do tick()end
        assert(#assigned==1)
        for _,m in ipairs(messages)do assert(not m.text:find('holding',1,true))end
        """)

    def test_new_fire_knowledge_replans_an_already_returning_flight(self):
        self.rt.execute("""
        local n=config.observers[1].afac.navigation
        observer.point.x=-20000;n.route[4].x=25000
        beginNavigation();now=601;tick()
        assert(enemyReads==0 and #assigned==1 and jump(assigned[1])==4)
        assert(fog.service:fire(red:getID(),gun.point))
        nav:fire('red','gun',gun.point);tick()
        assert(#assigned==2 and jump(assigned[2])<4)
        assert(RealisticCAS.afacReturn.blue=='station complete')
        """)

    def test_emergency_escape_leaves_the_zone_without_restarting_every_tick(self):
        self.rt.execute("""
        config.observers[1].afac.zone.radius=2000
        observer.point.x=-1000
        function observer:getDesc()return {Hmax=9000,speedMax=140}end
        known();beginNavigation();tick()
        local points=assigned[1].params.route.points
        assert(points[2].x< -9000 and points[2].speed==140)
        assert(orbit(assigned[1]).params.speed==55)
        for i=1,8 do tick()end
        assert(#assigned==1 and not RealisticCAS.afacReturn.blue)
        """)

    def test_blocked_airfield_holds_then_resumes_when_the_threat_is_destroyed(self):
        self.rt.execute("""
        local n=config.observers[1].afac.navigation
        n.exitWaypoint=5;n.route[5].x=0;n.route[5].alt=0;n.route[5].speed=0
        observer.point.x=-20000
        beginNavigation();now=601;known();tick()
        assert(#assigned==1 and finalOrbit(assigned[1]))
        local options=assigned[1].params.route.points[1].task.params.tasks
        assert(options[2].params.action.params.name==6 and options[2].params.action.params.value==false)
        for i=1,7 do tick()end;assert(#assigned==1)
        gun.life=0;for i=1,6 do tick()end
        assert(#assigned==2 and jump(assigned[2])==5)
        options=assigned[2].params.route.points[1].task.params.tasks
        assert(options[2].params.action.params.value==true)
        """)

    def test_recovery_cleanup_retries_without_losing_ownership(self):
        self.rt.execute("""
        beginNavigation();now=601;tick()
        failSet=true;assert(not nav:stop())
        failSet=false;assert(nav:stop() and #assigned==2)
        assert(RealisticCAS.afacNavigation.blue.recoveryRevision==nil)
        """)

    def test_recovery_hold_condition_returns_a_boolean_to_dcs(self):
        self.rt.execute("""
        local n=config.observers[1].afac.navigation
        n.exitWaypoint=5;n.route[5].x=0;n.route[5].alt=0;n.route[5].speed=0
        observer.point.x=-20000
        beginNavigation();now=601;known();tick()
        local condition=finalOrbit(assigned[1]).params.stopCondition.condition
        local check=assert(loadstring(condition))
        assert(check()==false)
        RealisticCAS.afacNavigation.blue.recoveryRevision=
          RealisticCAS.afacNavigation.blue.recoveryRevision+1
        assert(check()==true)
        RealisticCAS.afacNavigation.blue=nil
        assert(check()==true)
        """)

    def test_fire_prioritises_a_nearby_afac_over_the_regular_work_cursor(self):
        self.rt.execute("""
        local original=config.observers[1]
        config.observers={}
        for i=1,8 do
          local name='distant-'..i
          local g=group(name,100+i,2,0)
          local u=unit(name,g,'FA-18C_hornet',500000+i*10000,2000)
          function u:getFuel()return 0.5 end
          function u:getDesc()return {Hmax=9000}end
          local afac={}
          for k,v in pairs(original.afac)do afac[k]=v end
          local n={}
          for k,v in pairs(afac.navigation)do n[k]=v end
          n.points={{x=500000+i*10000-2000,z=0},{x=500000+i*10000+2000,z=0}}
          afac.navigation=n;afac.groupName=name
          config.observers[#config.observers+1]={name=name,coalition=2,afac=afac}
        end
        config.observers[#config.observers+1]=original
        observer.point.x=-1000
        beginNavigation();tick();assert(#assigned==0 and enemyReads==0)
        assert(fog.service:fire(red:getID(),gun.point))
        nav:fire('red','gun',gun.point);tick()
        assert(#assigned==1 and RealisticCAS.afacNavigation.blue.active)
        """)

    def test_known_fixed_sam_fire_is_not_dependent_on_concealment_ownership(self):
        self.rt.execute("""
        config.airDefenseThreats[1].known=true
        observer.point.x=-1000
        function gun:getName()return 'gun'end
        beginNavigation();nav:fireEvent(gun);tick()
        assert(#assigned==1 and orbit(assigned[1]).params.point.x< -9000)
        assert(red.hidden)
        """)

    def test_fire_notification_does_not_query_an_unknown_unit_position(self):
        self.rt.execute("""
        function gun:getName()return 'gun'end
        beginNavigation();nav:fireEvent(gun);tick()
        assert(enemyReads==0 and #assigned==0)
        """)

    def test_rejected_recovery_does_not_invalidate_the_previous_route_revision(self):
        self.rt.execute("""
        config.observers[1].afac.navigation.route[4].x=25000
        observer.point.x=-20000
        beginNavigation();now=601;tick()
        local previous=RealisticCAS.afacNavigation.blue.recoveryRevision
        known();failSet=true;tick()
        assert(RealisticCAS.afacNavigation.blue.recoveryRevision==previous)
        failSet=false;tick()
        assert(#assigned==2 and RealisticCAS.afacNavigation.blue.recoveryRevision>previous)
        """)

    def test_turn_margins_use_actual_speed_instead_of_only_patrol_speed(self):
        self.rt.execute("""
        config.observers[1].afac.zone.radius=100000
        config.airDefenseThreats[1].ceiling=nil
        observer.point.x=-50000;observer.velocity={x=140,y=0,z=0}
        known();beginNavigation();tick()
        local p=orbit(assigned[1]).params.point
        assert(math.sqrt(p.x*p.x+p.y*p.y)>16000)
        """)

    def test_climb_uses_real_altitude_before_crossing_the_threat(self):
        self.rt.execute("""
        known();beginNavigation();tick()
        local first=orbit(assigned[1]).params
        assert(first.point.x< -8000 and first.altitude==4500)
        assert(nav:clear('blue',{x=0,y=2000,z=0})==false)
        assert(nav:clear('blue',{x=0,y=4500,z=0})==true)
        local points=assigned[1].params.route.points
        assert(points[1].alt==2000)
        for index=2,3 do assert(points[index].alt==4500)end
        assert(points[5].airdromeId==12)
        observer.point.y=4500;tick()
        assert(#assigned==2)
        assert(orbit(assigned[2]).params.point.x==0)
        """)

    def test_on_station_fixed_wing_climbs_from_safe_position_before_reentry(self):
        self.rt.execute("""
        -- The large turn footprint prevents a level safe orbit inside the
        -- station, although the current position is safe enough to climb.
        observer.point.x=-19500;observer.velocity={x=160,y=0,z=0}
        known();beginNavigation();tick()
        local first=orbit(assigned[1]).params
        assert(first.point.x==-19500 and first.altitude==5000)
        assert(not RealisticCAS.afacNavigation.blue.waiting)
        for index=1,20 do
          observer.point.y=2000+index*100
          known();tick()
          assert(#assigned==1, 'safe climb must not restart while ascending')
        end
        observer.point.y=4700
        for index=1,20 do known();tick()end
        assert(#assigned==2 and orbit(assigned[2]).params.point.x==0)
        """)

    def test_station_climb_waits_for_stable_altitude_above_sam_margin(self):
        self.rt.execute("""
        observer.point.x=-19500;observer.velocity={x=160,y=0,z=0}
        known();beginNavigation();tick()
        assert(#assigned==1)
        -- Reaching within 100 m of the old requested altitude is not enough:
        -- a descending aircraft can lose the entire SAM margin in seconds.
        observer.point.y=4410;observer.velocity.y=-6
        for i=1,6 do known();tick()end
        assert(#assigned==1, 'climb ended below the required safety margin')
        -- The required route can briefly test clear while a still-known
        -- threat moves. Do not leave an unstable climb on that single change.
        gun.point.x=50000
        for i=1,6 do known();tick()end
        assert(#assigned==1, 'a brief clear path must not end an unstable climb')
        gun.point.x=0
        -- Nor is a brief crossing sufficient while descending.
        observer.point.y=4650;observer.velocity.y=-15
        for i=1,6 do known();tick()end
        assert(#assigned==1, 'climb ended while descending through the margin')
        -- Require sustained safe height and allow the native orbit to climb
        -- above the minimum without repeatedly replacing the route.
        observer.point.y=4700;observer.velocity.y=0
        for i=1,20 do known();tick()end
        assert(#assigned==2, 'stable safe altitude must allow reentry')
        assert(orbit(assigned[2]).params.point.x==0)
        assert(orbit(assigned[2]).params.altitude==5000,
          'reentry must retain the commanded altitude reserve')
        -- If the aircraft subsequently descends inside the safety margin,
        -- it must not continue orbiting over the same threat.
        observer.point.x=0;observer.point.y=4400;observer.velocity.y=-10
        for i=1,6 do known();tick()end
        assert(#assigned>2, 'loss of the safety margin must trigger a new route')
        local exit=assigned[#assigned].params.route.points[2]
        assert(exit.x~=0 or exit.y~=0, tostring(exit.x)..','..tostring(exit.y)..','..tostring(exit.alt)..','..tostring(RealisticCAS.afacNavigation.blue.waiting))
        """)

    def test_station_climb_waits_for_every_airborne_member(self):
        self.rt.execute("""
        observer.point.x=-19500;observer.velocity={x=160,y=0,z=0}
        local wing=unit('wing',blue,'FA-18C_hornet',-19500,2000)
        function wing:getName()return 'wing'end
        function wing:getDesc()return {Hmax=9000}end
        function wing:getFuel()return .8 end
        wing.velocity={x=160,y=0,z=0}
        config.observers[2]={name='wing',coalition=2,afac=config.observers[1].afac}
        function blue:getUnits()return {observer,wing}end
        known();beginNavigation();tick()
        observer.point.y=4700;wing.point.y=4400
        for i=1,20 do known();tick()end
        assert(#assigned==1, 'a low wingman must keep the group climbing: '..#assigned)
        wing.point.y=4700
        for i=1,20 do known();tick()end
        assert(#assigned==2, 'reentry should start after both are stable')
        """)

    def test_station_replans_if_wingman_alone_loses_sam_clearance(self):
        self.rt.execute("""
        observer.point.x=-19500;observer.velocity={x=160,y=0,z=0}
        local wing=unit('wing',blue,'FA-18C_hornet',-19500,2000)
        function wing:getName()return 'wing'end
        function wing:getDesc()return {Hmax=9000}end
        function wing:getFuel()return .8 end
        wing.velocity={x=160,y=0,z=0}
        config.observers[2]={name='wing',coalition=2,afac=config.observers[1].afac}
        function blue:getUnits()return {observer,wing}end
        known();beginNavigation();tick()
        observer.point.y=4700;wing.point.y=4700
        for i=1,20 do known();tick()end
        assert(#assigned==2, 'both members must reach the station')
        observer.point.x=0;wing.point.x=0;wing.point.y=4600
        for i=1,6 do known();tick()end
        local count=#assigned
        wing.point.y=4400;wing.velocity.y=-10
        for i=1,6 do known();tick()end
        assert(#assigned>count, 'a low wingman must trigger group escape')
        local exit=assigned[#assigned].params.route.points[2]
        assert(exit.x~=0 or exit.y~=0, 'the escape must leave the threatened station')
        """)

    def test_no_common_escape_does_not_install_leader_only_plan(self):
        self.rt.execute("""
        observer.point.x=-19500;observer.velocity={x=160,y=0,z=0}
        local wing=unit('wing',blue,'FA-18C_hornet',-19500,2000)
        function wing:getName()return 'wing'end
        function wing:getDesc()return {Hmax=9000}end
        function wing:getFuel()return .8 end
        wing.velocity={x=160,y=0,z=0}
        config.observers[2]={name='wing',coalition=2,afac=config.observers[1].afac}
        function blue:getUnits()return {observer,wing}end
        known();beginNavigation();tick()
        observer.point.y=4700;wing.point.y=4700
        for i=1,20 do known();tick()end
        observer.point.x=0;wing.point.x=0;wing.point.y=4400
        RealisticCAS.AFACSafety.escape=function()return nil end
        local count=#assigned
        for i=1,10 do known();tick()end
        assert(#assigned==count, 'must not issue a route safe only for the leader')
        """)

    def test_station_climb_replans_if_threat_ceiling_increases(self):
        self.rt.execute("""
        observer.point.x=-19500;observer.velocity={x=160,y=0,z=0}
        known();beginNavigation();tick()
        assert(orbit(assigned[1]).params.altitude==5000)
        observer.point.y=4410;observer.velocity.y=-6
        config.airDefenseThreats[1].ceiling=6000
        for i=1,10 do known();tick()end
        assert(#assigned>1, 'a higher ceiling must force a new plan')
        assert(orbit(assigned[#assigned]).params.altitude==7000)
        """)

    def test_station_climb_releases_when_all_threats_are_destroyed(self):
        self.rt.execute("""
        observer.point.x=-19500;observer.velocity={x=160,y=0,z=0}
        known();beginNavigation();tick()
        observer.point.y=4410;observer.velocity.y=-6
        gun.life=0
        for i=1,10 do tick()end
        assert(#assigned==2, 'a destroyed SAM must not keep the group waiting')
        assert(jump(assigned[2])==config.observers[1].afac.navigation.searchWaypoint)
        """)

    def test_station_climb_still_returns_at_bingo(self):
        self.rt.execute("""
        observer.point.x=-19500;observer.velocity={x=160,y=0,z=0}
        known();beginNavigation();tick()
        observer.point.y=4410;observer.velocity.y=-6;observer.fuel=.1
        for i=1,10 do known();tick()end
        assert(RealisticCAS.afacReturn.blue=='BINGO fuel')
        assert(#assigned>1, 'fuel exhaustion must preempt the climb')
        """)

    def test_reserved_sam_margin_also_applies_to_marking_orbits(self):
        self.rt.execute("""
        local safety=RealisticCAS.AFACSafety
        local point={x=0,y=4400,z=0}
        local threats={{point={x=0,y=0,z=0},radius=7000,ceiling=4000}}
        local plan={point=point,altitude=5000,path={point}}
        assert(not safety.markOrbitThreatened(point,500,threats,plan,1))
        assert(safety.markOrbitThreatened(point,500,threats,plan,1,500))
        """)

    def test_on_station_aircraft_inside_threat_escapes_instead_of_climbing(self):
        self.rt.execute("""
        observer.point.x=-15000;observer.velocity={x=160,y=0,z=0}
        known();beginNavigation();tick()
        local route=assigned[1].params.route.points
        assert(route[2].x < observer.point.x and route[2].alt==observer.point.y)
        """)

    def test_on_station_climb_is_interrupted_when_threat_moves_closer(self):
        self.rt.execute("""
        observer.point.x=-19500;observer.velocity={x=160,y=0,z=0}
        known();beginNavigation();tick()
        assert(orbit(assigned[1]).params.altitude==5000)
        gun.point.x=-15000
        for index=1,6 do known();tick()end
        assert(#assigned>1)
        local route=assigned[#assigned].params.route.points
        assert(route[2].x < observer.point.x and route[2].alt==observer.point.y)
        """)

    def test_cloud_ceiling_and_unknown_native_aircraft_limit_force_standoff(self):
        for change in (
            "config.afacAvoidance.clouds={base=2500,top=4000}",
            "function observer:getDesc()return {}end",
            "config.airDefenseThreats[1].ceiling=nil",
        ):
            with self.subTest(change=change):
                self.setUp()
                self.rt.execute(
                    change
                    + ";known();beginNavigation();tick();assert(orbit(assigned[1]).params.altitude==2000)"
                )

    def test_blocked_zone_holds_after_emergency_escape_instead_of_aborting(self):
        self.rt.execute("""
        config.observers[1].afac.zone.radius=6000
        observer.point.x=1000
        config.afacAvoidance.clouds={base=2500,top=4000}
        known();beginNavigation();tick()
        assert(#assigned==1 and #switches==0 and orbit(assigned[1]))
        assert(not nav:clear('blue',observer.point))
        observer.point.x=-10000
        for i=1,6 do tick()end
        assert(not RealisticCAS.afacAbort.blue and not RealisticCAS.afacReturn.blue)
        assert(RealisticCAS.afacNavigation.blue.waiting)
        """)

    def test_destroyed_or_expired_threat_resumes_original_task(self):
        for change in ("gun.life=0", "now=20"):
            with self.subTest(change=change):
                self.setUp()
                self.rt.execute(
                    "known();beginNavigation();tick();"
                    + change
                    + ";tick();assert(#assigned==2 and jump(assigned[2])==2)"
                )

    def test_death_event_invalidates_sample_even_before_native_life_updates(self):
        self.rt.execute("""
        config.airDefenseThreats[1].known=true
        function gun:getName()return 'gun'end
        beginNavigation();tick();assert(#assigned==1)
        nav:lifeEvent(gun,true)
        assert(nav:clear('blue',{x=0,y=2000,z=0}))
        nav:fireEvent(gun);tick()
        assert(#assigned==2 and not RealisticCAS.afacNavigation.blue.active)
        nav:observe({name='gun',groupName='red',typeName='ZSU_57_2',side=1,point=gun.point})
        assert(nav:clear('blue',{x=0,y=2000,z=0}))
        nav:lifeEvent(gun,false);tick()
        assert(#assigned==3 and RealisticCAS.afacNavigation.blue.active)
        """)

    def test_destroying_one_launcher_does_not_remove_surviving_group_members(self):
        self.rt.execute("""
        config.airDefenseThreats[1].known=true
        function gun:getName()return 'gun'end
        unit('other-gun',red,'ZSU_57_2',0,0)
        config.airDefenseThreats[2]={name='other-gun',groupName='red',coalition=1,
          typeName='ZSU_57_2',known=true,radius=7000,ceiling=4000}
        beginNavigation();tick();nav:lifeEvent(gun,true);tick()
        assert(not nav:clear('blue',{x=0,y=2000,z=0}))
        assert(RealisticCAS.afacNavigation.blue.active)
        """)

    def test_dead_launcher_outside_refresh_budget_cannot_cause_irreversible_rtb(self):
        self.rt.execute("""
        local threat=config.airDefenseThreats[1]
        threat.known=true;threat.initialPoint={x=0,z=0}
        threat.radius=150000;threat.ceiling=30000
        config.airDefenseThreats={}
        for i=1,128 do
          config.airDefenseThreats[i]={name='distant-'..i,groupName='unavailable-'..i,
            coalition=1,typeName='ZSU_57_2',known=true,radius=100,
            initialPoint={x=500000,z=0}}
        end
        config.airDefenseThreats[129]=threat
        gun.life=0 -- No death event; the initial known point is still cached.
        beginNavigation();tick()
        assert(#assigned==0 and not RealisticCAS.afacReturn.blue)
        tick();assert(#assigned==0 and not RealisticCAS.afacAbort.blue)
        """)

    def test_stop_condition_preserves_station_deadline_and_bingo(self):
        for change in ("now=601", "observer.fuel=0.1"):
            with self.subTest(change=change):
                self.setUp()
                self.rt.execute(
                    """
                known();beginNavigation();tick()
                expression=finalOrbit(assigned[1]).params.stopCondition.condition
                assert(assert(loadstring(expression))()==false)
                """
                    + change
                    + """
                assert(assert(loadstring(expression))()==true)
                assert(RealisticCAS.afacNavigation.blue.finished)
                tick();assert(#assigned==2 and jump(assigned[2])==4)
                assert(RealisticCAS.afacReturn.blue and not RealisticCAS.afacAbort.blue)
                assert(RealisticCAS.afacNavigation.blue.exitWaypoint==4)
                tick();assert(#assigned==2)
                """
                )

    def test_cleanup_retries_restoring_the_original_search_route(self):
        self.rt.execute("""
        known();beginNavigation();tick();failSet=true
        assert(not nav:stop() and not RealisticCAS.afacNavigation.blue.active)
        failSet=false;assert(nav:stop() and #assigned==2 and jump(assigned[2])==2)
        """)

    def test_safe_climb_does_not_restart_when_the_aircraft_moves(self):
        self.rt.execute("""
        known();beginNavigation();tick()
        for index=1,8 do
          observer.point.x=-15000+index*300
          observer.point.z=index*20
          observer.point.y=2000+index*100
          tick()
          assert(#assigned==1)
        end
        observer.point.y=4500;known();tick()
        assert(#assigned==2 and orbit(assigned[2]).params.point.x==0)
        """)

    def test_new_threat_invalidates_a_retained_climb(self):
        self.rt.execute("""
        known();beginNavigation();tick()
        local p=orbit(assigned[1]).params.point
        gun.point.x=p.x;gun.point.z=p.y
        config.airDefenseThreats[1].ceiling=nil
        for index=1,5 do tick()end
        assert(#assigned>1 or RealisticCAS.afacAbort.blue)
        """)

    def test_native_waypoint_progress_is_revision_scoped(self):
        self.rt.execute("""
        known();beginNavigation();tick()
        local points=assigned[1].params.route.points
        local script=points[2].task.params.tasks[1].params.action.params.command
        assert(loadstring(script))()
        assert(RealisticCAS.afacNavigation.blue.nextPoint==2)
        observer.point.y=4500;tick()
        assert(RealisticCAS.afacNavigation.blue.nextPoint==1)
        assert(loadstring(script))()
        assert(RealisticCAS.afacNavigation.blue.nextPoint==1)
        """)

    def test_station_and_bingo_switch_exit_even_without_an_avoidance_task(self):
        for change in ("now=601", "observer.fuel=0.1"):
            with self.subTest(change=change):
                self.setUp()
                self.rt.execute(
                    "beginNavigation();tick();assert(#assigned==0);"
                    + change
                    + ";tick();assert(#assigned==1 and jump(assigned[1])==4);"
                    + "tick();assert(#assigned==1 and #switches==0)"
                )

    def test_departure_cleanup_retries_before_switching_the_original_route(self):
        self.rt.execute("""
        known();beginNavigation();tick();failSet=true;now=601;tick()
        assert(#assigned==1 and RealisticCAS.afacReturn.blue)
        assert(not RealisticCAS.afacNavigation.blue.exitWaypoint)
        failSet=false;tick()
        assert(#assigned==2 and jump(assigned[2])==4)
        tick();assert(#assigned==2)
        """)

    def test_exit_restores_unlimited_fuel_only_when_configured(self):
        self.rt.execute("""
        config.observers[1].afac.navigation.restoreUnlimitedFuel=true
        beginNavigation();now=601;tick()
        assert(#switches==1 and switches[1].id=='SetUnlimitedFuel' and switches[1].params.value)
        assert(#assigned==1 and jump(assigned[1])==4)
        tick();assert(#switches==1 and #assigned==1)
        """)

    def test_player_bingo_and_expiry_never_issue_exit_commands(self):
        self.rt.execute("""
        observer.player='Human';observer.fuel=0.1
        beginNavigation();now=601;tick()
        assert(#switches==0 and #assigned==0 and not RealisticCAS.afacReturn.blue)
        """)

    def test_returning_flight_stops_observing_and_removes_its_spots(self):
        self.rt.execute("""
        config.targets={};config.knownTargets={{name='gun',groupName='red'}}
        config.airDefenseThreats[1].known=true
        observer.point={x=-7000,y=4500,z=0}
        config.observers[1].afac.navigation.altitude=4500
        known();begin();advance(25)
        assert(#made>0 and not made[1].dead)
        RealisticCAS.afacStations.blue=now-600;advance(3)
        assert(RealisticCAS.afacReturn.blue=='station complete' and made[1].dead)
        assert(marker.coordinator:get('observer').state=='rtb')
        local count=#made;advance(15);assert(#made==count and #assigned==1)
        """)

    def test_player_flights_are_never_steered_by_the_script(self):
        self.rt.execute("""
        observer.player='Human';known();beginNavigation();tick()
        assert(#assigned==0 and #switches==0)
        """)

    def test_human_takeover_cancels_ownership_without_replacing_the_route(self):
        self.rt.execute("""
        known();beginNavigation();tick();assert(#assigned==1)
        observer.player='Human';tick()
        assert(#assigned==1 and not RealisticCAS.afacNavigation.blue.active)
        assert(nav:stop() and #assigned==1)
        """)

    def test_route_replacement_preserves_carrier_links_tasks_and_original_indices(self):
        self.rt.execute("""
        local original=config.observers[1].afac.navigation.route
        original[4].alt_type='RADIO'
        original[4].task.params.tasks={{number=1,id='WrappedAction',
          params={action={id='Script',params={command='recovery_flag=true'}}}}}
        original[5].airdromeId=nil;original[5].helipadId=44;original[5].linkUnit=99
        known();beginNavigation();tick()
        local points=assigned[1].params.route.points
        assert(points[4].alt_type=='RADIO' and points[5].helipadId==44 and points[5].linkUnit==99)
        assert(points[4].task.params.tasks[1].params.action.params.command=='recovery_flag=true')
        assert(original[2].alt==2000 and original[4].ETA_locked)
        now=601;tick();points=assigned[2].params.route.points
        assert(jump(assigned[2])==4 and #points==#original)
        assert(points[5].linkUnit==99 and points[5].helipadId==44 and points[5].type=='Land')
        for index=1,3 do
          for _,t in ipairs(points[index].task.params.tasks)do assert(t.id~='ControlledTask')end
        end
        assert(not points[4].ETA_locked and original[4].ETA_locked)
        """)

    def test_recovery_route_activation_script_compiles_without_touching_patrols(self):
        self.rt.execute("""
        beginNavigation();now=601;tick()
        local actions=assigned[1].params.route.points[1].task.params.tasks
        assert(loadstring(actions[1].params.action.params.command))()
        assert(actions[2].params.action.id=='SwitchWaypoint' and jump(assigned[1])==4)
        assert(not RealisticCAS.afacStations.blue or RealisticCAS.afacStations.blue==0)
        """)

    def test_native_landing_speed_zero_does_not_stop_the_airborne_return_prefix(self):
        self.rt.execute("""
        local n=config.observers[1].afac.navigation
        n.exitWaypoint=5;n.route[5].speed=0;n.route[5].alt=0
        beginNavigation();now=601;tick()
        local points=assigned[1].params.route.points
        assert(jump(assigned[1])==5 and points[5].speed==0 and points[5].airdromeId==12)
        for index=1,4 do assert(points[index].speed==100 and points[index].alt==observer.point.y)end
        """)

    def test_minimal_original_patrol_has_a_safe_direct_approach_and_keeps_its_exit(
        self,
    ):
        self.rt.execute("""
        local n=config.observers[1].afac.navigation
        n.searchWaypoint=1;n.exitWaypoint=3
        known();beginNavigation();tick()
        assert(#assigned==1 and #assigned[1].params.route.points==#n.route)
        assert(assigned[1].params.route.points[3].x==n.route[3].x)
        assert(orbit(assigned[1]).params.altitude==4500)
        """)

    def test_distant_direct_landing_retains_cruise_altitude_and_original_links(self):
        for carrier in (False, True):
            with self.subTest(carrier=carrier):
                self.setUp()
                self.rt.execute(
                    """
                local n=config.observers[1].afac.navigation
                n.exitWaypoint=5;n.route[5].speed=0;n.route[5].alt=0
                n.route[5].x=110000;n.route[5].y=25000
                """
                    + (
                        "n.route[5].airdromeId=nil;n.route[5].helipadId=44;n.route[5].linkUnit=99"
                        if carrier
                        else ""
                    )
                    + """
                local original=n.route[5]
                beginNavigation();now=601;tick()
                local points=assigned[1].params.route.points
                assert(#points==#n.route and jump(assigned[1])==4)
                assert(points[4].type=='Turning Point' and points[4].alt_type=='BARO')
                assert(points[4].alt==observer.point.y and points[4].speed==100)
                assert(math.abs(RealisticCAS.AFACSafety.distance(
                  {x=points[4].x,z=points[4].y},{x=original.x,z=original.y})-18000)<0.01)
                assert(points[5].type=='Land' and points[5].alt==0 and points[5].speed==0)
                assert(points[5].airdromeId==original.airdromeId and
                  points[5].helipadId==original.helipadId and points[5].linkUnit==original.linkUnit)
                assert(n.route[4].x==-40000 and original.ETA_locked)
                assert(RealisticCAS.afacNavigation.blue.exitWaypoint==5)
                tick();assert(#assigned==1)
                """
                )

    def test_minimal_route_uses_one_prefix_slot_for_distant_recovery(self):
        self.rt.execute("""
        local n=config.observers[1].afac.navigation
        n.exitWaypoint=3;n.route[3]=n.route[5];n.route[4]=nil;n.route[5]=nil
        n.route[3].x=110000;n.route[3].speed=0;n.route[3].alt=0
        beginNavigation();now=601;tick()
        local points=assigned[1].params.route.points
        assert(#points==3 and jump(assigned[1])==2)
        assert(points[2].alt==observer.point.y and points[3].airdromeId==12)
        """)

    def test_distant_search_resume_keeps_the_original_waypoint(self):
        self.rt.execute("""
        local n=config.observers[1].afac.navigation
        n.route[2].x=110000
        known();beginNavigation();tick();assert(#assigned==1)
        assert(nav:stop() and #assigned==2 and jump(assigned[2])==2)
        assert(assigned[2].params.route.points[2].x==110000)
        """)

    def test_shared_known_fixed_sam_does_not_require_fog_registration(self):
        self.rt.execute("""
        config.airDefenseThreats[1].known=true
        beginNavigation();tick()
        assert(red.hidden and enemyReads==1 and #assigned==1)
        """)

    def test_station_clock_does_not_restart_after_replanning(self):
        self.rt.execute("""
        RealisticCAS.afacStations.blue=0
        known();beginNavigation();tick()
        observer.point.y=4500;tick()
        assert(#assigned==2 and RealisticCAS.afacStations.blue==0)
        """)

    def test_unknown_ceiling_is_never_guessed_from_radius(self):
        self.rt.execute("""
        config.airDefenseThreats[1].ceiling=nil
        known();beginNavigation();tick()
        assert(not nav:clear('blue',{x=0,y=10000,z=0}))
        """)

    def test_known_sam_can_be_marked_without_discovery_or_fog_registration(self):
        self.rt.execute("""
        assert(fog:stop());fog=start({})
        config.targets={};config.knownTargets={{name='gun',groupName='red'}}
        config.airDefenseThreats[1].known=true
        observer.point={x=-7000,y=4500,z=0}
        config.observers[1].afac.navigation.altitude=4500
        begin();advance(25)
        assert(#made==1 and afac_marks[1].target=='gun' and not afac_discoveries)
        """)

    def test_known_danger_blocks_marking_and_warns_manual_flight(self):
        self.rt.execute("""
        observer.point={x=1000,y=2000,z=0};observer.player='Human'
        config.observers[1].allowPlayer=true
        known();begin();advance(25)
        assert(#made==0 and not afac_marks)
        local warned=false
        for _,m in ipairs(messages)do if m.text:find('not marking: known ZSU_57_2')then warned=true end end
        assert(warned and #assigned==0)
        """)

    def test_cloud_slab_blocks_marking_during_descent(self):
        self.rt.execute("""
        observer.player='Human';config.observers[1].allowPlayer=true
        config.targets={};config.knownTargets={{name='gun',groupName='red'}}
        config.airDefenseThreats[1].known=true
        observer.point={x=-7000,y=4500,z=0}
        config.afacAvoidance.clouds={base=2000,top=3000}
        known();begin();advance(25)
        assert(#made==0 and not afac_marks)
        observer.point.y=1500;observer.point.x=-9000;advance(10)
        assert(not RealisticCAS.afacAbort.blue and #made==1 and afac_marks[1].laser)
        """)
