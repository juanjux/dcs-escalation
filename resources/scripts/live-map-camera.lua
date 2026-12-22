-- Local Export.lua extension for the Escalation live-map camera button.
local directory = lfs.writedir() .. "Scripts/EscalationLiveMap/"
local previousStart = LuaExportStart
local previousFrame = LuaExportBeforeNextFrame
local missionStarted = os.time()
local lastPoll, lastToken, active
local framing = {aircraft = {80, 28}, ground = {38, 17}, ship = {160, 65}}
local maxElevation = math.rad(85)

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
    local token, start, expiry, unitId, subject, name, coords =
        payload:match("^([0-9a-f]+)\n(%d+)\n(%d+)\n(%d+)\n([a-z]+)\n([^\r\n%z]+)\n([^\r\n]*)\n$")
    if not token or #token ~= 32 or not (framing[subject] or subject == "building") then return end
    local position
    if subject == "building" then
        local x, y, z = coords:match("^(%-?%d+%.%d+),(%-?%d+%.%d+),(%-?%d+%.%d+)$")
        if not x then return end
        position = {x = tonumber(x), y = tonumber(y), z = tonumber(z)}
    end
    return {
        token = token, start = tonumber(start), expiry = tonumber(expiry),
        unitId = tonumber(unitId), name = name, subject = subject, position = position,
    }
end

local function matchingObject(id, name)
    local object = LoGetObjectById(id)
    if object and object.UnitName == name then return object end
end

local function findId(target)
    if not LoGetObjectById then return nil end
    if target.unitId ~= 0 and matchingObject(target.unitId, target.name) then
        return target.unitId
    end
    if LoGetWorldObjects then
        for id, candidate in pairs(LoGetWorldObjects("units") or {}) do
            if candidate.UnitName == target.name then
                return tonumber(id)
            end
        end
    end
end

local function elevation(forward)
    return math.atan2(-forward.y, math.sqrt(forward.x ^ 2 + forward.z ^ 2))
end

local function readOrbitControls(orbit, previousPose)
    if not previousPose or not LoGetCameraPosition then return end
    local ok, camera = pcall(LoGetCameraPosition)
    if not ok or not camera or not camera.p or not camera.x then return end

    local dx = camera.p.x - previousPose.p.x
    local dy = camera.p.y - previousPose.p.y
    local dz = camera.p.z - previousPose.p.z
    -- Ignore poses from elsewhere, for example while DCS is changing view.
    if dx ^ 2 + dy ^ 2 + dz ^ 2 > math.max(45, orbit.radius / 2) ^ 2 then return end

    -- Free-camera look input changes the viewing ray. Move the eye to the
    -- opposite end of that ray so that the same input orbits the subject.
    local forward = camera.x
    orbit.azimuth = math.atan2(forward.z, forward.x)
    local tilt = elevation(forward) - elevation(previousPose.x)
    orbit.elevation = math.max(-maxElevation, math.min(maxElevation, orbit.elevation + tilt))

    local previousForward = previousPose.x
    local advance = dx * previousForward.x + dy * previousForward.y + dz * previousForward.z
    if math.abs(advance) > 0.02 then
        orbit.radius = math.max(15, math.min(1500, orbit.radius - advance))
    end
end

local function followPose(target)
    local object = matchingObject(target.unitId, target.name)
    local p = object and object.Position
    if not p then return nil end
    local orbit = target.orbit
    if not orbit then
        local behind, above = unpack(framing[target.subject])
        orbit = {
            azimuth = object.Heading or 0,
            elevation = math.atan2(above, behind),
            radius = math.sqrt(behind ^ 2 + above ^ 2),
        }
        target.orbit = orbit
    end
    readOrbitControls(orbit, target.lastPose)
    local north, east = math.cos(orbit.azimuth), math.sin(orbit.azimuth)
    local behind = orbit.radius * math.cos(orbit.elevation)
    local above = orbit.radius * math.sin(orbit.elevation)
    local x, z = p.x - behind * north, p.z - behind * east
    local terrain = LoGetAltitude and LoGetAltitude(x, z)
    if terrain then above = math.max(above, terrain - p.y + 8) end
    local distance = math.sqrt(behind * behind + above * above)
    local horizontal, vertical = behind / distance, above / distance
    return {
        p = {x = x, y = p.y + above, z = z},
        x = {x = horizontal * north, y = -vertical, z = horizontal * east},
        y = {x = vertical * north, y = horizontal, z = vertical * east},
        z = {x = -east, y = 0, z = north},
    }
end

local function overheadPose(position)
    local terrain = LoGetAltitude and LoGetAltitude(position.x, position.z)
    return {
        p = {x = position.x, y = math.max(position.y, terrain or position.y) + 210, z = position.z},
        x = {x = 0, y = -1, z = 0},
        y = {x = 1, y = 0, z = 0},
        z = {x = 0, y = 0, z = 1},
    }
end

local function finish(status)
    respond(active.token, status)
    active = nil
end

local function poll(now)
    local target = request()
    if active and (not target or target.token ~= active.token) then
        finish("stopped")
    end
    if not target then return false end
    local permitted = not LoIsObjectExportAllowed or LoIsObjectExportAllowed()
    if active then
        if not permitted then
            finish("restricted")
        elseif target.expiry <= now then
            finish("expired")
        end
        return false
    end
    if target.token == lastToken then return false end
    lastToken = target.token
    if target.expiry <= now or target.start < missionStarted then
        respond(target.token, "expired")
    elseif not permitted then
        respond(target.token, "restricted")
    else
        local ok, id = pcall(findId, target)
        if LoSetCameraPosition and (target.position or (ok and id))
            and pcall(LoSetCommand, 158) then
            target.unitId = id
            active = target
            -- Let DCS enter the free camera before setting its pose.
            return true
        end
        respond(target.token, "unavailable")
    end
    return false
end

function LuaExportStart()
    missionStarted = os.time()
    lastPoll, lastToken, active = nil, nil, nil
    if previousStart then previousStart() end
end

function LuaExportBeforeNextFrame()
    if previousFrame then previousFrame() end
    local now = os.time()
    if now ~= lastPoll then
        lastPoll = now
        if poll(now) then return end
    end
    if not active then return end
    local ok, pose
    if active.position then
        ok, pose = pcall(overheadPose, active.position)
    else
        ok, pose = pcall(followPose, active)
    end
    if not ok or not pose or not pcall(LoSetCameraPosition, pose) then
        finish("unavailable")
    elseif active.position then
        finish("sent")
    else
        active.lastPose = pose
        if not active.reported then
            respond(active.token, "following")
            active.reported = true
        end
    end
end
