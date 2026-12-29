-- DCS Vec2.y is the world z coordinate.
local function clear(point, height, group)
    local volume = {
        id = world.VolumeType.SPHERE,
        params = {point = {x = point.x, y = height, z = point.y}, radius = 25},
    }
    local blocked = false
    world.searchObjects({Object.Category.SCENERY, Object.Category.STATIC,
        Object.Category.UNIT}, volume, function(object)
        if object:getCategory() == Object.Category.UNIT and object:getGroup() == group then
            return true
        end
        blocked = true
        return false
    end)
    return not blocked
end

-- Sample the centre and the perimeter so a crest cannot look level just
-- because the opposite edges happen to be at the same height.
local function relief(point)
    if land.getSurfaceType(point) ~= land.SurfaceType.LAND then return end
    local h = land.getHeight(point)
    local low, high = h, h
    for i = 1, 8 do
        local angle = i * math.pi / 4
        local edge = {x = point.x + 20 * math.cos(angle), y = point.y + 20 * math.sin(angle)}
        if land.getSurfaceType(edge) ~= land.SurfaceType.LAND then return end
        local y = land.getHeight(edge)
        low, high = math.min(low, y), math.max(high, y)
    end
    return high - low, h
end

local function distanceSquared(a, b)
    return (a.x - b.x)^2 + (a.y - b.y)^2
end

local function findLanding(group, plan)
    local best, spread = nil, math.huge
    local preferred, preferredSpread = nil, math.huge
    local limit = plan.radius - plan.margin
    local function consider(point)
        if distanceSquared(point, plan.center) > limit^2 then return end
        local delta, height = relief(point)
        if not delta then return end
        -- CTLD uses a separate circle to direct disembarked troops to the
        -- objective. Prefer the overlap only if the terrain is level there.
        local inside = not plan.target or
            distanceSquared(point, plan.target) <= (plan.target.radius - plan.margin)^2
        if inside and delta <= 1 and delta < preferredSpread then
            if clear(point, height, group) then preferred, preferredSpread = point, delta end
        elseif delta < spread and clear(point, height, group) then
            best, spread = point, delta
        end
    end
    -- CTLD can place a static ammunition depot at the pickup waypoint.
    if not plan.pickup then consider(plan.point) end
    -- Prefer the closest ring with at most one metre of relief across 40 m.
    -- If the whole area slopes, use the least uneven clear patch sampled.
    local maxDistance = limit + math.sqrt(distanceSquared(plan.point, plan.center))
    for _, distance in ipairs({50, 100, 150, 200, 250, 400, 600, 900, 1200, 1600}) do
        if preferred or distance > maxDistance then break end
        for i = 1, 16 do
            local angle = i * math.pi / 8
            consider({x = plan.point.x + distance * math.cos(angle),
                      y = plan.point.y + distance * math.sin(angle)})
        end
    end
    if preferred then return preferred, preferredSpread end
    return best, spread
end

-- DCS can leave a whole formation in Land even after CTLD has serviced
-- every helicopter. Record actual transfers so an empty helicopter at the
-- drop-off cannot be mistaken for one that has unloaded.
local transfers = {}
local listening = false
local function recordTransfer(event)
    if event.action == "load_troops" or event.action == "dropped_troops" then
        transfers[event.unit:getName()] = {action = event.action, time = timer.getTime()}
    end
end

local function assaultLanding(plan, task)
    if not ctld or not ctld.callbacks or not ctld.addCallback then return task end
    if not listening then
        ctld.addCallback(recordTransfer)
        listening = true
    end
    local action = plan.pickup and "load_troops" or "dropped_troops"
    local start = timer.getTime()
    local flag = "escalation-land-" .. plan.name .. "-" .. action .. "-" .. start
    -- Stop only this landing, leaving the route and escort actions intact.
    timer.scheduleFunction(function(_, now)
        local group = Group.getByName(plan.name)
        if not group or not group:isExist() or now - start > 600 then return end
        local alive = 0
        for _, unit in ipairs(group:getUnits()) do
            if unit:isExist() and unit:getLife() > 0 then
                alive = alive + 1
                local event = transfers[unit:getName()]
                if not event or event.action ~= action or event.time < start
                    or now - event.time < task.params.duration then return now + 2 end
                local p = unit:getPoint()
                if ctld.inAir(unit) or (p.x-plan.center.x)^2 + (p.z-plan.center.y)^2 > plan.radius^2 then
                    return
                end
            end
        end
        if alive == 0 then return end
        env.info("[Escalation] Ending Land after CTLD " .. action .. " for " .. plan.name)
        trigger.action.setUserFlag(flag, true)
    end, nil, start + task.params.duration)
    return {id = "ControlledTask", params = {task = task,
        stopCondition = {userFlag = flag, userFlagValue = true}}}
end

