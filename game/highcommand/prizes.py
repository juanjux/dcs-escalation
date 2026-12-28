"""What the High Command pays for taking an objective.

An objective's score is its difficulty plus its importance, from 2 to 10. Each kind of
prize (KINDS) defines an eligible score range and any campaign needs it must fill.
Modest utility rewards are excluded from high scores, and support aircraft are offered
only when the coalition lacks operational aircraft for that role. A prize is drawn
among the eligible kinds and scaled to that score when the objective is marked, so the
player knows what taking it pays before trying.

Most prizes take effect when the objective falls. A ticket is kept instead, and spent
whenever the player chooses, on what its steps ask the player to pick. How a kind is
given is registered with it (``_gives``), and a kind the game cannot give yet is not
drawn.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Optional

from game.ato.flighttype import FlightType
from game.data.groups import GroupTask
from game.data.units import UnitClass
from game.highcommand.wording import counted, joined, listed, money, site_name
from game.income import Income
from game.squadrons.experience import SaveCompatible
from game.squadrons.morale import clamp
from game.squadrons.pilot import PilotStatus
from game.squadrons.pilotnameformat import format_pilot_name
from game.theater import Airfield, Player
from game.theater.theatergroundobject import IadsGroundObject

if TYPE_CHECKING:
    from dcs.mapping import Point

    from game import Game
    from game.squadrons.squadron import Squadron
    from game.dcs.aircrafttype import AircraftType
    from game.factions.faction import Faction
    from game.squadrons.pilot import Pilot
    from game.theater import ControlPoint

MIN_SCORE = 2
MAX_SCORE = 10
MIN_SQUADRON_SCORE = 7
SQUADRON_AIRCRAFT = 6
BOMBER_SQUADRON_AIRCRAFT = 2

#: The five rungs of pilot skill, as the mission editor names them.
RUNGS = ("Cadet", "Rookie", "Trained", "Veteran", "Ace")

#: What a price cut can be on, one of them a prize.
DISCOUNTS = ("aircraft", "SAM batteries", "building repairs", "ground units")

#: What a repair-time cut can be on, one of them a prize.
REPAIRS = ("units", "buildings")

#: A SAM battery's reach, by the lowest score that earns it.
SAM_BANDS = (
    (8, GroupTask.LORAD, "long-range"),
    (5, GroupTask.MERAD, "medium-range"),
    (MIN_SCORE, GroupTask.SHORAD, "short-range"),
)

#: What an aircraft on loan has to be able to do.
COMBAT_TASKS = frozenset(
    {
        FlightType.BARCAP,
        FlightType.STRIKE,
        FlightType.CAS,
        FlightType.BAI,
        FlightType.SEAD,
        FlightType.DEAD,
        FlightType.ANTISHIP,
    }
)

#: How many kinds of vehicle a prize of armour comes in, at most, and of what classes:
#: armour, not the air defence and trucks that also drive to the front.
ARMOUR_TYPES = 3
ARMOUR_CLASSES = frozenset(
    {
        UnitClass.TANK,
        UnitClass.IFV,
        UnitClass.APC,
        UnitClass.ATGM,
        UnitClass.ARTILLERY,
        UnitClass.RECON,
    }
)


@dataclass(frozen=True)
class Prize(SaveCompatible):
    """A prize as worked out for one objective. Kept in the save with its order."""

    #: Which of KINDS it is, by key.
    kind: str
    score: int
    #: Kept to be spent when the player chooses, rather than given when the objective
    #: falls.
    ticket: bool
    #: What it is, in a line for the player.
    line: str
    #: The numbers it was worked out to, by name, for whatever gives it.
    terms: tuple[tuple[str, Any], ...] = ()
    #: The side it was drawn for, and is given to.
    side: Player = Player.BLUE

    def __setstate__(self, state: dict[str, Any]) -> None:
        super().__setstate__(state)
        if self.kind != "squadron":
            return
        terms = dict(self.terms)
        if terms.get("aircraft", 0) <= BOMBER_SQUADRON_AIRCRAFT:
            return
        limit = _saved_squadron_limit(terms.get("type", ""))
        if terms["aircraft"] <= limit:
            return
        terms["aircraft"] = limit
        object.__setattr__(self, "terms", tuple(sorted(terms.items())))
        object.__setattr__(
            self, "line", _squadron_line(limit, terms["type"], terms["turns"])
        )

    def term(self, name: str) -> Any:
        return dict(self.terms)[name]

    def remaining_ticket(self) -> Optional[Prize]:
        """Recon credits can be redeemed for separate bases over several turns."""
        if self.kind != "recon" or self.term("sites") <= 1:
            return None
        left = self.term("sites") - 1
        return replace(self, line=_recon_line(left), terms=(("sites", left),))

    def migrate_squadron_turns(self, turns: int) -> Prize:
        """Old combat squadron tickets promised four or five turns based on score."""
        terms = dict(self.terms)
        if self.kind != "squadron" or terms.get("turns", 0) <= 3:
            return self
        terms["turns"] = turns
        return replace(
            self,
            line=_squadron_line(terms["aircraft"], terms["type"], turns),
            terms=tuple(sorted(terms.items())),
        )


@dataclass(frozen=True)
class Context:
    """What working out a prize can look at: the player's side of the campaign."""

    settings: Any
    faction: Faction
    #: The player's income per turn, in millions.
    income: float
    rng: random.Random
    #: What the player's side can field, by task; None when it cannot field anything.
    armed_forces: Any = None
    #: The side the prize is for.
    side: Player = Player.BLUE
    #: Rewards already promised by this side's open requests.
    offered: tuple[Prize, ...] = ()
    #: Live campaign state for rewards that must fill an actual need.
    game: Optional[Game] = None
    squadron_turns: int = 3


