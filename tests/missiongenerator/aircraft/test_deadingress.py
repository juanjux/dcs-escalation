from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4
from zipfile import ZipFile

import pytest
import yaml
from dcs import Mission, Point, lua
from dcs.planes import FA_18C_hornet, F_15ESE, F_16C_50
from dcs.task import WeaponType
from dcs.terrain import Caucasus
from dcs.unit import Static
from dcs.vehicles import AirDefence

from game.data.units import UnitClass
from game.missiongenerator.aircraft.waypoints.deadingress import DeadIngressBuilder
from game.missiongenerator.missiondata import MissionData
from game.theater import TheaterGroundObject


def support_pod_clsids() -> list[str]:
    families = (
        "aaq-13 aar-45 acmi akg-datalink alq-81 alq-131 alq-167 apk-9 aso-2 "
        "aww-13 axq-14 boz-107 d704 f111-elint f22-irst fantasmagoria fpr "
        "gripen-elint gripen-ews39 hts kb kg-600 kopyo l265 legion mercury "
        "phimat pobit-chute sap-518 shpil-2 strike-camera t220 tangazh tarps "
        "travel u22 vinten"
    ).split()
    return [
        clsid
        for family in families
        for clsid in yaml.safe_load(
            Path(f"resources/weapons/pods/{family}.yaml").read_text(encoding="utf-8")
        )["clsids"]
    ]


@pytest.mark.parametrize("pod", support_pod_clsids())
def test_equipment_pods_keep_component_guided_dead_tasking(pod: str) -> None:
    builder: Any = object.__new__(DeadIngressBuilder)
    builder.group = SimpleNamespace(
        units=[SimpleNamespace(pylons={1: {"CLSID": "{GBU-31}"}, 2: {"CLSID": pod}})]
    )
    assert builder._uses_component_tasks()
    assert builder._guided_weapon_counts() == [1]


@pytest.mark.parametrize(
    "other_store",
    [
        "{B06DD79A-F21E-4EB9-BD9D-AB3844618C93}",
        "LAU_117_AGM_65G",
        "{SU30_SAAW}",
        "oh-58-brauning",
        "unknown-pod",
    ],
)
def test_support_pods_do_not_hide_mixed_or_unknown_attack_stores(
    other_store: str,
) -> None:
    builder: Any = object.__new__(DeadIngressBuilder)
    builder.group = SimpleNamespace(
        units=[
            SimpleNamespace(
                pylons={
                    1: {"CLSID": "{GBU-31}"},
                    2: {"CLSID": "{F-15E_AAQ-13_LANTIRN}"},
                    3: {"CLSID": other_store},
                }
            )
        ]
    )
    assert not builder._uses_component_tasks()


