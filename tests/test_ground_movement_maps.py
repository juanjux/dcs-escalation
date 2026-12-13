"""Exercise the same offline terrain as the ground movement selectors."""

import pytest
from shapely.geometry import Point

from game.groundmovement.orders import GroundPosition
from game.groundmovement.routing import CampaignGroundRouter, GroundRouteError
from game.groundmovement.terrain import movement_landmap
from game.theater.conflicttheater import THEATER_RESOURCE_DIR, ConflictTheater
from game.theater.theaterloader import TheaterLoader


def position(theater: ConflictTheater, field: str) -> GroundPosition:
    p = theater.terrain.airports[field].position
    return GroundPosition(p.x, p.y)


@pytest.mark.parametrize(
    "name", sorted(p.name for p in THEATER_RESOURCE_DIR.iterdir() if p.is_dir())
)
def test_all_airfield_centers_are_on_movement_land(name: str) -> None:
    theater = TheaterLoader(name).load()
    placement = theater.landmap
    movement = movement_landmap(theater)
    assert movement is not None and movement is not placement
    assert theater.landmap is placement
    assert movement_landmap(theater) is movement
    for airport in theater.terrain.airport_list():
        point = Point(airport.position.x, airport.position.y)
        assert movement.inclusion_zones.covers(point), airport.name


@pytest.mark.parametrize(
    "name, start, end",
    [
        ("caucasus", "Kutaisi", "Senaki-Kolkhi"),
        ("nevada", "Nellis", "McCarran International"),
        ("iraq", "Baghdad International Airport", "Al-Salam Airbase"),
        ("syria", "Akrotiri", "Paphos"),
        ("sinai", "Difarsuwar Airfield", "Abu Suwayr"),
        ("normandy", "Biggin Hill", "Northolt"),
        ("marianaislands", "Andersen AFB", "Olf Orote"),
        ("south atlantic", "Port Stanley", "Mount Pleasant"),
    ],
)
def test_routes_work_without_authored_roads(name: str, start: str, end: str) -> None:
    theater = TheaterLoader(name).load()
    router = CampaignGroundRouter(movement_landmap(theater), [])
    origin, destination = position(theater, start), position(theater, end)
    route = router.plan(origin, destination, 100000, 50000)
    assert route.segments[0].start == origin
    assert route.segments[-1].end == destination
    assert all(router.allowed(leg) for leg in route.segments)


@pytest.mark.parametrize(
    "name, start, end",
    [
        ("persian gulf", "Tunb Kochak", "Tunb Island AFB"),
        ("marianaislands", "Pagan Airstrip", "Saipan Intl"),
        ("south atlantic", "Port Stanley", "Rio Gallegos"),
        ("syria", "Akrotiri", "Beirut-Rafic Hariri"),
        ("the channel", "Hawkinge", "Dunkirk Mardyck"),
    ],
)
def test_offroad_routes_cannot_cross_the_sea(name: str, start: str, end: str) -> None:
    theater = TheaterLoader(name).load()
    router = CampaignGroundRouter(movement_landmap(theater), [])
    with pytest.raises(GroundRouteError, match="off-road"):
        router.plan(position(theater, start), position(theater, end), 100000, 50000)


def test_northern_marianas_bases_beyond_the_last_airfield() -> None:
    theater = TheaterLoader("marianaislands").load()
    router = CampaignGroundRouter(movement_landmap(theater), [])
    # Forward bases and nearby groups in Pacific Repartee.
    for origin, base in (
        (GroundPosition(585861, 98678), GroundPosition(584748, 97665)),
        (GroundPosition(780536, 18645), GroundPosition(781181, 19372)),
    ):
        route = router.plan(origin, base, 100000, 50000)
        assert all(router.allowed(leg) for leg in route.segments)
