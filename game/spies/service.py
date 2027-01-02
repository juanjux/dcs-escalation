"""Persistent personnel and orders for both intelligence services."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import TYPE_CHECKING, Any, Iterator
from uuid import UUID, uuid4

from game.espionage import planning_fog
from game.groundmovement.journey import GroundJourney
from game.groundmovement.orders import GroundPosition
from game.groundmovement.routing import CampaignGroundRouter
from game.groundmovement.settings import distance_per_turn
from game.squadrons.experience import SaveCompatible
from game.theater.player import Player

if TYPE_CHECKING:
    from game import Game
    from game.spies.reports import Dossier

PRICE = 20
CAP = 2
NM = 1852
TRAVEL_SPEED_FACTOR = 1.5
RANKS = ("Cadet", "Rookie", "Trained", "Veteran", "Ace")
INSTALLATIONS = {
    "factory",
    "ammo",
    "motorpool",
    "ware",
    "fuel",
    "power",
    "comms",
    "commandcenter",
    "aa",
    "ewr",
    "missile",
    "coastal",
    "derrick",
    "oil",
    "allycamp",
    "village",
    "fob",
    "farp",
}


@dataclass
class Agent(SaveCompatible):
    name: str
    side: Player
    position: GroundPosition
    site: UUID | None
    id: UUID = field(default_factory=uuid4)
    xp: int = 0
    pilot: UUID | None = None
    journey: GroundJourney | None = None
    destination: UUID | None = None
    flight: UUID | None = None
    extraction: int | None = None
    # Owner at arrival, to distinguish a change of hands from infiltration.
    owner: Player | None = None

    @property
    def skill(self) -> int:
        return min(4, self.xp // 100)

    @property
    def rank(self) -> str:
        return RANKS[self.skill]

    @property
    def stationed(self) -> bool:
        return self.site is not None and self.extraction is None and self.flight is None

    def stop(self, position: GroundPosition, site: Any = None) -> None:
        self.site = site.id if site else None
        self.owner = owner(site) if site else None
        self.position = position
        self.journey = None
        self.flight = None
        self.destination = None
        self.extraction = None


@dataclass
class Service(SaveCompatible):
    agents: list[Agent] = field(default_factory=list)
    next_id: int = 1
    reports: dict[tuple[Player, UUID], Dossier] = field(default_factory=dict)
    last_turn: int = -1
    news: list[tuple[int, Player, str]] = field(default_factory=list)

    def recruit(
        self, side: Player, site: Any, skill: int = 1, pilot: UUID | None = None
    ) -> Agent:
        agent = Agent(
            f"Agent {self.next_id:03}",
            side,
            point(site),
            site.id,
            xp=skill * 100,
            pilot=pilot,
            owner=owner(site),
        )
        self.next_id += 1
        self.agents.append(agent)
        return agent

    def at(self, side: Player, site: UUID) -> list[Agent]:
        return sorted(
            (
                a
                for a in self.agents
                if a.side == side and a.site == site and a.stationed
            ),
            key=lambda a: -a.xp,
        )

    def reserved(self, side: Player, site: UUID, exclude: Agent | None = None) -> int:
        return sum(
            a is not exclude
            and a.side == side
            and (a.destination == site or (a.stationed and a.site == site))
            for a in self.agents
        )

    def record_news(self, turn: int, side: Player, text: str) -> None:
        self.news.append((turn, side, text))
        self.news = self.news[-200:]

    def notify(
        self, game: Game, side: Player, text: str, site: Any, agent: Agent
    ) -> None:
        from game.notifications import post, CampaignNotice

        self.record_news(game.turn, side, text)
        if side.is_blue:
            post(
                game,
                CampaignNotice(
                    f"agent:{game.turn}:{agent.id}:{text}",
                    "espionage",
                    agent.name,
                    text,
                    game.turn,
                    ("base" if is_base(site) else "tgo") if site else "agent",
                    str(site.id if site else agent.id),
                ),
            )


def is_base(site: Any) -> bool:
    return hasattr(site, "captured")


def owner(site: Any) -> Player:
    return site.captured if is_base(site) else site.control_point.captured


def point(site: Any) -> GroundPosition:
    return GroundPosition(site.position.x, site.position.y)


def sites(game: Game) -> dict[UUID, Any]:
    result: dict[UUID, Any] = {}
    for cp in game.theater.controlpoints:
        if cp.is_fleet or cp.is_invisible or cp.captured.is_neutral:
            continue
        result[cp.id] = cp
        for obj in cp.ground_objects:
            if obj.category in INSTALLATIONS and (
                not obj.is_dead or obj.category == "motorpool"
            ):
                result[obj.id] = obj
    return result


def offset(game: Game, site: Any, miles: int) -> GroundPosition:
    # Search around a ring first. Coastal installations can face open water.
    # On a small island keep the agent on the outermost available land.
    for radius in range(miles, 0, -1):
        for angle in range(0, 360, 5):
            p = site.position.point_from_heading(angle, radius * NM)
            if game.theater.is_on_land(p):
                return GroundPosition(p.x, p.y)
    return point(site)


def service(game: Game) -> Service:
    current = getattr(game, "spy_service", None)
    if current is None:
        current = Service(last_turn=game.turn)
        game.spy_service = current
        for cp in game.theater.controlpoints:
            if cp.is_fleet or cp.is_invisible or cp.starting_coalition.is_neutral:
                continue
            for _ in range(CAP):
                a = current.recruit(cp.starting_coalition, cp)
                if cp.captured != a.side:
                    a.stop(offset(game, cp, 20))
    return current


def buy(game: Game, side: Player, base: Any, *, reward: bool = False) -> Agent:
    if (
        not planning_fog(game)
        or base not in game.theater.controlpoints
        or base.captured != side
        or base.is_fleet
        or base.is_invisible
    ):
        raise ValueError("Select an allied land base with Espionage enabled.")
    coalition = game.coalition_for(side)
    if not reward:
        if coalition.budget < PRICE:
            raise ValueError("Insufficient funds for a new agent.")
        coalition.adjust_budget(-PRICE)
    return service(game).recruit(side, base)


def check_order(game: Game, agent: Agent, target: Any) -> None:
    if (
        not planning_fog(game)
        or agent not in service(game).agents
        or agent.pilot
        or agent.extraction is not None
        or agent.flight
    ):
        raise ValueError("This agent cannot receive a movement order.")
    if target is None:
        return
    if sites(game).get(target.id) is not target:
        raise ValueError("This site is unavailable.")
    if target.id == agent.site:
        raise ValueError("The agent is already here.")
    if (
        owner(target) != agent.side
        and service(game).reserved(agent.side, target.id, agent) >= CAP
    ):
        raise ValueError("Two agents are already here or on their way.")


def budgets(game: Game) -> tuple[float, float]:
    return (
        TRAVEL_SPEED_FACTOR * distance_per_turn(game.settings, on_road=True),
        TRAVEL_SPEED_FACTOR * distance_per_turn(game.settings, on_road=False),
    )


def travelling_agents(game: Game) -> Iterator[Agent]:
    """Only independent ground journeys put an agent on the road."""
    network = getattr(game, "spy_service", None)
    if not planning_fog(game) or network is None:
        return
    for agent in network.agents:
        if agent.journey is not None and not agent.journey.completed:
            yield agent


def lose_travelling_agent(game: Game, agent_id: UUID) -> None:
    agent = next((a for a in travelling_agents(game) if a.id == agent_id), None)
    if agent is None:
        return
    network = service(game)
    network.agents.remove(agent)
    site = sites(game).get(agent.destination) if agent.destination else None
    destination = f" en route to {site.name}" if site else " in transit"
    network.notify(
        game,
        agent.side,
        f"{agent.name} killed{destination}. Jeep destroyed.",
        site,
        agent,
    )


def move(
    game: Game, agent: Agent, target: Any = None, *, gps: GroundPosition | None = None
) -> int:
    check_order(game, agent, target)
    if (target is None) == (gps is None):
        raise ValueError("Choose one installation or a GPS position.")
    router = CampaignGroundRouter.for_game(game, agent.side, covert=True)
    source = sites(game).get(agent.site) if agent.site else None
    origin = (
        router.base_access_position(source)
        if source and is_base(source)
        else agent.position
    )
    if gps is None:
        destination = (
            router.base_access_position(target) if is_base(target) else point(target)
        )
    else:
        destination = gps
        router.validate_destination(gps)
    road, offroad = budgets(game)
    route = router.plan(origin, destination, road, offroad)
    from game.spies.reports import leave

    previous = agent.site
    agent.stop(origin)
    leave(game, agent.side, previous)
    agent.journey = GroundJourney(route, last_advanced_turn=game.turn)
    agent.destination = target.id if target else None
    return max(
        1,
        math.ceil(
            sum(s.length / (road if s.on_road else offroad) for s in route.segments)
        ),
    )


def agent_exposed(game: Game | None, site: Any) -> bool:
    """Keep the warning visible until the agent is actually recovered."""
    if game is None or not planning_fog(game):
        return False
    network = getattr(game, "spy_service", None)
    return network is not None and any(
        a.side.is_blue and a.site == site.id and a.extraction == game.turn
        for a in network.agents
    )


def badge(game: Game | None, site: Any) -> int:
    if game is None or not planning_fog(game):
        return 0
    network = getattr(game, "spy_service", None)
    if network is None:
        # Opening the map of a legacy save must not mutate campaign personnel.
        if (
            is_base(site)
            and site.captured == Player.BLUE
            and site.starting_coalition == Player.BLUE
            and not site.is_fleet
            and not site.is_invisible
        ):
            return CAP
        return 0
    return min(CAP, len(network.at(Player.BLUE, site.id)))
