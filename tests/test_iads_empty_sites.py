"""Empty emplacements retain inactive IADS links without spawning equipment."""

from types import SimpleNamespace
from typing import Any

import pytest
from dcs import Point
from dcs.terrain import Caucasus

from game.data.groups import GroupTask
from game.server.iadsnetwork.models import IadsConnectionJs
from game.sim.gameupdateevents import GameUpdateEvents
from game.settings import Settings
from game.theater.iadsnetwork.iadsexplain import describe
from game.theater.iadsnetwork.iadsnetwork import IadsNetwork
from game.theater.iadsnetwork.iadsrole import IadsRole
from game.theater.iadsnetwork.iadsstate import IadsState
from game.theater.player import Player
from game.theater.presetlocation import PresetLocation
from game.theater.theatergroundobject import IadsBuildingGroundObject, SamGroundObject
from game.theater.theatergroup import IadsGroundGroup
from tests.test_iads_state import _unit
from tests.test_iads_automatic_topology import site as powered_site


def site(name: str, category: str = "aa", x: float = 0) -> Any:
    cp: Any = SimpleNamespace(captured=Player.RED, coalition=None)
    cp.is_friendly = lambda player: player == cp.captured
    if category in ("comms", "commandcenter"):
        return IadsBuildingGroundObject(
            name,
            category,
            PresetLocation(name, Point(x, 0, Caucasus())),
            cp,
            GroupTask.COMMS,
        )
    obj = SamGroundObject(
        name, PresetLocation(name, Point(x, 0, Caucasus())), cp, GroupTask.LORAD
    )
    obj.category = category
    return obj


def deploy(obj: Any, role: IadsRole = IadsRole.SAM) -> None:
    unit = _unit()
    unit.unit_name = obj.name
    unit.is_static = role.is_comms_or_power
    group = IadsGroundGroup(1, obj.name, obj.position, [unit], obj)
    group.iads_role = role
    obj.groups = [group]


@pytest.mark.parametrize("configured", [True, False])
def test_capture_keeps_links_and_redeployment_reactivates(configured: bool) -> None:
    sam, tower = site("BATTERY"), site("TOWER", "comms", 1000)
    # The battery reaches command through the tower, but not directly.
    command = site("COMMAND", "commandcenter", 28_000)
    power = powered_site("POWER", IadsRole.POWER_SOURCE)
    settings = Settings()
    settings.set_plugin_option("skynetiads.commsRangeNm", 15)
    for obj in (sam, tower, command):
        obj.control_point.coalition = SimpleNamespace(
            game=SimpleNamespace(settings=settings)
        )
    deploy(sam)
    deploy(tower, IadsRole.CONNECTION_NODE)
    deploy(command, IadsRole.COMMAND_CENTER)
    network = IadsNetwork(True, [{"BATTERY": ["TOWER"]}] if configured else [])
    network.initialize_network(iter([sam, tower, command, power]))
    old_node = network.node_for_tgo(sam)
    assert old_node is not None
    assert IadsConnectionJs.connections_for_node(old_node, network)[0].active

    # Capture clears mobile units but retains the site's infrastructure.
    sam.clear()
    sam.control_point.captured = tower.control_point.captured = Player.BLUE
    command.control_point.captured = Player.BLUE
    power.control_point.captured = Player.BLUE
    events = GameUpdateEvents()
    network.update_tgo(sam, events)
    node = network.node_for_tgo(sam)
    assert node is not None and node.is_empty_site
    assert not sam.groups
    assert node in events.updated_iads
    links = [
        link
        for link in IadsConnectionJs.connections_for_node(node, network)
        if not link.is_power
    ]
    assert len(links) == 1 and not links[0].active and links[0].blue
    assert links[0].connected == tower.id
    status = network.state_map.status_for(sam)
    assert status is not None and status.state is IadsState.DESTROYED
    assert "Empty site" in status.reason
    picture = describe(sam, network)
    assert picture.off is None
    tower_link = next(link for link in picture.gets if link.title == "TOWER")
    assert tower_link.chip == "INACTIVE"
    assert describe(tower, network).gives[0].places[0].objective is sam
    assert not network.renew_stale_nodes()
    fake_game: Any = SimpleNamespace(
        iads_considerate_culling=lambda obj: False, skynet_culled=lambda obj: False
    )
    tower.control_point.coalition = SimpleNamespace(player=Player.BLUE)
    command.control_point.coalition = SimpleNamespace(player=Player.BLUE)
    power.control_point.coalition = SimpleNamespace(player=Player.BLUE)
    assert all(
        node.iads_role
        in (IadsRole.CONNECTION_NODE, IadsRole.COMMAND_CENTER, IadsRole.POWER_SOURCE)
        for node in network.skynet_nodes(fake_game)
    )

    deploy(sam)
    network.update_tgo(sam, GameUpdateEvents())
    node = network.node_for_tgo(sam)
    assert node is not None and not node.is_empty_site
    assert len(network.nodes) == 4
    assert IadsConnectionJs.connections_for_node(node, network)[0].active


