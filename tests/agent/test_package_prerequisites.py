"""The OPFOR API edits the same dependency graph as the package dialog."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from game.agent import planner, schemas, service, views
from game.ato.airtaaskingorder import AirTaskingOrder
from game.ato.flighttype import FlightType
from game.ato.package import Package
from game.data.units import UnitClass
from game.db import Database
from game.theater.player import Player
from game.theater.theatergroundobject import SamGroundObject

NOW = datetime(2030, 6, 2, 9)


class _Plan:
    def __init__(self, package: Package) -> None:
        self.package = package
        self.tot_offset = timedelta()

    @property
    def tot(self) -> datetime:
        return self.package.time_over_target + self.tot_offset

    def minimum_duration_from_start_to_tot(self) -> timedelta:
        return timedelta(minutes=5)

    def takeoff_time(self) -> datetime:
        return self.tot - self.minimum_duration_from_start_to_tot()


class _Flight:
    def __init__(self, package: Package, role: FlightType, coalition: Any) -> None:
        self.id = uuid4()
        self.package = package
        self.flight_type = role
        self.flight_plan = _Plan(package)
        self.coalition = coalition
        self.state = SimpleNamespace(is_waiting_for_start=True)
        self.custom_name = "Test"
        self.squadron = SimpleNamespace(name="Test Squadron")
        self.arrival = SimpleNamespace(is_offmap=False)
        self.departure = SimpleNamespace(name="Test Airfield")
        self.unit_type = SimpleNamespace(display_name="Test Aircraft")
        self.count = 2
        self.client_count = 0
        self.missing_pilots: list[Any] = []
        self.start_type = "Cold"
        self.cargo = None
        self.returned = False

    def return_pilots_and_aircraft(self) -> None:
        self.returned = True

    def label_formation_waypoints(self) -> None:
        pass


class _Scenario:
    def __init__(self) -> None:
        self.db: Database[Any] = Database()
        self.red = SimpleNamespace(ato=AirTaskingOrder(), player=Player.RED)
        self.blue = SimpleNamespace(ato=AirTaskingOrder(), player=Player.BLUE)
        self.game: Any = SimpleNamespace(
            coalition_for=lambda player: (
                self.blue if player is Player.BLUE else self.red
            ),
            db=SimpleNamespace(flights=self.db),
            conditions=SimpleNamespace(start_time=NOW),
            settings=SimpleNamespace(
                desired_player_mission_duration=timedelta(hours=2)
            ),
            theater=object(),
            turn=3,
            opfor_ai_orders_turn=None,
        )
        self.source = self.package("Source", 20)
        self.follow = self.package("Follow", 40)
        self.provider = self.flight(self.source, FlightType.SEAD)
        self.member = self.flight(self.follow, FlightType.STRIKE)

    def package(
        self, name: str, minute: int, *, blue: bool = False, committed: bool = True
    ) -> Package:
        target: Any = object.__new__(SamGroundObject)
        target.name = name
        target.category = "aa"
        target.groups = [
            SimpleNamespace(
                units=[
                    SimpleNamespace(
                        id=1,
                        alive=True,
                        unit_type=SimpleNamespace(unit_class=UnitClass.TRACK_RADAR),
                    )
                ]
            )
        ]
        package = Package(target, self.db)
        package.time_over_target = NOW + timedelta(minutes=minute)
        if committed:
            (self.blue if blue else self.red).ato.add_package(package)
        return package

    def flight(self, package: Package, role: FlightType, *, blue: bool = False) -> Any:
        flight = _Flight(package, role, self.blue if blue else self.red)
        package.flights.append(flight)  # type: ignore[arg-type]
        self.db.add(flight.id, flight)
        return flight


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch) -> _Scenario:
    scenario = _Scenario()
    monkeypatch.setattr(views, "idle_flyable_total", lambda *_: 0)
    return scenario


def _set(state: _Scenario, ids: list[Any], index: int = 1) -> schemas.OpResult:
    return planner.set_package_prerequisites(state.game, "red", index, ids)


@pytest.mark.parametrize("name", ["GPS Jammer (Red)", "EWR 55G6"])
def test_dead_site_prerequisite(state: _Scenario, name: str) -> None:
    from game.dcs.groundunittype import GroundUnitType

    target: Any = state.source.target
    target.groups[0].units[0].unit_type = GroundUnitType.named(name)
    assert not _set(state, [state.provider.id]).ok  # SEAD
    state.provider.flight_type = FlightType.DEAD
    assert _set(state, [state.provider.id]).ok
    assert state.follow.prerequisite_flights == [state.provider.id]


def test_replace_read_and_clear_prerequisites(state: _Scenario) -> None:
    other = state.package("Other", 10)
    sweep = state.flight(other, FlightType.SWEEP)
    assert _set(state, [state.provider.id, str(sweep.id)]).ok
    assert state.follow.prerequisite_flights == [state.provider.id, sweep.id]
    view = views.build_package(1, state.follow)
    assert view.model_dump(mode="json")["prerequisite_flight_ids"] == [
        str(state.provider.id),
        str(sweep.id),
    ]
    assert _set(state, [sweep.id]).ok
    assert state.follow.prerequisite_flights == [sweep.id]
    assert _set(state, []).ok
    assert state.follow.prerequisite_flights == []


@pytest.mark.parametrize(
    "bad", ["duplicate", "missing", "malformed", "own", "role", "blue", "radar"]
)
def test_invalid_replacement_preserves_old_links(state: _Scenario, bad: str) -> None:
    assert _set(state, [state.provider.id]).ok
    if bad == "duplicate":
        ids = [state.provider.id, str(state.provider.id)]
    elif bad == "missing":
        ids = [uuid4()]
    elif bad == "malformed":
        ids = ["not-a-uuid"]
    elif bad == "own":
        ids = [state.flight(state.follow, FlightType.SWEEP).id]
    elif bad == "role":
        ids = [state.flight(state.source, FlightType.STRIKE).id]
    elif bad == "blue":
        enemy = state.package("Human", 10, blue=True)
        ids = [state.flight(enemy, FlightType.DEAD, blue=True).id]
    else:
        no_radar = state.package("No Radar", 10)
        no_radar.target.groups = []  # type: ignore[attr-defined]
        ids = [state.flight(no_radar, FlightType.DEAD).id]
    original_time = state.follow.time_over_target
    assert not _set(state, ids).ok
    assert state.follow.prerequisite_flights == [state.provider.id]
    assert state.follow.time_over_target == original_time


def test_cycle_rejected_without_changing_either_package(state: _Scenario) -> None:
    assert _set(state, [state.provider.id]).ok
    reverse = state.flight(state.follow, FlightType.SWEEP)
    result = _set(state, [reverse.id], index=0)
    assert not result.ok and "Circular" in (result.error or "")
    assert state.source.prerequisite_flights == []
    assert state.follow.prerequisite_flights == [state.provider.id]


def test_dependency_requires_strictly_later_flight_tot(state: _Scenario) -> None:
    state.member.flight_plan.tot_offset = timedelta(minutes=-20)
    result = _set(state, [state.provider.id])
    assert not result.ok and "later" in (result.error or "")
    assert state.follow.prerequisite_flights == []
    assert state.follow.time_over_target == NOW + timedelta(minutes=40)


def test_started_package_cannot_replace_or_clear_dependencies(state: _Scenario) -> None:
    assert _set(state, [state.provider.id]).ok
    state.member.state.is_waiting_for_start = False
    assert not _set(state, []).ok
    assert state.follow.prerequisite_flights == [state.provider.id]


@pytest.mark.parametrize("index", [-1, 2])
def test_unknown_package_index_is_refused(state: _Scenario, index: int) -> None:
    assert not _set(state, [state.provider.id], index=index).ok


@pytest.mark.parametrize("index,minute", [(0, 45), (1, 20)])
def test_tot_edits_preserve_dependency_order_atomically(
    state: _Scenario, index: int, minute: int
) -> None:
    assert _set(state, [state.provider.id]).ok
    package = state.red.ato.packages[index]
    package.auto_asap = True
    original = package.time_over_target
    result = planner.set_package_tot(state.game, "red", index, minute)
    assert not result.ok
    assert package.time_over_target == original
    assert package.auto_asap
    assert state.follow.prerequisite_flights == [state.provider.id]


def test_reset_to_asap_respects_existing_prerequisite(state: _Scenario) -> None:
    assert _set(state, [state.provider.id]).ok
    assert planner.set_package_tot(state.game, "red", 1, None).ok
    assert state.follow.time_over_target == NOW + timedelta(minutes=21)
    assert state.follow.auto_asap
    assert state.follow.prerequisite_flights == [state.provider.id]


@pytest.mark.parametrize("provider,minutes", [(True, 20), (False, -20)])
def test_offset_edits_validate_both_ends_and_restore_on_conflict(
    state: _Scenario, provider: bool, minutes: int
) -> None:
    assert _set(state, [state.provider.id]).ok
    flight = state.provider if provider else state.member
    original_tot = flight.package.time_over_target
    original_auto = flight.package.auto_asap
    result = planner.set_flight_tot_offset(state.game, "red", str(flight.id), minutes)
    assert not result.ok
    assert flight.flight_plan.tot_offset == timedelta()
    assert flight.package.time_over_target == original_tot
    assert flight.package.auto_asap == original_auto


def test_valid_timing_edits_keep_links(state: _Scenario) -> None:
    assert _set(state, [state.provider.id]).ok
    assert planner.set_package_tot(state.game, "red", 1, 50).ok
    assert planner.set_flight_tot_offset(state.game, "red", str(state.member.id), -5).ok
    assert state.member.flight_plan.tot == NOW + timedelta(minutes=45)
    assert state.follow.prerequisite_flights == [state.provider.id]


def test_validate_reports_dependency_errors_as_hard_issues(state: _Scenario) -> None:
    state.follow.prerequisite_flights = [state.provider.id]
    state.member.flight_plan.tot_offset = timedelta(minutes=-20)
    result = planner.validate_plan(state.game, "red")
    assert not result.ok
    assert any("later" in issue for issue in result.issues or [])
    assert state.follow.prerequisite_flights == [state.provider.id]


def test_deleting_provider_only_removes_its_links(state: _Scenario) -> None:
    other = state.package("Other", 10)
    keep = state.flight(other, FlightType.DEAD)
    assert _set(state, [state.provider.id, keep.id]).ok
    original = state.follow.time_over_target
    assert planner.delete_package(state.game, "red", 0).ok
    assert state.follow.prerequisite_flights == [keep.id]
    assert state.follow.time_over_target == original
    assert state.provider.returned


def _stub_plan(
    monkeypatch: pytest.MonkeyPatch, state: _Scenario
) -> tuple[Package, Any]:
    candidate = state.package("Candidate", 30, committed=False)
    member = state.flight(candidate, FlightType.STRIKE)
    monkeypatch.setattr(planner, "resolve_target", lambda *_: candidate.target)
    monkeypatch.setattr(planner, "_diagnose_flights", lambda *_: [(0, "Strike", None)])
    monkeypatch.setattr(planner, "_clamped_count", lambda *_: 2)
    monkeypatch.setattr(
        planner,
        "PackageFulfiller",
        lambda *_: SimpleNamespace(plan_mission=lambda *_, **__: candidate),
    )
    return candidate, member


@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize("offset,valid", [(-15, False), (-5, True)])
def test_create_and_preview_validate_real_offsets_and_roll_back(
    state: _Scenario,
    monkeypatch: pytest.MonkeyPatch,
    preview: bool,
    offset: int,
    valid: bool,
) -> None:
    candidate, member = _stub_plan(monkeypatch, state)
    spec = schemas.PackageSpec(
        target_id="candidate",
        flights=[schemas.FlightSpec(task="STRIKE", tot_offset_min=offset)],
        tot_minutes=30,
        prerequisite_flight_ids=[state.provider.id],
    )
    before = list(state.red.ato.packages)
    result: schemas.CreateResult | schemas.EvaluateResult
    if preview:
        result = planner.evaluate_package(state.game, "red", spec)
    else:
        (result,) = planner.create_packages(state.game, "red", [spec])
    assert result.ok is valid, result.error
    assert member.flight_plan.tot_offset == timedelta(minutes=offset)
    assert state.source.time_over_target == NOW + timedelta(minutes=20)
    assert state.follow.time_over_target == NOW + timedelta(minutes=40)
    if preview or not valid:
        assert state.red.ato.packages == before
        assert member.returned
        assert member.id not in state.db.objects
    else:
        assert state.red.ato.packages == [*before, candidate]
        assert candidate.prerequisite_flights == [state.provider.id]
        assert not member.returned


def test_service_refuses_blue_and_records_successful_dependency_orders(
    state: _Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "_require_game", lambda: state.game)
    with pytest.raises(service.SideNotAllowedError):
        service.set_package_prerequisites("blue", 1, [state.provider.id])
    assert state.game.opfor_ai_orders_turn is None
    assert service.set_package_prerequisites("red", 1, [state.provider.id]).ok
    assert state.game.opfor_ai_orders_turn == state.game.turn
