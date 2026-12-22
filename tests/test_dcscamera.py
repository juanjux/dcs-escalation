from pathlib import Path

import pytest

from game.dcscamera import CAMERA_SOURCE, EXPORT_MARKER, DcsCamera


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


def test_native_camera_matches_the_aircraft_and_respects_export_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    monkeypatch.setattr("game.dcscamera.time", lambda: 100)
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
        LoGetObjectById = function() return {UnitName = "Other aircraft"} end
        LoGetWorldObjects = function()
            return {{UnitName = "C-130 1", Position = {x = 1000, y = 3000, z = 2000}}}
        end
        LoSetCommand = function(command) view = command end
        LoSetCameraPosition = function(position)
            lastPose = position
            moves = moves + 1
        end
    """)
    lua.execute(camera.export.read_text(encoding="utf-8"))
    lua.execute("LuaExportStart()")
    token = camera.request("C-130 1", 42)
    lua.execute("LuaExportBeforeNextFrame()")
    assert camera.response(token) is None
    assert lua.eval("view") == 158
    lua.execute("LuaExportBeforeNextFrame()")
    assert camera.response(token) == "sent"
    assert lua.eval("lastPose.p.x") == pytest.approx(480)
    assert lua.eval("lastPose.p.y") == pytest.approx(3200)
    assert lua.eval("lastPose.p.z") == pytest.approx(2000)

    lua.execute("started = 101; LuaExportBeforeNextFrame()")
    assert lua.eval("moves") == 1
    assert lua.eval("starts") == 1
    assert lua.eval("frames") == 3

    denied = camera.request("C-130 1", 42)
    lua.execute("allowExport = false; started = 102; LuaExportBeforeNextFrame()")
    assert camera.response(denied) == "restricted"

    expired = camera.request("C-130 1", 42)
    lua.execute("started = 110; LuaExportBeforeNextFrame()")
    assert camera.response(expired) == "expired"
    assert lua.eval("moves") == 1