#: A prize's line and terms at a score, or None when it cannot be given at that score.
Worked = Optional[tuple[str, dict[str, Any]]]
WorkOut = Callable[[int, Context], Worked]


@dataclass(frozen=True)
class Choice:
    """One thing a ticket can be spent on."""

    #: What the prize reads back when it is given.
    key: str
    #: What the player sees.
    label: str
    detail: str = ""
    #: Where it is, when it is a place, for the map to be shown it.
    position: Optional[Point] = field(default=None, compare=False)


#: The options for a step, given the keys picked in the steps before it.
Options = Callable[["Game", Prize, tuple[str, ...]], list[Choice]]


@dataclass(frozen=True)
class Step:
    """One thing a ticket asks the player to pick before it is spent. With nothing to
    pick from, the ticket cannot be spent yet."""

    question: str
    options: Options
    #: Picked without asking when there is only one option.
    auto: bool = False


#: Gives a prize, with what was picked for each of its steps, and says what it gave.
Give = Callable[["Game", Prize, tuple[str, ...]], str]


class CannotGive(Exception):
    """The prize cannot be given now, for the reason the message says. A ticket
    stays unspent."""


def _always(settings: Any) -> bool:
    return True


@dataclass(frozen=True)
class PrizeKind:
    """One kind of prize: when it can be offered, and what it is worth at a score."""

    key: str
    work_out: WorkOut
    #: The lowest score it can be won with.
    min_score: int = MIN_SCORE
    ticket: bool = False
    #: Whether a campaign's settings have what it needs.
    needs: Callable[[Any], bool] = _always
    #: How it is given; None while the game cannot give it, and it is not drawn.
    give: Optional[Give] = None
    #: What spending it asks the player to pick, in order.
    steps: tuple[Step, ...] = ()
    #: Modest utility rewards must not replace high-score rewards.
    max_score: int = MAX_SCORE

    def prize(self, score: int, context: Context) -> Optional[Prize]:
        if not self.min_score <= score <= self.max_score:
            return None
        worked = self.work_out(score, context)
        if worked is None:
            return None
        line, terms = worked
        return Prize(
            self.key,
            score,
            self.ticket,
            line,
            tuple(sorted(terms.items())),
            context.side,
        )


KINDS: list[PrizeKind] = []


def _kind(
    key: str,
    *,
    min_score: int = MIN_SCORE,
    max_score: int = MAX_SCORE,
    ticket: bool = False,
    needs: Callable[[Any], bool] = _always,
) -> Callable[[WorkOut], WorkOut]:
    def register(work_out: WorkOut) -> WorkOut:
        KINDS.append(
            PrizeKind(key, work_out, min_score, ticket, needs, max_score=max_score)
        )
        return work_out

    return register


def _gives(key: str, *steps: Step) -> Callable[[Give], Give]:
    """How the kind registered as ``key`` is given, and what spending it asks first."""

    def register(give: Give) -> Give:
        at = next(n for n, kind in enumerate(KINDS) if kind.key == key)
        KINDS[at] = replace(KINDS[at], give=give, steps=steps)
        return give

    return register


def kind_of(prize: Prize) -> Optional[PrizeKind]:
    """The kind a prize was drawn as; None if the game no longer has it."""
    return next((kind for kind in KINDS if kind.key == prize.kind), None)


def repeats_offer(prize: Prize, offered: Iterable[Prize]) -> bool:
    """Different scores or durations do not make a new kind of reward.

    Typed aircraft loans may coexist only when the airframe types differ. Generic
    loan tickets do not promise a type, so they cannot use that exception.
    """
    for other in offered:
        if prize.kind != other.kind:
            continue
        if prize.kind in {"squadron", "loaned-aircraft", "awacs", "tanker"}:
            aircraft = dict(prize.terms).get("type")
            other_aircraft = dict(other.terms).get("type")
            if aircraft and other_aircraft and aircraft != other_aircraft:
                continue
        return True
    return False


class Prizes:
    """Draws the prizes of one side's objectives."""

    def __init__(
        self,
        settings: Any,
        faction: Faction,
        income: float,
        armed_forces: Any = None,
        side: Player = Player.BLUE,
        game: Optional[Game] = None,
    ) -> None:
        self.settings = settings
        self.faction = faction
        self.income = income
        self.armed_forces = armed_forces
        self.side = side
        self.game = game

    @classmethod
    def of(cls, game: Game, player: Player) -> Prizes:
        coalition = game.coalition_for(player)
        return cls(
            game.settings,
            coalition.faction,
            Income(game, player).total,
            coalition.armed_forces,
            player,
            game,
        )

    def draw(
        self,
        score: int,
        seed: object,
        offered: Iterable[Prize] = (),
        *,
        squadron_turns: int = 3,
        package_credit: bool = True,
    ) -> Optional[Prize]:
        """A prize for an objective of this score. The same seed draws the same one."""
        rng = random.Random(str(seed))
        offered = tuple(offered)
        kinds = [
            kind
            for kind in KINDS
            if kind.min_score <= score <= kind.max_score
            and kind.needs(self.settings)
            and kind.give is not None
            and (package_credit or kind.key != "package-xp")
        ]
        rng.shuffle(kinds)
        context = Context(
            self.settings,
            self.faction,
            self.income,
            rng,
            self.armed_forces,
            self.side,
            offered,
            self.game,
            squadron_turns,
        )
        for kind in kinds:
            prize = kind.prize(score, context)
            if prize is not None and not repeats_offer(prize, offered):
                return prize
        return None


