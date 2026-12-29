import json
from pathlib import Path

from dcs.point import MovingPoint
from dcs.task import Land, RunScript

from game.ato.flighttype import FlightType
from game.spies.air import AgentZone, radius_nm
from game.utils import feet, nautical_miles

from .pydcswaypointbuilder import PydcsWaypointBuilder


class LandingZoneBuilder(PydcsWaypointBuilder):
    def build(self) -> MovingPoint:
        waypoint = super().build()
        settings = self.flight.coalition.game.settings
        combat_land = settings.use_ai_combat_landing
        zone = self.package.target
        if (
            self.flight.flight_type is FlightType.AGENT_EXFILTRATION
            and not self.flight.client_count
            and isinstance(zone, AgentZone)
        ):
            # Fly over the smoke at cruise height. The DCS script picks a
            # nearby touchdown point using the actual terrain.
            if waypoint.alt == 0:
                waypoint.alt = max(1, round(feet(settings.heli_cruise_alt_agl).meters))
                waypoint.alt_type = "RADIO"
            landing_script = Path("resources/plugins/base/agent_landing.lua").read_text(
                encoding="utf-8"
            )
            group = json.dumps(str(self.group.name), ensure_ascii=False)
            radius = nautical_miles(radius_nm(recovery=True)).meters
            waypoint.add_task(
                RunScript(
                    landing_script
                    + f"\nlandAgent({group}, {waypoint.position.x}, {waypoint.position.y}, "
                    f"{zone.center.x}, {zone.center.y}, {radius}, {json.dumps(combat_land)})"
                )
            )
            return waypoint

        # Keep cargo flights clear of the static ammo depot.
        landing_point = waypoint.position.random_point_within(30, 20)
        waypoint.add_task(Land(landing_point, duration=30, combat_landing=combat_land))
        if waypoint.name == "DROPOFFZONE":
            script = RunScript(
                f'trigger.action.setUserFlag("split-{id(self.package)}", true)'
            )
            waypoint.tasks.append(script)
        return waypoint
