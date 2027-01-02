"""End-to-end boundaries for the planning report, from exported unit names to turn age."""

from __future__ import annotations

import pickle
from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from dcs import Mission
from dcs.action import DoScript
from dcs.terrain import Caucasus

from game.ato import FlightType
from game.debriefing import StateData
from game.espionage import commit_recon, recon_token, report_for
from game.missiongenerator.luagenerator import LuaGenerator
from game.settings import Settings
from game.theater import Player
from game.theater.controlpoint import Airfield


@pytest.fixture
def sortie() -> Any:
    base = Mock(spec=Airfield)
    base.id = uuid4()
    base.name = "Harbour"
    base.position = NS(x=100, y=-80)
    base.captured = Player.RED
    base.last_capture_turn = None
    base.squadrons = [
        NS(name="Seventh", aircraft=NS(display_name="MiG"), owned_aircraft=4)
    ]
    base.base = NS(armor={Mock(display_name="Truck"): 5})
    base.ground_objects = []
    base.runway_is_destroyable = True
    base.runway_status = NS(damaged=False, repair_turns_remaining=None)
    base.total_aircraft_parking.return_value = 12
    settings = Settings(
        espionage_enabled=True, aircraft_maintenance_enabled=False, morale_enabled=False
    )
    game = NS(
        settings=settings,
        turn=8,
        base_reports={},
        red=NS(transfers=[], air_wing=NS(iter_squadrons=lambda: [])),
        conditions=NS(weather=NS(clouds=NS(base=1111))),
    )
    flight = NS(
        id=uuid4(),
        flight_type=FlightType.RECON,
        blue=Player.BLUE,
        package=NS(target=base),
    )
    member = NS(flight=flight)
    escort = NS(flight=NS(flight_type=FlightType.ESCORT))
    units = {"lead": member, "wing": member, "escort": escort}
    mapping = NS(aircraft=units, flight=units.get)
    return NS(game=game, cp=base, flight=flight, mapping=mapping)


def _commit(
    sortie: Any, *rows: dict[str, Any], lost: bool = False
) -> list[tuple[str, int, int]]:
    raw = {"aircraft_damage_state": list(rows), "dead_events": ["lead"] if lost else []}
    debrief: Any = NS(
        unit_map=sortie.mapping, state_data=StateData.from_json(raw, sortie.mapping)
    )
    commit_recon(sortie.game, debrief)
    return list(getattr(debrief, "recon_reports", ()))


def test_debrief_counts_only_new_deliveries_once_per_base(sortie: Any) -> None:
    assert _commit(sortie, _pass(sortie), _pass(sortie, "wing")) == [("Harbour", 4, 5)]
    sortie.game.turn += 1
    assert _commit(sortie, dict(_pass(sortie), recovered=False)) == []
    assert _commit(sortie, _pass(sortie), lost=True) == []


def _pass(s: Any, name: str = "lead") -> dict[str, Any]:
    return dict(
        unit=name,
        recovered=True,
        health=1,
        landing_coalition=2,
        recon_pass=recon_token(s.game, s.flight, s.cp),
    )


def test_red_observer_delivers_only_to_its_own_side(sortie: Any) -> None:
    from game.highcommand.intelligence import Intelligence
    from game.spies.service import Service

    game, cp = sortie.game, sortie.cp
    game.blue = game.red
    game.spy_service = Service(last_turn=game.turn)
    intelligence = Intelligence()
    game.high_command_for = lambda side: NS(intelligence=intelligence)
    sortie.flight.blue = Player.RED
    cp.captured = Player.BLUE
    assert _commit(sortie, _pass(sortie)) == []  # Landed at a hostile field.
    assert not intelligence.reports
    assert _commit(sortie, dict(_pass(sortie), landing_coalition=1)) == []
    assert not game.base_reports
    assert report_for(game, cp, Player.RED) is None
    game.turn += 1
    report = report_for(game, cp, Player.RED)
    assert report and report.squadrons.total == 4 and report.ground.total == 5
    assert report_for(game, cp) is None
    assert all(side == Player.RED for _, side, _ in game.spy_service.news)


def test_report_keeps_based_squadrons_after_their_last_loss(sortie: Any) -> None:
    game, cp = sortie.game, sortie.cp
    cp.squadrons[0].owned_aircraft = 0
    cp.squadrons.append(
        NS(name="Third", aircraft=NS(display_name="Bomber"), owned_aircraft=0)
    )
    _commit(sortie, _pass(sortie))
    game.turn += 1
    cp.squadrons[0].owned_aircraft = 2
    cp.squadrons.pop()
    report = report_for(game, cp)
    assert report and report.squadrons.total == 0
    assert report.squadrons.rows == (("Seventh · MiG", 0), ("Third · Bomber", 0))
    _commit(sortie, _pass(sortie))
    game.turn += 1
    new = report_for(game, cp)
    assert new and new.previous == report
    assert new.squadrons.rows == (("Seventh · MiG", 2),)


