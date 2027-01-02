from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional
from uuid import uuid4

from dcs import Mission
from dcs.action import DoScript, DoScriptFile
from dcs.translation import String
from dcs.triggers import TriggerStart, TriggerZoneQuadPoint

from game.ato import FlightType
from game.data.units import UnitClass
from game.dcscamera import CameraSubject
from game.dcs.aircrafttype import AircraftType
from game.plugins import LuaPluginManager
from game.settings.settings import MISSION_LOG_OPTIONS
from game.squadrons.pilotnameformat import format_pilot_name
from game.theater import TheaterGroundObject
from game.theater.theatergroup import SceneryUnit
from game.theater.iadsnetwork.iadsrole import IadsRole
from game.utils import escape_string_for_lua
from .cruisemissileluadata import populate_cruise_missiles_lua
from .luaconfig import dump_config
from .gpsjammingluadata import populate_gps_jamming_lua
from .navalmagazineluadata import populate_naval_magazines_lua
from .missiondata import MissionData
from .realisticcascampaign import prepare_campaign, inject_campaign
from . import flightoutcomes, imac

if TYPE_CHECKING:
    from game.liveflights import LiveFlightSession
    from game import Game
    from game.unitmap import FlyingUnit, UnitMap


class LuaGenerator:
    def __init__(
        self,
        game: Game,
        mission: Mission,
        mission_data: MissionData,
        unit_map: UnitMap | None = None,
    ) -> None:
        self.game = game
        self.mission = mission
        self.mission_data = mission_data
        self.unit_map = unit_map
        self.plugin_scripts: list[str] = []

    def generate(self, live_flights: LiveFlightSession | None = None) -> None:
        # Same plugin-manager settings as injection; preflight before adding Lua.
        realistic_cas = prepare_campaign(self, LuaPluginManager.plugins())
        imac_options = imac.options(self.game.settings)
        existing_start_triggers = [
            x for x in self.mission.triggerrules.triggers if isinstance(x, TriggerStart)
        ]
        self.generate_plugin_data()
        self._inject_message_altitudes()
        self.inject_plugins()
        if self.game.settings.gps_jamming_enabled:
            self.inject_plugin_script(
                "gpsjamming", "gpsjamming-config.lua", "gpsjamming-config"
            )
        if self.game.settings.mission_log_enabled:
            self._inject_mission_log()
        self._inject_aircraft_maintenance()
        self._seed_scenery_objectives()
        self._seed_persistent_damage()
        self._inject_barcap_refuelling()
        self._inject_sam_transit_defense()
        inject_campaign(self, realistic_cas)
        flightoutcomes.inject(self)
        imac.inject(self, imac.configure(self, imac_options))
        if live_flights is not None:
            self._inject_live_map(live_flights, realistic_cas)
        for t in existing_start_triggers:
            self.mission.triggerrules.triggers.remove(t)
            self.mission.triggerrules.triggers.append(t)

    def _inject_live_map(
        self, live_flights: LiveFlightSession, realistic_cas: dict[str, Any] | None
    ) -> None:
        visibility = self.game.settings.map_coalition_visibility
        live_flights.register(self.mission_data.flights, visibility, self.mission)
        if self.game.settings.external_views_allowed:
            live_flights.register_surface(
                self.mission, visibility, self.unit_map, realistic_cas
            )
        if not live_flights.entries:
            return
        self.inject_plugin_script("base", "live-flights.lua", "live-flights")
        # A vehicle group has one map entry per unit, but only one DCS lookup.
        surface_groups = dict.fromkeys(
            entry.group or name
            for name, entry in live_flights.surface.items()
            if entry.subject is not CameraSubject.BUILDING
            and name not in live_flights.contacts
        )
        groups = [*live_flights.flights, *surface_groups]
        statics = [
            name
            for name, entry in live_flights.surface.items()
            if entry.subject is CameraSubject.BUILDING
            and name not in live_flights.scenery
        ]
        self.inject_lua_trigger(
            f'EscalationLiveFlights.start("{live_flights.id}", '
            f"{dump_config(groups)}, {dump_config(statics)}, "
            f"{dump_config(live_flights.scenery)}, {dump_config(live_flights.contacts)}, "
            f"{dump_config(dict.fromkeys(live_flights.member_keys, True))})",
            "Live map telemetry",
        )

    def _inject_message_altitudes(self) -> None:
        trigger = TriggerStart(comment="Message altitude formatting")
        script = Path("resources/plugins/base/message_altitudes.lua")
        trigger.add_action(
            DoScriptFile(self.mission.map_resource.add_resource_file(script))
        )
        self.mission.triggerrules.triggers.append(trigger)

    def _inject_sam_transit_defense(self) -> None:
        from .samtransitdefense import configure

        groups = configure(self.mission, self.unit_map)
        if not groups:
            return
        trigger = TriggerStart(comment="Mobile SAM transit defense")
        trigger.add_action(
            DoScript(String("ESCALATION_SAM_TRANSIT_CONFIG=" + dump_config(groups)))
        )
        trigger.add_action(
            DoScriptFile(
                self.mission.map_resource.add_resource_file(
                    Path("resources/plugins/base/sam_transit_defense.lua")
                )
            )
        )
        self.mission.triggerrules.triggers.append(trigger)

    def _inject_barcap_refuelling(self) -> None:
        from .barcaprefuelling import configure

        config = configure(self.game, self.mission, self.mission_data)
        if not config:
            return
        trigger = TriggerStart(comment="BARCAP reactive refuelling")
        trigger.add_action(
            DoScript(String("ESCALATION_BARCAP_REFUELLING=" + dump_config(config)))
        )
        script = Path("resources/plugins/base/barcap_refuelling.lua")
        trigger.add_action(
            DoScriptFile(self.mission.map_resource.add_resource_file(script))
        )
        self.mission.triggerrules.triggers.append(trigger)

    def _inject_aircraft_maintenance(self) -> None:
        from game.espionage import planning_fog, RECON_RADIUS_NM, recon_token
        from game.theater import ControlPoint
        from game.utils import nautical_miles

        if self.unit_map is None:
            return
        settings = self.game.settings
        morale_telemetry = (
            settings.live_pilots_enabled
            and settings.morale_enabled
            and settings.morale_damaged_return != 0
        )
        recon: dict[str, dict[str, Any]] = {}
        if planning_fog(self.game):
            for name, aircraft in self.unit_map.aircraft.items():
                flight = aircraft.flight
                if flight.flight_type is not FlightType.RECON or flight.blue.is_neutral:
                    continue
                cp = flight.package.target
                if (
                    not isinstance(cp, ControlPoint)
                    or cp.captured != flight.blue.opponent
                ):
                    continue
                clouds = self.game.conditions.weather.clouds
                recon[name] = {
                    "token": recon_token(self.game, flight, cp),
                    "enemy_coalition": 1 if flight.blue.is_blue else 2,
                    "base": cp.name,
                    "x": cp.position.x,
                    "z": cp.position.y,
                    "radius": nautical_miles(RECON_RADIUS_NM).meters,
                    "ceiling": clouds.base if clouds is not None else False,
                }
        observe_all = settings.aircraft_maintenance_enabled or morale_telemetry
        from game.spies.air import operations

        spies = operations(self.game, self.unit_map.aircraft)
        if not observe_all and not recon and not spies:
            return
        observed = list(self.unit_map.aircraft) if observe_all else [*recon, *spies]
        names = ",".join(f'"{escape_string_for_lua(name)}"' for name in observed)
        preamble = (
            f'ESCALATION_AIRCRAFT_MAINTENANCE = {{mission_id="{uuid4()}",'
            f"units={{{names}}},recon={dump_config(recon)},agents={dump_config(spies)}}}"
        )
        trigger = TriggerStart(comment="Aircraft maintenance telemetry")
        trigger.add_action(DoScript(String(preamble)))
        script = Path("resources/plugins/base/aircraft_maintenance.lua")
        trigger.add_action(
            DoScriptFile(self.mission.map_resource.add_resource_file(script))
        )
        self.mission.triggerrules.triggers.append(trigger)

    def _seed_persistent_damage(self) -> None:
        from game.missiongenerator.persistenthealth import SetUnitHealth
        from game.persistentdamage import enabled

        if self.unit_map is None or not enabled(self.game.settings):
            return
        rows = []
        native_actions = []
        for name, mapping in self.unit_map.theater_objects.items():
            unit = mapping.theater_unit
            if unit.alive and unit.persistent_damage_eligible:
                rows.append(
                    {
                        "name": name,
                        "health": unit.health_fraction,
                        "native": unit.is_ship,
                        "building": not unit.is_ship,
                    }
                )
                if unit.is_ship and unit.health_fraction < 1:
                    native_actions.append(
                        SetUnitHealth(mapping.dcs_unit.id, unit.health_fraction)
                    )
        for name, scenery in self.unit_map.scenery_objects.items():
            unit = scenery.ground_unit
            if unit.alive and unit.persistent_damage_eligible:
                rows.append(
                    {
                        "name": name,
                        "health": unit.health_fraction,
                        "unsupported": True,
                        "x": unit.position.x,
                        "z": unit.position.y,
                    }
                )
        if not rows:
            return
        import json

        # JSON's scalar values and string escaping are also valid in Lua tables.
        entries = []
        for row in rows:
            entries.append(
                "{"
                + ", ".join(
                    f"{key} = {json.dumps(value, ensure_ascii=False)}"
                    for key, value in row.items()
                )
                + "}"
            )
        trigger = TriggerStart(comment="Persistent ship and building damage")
        trigger.add_action(
            DoScript(
                String(
                    "ESCALATION_PERSISTENT_DAMAGE = {\n" + ",\n".join(entries) + "\n}"
                )
            )
        )
        trigger.add_action(
            DoScriptFile(
                self.mission.map_resource.add_resource_file(
                    "resources/plugins/base/persistent_damage.lua"
                )
            )
        )
        # The native action belongs to DCS's mission-trigger environment, not
        # the separate sandbox used by DO SCRIPT. The initializer runs one
        # second later and verifies the actual life that DCS applied.
        for action in native_actions:
            trigger.add_action(action)
        self.mission.triggerrules.triggers.append(trigger)

    def _seed_scenery_objectives(self) -> None:
        """Send the base script the center and footprint of each building objective.

        DCS reports a scenery death with the object's numeric id rather than a
        name, so the base script cannot tell which objective just lost a
        building. It resolves that by position instead, which needs the list of
        objectives and where they stand -- this is that list.

        Objectives already destroyed are seeded too, marked dead. They are not
        there to be scored again -- the base script pre-counts them so they never
        are -- but to own the deaths around them: the destruction zone that
        replays their rubble at mission start kills their scenery, and without
        them in the list those deaths would be credited to whichever live
        objective happened to be nearest.
        """
        rows = []
        for tgo in self.game.theater.ground_objects:
            for unit in tgo.units:
                if not isinstance(unit, SceneryUnit):
                    continue
                name = escape_string_for_lua(unit.name)
                dead = "false" if unit.alive else "true"
                # The objective and its category are for the Mission Log, which
                # has to name what was hit. A bomb into a factory damages a
                # dozen separate map models with names like BLACKGUM and
                # SILO_02, and reporting those tells the pilot nothing; the
                # objective they belong to does.
                objective = escape_string_for_lua(tgo.name)
                category = escape_string_for_lua(str(tgo.category))
                owner = tgo.control_point.captured
                coalition = 2 if owner.is_blue else 1 if owner.is_red else 0
                polygon = ""
                if isinstance(unit.zone, TriggerZoneQuadPoint):
                    vertices = ", ".join(
                        f"{{x = {p.x}, y = {p.y}}}" for p in unit.zone.verticies
                    )
                    polygon = f", polygon = {{{vertices}}}"
                rows.append(
                    f'  {{ name = "{name}", x = {unit.position.x}, '
                    f"y = {unit.position.y}, dead = {dead}, "
                    f'objective = "{objective}", category = "{category}", '
                    f"coalition = {coalition}{polygon} }},"
                )
        if not rows:
            return

        preamble = "ESCALATION_SCENERY_ZONES = {\n" + "\n".join(rows) + "\n}\n"
        trigger = TriggerStart(comment="Building objectives (positions)")
        trigger.add_action(DoScript(String(preamble)))
        self.mission.triggerrules.triggers.append(trigger)
        logging.info("Seeded %d building objectives for scenery matching", len(rows))

    def _inject_mission_log(self) -> None:
        self._seed_pilot_roster()
        options = {
            key: getattr(self.game.settings, field)
            for key, field in MISSION_LOG_OPTIONS.items()
        }
        self.inject_lua_trigger(
            "dcsRetribution.missionLog = " + dump_config(options),
            "Mission Log settings",
        )
        self.inject_plugin_script("missionlog", "missionlog.lua", "missionlog")

    def _seed_pilot_roster(self) -> None:
        """Hand the Mission Log the name of the pilot behind every unit.

        A DCS event names a unit "STAG BARCAP|2|14|F-15C Eagle| Pilot #2". The
        aircraft is in there, but the pilot is not: only Escalation knows who
        was rostered into that seat. Export that mapping for the mission log.
        """
        if self.unit_map is None:
            return
        rows = []
        for unit_name, flying_unit in self.unit_map.aircraft.items():
            if flying_unit.pilot is None:
                continue
            name = escape_string_for_lua(unit_name)
            pilot = escape_string_for_lua(self._addressed(flying_unit))
            rows.append(f'  ["{name}"] = "{pilot}",')
        show_names = str(self.game.settings.live_pilots_enabled).lower()
        preamble = (
            f"ESCALATION_SHOW_PILOT_NAMES = {show_names}\n"
            "ESCALATION_PILOTS = {\n" + "\n".join(rows) + "\n}\n"
        )
        trigger = TriggerStart(comment="Mission Log (pilot roster)")
        trigger.add_action(DoScript(String(preamble)))
        self.mission.triggerrules.triggers.append(trigger)
        logging.info("Seeded %d pilots for the mission log", len(rows))

    def _addressed(self, flying_unit: "FlyingUnit") -> str:
        """The pilot as the rest of the game addresses him: rank first, when he holds one.

        The in-mission log is the one place a pilot is named while you are flying with
        him, so it should call him what the Air Wing does. Live Pilots off means nobody
        holds a rank and it is just his name.
        """
        pilot = flying_unit.pilot
        assert pilot is not None
        rank = flying_unit.flight.squadron.pilot_rank(pilot)
        name = format_pilot_name(pilot.name, self.game.settings)
        return name if rank is None else f"{rank.abbreviation} {name}"

    def generate_plugin_data(self) -> None:
        lua_data = LuaData("dcsRetribution")

        altitude_units = lua_data.add_item("messageAltitudeUnits")
        altitude_units.set_value(self.game.settings.message_altitude_units.value)

        install_path = lua_data.add_item("installPath")
        install_path.set_value(os.path.abspath("."))

        airbases_object = lua_data.add_item("Airbases")
        for runway in self.mission_data.runways:
            if runway.tacan is not None:
                airbase_item = airbases_object.add_item()
                airbase_item.add_key_value("name", runway.airfield_name)
                airbase_item.add_key_value("tacan", str(runway.tacan))
                airbase_item.add_key_value(
                    "tacan_callsign", runway.tacan_callsign or ""
                )

        carriers_object = lua_data.add_item("Carriers")

        for carrier in self.mission_data.carriers:
            carrier_item = carriers_object.add_item()
            carrier_item.add_key_value("dcsGroupName", carrier.group_name)
            carrier_item.add_key_value("unit_name", carrier.unit_name)
            carrier_item.add_key_value("callsign", carrier.callsign)
            carrier_item.add_key_value("radio", str(carrier.freq.mhz))
            carrier_item.add_key_value(
                "tacan", str(carrier.tacan.number) + carrier.tacan.band.name
            )
            carrier_item.add_key_value("tacan_channel", str(carrier.tacan.number))
            carrier_item.add_key_value("tacan_band", carrier.tacan.band.name)
            if carrier.icls_channel:
                carrier_item.add_key_value("icls", str(carrier.icls_channel))

        tankers_object = lua_data.add_item("Tankers")
        for tanker in self.mission_data.tankers:
            tanker_item = tankers_object.add_item()
            tanker_item.add_key_value("dcsGroupName", tanker.group_name)
            tanker_item.add_key_value("callsign", tanker.callsign)
            tanker_item.add_key_value("variant", tanker.variant)
            tanker_item.add_key_value("radio", str(tanker.freq.mhz))
            if tanker.tacan:
                tanker_item.add_key_value("tacan", str(tanker.tacan))

        awacs_object = lua_data.add_item("AWACs")
        for awacs in self.mission_data.awacs:
            awacs_item = awacs_object.add_item()
            awacs_item.add_key_value("dcsGroupName", awacs.group_name)
            awacs_item.add_key_value("callsign", awacs.callsign)
            awacs_item.add_key_value("radio", str(awacs.freq.mhz))

        logistics_object = lua_data.add_item("Logistics")
        logistics_flights = logistics_object.add_item("flights")
        crates_object = logistics_object.add_item("crates")
        spawnable_crates: dict[str, str] = {}
        transports: list[AircraftType] = []
        for logistic_info in self.mission_data.logistics:
            if logistic_info.transport not in transports:
                transports.append(logistic_info.transport)
            coalition_color = "blue" if logistic_info.blue.is_blue else "red"
            logistics_item = logistics_flights.add_item()
            logistics_item.add_data_array("pilot_names", logistic_info.pilot_names)
            logistics_item.add_key_value("pickup_zone", logistic_info.pickup_zone)
            logistics_item.add_key_value("drop_off_zone", logistic_info.drop_off_zone)
            logistics_item.add_key_value("target_zone", logistic_info.target_zone)
            logistics_item.add_key_value(
                "side", str(2 if logistic_info.blue.is_blue else 1)
            )
            logistics_item.add_key_value("logistic_unit", logistic_info.logistic_unit)
            logistics_item.add_key_value(
                "aircraft_type", logistic_info.transport.dcs_id
            )
            logistics_item.add_key_value(
                "preload", "true" if logistic_info.preload else "false"
            )
            for cargo in logistic_info.cargo:
                if cargo.unit_type not in spawnable_crates:
                    spawnable_crates[cargo.unit_type] = str(200 + len(spawnable_crates))
                crate_weight = spawnable_crates[cargo.unit_type]
                for i in range(cargo.amount):
                    cargo_item = crates_object.add_item()
                    cargo_item.add_key_value("weight", crate_weight)
                    cargo_item.add_key_value("coalition", coalition_color)
                    cargo_item.add_key_value("zone", cargo.spawn_zone)
        transport_object = logistics_object.add_item("transports")
        for transport in transports:
            transport_item = transport_object.add_item()
            transport_item.add_key_value("aircraft_type", transport.dcs_id)
            transport_item.add_key_value("cabin_size", str(transport.cabin_size))
            transport_item.add_key_value(
                "troops", "true" if transport.cabin_size > 0 else "false"
            )
            transport_item.add_key_value(
                "crates", "true" if transport.can_carry_crates else "false"
            )
        spawnable_crates_object = logistics_object.add_item("spawnable_crates")
        for unit, weight in spawnable_crates.items():
            crate_item = spawnable_crates_object.add_item()
            crate_item.add_key_value("unit", unit)
            crate_item.add_key_value("weight", weight)

        target_points = lua_data.add_item("TargetPoints")
        for flight in self.mission_data.flights:
            if flight.friendly.is_blue and flight.flight_type in [
                FlightType.ANTISHIP,
                FlightType.DEAD,
                FlightType.SEAD,
                FlightType.STRIKE,
            ]:
                flight_type = str(flight.flight_type)
                flight_target = flight.package.target
                if flight_target:
                    flight_target_name = None
                    flight_target_type = None
                    if isinstance(flight_target, TheaterGroundObject):
                        flight_target_name = flight_target.obj_name
                        flight_target_type = (
                            flight_type + f" TGT ({flight_target.category})"
                        )
                    elif hasattr(flight_target, "name"):
                        flight_target_name = flight_target.name
                        flight_target_type = flight_type + " TGT (Airbase)"
                    target_item = target_points.add_item()
                    if flight_target_name:
                        target_item.add_key_value("name", flight_target_name)
                    if flight_target_type:
                        target_item.add_key_value("type", flight_target_type)
                    target_item.add_key_value(
                        "positionX", str(flight_target.position.x)
                    )
                    target_item.add_key_value(
                        "positionY", str(flight_target.position.y)
                    )

        for cp in self.game.theater.controlpoints:
            coalition_object = (
                lua_data.get_or_create_item("BlueAA")
                if cp.captured.is_blue
                else lua_data.get_or_create_item("RedAA")
            )
            for ground_object in cp.ground_objects:
                for g in ground_object.groups:
                    threat_range = g.max_threat_range()

                    if not threat_range:
                        continue

                    aa_item = coalition_object.add_item()
                    aa_item.add_key_value("name", ground_object.name)
                    aa_item.add_key_value("range", str(threat_range.meters))
                    aa_item.add_key_value("positionX", str(ground_object.position.x))
                    aa_item.add_key_value("positionY", str(ground_object.position.y))

        # Generate IADS Lua Item
        iads_object = lua_data.add_item("IADS")
        iads_object.add_key_value(
            "automaticTopology", self.game.theater.iads_network.advanced_iads
        )
        # These should always be created even if they are empty.
        iads_object.get_or_create_item("BLUE")
        iads_object.get_or_create_item("RED")
        # Should probably do the same with all the roles... but the script is already
        # tolerant of those being empty.
        for node in self.game.theater.iads_network.skynet_nodes(self.game):
            coalition = iads_object.get_or_create_item(
                "BLUE" if node.player.is_blue else "RED"
            )
            iads_type = coalition.get_or_create_item(node.iads_role.value)
            iads_element = iads_type.add_item()
            iads_element.add_key_value("dcsGroupName", node.dcs_name)
            if node.radio_candidates is not None:
                iads_element.add_key_value("topologyKey", node.topology_key)
                candidates = iads_element.add_item("radioCandidates")
                for name, distance in node.radio_candidates:
                    candidate = candidates.add_item()
                    candidate.add_key_value("name", name)
                    candidate.add_key_value("distance", distance)
            if node.power_only:
                iads_element.add_key_value("powerOnly", True)
            if node.static_members:
                iads_element.add_data_array("staticMembers", node.static_members)
            if node.independent_comms:
                iads_element.add_key_value("independentComms", True)
            if node.requires_power:
                iads_element.add_key_value("requiresPower", True)
            if node.local_power_sources:
                iads_element.add_data_array(
                    "localPowerSources", node.local_power_sources
                )
            if node.iads_role in [IadsRole.SAM, IadsRole.SAM_AS_EWR]:
                # add additional SkynetProperties to SAM Sites
                for property, value in node.properties.items():
                    iads_element.add_key_value(property, value)
            for role, connections in node.connections.items():
                iads_element.add_data_array(role, connections)

        escorts_object = lua_data.add_item("Escorts")
        for escort in self.mission_data.escorts:
            escort_item = escorts_object.add_item()
            escort_item.add_key_value("escortGroupId", str(escort.escort_group_id))
            escort_item.add_key_value("escortedGroupId", str(escort.escorted_group_id))
            escort_item.add_key_value(
                "engagementRangeMeters", str(escort.engagement_range_meters)
            )
            if escort.release_flag is not None:
                escort_item.add_key_value("releaseFlag", escort.release_flag)

        # Emits dcsRetribution.cruiseMissiles only when the setting is on and a live
        # land-attack ship group still has missiles; the cruisemissiles plugin then
        # fires the auto raids plus the F10 call-for-fire and mirrors what it spent
        # back for the turn-boundary magazine debit.
        populate_cruise_missiles_lua(lua_data, self.game)
        # Cross-turn anti-ship magazines: emits the naval-magazine block only when the
        # feature is on and a live naval group exists. The plugin releases ships to
        # weapons-free across a window and counts real anti-ship shots against the
        # campaign stock, mirroring the expenditure back for the turn-boundary debit.
        # Its weapon set is disjoint from the cruise-missile one above, so a shot is
        # never charged to both magazines.
        populate_naval_magazines_lua(lua_data, self.game, self.mission_data)
        # GPS jamming: exports every live jammer's position, reach and miss
        # radius, plus the curated satellite-guided weapon patterns. Emits nothing
        # unless the setting is on and a live jammer exists, so an ordinary mission
        # carries no gpsJamming node at all and the script no-ops.
        populate_gps_jamming_lua(lua_data, self.game, self.mission_data)

        trigger = TriggerStart(comment="Set DCS Escalation data")
        trigger.add_action(DoScript(String(lua_data.create_operations_lua())))
        self.mission.triggerrules.triggers.append(trigger)

    def inject_lua_trigger(self, contents: str, comment: str) -> None:
        trigger = TriggerStart(comment=comment)
        trigger.add_action(DoScript(String(contents)))
        self.mission.triggerrules.triggers.append(trigger)

    def bypass_plugin_script(self, mnemonic: str) -> None:
        self.plugin_scripts.append(mnemonic)

    def inject_plugin_script(
        self, plugin_mnemonic: str, script: str, script_mnemonic: str
    ) -> None:
        if script_mnemonic in self.plugin_scripts:
            logging.debug(f"Skipping already loaded {script} for {plugin_mnemonic}")
            return

        self.plugin_scripts.append(script_mnemonic)

        plugin_path = Path("./resources/plugins", plugin_mnemonic)

        script_path = Path(plugin_path, script)
        if not script_path.exists():
            logging.error(f"Cannot find {script_path} for plugin {plugin_mnemonic}")
            return

        trigger = TriggerStart(comment=f"Load {script_mnemonic}")
        filename = script_path.resolve()
        fileref = self.mission.map_resource.add_resource_file(filename)
        trigger.add_action(DoScriptFile(fileref))
        self.mission.triggerrules.triggers.append(trigger)

    def inject_other_plugin_resources(self, plugin_mnemonic: str, file: str) -> None:
        plugin_path = Path("./resources/plugins", plugin_mnemonic)

        resource_path = Path(plugin_path, file)
        if not resource_path.exists():
            logging.error(f"Cannot find {resource_path} for plugin {plugin_mnemonic}")
            return

        filename = resource_path.resolve()
        self.mission.map_resource.add_resource_file(filename)

    def inject_plugins(self) -> None:
        for plugin in LuaPluginManager.plugins():
            if plugin.enabled:
                plugin.inject_scripts(self)
                plugin.inject_configuration(self)
                plugin.inject_other_resource_files(self)


