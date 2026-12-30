"""Campaign, DCS and intelligence boundaries of agent operations."""

from __future__ import annotations

import pickle
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from dcs import Mission
from dcs.mapping import Point
from dcs.terrain import Caucasus

from game.aircraftmaintenance import parse_reports
from game.ato.flighttype import FlightType
from game.ato.package import Package
from game.dcs.skills import SKILL_LADDER
from game.debriefing import Debriefing
from game.espionage import BaseReport, reported_base_name
from game.groundmovement.journey import GroundJourney, GroundRoute, GroundSegment
from game.groundmovement.orders import GroundPosition
from game.groundmovement.settings import distance_per_turn
from game.highcommand.intelligence import Intelligence, intelligence_view
from game.missiongenerator.convoygenerator import ConvoyGenerator
from game.server.agentmovements import AgentMovementJs
from game.server.eventstream.models import GameUpdateEventsJs
from game.settings import Settings
from game.sim.gameupdateevents import GameUpdateEvents
from game.sim.missionresultsprocessor import MissionResultsProcessor
from game.spies.air import (
    AgentZone,
    commit,
    operations,
    release,
    restore_agent_tasks,
    transports,
)
from game.spies.reports import command_history, discover, leave, refresh_live, report
from game.spies.service import (
    NM,
    agent_exposed,
    badge,
    budgets,
    buy,
    check_order,
    move,
    point,
    service,
)
from game.spies.turn import advance, chances, defenders, difficulty, resolve, traitor
from game.squadrons.pilot import PilotStatus
from game.theater.player import Player
from game.unitmap import AgentConvoy, UnitMap

BLUE, RED = Player.BLUE, Player.RED


@pytest.fixture
def world() -> Any:
    terrain = Caucasus()

    def base(side: Player, x: int) -> Any:
        return NS(
            id=uuid4(),
            captured=side,
            starting_coalition=side,
            position=Point(x, 0, terrain),
            is_fleet=False,
            is_invisible=False,
            is_fob=False,
            last_capture_turn=None,
            name=side.name,
            ground_objects=[],
            squadrons=[
                NS(name="Seventh", aircraft=NS(display_name="Jet"), owned_aircraft=4)
            ],
            base=NS(armor={Mock(display_name="Truck"): 3}),
            runway_is_destroyable=True,
            runway_status=NS(damaged=True, repair_turns_remaining=1),
            total_aircraft_parking=lambda _: 12,
            income_per_turn=12,
        )

    def coalition() -> Any:
        c = NS(budget=20, transfers=[], air_wing=NS(iter_squadrons=lambda: []))
        c.adjust_budget = lambda amount: setattr(c, "budget", c.budget + amount)
        return c

    home, away = base(BLUE, 0), base(RED, 50000)
    bases = [home, away]
    blue, red = coalition(), coalition()
    commands = {
        side: NS(intelligence=Intelligence(), orders=[]) for side in (BLUE, RED)
    }
    ato = NS(packages=[])
    return NS(
        settings=Settings(espionage_enabled=True),
        turn=4,
        base_reports={},
        home=home,
        away=away,
        blue=blue,
        red=red,
        coalitions=[blue, red],
        coalition_for=lambda side: blue if side.is_blue else red,
        high_command_for=commands.get,
        ato_for=lambda _: ato,
        theater=NS(
            controlpoints=bases,
            terrain=terrain,
            is_on_land=lambda _: True,
            control_points_for=lambda side: [b for b in bases if b.captured == side],
        ),
    )


def test_initial_staff_purchase_reward_idle_and_capture(world: Any) -> None:
    g = world
    net = service(g)
    assert len(net.agents) == 4 and badge(g, g.home) == 2 and badge(g, g.away) == 0
    recruit = buy(g, BLUE, g.home)
    assert g.blue.budget == 0
    with pytest.raises(ValueError):
        buy(g, BLUE, g.home)
    reward = buy(g, BLUE, g.home, reward=True)
    recruit.xp = 400
    assert defenders(net, g.home)[0] == recruit and reward not in defenders(net, g.home)
    g.home.captured = RED
    g.turn += 1
    advance(g)
    assert len(net.agents) == 6 and not net.at(RED, g.home.id)
    assert all(
        a.site is None and a.position.x == 20 * NM for a in net.agents if a.side == BLUE
    )
    assert any("Displaced" in text for _, _, text in net.news)
    assert len(pickle.loads(pickle.dumps(net)).agents) == 6


