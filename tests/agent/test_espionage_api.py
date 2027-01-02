"""GeneraLLM must see only its own agents and the observations it earned."""

from __future__ import annotations

from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import pytest

from game.agent import espionage, planner, schemas, service, views
from game.ato.flighttype import FlightType
from game.groundmovement.journey import GroundRoute
from game.server.retributionai import routes
from game.sim.gameupdateevents import GameUpdateEvents
from game.spies.reports import discover
from game.spies.service import point, service as network
from game.spies.turn import after_planning
from game.theater.player import Player
from tests.test_spies import world as world

RED, BLUE = Player.RED, Player.BLUE


@pytest.fixture
def campaign(world: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    world.home.cptype = NS(name="AIRBASE")
    world.opfor_ai_orders_turn = None
    monkeypatch.setattr(service, "_require_game", lambda: world)
    monkeypatch.setattr(service, "_movement_call", lambda action: action(world, Mock()))
    return world


def test_rest_and_mcp_share_the_roster(campaign: Any) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from game.mcp import server
    from game.server.security import ApiKeyManager

    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        url = "/retribution-ai/espionage"
        assert client.get(url).status_code == 403
        client.headers["X-API-Key"] = ApiKeyManager.current_key()
        assert client.get(url).json()["personnel"] == server.espionage()["personnel"]
        response = client.post(url + "/buy", json={"base_id": str(campaign.away.id)})
        assert response.json()["agent_id"] == server.espionage()["personnel"][-1]["id"]
        assert (
            client.post(url + "/move", json={"agent_id": "bad-id"}).status_code == 422
        )


def test_disabled_and_wrong_coalition(campaign: Any) -> None:
    g = campaign
    g.settings.espionage_enabled = False
    assert routes.espionage() == {"enabled": False}
    assert not routes.buy_spy(schemas.SpyPurchase(base_id=g.away.id))["ok"]
    assert g.red.budget == 20 and not hasattr(g, "spy_service")
    with pytest.raises(service.SideNotAllowedError):
        routes.espionage("blue")
    with pytest.raises(service.SideNotAllowedError):
        routes.buy_spy(schemas.SpyPurchase(base_id=g.home.id, side="blue"))
    g.settings.espionage_enabled = True
    assert not routes.buy_spy(schemas.SpyPurchase(base_id=g.home.id))["ok"]
    blue = network(g).at(BLUE, g.home.id)[0]
    for key in (blue.id, uuid4()):
        result = routes.move_spy(schemas.SpyMove(agent_id=key, site_id=g.away.id))
        assert result == {"ok": False, "error": "Unknown agent."}
    assert g.opfor_ai_orders_turn is None


def test_personnel_news_and_budget(campaign: Any) -> None:
    g = campaign
    net = network(g)
    net.record_news(g.turn, BLUE, "private")
    net.record_news(g.turn, RED, "welcome")
    net.record_news(g.turn + 1, RED, "future")
    result = routes.buy_spy(schemas.SpyPurchase(base_id=g.away.id))
    assert result["ok"] and result["budget"] == 0
    assert g.opfor_ai_orders_turn == g.turn
    assert not routes.buy_spy(schemas.SpyPurchase(base_id=g.away.id))["ok"]
    roster = routes.espionage()
    assert roster["agents"] == 3 and roster["idle"] == 1
    assert roster["news"] == [{"turn": g.turn, "text": "welcome"}]
    assert all(a["site_id"] == str(g.away.id) for a in roster["personnel"])
    last = roster["personnel"][-1]
    assert last["id"] == result["agent_id"] and last["assignment"] == "idle"
    assert last["level"] == 1 and last["xp"] == 100 and last["rank"]
    assert all(str(a.id) not in str(roster) for a in net.at(BLUE, g.home.id))


def test_ground_orders_share_slots_and_can_redirect_to_gps(campaign: Any) -> None:
    g = campaign
    first, second = network(g).at(RED, g.away.id)
    extra = UUID(routes.buy_spy(schemas.SpyPurchase(base_id=g.away.id))["agent_id"])
    with patch("game.spies.service.CampaignGroundRouter.for_game") as factory:
        router = factory.return_value
        router.base_access_position.side_effect = point
        router.plan.side_effect = lambda start, end, *_: GroundRoute.from_points(
            [start, end]
        )
        for a in (first, second):
            order = routes.move_spy(schemas.SpyMove(agent_id=a.id, site_id=g.home.id))
            assert order["ok"] and order["travel_turns"] > 0
        data = routes.espionage()
        assert data["personnel"][0]["assignment"] == "travelling"
        assert data["personnel"][0]["remaining_nm"] > 0
        assert (
            next(s for s in data["sites"] if s["id"] == str(g.home.id))["reserved"] == 2
        )
        move = schemas.SpyMove(agent_id=extra, site_id=g.home.id)
        assert not routes.move_spy(move)["ok"]
        assert not routes.move_spy(
            schemas.SpyMove(agent_id=first.id, site_id=g.home.id, lat=42, lng=41)
        )["ok"]
        assert routes.move_spy(schemas.SpyMove(agent_id=first.id, lat=42, lng=41))["ok"]
        assert first.destination is None
        assert routes.move_spy(move)["ok"]
        factory.assert_called_with(g, RED, covert=True)


def test_reports_are_partial_then_stale_and_reset_on_capture(campaign: Any) -> None:
    g = campaign
    cp = g.home

    def read() -> Any:
        return views.build_control_point(g, cp, RED).model_dump(exclude_none=True)

    public = read()
    assert public["intel"] == {"known": False}
    assert (
        not {"air", "ground", "parking_free", "sqns", "can_launch", "factories"}
        & public.keys()
    )
    agent = network(g).recruit(RED, cp)
    discover(g, cp, agent)
    data = routes.espionage()
    assert data["intelligence"]["agent_reports"][0]["live"]
    first = read()["intel"]
    assert first["squadrons"]["age"] == 0 and "ground" not in first
    assert "airfield" in first and "transfers" not in first
    discover(g, cp, agent)
    routes.espionage()
    assert read()["intel"]["ground"]["rows"][0][1] == 3
    agent.stop(point(g.away), g.away)
    g.turn += 1
    cp.squadrons[0].owned_aircraft = 100
    stale = routes.espionage()["intelligence"]["agent_reports"][0]
    assert not stale["live"] and stale["age"] == 1
    assert read()["intel"]["squadrons"]["rows"][0][1] == 4
    cp.last_capture_turn = g.turn
    assert read()["intel"] == {"known": False}
    assert "reports" not in routes.espionage()["intelligence"]


def test_map_target_has_no_live_inventory_or_links_from_the_wrong_side(
    campaign: Any,
) -> None:
    from game.spies.reports import Dossier

    g = campaign
    obj = NS(id=uuid4(), name="Site", category="factory", position=g.home.position)
    d = Dossier("Source", "base", g.turn, connections={obj.id: "Hidden"})
    net = network(g)
    net.reports[BLUE, g.away.id] = d

    def read() -> Any:
        return views._build_target(g, obj, "building", "STRIKE", restricted_to=RED)

    assert read().base == "Base unknown"
    assert read().health is None and read().damage is None
    net.reports[RED, g.home.id] = d
    assert read().base == "Hidden"


def test_no_live_network_statistics_or_convoy_lookup(campaign: Any) -> None:
    g = campaign
    g.theater.iads_network = NS(advanced_iads=True)
    assert views.build_iads(g, "red").nodes == []
    sigint = g.high_command_for(RED).intelligence
    sigint.network_turn = g.turn - 1
    sigint.network = [{"site": "Last known"}]
    assert views.build_iads(g, "red").observation == {
        "turn": g.turn - 1,
        "sites": sigint.network,
    }
    g.game_stats = NS(
        data_per_turn=[NS(enemy_units=NS(aircraft_count=7, vehicles_count=9))]
    )
    g.debrief_history = [dict(turn=0, blue_air_lost=5, red_air_lost=2)]
    history = views.build_prev_turns(g)[0].model_dump(exclude_none=True)
    assert history["red_air_lost"] == 2 and not any(
        k.startswith("blue") for k in history
    )
    g.theater.conflicts = lambda: []
    with pytest.raises(ValueError, match="no target"):
        planner.resolve_target(g, "Hidden convoy")


def test_extraction_window_and_transport_assignment(campaign: Any) -> None:
    g = campaign
    a = network(g).recruit(RED, g.home)
    a.extraction = g.turn
    assert routes.espionage()["exfiltration_due"] == [str(a.id)]
    sq = NS(
        id=uuid4(),
        location=g.away,
        aircraft=NS(helicopter=True),
        capable_of=lambda task: True,
        can_fulfill_flight=lambda n: True,
    )
    g.red.air_wing.iter_squadrons = lambda: [sq]
    order = schemas.SpyFlight(agent_id=a.id, squadron_id=sq.id)
    assert not routes.plan_spy_flight(order.model_copy(update={"site_id": g.home.id}))[
        "ok"
    ]
    package = NS(flights=[])
    f = NS(id=uuid4(), flight_type=FlightType.AGENT_EXFILTRATION, package=package)
    package.flights.append(f)
    g.ato_for(RED).packages.append(package)
    with patch.object(
        espionage.air, "schedule", return_value=f
    ) as schedule, patch.object(planner, "_notify_package_changes"):
        result = routes.plan_spy_flight(order)
        assert result["ok"] and result["flight_ids"] == [str(f.id)]
        assert schedule.call_args.args == (g, a, sq, None)
    with pytest.raises(ValueError, match="/espionage/flight"):
        planner._flight_type("Agent Exfiltration")


@pytest.mark.parametrize("task", ["RECON", "Reconnaissance"])
def test_recon_needs_an_enemy_base_and_espionage(campaign: Any, task: str) -> None:
    from game.theater.controlpoint import Airfield

    cp = Mock(spec=Airfield)
    spec = schemas.PackageSpec(
        target_id="base", flights=[schemas.FlightSpec(task=task, count=1)]
    )
    cp.captured = RED
    with pytest.raises(ValueError, match="enemy airfield"):
        planner._check_recon_target(campaign, "red", spec, cp)
    cp.captured = BLUE
    planner._check_recon_target(campaign, "red", spec, cp)
    campaign.settings.espionage_enabled = False
    with pytest.raises(ValueError, match="Espionage"):
        planner._check_recon_target(campaign, "red", spec, cp)


def test_only_builtin_commander_auto_dispatches_agents(campaign: Any) -> None:
    g = campaign
    g.settings.opfor_ai_enabled = True
    events = Mock(spec=GameUpdateEvents)
    with patch("game.spies.turn._red_orders") as dispatch:
        after_planning(g, events)
        dispatch.assert_not_called()
        g.settings.opfor_ai_enabled = False
        after_planning(g, events)
        dispatch.assert_called_once()
