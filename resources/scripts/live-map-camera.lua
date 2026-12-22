-- Local Export.lua extension for the Escalation live-map camera button.
local directory = lfs.writedir() .. "Scripts/EscalationLiveMap/"
local previousStart = LuaExportStart
local previousFrame = LuaExportBeforeNextFrame
local missionStarted = os.time()
local lastPoll, lastToken, pending

local function respond(token, status)
    local file = io.open(directory .. "response.txt", "wb")
    if file then
        file:write(token, "\n", status, "\n")
        file:close()
    end
end

local function request()
    local file = io.open(directory .. "request.txt", "rb")
    if not file then return end
    local payload = file:read(4096)
    file:close()
    if not payload then return end
    local token, expiry, unitId, unitName =
        payload:match("^([0-9a-f]+)\n(%d+)\n(%d+)\n([^\r\n%z]+)\n$")
    if not token or #token ~= 32 or token == lastToken then return end
    lastToken = token
    expiry = tonumber(expiry)
    if expiry <= os.time() or expiry - 8 < missionStarted then
        respond(token, "expired")
        return
    end
    return {token = token, unitId = tonumber(unitId), unitName = unitName}
end

local function aircraftFor(target)
    local object = LoGetObjectById and LoGetObjectById(target.unitId)
    if object and object.UnitName == target.unitName then return object end
    if LoGetWorldObjects then
        for _, candidate in pairs(LoGetWorldObjects("units") or {}) do
            if candidate.UnitName == target.unitName then return candidate end
        end
    end
end

local function lookAt(aircraft)
    local p = aircraft.Position
    if not p then return nil end
    local heading = aircraft.Heading or 0
    local north, east = math.cos(heading), math.sin(heading)
    local behind, above = 520, 200
    local distance = math.sqrt(behind * behind + above * above)
    local horizontal, vertical = behind / distance, above / distance
    return {
        p = {x = p.x - behind * north, y = p.y + above, z = p.z - behind * east},
        x = {x = horizontal * north, y = -vertical, z = horizontal * east},
        y = {x = vertical * north, y = horizontal, z = vertical * east},
        z = {x = -east, y = 0, z = north},
    }
end

function LuaExportStart()
    missionStarted = os.time()
    lastPoll, lastToken, pending = nil, nil, nil
    if previousStart then previousStart() end
end

function LuaExportBeforeNextFrame()
    if previousFrame then previousFrame() end
    if pending then
        local jump = pending
        pending = nil
        local ok = pcall(LoSetCameraPosition, jump.pose)
        respond(jump.token, ok and "sent" or "unavailable")
        return
    end
    local now = os.time()
    if now == lastPoll then return end
    lastPoll = now
    local target = request()
    if not target then return end
    if LoIsObjectExportAllowed and not LoIsObjectExportAllowed() then
        respond(target.token, "restricted")
        return
    end
    local ok, pose = pcall(function()
        local aircraft = aircraftFor(target)
        return aircraft and lookAt(aircraft)
    end)
    if not ok or not pose then
        respond(target.token, "unavailable")
        return
    end
    -- Switch to the F11 free camera before setting its pose on the next frame.
    if not LoSetCameraPosition or not pcall(LoSetCommand, 158) then
        respond(target.token, "unavailable")
        return
    end
    pending = {token = target.token, pose = pose}
end