def test_loading_existing_campaign_uses_initial_owner(world: Any) -> None:
    assert badge(world, world.home) == 2
    assert not hasattr(world, "spy_service")
    world.home.captured = RED
    assert badge(world, world.home) == 0
    net = service(world)
    assert len(net.agents) == 4 and not net.at(RED, world.home.id)
    assert len([a for a in net.agents if a.side == BLUE and a.site is None]) == 2
    world.settings.espionage_enabled = False
    assert badge(world, world.away) == 0
    with pytest.raises(ValueError):
        buy(world, RED, world.away)


def test_agent_jeeps_move_once_and_only_the_destroyed_passenger_is_lost(
    world: Any,
) -> None:
    g = world
    for coalition, country in [(g.blue, "USA"), (g.red, "Russia")]:
        coalition.faction = NS(country=NS(name=country))
        coalition.transfers = NS(convoys=[])
    net = service(g)
    road, offroad = budgets(g)
    start = point(g.home)
    turn = GroundPosition(road / 2, 0)
    end = GroundPosition(turn.x, offroad)
    route = GroundRoute((GroundSegment(start, turn), GroundSegment(turn, end, False)))
    first, second = net.at(BLUE, g.home.id)
    enemy = net.at(RED, g.away.id)[0]
    for agent in (first, second, enemy):
        agent.stop(start)
        agent.journey = GroundJourney(route, last_advanced_turn=g.turn)
    first.destination = g.away.id
    markers = AgentMovementJs.all_in_game(g)
    assert [m.id for m in markers] == [first.id, second.id]
    assert [m.destination for m in markers] == [g.away.name, "GPS position"]
    assert markers[0].position.lat == pytest.approx(g.home.position.latlng().lat)
    change = GameUpdateEvents(agent_movements_changed=True)
    assert not change.empty
    assert GameUpdateEventsJs.from_events(change, g).agent_movements == markers

    def generate() -> tuple[Mission, UnitMap]:
        mission = Mission(g.theater.terrain)
        units = UnitMap()
        ConvoyGenerator(mission, g, units).generate()
        return mission, units

    mission, units = generate()
    assert len(units.convoys) == 3
    groups = mission.country("USA").vehicle_group
    assert len(groups) == 2
    assert groups[0].start_time != groups[1].start_time
    jeep = groups[0]
    assert len(jeep.units) == 1 and jeep.units[0].type == "UAZ-469"
    assert len(jeep.points) == 3
    assert [p.action.value for p in jeep.points] == ["On Road", "On Road", "Off Road"]
    assert jeep.points[-1].position.y == pytest.approx(offroad / 2)
    assert all(
        a.journey and a.journey.position == start for a in (first, second, enemy)
    )
    name = str(jeep.units[0].name)
    passenger = units.convoys[name].convoy
    assert isinstance(passenger, AgentConvoy) and passenger.agent_id == first.id
    debrief = Debriefing({"dead_events": [name], "kill_events": [name]}, g, units)
    assert len(debrief.ground_losses.player_convoy) == 1
    assert first in net.agents
    MissionResultsProcessor.commit_convoy_losses(debrief)
    MissionResultsProcessor.commit_convoy_losses(debrief)
    assert first not in net.agents and second in net.agents and enemy in net.agents
    assert net.reserved(BLUE, g.away.id) == 0
    assert len(net.news) == 1 and "Jeep destroyed" in net.news[0][2]
    enemy_name = str(mission.country("Russia").vehicle_group[0].units[0].name)
    enemy_debrief = Debriefing({"dead_events": [enemy_name]}, g, units)
    assert len(enemy_debrief.ground_losses.enemy_convoy) == 1
    MissionResultsProcessor.commit_convoy_losses(enemy_debrief)
    assert enemy not in net.agents and second in net.agents
    assert net.news[-1][1] == RED
    g.turn += 1
    advance(g)
    assert second.position.z == pytest.approx(jeep.points[-1].position.y)
    moved = AgentMovementJs.all_in_game(g)
    assert len(moved) == 1 and moved[0].position != markers[1].position
    next_mission, _ = generate()
    vehicle = next_mission.country("USA").vehicle_group[0].units[0]
    assert vehicle.position.y == pytest.approx(second.position.z)
    g.turn += 1
    advance(g)
    assert GameUpdateEventsJs.from_events(change, g).agent_movements == []
    assert not generate()[1].convoys


