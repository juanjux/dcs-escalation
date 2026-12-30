import copy
import logging
from collections.abc import Sequence
from typing import Any, Union

from dcs import Point
from dcs.planes import B_17G, B_52H, Tu_22M3, B_1B, F_15ESE, C_130J_30
from dcs.point import MovingPoint
from dcs.task import Bombing, Expend, OptFormation, WeaponType, CarpetBombing

from game.theater.theatergroundobject import MotorpoolGroundObject
from game.utils import mach, meters
from .pydcswaypointbuilder import PydcsWaypointBuilder

MIN_CARPET_LENGTH = 500.0
MAX_CARPET_LENGTH = 3000.0


class StrikeIngressBuilder(PydcsWaypointBuilder):
    _special_wpts_injected: bool = False

    def add_tasks(self, waypoint: MovingPoint) -> None:
        if not self.waypoint.targets and not (
            isinstance(self.package.target, MotorpoolGroundObject)
            and self.package.target.strike_targets
        ):
            logging.warning(
                "Strike group %s has no live targets at %s",
                self.group.name,
                self.package.target,
            )
        if self.group.units[0].unit_type is C_130J_30 and any(
            unit.pylons.get(3, {}).get("CLSID") == "{GBU-43}"
            for unit in self.group.units
        ):
            self.add_moab_task(waypoint)
            self.register_special_ingress_points()
            return

        bomber = self.group.units[0].unit_type in [B_17G, Tu_22M3]
        bomber_guided = self.group.units[0].unit_type in [B_1B, B_52H]
        if bomber_guided or not bomber:
            waypoint.tasks.append(OptFormation.finger_four_open())
            self.add_strike_tasks(waypoint, WeaponType.ASM)
            waypoint.tasks.append(OptFormation.trail_open())
            self.add_strike_tasks(waypoint, WeaponType.GuidedBombs)

        waypoint.tasks.append(OptFormation.ww2_bomber_element_close())
        if (
            bomber
            or bomber_guided
            or isinstance(self.package.target, MotorpoolGroundObject)
        ):
            self.add_bombing_tasks(waypoint)
        else:
            self.add_strike_tasks(waypoint, WeaponType.Bombs)
        waypoint.tasks.append(OptFormation.finger_four_open())
        self.register_special_ingress_points()

    def add_moab_task(self, waypoint: MovingPoint) -> None:
        """Use one normal bombing pass without the generic jet-speed override."""
        targets = self.waypoint.targets
        if isinstance(self.package.target, MotorpoolGroundObject):
            targets = self.package.target.strike_targets
        if not targets:
            return

        center: Point = copy.copy(targets[0].position)
        for target in targets[1:]:
            center += target.position
        center /= len(targets)
        waypoint.tasks.append(
            Bombing(
                center,
                weapon_type=WeaponType.Auto,
                expend=Expend.All,
                altitude=waypoint.alt,
            )
        )

    def add_bombing_tasks(self, waypoint: MovingPoint) -> None:
        targets = self.waypoint.targets
        if isinstance(self.package.target, MotorpoolGroundObject):
            # The motorpool is a live cache reconciled from the current reserve;
            # re-derive the units at ingress so the tasks match what actually
            # rendered. Mission spec: one bomb task per parked unit (an empty
            # reserve adds nothing), not a single centroid task.
            targets = self.package.target.strike_targets
            if targets:
                self.add_bombing_task_per_target(waypoint, targets, WeaponType.Bombs)
            return
        if not targets:
            return

        center: Point = copy.copy(targets[0].position)
        for target in targets[1:]:
            center += target.position
        center /= len(targets)
        bombing: Union[CarpetBombing, Bombing]
        if self.group.task == "Ground Attack":
            spread = max(
                center.distance_to_point(target.position) for target in targets
            )
            carpet_length = min(max(2 * spread, MIN_CARPET_LENGTH), MAX_CARPET_LENGTH)
            bombing = CarpetBombing(
                center,
                weapon_type=WeaponType.Bombs,
                expend=Expend.All,
                carpet_length=carpet_length,
                altitude=waypoint.alt,
            )
        else:
            bombing = Bombing(
                center,
                weapon_type=WeaponType.Bombs,
                expend=Expend.All,
                group_attack=True,
                altitude=waypoint.alt,
            )
        waypoint.tasks.append(bombing)

    def add_strike_tasks(
        self, waypoint: MovingPoint, weapon_type: WeaponType = WeaponType.Auto
    ) -> None:
        if self.waypoint.targets:
            self.add_bombing_task_per_target(
                waypoint, self.waypoint.targets, weapon_type
            )

        # A Strike Eagle can have custom points even after the site is empty.
        if not self._special_wpts_injected:
            self.register_special_strike_points(self.waypoint.targets)
            if self.group.units[0].unit_type == F_15ESE:
                self.register_special_strike_points(self.flight.custom_targets, 2)
            self._special_wpts_injected = True

    def add_bombing_task_per_target(
        self,
        waypoint: MovingPoint,
        targets: Sequence[Any],
        weapon_type: WeaponType,
    ) -> None:
        """Add one Bombing task per target, sizing the expenditure per task.

        The expend per target is scaled by the aircraft-to-target ratio so a
        package does not dump its whole payload on the first task: with at
        least one aircraft per target each aircraft expends everything per
        target, and progressively less as targets outnumber aircraft.
        """
        bomber = self.group.units[0].unit_type in [B_1B, B_52H]
        ratio = len(self.group.units) / len(targets)
        for target in targets:
            bombing = Bombing(target.position, weapon_type=weapon_type)
            # If there is only one target, drop all ordnance in one pass with group attack.
            if len(targets) == 1:
                bombing.params["expend"] = Expend.All.value
                bombing.params["groupAttack"] = True
            elif ratio >= 1:
                # #TGTs > 1 & #AC >= #TGTs => each AC drops entire payload per TGT
                bombing.params["expend"] = Expend.All.value
            elif 1 > ratio >= 0.5:
                # #TGTs > 1 & 2 * #AC >= #TGTs => each AC drops half payload per TGT
                bombing.params["expend"] = Expend.Half.value
            elif 0.5 > ratio >= 0.25:
                # #TGTs > 1 & 4 * #AC >= #TGTs => each AC drops quarter payload per TGT
                bombing.params["expend"] = Expend.Quarter.value
            elif 0.25 > ratio >= (1.0 / 6) and bomber:
                # #TGTs > 1 & 4 * #AC < #TGTs & bomber => each AC drops 4 bombs per TGT
                bombing.params["expend"] = Expend.Four.value
            elif bomber:
                # #TGTs > 1 & 6 * #AC < #TGTs & bomber => each AC drops 2 bombs per TGT
                bombing.params["expend"] = Expend.Two.value
            # else => Auto QTY

            waypoint.tasks.append(bombing)

            waypoint.speed = mach(0.85, meters(waypoint.alt)).meters_per_second
