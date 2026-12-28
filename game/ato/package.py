from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from uuid import UUID
from typing import Any, Dict, Optional, TYPE_CHECKING

from game.db import Database
from game.utils import Distance, Speed, max_optional_distance
from .closestairfields import ObjectiveDistanceCache
from .flight import Flight
from .flightplans.formation import FormationFlightPlan
from .flighttype import AGENT_TASKS, FlightType
from .packagewaypoints import PackageWaypoints
from .traveltime import TotEstimator
from ..radio.RadioFrequencyContainer import RadioFrequencyContainer
from ..radio.radios import RadioFrequency

if TYPE_CHECKING:
    from dcs.mapping import Point

    from game.theater import ControlPoint, MissionTarget


#: The packages whose escort window is being worked out at this moment, by identity.
#: Not a field on the package: it is about a call in flight, and a field would be
#: written into the save as though it were part of the campaign.
_ESCORT_WINDOWS_BEING_WORKED_OUT: set[int] = set()


class Package(RadioFrequencyContainer):
    """A mission package."""

    def __init__(
        self,
        target: MissionTarget,
        db: Database[Flight],
        auto_asap: bool = False,
        custom_name: str | None = None,
        frequency: RadioFrequency | None = None,
    ) -> None:
        self.target = target
        self._db = db
        self.frequency = frequency
        self.custom_name = custom_name
        self.single_route_for_all_flights: bool | None = None

        # True if the package ToT should be reset to ASAP whenever the player makes a
        # change. This is really a UI property rather than a game property, but we want
        # it to persist in the save.
        self.auto_asap = auto_asap
        self.prerequisite_flights: list[UUID] = []
        self.flights: list[Flight] = []

        # Desired TOT as an offset from mission start. Obviously datetime.min is bogus,
        # but it's going to be replaced by whatever is scheduling the package very soon.
        # TODO: Constructor should maybe take the current time and use that to preserve
        # the old behavior?
        self.time_over_target: datetime = datetime.min
        self.waypoints: PackageWaypoints | None = None

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.__dict__.update(state)
        self.__dict__.pop("auto_coordinated", None)
        self.__dict__.setdefault("prerequisite_flights", [])
        # Existing manually edited routes must not be silently replaced on load.
        self.__dict__.setdefault("single_route_for_all_flights", False)

    @property
    def has_players(self) -> bool:
        return any(flight.client_count for flight in self.flights)

    def prerequisite_flight(self, key: UUID) -> Flight | None:
        return self._db.objects.get(key)

    def external_prerequisites(self) -> list[UUID]:
        """Exclude legacy links to this package's own flights."""
        if not self.prerequisite_flights:
            return []
        own_flights = {flight.id for flight in self.flights}
        return [key for key in self.prerequisite_flights if key not in own_flights]

    def max_standoff_range(self) -> Optional[Distance]:
        """The longest stand-off launch range among the package's flights, if any.

        Used by the mission planner to place the ingress point at a realistic launch
        distance for stand-off/cruise-missile-armed flights. Flights without any
        ranged stand-off weapon (e.g. escorts) contribute nothing.
        """
        return max_optional_distance(f.max_standoff_range() for f in self.flights)

    def waypoints_need_regeneration(self) -> bool:
        """Whether the package waypoints must be rebuilt.

        True if they have never been built, or if the package's stand-off launch range
        has changed since they were (e.g. a flight's payload was swapped after the
        ingress point was first computed), which would leave the ingress point at a
        stale distance from the target.
        """
        if self.waypoints is None:
            return True
        return self.waypoints.standoff_range != self.max_standoff_range()

    def formation_speed(self, is_helo: bool) -> Optional[Speed]:
        """The speed of the package when in formation.

        If none of the flights in the package will join a formation, this
        returns None. This is not uncommon, since only strike-like (strike,
        DEAD, anti-ship, BAI, etc.) flights and their escorts fly in formation.
        Others (CAP and CAS, currently) will coordinate in target timing but
        fly their own path to the target.
        """
        speeds = []
        for flight in self.flights:
            if (
                isinstance(flight.flight_plan, FormationFlightPlan)
                and flight.is_helo == is_helo
            ):
                speeds.append(flight.flight_plan.best_flight_formation_speed)
        if not speeds:
            return None
        return min(speeds)

    @contextmanager
    def _working_out_the_escort_window(self) -> Iterator[bool]:
        """False when this package is already in the middle of working it out.

        The window is asked of every flight, and a flight answers with a time that can
        be derived from the window itself -- an escort takes its own from the flight it
        protects, and a patrol being protected takes its own from the window. Asked in
        that order the question has no answer, and what it used to do about that was
        recurse until the stack ran out, which killed the request it was answering: the
        map draws itself from one of those, so an escort on a patrol emptied it.

        Nobody is a better answer than nothing at all. A flight that finds the window
        being worked out already falls back to its own timing, which is what it would
        have used if the package had no escorts.
        """
        key = id(self)
        if key in _ESCORT_WINDOWS_BEING_WORKED_OUT:
            yield False
            return
        _ESCORT_WINDOWS_BEING_WORKED_OUT.add(key)
        try:
            yield True
        finally:
            _ESCORT_WINDOWS_BEING_WORKED_OUT.discard(key)

    # TODO: Should depend on the type of escort.
    # SEAD might be able to leave before CAP.
    @property
    def escort_start_time(self) -> datetime | None:
        with self._working_out_the_escort_window() as ours:
            if not ours:
                return None
            return self._escort_start_time

    @property
    def _escort_start_time(self) -> datetime | None:
        times = []
        for flight in self.flights:
            waypoint = flight.flight_plan.request_escort_at()
            if waypoint is None:
                continue
            tot = flight.flight_plan.tot_for_waypoint(waypoint)
            if tot is None:
                logging.error(
                    f"{flight} requested escort at {waypoint} but that "
                    "waypoint has no TOT. It may not be escorted."
                )
                continue
            times.append(tot)
        if times:
            return min(times)
        return None

    @property
    def escort_end_time(self) -> datetime | None:
        with self._working_out_the_escort_window() as ours:
            if not ours:
                return None
            return self._escort_end_time

    @property
    def _escort_end_time(self) -> datetime | None:
        times = []
        for flight in self.flights:
            waypoint = flight.flight_plan.dismiss_escort_at()
            if waypoint is None:
                continue
            tot = flight.flight_plan.tot_for_waypoint(waypoint)
            if tot is None:
                tot = flight.flight_plan.depart_time_for_waypoint(waypoint)
            if tot is None:
                logging.error(
                    f"{flight} dismissed escort at {waypoint} but that "
                    "waypoint has no TOT or departure time. It may not be "
                    "escorted."
                )
                continue
            times.append(tot)
        if times:
            return max(times)
        return None

    @property
    def mission_departure_time(self) -> datetime | None:
        times = []
        for flight in self.flights:
            times.append(flight.flight_plan.mission_departure_time)
        if times:
            return max(times)
        return None

    def set_tot_asap(self, now: datetime) -> None:
        self.time_over_target = TotEstimator(self).earliest_tot(now)

    def add_flight(self, flight: Flight) -> None:
        """Adds a flight to the package."""
        self.flights.append(flight)
        self._db.add(flight.id, flight)
        self.label_formation_waypoints()

    def remove_flight(self, flight: Flight) -> set[Package]:
        """Remove the flight and return the packages that lost a prerequisite."""
        if getattr(flight, "flight_type", None) in AGENT_TASKS:
            from game.spies.air import release

            release(flight)
        self.flights.remove(flight)
        self._db.remove(flight.id)
        affected: set[Package] = set()
        coalition = getattr(flight, "coalition", None)
        if coalition is not None:
            for package in coalition.ato.packages:
                if flight.id in package.prerequisite_flights:
                    package.prerequisite_flights.remove(flight.id)
                    affected.add(package)
        flight.return_pilots_and_aircraft()
        if flight.cargo is not None:
            flight.cargo.transport = None
        if not self.flights:
            self.waypoints = None
        self.label_formation_waypoints()
        return affected

    def label_formation_waypoints(self) -> None:
        """Name every flight's join and split for the size of the package.

        A package of one has nobody to meet and nobody to part from, so those two
        points read as nav points; a second flight makes them a join and a split
        again, for every flight in the package. Done here rather than per flight
        because adding one flight changes what every other flight's route says.
        """
        for flight in self.flights:
            flight.label_formation_waypoints()

    @property
    def primary_flight(self) -> Optional[Flight]:
        task = self.primary_task
        if not task:
            return None
        primaries = [x for x in self.flights if x.flight_type == task]
        if len(primaries) > 0:
            return primaries[0]
        return None

    @property
    def primary_task(self) -> Optional[FlightType]:
        if not self.flights:
            return None

        flight_counts: Dict[FlightType, int] = defaultdict(lambda: 0)
        for flight in self.flights:
            flight_counts[flight.flight_type] += 1

        # The package will contain a mix of mission types, but in general we can
        # determine the goal of the mission because some mission types are more
        # likely to be the main task than others. For example, a package with
        # only CAP flights is a CAP package, a flight with CAP and strike is a
        # strike package, a flight with CAP and DEAD is a DEAD package, and a
        # flight with strike and SEAD is an OCA/Strike package. This list defines the
        # priority order for package task names. The package's primary task will be the
        # first task in this list that matches a flight in the package.
        tasks_by_priority = [
            FlightType.CAS,
            FlightType.STRIKE,
            FlightType.ANTISHIP,
            FlightType.OCA_AIRCRAFT,
            FlightType.OCA_RUNWAY,
            FlightType.BAI,
            FlightType.DEAD,
            FlightType.TRANSPORT,
            FlightType.AIR_ASSAULT,
            FlightType.ARMED_RECON,
            FlightType.RECON,
            *AGENT_TASKS,
            FlightType.AFAC_AREA,
            FlightType.AFAC_FRONTLINE,
            FlightType.SEAD,
            FlightType.SEAD_SWEEP,
            FlightType.TARCAP,
            FlightType.BARCAP,
            FlightType.AEWC,
            FlightType.FERRY,
            FlightType.RECOVERY,
            FlightType.REFUELING,
            FlightType.SWEEP,
            FlightType.SEAD_ESCORT,
            FlightType.ESCORT,
        ]
        for task in tasks_by_priority:
            if flight_counts[task]:
                return task

        # If we get here, our task_priorities list above is incomplete. Log the
        # issue and return the type of *any* flight in the package.
        some_mission = next(iter(self.flights)).flight_type
        logging.warning(f"Unhandled mission type: {some_mission}")
        return some_mission

    @property
    def package_description(self) -> str:
        """Generates a package description based on flight composition."""
        task = self.primary_task
        if task is None:
            return "No mission"
        oca_strike_types = {FlightType.OCA_AIRCRAFT, FlightType.OCA_RUNWAY}
        if task in oca_strike_types:
            return "OCA Strike"
        return str(task)

    @property
    def refuel_point(self) -> Optional["Point"]:
        """Where a flight in this package meets its tanker, or None if nowhere.

        An offensive package gets one from its own geometry, behind the split point.
        A defensive one -- a BARCAP over a friendly base -- has no package geometry at
        all, because there is no ingress to solve for, so the point is put halfway
        between the field the package flies from and what it is defending. Both ends
        are friendly ground by construction, which is the only property the refuelling
        point has to have.

        An OFFENSIVE package that has simply not solved its geometry yet gets None
        rather than the fallback: halfway to an enemy target is not a place to send a
        tanker.
        """
        if self.waypoints is not None:
            return self.waypoints.refuel
        if not self.flights:
            return None
        if not self.target.is_friendly(self.flights[0].coalition.player):
            return None
        try:
            origin = self.departure_closest_to_target()
        except RuntimeError:
            # It only knows about airfields, so a package flying off a carrier has no
            # answer for it. The flight's own departure always does.
            origin = self.flights[0].departure
        target = self.target.position
        return origin.position.point_from_heading(
            origin.position.heading_between_point(target),
            origin.position.distance_to_point(target) / 2,
        )

    def departure_closest_to_target(self) -> ControlPoint:
        # We'll always have a package, but if this is being planned via the UI
        # it could be the first flight in the package.
        if not self.flights:
            raise RuntimeError(
                "Cannot determine source airfield for package with no flights"
            )

        # The package airfield is either the flight's airfield (when there is no
        # package) or the closest airfield to the objective that is the
        # departure airfield for some flight in the package.
        cache = ObjectiveDistanceCache.get_closest_airfields(self.target)
        for airfield in cache.operational_airfields:
            for flight in self.flights:
                if flight.departure == airfield:
                    return airfield
        raise RuntimeError("Could not find any airfield assigned to this package")

    @staticmethod
    def clone_package(package: Package) -> Package:
        clone = Package(package.target, package._db, package.auto_asap)
        clone.single_route_for_all_flights = package.single_route_for_all_flights
        clone.time_over_target = deepcopy(package.time_over_target)
        for f in package.flights:
            cf = Flight.clone_flight(f)
            cf.flight_plan.layout = deepcopy(f.flight_plan.layout)
            cf.package = clone
            clone.add_flight(cf)
        clone.prerequisite_flights = package.external_prerequisites()
        return clone

    def all_flights_waiting_for_start(self) -> bool:
        """Returns True if all flights in the package are waiting for start."""
        for flight in self.flights:
            if not flight.state.is_waiting_for_start:
                return False
        return True
