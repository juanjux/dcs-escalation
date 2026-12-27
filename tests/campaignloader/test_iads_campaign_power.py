"""Every potential land IADS consumer starts with a friendly power supply."""

from pathlib import Path

import pytest
from dcs.mapping import Point

from game.campaignloader.campaign import Campaign
from game.theater.iadsnetwork.iadsrole import IadsRole
from game.theater.player import Player

CAMPAIGNS = sorted(Path("resources/campaigns").glob("*.yaml"))
CONSUMERS = (
    "long_range_sams",
    "medium_range_sams",
    "short_range_sams",
    "aaa",
    "ewrs",
    "iads_command_center",
    "iads_connection_node",
)


@pytest.mark.parametrize("path", CAMPAIGNS, ids=lambda path: path.stem)
def test_all_potential_iads_sites_have_initial_friendly_power(path: Path) -> None:
    campaign = Campaign.from_file(path)
    if not campaign.advanced_iads:
        return
    theater = campaign.load_theater(True)
    power: list[tuple[Player, Point]] = [
        (cp.starting_coalition, point)
        for cp in theater.controlpoints
        for point in cp.preset_locations.iads_power_source
    ]
    power.extend(
        (cp.starting_coalition, scenery.position)
        for cp in theater.controlpoints
        for scenery in cp.preset_locations.scenery
        if IadsRole.for_category(scenery.category) is IadsRole.POWER_SOURCE
    )
    scenery_power = {
        site.zone_def.name: cp
        for cp in theater.controlpoints
        for site in cp.preset_locations.scenery
        if IadsRole.for_category(site.category) is IadsRole.POWER_SOURCE
    }
    for cp in theater.controlpoints:
        for point in cp.preset_locations.iads_power_source:
            # A scenery installation and its marker can share a name at one
            # base. Separate bases must never compete for the same network key.
            assert scenery_power.get(point.original_name, cp) is cp
            if point.original_name.startswith("Local generator "):
                assert cp.starting_coalition.is_neutral
                assert point.original_name == f"Local generator {cp.name}"
                assert theater.is_on_land(point, ignore_exclusion=True)
            if " IADS Power " in point.original_name:
                assert theater.is_on_land(
                    point, ignore_exclusion=True
                ), point.original_name
    missing = []
    # Ownership inversion preserves these same-side distances. Checking every
    # marker also covers random group choices, including ones without generators.
    for cp in theater.controlpoints:
        consumers = [
            (point.original_name, point)
            for kind in CONSUMERS
            for point in getattr(cp.preset_locations, kind)
        ]
        consumers.extend(
            (scenery.zone_def.name, scenery.position)
            for scenery in cp.preset_locations.scenery
            if IadsRole.for_category(scenery.category)
            in (IadsRole.COMMAND_CENTER, IadsRole.CONNECTION_NODE)
        )
        for name, position in consumers:
            if not any(
                # Neutral sites have no owner yet. A site with no supply in
                # range even after capturing the whole region is stranded.
                (cp.starting_coalition.is_neutral or side is cp.starting_coalition)
                and position.distance_to_point(source)
                <= IadsRole.POWER_SOURCE.connection_range().meters
                for side, source in power
            ):
                missing.append(name)
    assert not missing, f"{path.name}: missing initial power for {missing}"


def test_severomorsk_bases_share_power_but_keep_local_supplies_after_capture() -> None:
    campaign = Campaign.from_file(Path("resources/campaigns/the_anvil_of_war.yaml"))
    theater = campaign.load_theater(True)
    bases = [theater.control_point_named(f"Severomorsk-{n}") for n in (1, 3)]
    supplies = []
    for cp in bases:
        (plant,) = cp.preset_locations.iads_power_source
        supplies.append(plant)
        assert theater.is_on_land(plant, ignore_exclusion=True)
    # Both supplies reach both bases while allied. After a capture each base
    # retains its own plant, including the outlying early warning site.
    for cp in bases:
        for kind in CONSUMERS:
            for marker in getattr(cp.preset_locations, kind):
                for plant in supplies:
                    assert (
                        marker.distance_to_point(plant)
                        <= IadsRole.POWER_SOURCE.connection_range().meters
                    ), marker.original_name
