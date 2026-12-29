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

function EscalationLandHelicopter(plan)
    -- Let the waypoint action finish before temporarily suspending the route.
    timer.scheduleFunction(function()
        local group = Group.getByName(plan.name)
        if not group or not group:isExist() then return end
        local ok, point, spread = pcall(findLanding, group, plan)
        if not ok then
            env.warning("[Escalation] Landing terrain check failed for " .. plan.name .. ": " .. tostring(point))
            point = plan.point
            if plan.pickup then
                point = {x = point.x + 50, y = point.y}
            elseif distanceSquared(point, plan.center) > (plan.radius - plan.margin)^2 then
                point = plan.center
            end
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
        group:getController():pushTask(landingTask(plan, point))
    end, nil, timer.getTime() + 1)
end
