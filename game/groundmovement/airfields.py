"""Runway clearances for ground destinations and vehicle placement."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import TYPE_CHECKING

from dcs import Point as DcsPoint
from dcs.mapping import LatLng
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon

from game import airportdata
from game.groundmovement.orders import GroundPosition

if TYPE_CHECKING:
    from dcs.terrain.terrain import Terrain


# Includes the strip, position uncertainty and the moving group's formation.
RUNWAY_CLEARANCE_M = 300
FALLBACK_HALF_LENGTH_M = 3500


class RunwayClearances:
    def __init__(self, areas: tuple[Polygon, ...]) -> None:
        self.index = STRtree(areas)

    def permits(self, position: GroundPosition) -> bool:
        return not len(
            self.index.query(Point(position.x, position.z), predicate="intersects")
        )


@lru_cache(maxsize=16)
def runway_clearances(terrain: Terrain) -> RunwayClearances:
    """Use shipped runway endpoints, with a conservative fallback per strip.

    The same imagery offsets used by the kneeboard align the endpoints with
    DCS. Airports without endpoint data use a 7 km corridor on each runway's
    nominal axis. All airports are included, independent of campaign ownership.
    """
    imagery = airportdata.load(terrain.name)
    areas = []
    for airport in terrain.airports.values():
        entry = imagery.for_airport(airport) if imagery is not None else None
        for strip in airport.runways:
            matches = (
                [r for r in entry.runways if r.matches_heading(strip.main.heading, 30)]
                if entry is not None
                else []
            )
            active = [r for r in matches if r.status == "active"]
            if entry is not None and matches:
                for runway in active or matches:
                    endpoints = [
                        DcsPoint.from_latlng(
                            LatLng(
                                lat - entry.imagery_offset_lat,
                                lng - entry.imagery_offset_lng,
                            ),
                            terrain,
                        )
                        for lat, lng in (
                            (runway.endpoint_a_lat, runway.endpoint_a_lng),
                            (runway.endpoint_b_lat, runway.endpoint_b_lng),
                        )
                    ]
                    areas.append(
                        LineString([(p.x, p.y) for p in endpoints]).buffer(
                            RUNWAY_CLEARANCE_M
                        )
                    )
            else:
                angle = math.radians(strip.main.heading)
                dx = math.cos(angle) * FALLBACK_HALF_LENGTH_M
                dz = math.sin(angle) * FALLBACK_HALF_LENGTH_M
                center = airport.position
                areas.append(
                    LineString(
                        [(center.x - dx, center.y - dz), (center.x + dx, center.y + dz)]
                    ).buffer(RUNWAY_CLEARANCE_M)
                )
    return RunwayClearances(tuple(areas))
