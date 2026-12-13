-- Bounded delivery of fresh observed ground units to eligible AI aircraft.
assert(RealisticCAS, 'load core.lua first')
do
  local function finite(v) return type(v)=='number' and v==v and math.abs(v)<math.huge end
  function RealisticCAS.newKnowledgeRelay(o)
    assert(type(o)=='table' and type(o.observers)=='table' and type(o.clock)=='function' and type(o.send)=='function')
    local budget=o.budget or 64
    local maxRecords=o.maxRecords or 128
    local fresh=o.freshSeconds or 2
    local repeatAfter=o.repeatSeconds or 60
    assert(finite(budget) and budget>=1 and budget==math.floor(budget))
    assert(finite(maxRecords) and maxRecords>=1 and maxRecords==math.floor(maxRecords))
    assert(finite(fresh) and fresh>0 and finite(repeatAfter) and repeatAfter>0)
    assert(o.eligible==nil or type(o.eligible)=='function')
    local recipients={[1]={},[2]={}}
    local recipientCount=0
    for _,v in ipairs(o.observers) do
      if v.category=='air' and (v.role=='CAS' or v.role=='Armed Recon') and
        (v.coalition==1 or v.coalition==2) and type(v.name)=='string' and v.name~='' then
        local sameSide=recipients[v.coalition]
        sameSide[#sameSide+1]=v;recipientCount=recipientCount+1
      end
    end
    local entries,queue={},{}
    local available,revision={[1]={},[2]={}},{[1]=0,[2]=0}
    local count,enabled=0,true
    local stats={processed=0,sent=0,errors=0,evicted=0}
    local api={}
    function api:observe(t,side)
      if not enabled or recipientCount==0 or type(t)~='table' or
        type(t.name)~='string' or t.name=='' or type(t.groupName)~='string' or
        (side~=1 and side~=2) or (t.side~=1 and t.side~=2) or t.side==side or
        type(t.position)~='table' or not finite(t.position.x) or not finite(t.position.y) or
        not finite(t.position.z) then return false end
      local now=o.clock()
      local key=side..':'..t.name
      local r=entries[key]
      if r and r.unitId~=t.unitId then
        entries[key]=nil;count=count-1
        for i=#queue,1,-1 do if queue[i]==r then table.remove(queue,i) end end
        r.queued=false;r=nil
      end
      if not r then
        if count>=maxRecords then
          local oldest
          for _,candidate in pairs(entries) do
            if not oldest or candidate.time<oldest.time then oldest=candidate end
          end
          if oldest then
            entries[oldest.key]=nil;count=count-1;stats.evicted=stats.evicted+1
            for i=#queue,1,-1 do if queue[i]==oldest then table.remove(queue,i) end end
            oldest.queued=false
          end
        end
        r={key=key,unitId=t.unitId,sent={}};entries[key]=r;count=count+1
      end
      r.name=t.name;r.groupName=t.groupName;r.side=t.side;r.receiverSide=side
      r.position={x=t.position.x,y=t.position.y,z=t.position.z};r.time=now
      if not r.queued then
        local needed=false
        for _,dst in ipairs(recipients[side]) do
          if not r.sent[dst.name] or now-r.sent[dst.name]>=repeatAfter then needed=true;break end
        end
        if needed then r.queued=true;r.cursor=1;r.due=now;queue[#queue+1]=r end
      end
      return true
    end
    local function inZone(receiver,p)
      local zs=receiver.engagementZones
      if type(zs)~='table' or #zs==0 then return true end
      for _,z in ipairs(zs) do
        if finite(z.x) and finite(z.z) and finite(z.radius) and z.radius>=0 then
          local x,pz=p.x-z.x,p.z-z.z
          if x*x+pz*pz<=z.radius*z.radius then return true end
        elseif finite(z.maxDistance) and z.maxDistance>=0 then
          -- The native EngageTargets max distance is checked against the live receiver.
          return true
        end
      end
      return false
    end
    function api:tick()
      if not enabled then return 0 end
      local now=o.clock()
      -- Check receiver availability once per tick, instead of repeating DCS
      -- lookups for every contact. Revalidate each receiver at delivery time.
      local needed={}
      for _,r in ipairs(queue) do needed[r.receiverSide]=true end
      for side=1,2 do
        if needed[side] then
          local current={}
          for _,dst in ipairs(recipients[side]) do
            local ok,yes=true,true
            if o.eligible then ok,yes=pcall(o.eligible,dst) end
            if ok and yes==true then current[#current+1]=dst end
          end
          local prior=available[side]
          local changed=#prior~=#current
          if not changed then
            for i=1,#current do if current[i]~=prior[i] then changed=true;break end end
          end
          if changed then revision[side]=revision[side]+1 end
          available[side]=current
        end
      end
      local work,rotations=0,0
      while work<budget and #queue>0 and rotations<#queue do
        local r=queue[1]
        if r.revision~=revision[r.receiverSide] then
          r.cursor=1;r.revision=revision[r.receiverSide];r.retry=false;r.due=now
        end
        if entries[r.key]~=r or now-r.time>fresh then
          table.remove(queue,1);r.queued=false;rotations=0;work=work+1;stats.processed=stats.processed+1
        elseif #available[r.receiverSide]==0 then
          table.remove(queue,1);queue[#queue+1]=r;rotations=rotations+1
        elseif now<r.due then
          table.remove(queue,1);queue[#queue+1]=r;rotations=rotations+1
        else
          rotations=0
          local sideRecipients=available[r.receiverSide]
          local dst=sideRecipients[r.cursor]
          r.cursor=r.cursor+1;work=work+1;stats.processed=stats.processed+1
          if dst and inZone(dst,r.position) and
            (not r.sent[dst.name] or now-r.sent[dst.name]>=repeatAfter) then
            local ok,result=pcall(o.send,dst,r)
            if ok and result==true then r.sent[dst.name]=now;stats.sent=stats.sent+1
            else r.retry=true;if not ok then stats.errors=stats.errors+1 end end
          end
          if r.cursor>#sideRecipients then
            table.remove(queue,1)
            -- A receiver may activate while this observation is still fresh.
            if #sideRecipients<#recipients[r.receiverSide] then r.retry=true end
            if r.retry then r.retry=false;r.cursor=1;r.due=now+2;queue[#queue+1]=r
            else r.queued=false end
          end
        end
      end
      return work
    end
    function api:stop() enabled=false;entries={};queue={};count=0 end
    function api:diagnostics() return {processed=stats.processed,sent=stats.sent,errors=stats.errors,evicted=stats.evicted,records=count,queued=#queue} end
    return api
  end
end