def test_new_report_is_a_snapshot_until_another_pass_returns(sortie: Any) -> None:
    game, cp = sortie.game, sortie.cp
    _commit(sortie, _pass(sortie), _pass(sortie, "wing"))
    assert report_for(game, cp) is None
    assert len(game.campaign_notifications.events) == 1
    game.turn += 1
    first = report_for(game, cp)
    assert first and first.squadrons.status(game.turn) == "Current"
    assert first.squadrons.rows == (("Seventh · MiG", 4),)
    assert first.ground.rows == (("Truck", 5),)
    assert (
        report_for(game, Mock(spec=Airfield, id=uuid4(), captured=Player.RED)) is None
    )
    game.base_reports = pickle.loads(pickle.dumps(game.base_reports))
    cp.squadrons[0].owned_aircraft = 1
    cp.base.armor.clear()
    _commit(sortie, dict(_pass(sortie), recovered=False))
    game.turn += 1
    assert report_for(game, cp) == first
    assert first.ground.status(game.turn) == "Stale · 1 turn old"
    game.turn += 2
    assert first.squadrons.status(game.turn) == "Stale · 3 turns old"
    assert report_for(game, cp) == first
    _commit(sortie, _pass(sortie))
    game.turn += 1
    new = report_for(game, cp)
    assert new and new.squadrons.total == 1 and new.ground.total == 0
    assert new.squadrons.age(game.turn) == new.ground.age(game.turn) == 0
    assert new.previous == first
    assert new.squadrons.changes_from(first.squadrons) == [("Seventh · MiG", -3)]
    assert new.ground.changes_from(first.ground) == [("Truck", -5)]
    _commit(sortie, _pass(sortie))
    game.turn += 1
    third = report_for(game, cp)
    assert third and third.previous and third.previous.previous is None
    assert not third.squadrons.changes_from(third.previous.squadrons)
    game.settings.espionage_enabled = False
    assert report_for(game, cp) is None
    game.settings.espionage_enabled = True
    cp.captured = Player.BLUE
    assert report_for(game, cp) is None
    cp.captured = Player.RED
    cp.last_capture_turn = game.turn
    assert report_for(game, cp) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"recovered": False},
        {"crash_time": 12},
        {"ejected": True},
        {"killed": True},
        {"health": 0},
        {"landing_coalition": 1},
        {"recon_pass": True},
        {"recon_pass": "different"},
    ],
)
def test_pass_and_return_must_belong_to_same_surviving_aircraft(
    sortie: Any, changes: dict[str, Any]
) -> None:
    _commit(sortie, dict(_pass(sortie), **changes), dict(unit="wing", recovered=True))
    assert not sortie.game.base_reports
    assert "failed" in sortie.game.campaign_notifications.events[0].title


def test_loss_list_overrides_return_but_wingman_can_succeed(sortie: Any) -> None:
    _commit(sortie, _pass(sortie), lost=True)
    assert not sortie.game.base_reports
    sortie.game.turn += 1
    _commit(sortie, _pass(sortie), _pass(sortie, "wing"), lost=True)
    assert sortie.cp.id in sortie.game.base_reports


@pytest.mark.parametrize("change", ["disabled", "captured", "armed", "opfor"])
def test_only_eligible_flights_deliver_reports(sortie: Any, change: str) -> None:
    if change == "disabled":
        sortie.game.settings.espionage_enabled = False
    if change == "captured":
        sortie.cp.captured = Player.BLUE
    if change == "armed":
        sortie.flight.flight_type = FlightType.ARMED_RECON
    if change == "opfor":
        sortie.flight.blue = Player.RED
    _commit(sortie, _pass(sortie))
    assert not sortie.game.base_reports
    assert not hasattr(sortie.game, "campaign_notifications")


@pytest.mark.parametrize("clear", [False, True])
@pytest.mark.parametrize("side", [Player.BLUE, Player.RED])
def test_generated_telemetry_only_watches_observers_without_workshops(
    sortie: Any, clear: bool, side: Player
) -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    sortie.flight.blue = side
    sortie.cp.captured = side.opponent
    if clear:
        sortie.game.conditions.weather.clouds = None
    mission = Mission(Caucasus())
    generator = LuaGenerator(sortie.game, mission, Mock(), sortie.mapping)
    generator._inject_aircraft_maintenance()
    (trigger,) = mission.triggerrules.triggers
    action = trigger.actions[0]
    assert isinstance(action, DoScript)
    lua.execute(action.text.id)
    config = lua.globals().ESCALATION_AIRCRAFT_MAINTENANCE
    assert set(config.units.values()) == {"lead", "wing"}
    area = config.recon.lead
    assert area.enemy_coalition == (1 if side.is_blue else 2)
    assert area.x == 100 and area.z == -80 and area.radius == 5556
    assert area.ceiling == (False if clear else 1111)
    assert area.token == _pass(sortie)["recon_pass"]
    assert area.base == sortie.cp.name