@pytest.mark.parametrize(
    ("stores", "use_components"),
    [
        (("{BRU55_2*AGM-154C}",), True),
        (("{GBU-31}",), True),
        (("{8_x_AGM_86C}",), True),
        (("LAU_117_AGM_65G",), False),
        (("{BRU55_2*AGM-154C}", "{B06DD79A-F21E-4EB9-BD9D-AB3844618C93}"), False),
        (("{BRU55_2*AGM-154C}", "LAU_117_AGM_65G"), False),
        (("{BRU55_2*AGM-154C}", "unknown-pod"), False),
    ],
)
def test_dead_exports_component_tasks_for_gps_stores(
    tmp_path: Path, stores: tuple[str, ...], use_components: bool
) -> None:
    terrain = Caucasus()
    mission = Mission(terrain)
    departure = Point(0, 0, terrain)
    battery = mission.vehicle_group(
        mission.country("Russia"),
        "Battery",
        AirDefence.Tor_9A331,
        Point(100, 200, terrain),
    )
    flight = mission.flight_group_inflight(
        mission.country("USA"), "DEAD", FA_18C_hornet, departure, 1000
    )
    flight.units[0].pylons = {
        i: {"CLSID": clsid}
        for i, clsid in enumerate(
            ("{5CE2FF2A-645A-4197-B48D-8720AC69394F}", "{FPU_8A_FUEL_TANK}", *stores),
            start=1,
        )
    }
    ingress = flight.add_waypoint(departure, 1000)
    builder: Any = object.__new__(DeadIngressBuilder)
    target = MagicMock(spec=TheaterGroundObject)
    target.id = uuid4()
    target.groups = [
        SimpleNamespace(
            group_name=battery.name,
            units=[
                SimpleNamespace(
                    unit_name=battery.units[0].name, alive=True, unit_type=None
                )
            ],
        )
    ]
    target.position = Point(300, 400, terrain)
    builder.package = SimpleNamespace(target=target)
    builder.group = flight
    builder.mission = mission
    builder.mission_data = MissionData()
    builder.waypoint = SimpleNamespace(targets=[])
    builder.register_special_ingress_points = MagicMock()
    builder.add_tasks(ingress)

    path = tmp_path / "dead.miz"
    mission.save(str(path))
    with ZipFile(path) as miz:
        data = lua.loads(miz.read("mission").decode("utf-8"))["mission"]
    country = data["coalition"]["blue"]["country"]
    exported = next(c for c in country.values() if c["name"] == "USA")
    tasks = exported["plane"]["group"][1]["route"]["points"][2]["task"]["params"][
        "tasks"
    ].values()
    attack_tasks = [
        task for task in tasks if task["id"] in {"AttackUnit", "AttackGroup"}
    ]
    expected_task = "AttackUnit" if use_components else "AttackGroup"
    assert [task["id"] for task in attack_tasks] == [expected_task] * (
        1 if use_components else 4
    )
    params = [task["params"] for task in attack_tasks]
    if use_components:
        assert params[0]["unitId"] == battery.units[0].id
        assert params[0]["expend"] == "All"
        assert params[0]["groupAttack"] is True
        assert params[0]["attackQtyLimit"] and params[0]["attackQty"] == 1
        assert params[0]["weaponType"] == WeaponType.Guided.value
        return
    assert [task["weaponType"] for task in params] == [
        WeaponType.ARM.value,
        WeaponType.ASM.value,
        WeaponType.GuidedBombs.value,
        WeaponType.Unguided.value,
    ]
    assert [task["expend"] for task in params] == ["All", "All", "Auto", "All"]
    assert [task["groupAttack"] for task in params] == [True, True, False, False]
    assert [task["altitudeEnabled"] for task in params] == [True, True, True, False]
    assert [task["directionEnabled"] for task in params] == [False, False, False, True]
    assert [task["attackQtyLimit"] for task in params] == [False, False, False, True]
    assert all(task["groupId"] == battery.id for task in params)


@pytest.mark.parametrize("aircraft_count", [1, 2, 4])
@pytest.mark.parametrize("component_count", [2, 4, 9])
def test_f15e_jsow_distribution_with_both_lantirn_pods(
    tmp_path: Path, aircraft_count: int, component_count: int
) -> None:
    terrain = Caucasus()
    mission = Mission(terrain)
    battery = mission.vehicle_group(
        mission.country("Russia"),
        "Battery",
        AirDefence.Tor_9A331,
        Point(100, 200, terrain),
        group_size=component_count,
    )
    target = MagicMock(spec=TheaterGroundObject)
    target.id = uuid4()
    target.groups = [
        SimpleNamespace(
            group_name=battery.name,
            units=[
                SimpleNamespace(unit_name=unit.name, alive=True, unit_type=None)
                for unit in battery.units
            ],
        )
    ]
    flight = mission.flight_group_inflight(
        mission.country("USA"),
        "DEAD",
        F_15ESE,
        Point(0, 0, terrain),
        6400,
        group_size=aircraft_count,
    )
    # Full exported F-15E payload, including navigation, targeting and fuel pods.
    pylons = {
        1: "{40EF17B7-F508-45de-8566-6FFECC0C1AB8}",
        2: "{AGM-154A}",
        3: "{6CEB49FC-DED8-4DED-B053-E1F033FF72D3}",
        4: "{AGM-154A}",
        7: "{F-15E_AAQ-14_LANTIRN}",
        8: "{F15E_EXTTANK}",
        9: "{F-15E_AAQ-13_LANTIRN}",
        12: "{AGM-154A}",
        13: "{6CEB49FC-DED8-4DED-B053-E1F033FF72D3}",
        14: "{AGM-154A}",
        15: "{40EF17B7-F508-45de-8566-6FFECC0C1AB8}",
    }
    for unit in flight.units:
        unit.pylons = {number: {"CLSID": clsid} for number, clsid in pylons.items()}
    builder: Any = object.__new__(DeadIngressBuilder)
    builder.package = SimpleNamespace(target=target)
    builder.group = flight
    builder.mission = mission
    builder.mission_data = MissionData()
    builder.waypoint = SimpleNamespace(targets=[])
    builder.register_special_ingress_points = MagicMock()
    builder.add_tasks(flight.add_waypoint(Point(0, 0, terrain), 6400))

    path = tmp_path / "f15e-dead.miz"
    mission.save(str(path))
    with ZipFile(path) as archive:
        saved = lua.loads(archive.read("mission").decode())["mission"]
    country = next(
        value
        for value in saved["coalition"]["blue"]["country"].values()
        if "plane" in value
    )
    exported = next(iter(country["plane"]["group"].values()))
    tasks = exported["route"]["points"][2]["task"]["params"]["tasks"].values()
    attacks = [task for task in tasks if task["id"] in {"AttackUnit", "AttackGroup"}]
    assert all(task["id"] == "AttackUnit" for task in attacks)
    quantities = {"One": 1, "Two": 2, "Four": 4}
    shared = component_count <= 4
    assert all(task["params"]["groupAttack"] is shared for task in attacks)
    assert (
        sum(quantities[task["params"]["expend"]] for task in attacks)
        * (aircraft_count if shared else 1)
        == aircraft_count * 4
    )
    actual: Counter[int] = Counter()
    for task in attacks:
        actual[task["params"]["unitId"]] += quantities[task["params"]["expend"]]
    if component_count == 2:
        assert actual == {unit.id: 2 for unit in battery.units}
    elif component_count == 4:
        assert actual == {unit.id: 1 for unit in battery.units}
    else:
        assert set(actual) == {
            unit.id for unit in battery.units[: min(aircraft_count * 4, 9)]
        }
        assert max(actual.values()) <= 2
    assert builder.mission_data.dead_target_offsets[target.id] == aircraft_count * 4