def half_up(score: int) -> int:
    """Half the score, rounded up: the turns most prizes last."""
    return max(1, math.ceil(score / 2))


def _turns(turns: int) -> str:
    return counted(turns, "turn")


# ------------------------------------------------------------ what they need


def _live_pilots(settings: Any) -> bool:
    return bool(settings.live_pilots_enabled)


def _morale(settings: Any) -> bool:
    return _live_pilots(settings) and bool(settings.morale_enabled)


def _fog_of_war(settings: Any) -> bool:
    return getattr(settings, "espionage_enabled", False) is True


# ------------------------------------------------------------------ the kinds


@_kind("faction-xp", needs=_live_pilots)
def _faction_xp(score: int, context: Context) -> Worked:
    percent = max(1.0, score / 2)
    turns = half_up(score)
    return (
        f"+{percent:g}% XP for all our pilots for {_turns(turns)}.",
        {"percent": percent, "turns": turns},
    )


@_kind("package-xp", needs=_live_pilots)
def _package_xp(score: int, context: Context) -> Worked:
    return (
        f"+{score}% XP for the pilots of the package that destroys it.",
        {"percent": score},
    )


@_kind("cash")
def _cash(score: int, context: Context) -> Worked:
    # Paid out of the income when the objective falls; today's is an estimate.
    share = score / 5
    return (
        f"Cash worth {share:.0%} of our income per turn, about "
        f"{money(context.income * share)} today.",
        {"income_share": share},
    )


@_kind("pilots", ticket=True, needs=lambda s: s.enable_squadron_pilot_limits)
def _pilots(score: int, context: Context) -> Worked:
    count = half_up(score)
    rung = RUNGS[min(len(RUNGS), half_up(score)) - 1]
    turns = half_up(score)
    return (
        f"{counted(count, f'extra {rung} pilot')} for {_turns(turns)}, over a "
        "squadron's limit, so that others can rest.",
        {"pilots": count, "skill": rung, "turns": turns},
    )


@_kind("discount")
def _discount(score: int, context: Context) -> Worked:
    percent = 7 * score
    turns = half_up(score)
    what = context.rng.choice(DISCOUNTS)
    return (
        f"{percent}% off {what} for {_turns(turns)}.",
        {"percent": percent, "on": what, "turns": turns},
    )


@_kind("faster-repairs")
def _faster_repairs(score: int, context: Context) -> Worked:
    percent = min(100, 10 * score)
    turns = half_up(score)
    what = context.rng.choice(REPAIRS)
    if percent >= 100:
        line = f"New repairs to our {what} are instant for {_turns(turns)}."
    else:
        line = (
            f"New repairs to our {what} take {percent}% fewer turns, at least one fewer, "
            f"for {_turns(turns)}."
        )
    return line, {"percent": percent, "on": what, "turns": turns}


@_kind("hospital", max_score=6, needs=_live_pilots)
def _hospital(score: int, context: Context) -> Worked:
    if not _has_wounded_pilots(context):
        return None
    turns = 1 if score <= 5 else 2
    return (
        f"Our wounded pilots leave hospital {_turns(turns)} early.",
        {"turns": turns},
    )


@_kind("morale", needs=_morale)
def _morale_boost(score: int, context: Context) -> Worked:
    points = 2 * score
    return f"+{points} morale for all our pilots.", {"points": points}


@_kind("aircraft", ticket=True)
def _aircraft(score: int, context: Context) -> Worked:
    return (
        f"Up to {score} new aircraft for a squadron of our choice, subject to parking and its limit.",
        {"aircraft": score},
    )


@_kind("loaned-aircraft", ticket=True)
def _loaned_aircraft(score: int, context: Context) -> Worked:
    turns = half_up(score)
    return (
        f"{score} aircraft on loan to a squadron of our choice for {_turns(turns)}, "
        "over its limit.",
        {"aircraft": score, "turns": turns},
    )


@_kind("sam", ticket=True)
def _sam(score: int, context: Context) -> Worked:
    forces = context.armed_forces
    if forces is None:
        return None
    for lowest, task, reach in SAM_BANDS:
        if score >= lowest and any(True for _ in forces.groups_for_task(task)):
            return (
                f"A ticket for a {reach} SAM battery where we choose, or one of ours "
                "rebuilt or converted for free.",
                {"band": task.name},
            )
    return None


