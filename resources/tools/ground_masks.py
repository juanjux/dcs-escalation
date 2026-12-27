"""Generate offline ground movement masks or live map coastlines."""

import argparse
import json
import lzma
import math
from functools import lru_cache
from urllib.request import urlopen

import numpy as np
import rasterio
import shapely
from pyproj import Transformer
from rasterio.features import shapes, sieve
from rasterio.transform import from_origin
from rasterio.warp import reproject
from shapely.geometry import MultiPolygon, Polygon, box, shape

from game.theater.conflicttheater import ConflictTheater, THEATER_RESOURCE_DIR
from game.theater.theaterloader import TheaterLoader

WORLDCOVER = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021"
DEM = "https://copernicus-dem-30m.s3.amazonaws.com"


@lru_cache(maxsize=1)
def tile_index() -> dict[str, Polygon]:
    with urlopen(f"{WORLDCOVER}/esa_worldcover_grid.geojson", timeout=60) as stream:
        return {
            f["properties"]["ll_tile"]: shape(f["geometry"])
            for f in json.load(stream)["features"]
        }


def worldcover(
    theater: ConflictTheater, crs: str, *, coastlines: bool = False
) -> MultiPolygon:
    # DCS positions are northing first. Raster coordinates are easting first.
    # Older placement maps can stop short of newer airfields.
    assert theater.landmap is not None
    south, west, north, east = theater.landmap.inclusion_zones.bounds
    for airport in theater.terrain.airport_list():
        y, x = airport.position.x, airport.position.y
        west, south = min(west, x - 10000), min(south, y - 10000)
        east, north = max(east, x + 10000), max(north, y + 10000)
    west, south = (math.floor(v / 1000) * 1000 for v in (west, south))
    east, north = (math.ceil(v / 1000) * 1000 for v in (east, north))

    # The low-lying wetlands of the Caucasus need finer shorelines.
    name = theater.landmap_path.parent.name
    cell, factor = (100, 8) if name == "caucasus" else (200, 16)
    transform = from_origin(west, north, cell, cell)
    grid = np.zeros(((north - south) // cell, (east - west) // cell), dtype="uint8")
    project = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    extent = shapely.transform(
        shapely.segmentize(box(west, south, east, north), 10000),
        project.transform,
        interleaved=False,
    )
    for tile_name, tile in sorted(tile_index().items()):
        if not tile.intersects(extent):
            continue
        url = f"{WORLDCOVER}/map/ESA_WorldCover_10m_2021_v200_{tile_name}_Map.tif"
        with rasterio.open(url) as src:
            data = src.read(1, out_shape=(src.height // factor, src.width // factor))
            reproject(
                data,
                grid,
                src_transform=src.transform * src.transform.scale(factor, factor),
                src_crs=src.crs,
                dst_transform=transform,
                dst_crs=crs,
                init_dest_nodata=False,
            )
    # Permanent ice (70) blocks ground movement but is land on the map.
    excluded = [0, 80] if coastlines else [0, 70, 80]
    dry = (~np.isin(grid, excluded)).astype("uint8")
    # Keep small islands in the Gulf, including those with airstrips.
    minimum_area = 400000 if name == "persian gulf" else 2000000
    tolerance = 50 if name == "caucasus" else cell
    return polygonize(dry, transform, tolerance, minimum_area // cell**2)


def marianas(crs: str) -> MultiPolygon:
    # WorldCover omits the northern islands. Use the GLO-30 land tiles
    # along the entire chain, including islands with FOBs but no airfield.
    cell = 50
    transform = from_origin(-40000, 850000, cell, cell)
    dry = np.zeros((890000 // cell, 200000 // cell), dtype="uint8")
    tiles = [(13, 144), (16, 146), (20, 144)]
    tiles.extend((n, 145) for n in range(14, 21))
    for lat, lon in sorted(tiles):
        name = f"Copernicus_DSM_COG_10_N{lat}_00_E{lon}_00_DEM"
        with rasterio.open(f"{DEM}/{name}/{name}.tif") as src:
            reproject(
                (src.read(1) > 0).astype("uint8"),
                dry,
                src_transform=src.transform,
                src_crs=src.crs,
                dst_transform=transform,
                dst_crs=crs,
                init_dest_nodata=False,
            )
    return polygonize(dry, transform, cell, 20)


def polygonize(
    dry: np.ndarray, transform: rasterio.Affine, tolerance: int, minimum: int
) -> MultiPolygon:
    regions = sieve(dry, size=minimum)
    polygons = [
        shape(geom) for geom, value in shapes(regions, transform=transform) if value
    ]
    land = shapely.union_all(
        shapely.simplify(polygons, tolerance, preserve_topology=False)
    )
    result = shapely.transform(land, lambda xy: xy[:, ::-1])
    if isinstance(result, Polygon):
        result = MultiPolygon([result])
    if not isinstance(result, MultiPolygon) or result.is_empty or not result.is_valid:
        raise ValueError("Invalid movement mask")
    return result


def build(name: str, *, coastlines: bool = False) -> None:
    theater = TheaterLoader(name).load()
    crs = str(theater.terrain.projection_parameters.to_crs()).replace(
        "+axis=neu", "+axis=enu"
    )
    mask = (
        marianas(crs)
        if name == "marianaislands"
        else worldcover(theater, crs, coastlines=coastlines)
    )
    if coastlines:
        # Keep small islands and avoid moving coastal airfields into the sea.
        centers = [
            shapely.Point(a.position.x, a.position.y)
            for a in theater.terrain.airport_list()
        ]
        for tolerance in (500, 250):
            simplified = mask.simplify(tolerance, preserve_topology=True)
            shapely.prepare(simplified)
            if all(simplified.covers(p) for p in centers):
                mask = simplified
                break
    shapely.prepare(mask)
    for airport in theater.terrain.airport_list():
        if not mask.covers(shapely.Point(airport.position.x, airport.position.y)):
            raise ValueError(f"{name}: {airport.name} is outside the movement mask")
    output = theater.landmap_path.with_name(
        "coastlines.wkb.xz" if coastlines else "ground.wkb.xz"
    )
    output.write_bytes(lzma.compress(mask.wkb))
    print(f"{output}: {output.stat().st_size} bytes")


if __name__ == "__main__":
    names = sorted(p.name for p in THEATER_RESOURCE_DIR.iterdir() if p.is_dir())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--coastlines", action="store_true", help="Write the live map layer only"
    )
    parser.add_argument("theater", nargs="?", choices=names, help="Defaults to all")
    args = parser.parse_args()
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY=3):
        for name in [args.theater] if args.theater else names:
            build(name, coastlines=args.coastlines)
