"""What the player can see while planning, independent of mission visibility."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Iterator
from uuid import UUID

from game.theater.player import Player

if TYPE_CHECKING:
    from game import Game
    from game.ato import Flight
    from game.coalition import Coalition
    from game.debriefing import Debriefing
    from game.theater import ControlPoint, TheaterGroundObject

RECON_RADIUS_NM = 3


def planning_fog(game: Game | None) -> bool:
    return getattr(getattr(game, "settings", None), "espionage_enabled", False) is True


def visible_coalitions(game: Game) -> Iterator[Coalition]:
    if planning_fog(game):
        yield game.blue
    else:
        yield from game.coalitions


def hidden_inventory(game: Game | None, tgo: TheaterGroundObject) -> bool:
    """Keep the objective on the map without listing the vehicles parked there."""
    return (
        planning_fog(game)
        and tgo.category in ("armor", "motorpool")
        and tgo.control_point.captured.is_red
    )


def reported_base_name(game: Game | None, tgo: TheaterGroundObject) -> str:
    """Reconnaissance does not establish which base a facility supports."""
    if (
        planning_fog(game)
        and tgo.category in ("factory", "ammo", "motorpool", "ware")
        and tgo.control_point.captured.is_red
    ):
        from game.spies.reports import known_connection

        return known_connection(game, tgo)
    return tgo.control_point.name


def flight_visible(game: Game | None, flight: Flight) -> bool:
    return not planning_fog(game) or flight.blue.is_blue


def visible_flight_by_id(game: Game, flight_id: UUID) -> Flight | None:
    try:
        flight = game.db.flights.get(flight_id)
    except KeyError:
        return None
    return flight if flight is not None and flight_visible(game, flight) else None


@dataclass(frozen=True)
class InventoryReport:
    """A dated observation, independent of the current inventory at the base."""

    turn: int
    source: str
    rows: tuple[tuple[str, int], ...]

    @property
    def total(self) -> int:
        return sum(count for _, count in self.rows)

    def changes_from(self, previous: InventoryReport) -> list[tuple[str, int]]:
        before = Counter(dict(previous.rows))
        after = Counter(dict(self.rows))
        return [
            (name, after[name] - before[name])
            for name in sorted(before.keys() | after.keys())
            if before[name] != after[name]
        ]

    def age(self, turn: int) -> int:
        return turn - self.turn

    def status(self, turn: int) -> str:
        age = self.age(turn)
        if not age:
            return "Current"
        return f"Stale · {age} turn{'s' if age != 1 else ''} old"


@dataclass(frozen=True)
class AirfieldReport:
    damaged: bool | None
    repair_turns: int | None
    occupied: int
    free: int

    @property
    def runway(self) -> str:
        if self.damaged is None:
            return "No runway"
        if not self.damaged:
            return "Runway operational"
        if self.repair_turns is None:
            return "Runway damaged · repairs not started"
        unit = "turn" if self.repair_turns == 1 else "turns"
        return f"Runway damaged · {self.repair_turns} {unit} to repair"

    @property
    def parking(self) -> str:
        return f"Parking {self.occupied} occupied · {self.free} free"


@dataclass(frozen=True)
class TransferObservation:
    title: str
    description: str


def _transfers(game: Game, cp: ControlPoint) -> Iterator[TransferObservation]:
    """Keep only the orders touching this base. Never retain a live order."""
    from game.groundmovement.report import destination_label, movement_reports

    owner = game.red if cp.captured.is_red else game.blue
    for order in owner.transfers:
        if order.completed or order.player != cp.captured:
            continue
        if cp not in (order.origin, order.destination, order.position) and (
            order.transport is None or order.next_stop != cp
        ):
            continue
        units = ", ".join(
            f"{count} × {unit.display_name}"
            for unit, count in order.units.items()
            if count
        )
        yield TransferObservation(str(order), f"{units} · {order.description}")
    for squadron in owner.air_wing.iter_squadrons():
        if squadron.destination is not None and cp in (
            squadron.location,
            squadron.destination,
        ):
            yield TransferObservation(
                f"{squadron.name} · {squadron.owned_aircraft} × {squadron.aircraft.display_name}",
                f"{squadron.location.name} → {squadron.destination.name}",
            )
    sources = {obj.id: obj.name for obj in cp.ground_objects}
    sources[cp.id] = cp.name
    for movement in movement_reports(game, None, cp.captured, active_only=True):
        if (
            movement.source_id not in sources
            and movement.destination.target_id != cp.id
        ):
            continue
        detachment = game.db.tgos.get(movement.detachment_id)
        remaining = movement.surviving_units
        count = movement.original_units if remaining is None else remaining
        yield TransferObservation(
            f"{count} units · {detachment.name}",
            f"{sources.get(movement.source_id, 'Inbound')} → "
            f"{destination_label(game, movement.destination)} · {movement.status}",
        )


@dataclass(frozen=True)
class BaseReport:
    squadrons: InventoryReport
    ground: InventoryReport
    previous: BaseReport | None = None
    # Older reports did not record these fields. An empty tuple means a
    # confirmed absence of transfers, whereas None means no observation.
    airfield: AirfieldReport | None = None
    transfers: tuple[TransferObservation, ...] | None = None

    @classmethod
    def observe(
        cls, game: Game, cp: ControlPoint, turn: int, *, source: str = "Reconnaissance"
    ) -> BaseReport:
        from game.theater import ParkingType

        aircraft: Counter[str] = Counter()
        ground: Counter[str] = Counter()
        for squadron in cp.squadrons:
            # A squadron can remain based here after losing its last aircraft.
            name = f"{squadron.name} · {squadron.aircraft.display_name}"
            aircraft[name] += squadron.owned_aircraft
        for unit, count in cp.base.armor.items():
            if count > 0:
                ground[unit.display_name] += count
        status = cp.runway_status if cp.runway_is_destroyable else None
        capacity = cp.total_aircraft_parking(
            ParkingType(fixed_wing=True, fixed_wing_stol=True, rotary_wing=True)
        )
        occupied = min(capacity, sum(aircraft.values()))
        return cls(
            InventoryReport(turn, source, tuple(sorted(aircraft.items()))),
            InventoryReport(turn, source, tuple(sorted(ground.items()))),
            airfield=AirfieldReport(
                status.damaged if status else None,
                status.repair_turns_remaining if status else None,
                occupied,
                capacity - occupied,
            ),
            transfers=tuple(_transfers(game, cp)),
        )


def reports_for(game: Game, side: Player) -> dict[UUID, BaseReport]:
    if side.is_blue:
        return game.base_reports
    return game.high_command_for(side).intelligence.reports


def report_for(
    game: Game | None, cp: ControlPoint, side: Player = Player.BLUE
) -> BaseReport | None:
    if game is None or not planning_fog(game) or cp.captured != side.opponent:
        return None
    report = reports_for(game, side).get(cp.id)
    if report is None or report.squadrons.turn > game.turn:
        return None
    captured = cp.last_capture_turn
    if captured is not None and captured >= report.squadrons.turn:
        return None
    return report


def recon_token(game: Game, flight: Flight, cp: ControlPoint) -> str:
    return f"{game.turn}:{flight.id}:{cp.id}"


def commit_recon(game: Game, debriefing: Debriefing) -> None:
    """Deliver one report per base from surviving observers, after losses and captures."""
    from game.ato import FlightType
    from game.notifications import CampaignNotice, post
    from game.theater import ControlPoint

    if not planning_fog(game):
        return
    state = debriefing.state_data
    lost = set(state.killed_aircraft)
    outcomes: dict[ControlPoint, str] = {}
    for name, aircraft in debriefing.unit_map.aircraft.items():
        flight = aircraft.flight
        if flight.flight_type is not FlightType.RECON or flight.blue.is_neutral:
            continue
        cp = flight.package.target
        if not isinstance(cp, ControlPoint) or cp.captured != flight.blue.opponent:
            continue
        outcomes.setdefault(
            cp, "No pass recorded within the observation area below cloud."
        )
        recovery = state.aircraft_damage.get(name)
        if recovery is None or recovery.recon_pass != recon_token(game, flight, cp):
            continue
        if (
            not recovery.recovered
            or recovery.crashed
            or recovery.killed
            or recovery.ejected
            or name in lost
            or recovery.landing_coalition == (1 if flight.blue.is_blue else 2)
            or recovery.health == 0
        ):
            if outcomes[cp]:
                outcomes[cp] = (
                    "A pass was recorded, but the observer did not return safely."
                )
            continue
        outcomes[cp] = ""

    delivery = game.turn + 1
    debriefing.recon_reports = []
    for base, reason in outcomes.items():
        side = base.captured.opponent
        if not reason:
            previous = report_for(game, base, side)
            report = BaseReport.observe(game, base, delivery)
            if previous is not None:
                # Keep two observations. Never compare a report with live inventory.
                report = replace(report, previous=replace(previous, previous=None))
            reports_for(game, side)[base.id] = report
        if side.is_red:
            from game.spies.service import service

            service(game).record_news(
                delivery,
                side,
                f"Reconnaissance at {base.name}: {reason or 'Report delivered.'}",
            )
            continue
        if not reason:
            debriefing.recon_reports.append(
                (base.name, report.squadrons.total, report.ground.total)
            )
        post(
            game,
            CampaignNotice(
                f"recon:{base.id}:{delivery}",
                "espionage",
                f"{base.name} · "
                + ("Reconnaissance failed" if reason else "Reconnaissance report"),
                reason
                or "New squadron and ground unit counts available in the base Intel tab.",
                delivery,
                "base",
                str(base.id),
            ),
        )
