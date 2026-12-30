from __future__ import annotations

import random
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any, List, Optional, TYPE_CHECKING

from dcs import Point
from dcs.planes import C_101CC, C_101EB, Su_33, FA_18C_hornet, C_130J_30

from game.ato.savedpoints import SavedPoint, points_of, SavedDrawing, drawings_of
from game.dcs.aircrafttype import AircraftType, PROBE_ADAPTER_PROPERTY
from game.theater import ControlPoint, MissionTarget
from game.utils import max_optional_distance
from .flightmembers import FlightMembers
from .flightroster import FlightRoster
from .flightstate import FlightState, Navigating, Uninitialized
from .flightstate.killed import Killed
from .flighttype import FlightType
from .loadouts import Weapon
from ..radio.CallsignContainer import CallsignContainer
from ..radio.RadioFrequencyContainer import RadioFrequencyContainer
from ..radio.TacanContainer import TacanContainer
from ..radio.radios import RadioFrequency
from ..radio.tacan import TacanChannel
from ..sidc import (
    Entity,
    SidcDescribable,
    StandardIdentity,
    Status,
    SymbolSet,
)

if TYPE_CHECKING:
    from game.sim.gameupdateevents import GameUpdateEvents
    from game.sim.simulationresults import SimulationResults
    from game.squadrons import Squadron, Pilot
    from game.theater.player import Player
    from game.transfers import TransferOrder
    from game.data.weapons import WeaponType
    from .flightmember import FlightMember
    from .flightplans.flightplan import FlightPlan
    from .flightwaypoint import FlightWaypoint
    from .package import Package
    from .starttype import StartType
    from game.utils import Distance

F18_TGP_PYLON: int = 4


