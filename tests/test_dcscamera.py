import math
from pathlib import Path

import pytest

from game.dcscamera import CAMERA_SOURCE, EXPORT_MARKER, CameraSubject, DcsCamera


@pytest.mark.parametrize("top_level_return", [False, True])
def test_install_preserves_existing_exports(
    tmp_path: Path, top_level_return: bool
) -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime(encoding=None)
    camera = DcsCamera(tmp_path)
    camera.export.parent.mkdir()
    existing = b"function LuaExportBeforeNextFrame() return true end\r\n"
    if top_level_return:
        existing += b"return 1\r\n"
    camera.export.write_bytes(existing)

    camera.install()
    first_install = camera.export.read_bytes()
    lua.compile(first_install)
    assert existing in first_install
    assert first_install.count(EXPORT_MARKER) == 1
    assert camera.script.read_bytes() == CAMERA_SOURCE.read_bytes()

    camera.install()
    assert camera.export.read_bytes() == first_install
    backups = list(camera.export.parent.glob("Export.lua.before-escalation-*.bak"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == existing
    assert camera.installed()


def test_native_camera_follows_the_unit_until_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    monkeypatch.setattr("game.dcscamera.time", lambda: lua.globals().started)
    camera = DcsCamera(tmp_path)
    camera.export.parent.mkdir()
    camera.export.write_text(
        "function LuaExportStart() starts = starts + 1 end\n"
        "function LuaExportBeforeNextFrame() frames = frames + 1 end\n",
        encoding="utf-8",
    )
    camera.install()
    lua.globals().savedGames = tmp_path.as_posix() + "/"
    lua.execute("""
        started = 100
        os.time = function() return started end
        lfs = {writedir = function() return savedGames end}
        starts, frames, moves = 0, 0, 0
        allowExport = true
        LoIsObjectExportAllowed = function() return allowExport end
        target = {UnitName = "C-130 1", Position = {x = 1000, y = 3000, z = 2000}}
        LoGetObjectById = function(id)
            if id == 17 then return target end
            return {UnitName = "Other aircraft"}
        end
        LoGetWorldObjects = function()
            searches = (searches or 0) + 1
            return {[17] = target}
        end
        LoSetCommand = function(command) view = command end
        LoGetCameraPosition = function() return manualPose or lastPose end
        LoSetCameraPosition = function(position)
            lastPose = position
            manualPose = nil
            moves = moves + 1
        end
    """)
    lua.execute(camera.export.read_text(encoding="utf-8"))
    lua.execute("LuaExportStart()")
    request = camera.request("C-130 1", 42)
    lua.execute("LuaExportBeforeNextFrame()")
    assert camera.response(request) is None
    assert lua.eval("view") == 158
    lua.execute("LuaExportBeforeNextFrame()")
    assert camera.response(request) == "following"
    assert lua.eval("lastPose.p.x") == pytest.approx(920)
    assert lua.eval("lastPose.p.y") == pytest.approx(3028)
    assert lua.eval("lastPose.p.z") == pytest.approx(2000)

    lua.execute("""
        target.Position.x = 1150
        target.Heading = math.pi / 2
        started = 106
        LuaExportBeforeNextFrame()
    """)
    assert lua.eval("moves") == 2
    assert lua.eval("lastPose.p.x") == pytest.approx(1070)
    assert lua.eval("searches") == 1
    assert lua.eval("starts") == 1
    assert lua.eval("frames") == 3

    lua.execute("""
        local p, forward = lastPose.p, lastPose.x
        manualPose = {
            p = {x = p.x + 10 * forward.x, y = p.y + 10 * forward.y, z = p.z + 10 * forward.z},
            x = {x = 0, y = -0.5, z = math.sqrt(3) / 2},
        }
        LuaExportBeforeNextFrame()
    """)
    radius = math.hypot(80, 28) - 10
    expected_z = 2000 - radius * math.sqrt(3) / 2
    assert lua.eval("lastPose.p.x") == pytest.approx(1150)
    assert lua.eval("lastPose.p.y") == pytest.approx(3000 + radius / 2)
    assert lua.eval("lastPose.p.z") == pytest.approx(expected_z)
    assert lua.eval("lastPose.x.y") == pytest.approx(-0.5)

    assert camera.renew(request)
    lua.execute("""
        started = 109
        target.Position.z = 2050
        manualPose = {p = {x = 0, y = 0, z = 0}, x = {x = 1, y = 0, z = 0}}
        LuaExportBeforeNextFrame()
        LuaExportBeforeNextFrame()
    """)
    assert lua.eval("moves") == 5
    assert lua.eval("lastPose.p.z") == pytest.approx(expected_z + 50)
    assert lua.eval("lastPose.x.y") == pytest.approx(-0.5)
    camera.stop(request)
    lua.execute("started = 110; LuaExportBeforeNextFrame()")
    assert camera.response(request) == "stopped"
    assert lua.eval("moves") == 5

    expired = camera.request("C-130 1", 42)
    lua.execute("started = 111; LuaExportBeforeNextFrame(); LuaExportBeforeNextFrame()")
    assert camera.response(expired) == "following"
    lua.execute("started = 119; LuaExportBeforeNextFrame()")
    assert camera.response(expired) == "expired"
    assert lua.eval("moves") == 6

    denied = camera.request("C-130 1", 42)
    lua.execute("allowExport = false; started = 120; LuaExportBeforeNextFrame()")
    assert camera.response(denied) == "restricted"

    lua.execute("allowExport = true")
    overhead = camera.request("Hangar", None, CameraSubject.BUILDING, (50, 70, 90))
    lua.execute("started = 121; LuaExportBeforeNextFrame(); LuaExportBeforeNextFrame()")
    assert camera.response(overhead) == "sent"
    assert lua.eval("lastPose.p.x") == 50
    assert lua.eval("lastPose.p.y") == 280
    assert lua.eval("lastPose.x.y") == -1
    lua.execute("started = 122; LuaExportBeforeNextFrame()")
    assert lua.eval("moves") == 7