@pytest.mark.parametrize("all_destroyed", [False, True])
def test_dead_shares_weighted_components_between_packages(
    tmp_path: Path, all_destroyed: bool
) -> None:
    terrain = Caucasus()
    mission = Mission(terrain)
    battery = mission.vehicle_group(
        mission.country("Russia"),
        "Battery",
        AirDefence.Tor_9A331,
        Point(100, 200, terrain),
        group_size=10,
    )
    # Deliberately put launchers before the radars in the exported group.
    roles = [UnitClass.LAUNCHER] * 6 + [
        UnitClass.COMMAND_POST,
        UnitClass.TRACK_RADAR,
        UnitClass.SEARCH_RADAR,
        UnitClass.UNKNOWN,
    ]
    target = MagicMock(spec=TheaterGroundObject)
    target.id = uuid4()
    target.groups = [
        SimpleNamespace(
            group_name=battery.name,
            units=[
                SimpleNamespace(
                    unit_name=unit.name,
                    alive=i != 9 and not all_destroyed,
                    unit_type=SimpleNamespace(unit_class=role),
                )
                for i, (unit, role) in enumerate(zip(battery.units, roles))
            ],
        )
    ]
    # A missing export must consume no assignment, even if alive in the save.
    target.groups[0].units.append(
        SimpleNamespace(unit_name="Missing SR", alive=True, unit_type=None)
    )
    shared = MissionData()
    for i, store in enumerate(("{BRU55_2*AGM-154C}", "{BRU57_2*AGM-154A}")):
        flight = mission.flight_group_inflight(
            mission.country("USA"),
            f"DEAD {i}",
            F_16C_50 if i else FA_18C_hornet,
            Point(0, 0, terrain),
            6000,
            group_size=4,
        )
        for unit in flight.units:
            unit.pylons = {3: {"CLSID": store}}
        builder: Any = object.__new__(DeadIngressBuilder)
        builder.package = SimpleNamespace(target=target)
        builder.group = flight
        builder.mission = mission
        builder.mission_data = shared
        builder.waypoint = SimpleNamespace(targets=[])
        builder.register_special_ingress_points = MagicMock()
        builder.add_tasks(flight.add_waypoint(Point(0, 0, terrain), 6000))

    path = tmp_path / "dead-distribution.miz"
    mission.save(str(path))
    with ZipFile(path) as miz:
        data = lua.loads(miz.read("mission").decode())["mission"]
    country = next(
        c for c in data["coalition"]["blue"]["country"].values() if c["name"] == "USA"
    )
    flights = country["plane"]["group"].values()
    actual = [
        task["params"]["unitId"]
        for flight in flights
        for task in flight["route"]["points"][2]["task"]["params"]["tasks"].values()
        if task["id"] == "AttackUnit"
    ]
    first = [8, 7, 6, 0, 1, 2, 3, 4]
    second = [3, 4, 5, 8, 7, 6, 0, 1]
    expected = [battery.units[i].id for i in first + second]
    assert actual == ([] if all_destroyed else expected)
    assert shared.dead_target_offsets == ({} if all_destroyed else {target.id: 16})


