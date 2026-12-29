from __future__ import annotations

from datetime import datetime
from typing import Optional, Type, TYPE_CHECKING

from dcs.mapping import Point

from .airassault import AirAssaultLayout
from .airlift import AirliftLayout
from .formationattack import (
    FormationAttackBuilder,
    FormationAttackFlightPlan,
    FormationAttackLayout,
)
from .patrolling import PatrollingLayout
from .recon import ReconLayout
from .waypointbuilder import WaypointBuilder
from ..flighttype import AGENT_TASKS, FlightType
from ..flightwaypoint import FlightWaypoint
from ..packagewaypoints import PackageWaypoints
from ...utils import feet, Speed

if TYPE_CHECKING:
    from ..flight import Flight


def _agent_route(primary: Flight | None) -> ReconLayout | None:
    if primary is not None and primary.flight_type in AGENT_TASKS:
        layout = primary.flight_plan.layout
        if isinstance(layout, ReconLayout):
            return layout
    return None


class EscortFlightPlan(FormationAttackFlightPlan):
    @staticmethod
    def builder_type() -> Type[Builder]:
        return Builder

    def request_escort_at(self) -> FlightWaypoint | None:
        """Nobody is escorting the escort.

        Inherited from the formation, this said "from my join to my split", which put
        the escort into the package's own escort window -- so the package asked its
        escort when its escorts are dismissed. The escort answers by asking the flight
        it is protecting, and when that flight is a patrol, the patrol answers by
        asking the package when its escorts are dismissed. Round it went until the
        stack ran out, taking with it whatever request had asked the question: put an
        escort on a TARCAP and the map went blank, because the one call that draws it
        died in the loop.

        The window belongs to what is being escorted. An escort is not it.
        """
        return None

    def dismiss_escort_at(self) -> FlightWaypoint | None:
        return None

    @property
    def target_area_waypoint(self) -> FlightWaypoint:
        # A player may have moved the drop point within the agent zone.
        if _agent_route(self.package.primary_flight) is not None:
            return self.tot_waypoint
        return super().target_area_waypoint

    def speed_between_waypoints(self, a: FlightWaypoint, b: FlightWaypoint) -> Speed:
        # A transport is not a formation flight. Plan the shared legs at its
        # speed, otherwise a fighter joins long after the helicopter has passed.
        primary = self.package.primary_flight
        route = _agent_route(primary)
        if primary is not None and route is not None:
            plan = primary.flight_plan
            if a is self.layout.join and route.nav_to:
                start = route.nav_to[-2] if len(route.nav_to) > 1 else route.departure
                return plan.speed_between_waypoints(start, route.nav_to[-1])
            if a is self.layout.join or a is self.layout.ingress:
                start = route.nav_to[-1] if route.nav_to else route.departure
                return plan.speed_between_waypoints(start, route.observation)
            if b is self.layout.split:
                end = route.nav_from[0] if route.nav_from else route.arrival
                return plan.speed_between_waypoints(route.observation, end)
        return super().speed_between_waypoints(a, b)

    @property
    def split_time(self) -> datetime:
        # Avoid infinite recursion when this escort flight is itself the primary flight
        # This can happen when only escort flights remain in a package
        primary = self.package.primary_flight
        if primary is None or primary is self.flight or not primary.flight_plan:
            return super().split_time
        departure = primary.flight_plan.mission_departure_time
        if _agent_route(primary) is not None:
            return departure + self.travel_time_between_waypoints(
                self.tot_waypoint, self.layout.split
            )
        return departure

    @property
    def landing_time(self) -> datetime:
        if _agent_route(self.package.primary_flight) is not None:
            return self.split_time + self.travel_time_between_waypoints(
                self.layout.split, self.layout.arrival
            )
        return super().landing_time


