import logging
import math
import re
from itertools import cycle, islice

from dcs import Point
from dcs.point import MovingPoint
from dcs.task import AttackGroup, Bombing, Expend, OptECMUsing, WeaponType
from dcs.weapons_data import weapon_ids

from game.data.fueltanks import external_fuel
from game.data.units import UnitClass
from game.data.weapons import Weapon, WeaponType as LoadoutWeaponType
from game.gpsjamming import (
    GPS_CRUISE_MISSILE_PATTERNS,
    GPS_GLIDE_WEAPON_PATTERNS,
    GPS_GUIDED_BOMB_PATTERNS,
)
from game.theater import TheaterGroundObject
from .pydcswaypointbuilder import PydcsWaypointBuilder

GPS_AIR_STORE_PATTERNS = (
    *GPS_GUIDED_BOMB_PATTERNS,
    *GPS_GLIDE_WEAPON_PATTERNS,
    *GPS_CRUISE_MISSILE_PATTERNS,
)
SUPPORT_STORE_TYPES = {
    LoadoutWeaponType.TGP,
    LoadoutWeaponType.SUPPORT,
    LoadoutWeaponType.DECOY,
    LoadoutWeaponType.JAMMER,
    LoadoutWeaponType.OFFENSIVE_JAMMER,
}
RADAR_PRIORITY = {
    UnitClass.EARLY_WARNING_RADAR: 0,
    UnitClass.SEARCH_RADAR: 0,
    UnitClass.SPECIALIZED_RADAR: 0,
    UnitClass.SEARCH_TRACK_RADAR: 1,
    UnitClass.TRACK_RADAR: 1,
    UnitClass.TELAR: 1,
    UnitClass.COMMAND_POST: 2,
}


class DeadIngressBuilder(PydcsWaypointBuilder):
    def _coordinate_weapon_count(self) -> int:
        count = 0
        for unit in self.group.units:
            for pylon in unit.pylons.values():
                clsid = pylon["CLSID"]
                data = weapon_ids.get(clsid)
                name = str(data.get("name", "")) if isinstance(data, dict) else ""
                store = f"{clsid} {name}".upper().replace("-", "_").replace(" ", "_")
                if not any(pattern in store for pattern in GPS_AIR_STORE_PATTERNS):
                    continue
                # Rack counts are exposed in store names, not pydcs metadata.
                rack = re.search(r"\b(\d+)\s*[x*]\s*", name.replace("_", " "), re.I)
                if rack is None:
                    rack = re.search(
                        r"\b(\d+)\s*[x*]\s*", clsid.replace("_", " "), re.I
                    )
                count += int(rack[1]) if rack else 1
        return count

    def _add_coordinate_tasks(
        self, waypoint: MovingPoint, target: TheaterGroundObject
    ) -> None:
        components: list[tuple[int, Point]] = []
        for group in target.groups:
            miz_group = self.mission.find_group(group.group_name)
            if miz_group is None:
                logging.error(
                    "Could not find group for DEAD mission %s", group.group_name
                )
                continue
            live = {unit.name: unit for unit in miz_group.units}
            for unit in group.units:
                exported = live.get(unit.unit_name)
                if not unit.alive or exported is None:
                    continue
                unit_type = unit.unit_type
                role = unit_type.unit_class if unit_type else UnitClass.UNKNOWN
                components.append((RADAR_PRIORITY.get(role, 3), exported.position))
        if not components:
            return

        # A cycle gives SR/TR two slots and every other live component one.
        points = [
            point
            for priority, point in sorted(components, key=lambda item: item[0])
            for _ in range(2 if priority < 2 else 1)
        ]
        offsets = self.mission_data.dead_target_offsets
        offset = offsets.get(target.id, 0)
        count = self._coordinate_weapon_count()
        for point in islice(
            cycle(points), offset % len(points), offset % len(points) + count
        ):
            bombing = Bombing(
                point,
                weapon_type=WeaponType.Guided,
                expend=Expend.One,
                altitude=waypoint.alt,
            )
            bombing.params["attackQtyLimit"] = True
            waypoint.tasks.append(bombing)
        offsets[target.id] = offset + count

    def _uses_coordinate_tasks(self) -> bool:
        # Use the exported payload so this also sees date substitutions and racks.
        clsids = {
            pylon["CLSID"]
            for unit in self.group.units
            for pylon in unit.pylons.values()
        }
        has_gps_store = False
        for clsid in clsids:
            data = weapon_ids.get(clsid)
            name = str(data.get("name", "")) if isinstance(data, dict) else ""
            store = f"{clsid} {name}".upper().replace("-", "_").replace(" ", "_")
            if any(pattern in store for pattern in GPS_AIR_STORE_PATTERNS):
                has_gps_store = True
                continue
            if (
                clsid == "<CLEAN>"
                or name.upper().startswith("AIM-")
                or "AAM" in store.split("_")
                or external_fuel(clsid) is not None
            ):
                continue
            weapon = Weapon.with_clsid(clsid)
            if weapon is not None and weapon.weapon_group.type in SUPPORT_STORE_TYPES:
                continue
            # An ARM, another strike weapon, or an unknown store may need group tasking.
            return False
        return has_gps_store

    def add_tasks(self, waypoint: MovingPoint) -> None:
        self.register_special_strike_points(self.waypoint.targets)
        self.register_special_ingress_points()

        target = self.package.target
        if not isinstance(target, TheaterGroundObject):
            logging.error(
                "Unexpected target type for DEAD mission: %s",
                target.__class__.__name__,
            )
            return

        # Preemptively use ECM to better avoid getting swatted.
        ecm_option = OptECMUsing(value=OptECMUsing.Values.UseIfDetectedLockByRadar)
        waypoint.tasks.append(ecm_option)

        if self._uses_coordinate_tasks():
            self._add_coordinate_tasks(waypoint, target)
            return
        for group in target.groups:
            miz_group = self.mission.find_group(group.group_name)
            if miz_group is None:
                logging.error(
                    "Could not find group for DEAD mission %s", group.group_name
                )
                continue

            direction = target.position.heading_between_point(waypoint.position)
            tasks = [
                AttackGroup(
                    miz_group.id,
                    weapon_type=WeaponType.ARM,
                    expend=Expend.All,
                    altitude=waypoint.alt,
                    group_attack=True,
                ),
                AttackGroup(
                    miz_group.id,
                    weapon_type=WeaponType.ASM,
                    expend=Expend.All,
                    altitude=waypoint.alt,
                    group_attack=True,
                ),
                AttackGroup(
                    miz_group.id,
                    weapon_type=WeaponType.GuidedBombs,
                    altitude=waypoint.alt,
                ),
                AttackGroup(
                    miz_group.id,
                    weapon_type=WeaponType.Unguided,
                    attack_limit=1,
                    expend=Expend.All,
                    direction=math.radians(direction),
                    altitude=waypoint.alt,
                ),
            ]
            tasks[-1].params["altitudeEnabled"] = False
            waypoint.tasks.extend(tasks)
