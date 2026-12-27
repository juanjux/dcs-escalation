EscalationLiveFlights = {}

local function active(unit)
    return unit:isExist() and unit:isActive() and unit:getLife() > 0
end

local function leadUnit(name)
    local group = Group.getByName(name)
    if not group or not group:isExist() then return nil end
    local units = group:getUnits() or {}
    for _, unit in ipairs(units) do
        if active(unit) then
            return unit, group, units
        end
    end
end

-- As on F10, a BLUE contact is a report. Reading the live lead unit here
-- would reveal movement since the last observation and allow camera tracking.
local function readContact(fog, id)
    -- Skip the adapter's DCS liveness checks for concealed groups.
    if fog.service:isRevealed(id, 2) then return fog:getContact(id, 2) end
end

local function appendContacts(flights, contacts)
    local mission = RealisticCAS and RealisticCAS.mission
    local fog = mission and mission.active and mission.fog
    if not fog or not contacts then return end
    for name, id in pairs(contacts) do
        local ok, report = pcall(readContact, fog, id)
        if ok and report and report.owner == 1 and report.revealed == true
            and report.lastPosition then
            flights[#flights + 1] = {
                group = name, position = report.lastPosition,
                contact = RealisticCAS.contactDescription(report),
            }
        end
    end
end

local function appendUnit(flights, name, unit, order, mode)
    flights[#flights + 1] = {
        group = name,
        position = unit and unit:getPoint(),
        unit_name = unit and unit:getName(),
        unit_id = unit and tonumber(unit:getID()),
        order = order,
        imac_control = mode,
    }
end

local MAX_TRACKS = 512

local function weaponKind(category)
    if category == nil then return "Other" end
    local kinds = Weapon.Category
    if category == kinds.MISSILE then return "Missile" end
    if category == kinds.BOMB then return "Bomb" end
    if category == kinds.ROCKET then return "Rocket" end
    if category == kinds.SHELL then return "Shell" end
    if category == kinds.TORPEDO then return "Torpedo" end
    return "Other"
end

local function weaponPosition(weapon)
    if not weapon:isExist() then return end
    local point = weapon:getPoint()
    -- Bad coordinates must not invalidate an entire map update.
    if point and math.abs(point.x) < math.huge and math.abs(point.y) < math.huge
        and math.abs(point.z) < math.huge then return point end
end

function EscalationLiveFlights.start(missionId, groups, statics, scenery, contacts, formations)
    if not debriefing_file_location or not io or not json or not os then return end
    local directory = debriefing_file_location:match("^(.*[/\\])")
    if not directory then return end
    local prefix = directory .. "escalation-flights-" .. missionId
    local path, controlPath = prefix .. ".json", prefix .. ".imac.json"
    local lastWrite, warned, acknowledgement
    local started = os.time()
    -- Never carry an unconsumed request into a replay of the same .miz.
    os.remove(controlPath)

    -- Only groups allowed to export live positions can contribute tracks.
    -- A Realistic CAS report never grants access to the actual launcher.
    local sources, tracks, serial = {}, {}, 0
    for _, name in ipairs(groups) do sources[name] = true end

    local function onShot(event)
        local group = event.initiator:getGroup()
        local name = group and group:getName()
        if not sources[name] or #tracks >= MAX_TRACKS then return end
        local weapon = event.weapon
        local desc = weapon:getDesc() or {}
        serial = serial + 1
        tracks[#tracks + 1] = {
            weapon = weapon,
            sample = {
                id = serial, group = name, kind = weaponKind(desc.category),
                name = weapon:getTypeName() or desc.displayName or "",
            },
        }
    end

    local function sampleMunitions()
        if #tracks == 0 then return end
        local active, samples = {}, {}
        for _, track in ipairs(tracks) do
            -- A weapon can disappear between isExist and getPoint.
            local ok, point = pcall(weaponPosition, track.weapon)
            if ok and point then
                track.sample.position = point
                samples[#samples + 1] = track.sample
                active[#active + 1] = track
            end
        end
        tracks = active
        if #samples > 0 then return samples end
    end

    local function readControl(now)
        local file = io.open(controlPath, "rb")
        if not file then return end
        local data = file:read(4097)
        file:close()
        if not os.remove(controlPath) or not data or #data > 4096 then return end
        local ok, r = pcall(json.decode, json, data)
        if not ok or type(r) ~= "table" or r.mission_id ~= missionId
            or type(r.token) ~= "string" or #r.token ~= 32 or not r.token:match("^%x+$")
            or type(r.stamp) ~= "number" or r.stamp < started or r.stamp > now
            or now - r.stamp >= 8 or (acknowledgement and r.token == acknowledgement.token)
            or (r.action ~= "pause" and r.action ~= "resume") then return end
        return r
    end

    local function writeSnapshot(time)
        local flights = {}
        local imac = EscalationIMAC and EscalationIMAC.instance
        local control = imac and EscalationIMAC.liveFlightControl
        local request = control and readControl(lastWrite)
        if request then acknowledgement = {token = request.token, applied = false} end
        for _, name in ipairs(groups) do
            local unit, group, units = leadUnit(name)
            local state = imac and imac.states[name]
            local mode = unit and state and control and control(name, group, units)
            if request and request.group == name then
                -- Recheck eligibility at execution time, including player takeover.
                if mode == "manual" or mode == "automatic" then
                    local pause = request.action == "pause"
                    if pause ~= (mode == "manual") then EscalationIMAC.pauseFlight(name, pause) end
                    acknowledgement.applied = (state.paused == true) == pause
                    mode = control(name, group, units)
                end
                request = nil
            end
            local order = state and state.lastOrder
            if unit or order then
                appendUnit(flights, name, unit, order, mode)
                if unit and formations and formations[name] then
                    for _, member in ipairs(units) do
                        if member ~= unit and active(member) then
                            appendUnit(flights, name, member, order, mode)
                        end
                    end
                end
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
        appendContacts(flights, contacts)
        local snapshot = json:encode({
            mission_id = missionId, model_time = time, flights = flights,
            munitions = sampleMunitions(),
            control_stamp = control and lastWrite, control_ack = acknowledgement,
        })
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
        local interval = #tracks > 0 and 1 or 2
        if not lastWrite or now < lastWrite or now - lastWrite >= interval then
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
        if event.id == world.event.S_EVENT_SHOT and event.initiator and event.weapon then
            pcall(onShot, event)
        elseif event.id == world.event.S_EVENT_MISSION_END then
            os.remove(controlPath)
            os.remove(path)
            world.removeEventHandler(self)
        end
    end
    world.addEventHandler(handler)
    timer.scheduleFunction(tick, nil, timer.getTime() + 1)
end
