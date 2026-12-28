"""Dated site observations and turn-limited access to the opposing air plan."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any, Iterator
from uuid import UUID

from game.espionage import BaseReport, planning_fog, report_for
from game.squadrons.experience import SaveCompatible

if TYPE_CHECKING:
    from game import Game
    from game.theater import ControlPoint, Player
    from game.theater.iadsnetwork.iadsnetwork import IadsNetworkNode


@dataclass
class Intelligence(SaveCompatible):
    # The player's reports use game.base_reports, shared with reconnaissance flights.
    reports: dict[UUID, BaseReport] = field(default_factory=dict)
    network_turn: int | None = None
    network: tuple[tuple[str, str, str, str], ...] = ()
    plan_turn: int | None = None
    limit: int | None = None


def enemy_nodes(game: Game, side: Player) -> Iterator[IadsNetworkNode]:
    for node in game.theater.iads_network.nodes:
        if (
            node.group.ground_object.control_point.captured == side.opponent
            and not node.is_empty_site
        ):
            yield node


def network_report(game: Game, side: Player) -> tuple[tuple[str, str, str, str], ...]:
    network = game.theater.iads_network
    lines = []
    for node in enemy_nodes(game, side):
        site = node.group.ground_object
        status = network.state_map.status_for(site)
        links = sorted(
            {
                f"{group.ground_object.name} ({group.iads_role.value})"
                for group in network.effective_connections(node).values()
                if group.ground_object.control_point.captured == side.opponent
            }
        )
        lines.append(
            (
                site.name,
                node.group.iads_role.value,
                status.state.value if status else "Unknown",
                ", ".join(links),
            )
        )
    return tuple(sorted(lines))


def _previous(game: Game, side: Player, cp: ControlPoint) -> BaseReport | None:
    if side.is_blue:
        return report_for(game, cp)
    report = game.high_command_for(side).intelligence.reports.get(cp.id)
    if (
        report
        and cp.last_capture_turn is not None
        and cp.last_capture_turn >= report.squadrons.turn
    ):
        return None
    return report


def report_targets(game: Game, side: Player) -> Iterator[ControlPoint]:
    if not planning_fog(game):
        return
    for cp in game.theater.control_points_for(side.opponent):
        if cp.last_capture_turn is not None and cp.last_capture_turn >= game.turn:
            continue
        previous = _previous(game, side, cp)
        if previous is None or previous.squadrons.turn < game.turn:
            yield cp


def observe(game: Game, side: Player, cp: ControlPoint) -> None:
    previous = _previous(game, side, cp)
    report = BaseReport.observe(game, cp, game.turn, source="High Command")
    reports = (
        game.base_reports
        if side.is_blue
        else game.high_command_for(side).intelligence.reports
    )
    reports[cp.id] = replace(
        report, previous=replace(previous, previous=None) if previous else None
    )


def air_plan(game: Game, side: Player) -> list[tuple[str, str, str, str]]:
    intel = game.high_command_for(side).intelligence
    if not planning_fog(game) or intel.plan_turn != game.turn:
        return []
    packages = [p for p in game.ato_for(side.opponent).packages if p.flights]
    rows = []
    for package in sorted(packages, key=lambda p: p.time_over_target)[: intel.limit]:
        rows.append(
            (
                package.target.name,
                package.time_over_target.strftime("%H:%M:%S"),
                ", ".join(
                    f"{f.count}× {f.unit_type.display_name} ({f.flight_type.value})"
                    for f in package.flights
                ),
                ", ".join(sorted({f.departure.name for f in package.flights})),
            )
        )
    return rows


def intelligence_view(game: Game, side: Player) -> dict[str, Any]:
    if not planning_fog(game):
        return {}
    intel = game.high_command_for(side).intelligence
    result: dict[str, Any] = {}
    network = getattr(game, "spy_service", None)
    if network is not None:
        from game.spies.reports import refresh_live

        refresh_live(game, side)
        dossiers = [
            dict(
                site=d.name,
                turn=d.turn,
                live=d.active,
                details=d.details,
                bases=d.bases,
                buildings=d.buildings,
                statistics=d.statistics,
            )
            for (recipient, _), d in network.reports.items()
            if recipient == side
        ]
        if dossiers:
            result["agent_reports"] = dossiers
    if intel.network_turn is not None:
        result["sigint"] = {"turn": intel.network_turn, "sites": intel.network}
    if intel.plan_turn == game.turn:
        result["enemy_plan"] = {"turn": game.turn, "packages": air_plan(game, side)}
    reports = game.base_reports if side.is_blue else intel.reports
    if reports:
        observations = {
            cp.name: asdict(report)
            for cp in game.theater.control_points_for(side.opponent)
            if (report := _previous(game, side, cp)) is not None
            and report.squadrons.source in ("High Command", "Spy")
        }
        if observations:
            result["reports"] = observations
    return result
