"""Plan a dedicated transport flight and match its DCS confirmation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Iterator
from uuid import UUID

from dcs.mapping import Point

from game.ato.flighttype import AGENT_TASKS, FlightType
from game.espionage import planning_fog
from game.spies.service import (
    Agent,
    NM,
    check_order,
    owner,
    point,
    offset,
    service,
    sites,
)
from game.theater.missiontarget import MissionTarget
from game.theater.player import Player

if TYPE_CHECKING:
    from game import Game
    from game.ato.package import Package
    from game.ato.flight import Flight
    from game.squadrons.squadron import Squadron
    from game.debriefing import Debriefing


def agent_task(recovery: bool) -> FlightType:
    return FlightType.AGENT_EXFILTRATION if recovery else FlightType.AGENT_INFILTRATION


def radius_nm(recovery: bool) -> int:
    return 1 if recovery else 10


class AgentZone(MissionTarget):
    """A transport waypoint with no attack ingress or target units."""

    def __init__(
        self,
        name: str,
        position: Point,
        side: Player,
        agent_id: UUID,
        recovery: bool,
        center: Point,
    ):
        super().__init__(name, position)
        self.side = side
        self.agent_id = agent_id
        self.recovery = recovery
        self.center = center

    @property
    def flight_type(self) -> FlightType:
        return agent_task(self.recovery)

    def waypoint_description(self, helo: bool) -> str:
        radius = radius_nm(self.recovery)
        if self.recovery:
            return f"{self.name} · Land within {radius} nm of the orange smoke."
        action = "Land anywhere" if helo else "Fly"
        return f"{self.name} · {action} within {radius} nm of the site."

    def mission_types(self, for_player: Player) -> Iterator[FlightType]:
        if self.is_friendly(for_player):
            yield self.flight_type
            yield FlightType.ESCORT

    def is_friendly(self, to_player: Player) -> bool:
        return self.side == to_player


def restore_agent_tasks(game: Game) -> None:
    """Recover the direction of flights saved under the single Agent transport task."""
    for coalition in game.coalitions:
        for package in coalition.ato.packages:
            zone = package.target
            if not isinstance(zone, AgentZone):
                continue
            old_name = zone.name
            zone.name = old_name.removeprefix(
                "Extract " if zone.recovery else "Insert "
            )
            for flight in package.flights:
                if flight.flight_type not in AGENT_TASKS:
                    continue
                flight.flight_type = zone.flight_type
                if old_name == zone.name:
                    continue
                # Update only the old automatic text, without rebuilding a saved route.
                plan = flight._flight_plan_builder.existing_flight_plan
                if plan is not None:
                    for waypoint in plan.waypoints:
                        if waypoint.description == old_name:
                            waypoint.description = zone.waypoint_description(
                                flight.is_helo
                            )
                        if waypoint.pretty_name == old_name:
                            waypoint.pretty_name = zone.name


def transports(game: Game, agent: Agent) -> list[Squadron]:
    recovery = agent.extraction == game.turn
    if (
        agent.flight
        or agent.pilot
        or (not recovery and (agent.owner != agent.side or agent.site is None))
    ):
        return []
    choices = []
    for sq in game.coalition_for(agent.side).air_wing.iter_squadrons():
        if (
            sq.location.captured != agent.side
            or sq.location.is_fleet
            or sq.location.is_invisible
            or not sq.can_fulfill_flight(1)
        ):
            continue
        if not (
            sq.capable_of(FlightType.TRANSPORT)
            or (sq.aircraft.helicopter and sq.capable_of(FlightType.AIR_ASSAULT))
        ):
            continue
        if recovery:
            if not sq.aircraft.helicopter:
                continue
        elif sq.location.id != agent.site:
            continue
        choices.append(sq)
    return sorted(
        choices,
        key=lambda sq: (sq.location.position.x - agent.position.x) ** 2
        + (sq.location.position.y - agent.position.z) ** 2,
    )


def schedule(
    game: Game,
    agent: Agent,
    squadron: Squadron,
    target: Any,
    *,
    add_package: Callable[[Package], None] | None = None,
) -> Flight:
    from game.ato.flight import Flight
    from game.ato.package import Package
    from game.spies.reports import leave

    recovery = agent.extraction == game.turn
    network = service(game)
    if (
        not planning_fog(game)
        or agent not in network.agents
        or squadron not in transports(game, agent)
    ):
        raise ValueError("Choose an available transport squadron.")
    if recovery:
        target = sites(game).get(agent.site) if agent.site else None
        if target is None:
            raise ValueError("This extraction site is no longer available.")
        pos = agent.position
    else:
        if target is None or owner(target) != agent.side.opponent:
            raise ValueError("Choose an enemy site.")
        check_order(game, agent, target)
        pos = offset(game, target, 5)
    zone = AgentZone(
        f"{agent.name} · {target.name}",
        Point(pos.x, pos.z, game.theater.terrain),
        agent.side,
        agent.id,
        recovery,
        Point(pos.x, pos.z, game.theater.terrain) if recovery else target.position,
    )
    package = Package(zone, game.db.flights, auto_asap=True)
    start = (
        squadron.location.required_aircraft_start_type
        or game.settings.default_start_type
    )
    flight = Flight(package, squadron, 1, zone.flight_type, start, None)
    try:
        package.add_flight(flight)
        flight.recreate_flight_plan()
        package.set_tot_asap(game.conditions.start_time)
        (add_package or game.ato_for(agent.side).add_package)(package)
    except Exception:
        if flight in package.flights:
            package.remove_flight(flight)
        else:
            flight.return_pilots_and_aircraft()
        raise
    agent.destination = target.id
    agent.flight = flight.id
    leave(game, agent.side, agent.site)
    return flight


def token(game: Game, flight: Flight, agent: Agent) -> str:
    return f"{game.turn}:{agent.id}:{flight.id}:{agent.destination}"


def operations(game: Game, aircraft: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if not planning_fog(game) or not getattr(game, "spy_service", None):
        return {}
    locations = sites(game)
    assignments = {a.flight: a for a in service(game).agents if a.flight}
    result = {}
    for name, item in aircraft.items():
        flight = item.flight
        if flight.flight_type not in AGENT_TASKS:
            continue
        agent = assignments.get(flight.id)
        if not agent or agent.side != flight.blue or agent.destination not in locations:
            continue
        target = locations[agent.destination]
        recover = agent.extraction == game.turn
        if flight.flight_type is not agent_task(recover) or (
            recover and not flight.is_helo
        ):
            continue
        pos = agent.position if recover else point(target)
        result[name] = dict(
            token=token(game, flight, agent),
            x=pos.x,
            z=pos.z,
            radius=radius_nm(recover) * NM,
            helo=flight.is_helo,
            recover=recover,
            label=f"{agent.name} · {target.name}",
            task=flight.flight_type.value,
        )
    return result


def commit(game: Game, debriefing: Debriefing) -> None:
    if not planning_fog(game) or not getattr(game, "spy_service", None):
        return
    network = service(game)
    locations = sites(game)
    for name, row in operations(game, debriefing.unit_map.aircraft).items():
        report = debriefing.state_data.aircraft_damage.get(name)
        if not report or report.agent_transfer != row["token"]:
            continue
        flight = debriefing.unit_map.aircraft[name].flight
        agent = next((a for a in network.agents if a.flight == flight.id), None)
        if agent is None or agent.destination is None:
            continue
        if row["recover"]:
            site = flight.departure
            if site.captured != agent.side:
                agent.stop(agent.position)
            else:
                agent.stop(point(site), site)
        else:
            site = locations[agent.destination]
            agent.stop(point(site), site)
        message = f"{flight.flight_type} successful · {row['label']}."
        network.notify(game, agent.side, message, site, agent)


def release(flight: Flight) -> None:
    game = flight.coalition.game
    if getattr(game, "spy_service", None):
        for agent in service(game).agents:
            if agent.flight == flight.id:
                agent.flight = None
                agent.destination = None