local function landingTask(plan, point)
    local landTask = {id = "Land", params = {
        point = point, durationFlag = true, duration = 30, combatLandingFlag = plan.combat,
    }}
    if plan.pickup or (plan.split and not plan.remain) then
        landTask = assaultLanding(plan, landTask)
    end
    if not plan.split then return landTask end

    -- Keep the escort on station until the drop-off task finishes.
    landTask.number, landTask.enabled, landTask.auto = 1, true, false
    local command = string.format("trigger.action.setUserFlag(%q, true)", plan.split)
    local release = {id = "WrappedAction", number = 2, enabled = true, auto = false,
        params = {action = {id = "Script", params = {command = command}}}}
    return {id = "ComboTask", params = {tasks = {landTask, release}}}
end

local function approachPoint(x, z, altitude)
    return {x=x, y=z, alt=altitude, alt_type="RADIO", speed=80/3.6,
        type="Turning Point", action="Turning Point", speed_locked=true,
        ETA_locked=false, task={id="ComboTask", params={tasks={}}}}
end

local function attemptHoist(group, unit, area)
    local telemetry = EscalationAircraftMaintenance
    local name = unit:getName()
    local controller = group:getController()
    local started = timer.getTime()
    local approaching, hovering
    local function check(_, now)
        if not group:isExist() or not unit:isExist() or unit:getLife() <= 0 then
            telemetry.agentHoists[name] = nil
            return
        end
        local player = unit:getPlayerName()
        local expired = now - (hovering or started) >= (hovering and 240 or 180)
        if not telemetry.pendingAgentRecovery(name) or (player and player ~= "")
                or not unit:inAir() or expired then
            telemetry.agentHoists[name] = nil
            if approaching or hovering then controller:popTask() end
            if expired then
                env.info("[Escalation] Agent hoist timed out for " .. name)
            end
            return
        end
        if hovering then return now + 1 end

        -- A waypoint can fire hundreds of metres early. Fly through the
        -- smoke before braking, unless already stationary nearby.
        local p, v = unit:getPoint(), unit:getVelocity()
        local dx, dz = area.x - p.x, area.z - p.z
        local distance = math.sqrt(dx^2 + dz^2)
        local stopped = telemetry.inHoistRange(area, p, v)
        if distance > 100 and not stopped then
            if not approaching then
                approaching = true
                local points = {
                    approachPoint(p.x, p.z, 85),
                    approachPoint(area.x, area.z, 40),
                    approachPoint(area.x + dx*1500/distance, area.z + dz*1500/distance, 70),
                }
                controller:pushTask({id="Mission", params={airborne=true, route={points=points}}})
            end
            return now + 0.25
        end
        if approaching then controller:popTask() end
        local point = stopped and {x=p.x,y=p.z} or {x=area.x,y=area.z}
        controller:pushTask({id="Orbit", params={pattern="Circle", point=point,
            speed=0, altitude=land.getHeight(point)+30}})
        hovering = now
        telemetry.agentHoists[name] = {}
        env.info("[Escalation] Starting agent hoist for " .. name)
        return now + 1
    end
    timer.scheduleFunction(check, nil, started + 0.25)
end

function EscalationLandHelicopter(plan)
    -- Let the waypoint action finish before temporarily suspending the route.
    timer.scheduleFunction(function()
        local group = Group.getByName(plan.name)
        if not group or not group:isExist() then return end
        local unit = plan.recover and EscalationAircraftMaintenance and group:getUnit(1)
        local area = unit and EscalationAircraftMaintenance.pendingAgentRecovery(unit:getName())
        local ok, point, spread = pcall(findLanding, group, plan)
        if not ok then
            env.warning("[Escalation] Landing terrain check failed for " .. plan.name .. ": " .. tostring(point))
            point = plan.point
            if plan.pickup then
                point = {x = point.x + 50, y = point.y}
            elseif distanceSquared(point, plan.center) > (plan.radius - plan.margin)^2 then
                point = plan.center
            end
        elseif area and (not point or spread > 1) then
            env.info("[Escalation] No level landing site, trying a hoist for " .. plan.name)
            attemptHoist(group, unit, area)
            return
        elseif not point then
            env.warning("[Escalation] No clear landing site for " .. plan.name)
            -- The transport will continue its route without unloading.
            if plan.split then trigger.action.setUserFlag(plan.split, true) end
            return
        else
            local distance = math.sqrt(distanceSquared(point, plan.center))
            env.info(string.format("[Escalation] Landing %s: %.0f m from zone centre, %.2f m relief",
                plan.name, distance, spread))
        end
        local task = landingTask(plan, point)
        if area then
            -- Bound the landing attempt without replacing the return route.
            -- A successful pickup cancels the fallback, even after takeoff.
            local limit = 240
            task = {id="ControlledTask", params={task=task, stopCondition={duration=limit}}}
            timer.scheduleFunction(function()
                if not group:isExist() or not unit:isExist() or not unit:inAir()
                        or not EscalationAircraftMaintenance.pendingAgentRecovery(unit:getName()) then
                    return
                end
                -- Do not recall a helicopter that has already left the area.
                local p = unit:getPoint()
                if (p.x-area.x)^2 + (p.z-area.z)^2 <= area.radius^2 then
                    attemptHoist(group, unit, area)
                end
            end, nil, timer.getTime() + limit + 1)
        end
        group:getController():pushTask(task)
    end, nil, timer.getTime() + 1)
end