def test_agent_markers_and_jeeps_respect_espionage_and_convoy_settings(
    world: Any,
) -> None:
    g = world
    assert AgentMovementJs.all_in_game(g) == [] and not hasattr(g, "spy_service")
    agent = service(g).at(BLUE, g.home.id)[0]
    agent.stop(point(g.home))
    agent.journey = GroundJourney(
        GroundRoute.from_points([point(g.home), point(g.away)])
    )
    g.settings.perf_disable_convoys = True
    units = UnitMap()
    ConvoyGenerator(Mission(g.theater.terrain), g, units).generate()
    assert not units.convoys and len(AgentMovementJs.all_in_game(g)) == 1
    g.settings.espionage_enabled = False
    assert AgentMovementJs.all_in_game(g) == []
    ConvoyGenerator(Mission(g.theater.terrain), g, units).generate_agent_convoys()
    assert not units.convoys


def test_overland_uses_shared_budgets_and_reserves_slots(world: Any) -> None:
    g = world
    net = service(g)
    road, offroad = budgets(g)
    assert road == 1.5 * distance_per_turn(g.settings, on_road=True)
    assert offroad == 1.5 * distance_per_turn(g.settings, on_road=False)
    a, b = net.at(BLUE, g.home.id)
    c = buy(g, BLUE, g.home)
    g.away.position.x = 1.5 * road
    with patch("game.spies.service.CampaignGroundRouter.for_game") as factory:
        router = factory.return_value
        router.base_access_position.side_effect = point
        router.plan.side_effect = lambda start, end, *_: GroundRoute.from_points(
            [start, end]
        )
        assert move(g, a, g.away) == 2
        move(g, b, g.away)
        factory.assert_called_with(g, BLUE, covert=True)
        with pytest.raises(ValueError, match="Two agents"):
            check_order(g, c, g.away)
        gps = GroundPosition(10, 30)
        move(g, c, gps=gps)
        router.validate_destination.assert_called_once_with(gps)
    g.turn += 1
    advance(g)
    advance(g)
    assert a.position.x == pytest.approx(road) and a.site is None
    assert c.position == gps and not c.journey and c.site is None
    g.turn += 1
    with patch("game.spies.turn.random.randint", return_value=100):
        advance(g)
    assert badge(g, g.away) == 2
    assert net.reports[BLUE, g.away.id].level == 2


def test_progress_low_roll_live_updates_and_last_departure(world: Any) -> None:
    g = world
    net = service(g)
    base = g.away
    facility: Any = NS(
        id=uuid4(),
        category="factory",
        control_point=base,
        is_dead=False,
        obj_name="Site",
        name="Site",
    )
    base.ground_objects.append(facility)
    a = net.recruit(BLUE, base)
    b = net.recruit(BLUE, base)
    assert reported_base_name(g, facility) == "Base unknown"
    resolve(g, a, base, 100, {})
    refresh_live(g)
    first = g.base_reports[base.id]
    assert first.squadrons.total == 4 and first.airfield.occupied == 4
    assert first.ground.source == "Unknown" and first.transfers is None
    assert net.reports[BLUE, base.id].details == {"Flight plans": ()}
    g.turn += 1
    base.squadrons[0].owned_aircraft = 2
    resolve(g, a, base, 35, {})
    refresh_live(g)
    assert net.reports[BLUE, base.id].level == 1
    assert g.base_reports[base.id].squadrons.total == 2 and first.squadrons.total == 4
    resolve(g, b, base, 100, {})
    refresh_live(g)
    assert g.base_reports[base.id].ground.total == 3
    assert g.base_reports[base.id].transfers == ()
    assert "Workshop" in net.reports[BLUE, base.id].details
    assert reported_base_name(g, facility) == "Base unknown"
    g.turn += 1
    resolve(g, a, base, 100, {})
    refresh_live(g)
    assert reported_base_name(g, facility) == base.name
    resolve(g, a, base, 1, {})
    d = net.reports[BLUE, base.id]
    assert net.reports[BLUE, base.id].active
    resolve(g, b, base, 1, {})
    assert not d.active
    g.turn += 1
    base.squadrons[0].owned_aircraft = 0
    refresh_live(g)
    assert "1 turn old" in d.date(g.turn)
    assert g.base_reports[base.id].squadrons.total == 2


