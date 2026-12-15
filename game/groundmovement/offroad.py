"""Terrain-validated off-road detours used when campaign roads cannot connect."""

from __future__ import annotations

import heapq
import itertools
import math
from functools import cache
from typing import Callable

import shapely
from shapely.geometry import LineString, MultiPolygon, Point, Polygon

from game.groundmovement.journey import GroundRoute, GroundSegment
from game.groundmovement.orders import GroundPosition
from game.theater.landmap import Landmap


def offroad_route(
    landmap: Landmap,
    origin: GroundPosition,
    destination: GroundPosition,
    allowed: Callable[[GroundSegment], bool],
    edge_permission: Callable[[GroundSegment], bool] | None = None,
) -> GroundRoute | None:
    """Search connected land triangles, then remove unnecessary waypoints.

    Exclusion boundaries are forbidden, so leave a small clearance instead of
    routing exactly along their vertices. Every returned leg is checked against
    the original terrain and the caller's ownership restrictions.
    """
    # Wider corridors revisit many of the same edges. The terrain and ownership
    # snapshot do not change during this search, so validate each edge once.
    allowed = cache(allowed)
    if edge_permission is not None:
        edge_permission = cache(edge_permission)
    direct = GroundSegment(origin, destination, False)
    if allowed(direct):
        return GroundRoute((direct,))
    start, end = Point(origin.x, origin.z), Point(destination.x, destination.z)
    # Separate islands cannot connect off road, even at the widest search.
    parts = shapely.get_parts(landmap.inclusion_zones)
    if not (shapely.covers(parts, start) & shapely.covers(parts, end)).any():
        return None
    # A long diagonal move can otherwise triangulate most of a theater.
    # Start with a narrow strip and widen it until the whole map is covered.
    corridor = LineString([start, end])
    extent = landmap.inclusion_zones.envelope
    margin = max(1000.0, min(10000.0, direct.length / 2))
    while True:
        window = corridor.buffer(margin, cap_style="square")
        blocked = landmap.exclusion_zones.intersection(window).union(
            landmap.sea_zones.intersection(window)
        )
        # Preserve valid endpoints arbitrarily close to an exclusion boundary.
        clearance = min(0.1, start.distance(blocked) / 2, end.distance(blocked) / 2)
        free = landmap.inclusion_zones.intersection(window).difference(
            blocked.buffer(clearance)
        )
        polygons = (p for p in shapely.get_parts(free) if isinstance(p, Polygon))
        area = next((p for p in polygons if p.covers(start) and p.covers(end)), None)
        if area is not None:
            route = _triangle_route(area, origin, destination, allowed, edge_permission)
            if route is not None:
                return route
        if window.covers(extent):
            return None
        margin *= 2


