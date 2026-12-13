import logging

from dcs.point import MovingPoint
from dcs.task import EngageTargets, OptFormation, Targets, OptROE

from game.ato.flightplans.sweep import SWEEP_RANGE_METERS, SweepFlightPlan
from .pydcswaypointbuilder import PydcsWaypointBuilder


class SweepIngressBuilder(PydcsWaypointBuilder):
    def add_tasks(self, waypoint: MovingPoint) -> None:
        self.register_special_ingress_points()
        if self.flight.count < 4:
            waypoint.tasks.append(OptFormation.line_abreast_open())
        else:
            waypoint.tasks.append(OptFormation.spread_four_open())

        waypoint.tasks.append(OptROE(value=OptROE.Values.OpenFireWeaponFree))

        if not isinstance(self.flight.flight_plan, SweepFlightPlan):
            flight_plan_type = self.flight.flight_plan.__class__.__name__
            logging.error(
                f"Cannot create sweep for {self.flight} because "
                f"{flight_plan_type} is not a sweep flight plan."
            )
            return

        waypoint.tasks.append(
            EngageTargets(
                max_distance=SWEEP_RANGE_METERS,
                targets=[
                    Targets.All.Air.Planes.Fighters,
                    Targets.All.Air.Planes.MultiroleFighters,
                ],
            )
        )
