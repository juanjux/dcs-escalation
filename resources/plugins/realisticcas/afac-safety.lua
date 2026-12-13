-- Bounded AFAC threat geometry. Inputs contain coalition-known positions only.
assert(RealisticCAS and RealisticCAS.AFACSearch, 'load afac-search.lua first')

do
  local A={};RealisticCAS.AFACSafety=A
  local function distance(a,b) return math.sqrt((a.x-b.x)^2+(a.z-b.z)^2) end
  A.distance=distance
  local function segmentDistance(a,b,p)
    local dx,dz=b.x-a.x,b.z-a.z
    local length=dx*dx+dz*dz
    local t=length>0 and math.max(0,math.min(1,((p.x-a.x)*dx+(p.z-a.z)*dz)/length)) or 0
    return distance({x=a.x+t*dx,z=a.z+t*dz},p)
  end
  local function below(alt,t,margin) return not t.ceiling or alt<=t.point.y+t.ceiling+(margin or 300) end
  function A.clear(p,threats,padding,margin)
    for _,t in ipairs(threats) do
      if below(p.y,t,margin) and distance(p,t.point)<=t.radius+(padding or 1000) then return false,t end
    end
    return true
  end
  function A.leg(a,b,alt,threats,escape,padding,margin)
    for _,t in ipairs(threats) do
      if below(alt,t,margin) then
        local radius=t.radius+(padding or 1000)
        local closest=segmentDistance(a,b,t.point)
        if closest<=radius then
          local start=distance(a,t.point)
          -- Discovery inside a ring permits an outward escape, never a closer pass.
          if not (escape and start<=radius and distance(b,t.point)>radius and closest>=start-1) then
            return false
          end
        end
      end
    end
    return true
  end
  function A.orbit(p,alt,zone,threats,radius,margin)
    local inner={radius=zone.radius-radius,points=zone.points}
    return inner.radius>0 and RealisticCAS.AFACSearch.inside(p,inner) and
      A.clear({x=p.x,y=alt,z=p.z},threats,1000+radius,margin)
  end
  local function terrainSafe(input,a,b,altitude)
    local minimum=math.min(input.source.y,altitude)
    for i=0,4 do
      local t=i/4
      local p={x=a.x+(b.x-a.x)*t,z=a.z+(b.z-a.z)*t}
      if input.height(p)+input.clearance>minimum then return false end
    end
    return true
  end
  local function recoveryLegSafe(input,a,b,altitude,threats,escape,landing,radioAltitude)
    if landing then return A.leg(a,b,0,threats,escape)end
    if type(radioAltitude)=='number' and radioAltitude>0 and radioAltitude<math.huge then
      -- Native RADIO legs follow terrain at the original commanded AGL. Treating
      -- them as constant BARO flight both rejects low routes and misses valleys.
      -- Screen AA conservatively, at no more than AGL plus nonpositive terrain.
      local ground=0
      for i=0,4 do
        local t=i/4
        ground=math.min(ground,input.height({x=a.x+(b.x-a.x)*t,z=a.z+(b.z-a.z)*t}))
      end
      local alreadyThreatened=not A.clear(input.source,threats,1000)
      return A.leg(a,b,math.min(input.source.y,ground+radioAltitude),threats,escape and alreadyThreatened)
    end
    return A.leg(a,b,altitude,threats,escape) and terrainSafe(input,a,b,altitude)
  end
  local function orbitTerrainSafe(input,p,altitude)
    local minimum=math.min(input.source.y,altitude)
    for i=0,7 do
      local angle=i*math.pi/4
      local q={x=p.x+math.cos(angle)*input.footprint,z=p.z+math.sin(angle)*input.footprint}
      if input.height(q)+input.clearance>minimum then return false end
    end
    return true
  end
  function A.patrolEntrySafe(input,point,altitude)
    local minimum=math.min(input.source.y,altitude)
    return A.leg(input.source,point,minimum,input.threats,false,1000+input.footprint,
      input.altitudeReserve and 500 or nil) and
      terrainSafe(input,input.source,point,altitude)
  end
  function A.cloudPatrolSafe(input,plan,nextPoint)
    local path,altitude=plan.path,plan.altitude
    if altitude>input.maxAltitude then return false end
    local zone={radius=input.zone.radius-input.footprint,points=input.zone.points}
    local level={source={y=altitude},height=input.height,clearance=input.clearance,footprint=input.footprint}
    for i,p in ipairs(path)do
      local q=path[i%#path+1]
      if zone.radius<=0 or not RealisticCAS.AFACSearch.inside(p,zone) or
        not A.leg(p,q,altitude,input.threats,false,1000+input.footprint) or
        not terrainSafe(level,p,q,altitude) or not orbitTerrainSafe(level,p,altitude) then return false end
    end
    return not nextPoint or A.patrolEntrySafe(input,path[nextPoint],altitude)
  end
  function A.cloudPatrol(input,altitude)
    local path=input.searchPath or input.points
    local first,last=input.points[1],input.points[2]
    local length=distance(first,last)
    if length<1 and not input.searchPath then return nil end
    local dx,dz=0,1
    if length>1 then dx,dz=(first.z-last.z)/length,(last.x-first.x)/length end
    -- Translate the complete circuit within its assigned zone. This keeps the
    -- original length and width, rather than replacing the patrol with a hold.
    for _,fraction in ipairs({0,0.25,-0.25,0.5,-0.5,0.75,-0.75})do
      local shift=input.zone.radius*fraction
      local route={}
      for i,p in ipairs(path)do route[i]={x=p.x+shift*dx,z=p.z+shift*dz}end
      local plan={cloud=true,altitude=altitude,path=route}
      if A.cloudPatrolSafe(input,plan)then
        local entry,best
        for i,p in ipairs(route)do
          local d=distance(input.source,p)
          if (not best or d<best) and A.patrolEntrySafe(input,p,altitude)then entry,best=i,d end
        end
        if entry then
          for _=1,entry-1 do
            local p=table.remove(route,1)
            route[#route+1]=p
          end
          plan.point=route[1]
          return plan
        end
      end
    end
  end
  -- Keep an in-progress climb only while its remaining native route is safe
  -- against current knowledge. A new threat or lower altitude cap invalidates it.
  function A.safePlan(input,plan,nextPoint)
    local altitude=math.min(input.source.y,plan.altitude)
    local margin=input.altitudeReserve and 500 or nil
    if plan.altitude>input.maxAltitude then return false end
    if plan.approach or plan.climb then
      if (plan.approach and not input.approach) or not A.clear({x=plan.point.x,y=altitude,z=plan.point.z},
        input.threats,1000+input.footprint,margin) then return false end
    elseif not A.orbit(plan.point,altitude,input.zone,input.threats,input.footprint,margin) then return false end
    if not orbitTerrainSafe(input,plan.point,plan.altitude) then return false end
    local last=input.source
    for i=nextPoint or 1,#plan.path do
      local p=plan.path[i]
      if not A.leg(last,p,altitude,input.threats,last==input.source,nil,margin) or
        (not input.approach and not RealisticCAS.AFACSearch.inside(p,input.zone)) or
        not terrainSafe(input,last,p,plan.altitude) then return false end
      last=p
    end
    return A.leg(last,plan.point,altitude,input.threats,last==input.source,nil,margin) and
      terrainSafe(input,last,plan.point,plan.altitude)
  end
  function A.markOrbitThreatened(source,footprint,threats,plan,nextPoint,margin)
    local altitude=math.min(source.y,plan.altitude)
    local padding=1000+footprint
    return not A.clear(source,threats,padding,margin) or
      not A.clear({x=plan.point.x,y=altitude,z=plan.point.z},threats,padding,margin) or
      (nextPoint<=#plan.path and not A.leg(source,plan.path[nextPoint],altitude,threats,false,padding,margin))
  end
  function A.markOrbitSafe(input,plan,target,nextPoint,canObserve)
    if distance(plan.point,target)>input.footprint/2 or
      not A.orbit(plan.point,math.min(input.source.y,plan.altitude),input.zone,input.threats,input.footprint,
        input.altitudeReserve and 500 or nil) or
      not orbitTerrainSafe(input,plan.point,plan.altitude) then return false end
    if nextPoint<=#plan.path and not A.patrolEntrySafe(input,plan.path[nextPoint],plan.altitude) then return false end
    for i=0,7 do
      local angle=i*math.pi/4
      local dx,dz=math.cos(angle),math.sin(angle)
      local p={x=plan.point.x+dx*input.footprint,y=plan.altitude,z=plan.point.z+dz*input.footprint}
      -- Test the less favourable tangent so either direction can keep the spot.
      local tx,tz=-dz,dx
      if (target.x-p.x)*tx+(target.z-p.z)*tz>0 then tx,tz=-tx,-tz end
      if not canObserve(p,{x=tx,y=0,z=tz}) then return false end
    end
    return true
  end
  function A.requirement(input)
    local needed,unknown=input.altitude,false
    local hazardous=input.checkLowEntry and not A.patrolEntrySafe(input,input.points[1],input.altitude)
    local legs={}
    if input.searchPath then
      local path=input.searchPath
      for i,p in ipairs(path)do legs[#legs+1]={p,path[i%#path+1]} end
      if input.checkEntry then
        legs[#legs+1]={input.source,input.points[1]}
        legs[#legs+1]={input.points[1],path[1]}
      end
      if input.patrolAltType=='BARO' then
        -- The on-station legs are flown at patrol altitude after the ingress climb.
        local level={source={y=input.altitude},height=input.height,clearance=input.clearance}
        for _,leg in ipairs(legs)do
          if not terrainSafe(level,leg[1],leg[2],input.altitude) then hazardous=true;break end
        end
      end
    else
      legs={{input.points[1],input.points[2]},{input.source,input.points[1]}}
    end
    for _,t in ipairs(input.threats) do
      if below(input.altitude,t) then
        local radius=t.radius+1000+input.footprint
        for _,leg in ipairs(legs)do
          if segmentDistance(leg[1],leg[2],t.point)<=radius then
            hazardous=true
            if t.ceiling then needed=math.max(needed,t.point.y+t.ceiling+500) else unknown=true end
            break
          end
        end
      end
    end
    return hazardous,needed,unknown
  end
  function A.plan(input)
    local source,zone,threats=input.source,input.zone,input.threats
    local nominal=input.altitude
    local center={x=(input.points[1].x+input.points[2].x)/2,
      z=(input.points[1].z+input.points[2].z)/2}
    local footprint=input.footprint
    local margin=input.altitudeReserve and 500 or nil
    local hazardous,needed,unknown=A.requirement(input)
    if not hazardous then return {mode='original'} end
    local altitude=math.min(nominal,input.maxAltitude)
    if not unknown and needed<=input.maxAltitude then
      altitude=math.min(input.maxAltitude,needed+(input.altitudeReserve and needed>nominal and 500 or 0))
    end
    if altitude>input.maxAltitude then return {mode='abort',reason='cloud or aircraft altitude limit'} end
    local hold=input.holdPoint or {x=source.x,z=source.z}
    local candidates={center,input.points[1],input.points[2],hold}
    -- A fixed grid is predictable and bounded, including elongated frontline zones.
    for _,anchor in ipairs({input.points[1],center,input.points[2]}) do
      for i=0,7 do
        local angle=i*math.pi/4
        local radius=math.max(0,zone.radius-footprint-100)
        candidates[#candidates+1]={x=anchor.x+math.cos(angle)*radius,z=anchor.z+math.sin(angle)*radius}
      end
    end
    -- Sample standoff positions around the nearest few rings, not just the zone edge.
    for index=1,math.min(4,#threats) do
      local t=threats[index]
      for i=0,7 do
        local angle=i*math.pi/4
        local radius=t.radius+1000+footprint+150
        candidates[#candidates+1]={x=t.point.x+math.cos(angle)*radius,
          z=t.point.z+math.sin(angle)*radius}
      end
    end
    local best,cost
    for _,p in ipairs(candidates) do
      if A.orbit(p,math.min(source.y,altitude),zone,threats,footprint,margin) and
        input.height(p)+input.clearance<=altitude and orbitTerrainSafe(input,p,altitude) then
        local path
        local flightAlt=math.min(source.y,altitude)
        if A.leg(source,p,flightAlt,threats,true,nil,margin) then path={p}
        elseif not input.directOnly then
          -- Before station arrival, a transit corner may lie outside the patrol
          -- zone. The final orbit and all on-station detours stay inside it.
          for _,corner in ipairs(candidates) do
            if (input.approach or RealisticCAS.AFACSearch.inside(corner,zone)) and
              A.leg(source,corner,flightAlt,threats,true,nil,margin) and A.leg(corner,p,flightAlt,threats,false,nil,margin) then
              if not path or distance(source,corner)+distance(corner,p)<distance(source,path[1])+distance(path[1],p) then
                path={corner,p}
              end
            end
          end
        end
        if path then
          local valid,last,total=true,source,0
          for _,waypoint in ipairs(path) do
            if not terrainSafe(input,last,waypoint,altitude) then valid=false;break end
            total=total+distance(last,waypoint);last=waypoint
          end
          local score=distance(p,center)*2+total
          if valid and (not cost or score<cost) then
            best,cost={mode='avoid',point=p,altitude=altitude,path=path},score
          end
        end
      end
    end
    if best then return best end
    if (input.approach or RealisticCAS.AFACSearch.inside(hold,zone)) and altitude>source.y+100 and
      A.clear({x=hold.x,y=source.y,z=hold.z},threats,1000+footprint) and
      A.leg(source,hold,source.y,threats,true,1000+footprint) and terrainSafe(input,source,hold,altitude) and
      orbitTerrainSafe(input,hold,altitude) then
      if not input.approach and not unknown and needed>nominal then
        altitude=math.min(input.maxAltitude,needed+500)
      end
      return {mode='avoid',point=hold,altitude=altitude,path={hold},
        approach=input.approach,climb=not input.approach,climbFloor=needed,
        reserveClimb=not input.approach and not unknown and needed>nominal}
    end
    return {mode='abort',reason='no safe orbit and approach inside assigned zone'}
  end

  -- Recovery is not confined to the station zone. Candidate generation is
  -- bounded, but every leg is checked against every supplied known threat.
  local function travelThreats(input)
    local out={}
    for _,t in ipairs(input.threats)do
      out[#out+1]={point=t.point,radius=t.radius+input.footprint,ceiling=t.ceiling}
    end
    return out
  end
  local function travelCandidates(input,threats)
    local near={}
    if input.candidateThreats then
      for _,t in ipairs(input.candidateThreats)do
        near[#near+1]={point=t.point,radius=t.radius+input.footprint,ceiling=t.ceiling}
      end
    else for _,t in ipairs(threats)do near[#near+1]=t end end
    table.sort(near,function(a,b)
      return distance(input.source,a.point)-a.radius<distance(input.source,b.point)-b.radius
    end)
    local out={}
    for i=1,math.min(4,#near)do
      local t=near[i]
      local angle=math.atan2(input.source.z-t.point.z,input.source.x-t.point.x)
      for n=0,8 do
        local a=n==0 and angle or (n-1)*math.pi/4
        local r=n==0 and t.radius+1250 or (t.radius+1500)/math.cos(math.pi/8)
        local p={x=t.point.x+math.cos(a)*r,z=t.point.z+math.sin(a)*r}
        if A.clear({x=p.x,y=input.source.y,z=p.z},threats,1000) and
          input.height(p)+input.clearance<=input.source.y then out[#out+1]=p end
      end
    end
    return out
  end
  function A.escapePathSafe(input,point)
    local threats=travelThreats(input)
    local members=input.members or {input.source}
    for _,member in ipairs(members)do
      local memberInput={source=member,height=input.height,clearance=input.clearance,footprint=input.footprint}
      if not A.leg(member,point,math.min(member.y,input.source.y),threats,true,nil,input.safetyMargin) or
        not terrainSafe(memberInput,member,point,input.source.y) then return false end
    end
    return true
  end
  function A.escape(input)
    local threats=travelThreats(input)
    local members=input.members or {input.source}
    local unsafe=false
    for _,p in ipairs(members)do
      if not A.clear(p,threats,1000,input.safetyMargin) then unsafe=true;break end
    end
    if not unsafe then return nil end
    local best,cost
    for _,p in ipairs(travelCandidates(input,threats))do
      local d=distance(input.source,p)
      if (not cost or d<cost) and A.escapePathSafe(input,p) and
        terrainSafe(input,input.source,p,input.source.y) and orbitTerrainSafe(input,p,input.source.y) then
        best,cost=p,d
      end
    end
    if best then return {mode='avoid',escape=true,point=best,path={best},altitude=input.source.y}end
  end
  function A.recovery(input)
    if #input.threats>64 then return A.recoveryHold(input)end
    local threats=travelThreats(input)
    local source,destination=input.source,input.destination
    local slots=math.min(3,input.slots)
    local nodes={{point=source}}
    for _,p in ipairs(travelCandidates(input,threats))do nodes[#nodes+1]={point=p}end
    local function goal(p,native,landing)
      local altitude=landing and 0 or math.min(source.y,p.altitude or source.y)
      if A.clear({x=p.x,y=altitude,z=p.z},threats,1000) then
        nodes[#nodes+1]={point=p,goal=true,native=native,landing=landing,altitude=altitude,
          radioAltitude=native and p.radioAltitude or nil}
      end
    end
    if destination.landing then
      local approach=math.max(5000,math.min(20000,input.speed*180))
      local d=distance(source,destination)
      if d<=approach*2 then goal(destination,true,true)end
      local angle=math.atan2(source.z-destination.z,source.x-destination.x)
      for n=0,8 do
        local a=n==0 and angle or (n-1)*math.pi/4
        local p={x=destination.x+math.cos(a)*approach,z=destination.z+math.sin(a)*approach}
        -- The native landing approach must not begin inside a known low-level ring.
        if A.leg(p,destination,0,threats,false) then goal(p,false,false)end
      end
    else goal(destination,true,false)end
    local unsafe=not A.clear(source,threats,1000)
    local function better(a,b)
      return not b or a.escape<b.escape-0.01 or
        (math.abs(a.escape-b.escape)<0.01 and (a.length<b.length-0.01 or
          (math.abs(a.length-b.length)<0.01 and #a.path<#b.path)))
    end
    local edges={}
    local function edge(i,j)
      local key=i..':'..j
      if edges[key]~=nil then return edges[key]end
      local a,b=nodes[i],nodes[j]
      local altitude=b.altitude or source.y
      local ok=recoveryLegSafe(input,a.point,b.point,altitude,threats,i==1,b.landing,b.radioAltitude)
      edges[key]=ok;return ok
    end
    local states={[1]={escape=0,length=0,path={}}}
    local best
    for hop=1,slots+1 do
      local nextStates={}
      for i,state in pairs(states)do
        if not nodes[i].goal then
          for j=2,#nodes do
            local node=nodes[j]
            local count=hop-(node.native and 1 or 0)
            if i~=j and count<=slots and edge(i,j)then
              local length=distance(nodes[i].point,node.point)
              local candidate={escape=unsafe and (hop==1 and length or state.escape) or 0,
                length=state.length+length,path={}}
              for _,p in ipairs(state.path)do candidate.path[#candidate.path+1]=p end
              if not node.native then candidate.path[#candidate.path+1]=node.point end
              if node.goal then
                if destination.landing and not node.native then
                  candidate.length=candidate.length+distance(node.point,destination)
                end
                if better(candidate,best)then best=candidate end
              elseif better(candidate,nextStates[j])then nextStates[j]=candidate end
            end
          end
        end
      end
      states=nextStates
    end
    if best then return {mode='return',path=best.path,altitude=source.y,escape=unsafe}end
    local escape=A.escape(input)
    if escape then escape.mode='hold';return escape end
    return A.recoveryHold(input)
  end
  function A.recoveryHold(input)
    local source=input.source
    if A.clear(source,travelThreats(input),1000) and orbitTerrainSafe(input,source,source.y)then
      return {mode='hold',point=source,path={source},altitude=source.y}
    end
    return {mode='blocked',reason='no safe recovery or escape path'}
  end
  -- Waiting for the work area is not recovery: stay at a reachable safe orbit,
  -- without entering the blocked area or assuming a climb is already complete.
  function A.wait(input)
    local hold=A.recoveryHold(input)
    if hold.mode~='hold' then
      if #input.threats>64 then return hold end
      local threats=travelThreats(input)
      local candidates=travelCandidates(input,threats)
      for i=0,7 do
        local angle=i*math.pi/4
        candidates[#candidates+1]={x=input.source.x+math.cos(angle)*input.footprint*2,
          z=input.source.z+math.sin(angle)*input.footprint*2}
      end
      local best,cost
      for _,p in ipairs(candidates)do
        local d=distance(input.source,p)
        if (not cost or d<cost) and A.clear({x=p.x,y=input.source.y,z=p.z},threats,1000) and
          A.leg(input.source,p,input.source.y,threats,true) and
          terrainSafe(input,input.source,p,input.source.y) and orbitTerrainSafe(input,p,input.source.y) then
          best,cost=p,d
        end
      end
      if not best then return hold end
      hold={point=best,path={best},altitude=input.source.y,
        escape=not A.clear(input.source,threats,1000)}
    end
    hold.mode='wait';hold.waiting=true;hold.approach=true
    return hold
  end
  function A.waitSafe(input,plan,nextPoint)
    local points={}
    for _,p in ipairs(plan.path)do
      points[#points+1]={x=p.x,y=p.z,alt=plan.altitude,alt_type='BARO'}
    end
    return A.recoverySafe(input,points,math.min(nextPoint or 1,#points),#points,true)
  end
  function A.recoverySafe(input,points,first,last,holding)
    local threats=travelThreats(input)
    local previous=input.source
    for i=first,last do
      local native=points[i]
      local p={x=native.x,z=native.y}
      local landing=native.type=='Land'
      local altitude=landing and 0 or native.alt+
        (native.alt_type=='RADIO' and input.height(p) or 0)
      altitude=math.min(input.source.y,altitude)
      if not recoveryLegSafe(input,previous,p,altitude,threats,i==first,landing,
        native.alt_type=='RADIO' and native.alt or nil)then return false end
      previous=p
    end
    return not holding or (A.clear({x=previous.x,y=input.source.y,z=previous.z},threats,1000) and
      orbitTerrainSafe(input,previous,input.source.y))
  end
end
