"""OPFOR's personnel, observations and campaign orders."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any
from uuid import UUID

from dcs.mapping import LatLng, Point

from game.agent import planner, schemas
from game.ato.flighttype import FlightType
from game.espionage import planning_fog
from game.groundmovement.orders import GroundPosition
from game.highcommand.intelligence import intelligence_view
from game.spies import air
from game.spies.reports import stages
from game.spies.service import (
    CAP,
    NM,
    PRICE,
    Agent,
    Service,
    buy,
    is_base,
    move,
    owner,
    point,
    service,
    sites,
)
from game.theater.player import Player

if TYPE_CHECKING:
    from game import Game
    from game.ato.package import Package

RED = Player.RED


def _position(game: Game, pos: GroundPosition) -> list[float]:
    ll = Point(pos.x, pos.z, game.theater.terrain).latlng()
    return [round(ll.lat, 6), round(ll.lng, 6)]


def _assignment(network: Service, agent: Agent) -> str:
    if agent.extraction is not None:
        return "exfiltration_planned" if agent.flight else "exposed"
    if agent.flight:
        return "infiltration_planned"
    if agent.journey:
        return "travelling"
    if not agent.site:
        return "in_field"
    if agent.pilot:
        return "informant"
    if agent.owner != RED:
        return "infiltrating"
    return (
        "counterintelligence" if agent in network.at(RED, agent.site)[:CAP] else "idle"
    )


def summary(game: Game) -> dict[str, Any]:
    network = service(game)
    agents = [a for a in network.agents if a.side == RED]
    return {
        "enabled": True,
        "agents": len(agents),
        "idle": sum(_assignment(network, a) == "idle" for a in agents),
        "exfiltration_due": [
            str(a.id) for a in agents if a.extraction == game.turn and not a.flight
        ],
    }


def _agent(game: Game, network: Service, a: Agent) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(a.id),
        "name": a.name,
        "rank": a.rank,
        "level": a.skill,
        "xp": a.xp,
        "assignment": _assignment(network, a),
        "pos": _position(game, a.position),
        "can_move": not a.pilot and not a.flight and a.extraction is None,
        "transport_ids": [str(sq.id) for sq in air.transports(game, a)],
    }
    if a.site:
        data["site_id"] = str(a.site)
    if a.destination:
        data["destination_id"] = str(a.destination)
    if a.journey:
        route = a.journey.route
        data["destination_pos"] = _position(game, route.position_at(route.length))
        data["remaining_nm"] = round(a.journey.remaining_distance / NM, 2)
    if a.extraction is not None:
        data["extraction_turn"] = a.extraction
    if a.flight:
        data["flight_id"] = str(a.flight)
    return data


def overview(game: Game) -> dict[str, Any]:
    if not planning_fog(game):
        return {"enabled": False}
    network = service(game)
    intelligence = intelligence_view(game, RED)
    locations = []
    for site in sites(game).values():
        friendly = owner(site) == RED
        active = network.at(RED, site.id)
        record = network.reports.get((RED, site.id))
        row: dict[str, Any] = {
            "id": str(site.id),
            "name": site.name,
            "kind": "base" if is_base(site) else site.category,
            "owner": owner(site).value.lower(),
            "pos": _position(game, point(site)),
            "stationed": len(active),
            "reserved": network.reserved(RED, site.id),
        }
        if friendly:
            row["can_buy"] = is_base(site)
        else:
            steps = stages(site)
            level = record.level if record and record.turn <= game.turn else 0
            row["level"] = level
            row["stages"] = len(steps)
            if level < len(steps) and (active or is_base(site) or len(steps) > 1):
                row["next_report"] = steps[level]
        locations.append(row)
    personnel = [_agent(game, network, a) for a in network.agents if a.side == RED]
    transport_ids = {key for a in personnel for key in a["transport_ids"]}
    squadrons = [
        sq
        for sq in game.red.air_wing.iter_squadrons()
        if sq.location.captured == RED and sq.can_fulfill_flight(1)
    ]
    return {
        **summary(game),
        "turn": game.turn,
        "price_millions": PRICE,
        "site_cap": CAP,
        "personnel": personnel,
        "sites": locations,
        "transports": [
            {
                "id": str(s.id),
                "name": s.name,
                "aircraft": s.aircraft.display_name,
                "helicopter": s.aircraft.helicopter,
                "base_id": str(s.location.id),
            }
            for s in squadrons
            if str(s.id) in transport_ids
        ],
        "recon_squadron_ids": [
            str(s.id) for s in squadrons if s.capable_of(FlightType.RECON)
        ],
        "escort_squadron_ids": [
            str(s.id) for s in squadrons if s.capable_of(FlightType.ESCORT)
        ],
        "news": [
            {"turn": turn, "text": text}
            for turn, side, text in reversed(network.news)
            if side == RED and turn <= game.turn
        ][:30],
        "intelligence": intelligence,
    }


def _own_agent(game: Game, key: UUID) -> Agent:
    for agent in service(game).agents:
        if agent.side == RED and agent.id == key:
            return agent
    raise ValueError("Unknown agent.")


def _site(game: Game, key: UUID) -> Any:
    target = sites(game).get(key)
    if target is None:
        raise ValueError("Unknown site.")
    return target


def _flight(game: Game, agent: Agent, order: schemas.SpyFlight) -> dict[str, Any]:
    from game.ato.flight import Flight

    recovery = agent.extraction == game.turn
    if recovery != (order.site_id is None):
        raise ValueError(
            "Specify an enemy site for infiltration only. Exfiltration uses the agent's position."
        )
    target = _site(game, order.site_id) if order.site_id else None
    squadron = planner._resolve_squadron(game, "red", str(order.squadron_id))
    ato = game.ato_for(RED)

    def commit(package: Package) -> None:
        if order.escort_squadron_id is not None:
            escort = planner._resolve_squadron(
                game, "red", str(order.escort_squadron_id)
            )
            count = order.escort_count
            if (
                not escort.capable_of(FlightType.ESCORT)
                or count > escort.aircraft.max_group_size
                or not escort.can_fulfill_flight(count)
                or escort.location.captured != RED
            ):
                raise ValueError("Choose an available escort squadron and flight size.")
            start = (
                escort.location.required_aircraft_start_type
                or game.settings.default_start_type
            )
            flight = Flight(package, escort, count, FlightType.ESCORT, start, None)
            try:
                package.add_flight(flight)
                flight.recreate_flight_plan()
                package.set_tot_asap(game.conditions.start_time)
            except Exception:
                if flight in package.flights:
                    package.remove_flight(flight)
                else:
                    flight.return_pilots_and_aircraft()
                raise
        ato.add_package(package)

    flight = air.schedule(game, agent, squadron, target, add_package=commit)
    package = flight.package
    planner._notify_package_changes("red", [package])
    return {
        "ok": True,
        "agent_id": str(agent.id),
        "task": flight.flight_type.value,
        "package_index": ato.packages.index(package),
        "flight_id": str(flight.id),
        "flight_ids": [str(f.id) for f in package.flights],
    }


def issue(
    game: Game, order: schemas.SpyPurchase | schemas.SpyMove | schemas.SpyFlight
) -> dict[str, Any]:
    if not planning_fog(game):
        return {"ok": False, "error": "Espionage is disabled."}
    try:
        if isinstance(order, schemas.SpyPurchase):
            recruit = buy(game, RED, _site(game, order.base_id))
            return {"ok": True, "agent_id": str(recruit.id), "budget": game.red.budget}
        agent = _own_agent(game, order.agent_id)
        if isinstance(order, schemas.SpyFlight):
            return _flight(game, agent, order)
        if order.site_id is not None and order.lat is None and order.lng is None:
            turns = move(game, agent, _site(game, order.site_id))
        elif order.site_id is None and order.lat is not None and order.lng is not None:
            pos = Point.from_latlng(LatLng(order.lat, order.lng), game.theater.terrain)
            if not math.isfinite(pos.x) or not math.isfinite(pos.y):
                raise ValueError("Invalid map position.")
            turns = move(game, agent, gps=GroundPosition(pos.x, pos.y))
        else:
            raise ValueError("Specify one site_id or both lat and lng.")
        return {"ok": True, "agent_id": str(agent.id), "travel_turns": turns}
    except (ValueError, RuntimeError) as exc:
        return {"ok": False, "error": str(exc)}