class Flight(
    SidcDescribable, RadioFrequencyContainer, TacanContainer, CallsignContainer
):
    def __init__(
        self,
        package: Package,
        squadron: Squadron,
        count: int,
        flight_type: FlightType,
        start_type: StartType,
        divert: Optional[ControlPoint],
        custom_name: Optional[str] = None,
        cargo: Optional[TransferOrder] = None,
        roster: Optional[FlightRoster] = None,
        frequency: Optional[RadioFrequency] = None,
        channel: Optional[TacanChannel] = None,
        callsign_tcn: Optional[str] = None,
        claim_inv: bool = True,
    ) -> None:
        if flight_type.is_afac:
            from game.ato.afac import enabled

            if not enabled(squadron.settings) or not squadron.aircraft.capable_of(
                flight_type
            ):
                raise ValueError(
                    "AFAC requires an eligible aircraft and enabled Realistic CAS AFAC missions"
                )
            if roster is not None and roster.player_count:
                raise ValueError("AFAC missions currently support AI pilots only")
        self.id = uuid.uuid4()
        self.package = package
        self.coalition = squadron.coalition
        self.squadron = squadron
        self.flight_type = flight_type
        if claim_inv:
            self.squadron.claim_inventory(count)
        if roster is None:
            self.roster = FlightMembers(self, initial_size=count)
        else:
            self.roster = FlightMembers.from_roster(self, roster)
        self.divert = divert

        self.start_type = start_type
        self.custom_name = custom_name
        self.group_id: int = 0

        # When True, weapons that don't need a locked target (decoys, unguided) are
        # released at the ingress point regardless of range instead of the AI closing
        # to weapon range, so a stand-off decoy/harassment run can bait SAMs from
        # outside their reach. Player/planner toggled; honored by SEAD ingress.
        self.release_at_ingress = False
        self.refuel_before_push = False
        self.tanking_minutes: int | None = None

        # True for the stand-in flights that represent aircraft parked on the ramp.
        # They are given a squadron and a pilot so the debriefing code can account for
        # the airframe, but nobody is sitting in one: bombing the ramp costs aircraft,
        # not aircrew. A plain default, so an older save reads False.
        self.parked_reserve = False

        # When set on an AIR_ASSAULT helicopter flight, the helos land at the
        # objective and do NOT return home: at turn end they redeploy to the base
        # if it was captured, otherwise they are lost. Player/planner toggled.
        self.remain_at_destination = False

        self.frequency = frequency
        if self.unit_type.dcs_unit_type.tacan:
            self.tacan = channel
            self.tcn_name = callsign_tcn

        self.initialize_fuel()
        self.use_same_loadout_for_all_members = True
        self.use_same_livery_for_all_members = True

        # Only used by transport missions.
        self.cargo = cargo

        # Flight properties that can be set in the mission editor. This is used for
        # things like HMD selection, ripple quantity, etc. Any values set here will take
        # the place of the defaults defined by DCS.
        #
        # This is a part of the Flight rather than the Loadout because DCS does not
        # associate these choices with the loadout, and we don't want to reset these
        # options when players switch loadouts.
        self.props: dict[str, Any] = {}

        # Used for simulating the travel to first contact.
        self.state: FlightState = Uninitialized(self, squadron.settings)

        # Will be replaced with a more appropriate FlightPlan later, but start with a
        # cheaply constructed one since adding more flights to the package may affect
        # the optimal layout.
        from .flightplans.flightplanbuildertypes import FlightPlanBuilderTypes

        self._flight_plan_builder = FlightPlanBuilderTypes.for_flight(self)(self)

        is_f18 = self.squadron.aircraft.dcs_unit_type.id == FA_18C_hornet.id
        on_land = not self.squadron.location.is_fleet
        if on_land and is_f18 and self.coalition.game.settings.atflir_autoswap:
            for fm in self.roster.members:
                fm.loadout.pylons[F18_TGP_PYLON] = Weapon.with_clsid(
                    str(
                        FA_18C_hornet.Pylon4.AN_AAQ_28_LITENING___Targeting_Pod[1][
                            "clsid"
                        ]
                    )
                )

        # altitude offset for planes
        offset_factor = self.coalition.game.settings.max_plane_altitude_offset
        offset_factor = random.randint(0, offset_factor)
        self.plane_altitude_offset: int = 1000 * offset_factor * random.choice([-1, 1])

    @property
    def available_callsigns(self) -> List[str]:
        callsigns = set()
        dcs_unit = self.squadron.aircraft.dcs_unit_type
        category = dcs_unit.category
        category = "Air" if category == "Interceptor" else category
        for name in self.squadron.coalition.faction.country.callsign[category]:
            callsigns.add(name)
        if hasattr(dcs_unit, "callnames"):
            country_name = self.squadron.coalition.faction.country.name
            for c in dcs_unit.callnames:
                if "Combined Joint Task Forces" in country_name or c == country_name:
                    for name in dcs_unit.callnames[c]:
                        callsigns.add(name)
        return sorted(callsigns)

    @property
    def flight_plan(self) -> FlightPlan[Any]:
        return self._flight_plan_builder.get_or_build()

    def degrade_to_custom_flight_plan(self) -> None:
        from .flightplans.custom import Builder as CustomBuilder

        plan = self.flight_plan
        points = [
            point
            for point in plan.waypoints[1:]
            if point is not plan.layout.prerequisite_wait
        ]
        self._flight_plan_builder = CustomBuilder(self, points)
        self.recreate_flight_plan()
        self.flight_plan.layout.prerequisite_wait = plan.layout.prerequisite_wait

    def __getstate__(self) -> dict[str, Any]:
        state = self.__dict__.copy()
        # Avoid persisting the flight state since that's not (currently) used outside
        # mission generation. This is a bit of a hack for the moment and in the future
        # we will need to persist the flight state, but for now keep it out of save
        # compat (it also contains a generator that cannot be pickled).
        del state["state"]
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        state["state"] = Uninitialized(self, state["squadron"].settings)
        if "use_same_loadout_for_all_members" not in state:
            state["use_same_loadout_for_all_members"] = True
        state.setdefault("release_at_ingress", False)
        state.setdefault("refuel_before_push", False)
        state.setdefault("tanking_minutes", None)
        state.setdefault("remain_at_destination", False)
        self.__dict__.update(state)
        if isinstance(self.roster, FlightRoster):
            self.roster = FlightMembers.from_roster(self, self.roster)

    @property
    def blue(self) -> Player:
        return self.squadron.player

    @property
    def standard_identity(self) -> StandardIdentity:
        if self.blue.is_blue:
            return StandardIdentity.FRIEND
        elif self.blue.is_red:
            return StandardIdentity.HOSTILE_FAKER
        else:
            return StandardIdentity.UNKNOWN

    @property
    def sidc_status(self) -> Status:
        return Status.PRESENT if self.alive else Status.PRESENT_DESTROYED

    @property
    def symbol_set_and_entity(self) -> tuple[SymbolSet, Entity]:
        return SymbolSet.AIR, self.flight_type.entity_type

    @property
    def departure(self) -> ControlPoint:
        return self.squadron.location

    @property
    def arrival(self) -> ControlPoint:
        return self.squadron.arrival

    @property
    def count(self) -> int:
        return self.roster.max_size

    @property
    def client_count(self) -> int:
        return self.roster.player_count

    @property
    def saved_points(self) -> list[SavedPoint]:
        """Campaign GPS points, shared across aircraft and exported off-route."""
        return points_of(self)

    @property
    def saved_drawings(self) -> list[SavedDrawing]:
        return drawings_of(self)

    @property
    def unit_type(self) -> AircraftType:
        return self.squadron.aircraft

    @property
    def is_lha(self) -> bool:
        return self.unit_type.lha_capable

    @property
    def is_helo(self) -> bool:
        return self.unit_type.helicopter

    @property
    def is_c130j(self) -> bool:
        return self.unit_type == AircraftType.named("C-130J-30")

    @property
    def points(self) -> List[FlightWaypoint]:
        return self.flight_plan.waypoints[1:]

    @property
    def custom_targets(self) -> List[MissionTarget]:
        return [
            MissionTarget(wpt.name, wpt.position)
            for wpt in self.flight_plan.layout.custom_waypoints
        ]

    def position(self) -> Point:
        return self.state.estimate_position()

    def label_formation_waypoints(self) -> None:
        """Name this flight's join and split for the size of its package.

        A plan that has not been built needs nothing: it will read the package when it
        is built.
        """
        existing = self._flight_plan_builder.existing_flight_plan
        if existing is not None:
            existing.label_formation_waypoints()

    def resize(self, new_size: int) -> None:
        self.squadron.claim_inventory(new_size - self.count)
        self.roster.resize(new_size)

    def set_pilot(self, index: int, pilot: Optional[Pilot]) -> None:
        self.roster.set_pilot(index, pilot)

    @property
    def missing_pilots(self) -> int:
        return self.roster.missing_pilots

    def iter_members(self) -> Iterator[FlightMember]:
        yield from self.roster.members

    @property
    def probe_adapter(self) -> bool:
        """Plan drogue support if at least one A-10C II has a probe."""
        return self.unit_type.dcs_id == "A-10C_2" and any(
            member.properties.get(PROBE_ADAPTER_PROPERTY) is True
            for member in self.iter_members()
        )

    def set_flight_type(self, var: FlightType) -> None:
        if var.is_afac and self.client_count:
            raise ValueError("AFAC missions currently support AI pilots only")
        self.flight_type = var

        # Update _flight_plan_builder so that the builder class remains relevant
        # to the flight type
        from .flightplans.flightplanbuildertypes import FlightPlanBuilderTypes

        self._flight_plan_builder = FlightPlanBuilderTypes.for_flight(self)(self)

    def return_pilots_and_aircraft(self) -> None:
        self.roster.clear()
        self.squadron.claim_inventory(-self.count)

    def initialize_fuel(self) -> None:
        unit_type = self.unit_type.dcs_unit_type
        self.fuel = unit_type.fuel_max
        # Special cases where we want less fuel for takeoff
        if unit_type == Su_33:
            if self.flight_type.is_air_to_air:
                self.fuel = Su_33.fuel_max / 2.2
            else:
                self.fuel = Su_33.fuel_max * 0.8
        elif unit_type in {C_101EB, C_101CC}:
            self.fuel = unit_type.fuel_max * 0.5
        elif unit_type is C_130J_30:
            self.fuel = unit_type.fuel_max * 0.75

    def any_member_has_weapon_of_type(self, weapon_type: WeaponType) -> bool:
        return any(
            m.loadout.has_weapon_of_type(weapon_type) for m in self.iter_members()
        )

    def max_standoff_range(self) -> Optional[Distance]:
        """The longest stand-off launch range across the flight's members, if any."""
        return max_optional_distance(
            m.loadout.max_standoff_range() for m in self.iter_members()
        )

    def __repr__(self) -> str:
        return self.__str__()

    def __str__(self) -> str:
        string = f"[{self.flight_type}] {self.count} x {self.unit_type} - {self.start_type.value}"
        if self.custom_name:
            return f"{self.custom_name} - {string}"
        return string

    def abort(self) -> None:
        from .flightplans.rtb import RtbFlightPlan

        self._flight_plan_builder = RtbFlightPlan.builder_type()(self)
        plan = self._flight_plan_builder.get_or_build()

        self.set_state(
            Navigating(
                self,
                self.squadron.settings,
                plan.abort_index,
                has_aborted=True,
            )
        )

    def set_state(self, state: FlightState) -> None:
        self.state = state

    def on_game_tick(
        self, events: GameUpdateEvents, time: datetime, duration: timedelta
    ) -> None:
        self.state.on_game_tick(events, time, duration)

    @property
    def alive(self) -> bool:
        return self.state.alive

    def kill(self, results: SimulationResults, events: GameUpdateEvents) -> None:
        # This is a bit messy while we're in transition from turn-based to turnless
        # because we want the simulation to have minimal impact on the save game while
        # turns exist so that loading a game is essentially a way to reset the
        # simulation to the start of the turn. As such, we don't actually want to mark
        # pilots killed or reduce squadron aircraft availability, but we do still need
        # the UI to reflect that aircraft were lost and avoid generating those flights
        # when the mission is generated.
        #
        # For now we do this by logging the kill in the SimulationResults, which is
        # similar to the Debriefing. We also set the flight's state to Killed, which
        # will prevent it from being spawned in the mission and updates the SIDC.
        # This does leave an opportunity for players to cheat since the UI won't stop
        # them from cancelling a dead flight, returning the aircraft to the pool. Not a
        # big deal for now.
        # TODO: Support partial kills.
        self.set_state(
            Killed(self.state.estimate_position(), self, self.squadron.settings)
        )
        events.update_flight(self)
        for pilot in self.roster.iter_pilots():
            if pilot is not None:
                results.kill_pilot(self, pilot)

    def recreate_flight_plan(self, dump_debug_info: bool = False) -> None:
        self._flight_plan_builder.regenerate(dump_debug_info)

    def refresh_flight_plan(self, dump_debug_info: bool = False) -> None:
        """Rebuild the flight plan from current world state.

        Unlike :meth:`recreate_flight_plan`, manual timing is preserved.
        Mission generation uses this for motorpool-target packages, whose
        ephemeral groups are rendered only at mission generation time, after
        the plan was first built against empty groups.
        """
        self._flight_plan_builder.regenerate(dump_debug_info)

    @staticmethod
    def clone_flight(flight: Flight) -> Flight:
        clone = Flight(
            flight.package,
            flight.squadron,
            flight.count,
            flight.flight_type,
            flight.start_type,
            flight.divert,
        )
        clone.refuel_before_push = flight.refuel_before_push
        clone.tanking_minutes = flight.tanking_minutes
        return clone