def _triangle_route(
    area: Polygon | MultiPolygon,
    origin: GroundPosition,
    destination: GroundPosition,
    allowed: Callable[[GroundSegment], bool],
    edge_permission: Callable[[GroundSegment], bool] | None = None,
) -> GroundRoute | None:
    start, end = Point(origin.x, origin.z), Point(destination.x, destination.z)
    triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(area))
    vertices = shapely.get_coordinates(triangles).reshape(-1, 4, 2).tolist()
    centers = shapely.get_coordinates(shapely.centroid(triangles)).tolist()
    graph: dict[GroundPosition, list[GroundPosition]] = {}
    portals: dict[GroundPosition, tuple[GroundPosition, GroundPosition]] = {}

    def connect(a: GroundPosition, b: GroundPosition) -> None:
        if a != b:
            graph.setdefault(a, []).append(b)
            graph.setdefault(b, []).append(a)

    # Midpoints of shared edges are portals. Center-to-portal segments stay
    # inside their convex triangle, unlike arbitrary links between centers.
    for coords, xy, at_start, at_end in zip(
        vertices,
        centers,
        shapely.covers(triangles, start),
        shapely.covers(triangles, end),
    ):
        center = GroundPosition(*xy)
        for a, b in zip(coords, coords[1:]):
            portal = GroundPosition((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            portals[portal] = (GroundPosition(*a), GroundPosition(*b))
            connect(center, portal)
            if at_start:
                connect(origin, portal)
            if at_end:
                connect(destination, portal)
        if at_start:
            connect(origin, center)
        if at_end:
            connect(destination, center)

    # Mesh edges stay inside their terrain-validated triangle. A restricted
    # search can therefore check ownership alone before validating the complete
    # candidate against the original terrain. Retain the full edge check as a
    # fallback for boundary precision issues and other caller restrictions.
    checks = (
        [None, allowed] if edge_permission is None else [None, edge_permission, allowed]
    )
    for check in checks:
        points = _search(graph, origin, destination, check)
        if not points:
            return None
        pulled = _pull_string(points, portals)
        if all(allowed(GroundSegment(a, b, False)) for a, b in zip(pulled, pulled[1:])):
            points = pulled
            break
    segments = []
    index = 0
    while index < len(points) - 1:
        following = len(points) - 1
        while following > index + 1 and not allowed(
            GroundSegment(points[index], points[following], False)
        ):
            following -= 1
        segments.append(GroundSegment(points[index], points[following], False))
        index = following
    return GroundRoute(tuple(segments))


def _search(
    graph: dict[GroundPosition, list[GroundPosition]],
    origin: GroundPosition,
    destination: GroundPosition,
    allowed: Callable[[GroundSegment], bool] | None,
) -> list[GroundPosition]:
    serial = itertools.count()
    queue = [(0.0, next(serial), origin)]
    costs = {origin: 0.0}
    previous: dict[GroundPosition, GroundPosition] = {}
    visited: set[GroundPosition] = set()
    while queue:
        _, _, current = heapq.heappop(queue)
        if current in visited:
            continue
        visited.add(current)
        if current == destination:
            break
        for neighbor in graph.get(current, []):
            if neighbor in visited:
                continue
            distance = math.hypot(neighbor.x - current.x, neighbor.z - current.z)
            candidate = costs[current] + distance
            if candidate < costs.get(neighbor, math.inf):
                if allowed is not None and not allowed(
                    GroundSegment(current, neighbor, False)
                ):
                    continue
                costs[neighbor] = candidate
                previous[neighbor] = current
                estimate = candidate + math.hypot(
                    destination.x - neighbor.x, destination.z - neighbor.z
                )
                heapq.heappush(queue, (estimate, next(serial), neighbor))
    if destination not in previous:
        return []
    points = [destination]
    while points[-1] != origin:
        points.append(previous[points[-1]])
    points.reverse()
    return points


def _pull_string(
    points: list[GroundPosition],
    edges: dict[GroundPosition, tuple[GroundPosition, GroundPosition]],
) -> list[GroundPosition]:
    """Pull a string through the oriented triangle portals in linear time."""

    def area(a: GroundPosition, b: GroundPosition, c: GroundPosition) -> float:
        return (c.x - a.x) * (b.z - a.z) - (b.x - a.x) * (c.z - a.z)

    portals = [(points[0], points[0])]
    for index, point in enumerate(points[1:-1], 1):
        if point not in edges:
            continue
        a, b = edges[point]
        if area(points[index - 1], points[index + 1], a) < 0:
            portals.append((a, b))
        else:
            portals.append((b, a))
    portals.append((points[-1], points[-1]))
    apex = left = right = points[0]
    apex_index = left_index = right_index = 0
    result = [apex]
    index = 1
    while index < len(portals):
        new_left, new_right = portals[index]
        if area(apex, right, new_right) <= 0:
            if apex == right or area(apex, left, new_right) > 0:
                right, right_index = new_right, index
            else:
                result.append(left)
                apex, apex_index = left, left_index
                left = right = apex
                left_index = right_index = apex_index
                index = apex_index + 1
                continue
        if area(apex, left, new_left) >= 0:
            if apex == left or area(apex, right, new_left) < 0:
                left, left_index = new_left, index
            else:
                result.append(right)
                apex, apex_index = right, right_index
                left = right = apex
                left_index = right_index = apex_index
                index = apex_index + 1
                continue
        index += 1
    if result[-1] != points[-1]:
        result.append(points[-1])
    return [p for index, p in enumerate(result) if index == 0 or p != result[index - 1]]