class Builder(FormationAttackBuilder[EscortFlightPlan, FormationAttackLayout]):
    @property
    def escorted_flight(self) -> Optional[Flight]:
        """The flight this escort is protecting, or None if there is nobody to protect.

        A package names its primary flight by mission-type priority and the escort
        types sit at the bottom of that list, so a package that holds nothing but
        escorts -- the first flight added to a new package, or one whose strikers were
        all cancelled -- elects an escort as its own primary. Reading that flight's
        plan while its plan is the one being built re-enters this builder, which is an
        unbounded recursion rather than a plan. An escort with nobody but itself (or
        another escort, which resolves back the same way) to escort protects nothing
        in particular, so it flies the package's ordinary geometry instead.
        """
        primary = self.package.primary_flight
        if primary is None or primary is self.flight:
            return None
        if primary.flight_type.is_escort_type:
            return None
        return primary

    def layout(self) -> FormationAttackLayout:
        non_formation_escort = False
        escorted = self.escorted_flight
        route = _agent_route(escorted)
        if route is not None:
            return self._agent_layout(route)

        if self.package.waypoints_need_regeneration():
            self.package.waypoints = PackageWaypoints.create(
                self.package, self.coalition, dump_debug_info=False
            )
            if escorted:
                departure = escorted.flight_plan.layout.departure
                self.package.waypoints.join = departure.position.lerp(
                    self.package.target.position, 0.2
                )
                non_formation_escort = True

        assert self.package.waypoints is not None
        builder = WaypointBuilder(self.flight)
        ingress, target = builder.escort(
            self.package.waypoints.ingress, self.package.target
        )
        if non_formation_escort:
            target.position = self.package.waypoints.join
        ingress.only_for_player = True
        target.only_for_player = True
        join_pos = (
            WaypointBuilder.perturb(self.package.waypoints.ingress, feet(500))
            if self.flight.is_helo
            else self.package.waypoints.join
        )
        join = builder.join(join_pos)

        split = builder.split(self._get_split())

        # Protect patrols on their racetrack. Attack escorts wait at their ingress,
        # not at the target-relative initial point inside the enemy defences.
        racetrack_hold = self._racetrack_hold_point(escorted)
        if racetrack_hold is not None:
            initial = builder.escort_hold(racetrack_hold)
        else:
            initial = builder.escort_hold(ingress.position)

        if escorted and escorted.flight_type in [
            FlightType.AIR_ASSAULT,
            FlightType.TRANSPORT,
        ]:
            layout = escorted.flight_plan.layout
            assert isinstance(layout, AirAssaultLayout) or isinstance(
                layout, AirliftLayout
            )
            if isinstance(layout, AirliftLayout):
                ascent = layout.pickup_ascent or layout.drop_off_ascent
                assert ascent is not None
                join = builder.join(ascent.position)
                if layout.pickup and layout.drop_off_ascent:
                    join = builder.join(layout.drop_off_ascent.position)
            split = builder.split(layout.arrival.position)
            if layout.drop_off:
                initial = builder.escort_hold(
                    layout.drop_off.position,
                )

        hold = None
        if not (self.flight.is_helo or non_formation_escort):
            hold_position = self._hold_point(join.position)
            if hold_position is not None:
                hold = builder.hold(hold_position)
        return self._assemble(builder, hold, join, ingress, initial, target, split)

    def _agent_layout(self, route: ReconLayout) -> FormationAttackLayout:
        # Agent zones have no attack ingress. Follow the transport's last
        # approach and first return leg, even if the package has cached points.
        builder = WaypointBuilder(self.flight)
        zone = route.observation.position
        start = route.departure.position
        if len(route.nav_to) >= 2:
            join = route.nav_to[-2].position
        else:
            first = route.nav_to[0].position if route.nav_to else zone
            join = start.lerp(first, 0.2)
        ingress = route.nav_to[-1].position if route.nav_to else join.midpoint(zone)
        end = route.nav_from[0] if route.nav_from else route.arrival
        split = end.position
        if end is route.arrival or end.name == "ALIGN":
            split = zone.lerp(split, 0.2)

        # Use a single AI-visible point at escort altitude. Copying the
        # transport's pickup waypoint would also give the escort a Land task.
        return self._assemble(
            builder,
            hold=None,
            join=builder.join(join),
            ingress=builder.nav(
                ingress, builder.get_combat_altitude, self.flight.is_helo
            ),
            initial=None,
            target=builder.escort_hold(zone),
            split=builder.split(split),
        )

    def _assemble(
        self,
        builder: WaypointBuilder,
        hold: FlightWaypoint | None,
        join: FlightWaypoint,
        ingress: FlightWaypoint,
        initial: FlightWaypoint | None,
        target: FlightWaypoint,
        split: FlightWaypoint,
    ) -> FormationAttackLayout:
        refuel = self._build_refuel(builder)
        departure = builder.takeoff(self.flight.departure)
        nav_to = builder.nav_path(
            hold.position if hold else departure.position,
            join.position,
            builder.get_cruise_altitude,
        )

        nav_from = builder.nav_path(
            refuel.position if refuel else split.position,
            self.flight.arrival.position,
            builder.get_cruise_altitude,
        )

        return FormationAttackLayout(
            departure=departure,
            hold=hold,
            nav_to=nav_to,
            join=join,
            ingress=ingress,
            initial=initial,
            targets=[target],
            split=split,
            refuel=refuel,
            nav_from=nav_from,
            arrival=builder.land(self.flight.arrival),
            divert=builder.divert(self.flight.divert),
            bullseye=builder.bullseye(),
            custom_waypoints=list(),
        )

    @staticmethod
    def _racetrack_hold_point(primary: Optional[Flight]) -> Optional[Point]:
        """Center of the protected flight's racetrack, if it flies one.

        AWACS and tanker flights orbit a racetrack that is stationed far from the
        package's target reference (70-80 NM beyond the threat boundary). Returning
        the racetrack center lets the escort hold on the orbit it is meant to
        protect, instead of at the unrelated target-relative escort-hold geometry.
        Returns None for other primaries, which use the ingress or transport route.
        """
        if primary is None:
            return None
        flight_plan = primary.flight_plan
        if not flight_plan.is_patrol(flight_plan):
            return None
        layout = flight_plan.layout
        assert isinstance(layout, PatrollingLayout)
        return layout.patrol_start.position.midpoint(layout.patrol_end.position)

    def build(self, dump_debug_info: bool = False) -> EscortFlightPlan:
        return EscortFlightPlan(self.flight, self.layout())