class LuaValue:
    key: Optional[str]
    value: str | list[str] | bool | int | float

    def __init__(self, key: Optional[str], value: str | list[str] | bool | int | float):
        self.key = key
        self.value = value

    def serialize(self) -> str:
        serialized_value = self.key + " = " if self.key else ""
        if isinstance(self.value, bool):
            serialized_value += "true" if self.value else "false"
        elif isinstance(self.value, (int, float)):
            serialized_value += str(self.value)
        elif isinstance(self.value, str):
            serialized_value += f'"{escape_string_for_lua(self.value)}"'
        else:
            escaped_values = [f'"{escape_string_for_lua(v)}"' for v in self.value]
            serialized_value += "{" + ", ".join(escaped_values) + "}"
        return serialized_value


class LuaItem(ABC):
    value: LuaValue | list[LuaValue]
    name: Optional[str]

    def __init__(self, name: Optional[str]):
        self.value = []
        self.name = name

    def set_value(self, value: str) -> None:
        self.value = LuaValue(None, value)

    def set_data_array(self, values: list[str]) -> None:
        self.value = LuaValue(None, values)

    def add_data_array(self, key: str, values: list[str]) -> None:
        self._add_value(LuaValue(key, values))

    def add_key_value(self, key: str, value: str | bool | int | float) -> None:
        self._add_value(LuaValue(key, value))

    def _add_value(self, value: LuaValue) -> None:
        if isinstance(self.value, list):
            self.value.append(value)
        else:
            self.value = value

    @abstractmethod
    def add_item(self, item_name: Optional[str] = None) -> LuaItem:
        """adds a new item to the LuaArray without checking the existence"""
        raise NotImplementedError

    @abstractmethod
    def get_item(self, item_name: str) -> Optional[LuaItem]:
        """gets item from LuaArray. Returns None if it does not exist"""
        raise NotImplementedError

    @abstractmethod
    def get_or_create_item(self, item_name: Optional[str] = None) -> LuaItem:
        """gets item from the LuaArray or creates one if it does not exist already"""
        raise NotImplementedError

    @abstractmethod
    def serialize(self) -> str:
        if isinstance(self.value, LuaValue):
            return self.value.serialize()
        else:
            serialized_data = [d.serialize() for d in self.value]
            return "{" + ", ".join(serialized_data) + "}"


