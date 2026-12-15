from dcs.point import MovingPoint
from dcs.task import RefuelingTaskAction, ControlledTask

from .pydcswaypointbuilder import PydcsWaypointBuilder

#: Refuel until every unit is at least this full, then break off. Relative to
#: INTERNAL capacity, which is what ``Unit.getFuel`` reports -- a flight still
#: carrying a drop tank reads above 1.0 and so is never sent to the tanker.
TOPPED_OFF = 0.5


class RefuelPointBuilder(PydcsWaypointBuilder):
    def add_tasks(self, waypoint: MovingPoint) -> None:
        early = self.waypoint is getattr(
            self.flight.flight_plan.layout, "pre_push_refuel", None
        )
        # Despawning at the arrival point must not remove an earlier tanker stop.
        refuel = ControlledTask(RefuelingTaskAction())
        # A stop condition alone also lets aircraft below 20% fuel start refuelling.
        refuel.stop_if_lua_predicate(
            self._get_lua_predicate(0.9 if early else TOPPED_OFF)
        )
        waypoint.add_task(refuel)
        return super().add_tasks(waypoint)

    def _get_lua_predicate(self, fuel_level: float) -> str:
        return f"""
            local group = Group.getByName('{self.group.name}')
            if group == nil then return true end
            local okfuel = true
            for i, unitObject in pairs(group:getUnits()) do
                if Unit.getFuel(unitObject) < {fuel_level} then okfuel = false; break end
            end
            return okfuel
            """