@_kind("armour", ticket=True)
def _armour(score: int, context: Context) -> Worked:
    types = sorted(
        (
            unit
            for unit in context.faction.frontline_units
            if unit.unit_class in ARMOUR_CLASSES
        ),
        key=lambda unit: unit.variant_id,
    )
    if not types:
        return None
    chosen = context.rng.sample(types, min(ARMOUR_TYPES, len(types)))
    counts = [score // len(chosen)] * len(chosen)
    for n in range(score % len(chosen)):
        counts[n] += 1
    parts = [(str(unit), n) for unit, n in zip(chosen, counts) if n]
    return (
        f"{score} armoured vehicles ({joined([f'{n} {name}' for name, n in parts])}) "
        "for the front or a base of our choice.",
        {
            "vehicles": tuple(parts),
            "variants": tuple((u.variant_id, n) for u, n in zip(chosen, counts) if n),
        },
    )


@_kind("runway", max_score=6, ticket=True)
def _runway(score: int, context: Context) -> Worked:
    if context.game is not None and not any(
        isinstance(cp, Airfield)
        and cp.captured is context.side
        and cp.runway_status.damaged
        for cp in context.game.theater.controlpoints
    ):
        return None
    return "A ticket for an instant repair of one of our runways.", {}


def _squadron_line(count: int, aircraft: str, turns: int) -> str:
    return f"A ticket for a squadron of {count} {aircraft} on loan for {_turns(turns)}."


def _squadron_aircraft_limit(aircraft: AircraftType) -> int:
    role = getattr(aircraft, "role", "").casefold()
    if "bomber" in role and "fighter" not in role and "light" not in role:
        return BOMBER_SQUADRON_AIRCRAFT
    return SQUADRON_AIRCRAFT


def _saved_squadron_limit(name: str) -> int:
    from game.dcs.aircrafttype import AircraftType

    aircraft: Optional[AircraftType]
    try:
        aircraft = AircraftType.named(name)
    except KeyError:
        # Tickets store display names, which need not equal the variant key.
        aircraft = next(
            (a for a in AircraftType.iter_all() if a.display_name == name), None
        )
    return (
        _squadron_aircraft_limit(aircraft)
        if aircraft is not None
        else SQUADRON_AIRCRAFT
    )


@_kind("squadron", min_score=MIN_SQUADRON_SCORE, ticket=True)
def _squadron(score: int, context: Context) -> Worked:
    fleet = sorted(
        (
            aircraft
            for aircraft in context.faction.aircraft
            if COMBAT_TASKS & set(aircraft.task_priorities)
        ),
        key=lambda aircraft: (aircraft.price, aircraft.display_name),
    )
    if not fleet:
        return None
    # The better the score, the dearer the aircraft.
    pick = round(
        (score - MIN_SQUADRON_SCORE)
        / (MAX_SCORE - MIN_SQUADRON_SCORE)
        * (len(fleet) - 1)
    )
    promised_types = {
        dict(prize.terms).get("type")
        for prize in context.offered
        if prize.kind == "squadron"
    }
    available = [
        index
        for index, aircraft in enumerate(fleet)
        if aircraft.display_name not in promised_types
    ]
    if not available:
        return None
    # Draw from the nearest price ranks. Sort by distance first so a seeded
    # draw is repeatable and the nearest unpromised model is most likely.
    available.sort(key=lambda i: (abs(i - pick), i))
    pool = available[: max(2, math.ceil(len(fleet) / 3))]
    weights = list(range(len(pool), 0, -1))
    aircraft = fleet[context.rng.choices(pool, weights=weights, k=1)[0]]
    count = _squadron_aircraft_limit(aircraft)
    turns = context.squadron_turns
    return (
        _squadron_line(count, aircraft.display_name, turns),
        {"aircraft": count, "type": aircraft.display_name, "turns": turns},
    )


@_kind("ace", min_score=7, ticket=True, needs=_live_pilots)
def _ace(score: int, context: Context) -> Worked:
    return (
        "An Ace joins a squadron of our choice. A full squadron retires one of its "
        "pilots to make room.",
        {},
    )


@_kind("awacs", max_score=6, ticket=True)
def _awacs(score: int, context: Context) -> Worked:
    if not _support_types(context.faction.awacs, FlightType.AEWC) or not _needs_support(
        context, FlightType.AEWC
    ):
        return None
    turns = half_up(score)
    return f"A ticket for an extra AWACS for {_turns(turns)}.", {"turns": turns}


@_kind("tanker", max_score=6, ticket=True)
def _tanker(score: int, context: Context) -> Worked:
    if not _support_types(
        context.faction.tankers, FlightType.REFUELING
    ) or not _needs_support(context, FlightType.REFUELING):
        return None
    turns = half_up(score)
    return f"A ticket for an extra tanker for {_turns(turns)}.", {"turns": turns}


def _support_types(aircraft: Iterable[Any], task: FlightType) -> list[Any]:
    """The faction's aircraft for a support task, the best at it first. A faction
    keeps its AWACS and its tankers in lists of their own."""
    return sorted(
        aircraft,
        key=lambda a: (-a.task_priorities.get(task, 0), a.display_name),
    )


def _needs_support(context: Context, task: FlightType) -> bool:
    if context.game is None:
        return True
    from game.aircraftmaintenance import damaged_count

    for squadron in context.game.coalition_for(context.side).air_wing.iter_squadrons():
        if not squadron.capable_of(task):
            continue
        operational = (
            squadron.owned_aircraft
            + min(0, squadron.pending_deliveries)
            - damaged_count(squadron)
        )
        if operational > 0:
            return False
    return True


def _has_wounded_pilots(context: Context) -> bool:
    return context.game is None or any(
        pilot.status is PilotStatus.Wounded
        for _, pilot in _our_pilots(context.game, context.side)
    )


@_kind("heal", max_score=5, ticket=True, needs=_live_pilots)
def _heal(score: int, context: Context) -> Worked:
    if not _has_wounded_pilots(context):
        return None
    return (
        "A ticket to put one wounded pilot of our choice back on duty at once.",
        {},
    )


@_kind("pilot-limit", ticket=True, needs=lambda s: s.enable_squadron_pilot_limits)
def _pilot_limit(score: int, context: Context) -> Worked:
    return (
        f"A squadron of our choice takes {score} more pilots, for good.",
        {"pilots": score},
    )


@_kind("aircraft-limit", ticket=True, needs=lambda s: s.enable_squadron_aircraft_limits)
def _aircraft_limit(score: int, context: Context) -> Worked:
    return (
        f"A squadron of our choice takes {score} more aircraft, for good.",
        {"aircraft": score},
    )


@_kind("recon", ticket=True, needs=_fog_of_war)
def _recon(score: int, context: Context) -> Worked:
    if context.game is not None and not any(
        context.game.theater.control_points_for(context.side.opponent)
    ):
        return None
    return _recon_line(score), {"sites": score}


def _recon_line(sites: int) -> str:
    return f"A ticket for {counted(sites, 'enemy base report')} of our choice."


@_kind("spy", ticket=True, needs=_fog_of_war)
def _spy(score: int, context: Context) -> Worked:
    return "A new spy for an allied base of our choice.", {}


def _spy_bases(game: Game, prize: Prize, picked: tuple[str, ...]) -> list[Choice]:
    return [
        Choice(str(cp.id), cp.name, "New agent", cp.position)
        for cp in game.theater.control_points_for(prize.side)
        if not cp.is_fleet and not cp.is_invisible
    ]


@_gives("spy", Step("Recruit at which base?", _spy_bases))
def _give_spy(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.spies.service import buy

    for cp in game.theater.control_points_for(prize.side):
        if picked == (str(cp.id),):
            try:
                agent = buy(game, prize.side, cp, reward=True)
            except ValueError as exc:
                raise CannotGive(str(exc)) from exc
            return f"{agent.name} joined at {cp.name}."
    raise CannotGive("Select a friendly base.")


@_kind("sigint", min_score=8, needs=_fog_of_war)
def _sigint(score: int, context: Context) -> Worked:
    if context.game is not None:
        from game.highcommand.intelligence import enemy_nodes

        if not any(enemy_nodes(context.game, context.side)):
            return None
    return "SIGINT reveals the enemy's whole air defence network.", {}


@_kind("enemy-plan", needs=_fog_of_war)
def _enemy_plan(score: int, context: Context) -> Worked:
    if score >= MAX_SCORE:
        return "The enemy's whole plan for next turn.", {"packages": None}
    return (
        f"{counted(score, 'package')} of the enemy's plan for next turn.",
        {"packages": score},
    )


@_kind("enemy-income")
def _enemy_income(score: int, context: Context) -> Worked:
    # A point takes an eleventh: ten points leave the enemy a tenth of its income.
    percent = math.floor(100 * score / 11)
    turns = half_up(score)
    return (
        f"The enemy's income cut by {percent}% for {_turns(turns)}.",
        {"percent": percent, "turns": turns},
    )


@_kind("enemy-repairs")
def _enemy_repairs(score: int, context: Context) -> Worked:
    percent = 10 * score
    turns = half_up(score)
    return (
        f"Enemy repairs take {percent}% more turns, at least one more, for "
        f"{_turns(turns)}.",
        {"percent": percent, "turns": turns},
    )


# ---------------------------------------------------------------- giving them


def _report_choices(game: Game, prize: Prize, picked: tuple[str, ...]) -> list[Choice]:
    from game.highcommand.intelligence import report_targets

    return [
        Choice(str(cp.id), cp.name, "Base intelligence", cp.position)
        for cp in report_targets(game, prize.side)
    ]


@_gives("recon", Step("Which enemy base?", _report_choices))
def _give_report(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.highcommand.intelligence import report_targets, observe

    for cp in report_targets(game, prize.side):
        if picked == (str(cp.id),):
            observe(game, prize.side, cp)
            return f"New intelligence on {cp.name} for turn {game.turn}."
    raise CannotGive("Select an enemy base without a current report.")


@_gives("sigint")
def _give_sigint(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.highcommand.intelligence import network_report

    intel = game.high_command_for(prize.side).intelligence
    intel.network = network_report(game, prize.side)
    intel.network_turn = game.turn
    return f"SIGINT report received for turn {game.turn} ({len(intel.network)} sites)."


@_gives("enemy-plan")
def _give_plan(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    intel = game.high_command_for(prize.side).intelligence
    # Orders are paid when the next turn begins. A manual planner may still be working.
    intel.plan_turn = game.turn
    intel.limit = prize.term("packages")
    scope = "all packages" if intel.limit is None else f"up to {intel.limit} packages"
    return f"Enemy air plan available for turn {game.turn} ({scope})."


def _our_pilots(game: Game, side: Player) -> list[tuple[Any, Pilot]]:
    """Every pilot of the side's still in the war, with his squadron."""
    gone = (
        PilotStatus.Dead,
        PilotStatus.Deserted,
        PilotStatus.Discharged,
        PilotStatus.TraitorJailed,
    )
    return [
        (squadron, pilot)
        for squadron in game.coalition_for(side).air_wing.iter_squadrons()
        for pilot in squadron.current_roster
        if pilot.status not in gone
    ]


def _broken_runways(game: Game, prize: Prize, picked: tuple[str, ...]) -> list[Choice]:
    return [
        Choice(cp.name, cp.name, str(cp.runway_status), cp.position)
        for cp in game.theater.controlpoints
        if cp.captured == prize.side
        and isinstance(cp, Airfield)
        and cp.runway_status.damaged
    ]


def _wounded_pilots(game: Game, prize: Prize, picked: tuple[str, ...]) -> list[Choice]:
    return [
        Choice(
            str(pilot.id),
            format_pilot_name(pilot.name, game.settings),
            f"{squadron.name}, {squadron.aircraft}: "
            f"{_turns(pilot.wounded_turns)} in hospital",
        )
        for squadron, pilot in _our_pilots(game, prize.side)
        if pilot.status is PilotStatus.Wounded
    ]


def _permanent_squadrons(game: Game, prize: Prize) -> Iterable[Squadron]:
    command = game.high_command_for(prize.side)
    loans = {loan.squadron.id for loan in command.loans}
    for squadron in game.coalition_for(prize.side).air_wing.iter_squadrons():
        if squadron.id not in loans:
            yield squadron


def _retirements(squadron: Squadron) -> list[Choice]:
    if not squadron.pilot_limits_enabled or squadron.unfilled_pilot_slots() > 0:
        return [Choice("vacancy", "Use an open slot")]
    return [
        Choice(
            str(p.id),
            "Retire " + format_pilot_name(p.name, squadron.settings),
            f"{p.record.xp} XP",
        )
        for p in squadron.available_pilots
        if not p.player and p.alive and p.loan_until is None
    ]


def _personnel_choices(
    game: Game, prize: Prize, picked: tuple[str, ...]
) -> list[Choice]:
    result = []
    for sq in _permanent_squadrons(game, prize):
        if prize.kind == "ace" and not _retirements(sq):
            continue
        if prize.kind in {"pilot-limit", "pilots"} and not sq.pilot_limits_enabled:
            continue
        if (
            prize.kind == "aircraft-limit"
            and not game.settings.enable_squadron_aircraft_limits
        ):
            continue
        result.append(
            Choice(
                str(sq.id),
                sq.name,
                f"{sq.aircraft} at {sq.location.name}",
                sq.location.position,
            )
        )
    return result


def _retirement_choices(
    game: Game, prize: Prize, picked: tuple[str, ...]
) -> list[Choice]:
    return next(
        (
            _retirements(sq)
            for sq in _permanent_squadrons(game, prize)
            if str(sq.id) == picked[0]
        ),
        [],
    )


_PERSONNEL_STEP = Step("Which squadron?", _personnel_choices)


@_gives("pilot-limit", _PERSONNEL_STEP)
@_gives("aircraft-limit", _PERSONNEL_STEP)
@_gives("pilots", _PERSONNEL_STEP)
@_gives(
    "ace",
    _PERSONNEL_STEP,
    Step("Which pilot should retire?", _retirement_choices, auto=True),
)
def _give_personnel(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.dcs.skills import xp_thresholds
    from game.squadrons.pilot import Pilot
    from game.highcommand.orders import Effect

    if len(picked) != (2 if prize.kind == "ace" else 1) or not any(
        c.key == picked[0] for c in _personnel_choices(game, prize, ())
    ):
        raise CannotGive("Choose an eligible squadron.")
    sq = next(s for s in _permanent_squadrons(game, prize) if str(s.id) == picked[0])
    if prize.kind == "pilot-limit":
        sq.pilot_limit_override = sq.pilot_limit + prize.term("pilots")
        return f"{sq.name} can now hold {sq.pilot_limit} pilots."
    if prize.kind == "aircraft-limit":
        sq.max_size += prize.term("aircraft")
        return f"{sq.name} can now hold {sq.max_size} aircraft."

    temporary = prize.kind == "pilots"
    skill = prize.term("skill") if temporary else "Ace"
    count = prize.term("pilots") if temporary else 1
    recruits = [Pilot.random(sq.faker) for _ in range(count)]
    if not temporary:
        if not any(c.key == picked[1] for c in _retirements(sq)):
            raise CannotGive("The pilot is no longer available.")
        if picked[1] != "vacancy":
            sq.discharge(next(p for p in sq.available_pilots if str(p.id) == picked[1]))
    for recruit in recruits:
        recruit.record.xp = xp_thresholds(game.settings)[RUNGS.index(skill)]
        if temporary:
            recruit.loan_until = game.turn + prize.term("turns")
        sq.current_roster.append(recruit)
        sq.joins_the_pool(recruit)
    label = f"{counted(count,skill+' pilot')} assigned to {sq.name}"
    if temporary:
        game.high_command_for(prize.side).effects.append(
            Effect(prize.kind, label, sq.name, game.turn + prize.term("turns"))
        )
    return label + "."


@_gives("faction-xp")
def _give_experience(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.highcommand.orders import Effect

    percent = prize.term("percent")
    game.high_command_for(prize.side).effects.append(
        Effect(
            prize.kind,
            f"+{percent:g}% pilot XP",
            "High Command",
            game.turn + prize.term("turns"),
            xp_percent=percent,
        )
    )
    return prize.line


@_gives("package-xp")
def _give_package_experience(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    # Already included in the sortie XP and promotion checks at debrief.
    return (
        prize.line
        if dict(prize.terms).get("credited")
        else "No flying package was credited with the destruction."
    )


@_gives("cash")
def _give_cash(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    amount = Income(game, prize.side).total * prize.term("income_share")
    game.coalition_for(prize.side).adjust_budget(amount)
    return f"{money(amount)} added to our budget."


@_gives("morale")
def _give_morale(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    points = prize.term("points")
    pilots = _our_pilots(game, prize.side)
    for _, pilot in pilots:
        pilot.morale = clamp(pilot.morale + points)
    return f"+{points} morale for our {counted(len(pilots), 'pilot')}."


@_gives("hospital")
def _give_hospital(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    turns = prize.term("turns")
    wounded = [
        p for _, p in _our_pilots(game, prize.side) if p.status is PilotStatus.Wounded
    ]
    if not wounded:
        return "None of our pilots was in hospital."
    for pilot in wounded:
        pilot.wounded_turns -= turns
        if pilot.wounded_turns <= 0:
            pilot.recover()
    back = sum(1 for pilot in wounded if pilot.status is PilotStatus.Active)
    return (
        f"{counted(len(wounded), 'wounded pilot')} out of hospital {_turns(turns)} "
        f"early, {back} of them at once."
    )


@_gives("runway", Step("Which runway?", _broken_runways))
def _give_runway(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    base = next(cp for cp in game.theater.controlpoints if cp.name == picked[0])
    base.runway_status.repair()
    return f"The runway at {base.name} is repaired."


@_gives("heal", Step("Which pilot?", _wounded_pilots))
def _give_heal(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    squadron, pilot = next(
        (squadron, pilot)
        for squadron, pilot in _our_pilots(game, prize.side)
        if str(pilot.id) == picked[0]
    )
    pilot.recover()
    name = format_pilot_name(pilot.name, game.settings)
    return f"{name}, of {squadron.name}, is back on duty."


def _air_defence_sites(
    game: Game, prize: Prize, picked: tuple[str, ...]
) -> list[Choice]:
    """Every air defence site of ours, whatever stands there now: a battery, a radar
    and a jammer can each take the others' place."""
    sites = sorted(
        (
            tgo
            for tgo in game.theater.ground_objects
            if isinstance(tgo, IadsGroundObject)
            and tgo.control_point.captured == prize.side
        ),
        key=lambda tgo: tgo.name,
    )
    return [
        Choice(
            str(tgo.id),
            tgo.name,
            f"{_standing(tgo)}, at {tgo.control_point.name}",
            tgo.position,
        )
        for tgo in sites
    ]


def _standing(tgo: IadsGroundObject) -> str:
    if not tgo.groups or not any(True for _ in tgo.units):
        return "Empty"
    if tgo.is_dead:
        return "Destroyed"
    return site_name(tgo)


def _air_defence_types(
    game: Game, prize: Prize, picked: tuple[str, ...]
) -> list[Choice]:
    return [
        Choice(group.name, group.name, listed(sorted({str(u) for u in group.units})))
        for group in _band_groups(game, prize)
    ]


def _band_groups(game: Game, prize: Prize) -> list[Any]:
    band = GroupTask[prize.term("band")]
    forces = game.coalition_for(prize.side).armed_forces
    return sorted(forces.groups_for_task(band), key=lambda group: group.name)


@_gives(
    "sam",
    Step("Where?", _air_defence_sites),
    Step("Which system?", _air_defence_types, auto=True),
)
def _give_sam(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.highcommand.placing import place
    from game.server import EventStream

    site = next(tgo for tgo in game.theater.ground_objects if str(tgo.id) == picked[0])
    force_group = next(g for g in _band_groups(game, prize) if g.name == picked[1])
    EventStream.put_nowait(place(game, site, force_group))
    return f"{force_group.name} set up at {site.name}."


def _lend(
    game: Game,
    side: Player,
    aircraft: Any,
    count: int,
    turns: int,
    task: FlightType,
    front: bool,
    base: Optional[ControlPoint] = None,
) -> str:
    from game.highcommand.loans import lend

    loan = lend(game, side, aircraft, count, turns, task, front, base)
    if loan is None:
        raise CannotGive(f"None of our bases has room for {count} {aircraft}.")
    game.high_command_for(side).loans.append(loan)
    squadron = loan.squadron
    return (
        f"{squadron.name} joins us at {squadron.location.name} with "
        f"{squadron.owned_aircraft} {aircraft}, until turn {loan.until}."
    )


def _support_aircraft(game: Game, side: Player, task: FlightType) -> Any:
    faction = game.coalition_for(side).faction
    fleet = faction.awacs if task is FlightType.AEWC else faction.tankers
    types = _support_types(fleet, task)
    if not types:
        raise CannotGive("Our side has no aircraft for it.")
    return types[0]


def _support_task(prize: Prize) -> FlightType:
    return FlightType.AEWC if prize.kind == "awacs" else FlightType.REFUELING


def _support_bases(game: Game, prize: Prize, picked: tuple[str, ...]) -> list[Choice]:
    from game.highcommand.loans import loan_bases

    try:
        aircraft = _support_aircraft(game, prize.side, _support_task(prize))
    except CannotGive:
        return []
    return [
        Choice(str(base.id), base.name, position=base.position)
        for base in loan_bases(game, prize.side, aircraft, 1)
    ]


def _give_support(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.highcommand.loans import loan_bases

    task = _support_task(prize)
    aircraft = _support_aircraft(game, prize.side, task)
    if len(picked) != 1:
        raise CannotGive("Choose a base for the squadron.")
    base = next(
        (
            base
            for base in loan_bases(game, prize.side, aircraft, 1)
            if str(base.id) == picked[0]
        ),
        None,
    )
    if base is None:
        raise CannotGive("The selected base can no longer take this squadron.")
    return _lend(game, prize.side, aircraft, 1, prize.term("turns"), task, False, base)


@_gives("awacs", Step("Which base?", _support_bases))
def _give_awacs(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    return _give_support(game, prize, picked)


@_gives("tanker", Step("Which base?", _support_bases))
def _give_tanker(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    return _give_support(game, prize, picked)


def _squadron_aircraft(game: Game, prize: Prize) -> Optional[AircraftType]:
    wanted = prize.term("type")
    return next(
        (
            a
            for a in game.coalition_for(prize.side).faction.aircraft
            if a.display_name == wanted
        ),
        None,
    )


def _squadron_bases(game: Game, prize: Prize, picked: tuple[str, ...]) -> list[Choice]:
    from game.highcommand.loans import loan_bases

    aircraft = _squadron_aircraft(game, prize)
    if aircraft is None:
        return []
    return [
        Choice(str(base.id), base.name, position=base.position)
        for base in loan_bases(game, prize.side, aircraft, prize.term("aircraft"))
    ]


@_gives("squadron", Step("Which base?", _squadron_bases))
def _give_squadron(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.highcommand.loans import loan_bases

    aircraft = _squadron_aircraft(game, prize)
    if aircraft is None:
        raise CannotGive(f"Our side no longer flies the {prize.term('type')}.")
    if len(picked) != 1:
        raise CannotGive("Choose a base for the squadron.")
    base = next(
        (
            base
            for base in loan_bases(game, prize.side, aircraft, prize.term("aircraft"))
            if str(base.id) == picked[0]
        ),
        None,
    )
    if base is None:
        raise CannotGive("The selected base can no longer take this squadron.")
    task = next(
        (task for task in COMBAT_TASKS if task in aircraft.task_priorities),
        FlightType.BARCAP,
    )
    return _lend(
        game,
        prize.side,
        aircraft,
        prize.term("aircraft"),
        prize.term("turns"),
        task,
        True,
        base,
    )


@_gives("discount")
@_gives("faster-repairs")
@_gives("enemy-income")
@_gives("enemy-repairs")
def _give_economic_effect(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.highcommand.benefits import EconomicEffect

    game.high_command_for(prize.side).effects.append(
        EconomicEffect(
            prize.kind,
            prize.line.rstrip("."),
            "High Command",
            game.turn + prize.term("turns"),
            percent=prize.term("percent"),
            category=dict(prize.terms).get("on", ""),
        )
    )
    return prize.line


def _reinforcement_options(
    game: Game, prize: Prize, picked: tuple[str, ...]
) -> list[Choice]:
    from game.highcommand.benefits import reinforcements

    return [
        Choice(
            str(s.id),
            s.name,
            f"{n} {s.aircraft} at {s.location.name}",
            s.location.position,
        )
        for s, n in reinforcements(game, prize)
    ]


@_gives("aircraft", Step("Which squadron?", _reinforcement_options))
@_gives("loaned-aircraft", Step("Which squadron?", _reinforcement_options))
def _give_reinforcements(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    from game.highcommand.benefits import EconomicEffect, reinforcements

    for sq, n in reinforcements(game, prize):
        if picked != (str(sq.id),):
            continue
        label = f"{n} {sq.aircraft} delivered to {sq.name}"
        if prize.kind == "loaned-aircraft":
            turns = prize.term("turns")
            label += f" on loan for {_turns(turns)}"
            game.high_command_for(prize.side).effects.append(
                EconomicEffect(
                    prize.kind,
                    label,
                    sq.name,
                    game.turn + turns,
                    squadron_id=str(sq.id),
                    aircraft=n,
                    losses=sq.destroyed_aircraft,
                )
            )
        sq.owned_aircraft += n
        sq.untasked_aircraft += n
        return label + "."
    raise CannotGive("Select a permanent squadron with enough free parking.")


def _armour_bases(game: Game, prize: Prize, picked: tuple[str, ...]) -> list[Choice]:
    return [
        Choice(
            str(cp.id),
            cp.name,
            "Front line" if cp.front_lines else "Reserve",
            cp.position,
        )
        for cp in game.theater.control_points_for(prize.side)
        if cp.can_deploy_ground_units
    ]


@_gives("armour", Step("Which base or front?", _armour_bases))
def _give_armour(game: Game, prize: Prize, picked: tuple[str, ...]) -> str:
    cp = next(
        (
            c
            for c in game.theater.control_points_for(prize.side)
            if picked == (str(c.id),) and c.can_deploy_ground_units
        ),
        None,
    )
    if cp is None:
        raise CannotGive("Select a friendly base that can deploy ground units.")
    fleet = {
        u.variant_id: u for u in game.coalition_for(prize.side).faction.frontline_units
    }
    try:
        units = {fleet[key]: n for key, n in prize.term("variants")}
    except KeyError as exc:
        raise CannotGive("The faction cannot field these vehicles.") from exc
    cp.base.commission_units(units)
    return f"{sum(units.values())} armoured vehicles delivered to {cp.name}."
