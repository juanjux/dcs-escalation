"""Known CAS threats can outrank the native area search without changing its zone."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from dcs import Point
from dcs.point import MovingPoint
from dcs.task import EngageTargets, EngageTargetsInZone
from dcs.terrain import Caucasus

from game.ato.flightplans.cas import CasFlightPlan
from game.missiongenerator.aircraft.waypoints.casingress import CasIngressBuilder
from game.settings import Settings
from game.utils import nautical_miles


@pytest.mark.parametrize("realistic_cas", [False, True])
@pytest.mark.parametrize("has_patrol", [False, True])
@pytest.mark.parametrize("clients", [0, 1])
def test_cas_search_priority_uses_the_same_native_engagement_limits(
    realistic_cas: bool, has_patrol: bool, clients: int
) -> None:
    terrain = Caucasus()
    settings = Settings()
    settings.plugins["realisticcas"] = realistic_cas
    plan: Any = SimpleNamespace()
    if has_patrol:
        plan = MagicMock(spec=CasFlightPlan)
        plan.layout = SimpleNamespace(
            patrol_start=SimpleNamespace(position=Point(100, 200, terrain)),
            patrol_end=SimpleNamespace(position=Point(300, 400, terrain)),
        )
        plan.engagement_distance = nautical_miles(5)
    builder: Any = object.__new__(CasIngressBuilder)
    builder.register_special_ingress_points = MagicMock()
    builder.flight = SimpleNamespace(
        flight_plan=plan,
        client_count=clients,
        coalition=SimpleNamespace(game=SimpleNamespace(settings=settings)),
    )
    waypoint = MovingPoint(Point(0, 0, terrain))
    builder.add_tasks(waypoint)
    (task,) = waypoint.tasks
    assert task.params["priority"] == (2 if realistic_cas and clients == 0 else 0)
    if has_patrol:
        assert isinstance(task, EngageTargetsInZone)
        assert (task.params["x"], task.params["y"]) == (200, 300)
        assert task.params["zoneRadius"] == 9260
    else:
        assert isinstance(task, EngageTargets)
        assert task.params["maxDistEnabled"]
        assert task.params["maxDist"] == int(
            nautical_miles(settings.cas_engagement_range_distance).meters
        )