@pytest.mark.parametrize("category", ["aa", "ewr"])
def test_neutral_reservation_has_a_summary_without_an_iads_state(category: str) -> None:
    obj = site("BATTERY", category)
    obj.control_point.captured = Player.NEUTRAL
    network = IadsNetwork(True)
    network.initialize_network(iter([obj]))
    node = network.node_for_tgo(obj)
    assert node is not None and node.is_empty_site
    assert network.state_map.status_for(obj) is None

    for enabled in (True, False):
        picture = describe(obj, network, plugin_enabled=enabled)
        assert picture.verdict == "EMPTY"
        assert "No units" in picture.summary
        assert picture.links == ()

    obj.control_point.captured = Player.BLUE
    network.update_tgo(obj, GameUpdateEvents())
    assert describe(obj, network).status is not None


def test_neutral_site_with_equipment_is_not_reported_as_empty() -> None:
    obj = site("BATTERY")
    obj.control_point.captured = Player.NEUTRAL
    deploy(obj)
    network = IadsNetwork(True)
    network.initialize_network(iter([obj]))
    picture = describe(obj, network)
    assert picture.verdict == "NEUTRAL"
    assert "outside" in picture.summary
    assert picture.links == ()


@pytest.mark.parametrize("category", ["aa", "ewr"])
def test_existing_save_restores_empty_sites_once(category: str) -> None:
    sam, tower = site("BATTERY", category), site("TOWER", "comms", 1000)
    deploy(tower, IadsRole.CONNECTION_NODE)
    network = IadsNetwork(True, [{"BATTERY": ["TOWER"]}])
    network.ground_objects = {s.original_name: s for s in (sam, tower)}
    assert network.restore_empty_sites() == ["BATTERY"]
    node = network.nodes[0]
    connections = dict(node.connections)
    assert network.restore_empty_sites() == []
    assert node.connections == connections
    assert network.renew_stale_nodes() == []
    assert not sam.groups
    assert node.group.iads_role is (IadsRole.EWR if category == "ewr" else IadsRole.SAM)


def test_empty_site_does_not_draw_links_to_enemy_infrastructure() -> None:
    sam, tower = site("BATTERY"), site("TOWER", "comms", 1000)
    sam.control_point.captured = Player.BLUE
    deploy(tower, IadsRole.CONNECTION_NODE)
    network = IadsNetwork(True, [{"BATTERY": ["TOWER"]}])
    network.initialize_network(iter([sam, tower]))
    assert not IadsConnectionJs.connections_for_node(network.nodes[0], network)
    assert not describe(sam, network).gets


@pytest.mark.parametrize("advanced", [False, True])
def test_catalog_exclusions_apply_to_saved_and_new_groups(advanced: bool) -> None:
    from dcs.vehicles import AirDefence

    obj = powered_site("LOCAL", IadsRole.EWR)
    group = obj.groups[0]
    regular = powered_site("REGULAR", IadsRole.EWR)
    network = IadsNetwork(advanced)
    network.initialize_network(iter([obj, regular]))
    assert len(network.nodes) == 2
    group.units[0].type = AirDefence.SON_9
    network.initialize_network(iter([obj, regular]))
    assert [node.group for node in network.nodes] == [regular.groups[0]]
    assert network.node_for_tgo(obj) is None
    assert obj.groups == [group]
    group.iads_role = IadsRole.SAM
    assert network.node_for_tgo(obj) is not None
