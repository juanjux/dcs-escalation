from __future__ import annotations

import logging
import random
from datetime import datetime
from functools import cached_property
from typing import Any, Optional, TYPE_CHECKING

from dcs import Mission, Point
from dcs.action import DoScript
from dcs.flyingunit import FlyingUnit
from dcs.planes import C_130J_30
from dcs.task import OptReactOnThreat
from dcs.translation import String
from dcs.triggers import TriggerStart
from dcs.unit import Skill
from dcs.unitgroup import FlyingGroup

from game.ato import Flight, FlightType
from game.ato.savedpoints import points_of, drawings_of
from game.ato.flightplans.uizonedisplay import UiZoneDisplay
from game.ato.flightplans.shiprecoverytanker import RecoveryTankerFlightPlan
from game.callsigns import callsign_for_support_unit
from game.data.weapons import Pylon, Weapon, WeaponType
from game.data.gunammunition import (
    GAU8_AIRCRAFT,
    GAU8_AMMUNITION,
    GAU8_DEFAULT_AMMUNITION,
)
from game.dcs.aircraftproperties import PropertyDateGate, night_vision_overrides
from game.lasercodes.lasercode import LaserCode
from game.missiongenerator.logisticsgenerator import LogisticsGenerator
from game.missiongenerator.missiondata import MissionData, AwacsInfo, TankerInfo
from game.radio.radios import RadioFrequency, RadioRegistry
from game.radio.tacan import (
    TacanBand,
    TacanRegistry,
    TacanUsage,
    OutOfTacanChannelsError,
)
from game.runways import RunwayData
from game.settings import NightMissions
from game.missiongenerator.missiondata import EscortInfo
from game.squadrons import Pilot
from game.squadrons.pilotnameformat import format_pilot_name
from game.theater.daytimecalculator import includes_darkness
from pydcs_extensions import f16_pobit
from .aircraftbehavior import AircraftBehavior
from .aircraftpainter import AircraftPainter
from .bingoestimator import BingoEstimator
from .flightdata import FlightData
from .waypoints import WaypointGenerator
from ...ato.flightmember import FlightMember
from ...ato.flightplans.aewc import AewcFlightPlan
from ...ato.flightplans.packagerefueling import PackageRefuelingFlightPlan
from ...ato.flightplans.theaterrefueling import TheaterRefuelingFlightPlan
from ...radio.datalink import (
    DataLinkRegistry,
    DataLinkKey,
    DataLinkIdentifier,
    VOICE_CALLSIGN_LABEL,
    VOICE_CALLSIGN_NUMBER,
    OWNSHIP_CALLSIGN,
)
from ...theater import Fob

if TYPE_CHECKING:
    from game import Game


# pydcs names the units of a flight group "<group name> Pilot #1", "... #2" and
# so on. Everything before this separator is what keeps the name unique.
PILOT_NAME_SEPARATOR = " Pilot #"


