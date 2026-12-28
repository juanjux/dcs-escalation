"""One visual pass over the assigned base, then return to the planned arrival."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterator, TYPE_CHECKING

from game.airportdata import field_elevation_for_airport
from game.espionage import RECON_RADIUS_NM
from game.utils import feet, meters, nautical_miles
from .ibuilder import IBuilder
from .planningerror import PlanningError
from .standard import StandardFlightPlan, StandardLayout
from .uizonedisplay import UiZone, UiZoneDisplay
from .waypointbuilder import WaypointBuilder

if TYPE_CHECKING:
    from ..flightwaypoint import FlightWaypoint
    from game.spies.air import AgentZone
    from game.theater import MissionTarget


def field_height(target: MissionTarget) -> float:
    from game.theater.controlpoint import Airfield

    if not isinstance(target, Airfield):
        return 0
    return field_elevation_for_airport(target.theater.terrain, target.airport) or 0


@dataclass
class ReconLayout(StandardLayout):
    observation: FlightWaypoint

    def iter_waypoints(self) -> Iterator[FlightWaypoint]:
        yield self.departure
        yield from self.nav_to
        yield self.observation
        yield from self.nav_from
        yield self.arrival
        if self.divert is not None:
            yield self.divert
        yield self.bullseye
        yield from self.custom_waypoints


class ReconFlightPlan(StandardFlightPlan[ReconLayout], UiZoneDisplay):
    @staticmethod
    def builder_type() -> type[Builder]:
        return Builder

    @property
    def tot_waypoint(self) -> FlightWaypoint:
        return self.layout.observation

    def tot_for_waypoint(self, waypoint: FlightWaypoint) -> datetime | None:
        return self.tot if waypoint is self.tot_waypoint else None

    def depart_time_for_waypoint(self, waypoint: FlightWaypoint) -> datetime | None:
        return None

    @property
    def mission_begin_on_station_time(self) -> datetime:
        return self.tot

    @property
    def mission_departure_time(self) -> datetime:
        return self.tot

    def ui_zone(self) -> UiZone:
        from game.spies.air import AgentZone, radius_nm

        zone = self.package.target
        if isinstance(zone, AgentZone):
            return UiZone([zone.center], nautical_miles(radius_nm(zone.recovery)))
        return UiZone([zone.position], nautical_miles(RECON_RADIUS_NM))


class Builder(IBuilder[ReconFlightPlan, ReconLayout]):
    def layout(self) -> ReconLayout:
        from game.theater.controlpoint import Airfield, Fob

        from game.spies.air import AgentZone

        base = self.package.target
        if isinstance(base, AgentZone):
            return self.agent_layout(base)
        if (
            not isinstance(base, (Airfield, Fob))
            or base.captured != self.is_player.opponent
        ):
            raise PlanningError(
                "Reconnaissance requires an enemy airfield or forward base."
            )
        builder = WaypointBuilder(self.flight)
        game = self.coalition.game
        helo = self.flight.is_helo
        cruise = (
            feet(game.settings.heli_cruise_alt_agl)
            if helo
            else builder.get_cruise_altitude
        )
        altitude = cruise
        clouds = game.conditions.weather.clouds
        if clouds is not None:
            # A cloud deck below field elevation must not create an underground
            # waypoint. Helicopter routes use AGL, while the cloud base is MSL.
            field = field_height(base)
            margin = feet(500).meters
            datum = field if helo else 0
            floor = field + min(margin, cruise.meters) - datum
            altitude = meters(
                max(floor, min(cruise.meters, clouds.base - datum - margin))
            )
        point = builder.nav(base.position, altitude, helo)
        if not helo:
            # The weather and the recorded DCS altitude are both MSL.
            point.alt_type = "BARO"
        point.name = "RECON"
        point.pretty_name = point.description = f"Reconnaissance over {base.name}"
        point.flyover = True
        return ReconLayout(
            departure=builder.takeoff(self.flight.departure),
            nav_to=builder.nav_path(
                self.flight.departure.position, base.position, cruise, helo
            ),
            observation=point,
            nav_from=builder.nav_path(
                base.position, self.flight.arrival.position, cruise, helo
            ),
            arrival=builder.land(self.flight.arrival),
            divert=builder.divert(self.flight.divert),
            bullseye=builder.bullseye(),
            custom_waypoints=[],
        )

    def agent_layout(self, zone: AgentZone) -> ReconLayout:
        builder = WaypointBuilder(self.flight)
        helo = self.flight.is_helo
        cruise = (
            feet(self.coalition.game.settings.heli_cruise_alt_agl)
            if helo
            else builder.get_cruise_altitude
        )
        waypoint = (
            builder.pickup_zone(zone)
            if helo
            else builder.nav(zone.position, cruise, False)
        )
        waypoint.name = "AGENT LZ" if helo else "AGENT DROP"
        waypoint.pretty_name = zone.name
        waypoint.description = zone.waypoint_description(helo)
        waypoint.flyover = not helo
        return ReconLayout(
            departure=builder.takeoff(self.flight.departure),
            nav_to=builder.nav_path(
                self.flight.departure.position, zone.position, cruise, helo
            ),
            observation=waypoint,
            nav_from=builder.nav_path(
                zone.position, self.flight.arrival.position, cruise, helo
            ),
            arrival=builder.land(self.flight.arrival),
            divert=builder.divert(self.flight.divert),
            bullseye=builder.bullseye(),
            custom_waypoints=[],
        )

    def build(self, dump_debug_info: bool = False) -> ReconFlightPlan:
        return ReconFlightPlan(self.flight, self.layout())