def test_partial_report_keeps_older_recon_ground_data(world: Any) -> None:
    g = world
    base = g.away
    g.base_reports[base.id] = old = BaseReport.observe(g, base, g.turn - 1)
    base.base.armor = {}
    a = service(g).recruit(BLUE, base)
    discover(g, base, a)
    refresh_live(g)
    assert g.base_reports[base.id].ground == old.ground


def test_exposure_warning_is_private_and_lasts_until_recovery(world: Any) -> None:
    g = world
    assert not agent_exposed(g, g.away)
    net = service(g)
    enemy = net.recruit(RED, g.home)
    resolve(g, enemy, g.home, 1, {})
    assert not agent_exposed(g, g.home)
    agent = net.recruit(BLUE, g.away)
    resolve(g, agent, g.away, 1, {})
    assert not badge(g, g.away) and agent_exposed(g, g.away)
    agent.flight = uuid4()
    net.recruit(BLUE, g.away)
    assert badge(g, g.away) == 1 and agent_exposed(g, g.away)
    g.settings.espionage_enabled = False
    assert not agent_exposed(g, g.away)
    g.settings.espionage_enabled = True
    agent.stop(point(g.home), g.home)
    assert not agent_exposed(g, g.away)


@pytest.mark.parametrize("side", [BLUE, RED])
def test_capturing_the_site_rescues_an_exposed_agent(world: Any, side: Player) -> None:
    g = world
    base = g.away if side == BLUE else g.home
    net = service(g)
    agent = net.recruit(side, base)
    resolve(g, agent, base, 1, {})
    deadline = agent.extraction
    assert deadline == g.turn
    base.captured = side
    g.turn += 1
    advance(g)
    assert agent.extraction is None and agent.position == point(base)
    assert agent in net.at(side, base.id) and agent.owner == side
    assert not agent_exposed(g, base)


def test_capture_after_one_turn_pays_only_two_defenders(world: Any) -> None:
    g = world
    net = service(g)
    guards = defenders(net, g.home)
    idle = buy(g, BLUE, g.home)
    a = net.recruit(RED, g.home)
    assert chances(a, g.home, guards)[0] > chances(a, g.home, [])[0]
    assert chances(a, g.home, guards)[1] < chances(a, g.home, [])[1]
    g.turn += 1
    with patch("game.spies.turn.random.randint", return_value=1):
        advance(g)
        advance(g)
    assert a.extraction == g.turn and a in net.agents
    assert a.position.x == 5 * NM and not net.at(RED, g.home.id)
    g.turn += 1
    advance(g)
    assert a not in net.agents
    assert all(guard.xp == 150 for guard in guards) and idle.xp == 100
    assert any("captured" in e.detail for e in g.campaign_notifications.events)


def test_pilot_stays_until_jailed_and_cannot_be_moved(world: Any) -> None:
    g = world
    pilot: Any = NS(
        id=uuid4(),
        name="Ghost",
        player=False,
        loan_until=None,
        status=PilotStatus.Active,
    )
    sq: Any = NS(
        settings=g.settings,
        coalition=NS(game=g),
        location=g.home,
        player=BLUE,
        pilot_skill=lambda p: SKILL_LADDER[3],
        discharge=Mock(),
    )
    with patch("game.spies.turn.random.random", return_value=0):
        assert traitor(sq, pilot)
        assert traitor(sq, pilot)
    (a,) = service(g).at(RED, g.home.id)
    assert a.skill == 3 and pilot.status == PilotStatus.Active
    with pytest.raises(ValueError):
        check_order(g, a, g.away)
    resolve(g, a, g.home, 1, {pilot.id: (sq, pilot)})
    sq.discharge.assert_called_once_with(pilot)
    assert pilot.status == PilotStatus.TraitorJailed and a not in service(g).agents