@pytest.mark.parametrize("budget", [1, 2, 3, 4, 5, 6, 8, 11, 16, 24])
@pytest.mark.parametrize("limit", [1, 2, 4])
def test_salvos_cover_components_and_preserve_the_weapon_budget(
    budget: int, limit: int
) -> None:
    # Search and tracking radars have two entries, with C2 and launchers after them.
    salvos = list(DeadIngressBuilder._salvos([0, 0, 1, 1, 2, 3, 4], budget, limit))
    assert sum(sum(salvo.values()) for salvo in salvos) == budget
    assert all(
        quantity in {1, 2, 4} and quantity <= limit
        for salvo in salvos
        for quantity in salvo.values()
    )
    assert list(salvos[0]) == list(range(min(budget, 5)))
    if budget >= 5:
        assert set(salvos[0]) == set(range(5))
        assert salvos[0][0] >= salvos[0][2]


def test_component_export_uses_coordinates_for_static_objects() -> None:
    terrain = Caucasus()
    component = Static(123, "Static component", "Sandbox", terrain)
    component.position = Point(100, 200, terrain)
    target = SimpleNamespace(
        id=uuid4(),
        groups=[
            SimpleNamespace(
                group_name="Static group",
                units=[
                    SimpleNamespace(
                        unit_name=component.name, alive=True, unit_type=None
                    )
                ],
            )
        ],
    )
    builder: Any = object.__new__(DeadIngressBuilder)
    builder.mission = SimpleNamespace(
        find_group=lambda _: SimpleNamespace(units=[component])
    )
    builder.group = SimpleNamespace(
        units=[SimpleNamespace(pylons={1: {"CLSID": "{GBU-31}"}})]
    )
    builder.mission_data = MissionData()
    waypoint = SimpleNamespace(alt=6000, tasks=[])
    builder._add_component_tasks(waypoint, target)
    assert len(waypoint.tasks) == 1
    task = waypoint.tasks[0]
    assert task.id == "Bombing"
    assert (task.params["x"], task.params["y"]) == (100, 200)
    assert "unitId" not in task.params


def test_mixed_payload_counts_disable_shared_salvos() -> None:
    terrain = Caucasus()
    mission = Mission(terrain)
    battery = mission.vehicle_group(
        mission.country("Russia"),
        "Battery",
        AirDefence.Tor_9A331,
        Point(100, 200, terrain),
        group_size=2,
    )
    builder: Any = object.__new__(DeadIngressBuilder)
    builder.mission = mission
    builder.mission_data = MissionData()
    builder.group = SimpleNamespace(
        units=[
            SimpleNamespace(pylons={i: {"CLSID": "{GBU-31}"} for i in range(count)})
            for count in (4, 2, 0)
        ]
    )
    target = SimpleNamespace(
        id=uuid4(),
        groups=[
            SimpleNamespace(
                group_name=battery.name,
                units=[
                    SimpleNamespace(unit_name=unit.name, alive=True, unit_type=None)
                    for unit in battery.units
                ],
            )
        ],
    )
    waypoint = SimpleNamespace(alt=6000, tasks=[])
    builder._add_component_tasks(waypoint, target)
    assert builder._guided_weapon_counts() == [4, 2, 0]
    assert len(waypoint.tasks) == 6
    assert all(
        task.id == "AttackUnit" and not task.params["groupAttack"]
        for task in waypoint.tasks
    )
    assert all(task.params["expend"] == "One" for task in waypoint.tasks)
    assert {task.params["unitId"] for task in waypoint.tasks} == {
        unit.id for unit in battery.units
    }
