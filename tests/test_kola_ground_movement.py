"""Coastal and inland Kola access uses the movement mask, including in old saves."""

import json
from typing import Any

from dcs import Point
import pytest
from shapely.geometry import Point as MapPoint

from game.groundmovement.base import formation
from game.groundmovement.journey import GroundSegment
from game.groundmovement.orders import DestinationKind, GroundPosition as P
from game.groundmovement.routing import CampaignGroundRouter, GroundRouteError
from game.groundmovement.terrain import movement_landmap
from game.theater.player import Player
from game.theater.theaterloader import TheaterLoader
from qt_ui.windows.groundobject.movementdialog import ArmorMovementDialog
from tests.test_armor_movement_controls import controls  # noqa: F401
from tests.test_armor_movement_planning import world  # noqa: F401
from tests.test_ground_destination_picker import bridge  # noqa: F401


@pytest.fixture
def kola(world: Any) -> Any:
    theater = TheaterLoader("kola").load()
    # Keep the fixture's control points and load the shipped terrain just
    # as a saved campaign does when reopening its existing landmap path.
    world.game.theater.landmap_path = theater.landmap_path
    world.game.theater.landmap = theater.landmap
    world.game.theater.terrain = theater.terrain
    for cp, name in (
        (world.a, "Kallax"),
        (world.b, "Bodo"),
        (world.enemy, "Kittila"),
    ):
        cp.position = theater.terrain.airports[name].position
        cp.convoy_routes.clear()
    world.source.position = Point(-68000, -330000, theater.terrain)
    return world


def test_coastal_origin_map_preview_and_click(kola: Any, bridge: Any) -> None:
    picker, chosen, _ = bridge
    theater = kola.game.theater
    assert theater.landmap.sea_zones.covers(MapPoint(-68000, -330000))
    assert json.loads(picker.initial())["movement_mask"]
    access = CampaignGroundRouter.for_game(kola.game, Player.BLUE).base_access_position(
        kola.b
    )
    at = Point(access.x, access.z, theater.terrain).latlng()
    preview = json.loads(picker.preview(at.lat, at.lng))
    assert preview["valid"] and preview["offroad_distance_m"] > 0
    assert json.loads(picker.pick(at.lat, at.lng))["valid"]
    assert chosen == [at]


def test_front_and_base_can_receive_reserves(kola: Any, controls: Any) -> None:
    kola.source.position = Point(-256000, -24000, kola.game.theater.terrain)
    dialog = ArmorMovementDialog(controls.model, kola.source.id, Player.BLUE)
    dialog.units[7].setChecked(True)
    for kind, count in ((DestinationKind.BASE, 2), (DestinationKind.FRONTLINE, 1)):
        dialog.kind.setCurrentIndex(dialog.kind.findData(kind))
        assert dialog.target.count() == count
        dialog.target.setCurrentIndex(0)
        assert dialog.destination().target_id == kola.a.id
        dialog.calculate()
        assert dialog.preview is not None, dialog.details.text()
        assert dialog.preview.route.segments[-1].end == dialog.destination().position


def test_stock_access_and_formation_use_the_same_mask(kola: Any) -> None:
    game = kola.game
    for name in (
        "Andoya",
        "Bardufoss",
        "Bodo",
        "Jokkmokk",
        "Kalixfors",
        "Kallax",
        "Kiruna",
        "Vidsel",
    ):
        airport = game.theater.terrain.airports[name]
        kola.b.position = airport.position
        router = CampaignGroundRouter.for_game(game, Player.BLUE)
        center = router.base_access_position(kola.b)
        assert router.can_stop(center)
        assert not router.can_stop(P(airport.position.x, airport.position.y))
        for point in formation(game, center, 4):
            assert router.allowed(GroundSegment(center, point, False))
            assert router.can_stop(point)


def test_islands_and_open_water_stay_disconnected(kola: Any) -> None:
    router = CampaignGroundRouter(movement_landmap(kola.game.theater), [])
    mainland = P(-274102.5, -10878.5)
    water = P(-300000, 0)
    with pytest.raises(GroundRouteError, match="Destination position is outside"):
        router.plan(mainland, water, 100000, 50000)
    with pytest.raises(GroundRouteError, match="Starting position is outside"):
        router.plan(water, mainland, 100000, 50000)
    with pytest.raises(GroundRouteError, match="off-road"):
        router.plan(P(151540, -254452), mainland, 100000, 50000)


def test_default_terrain_keeps_placement_exclusions(world: Any, bridge: Any) -> None:
    assert movement_landmap(world.game.theater) is world.game.theater.landmap
    assert "movement_mask" not in json.loads(bridge[0].initial())
