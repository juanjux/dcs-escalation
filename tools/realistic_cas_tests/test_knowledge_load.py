"""Burst-load and coalition fairness checks for the Realistic CAS knowledge relay.

These are deterministic scheduler tests, not predictions of DCS sensor or CPU use.
"""

import unittest
from pathlib import Path

from lupa.lua51 import LuaRuntime

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "resources/plugins/realisticcas/knowledge.lua").read_text(
    encoding="utf-8"
)


class KnowledgeLoadTests(unittest.TestCase):
    def run_lua(self, scenario):
        lua = LuaRuntime()
        lua.execute("RealisticCAS = {}")
        lua.execute(SOURCE)
        lua.execute(scenario)

    def test_burst_34_targets_reaches_both_cas_within_freshness(self):
        self.run_lua("""
        local now, deliveries = 0, {}
        local recipients = {
          {name='blue1', category='air', role='CAS', coalition=2},
          {name='blue2', category='air', role='CAS', coalition=2},
        }
        local relay = RealisticCAS.newKnowledgeRelay({observers=recipients,
          clock=function() return now end, budget=64, freshSeconds=2,
          send=function(dst,target)
            assert(dst.coalition==target.receiverSide)
            deliveries[target.name..':'..dst.name]=true
            return true
          end})
        for i=1,34 do
          assert(relay:observe({name='t'..i,groupName='g'..i,unitId=i,side=1,
            position={x=i,y=0,z=0}},2))
        end
        for t=0,3 do
          now=t
          local before=relay:diagnostics().processed
          relay:tick()
          assert(relay:diagnostics().processed-before<=64)
        end
        local n=0
        for _ in pairs(deliveries) do n=n+1 end
        assert(n==68,'delivered '..n..'/68; some fresh observations starved')
        """)

    def test_inactive_receivers_do_not_starve_active_receiver(self):
        self.run_lua("""
        local now, deliveries, checks = 0, 0, 0
        local recipients = {}
        for i=1,200 do
          recipients[i]={name='blue'..i,category='air',role='CAS',coalition=2}
        end
        local relay=RealisticCAS.newKnowledgeRelay({observers=recipients,
          clock=function() return now end, budget=64, freshSeconds=2,
          eligible=function(dst) checks=checks+1;return dst.name=='blue200' end,
          send=function(dst)
            assert(dst.name=='blue200');deliveries=deliveries+1;return true
          end})
        relay:tick();assert(checks==0,'idle relay scanned recipients')
        assert(relay:observe({name='red',groupName='g',unitId=1,side=1,
          position={x=0,y=0,z=0}},2))
        relay:tick()
        assert(deliveries==1,'inactive receivers starved the active aircraft')
        assert(checks==200,'availability was not checked once per receiver')
        """)

    def test_receiver_activating_while_contact_fresh_receives_it(self):
        self.run_lua("""
        local now, active, delivered = 0, false, {}
        local relay=RealisticCAS.newKnowledgeRelay({
          observers={{name='one',category='air',role='CAS',coalition=2},
            {name='two',category='air',role='CAS',coalition=2}},
          clock=function()return now end, freshSeconds=2,
          eligible=function(dst)return dst.name=='one' or active end,
          send=function(dst)
            delivered[dst.name]=(delivered[dst.name] or 0)+1;return true
          end})
        assert(relay:observe({name='red',groupName='g',unitId=1,side=1,
          position={x=0,y=0,z=0}},2))
        relay:tick();assert(delivered.one==1 and not delivered.two)
        now=1;active=true;relay:tick()
        assert(delivered.one==1 and delivered.two==1,
          'newly active aircraft missed a fresh observation or received a duplicate')
        """)

    def test_large_burst_is_fair_across_coalitions_and_recipient_order(self):
        self.run_lua("""
        local now, deliveries = 0, {}
        local recipients = {}
        -- Put opposing coalition first to catch starvation from wasted scans.
        for i=1,24 do recipients[#recipients+1]={name='red'..i,
          category='air',role='CAS',coalition=1} end
        for i=1,24 do recipients[#recipients+1]={name='blue'..i,
          category='air',role='CAS',coalition=2} end
        local relay=RealisticCAS.newKnowledgeRelay({observers=recipients,
          clock=function()return now end,budget=16,freshSeconds=2,
          send=function(dst,target)
            assert(dst.coalition==target.receiverSide)
            deliveries[target.name..':'..dst.name]=true
            return true
          end})
        assert(relay:observe({name='redtarget',groupName='redground',unitId=1,
          side=1,position={x=0,y=0,z=0}},2))
        assert(relay:observe({name='bluetarget',groupName='blueground',unitId=2,
          side=2,position={x=0,y=0,z=0}},1))
        for t=0,3 do now=t;relay:tick() end
        local blue,red=0,0
        for name in pairs(deliveries) do
          if name:find('redtarget:blue',1,true) then blue=blue+1 end
          if name:find('bluetarget:red',1,true) then red=red+1 end
        end
        assert(blue==24 and red==24,
          'coalition deliveries blue='..blue..'/24 red='..red..'/24')
        """)

    def test_sustained_large_burst_does_not_consistently_starve_end_of_queue(self):
        self.run_lua("""
        local now, deliveries=0,{}
        local recipients={}
        for i=1,4 do recipients[i]={name='blue'..i,category='air',
          role='CAS',coalition=2} end
        local relay=RealisticCAS.newKnowledgeRelay({observers=recipients,
          clock=function()return now end,budget=64,freshSeconds=2,
          send=function(dst,target)
            assert(dst.coalition==target.receiverSide)
            deliveries[target.name..':'..dst.name]=true
            return true
          end})
        -- Four rounds with realistic repeated independent observations. A lack
        -- of capacity may drop one round, but not the same targets forever.
        for round=1,4 do
          now=(round-1)*4
          for i=1,128 do
            assert(relay:observe({name='t'..i,groupName='g'..i,unitId=i,side=1,
              position={x=i,y=0,z=0}},2))
          end
          for t=0,3 do now=(round-1)*4+t;relay:tick() end
        end
        local n=0
        for _ in pairs(deliveries) do n=n+1 end
        assert(n==512,'cumulative unique deliveries '..n..'/512')
        """)

    def test_stale_observation_never_reaches_a_late_aircraft(self):
        self.run_lua("""
        local now,active,sends=0,false,0
        local relay=RealisticCAS.newKnowledgeRelay({
          observers={{name='blue',category='air',role='CAS',coalition=2}},
          clock=function()return now end,budget=16,freshSeconds=2,
          send=function() if active then sends=sends+1;return true end return false end})
        assert(relay:observe({name='red',groupName='g',unitId=1,side=1,
          position={x=0,y=0,z=0}},2))
        for t=0,5 do now=t;if t==4 then active=true end;relay:tick() end
        assert(sends==0,'stale target sent after receiver activation')
        assert(relay:observe({name='red',groupName='g',unitId=1,side=1,
          position={x=0,y=0,z=0}},2))
        relay:tick();assert(sends==1,'fresh observation not sent to active receiver')
        """)

    def test_failure_is_isolated_and_retried_without_duplicate_delivery(self):
        self.run_lua("""
        local now,tries,delivered=0,0,{}
        local relay=RealisticCAS.newKnowledgeRelay({
          observers={{name='one',category='air',role='CAS',coalition=2},
            {name='two',category='air',role='CAS',coalition=2}},
          clock=function()return now end,budget=16,freshSeconds=3,
          send=function(dst)
            if dst.name=='one' then
              tries=tries+1
              if tries==1 then error('temporary DCS error') end
            end
            delivered[dst.name]=(delivered[dst.name] or 0)+1
            return true
          end})
        assert(relay:observe({name='red',groupName='g',unitId=1,side=1,
          position={x=0,y=0,z=0}},2))
        relay:tick()
        assert(delivered.two==1 and not delivered.one)
        assert(relay:diagnostics().errors==1)
        now=2;relay:tick()
        assert(delivered.one==1 and delivered.two==1,
          'retry failed or resent already delivered contact')
        """)

    def test_replaced_unit_with_same_name_is_a_new_contact(self):
        self.run_lua("""
        local now,ids=0,{}
        local relay=RealisticCAS.newKnowledgeRelay({
          observers={{name='blue',category='air',role='CAS',coalition=2}},
          clock=function()return now end,budget=16,freshSeconds=2,
          repeatSeconds=60,send=function(_,target)ids[#ids+1]=target.unitId;return true end})
        local target={name='red',groupName='g',unitId=1,side=1,
          position={x=0,y=0,z=0}}
        assert(relay:observe(target,2));relay:tick()
        now=1;target.unitId=2;assert(relay:observe(target,2));relay:tick()
        assert(#ids==2 and ids[1]==1 and ids[2]==2,
          'replacement incorrectly suppressed by previous delivery')
        """)


if __name__ == "__main__":
    unittest.main()
