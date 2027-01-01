from __future__ import annotations

import logging
import typing
from datetime import timedelta
from itertools import chain
from typing import TYPE_CHECKING, Any

from dcs.countries import countries_by_name
from dcs.terrain import Airport, Terrain

from game.ato import FlightType
from game.ato.flightplans.formation import FormationLayout
from game.ato.flightplans.waypointbuilder import WaypointBuilder
from game.ato.packagewaypoints import PackageWaypoints
from game.data.doctrine import MODERN_DOCTRINE, COLDWAR_DOCTRINE, WWII_DOCTRINE
from game.squadrons import morale
from game.theater import SeasonalConditions, Airfield
from game.theater.player import Player
from game.theater.theatergroundobject import ShipGroundObject, TheaterGroundObject

if TYPE_CHECKING:
    from game import Game
    from game.ato import Flight


def try_set_attr(obj: Any, attr_name: str, val: Any = None) -> None:
    if not hasattr(obj, attr_name):
        setattr(obj, attr_name, val)


class Migrator:
    def __init__(self, game: Game, is_liberation: bool):
        self.game = game
        self.is_liberation = is_liberation
        self._migrate_game()

    def _migrate_game(self) -> None:
        self._update_doctrine()
        self._update_control_points()
        self._update_packagewaypoints()
        self._update_package_attributes()
        self._update_factions()
        self._update_f15ex_v3()
        self._update_flights()
        self._update_squadrons()
        self._remove_captured_aircraft()
        self._cancel_relocations_off_damaged_runways()
        self._update_transfers()
        self._release_untasked_flights()
        self._reconcile_available_pilots()
        self._clear_leave_requests_from_the_wounded()
        self._restate_the_morale_numbers()
        self._collapse_the_tanker_options()
        self._update_weather()
        self._update_tgos()
        self._relabel_formation_waypoints()
        try_set_attr(self.game.settings, "motorpool_enabled", True)
        try_set_attr(self.game.settings, "motorpool_spawn_cap", 10)
        self._ensure_motorpool_tgos()
        self._register_new_tgos()
        self._rebuild_iads_topology()
        self._reload_terrain()
        self._update_theater()
        self._update_campaign_name()

        # TODO: remove in due time as this is supposedly fixed
        self.game.settings.nevatim_parking_fix = False

        from game.missiongenerator.motorpoolpopulator import MotorpoolPopulator

        # Groups are ephemeral. Settle the inventory after migration, before
        # the initial campaign fingerprint and map snapshot.
        MotorpoolPopulator(self.game)._rehome_motorpools()

    def _update_doctrine(self) -> None:
        doctrines = [
            MODERN_DOCTRINE,
            COLDWAR_DOCTRINE,
            WWII_DOCTRINE,
        ]
        for c in self.game.coalitions:
            if c.faction.doctrine.__dict__ in [d.__dict__ for d in doctrines]:
                continue
            found = False
            for d in doctrines:
                if c.faction.doctrine.max_patrol_altitude == d.max_patrol_altitude:
                    c.faction.doctrine = d
                    found = True
                    break
            if not found:
                c.faction.doctrine = MODERN_DOCTRINE

    def _update_packagewaypoints(self) -> None:
        for c in self.game.coalitions:
            for p in c.ato.packages:
                if p.waypoints and not hasattr(p.waypoints, "initial"):
                    p.waypoints = PackageWaypoints.create(p, c, False)
                if p.waypoints:
                    try_set_attr(p.waypoints, "standoff_range")

    def _update_package_attributes(self) -> None:
        for c in self.game.coalitions:
            flight_ids = {f.id for package in c.ato.packages for f in package.flights}
            for p in c.ato.packages:
                try_set_attr(p, "custom_name")
                try_set_attr(p, "frequency")
                p.prerequisite_flights = [
                    key for key in p.external_prerequisites() if key in flight_ids
                ]
                if isinstance(p.time_over_target, timedelta):  # type: ignore
                    p.time_over_target = (  # type: ignore
                        p.time_over_target + self.game.conditions.start_time
                    )

    def _update_control_points(self) -> None:
        is_sinai = self.game.theater.terrain.name == "SinaiMap"
        for cp in self.game.theater.controlpoints:
            cp.release_parking_slots()
            is_carrier = cp.is_carrier
            is_lha = cp.is_lha
            is_fob = cp.category == "fob"
            radio_configurable = is_carrier or is_lha or is_fob
            if radio_configurable:
                try_set_attr(cp, "frequency")
            if is_carrier or is_lha:
                try_set_attr(cp, "tacan")
                try_set_attr(cp, "tcn_name")
                try_set_attr(cp, "icls_channel")
                try_set_attr(cp, "icls_name")
                try_set_attr(cp, "link4")
            try_set_attr(cp, "convoy_spawns", {})
            try_set_attr(cp, "ground_spawns", [])
            try_set_attr(cp, "ground_spawns_roadbase", [])
            try_set_attr(cp, "helipads_quad", [])
            try_set_attr(cp, "helipads_invisible", [])
            try_set_attr(cp, "ground_spawns_large", [])
            try_set_attr(cp.preset_locations, "motorpools", [])
            if (
                cp.dcs_airport and is_sinai and cp.dcs_airport.id == 20
            ):  # fix for Hatzor
                beacons = cp.dcs_airport.beacons
                faulty_beacon = [x for x in beacons if x.id == "airfield20_0"]
                if faulty_beacon:
                    beacons.remove([x for x in beacons if x.id == "airfield20_0"][0])
            if isinstance(cp, Airfield) and issubclass(cp.airport.__class__, Airport):
                cp.airport = cp.airport.__class__(self.game.theater.terrain)  # type: ignore

    def _update_flight_plan(self, f: Flight) -> None:
        layout = f.flight_plan.layout
        try_set_attr(layout, "nav_to", [])
        try_set_attr(layout, "nav_from", [])
        try_set_attr(layout, "custom_waypoints", [])
        if f.flight_type == FlightType.CAS:
            try_set_attr(layout, "ingress", None)
        if isinstance(layout, FormationLayout):
            if not layout.join and f.package.waypoints:
                builder = WaypointBuilder(f, [])
                layout.join = builder.join(f.package.waypoints.join)

    def _update_f15ex_v3(self) -> None:
        """Drop unsupported tasks and replace incompatible pre-v3 aircraft loads."""
        from game.ato.loadouts import Loadout
        from game.data.weapons import Pylon
        from game.dcs.aircrafttype import AircraftType

        ids = {"F15EX", "F15EX_CFT", "F15IA"}
        for coalition in self.game.coalitions:
            if any(a.dcs_id == "F15EX" for a in coalition.faction.aircraft):
                coalition.faction.aircraft.add(
                    AircraftType.named("F-15EX Eagle II (CFTs)")
                )
            for squadron in coalition.air_wing.iter_squadrons():
                if squadron.aircraft.dcs_id not in ids:
                    continue
                aircraft = squadron.aircraft
                try_set_attr(squadron, "primary_task", FlightType.INTERCEPTION)
                if not aircraft.capable_of(squadron.primary_task):
                    squadron.primary_task = FlightType.INTERCEPTION
                previous_tasks = squadron.auto_assignable_mission_types
                squadron.set_auto_assignable_mission_types(previous_tasks)
                if previous_tasks and not squadron.auto_assignable_mission_types:
                    squadron.set_auto_assignable_mission_types({squadron.primary_task})

            for package in list(coalition.ato.packages):
                for flight in list(package.flights):
                    aircraft = flight.unit_type
                    if aircraft.dcs_id not in ids:
                        continue
                    if (
                        flight.flight_type != FlightType.FERRY
                        and not aircraft.capable_of(flight.flight_type)
                    ):
                        logging.info(
                            "Cancelled unsupported F-15EX v3 %s flight %s",
                            flight.flight_type,
                            flight.id,
                        )
                        package.remove_flight(flight)
                        if not package.flights:
                            coalition.ato.remove_package(package)
                        continue

                    flight.fuel = min(
                        getattr(flight, "fuel", aircraft.max_fuel), aircraft.max_fuel
                    )
                    for member in flight.roster.members:
                        if all(
                            number in aircraft.dcs_unit_type.pylons
                            and Pylon.for_aircraft(aircraft, number).can_equip(weapon)
                            for number, weapon in member.loadout.pylons.items()
                            if weapon is not None
                        ):
                            continue
                        member.loadout = Loadout.default_for(flight).clone()
                        member.use_custom_loadout = False
                        logging.info(
                            "Updated incompatible F-15EX v3 loadout: %s", flight.id
                        )

    def _update_flights(self) -> None:
        from pydcs_extensions import su35s

        to_remove = []
        for f in self.game.db.flights.objects.values():
            try_set_attr(f, "frequency")
            try_set_attr(f, "tacan")
            try_set_attr(f, "tcn_name")
            try_set_attr(f, "fuel", f.unit_type.max_fuel)
            try_set_attr(f, "plane_altitude_offset", 0)
            try_set_attr(f, "use_same_livery_for_all_members", True)
            if f.package in f.squadron.coalition.ato.packages:
                self._update_flight_plan(f)
            else:
                to_remove.append(f.id)
            for m in f.roster.members:
                try_set_attr(m, "livery", None)
                if f.unit_type.dcs_unit_type is su35s.Su_35S:
                    m.properties.pop("ApplyWheelChocks", None)
                    pod = m.loadout.pylons.get(5)
                    if pod is not None and su35s.obsolete_pod(5, pod.clsid):
                        m.loadout = m.loadout.clone()
                        del m.loadout.pylons[5]
                        m.loadout.pylon_settings.pop(5, None)
        for fid in to_remove:
            self.game.db.flights.remove(fid)

    def _release_untasked_flights(self) -> None:
        for cp in self.game.theater.controlpoints:
            for s in cp.squadrons:
                count = 0
                for f in s.flight_db.objects.values():
                    if f.squadron == s:
                        count += f.count
                s.return_all_pilots_and_aircraft()
                new_claim = min(count, s.untasked_aircraft)
                s.claim_inventory(new_claim)
                for i in range(new_claim):
                    s.claim_available_pilot()

    def _restate_the_morale_numbers(self) -> None:
        """Move a campaign in progress onto the re-weighed morale figures.

        Event sizes are settings and settings live in the save, so a campaign started
        before the re-weighing would keep the old ones. Only values still sitting on a
        previous default are moved; anything the player set himself is left alone.

        """
        settings = self.game.settings
        moved = []
        for event in morale.MORALE_EVENTS:
            olds = morale.PREVIOUS_DEFAULTS.get(event.key, ())
            held = getattr(settings, event.key, event.default)
            if held == event.default or held not in olds:
                continue  # already current, or he set it himself
            setattr(settings, event.key, event.default)
            moved.append(f"{event.key} {held} -> {event.default}")
        if moved:
            logging.info("Morale event sizes brought up to date: %s", "; ".join(moved))

    #: The three per-task tanker options this replaced.
    TANKER_OPTIONS = (
        "autoplan_tankers_for_strike",
        "autoplan_tankers_for_oca",
        "autoplan_tankers_for_dead",
    )

    def _collapse_the_tanker_options(self) -> None:
        """Replace the three per-task tanker options with the single one.

        The three never had any effect, but a player who turned them all off said what
        he wanted, so the replacement starts off for him.

        """
        settings = self.game.settings
        held = [getattr(settings, name, None) for name in self.TANKER_OPTIONS]
        for name in self.TANKER_OPTIONS:
            if hasattr(settings, name):
                delattr(settings, name)
        if held and all(value is False for value in held):
            settings.plan_refuelling_when_needed = False
            logging.info("Tanker auto-planning was off in all three tasks; kept off")

    def _clear_leave_requests_from_the_wounded(self) -> None:
        """Clear the leave request of a wounded pilot.

        Being wounded clears the request now and the turn's housekeeping will not let a
        wounded pilot ask, but saves made before both still carry the flag.

        """
        for coalition in (self.game.blue, self.game.red):
            for squadron in coalition.air_wing.iter_squadrons():
                for pilot in squadron.current_roster:
                    if pilot.wounded and pilot.wants_leave:
                        logging.info(
                            f"{pilot.name} of {squadron} was asking for leave while "
                            "wounded; request dropped"
                        )
                        pilot.wants_leave = False
                        pilot.leave_turns_requested = 0

    def _reconcile_available_pilots(self) -> None:
        """Make the pool of available pilots agree with the roster and the ATO.

        The pool is a stored list rebuilt from the roster only between turns, so
        anything that moved a pilot during one could leave it holding too many or too
        few.

        """
        for coalition in (self.game.blue, self.game.red):
            assigned = {
                id(pilot)
                for package in coalition.ato.packages
                for flight in package.flights
                for pilot in flight.roster.iter_pilots()
                if pilot is not None
            }
            for squadron in coalition.air_wing.iter_squadrons():
                should_be = [
                    pilot
                    for pilot in squadron.active_pilots
                    if id(pilot) not in assigned
                    and not (squadron.morale_in_play and pilot.refuses_to_fly)
                ]
                wanted = {id(pilot) for pilot in should_be}
                seen: set[int] = set()
                # Keep whoever was already listed in the order they were listed in,
                # then append the ones that went missing.
                pool = []
                for pilot in squadron.available_pilots:
                    if id(pilot) in wanted and id(pilot) not in seen:
                        seen.add(id(pilot))
                        pool.append(pilot)
                missing = [p for p in should_be if id(p) not in seen]
                pool.extend(missing)
                if len(pool) != len(squadron.available_pilots) or missing:
                    dropped = len(squadron.available_pilots) - (
                        len(pool) - len(missing)
                    )
                    if dropped:
                        logging.info(
                            f"{squadron}: {dropped} pilot(s) were available and unable "
                            "to fly at the same time; corrected"
                        )
                    if missing:
                        logging.info(
                            f"{squadron}: {len(missing)} fit pilot(s) had gone missing "
                            f"from the pool ({', '.join(p.name for p in missing)}); "
                            "returned"
                        )
                    squadron.available_pilots = pool

    def _remove_captured_aircraft(self) -> None:
        """Remove legacy inventory left behind after a recorded base capture."""
        from game.aircraftmaintenance import remove_damaged, repairs

        for coalition in self.game.coalitions:
            for squadron in coalition.air_wing.iter_squadrons():
                base = squadron.location
                if (
                    getattr(base, "last_capture_turn", None) is None
                    or base.captured.is_neutral
                    or base.is_friendly(coalition.player)
                    or squadron.owned_aircraft <= 0
                ):
                    continue
                # Do not discard inventory backing a saved active mission.
                if any(
                    flight.squadron is squadron
                    for package in coalition.ato.packages
                    for flight in package.flights
                ):
                    logging.warning(
                        "Retaining aircraft at captured base %s: %s has saved flights",
                        base.name,
                        squadron,
                    )
                    continue
                count = squadron.owned_aircraft
                if squadron.pending_deliveries:
                    squadron.refund_orders()
                if repairs(squadron):
                    remove_damaged(self.game, squadron, refund=False)
                squadron.owned_aircraft = 0
                squadron.untasked_aircraft = 0
                # The capture already paid the new owner. Do not pay it again.
                logging.info(
                    "Removed %s captured aircraft retained by %s at %s",
                    count,
                    squadron,
                    base.name,
                )

    def _cancel_relocations_off_damaged_runways(self) -> None:
        """A squadron with aircraft could be ordered off a damaged runway. Its ferry
        flights were left out of the mission and it arrived at the end of the turn
        all the same, so an order like that still in a save is cancelled."""
        for coalition in (self.game.blue, self.game.red):
            for squadron in coalition.air_wing.iter_squadrons():
                aircraft_remaining = squadron.owned_aircraft + min(
                    0, squadron.pending_deliveries
                )
                if (
                    squadron.destination is None
                    or aircraft_remaining <= 0
                    or squadron.location.runway_is_operational()
                ):
                    continue
                squadron.cancel_ferry_flights()
                squadron.destination = None
                logging.info(
                    f"Cancelled the relocation of {squadron}: the runway at "
                    f"{squadron.location} is damaged"
                )

    def _update_squadrons(self) -> None:
        country_dict = {
            "Netherlands": "The Netherlands",
            "CHN": "China",
        }
        # Squadrons
        for cp in self.game.theater.controlpoints:
            for s in cp.squadrons:
                preferred_task = max(
                    s.aircraft.task_priorities,
                    key=lambda x: s.aircraft.task_priorities[x],
                )
                try_set_attr(s, "primary_task", preferred_task)
                try_set_attr(s, "max_size", 12)
                try_set_attr(s, "radio_presets", {})
                try_set_attr(s, "livery_set", [])
                try_set_attr(s, "_livery_pool", [])
                if isinstance(s.country, str):
                    c = country_dict.get(s.country, s.country)
                    s.country = countries_by_name[c]()

                # Parking overflow is resolved through sales or relocation. Loading
                # must not remove owned airframes while keeping their flights and
                # workshop jobs. Only negative inventory is invalid save data.
                s.owned_aircraft = max(0, s.owned_aircraft)

                if self.is_liberation:
                    s.set_auto_assignable_mission_types(s.auto_assignable_mission_types)
        # SquadronDefs
        for coa in self.game.coalitions:
            for ac, sdefs in coa.air_wing.squadron_defs.items():
                for sdef in sdefs:
                    try_set_attr(sdef, "radio_presets", {})

    def _update_transfers(self) -> None:
        # Transfers are owned by the coalition whose collections hold them.
        # Old or corrupted saves can hold the same transfer in both
        # coalitions, or carry an owner that conflicts with its container;
        # repair both instead of failing to load.
        claimed: set[int] = set()
        for coalition in self.game.coalitions:
            self._strip_transfers_held_by_other_coalitions(coalition, claimed)
            self._repair_transfer_owners(coalition)
            for transfer in self._reachable_transfers(coalition):
                claimed.add(id(transfer))

    @staticmethod
    def _reachable_transfers(coalition: Any) -> list[Any]:
        """Every transfer reachable from the coalition, deduplicated by identity.

        The same object can be referenced by the pending list and by a
        transport that is carrying it this turn.
        """
        transfers = coalition.transfers
        aliased = chain.from_iterable(c.transfers for c in transfers.convoys)
        shipped = chain.from_iterable(c.transfers for c in transfers.cargo_ships)
        seen: set[int] = set()
        reachable: list[Any] = []
        for transfer in chain(transfers.pending_transfers, aliased, shipped):
            if id(transfer) not in seen:
                seen.add(id(transfer))
                reachable.append(transfer)
        return reachable

    def _strip_transfers_held_by_other_coalitions(
        self, coalition: Any, claimed: set[int]
    ) -> None:
        """Remove references to transfers already owned by an earlier coalition.

        The first coalition that holds a transfer keeps it; every reference in
        this coalition's pending list and transport collections is dropped so
        the transfer cannot be processed (or duplicated) by both sides.
        """
        transfers = coalition.transfers
        stripped: list[Any] = []

        duplicates = [t for t in transfers.pending_transfers if id(t) in claimed]
        for transfer in duplicates:
            logging.info(
                f"Transfer {transfer} is also held by another coalition; "
                f"removing the duplicate from the {coalition.player} "
                "coalition's pending transfers."
            )
        stripped.extend(duplicates)
        transfers.pending_transfers = [
            t for t in transfers.pending_transfers if id(t) not in claimed
        ]

        for transport in chain(transfers.convoys, transfers.cargo_ships):
            riders = [t for t in transport.transfers if id(t) in claimed]
            if not riders:
                continue
            for transfer in riders:
                logging.info(
                    f"Transfer {transfer} is also held by another coalition; "
                    f"removing it from {transport.description()}."
                )
            stripped.extend(riders)
            transport.transfers = [
                t for t in transport.transfers if id(t) not in claimed
            ]

        # A stripped transfer must not keep pointing at a transport it is no
        # longer riding. Only convoys and cargo ships track their riders in a
        # transfers list, so a pointer at one of this coalition's transports is
        # stale once the transfer is stripped. Any other transport pointer is
        # left alone: an Airlift (the kept copy of a duplicated transfer may be
        # mid-airlift) has no transfers list to inspect, and another
        # coalition's transport may still validly carry the kept copy.
        own_transports = list(chain(transfers.convoys, transfers.cargo_ships))
        for transfer in stripped:
            transport = transfer.transport
            if transport is None:
                continue
            if not any(transport is t for t in own_transports):
                continue
            carrier = self._transport_still_carrying(transfer)
            if carrier is None:
                logging.info(
                    f"Transfer {transfer} no longer has a transport after "
                    "removing its duplicate; the owning coalition will replan it."
                )
                transfer.transport = None
            elif carrier is not transport:
                logging.info(
                    f"Transfer {transfer} is still carried by "
                    f"{carrier.description()}; restoring its transport."
                )
                transfer.transport = carrier

    def _transport_still_carrying(self, transfer: Any) -> Any:
        """The convoy or cargo ship of any coalition still carrying transfer."""
        for coalition in self.game.coalitions:
            for transport in chain(
                coalition.transfers.convoys, coalition.transfers.cargo_ships
            ):
                if any(t is transfer for t in transport.transfers):
                    return transport
        return None

    @staticmethod
    def _repair_transfer_owners(coalition: Any) -> None:
        """Backfill missing or legacy owners and repair conflicting ones.

        The coalition that holds the transfer wins: a transfer whose persisted
        owner disagrees with the collections holding it is reassigned to this
        coalition so loading proceeds instead of failing.
        """
        for transfer in Migrator._reachable_transfers(coalition):
            owner = getattr(transfer, "player", None)
            if owner is None or isinstance(owner, bool):
                transfer.player = coalition.player
            elif owner != coalition.player:
                logging.info(
                    f"Transfer {transfer} has owner {owner} but is held by the "
                    f"{coalition.player} coalition; repairing its owner."
                )
                transfer.player = coalition.player

    @typing.no_type_check
    def _update_factions(self) -> None:
        for c in self.game.coalitions:
            if isinstance(c.faction.country, str):
                c.faction.country = countries_by_name[c.faction.country]()
            if getattr(c.faction, "aircraft", None) and isinstance(
                c.faction.aircraft, list
            ):
                c.faction.aircraft = set(c.faction.aircraft)
            elif getattr(c.faction, "aircrafts", None) and isinstance(
                c.faction.aircrafts, list
            ):
                c.faction.aircraft = set(c.faction.aircrafts)
            if isinstance(c.faction.awacs, list):
                c.faction.awacs = set(c.faction.awacs)
            if isinstance(c.faction.tankers, list):
                c.faction.tankers = set(c.faction.tankers)
            if isinstance(c.faction.frontline_units, list):
                c.faction.frontline_units = set(c.faction.frontline_units)
            if isinstance(c.faction.artillery_units, list):
                c.faction.artillery_units = set(c.faction.artillery_units)
            if isinstance(c.faction.infantry_units, list):
                c.faction.infantry_units = set(c.faction.infantry_units)
            if isinstance(c.faction.logistics_units, list):
                c.faction.logistics_units = set(c.faction.logistics_units)
            if isinstance(c.faction.air_defense_units, list):
                c.faction.air_defense_units = set(c.faction.air_defense_units)
            if isinstance(c.faction.missiles, list):
                c.faction.missiles = set(c.faction.missiles)
            if isinstance(c.faction.naval_units, list):
                c.faction.naval_units = set(c.faction.naval_units)
            if isinstance(c.faction.building_set, list):
                c.faction.building_set = set(c.faction.building_set)

    def _update_weather(self) -> None:
        a = self.game.conditions.weather.atmospheric
        try_set_attr(a, "turbulence_per_10cm", 0.1)
        sc = self.game.theater.seasonal_conditions
        if not hasattr(
            self.game.theater.seasonal_conditions, "high_avg_yearly_turbulence_per_10cm"
        ):
            self.game.theater.seasonal_conditions = SeasonalConditions(
                summer_avg_pressure=sc.summer_avg_pressure,
                winter_avg_pressure=sc.winter_avg_pressure,
                summer_avg_temperature=sc.summer_avg_temperature,
                winter_avg_temperature=sc.winter_avg_temperature,
                temperature_day_night_difference=sc.temperature_day_night_difference,
                high_avg_yearly_turbulence_per_10cm=1.2,
                low_avg_yearly_turbulence_per_10cm=0.1,
                solar_noon_turbulence_per_10cm=0.8,
                midnight_turbulence_per_10cm=0.4,
                weather_type_chances=sc.weather_type_chances,
            )

    def _update_tgos(self) -> None:
        for go in self.game.theater.ground_objects:
            try_set_attr(go, "task", None)
            # A tri-state now: None means the campaign settings decide. Every
            # old value was the default or the four preset SAMs the settings now
            # cover, so the whole map follows them.
            go.hide_on_mfd = None
            try_set_attr(go, "mfd_seen_at", None)
            # Movable-ship state added after some saves were written; pickle
            # bypasses __init__, so back-fill it or finish_turn's movement pass
            # raises AttributeError on pre-feature saves.
            if isinstance(go, ShipGroundObject):
                try_set_attr(go, "target_position", None)

    def _rebuild_iads_topology(self) -> None:
        """Discard saved links after current objectives and groups are restored."""
        self.game.theater.iads_network.initialize_network(
            iter(self.game.theater.ground_objects)
        )

    def _relabel_formation_waypoints(self) -> None:
        """Rename join and split on flights that are their whole package.

        Such a flight has nobody to meet, so those waypoints read as nav points now.
        Flight plans are saved with the game, so existing ones keep the old names until
        they are rebuilt.

        """
        for coalition in (self.game.blue, self.game.red):
            for package in coalition.ato.packages:
                package.label_formation_waypoints()

    def _ensure_motorpool_tgos(self) -> None:
        from game.data.groups import GroupTask
        from game.naming import namegen
        from game.theater.controlpoint import warn_if_motorpool_inside_capture_zone
        from game.theater.theatergroundobject import MotorpoolGroundObject

        if not self.game.settings.motorpool_enabled:
            return
        control_points = self.game.theater.controlpoints
        from game.missiongenerator.motorpoolpopulator import motorpool_identity

        authored = {
            motorpool_identity(location.original_name, location)
            for cp in control_points
            for location in getattr(cp.preset_locations, "motorpools", [])
        }
        existing: dict[tuple[str, float, float, float], MotorpoolGroundObject] = {}
        identity: tuple[str, float, float, float]
        for cp in control_points:
            for tgo in cp.ground_objects:
                if not isinstance(tgo, MotorpoolGroundObject):
                    continue
                identity = (
                    tgo.original_name,
                    tgo.position.x,
                    tgo.position.y,
                    tgo.heading.degrees,
                )
                if identity in authored:
                    existing.setdefault(identity, tgo)

        # Remove stale and duplicate persisted references before ensuring every
        # current authored marker has exactly one surviving TGO.
        seen: set[MotorpoolGroundObject] = set()
        for cp in control_points:
            retained: list[TheaterGroundObject] = []
            for tgo in cp.connected_objectives:
                if not isinstance(tgo, MotorpoolGroundObject):
                    retained.append(tgo)
                    continue
                identity = (
                    tgo.original_name,
                    tgo.position.x,
                    tgo.position.y,
                    tgo.heading.degrees,
                )
                if existing.get(identity) is tgo and tgo not in seen:
                    retained.append(tgo)
                    seen.add(tgo)
            cp.connected_objectives[:] = retained

        for cp in control_points:
            for location in getattr(cp.preset_locations, "motorpools", []):
                identity = motorpool_identity(location.original_name, location)
                if identity in existing:
                    continue
                name = namegen.random_objective_name()
                warn_if_motorpool_inside_capture_zone(name, location, cp)
                tgo = MotorpoolGroundObject(
                    # Codename like every other TGO; the "motorpool" category
                    # label already says what it is.
                    name,
                    location,
                    cp,
                    GroupTask.MOTORPOOL,
                )
                cp.connected_objectives.append(tgo)
                existing[identity] = tgo

    def _register_new_tgos(self) -> None:
        """Put every objective into the lookup the map and the API read.

        db.tgos is filled once, at turn 0, so an objective added to a campaign already
        under way was never in it and could not be opened from the map.

        """
        for cp in self.game.theater.controlpoints:
            for tgo in cp.connected_objectives:
                if tgo.id not in self.game.db.tgos.objects:
                    self.game.db.tgos.add(tgo.id, tgo)

    def _reload_terrain(self) -> None:
        t = self.game.theater.terrain
        if issubclass(t.__class__, Terrain):
            self.game.theater.terrain = type(t)()  # type: ignore

    def _update_theater(self) -> None:
        if not hasattr(self.game.theater, "rebel_zones"):
            self.game.theater.rebel_zones = []

    def _update_campaign_name(self) -> None:
        if not hasattr(self.game, "campaign_name"):
            self.game.campaign_name = None
