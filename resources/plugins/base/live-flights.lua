EscalationLiveFlights = {}

local function leadUnit(name)
    local group = Group.getByName(name)
    if not group or not group:isExist() then return nil end
    for _, unit in ipairs(group:getUnits() or {}) do
        if unit:isExist() and unit:isActive() and unit:getLife() > 0 then
            return unit
        end
    end
end

function EscalationLiveFlights.start(missionId, groups, statics, scenery)
    if not debriefing_file_location or not io or not json or not os then return end
    local directory = debriefing_file_location:match("^(.*[/\\])")
    if not directory then return end
    local path = directory .. "escalation-flights-" .. missionId .. ".json"
    local lastWrite, warned

    local function writeSnapshot(time)
        local flights = {}
        local imac = EscalationIMAC and EscalationIMAC.instance
        for _, name in ipairs(groups) do
            local unit = leadUnit(name)
            local state = imac and imac.states[name]
            local order = state and state.lastOrder
            if unit or order then
                flights[#flights + 1] = {
                    group = name,
                    position = unit and unit:getPoint(),
                    unit_name = unit and unit:getName(),
                    unit_id = unit and tonumber(unit:getID()),
                    order = order,
                }
            end
        end
        for _, name in ipairs(statics or {}) do
            local object = StaticObject.getByName(name)
            if object and object:isExist() then
                flights[#flights + 1] = {
                    group = name, position = object:getPoint(), unit_name = name,
                }
            end
        end
        for name, coordinates in pairs(scenery or {}) do
            local x, z = coordinates[1], coordinates[2]
            flights[#flights + 1] = {
                group = name,
                position = {x = x, y = land.getHeight({x = x, y = z}), z = z},
                unit_name = name,
            }
        end
        local snapshot = json:encode({mission_id = missionId, model_time = time, flights = flights})
        local file, openError = io.open(path, "w")
        if not file then error(openError) end
        local wrote, writeError = file:write(snapshot)
        local closed, closeError = file:close()
        if not wrote or not closed then error(writeError or closeError) end
    end

    local function tick(_, time)
        if mission_ended then return nil end
        -- Mission time can run much faster than wall time at accelerated speeds.
        local now = os.time()
        if not lastWrite or now < lastWrite or now - lastWrite >= 2 then
            lastWrite = now
            local ok, err = pcall(writeSnapshot, time)
            if not ok and not warned then
                env.warning("Escalation live flight telemetry: " .. tostring(err))
            end
            warned = not ok
        end
        return time + 1
    end

    local handler = {}
    function handler:onEvent(event)
        if event.id == world.event.S_EVENT_MISSION_END then
            os.remove(path)
            world.removeEventHandler(self)
        end
    end
    world.addEventHandler(handler)
    timer.scheduleFunction(tick, nil, timer.getTime() + 1)
end
