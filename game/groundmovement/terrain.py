"""Use a theater's movement mask when its placement exclusions are too coarse."""

from __future__ import annotations

import lzma
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from shapely import from_wkb
from shapely.geometry import MultiPolygon

from game.theater.landmap import Landmap

if TYPE_CHECKING:
    from game.theater import ConflictTheater


@lru_cache(maxsize=1)
def _load_movement_mask(path: Path) -> Landmap:
    land = from_wkb(lzma.decompress(path.read_bytes()))
    if not isinstance(land, MultiPolygon) or land.is_empty:
        raise ValueError(f"Invalid ground movement mask: {path}")
    # Water and ice are holes in the land, never placement zones that a
    # group can leave via the short exclusion-exit exception.
    return Landmap(land, MultiPolygon(), MultiPolygon())


def movement_landmap(theater: ConflictTheater) -> Landmap | None:
    path = getattr(theater, "landmap_path", None)
    if path is not None and theater.landmap is not None:
        mask = Path(path).with_name("ground.wkb.xz")
        if mask.is_file():
            return _load_movement_mask(mask)
    return theater.landmap