def test_command_center_stages_are_private_and_dated(world: Any) -> None:
    g = world
    site = NS(
        id=uuid4(),
        name="HQ",
        category="commandcenter",
        position=g.away.position,
        control_point=g.away,
        is_dead=False,
    )
    g.away.ground_objects.append(site)
    net = service(g)
    a = net.recruit(BLUE, site)
    assert difficulty(site) > difficulty(g.away)
    g.game_stats = NS(data_per_turn=[NS(enemy_units=NS(income=90))])
    with patch(
        "game.income.Income",
        return_value=NS(
            multiplier=1, total=90, buildings=[NS(name="Garage", income=78)]
        ),
    ):
        discover(g, site, a)
        refresh_live(g)
        d = net.reports[BLUE, site.id]
        assert d.income == 90 and not d.buildings and not d.statistics
        from qt_ui.windows.intel.model import undisclosed_economy

        assert undisclosed_economy(g).sections[1].subtotal is None
        discover(g, site, a)
        refresh_live(g)
        assert d.buildings == (("Garage", 78),) and command_history(g, "income") == {
            4: 90
        }
        assert undisclosed_economy(g).sections[1].subtotal == 78
        assert "High Command" not in d.details
        discover(g, site, a)
        refresh_live(g)
        assert "High Command" in d.details
        assert "agent_reports" in intelligence_view(g, BLUE)
        assert "agent_reports" not in intelligence_view(g, RED)
        a.stop(a.position)
        leave(g, BLUE, site.id)
        g.turn += 1
        g.red.budget = 0
        refresh_live(g)
        assert d.balance == 20 and not d.active


@pytest.mark.parametrize(
    "recovery,expected", [(False, "Agent Infiltration"), (True, "Agent Exfiltration")]
)
def test_agent_zone_restores_legacy_ato_task(
    world: Any, recovery: bool, expected: str
) -> None:
    pos = world.away.position
    prefix = "Extract" if recovery else "Insert"
    zone = AgentZone(f"{prefix} Agent 001", pos, BLUE, uuid4(), recovery, pos)
    task = FlightType.from_name(expected)
    assert list(zone.mission_types(BLUE)) == [task, FlightType.ESCORT]
    assert list(zone.mission_types(RED)) == []
    package = Package(zone, Mock())
    waypoint = NS(description=zone.name, pretty_name=zone.name)
    plan = NS(waypoints=[waypoint])
    flight: Any = NS(
        flight_type=FlightType("Agent transport"),
        is_helo=True,
        _flight_plan_builder=NS(existing_flight_plan=plan),
    )
    package.flights.append(flight)
    world.blue.ato = NS(packages=[package])
    world.red.ato = NS(packages=[])
    restore_agent_tasks(world)
    assert package.primary_task is task and flight.flight_type is task
    assert package.target.name == waypoint.pretty_name == "Agent 001"
    assert (
        "1 nm of the orange smoke" if recovery else "anywhere within 10 nm"
    ) in waypoint.description
    assert pickle.loads(pickle.dumps(task)) is task


@pytest.mark.parametrize("recovery", [False, True])
def test_air_transfer_requires_matching_flight_and_turn(
    world: Any, recovery: bool
) -> None:
    g = world
    net = service(g)
    a = net.recruit(BLUE, g.away if recovery else g.home)
    flight: Any = NS(
        id=uuid4(),
        flight_type=(
            FlightType.AGENT_EXFILTRATION if recovery else FlightType.AGENT_INFILTRATION
        ),
        blue=BLUE,
        is_helo=recovery,
        departure=g.home,
        coalition=NS(game=g),
    )
    if recovery:
        resolve(g, a, g.away, 1, {})
    sq = NS(
        location=g.home,
        aircraft=NS(helicopter=False),
        capable_of=lambda t: True,
        can_fulfill_flight=lambda n: True,
    )
    g.blue.air_wing.iter_squadrons = lambda: [sq]
    assert bool(transports(g, a)) != recovery
    a.flight = flight.id
    a.destination = g.away.id
    mapping = NS(aircraft={"lift": NS(flight=flight)})
    config = operations(g, mapping.aircraft)["lift"]
    assert config["radius"] == (1 if recovery else 10) * NM
    assert config["task"] == (
        "Agent Exfiltration" if recovery else "Agent Infiltration"
    )
    assert config["recover"] is recovery
    center = a.position if recovery else point(g.away)
    assert (config["x"], config["z"]) == (center.x, center.z)
    with patch.object(
        flight,
        "flight_type",
        FlightType.AGENT_INFILTRATION if recovery else FlightType.AGENT_EXFILTRATION,
    ):
        assert operations(g, mapping.aircraft) == {}
    debrief: Any = NS(
        unit_map=mapping,
        state_data=NS(
            aircraft_damage=parse_reports([dict(unit="lift", agent_transfer="wrong")])
        ),
    )
    commit(g, debrief)
    assert operations(g, mapping.aircraft) == {"lift": config}
    debrief.state_data.aircraft_damage = parse_reports(
        [dict(unit="lift", agent_transfer=config["token"])]
    )
    commit(g, debrief)
    assert a.flight is None and a.extraction is None
    assert a.site == (g.home if recovery else g.away).id
    assert operations(g, mapping.aircraft) == {}
    a.flight = flight.id
    a.destination = g.away.id
    release(flight)
    assert a.destination is None and a.flight is None