class FlightGroupConfigurator:
    def __init__(
        self,
        flight: Flight,
        group: FlyingGroup[Any],
        game: Game,
        mission: Mission,
        time: datetime,
        radio_registry: RadioRegistry,
        tacan_registry: TacanRegistry,
        datalink_registry: DataLinkRegistry,
        mission_data: MissionData,
        dynamic_runways: dict[str, RunwayData],
        use_client: bool,
    ) -> None:
        self.flight = flight
        self.group = group
        self.game = game
        self.mission = mission
        self.time = time
        self.radio_registry = radio_registry
        self.tacan_registry = tacan_registry
        self.datalink_registry = datalink_registry
        self.mission_data = mission_data
        self.dynamic_runways = dynamic_runways
        self.use_client = use_client

    def configure(self) -> FlightData:
        if self.flight.flight_type.is_afac and self.flight.client_count:
            raise ValueError(
                "AFAC missions currently support AI pilots only. Replace player pilots before generating the mission."
            )
        flight_channel = self.setup_radios()
        AircraftBehavior(self.flight.flight_type, self.mission_data).apply_to(
            self.flight, self.group
        )
        AircraftPainter(self.flight, self.group).apply_livery()
        self.setup_props()
        self.setup_payloads()
        self.setup_fuel()

        laser_codes: list[Optional[int]] = []
        for unit, member in zip(self.group.units, self.flight.iter_members()):
            self.configure_flight_member(unit, member, laser_codes)

        self.name_pilots()

        divert = None
        if self.flight.divert is not None:
            divert = self.flight.divert.active_runway(
                self.game.theater, self.game.conditions, self.dynamic_runways
            )

        if self.flight.flight_type in [
            FlightType.TRANSPORT,
            FlightType.AIR_ASSAULT,
        ] and self.game.settings.plugin_option("ctld"):
            transfer = None
            if self.flight.flight_type == FlightType.TRANSPORT:
                coalition = self.game.coalition_for(player=self.flight.blue)
                transfer = coalition.transfers.transfer_for_flight(self.flight)
            self.mission_data.logistics.append(
                LogisticsGenerator(
                    self.flight, self.group, self.mission, self.game.settings, transfer
                ).generate_logistics()
            )

        mission_start_time, waypoints = WaypointGenerator(
            self.flight,
            self.group,
            self.mission,
            self.time,
            self.game.settings,
            self.mission_data,
        ).create_waypoints()

        # Special handling for landing waypoints when:
        # 1. It's an AI-only flight
        # 2. Aircraft are not helicopters/VTOL
        # 3. Landing waypoint does not point to an airfield
        if (
            self.flight.client_count < 1
            and not self.flight.unit_type.helicopter
            and not self.flight.unit_type.lha_capable
            and isinstance(self.flight.squadron.location, Fob)
        ):
            # Need to set uncontrolled to false, otherwise the AI will skip the mission and just land
            self.group.uncontrolled = False

        divert_position: Point | None = None
        if self.flight.divert is not None:
            divert_position = self.flight.divert.position
        bingo_estimator = BingoEstimator(
            self.flight.unit_type.fuel_consumption,
            self.flight.arrival.position,
            divert_position,
            self.flight.flight_plan.waypoints,
        )

        from game.ato.aircraftnotes import notes_for_flight

        flight_plan = self.flight.flight_plan
        flight_data = FlightData(
            package=self.flight.package,
            aircraft_type=self.flight.unit_type,
            squadron=self.flight.squadron,
            flight_type=self.flight.flight_type,
            units=self.group.units,
            size=len(self.group.units),
            friendly=self.flight.departure.captured,
            departure_delay=mission_start_time,
            departure=self.flight.departure.active_runway(
                self.game.theater, self.game.conditions, self.dynamic_runways
            ),
            arrival=self.flight.arrival.active_runway(
                self.game.theater, self.game.conditions, self.dynamic_runways
            ),
            divert=divert,
            waypoints=waypoints,
            intra_flight_channel=flight_channel,
            bingo_fuel=bingo_estimator.estimate_bingo(),
            joker_fuel=bingo_estimator.estimate_joker(),
            custom_name=self.flight.custom_name,
            laser_codes=laser_codes,
            start_type=self.flight.start_type,
            saved_points=list(points_of(self.flight)),
            saved_drawings=list(drawings_of(self.flight)),
            aircraft_notes=notes_for_flight(self.flight),
            group_name=str(self.group.name),
            probe_adapter=self.flight.probe_adapter,
            patrol_speed=(
                flight_plan.patrol_speed if flight_plan.is_patrol(flight_plan) else None
            ),
            work_zone=(
                flight_plan.ui_zone()
                if isinstance(flight_plan, UiZoneDisplay)
                else None
            ),
        )

        self.register_escort_leash()

        return flight_data

    def register_escort_leash(self) -> None:
        if self.flight.flight_type not in [
            FlightType.ESCORT,
            FlightType.SEAD_ESCORT,
        ]:
            return

        if self.flight.package.primary_flight is None:
            return

        escort_group_id = self.flight.group_id
        escorted_group_id = self.flight.package.primary_flight.group_id
        if escort_group_id <= 0 or escorted_group_id <= 0:
            return

        engagement_range = (
            self.flight.coalition.doctrine.sead_escort_engagement_range
            if self.flight.flight_type == FlightType.SEAD_ESCORT
            else self.flight.coalition.doctrine.escort_engagement_range
        ).meters

        if self.flight.is_helo:
            engagement_range *= 0.25

        self.mission_data.escorts.append(
            EscortInfo(
                escort_group_id=escort_group_id,
                escorted_group_id=escorted_group_id,
                engagement_range_meters=int(engagement_range),
                release_flag=f"split-{id(self.flight.package)}",
            )
        )

    def configure_flight_member(
        self, unit: FlyingUnit, member: FlightMember, laser_codes: list[Optional[int]]
    ) -> None:
        self.set_skill(unit, member)

        if (code := member.tgp_laser_code) is not None:
            laser_codes.append(code.code)
        else:
            laser_codes.append(None)

    def setup_radios(self) -> RadioFrequency:
        freq = self.flight.frequency
        if freq is None and (freq := self.flight.package.frequency) is None:
            freq = self.radio_registry.alloc_uhf()
            self.flight.package.frequency = freq
        if freq not in self.radio_registry.allocated_channels:
            self.radio_registry.reserve(freq)

        if self.flight.flight_type in {
            FlightType.AEWC,
            FlightType.REFUELING,
            FlightType.RECOVERY,
        }:
            self.register_air_support(freq)
        elif self.flight.client_count and self.flight.squadron.radio_presets:
            freq = self.flight.squadron.radio_presets["intra_flight"][0]
        elif self.flight.frequency is None and self.flight.client_count:
            freq = self.flight.unit_type.alloc_flight_radio(self.radio_registry)

        self.group.set_frequency(freq.mhz)
        return freq

    def register_air_support(self, channel: RadioFrequency) -> None:
        callsign = callsign_for_support_unit(self.group)
        if isinstance(self.flight.flight_plan, AewcFlightPlan):
            self.mission_data.awacs.append(
                AwacsInfo(
                    group_name=str(self.group.name),
                    callsign=callsign,
                    freq=channel,
                    depature_location=self.flight.departure.name,
                    start_time=self.flight.flight_plan.patrol_start_time,
                    end_time=self.flight.flight_plan.patrol_end_time,
                    blue=self.flight.departure.captured,
                    unit=self.group.units[0],
                )
            )
        elif (
            isinstance(self.flight.flight_plan, TheaterRefuelingFlightPlan)
            or isinstance(self.flight.flight_plan, PackageRefuelingFlightPlan)
            or isinstance(self.flight.flight_plan, RecoveryTankerFlightPlan)
        ):
            tacan = self.flight.tacan
            if tacan is None and self.flight.squadron.aircraft.dcs_unit_type.tacan:
                try:
                    tacan = self.tacan_registry.alloc_for_band(
                        TacanBand.Y, TacanUsage.AirToAir
                    )
                except OutOfTacanChannelsError:
                    tacan = random.choice(list(self.tacan_registry.allocated_channels))
            else:
                tacan = self.flight.tacan
            self.mission_data.tankers.append(
                TankerInfo(
                    group_name=str(self.group.name),
                    callsign=callsign,
                    variant=self.flight.unit_type.display_name,
                    aircraft_type=self.flight.unit_type,
                    freq=channel,
                    tacan=tacan,
                    start_time=self.flight.flight_plan.patrol_start_time,
                    end_time=self.flight.flight_plan.patrol_end_time,
                    blue=self.flight.departure.captured,
                )
            )

    def set_skill(self, unit: FlyingUnit, member: FlightMember) -> None:
        if not member.is_player:
            unit.skill = self.skill_level_for(unit, member.pilot)
            return

        if self.use_client or "Pilot #1" not in unit.name:
            unit.set_client()
        else:
            unit.set_player()

    def skill_level_for(self, unit: FlyingUnit, pilot: Optional[Pilot]) -> Skill:
        squadron = self.flight.squadron
        if pilot is None:
            logging.error(f"Cannot determine skill level: {unit.name} has not pilot")
            return squadron.base_skill
        # The skill he flies at, which morale and the company he is in move; his rank
        # is a separate thing and does not change with how his week has gone.
        return squadron.mission_skill(pilot, self.flight)

    def name_pilots(self) -> None:
        """Put the rank and name of the pilot where the label reads "Pilot #2".

        Only the tail is replaced. The rest of the unit name carries the group
        counter that makes it unique, and UnitMap.add_aircraft raises on a
        duplicate, so keeping that prefix is what stops two pilots of the same
        name from killing mission generation outright.

        Has to run after every member is configured: set_skill decides player
        versus client by looking for "Pilot #1" in the name, and would quietly
        hand the player a client slot if the string were gone by then.
        """
        settings = self.game.settings
        if not settings.live_pilots_enabled:
            return
        squadron = self.flight.squadron
        used: set[str] = set()
        for index, (unit, member) in enumerate(
            zip(self.group.units, self.flight.iter_members()), start=1
        ):
            pilot = member.pilot
            if pilot is None:
                continue
            # Rank and name both come with Live Pilots; neither is a switch of its
            # own. Naming the men is most of what the feature is for.
            parts: list[str] = []
            rank = squadron.pilot_rank(pilot)
            if rank is not None:
                parts.append(rank.abbreviation)
            parts.append(format_pilot_name(pilot.name, settings))
            head, separator, _ = str(unit.name).rpartition(PILOT_NAME_SEPARATOR)
            if not separator:
                continue
            name = f"{head} {' '.join(parts)}"
            candidate = name
            suffix = index
            while name in used:
                name = f"{candidate} #{suffix}"
                suffix += 1
            used.add(name)
            unit.name = name

    def setup_props(self) -> None:
        unit: FlyingUnit
        member: FlightMember
        is_pobit = (
            getattr(self.flight.unit_type, "variant_id", None) == f16_pobit.VARIANT
        )
        for unit, member in zip(self.group.units, self.flight.iter_members()):
            props = dict(member.properties)
            if is_pobit and props.get("HelmetMountedDevice") == -1:
                # Auto uses the installed profile and the usual night-flight policy.
                del props["HelmetMountedDevice"]
            if (
                self.flight.unit_type.dcs_id == "A-10C_2"
                and member.pilot is not None
                and member.pilot.female
            ):
                props.setdefault("PilotGender", 1)
            self.setup_night_vision(props, member)
            if (code := member.weapon_laser_code) is not None:
                for laser_code_config in self.flight.unit_type.laser_code_configs:
                    props.update(laser_code_config.property_dict_for_code(code.code))
            if unit.unit_type.datalink_networkable() and self.no_datalink_set(props):
                self.set_datalink(props, unit.callsign_as_str())
            if self.game.settings.restrict_props_by_date:
                self.degrade_props_for_date(props)
            if is_pobit and "HelmetMountedDevice" in props:
                # PoBIT treats a native 1 as Auto unless HelmetFront is explicit.
                helmet = props["HelmetMountedDevice"]
                props["F16V_HelmetFront"] = helmet
                if helmet in (3, 4):
                    props["HelmetMountedDevice"] = 1 if helmet == 3 else 2
            for prop_id, value in props.items():
                unit.set_property(prop_id, value)

    def setup_night_vision(
        self, props: dict[str, bool | float | int | str], member: FlightMember
    ) -> None:
        """Equip player slots for flights that encounter darkness."""
        if not member.is_player:
            return
        policy = self.game.settings.night_day_missions
        if policy is NightMissions.OnlyDay:
            return

        unit_type = self.flight.unit_type
        gate = (
            unit_type.property_date_gate
            if self.game.settings.restrict_props_by_date
            else PropertyDateGate()
        )
        nvg = dict(
            night_vision_overrides(
                unit_type.dcs_unit_type.properties, props, gate, self.game.date
            )
        )
        if nvg and (policy is NightMissions.OnlyNight or self.encounters_darkness):
            props.update(nvg)

    @cached_property
    def encounters_darkness(self) -> bool:
        plan = self.flight.flight_plan
        start = max(self.time, plan.startup_time())
        end = max(start, plan.landing_time)
        theater = self.game.theater
        return includes_darkness(
            theater.reference_position, theater.timezone, start, end
        )

    def degrade_props_for_date(
        self, props: dict[str, bool | float | int | str]
    ) -> None:
        """Clamp date-gated aircraft properties (e.g. JHMCS) to a period-correct value.

        Mirrors weapon date-gating. We resolve each gated property against the unit
        type's default and force-set the fallback when needed, because an unset helmet
        device still defaults to JHMCS in the .miz — so only inspecting ``props`` would
        miss the (common) defaulted case.
        """
        date = self.game.date
        unit_type = self.flight.unit_type
        gate = unit_type.property_date_gate
        for prop in gate.gated_props(unit_type.dcs_unit_type.properties):
            if prop.values is None or prop.default is None:
                continue
            current = props.get(prop.identifier, prop.default)
            clamped = gate.period_correct_value(prop, current, date)
            if clamped is not None and clamped != current:
                props[prop.identifier] = clamped

    @staticmethod
    def no_datalink_set(props: dict[str, bool | float | int | str]) -> bool:
        for type in DataLinkKey:
            if type.value in props:
                return False
        return True

    def set_datalink(
        self, props: dict[str, bool | float | int | str], callsign: str
    ) -> None:
        vcl = callsign[:-2][0] + callsign[:-2][-1]
        vcn = callsign[-2:]
        identifier = self.datalink_registry.alloc_for_aircraft(self.flight.unit_type)
        self.set_datalink_props(props, vcl.upper(), vcn, identifier)

    @staticmethod
    def set_datalink_props(
        props: dict[str, bool | float | int | str],
        label: str,
        number: str,
        identifier: DataLinkIdentifier,
    ) -> None:
        if identifier.type in [DataLinkKey.LINK16, DataLinkKey.SADL]:
            if not props.get(VOICE_CALLSIGN_LABEL):
                props[VOICE_CALLSIGN_LABEL] = label
            if not props.get(VOICE_CALLSIGN_NUMBER):
                props[VOICE_CALLSIGN_NUMBER] = number
        elif identifier.type in [DataLinkKey.IDM]:
            if not props.get(OWNSHIP_CALLSIGN):
                props[OWNSHIP_CALLSIGN] = f"G-{identifier.id}"
        props[identifier.type.value] = identifier.id

    def setup_payloads(self) -> None:
        for unit, member in zip(self.group.units, self.flight.iter_members()):
            self.setup_payload(unit, member)

    def setup_payload(self, unit: FlyingUnit, member: FlightMember) -> None:
        unit.pylons.clear()

        loadout = member.loadout
        if self.game.settings.restrict_weapons_by_date:
            loadout = loadout.degrade_for_date(
                self.flight.unit_type,
                self.game.date,
                self.flight.squadron.coalition.faction,
            )
        # Upstream matched seeker heads only under the date rule; the two are unrelated.
        if (
            not member.is_player
            or self.game.settings.apply_target_overrides_to_loadouts
        ):
            loadout = loadout.clone()
            loadout.apply_target_overrides(self.flight.package.target)

        if unit.type in GAU8_AIRCRAFT:
            ammo_type = (
                loadout.ammo_type
                if loadout.ammo_type in GAU8_AMMUNITION
                else GAU8_DEFAULT_AMMUNITION
            )
            # pydcs infers None for this field, but serializes integer DCS indices.
            unit.ammo_type = ammo_type  # type: ignore[assignment]

        for pylon_number, weapon in loadout.pylons.items():
            if weapon is None:
                continue
            pylon = Pylon.for_aircraft(self.flight.unit_type, pylon_number)
            settings = self._merge_laser_code(
                loadout.pylon_settings.get(pylon_number),
                weapon,
                member.weapon_laser_code,
            )
            pylon.equip(unit, weapon, settings)

        if (
            unit.unit_type is C_130J_30
            and self.flight.flight_type is FlightType.STRIKE
            and unit.pylons.get(3, {}).get("CLSID") == "{GBU-43}"
        ):
            unit.set_property("allow_moab", True)
            unit.set_property("ramp_down", False)

    @staticmethod
    def _merge_laser_code(
        base: Optional[dict[str, Any]],
        weapon: Weapon,
        laser_code: Optional[LaserCode],
    ) -> Optional[dict[str, Any]]:
        """Settings to write for this pylon, laser code included.

        DCS reads a weapon's settings table as the whole truth: a key that is absent
        is not fitted, and a bomb's fuze lives in that table. Start from the weapon's
        own defaults, which is what DCS applies when no table is written at all.
        """
        if laser_code is None or not weapon.accepts_laser_code():
            return base
        settings = weapon.create_settings()
        defaults = settings.to_dict() if settings is not None else {}
        merged = {**defaults, **(base or {})}
        merged["laser_code"] = laser_code.code
        return merged

    def setup_fuel(self) -> None:
        fuel = self.flight.state.estimate_fuel()
        if fuel < 0:
            logging.warning(
                f"Flight {self.flight} is estimated to have no fuel at mission start. "
                "This estimate does not account for external fuel tanks. Setting "
                "starting fuel to 100kg."
            )
            fuel = 100
        for unit, pilot in zip(self.group.units, self.flight.roster.iter_pilots()):
            if pilot is not None and pilot.player:
                unit.fuel = fuel
            else:
                unit.fuel = self.flight.fuel
