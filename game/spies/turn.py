"""Resolve each operation once on entry to a new campaign turn."""

from __future__ import annotations

import math
import logging
import random
from typing import Any, TYPE_CHECKING

from game.ato.flighttype import FlightType
from game.espionage import planning_fog
from game.groundmovement.airfields import runway_clearances
from game.spies.air import radius_nm
from game.spies.reports import discover, leave, refresh_live
from game.spies.service import (
    CAP,
    Agent,
    Service,
    budgets,
    is_base,
    move,
    offset,
    owner,
    point,
    service,
    sites,
)
from game.theater.player import Player

if TYPE_CHECKING:
    from game import Game
    from game.squadrons.squadron import Squadron
    from game.squadrons.pilot import Pilot
    from game.sim.gameupdateevents import GameUpdateEvents


def difficulty(site: Any) -> int:
    if is_base(site):
        return 2 if site.is_fob else 3
    if site.category in ("fob", "farp"):
        return 2
    if site.category == "commandcenter":
        return 4
    return 1 if site.is_iads else 0


def defenders(network: Service, site: Any) -> list[Agent]:
    return network.at(owner(site), site.id)[:CAP]


def chances(agent: Agent, site: Any, guards: list[Agent]) -> tuple[int, int]:
    """Integer percentages for exposure and progress. The rest holds position."""
    security = sum(4 + 2 * a.skill for a in guards[:CAP])
    difficulty_points = difficulty(site)
    caught = max(1, 4 + 2 * difficulty_points + security - 2 * agent.skill)
    progress = min(
        100 - caught, max(10, 72 + 7 * agent.skill - 9 * difficulty_points - security)
    )
    return caught, progress


def traitor(squadron: Squadron, pilot: Pilot) -> bool:
    """An existing defector stays undercover instead of deserting again."""
    from game.dcs.skills import SKILL_LADDER

    if (
        not getattr(squadron.settings, "espionage_enabled", False)
        or pilot.player
        or pilot.loan_until is not None
    ):
        return False
    game = squadron.coalition.game
    network = service(game)
    if any(a.pilot == pilot.id for a in network.agents):
        return True
    cp = squadron.location
    side = squadron.player.opponent
    if (
        cp.is_fleet
        or cp.is_invisible
        or cp.captured != squadron.player
        or network.reserved(side, cp.id) >= CAP
    ):
        return False
    if random.random() >= 0.25:
        return False
    skill = SKILL_LADDER.index(squadron.pilot_skill(pilot))
    agent = network.recruit(side, cp, skill, pilot.id)
    network.notify(
        game, side, f"A pilot at {cp.name} is passing us intelligence.", cp, agent
    )
    return True


def _informants(game: Game, network: Service) -> dict[Any, tuple[Any, Any]]:
    if not any(a.pilot for a in network.agents):
        return {}
    return {
        p.id: (sq, p)
        for c in game.coalitions
        for sq in c.air_wing.iter_squadrons()
        for p in sq.living_pilots
    }


def resolve(
    game: Game, agent: Agent, site: Any, roll: int, crew: dict[Any, tuple[Any, Any]]
) -> None:
    from game.squadrons.pilot import PilotStatus

    network = service(game)
    guards = defenders(network, site)
    caught, progress = chances(agent, site, guards)
    if roll <= caught:
        if agent.pilot:
            sq, pilot = crew[agent.pilot]
            sq.discharge(pilot)
            pilot.status = PilotStatus.TraitorJailed
            network.agents.remove(agent)
            for guard in guards:
                guard.xp += 50
            network.notify(
                game,
                owner(site),
                f"Traitor jailed at {site.name} · {pilot.name}.",
                site,
                agent,
            )
            network.notify(
                game,
                agent.side,
                f"Our informant at {site.name} has been jailed.",
                site,
                agent,
            )
        else:
            agent.extraction = game.turn
            agent.position = offset(game, site, 5)
            network.notify(
                game,
                agent.side,
                f"Exposed at {site.name}. Plan {FlightType.AGENT_EXFILTRATION} this turn. "
                f"Land a helicopter within {radius_nm(recovery=True)} nm of the orange smoke.",
                site,
                agent,
            )
            network.notify(
                game,
                owner(site),
                f"Enemy spy detected at {site.name}. Capture pending next turn.",
                site,
                agent,
            )
        leave(game, agent.side, site.id)
    elif roll > 100 - progress:
        discover(game, site, agent)


