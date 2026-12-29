from dcs.point import MovingPoint
from dcs.task import Land, RunScript

from game.ato.flightplans.airassault import AirAssaultFlightPlan
from game.ato.flighttype import AGENT_TASKS, FlightType
from game.ato.flightwaypointtype import FlightWaypointType
from game.missiongenerator.logisticsgenerator import ZONE_RADIUS
from game.missiongenerator.luaconfig import dump_config
from game.spies.air import AgentZone, radius_nm
from game.utils import feet, nautical_miles

from .pydcswaypointbuilder import PydcsWaypointBuilder


class LandingZoneBuilder(PydcsWaypointBuilder):
    def build(self) -> MovingPoint:
        waypoint = super().build()
        settings = self.flight.coalition.game.settings
        combat_land = settings.use_ai_combat_landing
        dropoff = self.waypoint.waypoint_type is FlightWaypointType.DROPOFF_ZONE
        split = f"split-{id(self.package)}"
        zone = self.package.target
        assault = self.flight.flight_type is FlightType.AIR_ASSAULT
        agent = self.flight.flight_type in AGENT_TASKS and isinstance(zone, AgentZone)
        if self.flight.is_helo and not self.flight.client_count and (assault or agent):
            # Approach at cruise height. DCS samples the terrain on arrival.
            if waypoint.alt == 0:
                waypoint.alt = max(1, round(feet(settings.heli_cruise_alt_agl).meters))
                waypoint.alt_type = "RADIO"

            center = waypoint.position
            radius = float(ZONE_RADIUS)
            if isinstance(zone, AgentZone):
                center = zone.center
                radius = nautical_miles(radius_nm(zone.recovery)).meters
            plan = {
                "name": str(self.group.name),
                "point": {"x": waypoint.position.x, "y": waypoint.position.y},
                "center": {"x": center.x, "y": center.y},
                "radius": radius,
                "combat": combat_land,
                "pickup": assault and not dropoff,
                "recover": self.flight.flight_type is FlightType.AGENT_EXFILTRATION,
                # CTLD checks each aircraft, so leave space for the wingmen.
                "margin": min(150, 50 * self.flight.count) if assault else 50,
            }
            if dropoff:
                plan["split"] = split
                flight_plan = self.flight.flight_plan
                if isinstance(flight_plan, AirAssaultFlightPlan):
                    plan["remain"] = flight_plan.layout.remain
                    target = flight_plan.layout.targets[0].position
                    plan["target"] = {
                        "x": target.x,
                        "y": target.y,
                        "radius": flight_plan.ctld_target_zone_radius.meters,
                    }
            waypoint.add_task(
                RunScript(f"EscalationLandHelicopter({dump_config(plan)})")
            )
            return waypoint

        # Keep cargo flights clear of the static ammo depot.
        landing_point = waypoint.position.random_point_within(30, 20)
        waypoint.add_task(Land(landing_point, duration=30, combat_landing=combat_land))
        if dropoff:
            waypoint.add_task(RunScript(f'trigger.action.setUserFlag("{split}", true)'))
        return waypoint