class LuaData(LuaItem):
    objects: list[LuaData]
    base_name: Optional[str]

    def __init__(self, name: Optional[str], is_base_name: bool = True):
        self.objects = []
        self.base_name = name if is_base_name else None
        super().__init__(name)

    def add_item(self, item_name: Optional[str] = None) -> LuaItem:
        item = LuaData(item_name, False)
        self.objects.append(item)
        return item

    def get_item(self, item_name: str) -> Optional[LuaItem]:
        for lua_object in self.objects:
            if lua_object.name == item_name:
                return lua_object
        return None

    def get_or_create_item(self, item_name: Optional[str] = None) -> LuaItem:
        if item_name:
            item = self.get_item(item_name)
            if item:
                return item
        return self.add_item(item_name)

    def serialize(self, level: int = 0) -> str:
        """serialize the LuaData to a string"""
        serialized_data: list[str] = []
        serialized_name = ""
        linebreak = "\n"
        tab = "\t"
        tab_end = ""
        for _ in range(level):
            tab += "\t"
            tab_end += "\t"
        if self.base_name:
            # Only used for initialization of the object in lua
            serialized_name += self.base_name + " = "
        if self.objects:
            # nested objects
            serialized_objects = [o.serialize(level + 1) for o in self.objects]
            # A node's own key/value pairs used to be dropped whenever it also had
            # children, because this branch emitted the children alone. They are
            # entries of the same table, so emit them alongside -- pairs first. The
            # naval magazines node lost its `stagger` and `metered` flags this way,
            # which left the plugin reading nil and both features silently off.
            pairs = self.value if isinstance(self.value, list) else [self.value]
            serialized_objects = [v.serialize() for v in pairs] + serialized_objects
            if self.name:
                if self.name is not self.base_name:
                    serialized_name += self.name + " = "
            serialized_data.append(
                serialized_name
                + "{"
                + linebreak
                + tab
                + ("," + linebreak + tab).join(serialized_objects)
                + linebreak
                + tab_end
                + "}"
            )
        else:
            # key with value
            if self.name:
                serialized_data.append(self.name + " = " + super().serialize())
            # only value
            else:
                serialized_data.append(super().serialize())

        return "\n".join(serialized_data)

    def create_operations_lua(self) -> str:
        """crates the liberation lua script for the dcs mission"""
        lua_prefix = """
-- setting configuration table
env.info("DCSRetribution|: setting configuration table")
"""

        return lua_prefix + self.serialize()