@pytest.mark.parametrize(
    "clouds,field,expected", [(None, 0, 6000), (1111, 0, 958.6), (800, 900, 1052.4)]
)
def test_recon_route_has_one_flyover_then_a_return(
    sortie: Any,
    monkeypatch: pytest.MonkeyPatch,
    clouds: int | None,
    field: float,
    expected: float,
) -> None:
    from datetime import datetime
    from game.ato.flightplans import recon
    from game.ato.flightplans.waypointbuilder import WaypointBuilder
    from game.utils import meters

    flight = sortie.flight
    flight.is_helo = False
    monkeypatch.setattr(recon, "field_height", lambda _: field)
    flight.coalition = NS(game=sortie.game, player=Player.BLUE)
    flight.package.time_over_target = datetime(2026, 1, 1, 8)
    flight.departure = flight.arrival = NS(position=NS(x=0, y=0))
    flight.divert = None
    sortie.game.conditions.weather.clouds = (
        NS(base=clouds) if clouds is not None else None
    )
    builder = Mock(get_cruise_altitude=meters(6000), nav=WaypointBuilder.nav)
    builder.divert.return_value = None
    builder.nav_path.return_value = []
    monkeypatch.setattr(recon, "WaypointBuilder", lambda _: builder)
    plan = recon.Builder(flight).build()
    point = plan.tot_waypoint
    assert point.position is sortie.cp.position
    assert point.name == "RECON" and point.flyover
    assert point.alt_type == "BARO" and point.alt.meters == pytest.approx(expected)
    assert plan.waypoints[:3] == [
        builder.takeoff.return_value,
        point,
        builder.land.return_value,
    ]
    assert plan.tot_for_waypoint(point) == flight.package.time_over_target


def test_recon_freezes_runway_parking_and_local_transfers(sortie: Any) -> None:
    from game.transfers import TransferOrder
    from game.server.controlpoints.models import _map_symbol
    from game.sidc import Status, StandardIdentity, SymbolSet, UnknownEntity

    cp, game = sortie.cp, sortie.game
    cp.coalition = game.red
    game.red.game = game
    cp.symbol_set_and_entity = (SymbolSet.UNKNOWN, UnknownEntity.UNSPECIFIED)
    cp.standard_identity = StandardIdentity.UNKNOWN
    other = Mock(spec=Airfield)
    other.name = "Other"
    remote = Mock(spec=Airfield)
    remote.name = "Remote"
    truck = Mock(display_name="Truck")
    game.red.transfers = [
        TransferOrder(cp, other, {truck: 3}, Player.RED),
        TransferOrder(remote, cp, {truck: 2}, Player.RED),
        TransferOrder(other, remote, {truck: 1}, Player.RED),
        TransferOrder(other, cp, {truck: 5}, Player.BLUE),
    ]
    cp.runway_status = NS(damaged=True, repair_turns_remaining=2)
    assert _map_symbol(cp)[6] == str(Status.PRESENT)
    _commit(sortie, _pass(sortie))
    game.turn += 1
    game.red.transfers.clear()
    cp.runway_status.damaged = False
    cp.runway_status.repair_turns_remaining = None
    cp.squadrons[0].owned_aircraft = 1
    report = report_for(game, cp)
    assert report and report.airfield and report.transfers
    assert (report.airfield.occupied, report.airfield.free) == (4, 8)
    assert report.airfield.damaged and report.airfield.repair_turns == 2
    assert _map_symbol(cp)[6] == str(Status.PRESENT_DAMAGED)
    assert len(report.transfers) == 2
    assert "Harbour to Other" in report.transfers[0].title
    assert "Remote to Harbour" in report.transfers[1].title
    assert "3 × Truck" in report.transfers[0].description
    _commit(sortie, _pass(sortie))
    game.turn += 1
    latest = report_for(game, cp)
    assert latest and latest.airfield and latest.previous == report
    assert latest.transfers == () and latest.airfield.free == 11
    assert latest.airfield.runway == "Runway operational"
    assert _map_symbol(cp)[6] == str(Status.PRESENT)


def test_new_recon_handles_an_unstarted_repair_and_squadron_relocation(
    sortie: Any,
) -> None:
    cp, game = sortie.cp, sortie.game
    cp.runway_status = NS(damaged=True, repair_turns_remaining=None)
    cp.total_aircraft_parking.return_value = 3
    squadron = cp.squadrons[0]
    squadron.location = cp
    squadron.destination = NS(name="Other")
    game.red.air_wing.iter_squadrons = lambda: [squadron]
    _commit(sortie, _pass(sortie))
    game.turn += 1
    saved = pickle.loads(pickle.dumps(game.base_reports))
    report = saved[cp.id]
    assert "repairs not started" in report.airfield.runway
    assert report.airfield.free == 0 and report.airfield.occupied == 3
    assert len(report.transfers) == 1
    assert "Other" in report.transfers[0].description
    assert "Seventh" in report.transfers[0].title