def _red_orders(game: Game, network: Service, locations: dict[Any, Any]) -> None:
    from game.spies.air import schedule, transports

    # Give the opposing commander an extraction attempt even without an external planner.
    for a in network.agents:
        if a.side.is_red and a.extraction == game.turn and not a.flight:
            for sq in transports(game, a):
                try:
                    schedule(game, a, sq, None)
                    break
                except (ValueError, RuntimeError) as exc:
                    logging.debug("Agent recovery unavailable: %s", exc)
    # Dispatch at most one spare agent per turn, retaining local protection.
    candidates = []
    for a in network.agents:
        if a.side.is_red and not a.site and not a.journey and not a.pilot:
            for cp in game.theater.control_points_for(Player.BLUE):
                if cp.id in locations and network.reserved(Player.RED, cp.id) < CAP:
                    candidates.append(
                        (
                            math.hypot(
                                a.position.x - cp.position.x,
                                a.position.z - cp.position.y,
                            ),
                            a,
                            cp,
                        )
                    )
    for base in game.theater.control_points_for(Player.RED):
        staff = network.at(Player.RED, base.id)
        if len(staff) < 2:
            continue
        for cp in game.theater.control_points_for(Player.BLUE):
            if cp.id in locations and network.reserved(Player.RED, cp.id) < CAP:
                candidates.append(
                    (base.position.distance_to_point(cp.position), staff[-1], cp)
                )
    for _, a, cp in sorted(candidates, key=lambda row: row[0])[:3]:
        try:
            move(game, a, cp)
            break
        except ValueError:
            continue


def advance(game: Game) -> None:
    """Resolve before rebuilding rosters so a jailed pilot cannot fly this turn."""
    if not planning_fog(game):
        return
    network = service(game)
    if network.last_turn >= game.turn:
        return
    network.last_turn = game.turn
    locations = sites(game)
    crew = _informants(game, network)
    for a in list(network.agents):
        # A flight which never reached its zone has spent no agent.
        a.flight = None
        if not a.journey:
            a.destination = None
        if a.pilot:
            member = crew.get(a.pilot)
            if (
                member is None
                or member[0].location.id not in locations
                or member[0].location.captured == a.side
            ):
                network.agents.remove(a)
                leave(game, a.side, a.site)
                continue
            sq, pilot = member
            if sq.location.id != a.site:
                previous = a.site
                if network.reserved(a.side, sq.location.id) >= CAP:
                    network.agents.remove(a)
                else:
                    a.stop(point(sq.location), sq.location)
                leave(game, a.side, previous)
                if a not in network.agents:
                    continue
            from game.dcs.skills import SKILL_LADDER

            a.xp = 100 * SKILL_LADDER.index(sq.pilot_skill(pilot))
        if a.journey:
            a.journey.advance(
                game.turn,
                *budgets(game),
                can_stop=runway_clearances(game.theater.terrain).permits,
            )
            a.position = a.journey.position
            if not a.journey.completed:
                continue
            dest = locations.get(a.destination) if a.destination else None
            if (
                dest
                and owner(dest) != a.side
                and network.reserved(a.side, dest.id, a) >= CAP
            ):
                dest = None
            a.stop(a.position, dest)
            if dest is not None:
                network.notify(
                    game, a.side, f"{a.name} arrived at {dest.name}.", dest, a
                )
        site = locations.get(a.site) if a.site else None
        if site is None:
            previous = a.site
            a.stop(a.position)
            leave(game, a.side, previous)
            continue
        if a.owner != owner(site):
            if owner(site) != a.side:
                a.stop(offset(game, site, 20))
                network.notify(
                    game,
                    a.side,
                    f"Displaced from {site.name}. Ready for new orders.",
                    site,
                    a,
                )
            else:
                a.stop(point(site), site)
            leave(game, a.side, site.id)
            continue
        if a.extraction is not None:
            if game.turn > a.extraction:
                network.agents.remove(a)
                for guard in defenders(network, site):
                    guard.xp += 50
                network.notify(
                    game,
                    a.side,
                    f"Capture at {site.name}. {FlightType.AGENT_EXFILTRATION} failed.",
                    site,
                    a,
                )
                network.notify(
                    game, owner(site), f"Enemy spy captured at {site.name}.", site, a
                )
            continue
    for a in list(network.agents):
        site = locations.get(a.site) if a.site else None
        if a.stationed and site and owner(site) == a.side.opponent:
            resolve(game, a, site, random.randint(1, 100), crew)


def after_planning(game: Game, events: GameUpdateEvents) -> None:
    """Collect the new flight plans and use only unassigned transports."""
    if not planning_fog(game):
        return
    network = service(game)
    locations = sites(game)
    if not game.settings.opfor_ai_enabled:
        _red_orders(game, network, locations)
    events.agent_movements_changed = True
    refresh_live(game)
    for site in locations.values():
        if (
            any(a.side.is_blue and a.site == site.id for a in network.agents)
            or (Player.BLUE, site.id) in network.reports
        ):
            if is_base(site):
                events.update_control_point(site)
            else:
                events.update_tgo(site)
