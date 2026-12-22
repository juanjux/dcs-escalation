"""Exercise the desktop request file against the same IMAC adapter as F10."""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from game.liveflights import (
    FlightSnapshot,
    ImacReceipt,
    LiveFlightSession,
    MonitoredFlight,
)

from .test_imac_dcs import runtime, start


@pytest.fixture
def live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, LiveFlightSession]:
    monkeypatch.setattr("game.liveflights._candidate_state_dirs", lambda: [tmp_path])
    session = LiveFlightSession()
    session.flights = {name: MonitoredFlight(name, True) for name in ("CAP", "AWACS")}
    lua = runtime()
    lua.globals().debriefing_file_location = (tmp_path / "state.json").as_posix()
    lua.globals().launch = session.id
    lua.execute("""
        wall = 100
        os.time = function() return wall end
        function cap:getName() return self.name end
        function awacs:getName() return self.name end
        awacs.detections = {bandit}
    """)
    monkeypatch.setattr("game.liveflights.time", lambda: lua.globals().wall)
    start(lua)
    scripts = Path("resources/plugins/base")
    for name in ("json.lua", "live-flights.lua"):
        lua.execute((scripts / name).read_text("utf-8"))
    lua.execute("""
        EscalationLiveFlights.start(launch, {'CAP', 'AWACS'})
        tick(5)
        assert(EscalationIMAC.instance.states.CAP.order)
    """)
    return lua, session


def poll(lua: Any, session: LiveFlightSession) -> FlightSnapshot:
    lua.execute("wall = wall + 2; scheduled[2](nil, wall)")
    path = session.paths[0]
    stamp = lua.globals().wall + 1700000000
    os.utime(path, (stamp, stamp))
    result = session.poll()
    assert result is not None
    return result


def test_pause_and_resume_use_the_same_state_as_f10(
    live: tuple[Any, LiveFlightSession],
) -> None:
    lua, session = live
    sample = poll(lua, session)
    assert sample.flights[0].imac_control == "automatic"
    token = session.request_imac("CAP", "pause")
    request = session.paths[0].with_suffix(".imac.json")
    original = request.read_bytes()
    assert lua.eval("EscalationIMAC.instance.states.CAP.paused") is None
    sample = poll(lua, session)
    assert not request.exists()
    assert sample.control_ack == ImacReceipt(token=token, applied=True)
    assert sample.flights[0].imac_control == "manual"
    assert sample.flights[1].imac_control == "automatic"
    assert sample.flights[0].order and sample.flights[0].order.kind == "resume"
    assert lua.eval("EscalationIMAC.instance.states.CAP.order") is None
    lua.execute("""
        for _,cmd in ipairs(menus) do
          if cmd.path.name == 'CAP' and cmd.name == 'Resume IMAC for this flight' then
            cmd.fn()
          end
        end
    """)
    request.write_bytes(original)  # A duplicate must not undo the F10 change.
    assert poll(lua, session).flights[0].imac_control == "automatic"
    lua.execute("EscalationIMAC.pauseFlight('CAP', true)")
    assert poll(lua, session).flights[0].imac_control == "manual"
    resume = session.request_imac("CAP", "resume")
    result = poll(lua, session)
    assert result.control_ack == ImacReceipt(token=resume, applied=True)
    assert result.flights[0].imac_control == "automatic"
    assert lua.eval("EscalationIMAC.instance.states.CAP.paused") is False
    session.request_imac("CAP", "pause")
    lua.execute("handlers[2]:onEvent({id=99})")
    assert not request.exists()
    assert not session.paths[0].exists()


@pytest.mark.parametrize(
    "change,expected",
    [
        ("EscalationIMAC.pause(2,true)", "coalition_paused"),
        ("cfg.options.blue=false", None),
        ("cfg.flights[1].mode='observe'", None),
        ("cfg.flights[1].side=1; groups.CAP.side=1", None),
        ("groups.CAP.side=1", None),
        ("cap.active=false", None),
        ("cap.life=0", None),
        ("awacs.player='Pilot'; groups.CAP.units[2]=awacs", "player"),
        ("EscalationIMAC.instance.states.CAP.finished=true", "finished"),
        ("EscalationIMAC.instance:stop()", "stopped"),
    ],
)
def test_flight_must_still_be_eligible_when_dcs_receives_the_request(
    live: tuple[Any, LiveFlightSession], change: str, expected: str | None
) -> None:
    lua, session = live
    poll(lua, session)
    token = session.request_imac("CAP", "pause")
    lua.execute(change)
    result = poll(lua, session)
    assert result.control_ack == ImacReceipt(token=token, applied=False)
    assert result.flights[0].imac_control == expected
    assert not lua.eval("EscalationIMAC.instance.states.CAP.paused")
    with pytest.raises(ValueError):
        session.request_imac("CAP", "pause")


@pytest.mark.parametrize(
    "bad_request",
    [
        None,
        {"mission_id": "previous"},
        {"action": "toggle"},
        {"stamp": 80},
        {"stamp": 200},
        {"group": "Other"},
    ],
)
def test_invalid_requests_do_not_interrupt_snapshots(
    live: tuple[Any, LiveFlightSession], bad_request: dict[str, Any] | None
) -> None:
    lua, session = live
    poll(lua, session)
    session.request_imac("CAP", "pause")
    request = session.paths[0].with_suffix(".imac.json")
    data = json.loads(request.read_bytes())
    request.write_bytes(
        json.dumps(data | bad_request).encode() if bad_request else b"{"
    )
    assert poll(lua, session).flights[0].imac_control == "automatic"
    assert not request.exists()


def test_control_expires_while_dcs_is_paused(
    live: tuple[Any, LiveFlightSession],
) -> None:
    lua, session = live
    poll(lua, session)
    session.request_imac("CAP", "pause")
    lua.execute("wall = wall + 20")
    with pytest.raises(ValueError, match="fresh"):
        session.request_imac("CAP", "pause")
    result = poll(lua, session)
    assert result.control_ack is None
    assert result.flights[0].imac_control == "automatic"
