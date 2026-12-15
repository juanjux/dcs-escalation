import logging
import math
import re
from collections.abc import Iterator

from dcs.point import MovingPoint
from dcs.task import AttackGroup, AttackUnit, Bombing, Expend, OptECMUsing, WeaponType
from dcs.unit import Static, Unit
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
    def _guided_weapon_counts(self) -> list[int]:
        counts = []
        for unit in self.group.units:
            count = 0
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
            counts.append(count)
        return counts

    @staticmethod
    def _salvos(
        weighted: list[int], budget: int, limit: int
    ) -> Iterator[dict[int, int]]:
        """Cover distinct components before adding supported salvo quantities."""
        order = list(dict.fromkeys(weighted))
        while budget > 0:
            salvo = dict.fromkeys(order[:budget], 1)
            budget -= len(salvo)
            while budget > 0:
                changed = False
                for component in weighted:
                    quantity = salvo.get(component, 0)
                    # DCS supports quantities 1, 2 and 4, with no exact 3.
                    if quantity and quantity * 2 <= limit and quantity <= budget:
                        salvo[component] *= 2
                        budget -= quantity
                        changed = True
                if not changed:
                    break
            yield salvo

    def _add_component_tasks(
        self, waypoint: MovingPoint, target: TheaterGroundObject
    ) -> None:
        components: list[tuple[int, Unit]] = []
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
                components.append((RADAR_PRIORITY.get(role, 3), exported))
        if not components:
            return

        components.sort(key=lambda item: item[0])
        weighted = [
            index
            for index, (priority, _) in enumerate(components)
            for _ in range(2 if priority < 2 else 1)
        ]
        offsets = self.mission_data.dead_target_offsets
        offset = offsets.get(target.id, 0)
        start = offset % len(weighted)
        weighted = weighted[start:] + weighted[:start]
        counts = self._guided_weapon_counts()
        total = sum(counts)
        if total == 0:
            return
        # A shared salvo is safe only when every aircraft can cover all components.
        group_attack = len(set(counts)) == 1 and counts[0] >= len(components)
        budget = counts[0] if group_attack else total
        minimum = min(count for count in counts if count)
        limit = 4 if group_attack else (2 if minimum >= 4 else 1)
        quantities = {1: Expend.One, 2: Expend.Two, 4: Expend.Four}
        for salvo in self._salvos(weighted, budget, limit):
            for index, quantity in salvo.items():
                component = components[index][1]
                expend = Expend.All if len(components) == 1 else quantities[quantity]
                task: Bombing | AttackUnit
                if isinstance(component, Static):
                    task = Bombing(
                        component.position,
                        weapon_type=WeaponType.Guided,
                        expend=expend,
                        group_attack=group_attack,
                        altitude=waypoint.alt,
                    )
                    task.params["attackQtyLimit"] = True
                else:
                    task = AttackUnit(
                        component.id,
                        attack_limit=1,
                        weapon_type=WeaponType.Guided,
                        expend=expend,
                        group_attack=group_attack,
                        altitude_enabled=True,
                        altitude=waypoint.alt,
                    )
                waypoint.tasks.append(task)
            if len(components) == 1:
                break
        offsets[target.id] = offset + total

    def _uses_component_tasks(self) -> bool:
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

        if self._uses_component_tasks():
            self._add_component_tasks(waypoint, target)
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
