-- Only observes flights selected as prerequisites. DCS mission triggers score
-- the authored objectives independently, including kills by another flight.
EscalationFlightOutcomes = {}
do
    local flights, byUnit = {}, {}

    local function hasWorkRemaining(unit)
        if not unit:inAir() then return true end
        local inventory = unit:getAmmo()
        if not inventory then return true end
        for _, store in ipairs(inventory) do
            if store.count > 0 and
                EscalationGroundStores.isGroundWeapon(store.desc or {}) ~= false then
                -- An unknown store or unavailable inventory is not proof of Winchester.
                return true
            end
        end
        return false
    end

    function EscalationFlightOutcomes.returning(groupName)
        if RealisticCAS and RealisticCAS.priorityReturning then
            local ok, err = pcall(RealisticCAS.priorityReturning, groupName)
            if not ok and env and env.warning then
                env.warning('REALISTIC_CAS_PRIORITY|ERROR|returning|' .. tostring(err))
            end
        end
        if not next(flights) then return end
        local group = Group.getByName(groupName)
        if not group or not group:isExist() then return end
        for _, unit in ipairs(group:getUnits() or {}) do
            local flight = byUnit[unit:getName()]
            if flight then flight.returned = true end
        end
    end

    local handler = {}
    function handler:onEvent(event)
        local events = world.event
        local shot = event.id == events.S_EVENT_SHOT
        local finished = event.id == events.S_EVENT_LAND or event.id == events.S_EVENT_DEAD
            or event.id == events.S_EVENT_CRASH or event.id == events.S_EVENT_UNIT_LOST
            or event.id == events.S_EVENT_AI_ABORT_MISSION
        local lostPilot = event.id == events.S_EVENT_EJECTION or event.id == events.S_EVENT_PILOT_DEAD
        if not shot and not finished and not lostPilot then return end
        local actor = event.initiator
        if not actor or not actor.getName then return end
        local ok, name = pcall(actor.getName, actor)
        local flight = ok and byUnit[name]
        if not flight then return end
        flight.seen[name] = true
        if shot and event.weapon then
            local okDesc, desc = pcall(event.weapon.getDesc, event.weapon)
            if okDesc and desc then
                if flight.sweep then
                    if Weapon.MissileCategory and desc.missileCategory == Weapon.MissileCategory.AAM then
                        table.insert(flight.pending, event.weapon)
                    end
                elseif EscalationGroundStores.isGroundWeapon(desc) ~= false then
                    table.insert(flight.pending, event.weapon)
                end
            end
        elseif flight.sweep and (finished or lostPilot) then
            if flight.finished[name] == "lost" or flight.finished[name] == "landed" then return end
            if event.id == events.S_EVENT_LAND then
                flight.finished[name] = "landed"
            elseif event.id == events.S_EVENT_AI_ABORT_MISSION then
                flight.finished[name] = "returning"
            else
                flight.finished[name] = "lost"
            end
        elseif finished then
            flight.finished[name] = true
        end
    end

    local function pending(flight)
        for i = #flight.pending, 1, -1 do
            local weapon = flight.pending[i]
            local ok, exists = pcall(weapon.isExist, weapon)
            if ok and exists then return true end
            table.remove(flight.pending, i)
        end
        return false
    end

    local function ended(flight, key)
        if pending(flight) then return false end
        if flight.returned or trigger.misc.getUserFlag("prerequisite-return-" .. key) == 1 then
            return true
        end
        local active = false
        for _, name in ipairs(flight.members) do
            if not flight.finished[name] then
                local unit = Unit.getByName(name)
                if unit and unit:isExist() and unit:isActive() then
                    flight.seen[name] = true
                    if hasWorkRemaining(unit) then active = true end
                elseif not flight.seen[name] then
                    -- A flight may be late activated.
                    active = true
                end
            end
        end
        return not active
    end

    local function distanceSquared(zone, point)
        local dx, dz = zone.x2 - zone.x1, zone.z2 - zone.z1
        local x, z = point.x - zone.x1, point.z - zone.z1
        local length = dx * dx + dz * dz
        local t = length > 0 and math.max(0, math.min(1, (x * dx + z * dz) / length)) or 0
        return (x - t * dx)^2 + (z - t * dz)^2
    end

    local function clear(zone)
        -- Query live units once at resolution, independently of sensor coverage.
        for _, group in pairs(coalition.getGroups(zone.enemy, Group.Category.AIRPLANE)) do
            if group:isExist() then
                for _, unit in pairs(group:getUnits()) do
                    if unit:isExist() and unit:isActive() and unit:inAir() and unit:getLife() > 0
                        and distanceSquared(zone, unit:getPoint()) <= zone.radius^2 then
                        local a = unit:getDesc().attributes
                        if a.Fighters or a.Interceptors or a["Multirole fighters"] then return false end
                    end
                end
            end
        end
        return true
    end

    local function sweepResult(flight, key)
        local zone = flight.sweep
        local flag = trigger.misc.getUserFlag
        local complete = flag("sweep-end-" .. key) == 1
        local returning = flight.returned or flag("prerequisite-return-" .. key) == 1
        local survivor, working, unseen = false, false, false
        for _, name in ipairs(flight.members) do
            local status = flight.finished[name]
            local unit = Unit.getByName(name)
            if status == "landed" then
                survivor = true
            elseif status ~= "lost" and unit and unit:isExist() and unit:isActive() then
                flight.seen[name] = true
                if unit:getLife() > 0 then
                    survivor = true
                    if not status then working = true end
                    -- Player routes may not execute waypoint actions.
                    if zone.manual and unit:inAir() then
                        local p = unit:getPoint()
                        local near = (3 * 1852)^2
                        if distanceSquared(zone, p) <= near then flight.visited = true end
                        if (p.x-zone.x2)^2 + (p.z-zone.z2)^2 <= near then
                            flight.reachedEnd = true
                        end
                    end
                end
            elseif not flight.seen[name] then
                unseen = true
            end
        end
        if unseen and not next(flight.seen) then return end
        if not survivor then return 2 end
        complete = complete or flight.reachedEnd
        if not complete and working and not returning then return end
        if not complete and not flight.visited and flag("sweep-start-" .. key) ~= 1 then
            return 2
        end
        if pending(flight) then return end
        return clear(zone) and 1 or 2
    end

    local function tick(_, now)
        for key, flight in pairs(flights) do
            local outcome = "scenario-outcome-" .. key
            if trigger.misc.getUserFlag(outcome) == 0 then
                if flight.sweep then
                    local ok, value = pcall(sweepResult, flight, key)
                    if ok then
                        flight.errors = 0
                        if value then trigger.action.setUserFlag(outcome, value) end
                    else
                        -- A stale DCS handle must not certify a clear zone or stop other flights.
                        flight.errors = (flight.errors or 0) + 1
                        if flight.errors == 3 then
                            env.warning("Sweep outcome unavailable for " .. key .. ": " .. tostring(value))
                            trigger.action.setUserFlag(outcome, 2)
                        end
                    end
                elseif ended(flight, key) then
                    -- Let native objective triggers observe the same impact tick first.
                    if flight.ending then trigger.action.setUserFlag(outcome, 2) end
                    flight.ending = true
                else
                    flight.ending = false
                end
            end
            if trigger.misc.getUserFlag(outcome) ~= 0 then
                for _, name in ipairs(flight.members) do byUnit[name] = nil end
                flights[key] = nil
            end
        end
        if next(flights) then return now + 3 end
        world.removeEventHandler(handler)
    end

    function EscalationFlightOutcomes.start(config, sweeps)
        for key, names in pairs(config) do
            local flight = {members = names, pending = {}, seen = {}, finished = {}}
            flight.sweep = sweeps and sweeps[key]
            flights[key] = flight
            for _, name in ipairs(names) do byUnit[name] = flight end
        end
        world.addEventHandler(handler)
        timer.scheduleFunction(tick, nil, timer.getTime() + 1)
    end
end
