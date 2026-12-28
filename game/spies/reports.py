"""Observations are values, never live references to an enemy force."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any
from uuid import UUID

from game.espionage import BaseReport, InventoryReport, planning_fog
from game.spies.service import Agent, Service, is_base, owner, service
from game.squadrons.experience import SaveCompatible
from game.theater.player import Player

if TYPE_CHECKING:
    from game import Game

BASE_STAGES = (
    "Air wing, flight plans, runway and parking",
    "Ground units, transfers and workshop",
    "Connected facilities",
)
COMMAND_STAGES = (
    "Balance, income and control points",
    "Building income and statistics",
    "High Command orders",
)


@dataclass
class Dossier(SaveCompatible):
    name: str
    category: str
    turn: int
    level: int = 0
    active: bool = True
    details: dict[str, tuple[str, ...]] = field(default_factory=dict)
    bases: tuple[tuple[str, float], ...] = ()
    connections: dict[UUID, str] = field(default_factory=dict)
    buildings: tuple[tuple[str, float], ...] = ()
    income: float = 0
    balance: float = 0
    statistics: dict[int, dict[str, float]] = field(default_factory=dict)

    def date(self, turn: int) -> str:
        if self.active:
            return f"Live · Turn {self.turn}"
        age = turn - self.turn
        return f"Turn {self.turn} · {age} turn{'s' if age!=1 else ''} old"


def stages(site: Any) -> tuple[str, ...]:
    if is_base(site):
        return BASE_STAGES
    return (
        COMMAND_STAGES
        if site.category == "commandcenter"
        else ("Site inventory and status",)
    )


def report(game: Game, side: Player, site: Any) -> Dossier | None:
    if not planning_fog(game) or not getattr(game, "spy_service", None):
        return None
    return service(game).reports.get((side, site.id))


def command_report(
    game: Game, side: Player = Player.BLUE, *, minimum: int = 1
) -> Dossier | None:
    network: Service | None = getattr(game, "spy_service", None)
    if not planning_fog(game) or not network:
        return None
    records = [
        d
        for (s, _), d in network.reports.items()
        if s == side and d.category == "commandcenter" and d.level >= minimum
    ]
    return max(records, key=lambda d: (d.turn, d.level)) if records else None


def known_connection(game: Game | None, site: Any) -> str:
    if game is not None and getattr(game, "spy_service", None):
        observations = [
            (d.turn, d.connections[site.id])
            for (side, _), d in service(game).reports.items()
            if side.is_blue and site.id in d.connections
        ]
        if observations:
            return max(observations)[1]
    return "Base unknown"


def command_history(game: Game, metric: str) -> dict[int, float]:
    if not planning_fog(game) or not getattr(game, "spy_service", None):
        return {}
    return {
        turn: values[metric]
        for (side, _), d in service(game).reports.items()
        if side.is_blue
        for turn, values in d.statistics.items()
        if metric in values
    }


def _observe_base(game: Game, side: Player, cp: Any, d: Dossier) -> None:
    from game.aircraftmaintenance import base_jobs

    reports = (
        game.base_reports
        if side.is_blue
        else game.high_command_for(side).intelligence.reports
    )
    old = reports.get(cp.id)
    if (
        old
        and cp.last_capture_turn is not None
        and cp.last_capture_turn >= old.squadrons.turn
    ):
        old = None
    current = BaseReport.observe(game, cp, game.turn, source="Spy")
    if d.level < 2:
        # Keep older recon ground reports at their original age.
        current = replace(
            current,
            ground=old.ground if old else InventoryReport(game.turn, "Unknown", ()),
            transfers=old.transfers if old else None,
        )
    if old:
        previous = (
            old.previous
            if old.squadrons.turn == game.turn
            else replace(old, previous=None)
        )
        current = replace(current, previous=previous)
    reports[cp.id] = current
    flights = []
    for package in game.ato_for(side.opponent).packages:
        for flight in package.flights:
            if cp in (flight.departure, flight.arrival):
                flights.append(
                    f"{package.time_over_target:%H:%M} TOT · {flight.count}× {flight.unit_type.display_name} · {flight.flight_type.value} on {package.target.name} · {flight.departure.name} → {flight.arrival.name}"
                )
    d.details["Flight plans"] = tuple(sorted(flights))
    if d.level >= 2:
        d.details["Workshop"] = tuple(
            f"{sq.name} · {sq.aircraft.display_name} · admitted on turn {job.admitted_turn}"
            for sq, job in base_jobs(game, cp)
        )
    if d.level >= 3:
        d.connections = {
            o.id: cp.name
            for o in cp.ground_objects
            if o.category in {"factory", "ammo", "motorpool", "ware", "fuel"}
        }
        d.details["Connected facilities"] = tuple(
            sorted(
                f"{o.obj_name} · {o.category} · {'destroyed' if o.is_dead else 'operational'}"
                for o in cp.ground_objects
                if o.category in {"factory", "ammo", "motorpool", "ware", "fuel"}
            )
        )


def _observe_command(game: Game, enemy: Player, d: Dossier) -> None:
    from game.income import Income

    income = Income(game, enemy)
    d.balance = game.coalition_for(enemy).budget
    d.income = income.total
    d.bases = tuple(
        sorted(
            (cp.name, cp.income_per_turn * income.multiplier)
            for cp in game.theater.control_points_for(enemy)
        )
    )
    d.details["Economy"] = (
        f"Balance ${d.balance:g}M · income ${d.income:g}M · {len(d.bases)} bases",
    )
    if d.level >= 2:
        d.buildings = tuple(
            sorted((b.name, b.income * income.multiplier) for b in income.buildings)
        )
        data = game.game_stats.data_per_turn
        if data:
            snapshot = data[-1].enemy_units if enemy.is_red else data[-1].allied_units
            d.statistics[game.turn] = {
                k: v for k, v in vars(snapshot).items() if isinstance(v, (int, float))
            }
    if d.level >= 3:
        d.details["High Command"] = tuple(
            f"{o.objective} · {o.turns_left(game.turn)} turns left · {o.prize.line if o.prize else 'No prize'}"
            for o in game.high_command_for(enemy).orders
        )


def _observe_site(game: Game, site: Any, d: Dossier) -> None:
    units = Counter(
        str(u.unit_type or u.name or u.type.name) for u in site.units if u.alive
    )
    d.details["Site inventory"] = tuple(
        f"{n}× {kind}" for kind, n in sorted(units.items())
    )
    cp = site.control_point
    d.connections = {site.id: cp.name}
    d.details["Site status"] = (
        f"{cp.name} · {site.category} · {'destroyed' if site.is_dead else 'operational'}",
    )
    if site.is_iads:
        network = game.theater.iads_network
        status = network.state_map.status_for(site)
        if status:
            d.details["Network"] = (status.state.value,) + tuple(
                sorted(
                    {
                        g.ground_object.name
                        for node in network.nodes
                        if node.group.ground_object == site
                        for g in network.effective_connections(node).values()
                    }
                )
            )


def refresh(game: Game, side: Player, site: Any, d: Dossier) -> None:
    if not d.active or not d.level or owner(site) != side.opponent:
        return
    d.turn = game.turn
    if is_base(site):
        _observe_base(game, side, site, d)
    elif site.category == "commandcenter":
        _observe_command(game, side.opponent, d)
    else:
        _observe_site(game, site, d)


def refresh_live(game: Game, recipient: Player | None = None) -> None:
    from game.spies.service import sites

    if not planning_fog(game) or not getattr(game, "spy_service", None):
        return
    locations = sites(game)
    network = service(game)
    for (side, key), d in network.reports.items():
        if recipient is not None and side != recipient:
            continue
        d.active = bool(
            key in locations
            and owner(locations[key]) == side.opponent
            and network.at(side, key)
        )
        if d.active:
            refresh(game, side, locations[key], d)


def leave(game: Game, side: Player, key: UUID | None) -> None:
    if key is None:
        return
    network = service(game)
    dossier = network.reports.get((side, key))
    if dossier and not network.at(side, key):
        dossier.active = False


def discover(game: Game, site: Any, agent: Agent) -> None:
    network = service(game)
    key = (agent.side, site.id)
    d = network.reports.get(key)
    if d is None:
        d = Dossier(site.name, "base" if is_base(site) else site.category, game.turn)
        network.reports[key] = d
    d.active = True
    steps = stages(site)
    if d.level < len(steps):
        network.notify(
            game, agent.side, f"{site.name} · {steps[d.level]} revealed.", site, agent
        )
        d.level += 1
        if not agent.pilot:
            agent.xp += 25
