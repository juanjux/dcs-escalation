-- Runs once at the AI pickup waypoint. DCS Vec2.y is the world z coordinate.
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

local function findLanding(group, x, z, smokeX, smokeZ, radius)
    local best, spread = nil, math.huge
    local function consider(px, pz)
        if (px - smokeX)^2 + (pz - smokeZ)^2 > (radius - 50)^2 then return end
        local point = {x = px, y = pz}
        local delta, height = relief(point)
        if delta and delta < spread and clear(point, height, group) then
            best, spread = point, delta
        end
    end
    consider(x, z)
    -- Prefer the closest ring with at most one metre of relief across 40 m.
    -- If the whole area slopes, use the least uneven clear patch sampled.
    for _, distance in ipairs({50, 100, 175, 275, 400, 600, 900, 1200, 1600}) do
        if spread <= 1 then break end
        for i = 1, 16 do
            local angle = i * math.pi / 8
            consider(x + distance * math.cos(angle), z + distance * math.sin(angle))
        end
    end
    return best, spread
end

local function landAgent(name, x, z, smokeX, smokeZ, radius, combat)
    -- Let the waypoint action finish before temporarily suspending the route.
    timer.scheduleFunction(function()
        local group = Group.getByName(name)
        if not group or not group:isExist() then return end
        local ok, point, spread = pcall(findLanding, group, x, z, smokeX, smokeZ, radius)
        if not ok then
            env.warning("[Escalation] Agent landing terrain check failed: " .. tostring(point))
            point = {x = smokeX, y = smokeZ}
        elseif not point then
            env.warning("[Escalation] No clear agent landing site for " .. name)
            return
        else
            local distance = math.sqrt((point.x - smokeX)^2 + (point.y - smokeZ)^2)
            env.info(string.format("[Escalation] Agent landing %s: %.0f m from smoke, %.2f m relief",
                name, distance, spread))
        end
        group:getController():pushTask({id = "Land", params = {
            point = point, durationFlag = true, duration = 30, combatLandingFlag = combat,
        }})
    end, nil, timer.getTime() + 1)
end
