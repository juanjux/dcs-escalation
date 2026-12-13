"""Read-only final-pydcs registry contract, without loading the campaign UI."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from dcs import Mission
from dcs.countries import CombinedJointTaskForcesBlue, CombinedJointTaskForcesRed
from dcs.mapping import Point
from dcs.planes import FA_18C_hornet
from dcs.task import (
    ControlledTask,
    EngageTargets,
    EngageTargetsInZone,
    OrbitAction,
    Targets,
    SetInvisibleCommand,
)
from dcs.unit import Skill
from dcs.vehicles import Unarmed
from lupa.lua51 import LuaRuntime

SOURCE = (
    Path(__file__).resolve().parents[2] / "game/missiongenerator/realisticcasluadata.py"
)
SPEC = importlib.util.spec_from_file_location("rcas_registry", SOURCE)
EXPORT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EXPORT)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        # Use only the explicitly supplied stores, not unrelated installed mod presets.
        FA_18C_hornet.payloads = {}
        self.m = Mission()
        self.m.coalition["blue"].add_country(CombinedJointTaskForcesBlue())
        self.m.coalition["red"].add_country(CombinedJointTaskForcesRed())
        red = self.m.country("Combined Joint Task Forces Red")
        blue = self.m.country("Combined Joint Task Forces Blue")
        p = Point(0, 0, self.m.terrain)
        self.g = self.m.vehicle_group(red, "GROUND", Unarmed.Ural_375, p, group_size=2)
        self.air = self.m.flight_group(
            blue,
            "MISLEADING BARCAP",
            FA_18C_hornet,
            airport=None,
            position=p,
            altitude=4000,
            group_size=2,
        )
        self.air.units[0].pylons = {4: {"CLSID": "{AN_ASQ_228}"}}
        self.air.units[1].pylons = {4: {"CLSID": "{ALQ_164_RF_Jammer}"}}
        self.data = NS(
            frontline_visibility_groups={"GROUND"},
            flights=[NS(flight_type=NS(value="BAI"), units=self.air.units)],
        )

    def collect(self, **kwargs):
        kwargs.setdefault("unit_map", NS(theater_objects={}))
        return EXPORT.collect_registry(self.m, self.data, enabled=True, **kwargs)

    def test_engagement_zones_follow_generated_tasks(self):
        self.air.points[0].tasks = [
            ControlledTask(
                EngageTargetsInZone(
                    position=Point(200, 300, self.m.terrain), radius=500
                )
            ),
            EngageTargets(max_distance=12000),
        ]
        self.assertEqual(
            EXPORT.engagement_zones(self.air),
            [{"x": 200, "z": 300, "radius": 500}, {"maxDistance": 12000}],
        )
        self.air.points[0].tasks[0].enabled = False
        self.assertEqual(EXPORT.engagement_zones(self.air), [{"maxDistance": 12000}])

    def test_priority_limits_and_hooks_follow_native_cas_route(self):
        self.data.flights[0].flight_type = NS(value="CAS")
        self.data.flights[0].group_name = self.air.name
        self.data.flights[0].aircraft_type = NS(max_fuel=5000)
        self.data.flights[0].bingo_fuel = 3000
        self.air.points[0].tasks = [
            EngageTargets(max_distance=10000, targets=[Targets.All.Air])
        ]
        ingress = self.air.add_waypoint(Point(100, 100, self.m.terrain), 4000)
        ingress.add_task(ControlledTask(EngageTargetsInZone(radius=500)))
        orbit = self.air.add_waypoint(Point(200, 200, self.m.terrain), 4000)
        task = ControlledTask(OrbitAction())
        task.stop_after_time(120)
        orbit.add_task(task)
        self.air.add_waypoint(
            Point(300, 300, self.m.terrain), 4000, name="RACETRACK END"
        )
        EXPORT.configure_cas_priority(self.m, self.data)
        meta = next(
            o["priority"] for o in self.collect()["observers"] if o["category"] == "air"
        )
        self.assertEqual(meta["startIndex"], 2)
        self.assertEqual(meta["endIndex"], 4)
        self.assertEqual(meta["endTime"], 120)
        self.assertEqual(meta["zones"], [{"x": 0, "z": 0, "radius": 500}])
        self.assertAlmostEqual(meta["bingo"], 3000 / (5000 * 2.2046226218))
        before = [len(point.tasks) for point in self.air.points]
        EXPORT.configure_cas_priority(self.m, self.data)
        self.assertEqual(before, [len(point.tasks) for point in self.air.points])
        for index, point in enumerate(self.air.points, 1):
            self.assertIn(
                f",{index})", point.tasks[0].params["action"]["params"]["command"]
            )

    def test_mixed_human_flights_do_not_receive_priority_hooks(self):
        self.data.flights[0].flight_type = NS(value="CAS")
        self.data.flights[0].group_name = self.air.name
        self.air.units[1].skill = Skill.Client
        self.air.points[0].tasks = [EngageTargetsInZone()]
        self.air.add_waypoint(Point(100, 100, self.m.terrain), 4000)
        EXPORT.configure_cas_priority(self.m, self.data)
        self.assertFalse(hasattr(self.air, "_realistic_cas_priority"))
        self.assertNotIn("priority", self.collect()["observers"][0])

    def test_armed_recon_engagement_deadline_is_exported_without_an_orbit(self):
        self.data.flights[0].flight_type = NS(value="Armed Recon")
        self.data.flights[0].group_name = self.air.name
        task = ControlledTask(EngageTargetsInZone(radius=500))
        task.stop_after_time(75)
        self.air.points[0].tasks = [task]
        self.air.add_waypoint(Point(100, 100, self.m.terrain), 4000, name="EGRESS")
        EXPORT.configure_cas_priority(self.m, self.data)
        meta = next(
            o["priority"] for o in self.collect()["observers"] if o["category"] == "air"
        )
        self.assertEqual(meta["startIndex"], 1)
        self.assertEqual(meta["endIndex"], 2)
        self.assertEqual(meta["endTime"], 75)

    def test_unit_map_required_to_protect_campaign_sam_sites(self):
        with self.assertRaisesRegex(ValueError, "requires UnitMap"):
            self.collect(unit_map=None)

    def test_campaign_sam_excluded_but_identical_frontline_sam_hidden(self):
        # Same vehicle type, different campaign membership. Support members in
        # the SAM's DCS group must not be hidden separately either.
        red = self.m.country("Combined Joint Task Forces Red")
        front = self.m.vehicle_group(
            red, "FRONT", Unarmed.Ural_375, Point(4000, 0, self.m.terrain)
        )
        self.g.units[0].type = "Strela-10M3"
        front.units[0].type = "Strela-10M3"
        self.data.frontline_visibility_groups.add("FRONT")
        mapping = NS(
            theater_objects={
                self.g.units[0].name: NS(
                    theater_unit=NS(
                        ground_object=NS(category="aa", name="QUAGGA"), unit_type=None
                    ),
                    dcs_unit=self.g.units[0],
                )
            }
        )
        r = self.collect(unit_map=mapping)
        self.assertEqual([g["name"] for g in r["knownAirDefenseGroups"]], ["GROUND"])
        self.assertEqual([g["name"] for g in r["groups"]], ["FRONT"])
        self.assertEqual([t["name"] for t in r["targets"]], [front.units[0].name])
        # Being excluded from concealment does not disable their ordinary observation.
        self.assertIn(self.g.units[0].name, {o["name"] for o in r["observers"]})
        self.assertEqual(len(r["afacKnownTargets"]), 2)
        threats = {t["name"]: t for t in r["airDefenseThreats"]}
        self.assertTrue(threats[self.g.units[0].name]["known"])
        self.assertFalse(threats[front.units[0].name]["known"])
        self.assertEqual(threats[front.units[0].name]["ceiling"], 3500)

    def test_all_verified_ceilings_survive_registry_and_lua_export(self):
        from game.missiongenerator.afacthreats import VERIFIED_CEILINGS
        from pydcs_extensions import load_mods

        load_mods()
        lua = LuaRuntime()
        for type_name, ceiling in VERIFIED_CEILINGS.items():
            with self.subTest(type_name=type_name):
                self.g.units[0].type = type_name
                registry = self.collect()
                threat = next(
                    t
                    for t in registry["airDefenseThreats"]
                    if t["name"] == self.g.units[0].name
                )
                self.assertEqual(threat["ceiling"], ceiling)
                lua.execute("threat=" + EXPORT.lua_literal(threat))
                self.assertEqual(lua.globals().threat.ceiling, ceiling)

    def test_armor_discovery_requires_explicit_opt_in(self):
        self.data.frontline_visibility_groups.clear()
        mapping = NS(
            theater_objects={
                self.g.units[0].name: NS(
                    theater_unit=NS(
                        ground_object=NS(category="armor", name="PLATYPUS"),
                        unit_type=None,
                    ),
                    dcs_unit=self.g.units[0],
                )
            }
        )
        r = self.collect(unit_map=mapping)
        self.assertEqual(r["targets"], [])
        self.assertEqual(r["groups"], [])
        self.assertEqual(len(r["afacKnownTargets"]), 2)
        self.assertEqual([g["name"] for g in r["knownGroundGroups"]], ["GROUND"])
        r = self.collect(unit_map=mapping, include_armor_groups=True)
        self.assertEqual(len(r["targets"]), 2)
        self.assertEqual(r["knownGroundGroups"], [])
        self.assertEqual(r["knownAirDefenseGroups"], [])

    def test_disabled_has_no_reads_or_effects(self):
        self.assertIsNone(EXPORT.collect_registry(None, None, enabled=False))

    def test_real_pydcs_names_roles_and_per_unit_payloads(self):
        before = [u.dict() for u in self.air.units + self.g.units]
        r = self.collect()
        self.assertEqual(len(r["groups"]), 1)
        self.assertEqual(len(r["targets"]), 2)
        air = [o for o in r["observers"] if o["category"] == "air"]
        self.assertEqual({o["role"] for o in air}, {"BAI"})
        self.assertEqual([o["equipment"]["targetingPod"] for o in air], [True, False])
        self.assertEqual([u.dict() for u in self.air.units + self.g.units], before)

    def test_explicit_and_waypoint_ownership_preserved(self):
        self.assertEqual(self.collect(excluded_groups=["GROUND"])["targets"], [])
        self.g.points[0].tasks.append(SetInvisibleCommand(False))
        r = self.collect()
        self.assertEqual(r["targets"], [])
        self.assertEqual(len(r["warnings"]), 1)

    def test_blue_ground_and_red_air_use_real_coalition(self):
        red = self.m.country("Combined Joint Task Forces Red")
        blue = self.m.country("Combined Joint Task Forces Blue")
        blue.vehicle_group.append(self.g)
        red.vehicle_group.remove(self.g)
        red.plane_group.append(self.air)
        blue.plane_group.remove(self.air)
        r = self.collect()
        self.assertEqual(r["groups"][0]["coalition"], 2)
        self.assertEqual(
            {o["coalition"] for o in r["observers"] if o["category"] == "air"}, {1}
        )

    def test_mixed_flight_excludes_only_human_observer(self):
        self.air.units[0].skill = Skill.Client
        r = self.collect()
        names = {o["name"] for o in r["observers"]}
        self.assertNotIn(self.air.units[0].name, names)
        self.assertIn(self.air.units[1].name, names)

    def test_air_without_flight_data_omitted(self):
        self.data.flights = []
        air = [o for o in self.collect()["observers"] if o["category"] == "air"]
        self.assertEqual(air, [])

    def test_duplicate_unit_fails_before_lua_emission(self):
        self.g.units[1].name = self.g.units[0].name
        with self.assertRaisesRegex(ValueError, "duplicate DCS unit"):
            self.collect()

    def test_typed_lua_round_trip_and_control_chars(self):
        rt = LuaRuntime()
        record = self.collect()
        record["odd"] = 'quoted" slash\\ newline\n nul\0' + "123\tñ"
        result = rt.execute("return " + EXPORT.lua_literal(record))
        self.assertEqual(result["odd"], record["odd"])
        self.assertIs(result["groups"][1]["originalInvisible"], False)
        self.assertEqual(result["schemaVersion"], 1)
        with self.assertRaises(ValueError):
            EXPORT.lua_literal(float("nan"))
        with self.assertRaises(TypeError):
            EXPORT.lua_literal(object())


if __name__ == "__main__":
    unittest.main()
