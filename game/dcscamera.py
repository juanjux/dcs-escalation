"""Install the local DCS camera export and manage its requests."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time, time_ns
from uuid import uuid4

CAMERA_REQUEST_SECONDS = 8
CAMERA_RENEW_SECONDS = 2
EXPORT_MARKER = b"-- Escalation live-map camera export"
EXPORT_LOADER = (
    EXPORT_MARKER
    + b"\r\nif lfs and lfs.writedir then\r\n"
    + b'    pcall(dofile, lfs.writedir() .. "Scripts/EscalationLiveMap/camera.lua")\r\n'
    + b"end\r\n"
)
CAMERA_SOURCE = Path("resources/scripts/live-map-camera.lua")


class CameraSubject(StrEnum):
    AIRCRAFT = "aircraft"
    GROUND = "ground"
    SHIP = "ship"
    BUILDING = "building"


@dataclass(frozen=True)
class CameraRequest:
    token: str
    requested_at: int
    unit_name: str
    unit_id: int
    subject: CameraSubject
    position: tuple[float, float, float] | None = None


def _replace_file(path: Path, data: bytes) -> None:
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class DcsCamera:
    def __init__(self, saved_games: Path) -> None:
        self.export = saved_games / "Scripts" / "Export.lua"
        self.directory = self.export.parent / "EscalationLiveMap"
        self.script = self.directory / "camera.lua"
        self.request_file = self.directory / "request.txt"
        self.response_file = self.directory / "response.txt"

    def installed(self) -> bool:
        try:
            return (
                EXPORT_MARKER in self.export.read_bytes()
                and self.script.read_bytes() == CAMERA_SOURCE.read_bytes()
            )
        except OSError:
            return False

    def install(self) -> None:
        # Compile the combined file without running any user export scripts.
        from lupa.lua51 import LuaRuntime, LuaSyntaxError  # type: ignore[import-untyped]

        original = self.export.read_bytes() if self.export.exists() else None
        edited = None
        if original is None:
            edited = EXPORT_LOADER
        elif EXPORT_MARKER not in original:
            bom = b"\xef\xbb\xbf" if original.startswith(b"\xef\xbb\xbf") else b""
            body = original[len(bom) :]
            compiler = LuaRuntime(encoding=None)
            loader_at_end = body + b"\r\n" + EXPORT_LOADER
            try:
                compiler.compile(loader_at_end)
                edited = bom + loader_at_end
            except LuaSyntaxError:
                # Lua requires any top-level return to be last in its block.
                loader_at_start = EXPORT_LOADER + b"\r\n" + body
                try:
                    compiler.compile(loader_at_start)
                except LuaSyntaxError as exc:
                    raise ValueError(
                        "The existing Export.lua could not be parsed."
                    ) from exc
                edited = bom + loader_at_start

        self.directory.mkdir(parents=True, exist_ok=True)
        _replace_file(self.script, CAMERA_SOURCE.read_bytes())
        if edited is None:
            return
        current = self.export.read_bytes() if self.export.exists() else None
        if current != original:
            raise OSError("Export.lua changed during setup. Try again.")
        if original is not None:
            backup = self.export.with_name(
                f"Export.lua.before-escalation-{time_ns()}.bak"
            )
            with backup.open("xb") as stream:
                stream.write(original)
        _replace_file(self.export, edited)

    def request(
        self,
        unit_name: str,
        unit_id: int | None,
        subject: CameraSubject = CameraSubject.AIRCRAFT,
        position: tuple[float, float, float] | None = None,
    ) -> CameraRequest:
        if not unit_name or any(char in unit_name for char in "\r\n\0"):
            raise ValueError("DCS did not report a valid object name.")
        if subject is CameraSubject.BUILDING and position is None:
            raise ValueError("DCS did not report a position for this building.")
        request = CameraRequest(
            uuid4().hex, int(time()), unit_name, unit_id or 0, subject, position
        )
        self._write_request(request)
        return request

    def _write_request(self, request: CameraRequest) -> None:
        deadline = int(time()) + CAMERA_REQUEST_SECONDS
        position = (
            ",".join(f"{coordinate:.3f}" for coordinate in request.position)
            if request.position is not None
            else ""
        )
        payload = (
            f"{request.token}\n{request.requested_at}\n{deadline}\n"
            f"{request.unit_id}\n{request.subject}\n{request.unit_name}\n{position}\n"
        )
        _replace_file(self.request_file, payload.encode("utf-8"))

    def _owns_request(self, request: CameraRequest) -> bool:
        try:
            with self.request_file.open("rb") as stream:
                return stream.readline(33) == (request.token + "\n").encode("ascii")
        except FileNotFoundError:
            return False

    def renew(self, request: CameraRequest) -> bool:
        if not self._owns_request(request):
            return False
        self._write_request(request)
        return True

    def stop(self, request: CameraRequest) -> None:
        if self._owns_request(request):
            self.request_file.unlink(missing_ok=True)

    def response(self, request: CameraRequest) -> str | None:
        try:
            identity, status = self.response_file.read_text("ascii").splitlines()
        except (OSError, ValueError):
            return None
        return status if identity == request.token else None
