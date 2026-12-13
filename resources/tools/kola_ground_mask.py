"""Rebuild Kola's offline movement mask with python -m resources.tools.kola_ground_mask.

Requires rasterio only for this import. See resources/theaters/kola/ground.md.
"""

import lzma
from pathlib import Path

import numpy as np
import rasterio
import shapely
from dcs.terrain.kola import Kola
from rasterio.features import shapes, sieve
from rasterio.transform import from_origin
from rasterio.warp import reproject
from shapely.geometry import MultiPolygon, shape

SOURCE = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
OUTPUT = Path("resources/theaters/kola/ground.wkb.xz")
CELL = 200


def build_mask() -> MultiPolygon:
    # Round the existing theater coverage out to whole km. Raster coordinates
    # use easting first, DCS uses northing first.
    transform = from_origin(-585000, 356000, CELL, CELL)
    crs = str(Kola().projection_parameters.to_crs()).replace("+axis=neu", "+axis=enu")
    grid = np.zeros((796000 // CELL, 1497000 // CELL), dtype="uint8")
    # WorldCover v200 omits ocean-only tiles. Read the 1:16 overviews of the
    # 3-degree land tiles rather than downloading the full-resolution rasters.
    for lat, west, east in ((63, 6, 48), (66, 9, 48), (69, 12, 39)):
        for lon in range(west, east, 3):
            name = f"ESA_WorldCover_10m_2021_v200_N{lat:02}E{lon:03}_Map.tif"
            with rasterio.open(SOURCE + name) as tile:
                data = tile.read(1, out_shape=(2250, 2250))
                reproject(
                    data,
                    grid,
                    src_transform=from_origin(lon, lat + 3, 1 / 750, 1 / 750),
                    src_crs=tile.crs,
                    dst_crs=crs,
                    dst_transform=transform,
                    init_dest_nodata=False,
                )

    # Exclude no-data, permanent snow/ice and open water. Remove isolated
    # patches under 2 km² and simplify the stair steps by one cell.
    dry = ~np.isin(grid, [0, 70, 80])
    regions = sieve(dry.astype("uint8"), size=50)
    polygons = [
        shape(geom) for geom, value in shapes(regions, transform=transform) if value
    ]
    land = shapely.union_all(shapely.simplify(polygons, CELL, preserve_topology=False))
    result = shapely.transform(land, lambda xy: xy[:, ::-1])
    if not isinstance(result, MultiPolygon) or result.is_empty or not result.is_valid:
        raise ValueError("Invalid Kola movement mask")
    return result


if __name__ == "__main__":
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        mask = build_mask()
    OUTPUT.write_bytes(lzma.compress(mask.wkb))
