"""Ground moves keep GPS, base handoffs and turn stops clear of runways."""

from dataclasses import replace
import pickle
from typing import Any
from uuid import uuid4

from dcs.terrain import Caucasus
import pytest
from shapely.geometry import box

from game import airportdata
from game.groundmovement.airfields import RunwayClearances, runway_clearances
from game.groundmovement.dispatch import ArmorTransit, validate_transit
from game.groundmovement.journey import GroundJourney, GroundRoute, GroundSegment
from game.groundmovement.orders import (
    DestinationKind,
    GroundMovementOrder,
    GroundPosition as P,
    MovementDestination,
    MovementSource,
    TransportManifest,
)
from game.groundmovement.planning import movement_destination
from game.groundmovement.routing import CampaignGroundRouter, GroundRouteError
from game.theater.player import Player
from tests.test_armor_movement_dispatch import dispatch, native
from tests.test_armor_movement_planning import landmap, world  # noqa: F401
from tests.test_kola_ground_movement import kola  # noqa: F401


def test_gps_endpoint_on_authored_road_is_rejected_but_can_depart_runway() -> None:
    router = CampaignGroundRouter(
        landmap(),
        [GroundRoute.from_points([P(0, 0), P(100, 0)])],
        convoy_corridors=True,
        runways=RunwayClearances((box(40, -20, 60, 20),)),
    )
    with pytest.raises(GroundRouteError, match="clear of runways"):
        router.plan(P(0, 0), P(50, 0), 100, 50)
    assert router.plan(P(50, 0), P(100, 0), 100, 50).segments[-1].end == P(100, 0)
    assert router.plan(P(0, 0), P(100, 0), 100, 50).length == 100


@pytest.mark.parametrize("mode", [True, False])
def test_turn_stop_waits_before_crossing_without_spending_extra_budget(
    mode: bool,
) -> None:
    clearances = RunwayClearances((box(40, -20, 60, 20),))
    journey = GroundJourney(GroundRoute((GroundSegment(P(0, 0), P(100, 0), mode),)))
    preview = journey.preview(50, 50, can_stop=clearances.permits)
    assert journey.position == P(0, 0)
    assert preview[-1].x < 40
    assert journey.advance(1, 50, 50, can_stop=clearances.permits) == preview
    assert journey.travelled_distance <= 50 and clearances.permits(journey.position)
    first_stop = journey.position
    journey.advance(1, 50, 50, can_stop=clearances.permits)
    assert journey.position == first_stop
    journey = pickle.loads(pickle.dumps(journey))
    journey.advance(2, 50, 50, can_stop=clearances.permits)
    assert journey.position.x > 60
    journey.advance(3, 50, 50, can_stop=clearances.permits)
    assert journey.completed


def test_turn_stop_can_retreat_across_several_segments() -> None:
    clearances = RunwayClearances((box(40, -20, 90, 20),))
    journey = GroundJourney(
        GroundRoute.from_points([P(x, 0) for x in (0, 50, 60, 100)])
    )
    points = journey.advance(1, 70, 70, can_stop=clearances.permits)
    assert points[0] == P(0, 0) and points[-1] == journey.position
    assert all(clearances.permits(p) for p in points)
    assert journey.position.x < 40 and journey.segment_index == 0


def test_missing_endpoint_data_protects_every_strip(monkeypatch: Any) -> None:
    monkeypatch.setattr(airportdata, "load", lambda _: None)
    terrain = Caucasus()
    runways = runway_clearances(terrain)
    for airport in terrain.airports.values():
        if airport.runways:
            assert not runways.permits(P(airport.position.x, airport.position.y))


