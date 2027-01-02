"""F-16 DTC threat points, using the same visibility as the generated mission."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from shapely.geometry import LineString, Point

from game.ato.flightwaypointtype import FlightWaypointType as WP
from game.data.units import ANTI_AIR_UNIT_CLASSES, UnitClass
from game.theater.player import Player
from .afacthreats import verified_ceiling

if TYPE_CHECKING:
    from dcs import Mission
    from game.unitmap import UnitMap


@dataclass(frozen=True)
class Threat:
    side: Player
    name: str
    position: tuple[float, float]
    radius: float
    type_id: str
    label: str


def _label(type_id: str, display: str, fallback: str) -> str:
    name = f"{display} {type_id}".upper()
    match = re.search(r"\b(HQ|SA)[- ]?(\d{1,2})(?!\d)", name)
    if match:
        return ("H" if match[1] == "HQ" else "") + match[2]
    # Display names vary by pack. Use family labels for related variants,
    # but keep each site's actual radius. The rings never depend on this list.
    compact = re.sub("[^A-Z0-9]", "", name)
    for system, short in (
        ("PATRIOT", "P"),
        ("MIM104", "P"),
        ("LVS103", "103"),
        ("RBS70", "R70"),
        ("RBS98", "R98"),
        ("NASAMS", "NS"),
        ("HAWK", "HK"),
        ("PANTSIR", "22"),
        ("TORM2", "15"),
        ("9K35", "13"),
        ("BUK", "BUK"),
        ("S350", "350"),
        ("SAMPT", "SMP"),
        ("THAAD", "THD"),
        ("IRIST", "IT"),
        ("IRONDOME", "ID"),
        ("DAVID", "DS"),
        ("SKYSABRE", "SSB"),
        ("STORMER", "HVM"),
        ("SKYRANGER", "SKR"),
        ("FLARAKRAD", "RO"),
        ("OZELOT", "OZ"),
        ("MISTRAL", "MIS"),
        ("PGL625", "625"),
        ("LAVAD", "LAV"),
        ("CRAM", "CR"),
        ("SPAAG", "AAA"),
        ("AAA", "AAA"),
        ("AA20", "AAA"),
        ("ZU23", "AAA"),
        ("KS19", "AAA"),
        ("ZIS150AA", "AAA"),
    ):
        if system in compact:
            return short
    return re.sub("[^A-Z0-9]", "", fallback.upper())[:3] or "SAM"


def collect(mission: Mission, registry: UnitMap) -> list[Threat]:
    """Keep one operational ring per exported site or visible frontline group."""
    sites: dict[tuple[Player, str], Threat] = {}
    for side in (Player.BLUE, Player.RED):
        coalition = mission.coalition.get(side.value.lower())
        if coalition is None:
            continue
        for country in coalition.countries.values():
            for group in country.vehicle_group + country.ship_group:
                if group.hidden_on_mfd:
                    continue
                for native in group.units:
                    mapped = registry.theater_objects.get(native.name)
                    if mapped:
                        unit = mapped.theater_unit
                        site = unit.ground_object
                        if not unit.alive or not unit.is_anti_air or not unit.unit_type:
                            continue
                        if unit.unit_type.unit_class is UnitClass.MANPAD:
                            continue
                        name, position = site.name, site.position
                        if (side, name) in sites:
                            continue
                        radius = unit.threat_range.meters
                        # A launcher without its required radar cannot supply the ring.
                        if radius <= 0 or radius != site.max_threat_range().meters:
                            continue
                        display = unit.unit_type.display_name
                    else:
                        front = registry.front_line_units.get(native.name)
                        if (
                            not front
                            or front.unit_type.unit_class not in ANTI_AIR_UNIT_CLASSES
                        ):
                            continue
                        if front.unit_type.unit_class is UnitClass.MANPAD:
                            continue
                        name, position = group.name, native.position
                        radius = (
                            getattr(front.unit_type.dcs_unit_type, "threat_range", 0)
                            or 0
                        )
                        display = front.unit_type.display_name
                    if radius <= 0 or not math.isfinite(radius):
                        continue
                    key = (side, name)
                    if key not in sites:
                        sites[key] = Threat(
                            side,
                            name,
                            (position.x, position.y),
                            radius,
                            native.type,
                            _label(native.type, display, name if mapped else "SAM"),
                        )
    return list(sites.values())


def points(
    threats: list[Threat],
    side: Player,
    flight: Any,
    *,
    high_digit_sams_ultimate: bool = False,
) -> list[dict[str, Any]]:
    target = getattr(getattr(flight, "package", None), "target", None)
    route = [
        (wp.position.x, wp.position.y)
        for wp in getattr(flight, "waypoints", ())
        if wp.waypoint_type not in (WP.BULLSEYE, WP.DIVERT)
    ]
    path = LineString(route) if len(route) > 1 else Point(route[0]) if route else None
    focus = (target.position.x, target.position.y) if target else None

    def rank(site: Threat) -> tuple[bool, float, float, str]:
        distance = math.dist(focus, site.position) if focus else 0
        gap = path.distance(Point(site.position)) if path is not None else distance
        return (
            site.name != getattr(target, "name", None),
            max(0, gap - site.radius),
            distance if focus else -site.radius,
            site.name,
        )

    selected = sorted((s for s in threats if s.side is side.opponent), key=rank)
    # MPD/THREAT_PTS.lua reserves 56–70. Custom (definition 1) retains
    # the campaign radius and label even for types absent from ED's list.
    return [
        {
            "number": i,
            "id": f"THREAT_PTS{55+i}",
            "x": site.position[0],
            "y": site.position[1],
            "threatName": "Custom",
            "def_num": 1,
            "text": site.label,
            "radius": site.radius,
            "alt": verified_ceiling(
                site.type_id, high_digit_sams_ultimate=high_digit_sams_ultimate
            )
            or 9144,
            "elev": 0,
            "ring": True,
        }
        for i, site in enumerate(selected[:15], 1)
    ]
