"""Planning visibility should never change the orders sent to the simulation."""

import pickle
from datetime import datetime
from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from game.db.database import Database
from game.search.index import GameIndex
from game.search.providers import FLIGHT, objective_entries
from game.server.eventstream.models import GameUpdateEventsJs
from game.server.flights.models import FlightJs
from game.server.flights.routes import get_flight
from game.server.leaflet import LeafletPoint
from game.server.supplyroutes.models import TransportFinder
from game.server.waypoints.routes import all_waypoints_for_flight, set_position
from game.settings import Settings
from game.settings.settings import ESPIONAGE_PAGE, ESPIONAGE_SECTION
from game.sim import GameUpdateEvents
from game.theater import Player


def test_espionage_is_opt_in_for_new_and_existing_games() -> None:
    assert ESPIONAGE_PAGE in Settings.pages()
    assert ESPIONAGE_SECTION in Settings.sections(ESPIONAGE_PAGE)
    settings = Settings()
    assert not settings.espionage_enabled
    del settings.__dict__["espionage_enabled"]
    restored = pickle.loads(pickle.dumps(settings))
    assert restored.__dict__["espionage_enabled"] is False
    restored.espionage_enabled = True
    assert pickle.loads(pickle.dumps(restored)).espionage_enabled


class _Game:
    def __init__(self) -> None:
        self.settings = Settings()
        self.turn = 5
        self.theater = NS(controlpoints=[])
        self.db = NS(flights=Database())
        self.blue = self.side(Player.BLUE)
        self.red = self.side(Player.RED)
        self.coalitions = (self.blue, self.red)

    def side(self, player: Player) -> Any:
        flight = Mock(
            id=uuid4(),
            blue=player,
            flight_type=NS(value="Transport"),
            custom_name=player.value,
            unit_type=NS(display_name="C-130"),
            state=None,
            sidc=lambda: "",
            departure=NS(name="Airfield"),
            count=1,
        )
        self.db.flights.add(flight.id, flight)
        flight.package = NS(
            flights=[flight], target=NS(name="Port"), time_over_target=datetime.min
        )
        return NS(
            player=player,
            ato=NS(packages=[flight.package]),
            flight=flight,
            air_wing=NS(iter_squadrons=lambda: []),
        )

    def get_culling_zones(self) -> list[Any]:
        return []


def test_map_and_same_turn_search_follow_the_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    game: Any = _Game()
    cache = GameIndex()
    monkeypatch.setattr("game.search.providers.settings_entries", lambda _: [])
    for fog in (False, True, False):
        game.settings.espionage_enabled = fog
        expected = [game.blue.flight.id]
        if not fog:
            expected.append(game.red.flight.id)
        assert [f.id for f in FlightJs.all_in_game(game, False)] == expected
        assert [
            e.follow.key for e in cache.of(game).entries if e.follow.kind == FLIGHT
        ] == [str(i) for i in expected]
        assert game.red.ato.packages[0].flights == [game.red.flight]


def test_hidden_routes_cannot_be_opened_or_edited_by_old_id() -> None:
    game: Any = _Game()
    game.settings.espionage_enabled = True
    red = game.red.flight.id
    for flight_id in (red, uuid4()):
        with pytest.raises(HTTPException) as exc:
            get_flight(flight_id, game=game)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            all_waypoints_for_flight(flight_id, game)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            set_position(flight_id, 1, LeafletPoint(lat=0, lng=0), game)
        assert exc.value.status_code == 404
    assert get_flight(game.blue.flight.id, game=game).blue
    game.settings.espionage_enabled = False
    assert get_flight(red, game=game).id == red


def test_pending_map_updates_cannot_restore_hidden_flights(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    game: Any = _Game()
    monkeypatch.setattr("game.server.flights.models.waypoints_for_flight", lambda _: [])
    events = GameUpdateEvents().select_flight(game.red.flight)
    position: Any = NS(latlng=lambda: LeafletPoint(lat=1, lng=2))
    # Model both inserts and updates queued before the setting changed.
    for side in game.coalitions:
        events.update_flight_position(side.flight, position)
        events.new_flight(side.flight).update_flight(side.flight)
    events.update_unculled_zones([position])
    game.settings.espionage_enabled = True
    payload = GameUpdateEventsJs.from_events(events, game)
    assert payload.unculled_zones_changed and not payload.updated_unculled_zones
    assert payload.selected_flight is None
    assert set(payload.updated_flight_positions) == {game.blue.flight.id}
    assert [f.id for f in payload.new_flights] == [game.blue.flight.id]
    assert [f.id for f in payload.updated_flights] == [game.blue.flight.id]


def test_vehicle_park_remains_searchable_by_name_but_not_by_inventory() -> None:
    game: Any = _Game()
    cp = NS(name="Base", captured=Player.RED)
    park = NS(
        id=uuid4(),
        obj_name="Marble",
        control_point=cp,
        category="motorpool",
        units=[NS(unit_type=NS(display_name="Truck"))],
        is_dead=False,
    )
    cp.connected_objectives = [park]
    game.theater.controlpoints = [cp]
    assert "truck" in next(objective_entries(game)).keywords.lower()
    game.settings.espionage_enabled = True
    objective = next(objective_entries(game))
    assert objective.label == "Marble"
    assert "truck" not in objective.keywords.lower()


def test_supply_routes_keep_friendly_transfers() -> None:
    game: Any = _Game()
    origin, destination = game.blue, game.red
    for side in game.coalitions:
        side.transfers = NS(
            convoys=[NS(origin=origin, destination=destination, player=side.player)]
        )
    finder = TransportFinder(game, origin, destination)
    assert len(finder.find_transports(False)) == 2
    game.settings.espionage_enabled = True
    assert finder.find_transports(False) == game.blue.transfers.convoys


@pytest.mark.parametrize("category", ["factory", "ammo", "ware", "motorpool"])
def test_facility_links_require_more_than_recon(category: str) -> None:
    from game.espionage import reported_base_name

    cp = NS(name="Harbour", captured=Player.RED, id=uuid4())
    game: Any = _Game()
    tgo: Any = NS(category=category, control_point=cp)
    assert reported_base_name(game, tgo) == "Harbour"
    game.settings.espionage_enabled = True
    game.base_reports = {cp.id: object()}
    assert reported_base_name(game, tgo) == "Base unknown"
    cp.captured = Player.BLUE
    assert reported_base_name(game, tgo) == "Harbour"
