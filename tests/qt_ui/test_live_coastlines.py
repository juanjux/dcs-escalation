from pathlib import Path

import pytest
from dcs.mapping import LatLng, Point
from shapely.geometry import MultiPolygon, box
from shapely.geometry import Point as MapPoint

from game.theater.conflicttheater import THEATER_RESOURCE_DIR
from game.theater.landmap import Landmap
from game.theater.theaterloader import TheaterLoader
from qt_ui.widgets.map.LiveFlightMap import coastline_land, coastline_path
from qt_ui.widgets.map.liveroute import map_point


@pytest.mark.parametrize(
    "name", sorted(p.name for p in THEATER_RESOURCE_DIR.iterdir() if p.is_dir())
)
def test_coastlines_cover_each_airfield(name: str) -> None:
    theater = TheaterLoader(name).load()
    assert theater.landmap_path.with_name("coastlines.wkb.xz").is_file()
    land = coastline_land(theater)
    assert land is not None and land.is_valid
    path = coastline_path(land)
    for airport in theater.terrain.airport_list():
        p = airport.position
        assert path.contains(map_point(p.x, p.y)), airport.name


@pytest.mark.parametrize(
    "name, latitude, longitude, on_land",
    [
        pytest.param("caucasus", 43.355, 42.439, True, id="Elbrus ice cap"),
        pytest.param("caucasus", 42.696, 44.518, True, id="Kazbek"),
        pytest.param("caucasus", 42.0, 40.0, False, id="Black Sea"),
        pytest.param("nevada", 36.08, -114.75, False, id="Lake Mead"),
        pytest.param("kola", 67.58, 32.9, False, id="Lake Imandra"),
        pytest.param("syria", 34.93, 33.15, True, id="Cyprus"),
    ],
)
def test_coastlines_distinguish_ice_islands_and_water(
    name: str, latitude: float, longitude: float, on_land: bool
) -> None:
    theater = TheaterLoader(name).load()
    p = Point.from_latlng(LatLng(latitude, longitude), theater.terrain)
    land = coastline_land(theater)
    assert land is not None
    assert coastline_path(land).contains(map_point(p.x, p.y)) is on_land


@pytest.mark.parametrize("damaged", [False, True])
def test_coastline_fallback_leaves_placement_exclusions_on_land(
    tmp_path: Path, damaged: bool
) -> None:
    theater = TheaterLoader("caucasus").load()
    theater.landmap_path = tmp_path / "landmap.p"
    if damaged:
        (tmp_path / "coastlines.wkb.xz").write_bytes(b"bad data")
    theater.landmap = Landmap(
        inclusion_zones=MultiPolygon([box(0, 0, 10000, 10000)]),
        exclusion_zones=MultiPolygon([box(1000, 1000, 5000, 5000)]),
        sea_zones=MultiPolygon([box(6000, 0, 10000, 10000)]),
    )
    land = coastline_land(theater)
    assert land is not None
    path = coastline_path(land)
    assert path.contains(map_point(2000, 2000))
    assert not path.contains(map_point(8000, 2000))
    assert not theater.landmap.inclusion_zone_only.contains(MapPoint(2000, 2000))