@pytest.mark.parametrize("helo,recover", [(False, False), (True, False), (True, True)])
def test_lua_requires_correct_radius_and_flight_state(
    helo: bool, recover: bool
) -> None:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    lua.execute("""
        timer={getTime=function() return 5 end,scheduleFunction=function() end}
        world={event={},addEventHandler=function() end}
        Unit={getByName=function() end}
        messages,smoke,log=0,0,0
        trigger={smokeColor={Orange=3},action={
            outTextForUnit=function(id,text) assert(id==42) messages=messages+1 end,
            smoke=function() smoke=smoke+1 end}}
        land={getHeight=function() return 0 end}
        env={info=function() end,warning=error}
        function MISSION_LOG_AGENT_TRANSFER(unit, text) log=log+1 logged=text end
        craft={isExist=function() return true end,getLife=function() return 1 end,
            getLife0=function() return 1 end, getPoint=function() return {x=x,y=0,z=0} end,
            inAir=function() return airborne end,getID=function() return 42 end,
            getPlayerName=function() return 'pilot' end}
        area={token="confirmed",label="Agent",x=0,z=0}
        ESCALATION_AIRCRAFT_MAINTENANCE={units={"lift"},agents={lift=area}}
    """)
    gl = lua.globals()
    gl.area.helo = helo
    gl.area.recover = recover
    gl.area.task = "Agent Exfiltration" if recover else "Agent Infiltration"
    gl.area.radius = (1 if recover else 10) * NM
    lua.execute(
        Path("resources/plugins/base/aircraft_maintenance.lua").read_text(
            encoding="utf-8"
        )
    )
    sample = gl.EscalationAircraftMaintenance.sample
    state = gl.aircraft_damage_state[1]
    gl.airborne = False
    gl.x = 0
    sample("lift", gl.craft)
    assert state.agent_transfer is None
    gl.x = gl.area.radius + 1
    gl.airborne = True
    sample("lift", gl.craft)
    assert state.agent_transfer is None
    if helo:
        # A landing just beyond the smoke radius is still within the much
        # larger area that would count for an infiltration.
        gl.airborne = False
        sample("lift", gl.craft)
        assert state.agent_transfer is None
        gl.airborne = True
    gl.x = gl.area.radius
    if helo:
        sample("lift", gl.craft)
        assert state.agent_transfer is None
        gl.airborne = False
    sample("lift", gl.craft)
    sample("lift", gl.craft)
    assert state.agent_transfer == "confirmed" and gl.messages == gl.log == 1
    assert gl.smoke == int(recover)
    assert gl.logged.startswith(f"{gl.area.task} successful")


def test_high_command_ticket_spends_no_money_and_respects_ownership(world: Any) -> None:
    from game.highcommand.prizes import CannotGive, Prize, kind_of

    g = world
    prize = Prize("spy", 5, True, "Agent")
    kind = kind_of(prize)
    assert kind and kind.give and kind.needs(g.settings)
    with pytest.raises(CannotGive):
        kind.give(g, prize, (str(g.away.id),))
    kind.give(g, prize, (str(g.home.id),))
    assert len(service(g).at(BLUE, g.home.id)) == 3 and g.blue.budget == 20
    g.settings.espionage_enabled = False
    assert not kind.needs(g.settings)


def test_one_success_at_an_installation_records_mixed_units(world: Any) -> None:
    site = NS(
        id=uuid4(),
        name="Depot",
        category="ware",
        position=world.away.position,
        is_iads=False,
        control_point=world.away,
        is_dead=False,
        units=[
            NS(unit_type="Truck", alive=True),
            NS(unit_type=None, name="Warehouse", alive=True),
            NS(unit_type="Car", alive=False),
        ],
    )
    world.away.ground_objects.append(site)
    net = service(world)
    a = net.recruit(BLUE, site)
    resolve(world, a, site, 100, {})
    refresh_live(world)
    assert net.reports[BLUE, site.id].details["Site inventory"] == (
        "1× Truck",
        "1× Warehouse",
    )
    assert difficulty(site) < difficulty(world.away)
    assert badge(world, site) == 1


