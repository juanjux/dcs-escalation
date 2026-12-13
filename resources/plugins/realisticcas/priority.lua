-- Priority permits contain only contacts successfully delivered by Realistic CAS.
assert(RealisticCAS and RealisticCAS.Sensors, 'load sensors.lua first')

do
  local finite=RealisticCAS.Sensors.finite
  local function alive(name)
    local u=Unit.getByName(name)
    return u and u:isExist() and u:getLife()>0 and u or nil
  end
  local function inZone(meta,receiver,point)
    for _,zone in ipairs(meta.priority.zones or {}) do
      if finite(zone.x) and finite(zone.z) and finite(zone.radius) then
        local dx,dz=point.x-zone.x,point.z-zone.z
        if dx*dx+dz*dz<=zone.radius*zone.radius then return true end
      elseif finite(zone.maxDistance) then
        local p=receiver:getPoint();local dx,dz=point.x-p.x,point.z-p.z
        if dx*dx+dz*dz<=zone.maxDistance*zone.maxDistance then return true end
      end
    end
    return false
  end
  local function category(unit)
    if unit:hasAttribute('MANPADS') then return 1 end
    if unit:hasAttribute('SAM') or unit:hasAttribute('SAM elements') then return 0 end
    return 2
  end
  function RealisticCAS.newCASPriority(fog,config)
    local c=config or {}
    RealisticCAS._priorityGeneration=(RealisticCAS._priorityGeneration or 0)+1
    local generation=RealisticCAS._priorityGeneration
    local groups={}
    local enabled=true
    local api={}
    local function log(kind,g,detail)
      if c.debug or kind=='ERROR' then
        env.info('REALISTIC_CAS_PRIORITY|'..kind..'|group='..g.name..'|revision='..g.revision..'|'..(detail or ''))
      end
    end
    for _,meta in ipairs(c.observers or {}) do
      local limits=meta.priority
      if meta.category=='air' and (meta.role=='CAS' or meta.role=='Armed Recon') and limits then
        local name=limits.groupName
        assert(type(name)=='string' and (meta.coalition==1 or meta.coalition==2), 'invalid CAS priority receiver')
        assert(finite(limits.startIndex) and finite(limits.endIndex) and limits.startIndex<limits.endIndex,
          'invalid CAS priority route')
        assert(finite(limits.bingo) and limits.bingo>0 and limits.bingo<0.8, 'invalid CAS bingo reserve')
        local g=groups[name]
        if not g then
          g={name=name,side=meta.coalition,limits=limits,members={},contacts={},index=1,revision=0,pushes=0,resets=0}
          groups[name]=g
        end
        assert(g.side==meta.coalition, 'CAS group coalition mismatch')
        g.members[meta.name]=meta
      end
    end
    local function invalidate(g,reason,cleared)
      if g.block then
        g.retiring=g.block;g.block=nil;g.revision=g.revision+1
        log('STOP',g,'reason='..reason)
      end
      if cleared then g.retiring=nil end
    end
    local function receiver(g)
      if not enabled or not fog.active or fog.stopping or g.finished then return nil end
      local now=timer.getTime()
      if g.index<g.limits.startIndex or g.index>=g.limits.endIndex or
        (g.limits.endTime and now>=g.limits.endTime) then return nil end
      local native=Group.getByName(g.name)
      if not native or not native:isExist() then return nil end
      local identity=native:getID()
      if g.identity and g.identity~=identity then return nil end
      g.identity=identity
      local imac=EscalationIMAC and EscalationIMAC.instance
      local s=imac and imac.states[g.name]
      if s and (not imac.active or s.order or s.pendingHold or s.paused or imac.paused[g.side] or
        s.finished or s.abortReason or s.index>=s.meta.recoveryIndex or
        (s.meta.endTime and now>=s.meta.endTime)) then return nil end
      local refuel=EscalationBARCAP and EscalationBARCAP.states[g.name]
      if refuel and (refuel.refuelling or refuel.finished) then return nil end
      local leader
      for _,u in ipairs(native:getUnits() or {}) do
        if u:isExist() and u:getLife()>0 then
          local meta=g.members[u:getName()]
          local fuel=u:getFuel()
          if not meta or u:getTypeName()~=meta.typeName or u:getCoalition()~=g.side or
            u:getPlayerName() or not u:isActive() or not u:inAir() or
            not finite(fuel) or fuel<=g.limits.bingo then return nil end
          leader=leader or u
        end
      end
      return leader,native
    end
    local function valid(g,r,u)
      local t=alive(r.name)
      if not t or tonumber(t:getID())~=r.id or t:getCoalition()~=r.side or r.side==g.side or
        t:getTypeName()~=r.typeName then return false end
      local tg=t:getGroup()
      if not tg or tg:getName()~=r.groupName or tg:getCategory()~=Group.Category.GROUND then return false end
      if not (c.knownTargets or {})[r.name] and not fog.service:isRevealed(tg:getID(),g.side) then return false end
      return inZone(g.members[u:getName()],u,t:getPoint())
    end
    function api:accepted(meta,target,unit)
      local limits=meta.priority
      local g=limits and groups[limits.groupName]
      if not enabled or not g or g.finished or g.members[meta.name]~=meta then return false end
      local id=tonumber(target.unitId)
      if not finite(id) or id<=0 or target.side==g.side then return false end
      local r={id=id,name=target.name,groupName=target.groupName,side=target.side,
        typeName=unit:getTypeName(),priority=category(unit)}
      g.contacts[r.name]=r
      return true
    end
    function api:reached(name,index)
      local g=groups[name]
      if g and finite(index) and index>g.index then g.index=index end
    end
    function api:reset(name)
      local g=groups[name]
      if g then invalidate(g,'native root replaced',true);g.retryAt=nil;g.resets=g.resets+1 end
    end
    function api:returning(name)
      local g=groups[name]
      if g then g.finished=true;g.contacts={};invalidate(g,'returning') end
    end
    local function shouldStop(g,revision)
      if not g.block or g.block.revision~=revision then
        if g.retiring and g.retiring.revision==revision then g.retiring=nil;g.retryAt=nil end
        return true
      end
      local u=receiver(g)
      if u then
        local validBlock=true
        for _,r in ipairs(g.block.targets) do if not valid(g,r,u) then validBlock=false;break end end
        if validBlock then return false end
      end
      invalidate(g,'receiver or contact unavailable');g.retiring=nil
      return true
    end
    function api:shouldStop(name,revision)
      local g=groups[name]
      if not g then return true end
      local ok,result=pcall(shouldStop,g,revision)
      if ok then return result end
      invalidate(g,'native validation failed');g.retiring=nil;g.retryAt=nil
      log('ERROR',g,tostring(result))
      return true
    end
    local function update(g)
        if g.retryAt and timer.getTime()>=g.retryAt then g.retiring=nil;g.retryAt=nil end
        local u,native=receiver(g)
        local targets,signature={},{}
        if u then
          for _,r in pairs(g.contacts) do
            if valid(g,r,u) then targets[#targets+1]=r
            elseif not alive(r.name) then g.contacts[r.name]=nil end
          end
          table.sort(targets,function(a,b)return a.id<b.id end)
          for _,r in ipairs(targets) do signature[#signature+1]=r.id..':'..r.priority end
        end
        signature=table.concat(signature,',')
        if g.block and (not u or g.block.signature~=signature) then invalidate(g,'contact set changed') end
        if u and #targets>0 and not g.block and not g.retiring then
          g.revision=g.revision+1
          local tasks={}
          for index,r in ipairs(targets) do
            tasks[index]={id='EngageUnit',enabled=true,auto=false,number=index,params={unitId=r.id,
              visible=false,priority=r.priority,groupAttack=false,weaponType=1073741822,
              directionEnabled=false,altitudeEnabled=false,attackQtyLimit=false}}
          end
          local block={revision=g.revision,signature=signature,targets=targets}
          g.block=block -- stopCondition can be evaluated synchronously by pushTask.
          local ok,result=pcall(function()
            return native:getController():pushTask({id='ControlledTask',params={
              task={id='ComboTask',params={tasks=tasks}},stopCondition={condition=string.format(
                'return not RealisticCAS or not RealisticCAS.casPriority or RealisticCAS.casPriority.generation~=%d or RealisticCAS.casPriority:shouldStop(%q,%d)',
                generation,g.name,g.revision)}}})
          end)
          if ok and result~=false then g.pushes=g.pushes+1;g.retryAt=nil;log('ASSIGN',g,'targets='..signature)
          else
            invalidate(g,'publication failed')
            -- A rejected call may never create a native stop callback. Its token
            -- remains revoked if the backend applied part of the task anyway.
            g.retryAt=timer.getTime()+2
            log('ERROR',g,tostring(result))
          end
        end
    end
    function api:tick()
      for _,g in pairs(groups) do
        local ok,err=pcall(update,g)
        if not ok then invalidate(g,'native validation failed');log('ERROR',g,tostring(err)) end
      end
    end
    function api:stop()
      enabled=false
      for _,g in pairs(groups) do g.contacts={};invalidate(g,'stopped') end
      -- Keep the stopped owner reachable until the native stop callbacks retire it.
    end
    function api:diagnostics(name)
      local g=groups[name]
      if not g then return nil end
      return {revision=g.revision,pushes=g.pushes,resets=g.resets,active=g.block~=nil,
        targets=g.block and #g.block.targets or 0,index=g.index}
    end
    api.generation=generation
    RealisticCAS.casPriority=api
    return api
  end
  function RealisticCAS.priorityReached(name,index)
    if RealisticCAS.casPriority then RealisticCAS.casPriority:reached(name,index) end
  end
  function RealisticCAS.nativeRootReset(name)
    if RealisticCAS.casPriority then RealisticCAS.casPriority:reset(name) end
  end
  function RealisticCAS.priorityReturning(name)
    if RealisticCAS.casPriority then RealisticCAS.casPriority:returning(name) end
  end
end