@pytest.mark.parametrize("kind", [DestinationKind.BASE, DestinationKind.FRONTLINE])
def test_legacy_airfield_arrival_is_retargeted_without_teleport(
    kola: Any, kind: Any
) -> None:
    game = kola.game
    # Reproduce an airport-marker handoff and a partly travelled saved leg.
    center = P(kola.a.position.x, kola.a.position.y)
    destination = MovementDestination(
        kind,
        center,
        kola.a.id,
        kola.enemy.id if kind is DestinationKind.FRONTLINE else None,
    )
    order_id = uuid4()
    order = GroundMovementOrder(
        order_id,
        kola.source.id,
        MovementSource.ARMOR,
        Player.BLUE,
        P(-272273.7482916606, -14279.660780222035),
        destination,
        TransportManifest((7,), ()),
        game.turn,
    )
    game.ground_movements.orders[order_id] = order
    kola.source.in_transit = True
    transit = ArmorTransit(
        order_id,
        kola.source.id,
        GroundJourney(
            GroundRoute((GroundSegment(order.origin, center, False),)),
            segment_progress=75,
            last_advanced_turn=game.turn,
        ),
    )
    game.ground_movements.transits[order_id] = transit
    position, travelled = transit.journey.position, transit.journey.travelled_distance
    resolved = validate_transit(game, transit)
    runways = runway_clearances(game.theater.terrain)
    assert runways.permits(resolved.position)
    assert resolved.position != center
    assert transit.journey.position == position
    assert transit.journey.travelled_distance == pytest.approx(travelled)
    assert transit.journey.last_advanced_turn == game.turn
    assert transit.journey.route.segments[-1].end == resolved.position
    game.ground_movements = pickle.loads(pickle.dumps(game.ground_movements))
    transit = game.ground_movements.transits[order_id]
    assert validate_transit(game, transit) == resolved
    group, _ = native(kola, transit)
    exported = group.dict()["route"]["points"]
    final = exported[max(exported)]
    assert runways.permits(P(final["x"], final["y"]))


def test_map_destination_on_runway_without_campaign_airport_is_rejected(
    kola: Any,
) -> None:
    airport = kola.game.theater.terrain.airports["Kallax"]
    # This point is friendly, but no airport control-point lookup is needed.
    with pytest.raises(GroundRouteError, match="clear of runways"):
        movement_destination(
            kola.game,
            Player.BLUE,
            DestinationKind.POSITION,
            position=P(airport.position.x, airport.position.y),
        )


def test_existing_gps_order_on_runway_is_rejected(world: Any, monkeypatch: Any) -> None:
    transit = dispatch(world, (7,))
    order = world.game.ground_movements.orders[transit.order_id]
    world.game.ground_movements.orders[order.id] = replace(
        order,
        destination=replace(
            order.destination, kind=DestinationKind.POSITION, target_id=None
        ),
    )
    monkeypatch.setattr(
        "game.groundmovement.routing.runway_clearances",
        lambda _: RunwayClearances((box(90, -10, 110, 10),)),
    )
    with pytest.raises(GroundRouteError, match="clear of runways"):
        validate_transit(world.game, transit)


def test_legacy_retarget_preserves_a_partly_travelled_placement_exit(
    world: Any, monkeypatch: Any
) -> None:
    world.game.theater.landmap = landmap(box(5, 5, 15, 15))
    transit = dispatch(world, (7,))
    transit.journey.advance(2, 2, 2)
    first = transit.journey.route.segments[0]
    position = transit.journey.position
    assert 0 < transit.journey.segment_progress < first.length
    monkeypatch.setattr(
        "game.groundmovement.routing.runway_clearances",
        lambda _: RunwayClearances((box(90, -10, 110, 10),)),
    )
    destination = validate_transit(world.game, transit)
    assert transit.journey.position == position
    assert transit.journey.route.segments[0] == first
    assert destination != world.destination
    assert validate_transit(world.game, transit) == destination


def test_legacy_order_already_at_new_handoff_can_finish(
    world: Any, monkeypatch: Any
) -> None:
    transit = dispatch(world, (7,))
    monkeypatch.setattr(
        "game.groundmovement.routing.runway_clearances",
        lambda _: RunwayClearances((box(90, -10, 110, 10),)),
    )
    safe = movement_destination(
        world.game, Player.BLUE, DestinationKind.BASE, base_id=world.b.id
    )
    transit.journey.route = GroundRoute(
        (GroundSegment(safe.position, world.destination.position, False),)
    )
    assert validate_transit(world.game, transit) == safe
    assert transit.journey.position == safe.position and transit.journey.completed