def test_enemy_gets_an_extraction_attempt(world: Any) -> None:
    from game.spies.turn import after_planning

    a = service(world).recruit(RED, world.home)
    resolve(world, a, world.home, 1, {})
    sq = NS(
        location=world.away,
        aircraft=NS(helicopter=True),
        can_fulfill_flight=lambda n: True,
        capable_of=lambda t: True,
    )
    world.red.air_wing.iter_squadrons = lambda: [sq]
    with patch("game.spies.air.schedule") as schedule, patch("game.spies.turn.move"):
        after_planning(world, Mock())
    schedule.assert_called_once_with(world, a, sq, None)


def test_enemy_base_espionage_tab_warns_until_recovery(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QApplication
    from qt_ui.windows.basemenu.QBaseMenuTabs import QBaseMenuTabs
    from qt_ui.windows.basemenu.espionage import EspionageTab

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    agent = service(world).recruit(BLUE, world.away)
    resolve(world, agent, world.away, 1, {})
    model: Any = NS(game=world)
    tabs = QBaseMenuTabs(world.away, model)
    try:
        index = tabs.sections["Espionage"]
        roster = tabs.widget(index)
        assert isinstance(roster, EspionageTab)
        assert not tabs.tabIcon(index).isNull()
        assert "Extract this turn" in tabs.tabToolTip(index)
        agent.stop(point(world.home), world.home)
        roster.refresh()
        assert tabs.tabIcon(index).isNull() and not tabs.tabToolTip(index)
    finally:
        tabs.close()


def test_spy_tab_never_lists_an_enemy_and_flags_idle_agents(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QApplication
    from qt_ui.windows.basemenu.espionage import EspionageTab

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    model: Any = NS(game=world)
    net = service(world)
    net.recruit(RED, world.home)
    net.recruit(BLUE, world.away)
    extra = buy(world, BLUE, world.home)
    tab = EspionageTab(world, model, cp=world.home)
    titles: list[str] = []
    tab.title_changed.connect(titles.append)
    tab.refresh(extra)
    assert "1 idle" in titles[-1] and tab.roster.topLevelItemCount() == 3
    row = tab.roster.currentItem()
    assert row is not None and row.text(2) == "Idle"
    assert not tab.recruit.isEnabled()
    tab.target.setCurrentIndex(tab.target.findData(str(world.away.id)))
    assert tab.walk.isEnabled() and not tab.fly.isEnabled()
    tab.target.setCurrentIndex(0)
    assert not tab.gps.isHidden()
    tab.gps.setText("99,-1")
    tab.walk.click()
    assert "decimal degrees" in tab.message.text()
    tab.close()


def test_agent_rosters_follow_assignments_and_keep_field_agents_in_intel(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QApplication
    from qt_ui.windows.basemenu.espionage import EspionageTab

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    model: Any = NS(game=world)
    net = service(world)
    home, field = net.at(BLUE, world.home.id)
    field.stop(field.position)
    hidden = net.recruit(RED, world.home)
    spy = net.recruit(BLUE, world.away)
    resolve(world, spy, world.away, 1, {})
    local = EspionageTab(world, model, cp=world.home)
    network = EspionageTab(world, model)
    try:
        local.refresh()
        assert local.roster.topLevelItemCount() == 1
        assert local._selected() is home
        home.stop(home.position)
        home.destination = world.away.id
        home.journey = Mock()
        local.refresh(home)
        assert local.roster.topLevelItemCount() == 0
        assert local._selected() is None and local.walk.isHidden()
        assert "Intel" in local.hint.text()
        network.refresh()
        assert network.roster.topLevelItemCount() == 3
        assert network._selected() is spy
        assert network.fly.text() == "Plan Agent Exfiltration"
        assert network.recruit.isHidden()
        network.refresh(text="in transit")
        assert network._selected() is home
        network.refresh(text="In the FIELD")
        assert network._selected() is field
        network.refresh(text=hidden.name)
        assert network.roster.topLevelItemCount() == 0
        assert network._selected() is None
    finally:
        local.close()
        network.close()
