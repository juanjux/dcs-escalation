from math import inf, nextafter
from unittest.mock import Mock

from dcs import Mission, Point
from dcs.ships import CVN_71, CVN_73

from game.ato import FlightType, Package
from game.db import Database
from game.missiongenerator.aircraft.aircraftbehavior import AircraftBehavior
from game.missiongenerator.missiondata import CarrierInfo, MissionData
from game.radio.radios import MHz
from game.radio.tacan import TacanBand, TacanChannel
from game.theater import Carrier, Player


def test_recovery_uses_the_carrier_identity_when_positions_differ() -> None:
    mission = Mission()
    country = mission.country("USA")
    base_position = Point(10000, 20000, mission.terrain)
    ship_position = Point(
        base_position.x, nextafter(base_position.y, inf), mission.terrain
    )
    target = Carrier("Recovery carrier", base_position, Mock(), Player.BLUE)
    other = Carrier("Other carrier", base_position, Mock(), Player.BLUE)
    recovery_group = mission.ship_group(country, target.name, CVN_73, ship_position)
    other_group = mission.ship_group(country, other.name, CVN_71, base_position)
    carriers = [
        CarrierInfo(
            group_name=group.name,
            unit_name=group.units[0].name,
            callsign="CVN",
            freq=MHz(127),
            blue=Player.BLUE,
            control_point_id=cp.id,
            tacan=TacanChannel(74, TacanBand.X),
            icls_channel=None,
            link4_freq=None,
            ship_group=group,
        )
        for cp, group in [(other, other_group), (target, recovery_group)]
    ]
    behavior = AircraftBehavior(FlightType.RECOVERY, MissionData(carriers=carriers))
    package = Package(target, Database())

    assert recovery_group.position != package.target.position
    assert other_group.position == package.target.position
    assert behavior._get_carrier_group(package) is recovery_group
