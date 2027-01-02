"""What goes in an aircraft's data cartridge.

DCS 2.9.29 moved the Hornet's SA-page threat rings behind the cartridge: with none
loaded the page is blank however the units are flagged. What brings them back is one
switch -- mirror the mission's own threats -- measured on probe missions where a site
flagged ``hiddenOnMFD`` stayed off the page while its neighbours showed. These read
the file's contents before it is written, and check the shapes and the limits against
DCS's own files whenever DCS is installed.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Sequence, cast

import pytest
from dcs import Point
from dcs.terrain import Caucasus

from game.ato.savedpoints import capacity_for
from game.ato.flighttype import FlightType
from game.ato.flightwaypointtype import FlightWaypointType
from game.dcs.beacons import Beacon, BeaconType, Beacons
from game.missiongenerator import dtc
from game.radio.radios import MHz
from game.radio.tacan import TacanBand, TacanChannel
from game.runways import RunwayData
from game.theater import Player
from game.utils import Heading


def _air_wing(*aircraft: str) -> Any:
    squadrons = [
        SimpleNamespace(
            aircraft=SimpleNamespace(dcs_unit_type=SimpleNamespace(id=unit_id))
        )
        for unit_id in aircraft
    ]
    return SimpleNamespace(iter_squadrons=lambda: iter(squadrons))


def _game(
    *,
    fronts: int = 0,
    countermeasures: bool = False,
    roe: bool = False,
    blue: Sequence[str] = (),
    red: Sequence[str] = (),
) -> Any:
    names = [SimpleNamespace(name=f"Front {n}") for n in range(1, fronts + 1)]
    return SimpleNamespace(
        theater=SimpleNamespace(
            controlpoints=[],
            ground_objects=[],
            terrain=SimpleNamespace(name="Falklands", airports={}),
            conflicts=lambda: iter(names),
        ),
        settings=SimpleNamespace(
            dtc_viper_countermeasures=countermeasures, dtc_viper_roe=roe
        ),
        campaign_name="A Campaign",
        blue=SimpleNamespace(
            ato=SimpleNamespace(packages=[]), air_wing=_air_wing(*blue)
        ),
        red=SimpleNamespace(air_wing=_air_wing(*red)),
    )


class _Unit:
    """A flying unit, as much of one as the binder touches."""

    def __init__(self, unit_type: str = "FA-18C_hornet", human: bool = True) -> None:
        self.type = unit_type
        self.human = human

    def is_human(self) -> bool:
        return self.human


def _waypoint(
    name: str, x: float, y: float, alt_m: float = 6096.0, alt_type: str = "BARO"
) -> Any:
    from game.ato.flightwaypointtype import FlightWaypointType

    return SimpleNamespace(
        waypoint_type=FlightWaypointType.NAV,
        display_name=name,
        position=SimpleNamespace(
            x=x, y=y, latlng=lambda: SimpleNamespace(lat=-53.18, lng=-70.19)
        ),
        alt=SimpleNamespace(meters=alt_m),
        alt_type=alt_type,
    )


def _route(length: int) -> list[Any]:
    return [_waypoint(f"WP{n}", float(n), float(n)) for n in range(length)]


def _flight_data(
    aircraft: str = "FA-18C_hornet",
    callsign: str = "ENFIELD11",
    crewed: int = 1,
    route: int = 4,
    saved: Sequence[Any] = (),
) -> Any:
    from game.ato.flighttype import FlightType

    units = [_Unit(aircraft) for _ in range(crewed)]
    return SimpleNamespace(
        flight_type=FlightType.STRIKE,
        friendly=Player.BLUE,
        aircraft_type=SimpleNamespace(dcs_unit_type=SimpleNamespace(id=aircraft)),
        callsign=callsign,
        client_units=units,
        waypoints=_route(route),
        saved_points=list(saved),
        departure=None,
        arrival=None,
    )


def _mission_data(*flights: Any) -> Any:
    return SimpleNamespace(flights=list(flights))


def _saved(kind: str, name: str, x: float, y: float, altitude_ft: int = 0) -> Any:
    return SimpleNamespace(kind=kind, name=name, x=x, y=y, altitude_ft=altitude_ft)


def _fronts(count: int) -> list[dtc.Front]:
    return [
        dtc.Front(f"Front {n}", ((0.0, 0.0), (10.0, 0.0))) for n in range(1, count + 1)
    ]


def _crewed(game: Any, *seats: tuple[str, int]) -> None:
    game.blue.ato.packages = [
        SimpleNamespace(
            flights=[
                SimpleNamespace(
                    client_count=count,
                    unit_type=SimpleNamespace(
                        dcs_unit_type=SimpleNamespace(id=aircraft)
                    ),
                )
                for aircraft, count in seats
            ]
        )
    ]


# ----------------------------------------------------------------- the one switch


def _recovery_runway(
    name: str = "Carrier", band: TacanBand = TacanBand.X
) -> RunwayData:
    return RunwayData(
        name,
        Heading.from_degrees(270),
        "27",
        tacan=TacanChannel(74, band),
        icls=11,
        link4=MHz(336, 125),
    )


@pytest.mark.parametrize(
    "aircraft", ["FA-18C_hornet", "FA-18E", "FA-18F", "EA-18G", "FA-18ET", "FA-18FT"]
)
@pytest.mark.parametrize("band,mode", [(TacanBand.X, 1), (TacanBand.Y, 2)])
def test_hornet_recovery_navigation_presets(
    aircraft: str, band: TacanBand, mode: int
) -> None:
    flight = _flight_data(aircraft=aircraft)
    flight.departure = flight.arrival = _recovery_runway(band=band)
    data = dtc.cartridge(_game(), Player.BLUE, aircraft, "Test", flight=flight)["data"]
    assert data["WYPT"]["NAV_SETTINGS"] == {
        "TACAN": {"Mode": 1, "Channel": 74, "ChannelMode": mode, "OnOff": True},
        "ICLS": {"Channel": 11, "OnOff": True},
        "ACLS": {"Frequency": 336.125, "OnOff": True},
    }
    # No saved points: do not replace the mission route with an empty point list.
    assert "NAV_PTS" not in data["WYPT"]
    assert "mirror_NAV_PTS" not in data["WYPT"]
    assert data["SA"]["mirror_MEZ_THRTS"] is True


def test_recovery_base_takes_priority_without_using_departure_aids() -> None:
    flight = _flight_data()
    flight.departure = _recovery_runway()
    flight.arrival = RunwayData(
        "Land base", Heading.from_degrees(90), "09", tacan=TacanChannel(32, TacanBand.Y)
    )
    settings = dtc.HornetCartridge().campaign_sections(_game(), flight)["WYPT"][
        "NAV_SETTINGS"
    ]
    assert settings == {
        "TACAN": {"Mode": 1, "Channel": 32, "ChannelMode": 2, "OnOff": True}
    }


def test_missing_arrival_uses_departure() -> None:
    flight = _flight_data()
    flight.departure = _recovery_runway()
    assert (
        dtc.HornetCartridge().campaign_sections(_game(), flight)["WYPT"][
            "NAV_SETTINGS"
        ]["TACAN"]["Channel"]
        == 74
    )


def test_ils_is_not_written_as_an_icls_channel() -> None:
    flight = _flight_data()
    flight.departure = _recovery_runway()
    flight.arrival = RunwayData(
        "Land base", Heading.from_degrees(90), "09", ils=MHz(110, 300)
    )
    assert "WYPT" not in dtc.HornetCartridge().campaign_sections(_game(), flight)


def test_no_flight_does_not_guess_navigation_presets() -> None:
    assert "WYPT" not in dtc.HornetCartridge().campaign_sections(_game())
    assert "WYPT" not in dtc.HornetCartridge().campaign_sections(
        _game(), _flight_data()
    )


def _tacan(name: str, x: float = 0, y: float = 0) -> Beacon:
    return Beacon(
        name,
        name,
        BeaconType.BEACON_TYPE_TACAN,
        110_350_000,
        40,
        position_x=x,
        position_z=y,
        elevation=123.5,
    )


def test_ground_tacan_schema_and_y_band() -> None:
    assert dtc.ground_tacan(_tacan("TEST", 10, 20)) == {
        "display_name": "TEST",
        "callsign": "TEST",
        "channel": 40,
        "modeChannel": "Y",
        "x": 10,
        "y": 20,
        "elevation": 123.5,
        "frequency": 110_350_000,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"position_x": None},
        {"position_z": None},
        {"position_x": float("nan")},
        {"elevation": float("inf")},
        {"name": ""},
        {"beacon_type": BeaconType.BEACON_TYPE_ILS_LOCALIZER},
    ],
)
def test_invalid_or_legacy_stations_are_not_written(changes: dict[str, Any]) -> None:
    from dataclasses import replace

    assert dtc.ground_tacan(replace(_tacan("TEST"), **changes)) is None


def test_ground_station_priority_deduplication_and_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    game, flight = _game(), _flight_data()
    beacons = {f"b{n}": _tacan(f"Station {n:02}", n * 1000) for n in range(20)}
    monkeypatch.setitem(Beacons._by_terrain, "Falklands", beacons)
    game.theater.terrain.airports = {
        1: SimpleNamespace(
            name="Recovery",
            beacons=[SimpleNamespace(id="missing"), SimpleNamespace(id="b19")],
        ),
        2: SimpleNamespace(name="Departure", beacons=[SimpleNamespace(id="b18")]),
    }
    flight.arrival = flight.divert = _recovery_runway("Recovery")
    flight.departure = _recovery_runway("Departure")
    stations = dtc.tacan_stations(game, None, flight)
    assert [s["display_name"] for s in stations] == ["Station 19", "Station 18"] + [
        f"Station {n:02}" for n in range(8)
    ]
    assert len(stations) == dtc.MAX_TACAN_STATIONS


def test_friendly_carrier_uses_beacon_unit_and_recovery_priority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(Beacons._by_terrain, "Falklands", {})
    game, flight = _game(), _flight_data()

    def carrier(number: int, side: Player) -> Any:
        return SimpleNamespace(
            blue=side,
            group_name=f"Generated group {number}",
            unit_name=f"Carrier {number}",
            callsign="CVN",
            tacan=TacanChannel(number, TacanBand.Y),
            ship_group=SimpleNamespace(
                units=[
                    SimpleNamespace(name="Escort", id=999),
                    SimpleNamespace(name=f"Carrier {number}", id=number),
                ],
                points=[SimpleNamespace(position=SimpleNamespace(x=10, y=20))],
            ),
        )

    mission = SimpleNamespace(
        carriers=[
            carrier(1, Player.BLUE),
            carrier(2, Player.RED),
            carrier(74, Player.BLUE),
        ]
    )
    flight.arrival = RunwayData(
        "Campaign carrier name",
        Heading.from_degrees(270),
        "27",
        tacan=TacanChannel(74, TacanBand.Y),
        tacan_callsign="CVN",
    )
    stations = dtc.tacan_stations(game, mission, flight)
    assert [s["unitId"] for s in stations] == [74, 1]
    assert stations[0] == {
        "callsign": "CVN",
        "channel": 74,
        "modeChannel": "Y",
        "display_name": "Carrier 74_P1",
        "elevation": 0,
        "unitId": 74,
        "unitPointNum": 1,
        "x": 10,
        "y": 20,
    }


def _attack_flight() -> Any:
    flight = _flight_data(route=0)
    kinds = (
        [FlightWaypointType.NAV, FlightWaypointType.INGRESS_STRIKE]
        + [FlightWaypointType.TARGET_POINT] * 20
        + [
            FlightWaypointType.SPLIT,
            FlightWaypointType.NAV,
            FlightWaypointType.LANDING_POINT,
            FlightWaypointType.BULLSEYE,
        ]
    )
    for n, kind in enumerate(kinds):
        point = _waypoint(kind.name, float(n * 1000), float((n % 3) * 1000))
        point.waypoint_type = kind
        flight.waypoints.append(point)
    return flight


def test_attack_corridor_keeps_ingress_and_split_under_native_limit() -> None:
    flight = _attack_flight()
    (corridor,) = dtc.attack_corridor(flight)
    points = corridor["points"]
    assert corridor["id"] == "CORR_1"
    assert corridor["note"] == "ATTACK"
    assert len(points) == dtc.MAX_CORRIDOR_POINTS
    assert [p["id"] for p in points] == [f"CORR_1_PT_{n}" for n in range(1, 15)]
    assert (points[0]["x"], points[0]["y"]) == (1000, 1000)
    assert (points[-1]["x"], points[-1]["y"]) == (22000, 1000)
    assert max(p["x"] for p in points) == 22000
    data = dtc.cartridge(_game(), Player.BLUE, "FA-18C_hornet", "Test", flight=flight)[
        "data"
    ]
    assert data["SA"]["CORRIDORS"] == [corridor]
    assert data["SA"]["Default_CORRIDORS_Point"] == 1
    assert data["SA"]["mirror_MEZ_THRTS"] is True
    assert "WYPT" not in data


@pytest.mark.parametrize(
    "replacement",
    [
        FlightWaypointType.NAV,
        FlightWaypointType.DIVERT,
        FlightWaypointType.BULLSEYE,
        FlightWaypointType.LANDING_POINT,
    ],
)
def test_incomplete_attack_leg_does_not_draw_a_return_corridor(
    replacement: FlightWaypointType,
) -> None:
    flight = _attack_flight()
    flight.waypoints[22].waypoint_type = replacement
    assert dtc.attack_corridor(flight) == []
    assert dtc.attack_corridor(_flight_data()) == []


@pytest.mark.parametrize(
    "kind,note",
    [
        (FlightType.CAS, "CAS"),
        (FlightType.SEAD, "SEAD"),
        (FlightType.SEAD_SWEEP, "SEAD"),
    ],
)
@pytest.mark.parametrize("track", [False, True])
def test_work_area_encloses_map_zone(kind: FlightType, note: str, track: bool) -> None:
    flight = _flight_data()
    flight.flight_type = kind
    flight.work_zone = SimpleNamespace(
        points=[SimpleNamespace(x=0, y=0)], radius=SimpleNamespace(meters=1000)
    )
    if track:
        flight.work_zone.points.append(SimpleNamespace(x=10000, y=0))
    box = dtc.working_area(flight)
    assert box is not None and box.name == note
    assert box.points == (
        (-1000, -1000),
        (11000 if track else 1000, -1000),
        (11000 if track else 1000, 1000),
        (-1000, 1000),
        (-1000, -1000),
    )
    flight.flight_type = FlightType.STRIKE
    assert dtc.working_area(flight) is None


def test_work_area_preserves_viper_front_and_tanker_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        dtc,
        "fronts_of",
        lambda theater: [_bar("FLOT", *((float(n), float(n % 2)) for n in range(40)))],
    )
    flight = _flight_data("F-16C_50")
    flight.flight_type = FlightType.CAS
    flight.work_zone = SimpleNamespace(
        points=[SimpleNamespace(x=0, y=0)], radius=SimpleNamespace(meters=1000)
    )
    tankers = _tankers()
    tankers.flights.extend(
        _orbiting("KC-135", f"Shell {n}", (0, 10000 * n), (40000, 10000 * n))
        for n in range(2, 5)
    )
    data = dtc.cartridge(
        _game(), Player.BLUE, "F-16C_50", "Test", mission_data=tankers, flight=flight
    )["data"]["MPD"]
    points = data["GEO_LINES"]
    assert len(points) == 25
    assert sum(bool(p["L1"]) for p in points) == 10
    assert [p["note"] for p in points if p["L2"]] == ["CAS"] * 5
    assert [p["note"] for p in points if p["L3"]] == ["Shell 1"] * 5
    assert [p["note"] for p in points if p["L4"]] == ["Shell 2"] * 5
    assert data["mirror_THREAT_PTS"] is True


@pytest.mark.parametrize("radius", [0, -1, float("nan"), float("inf")])
def test_invalid_work_zone_is_omitted(radius: float) -> None:
    flight = _flight_data()
    flight.flight_type = FlightType.CAS
    assert dtc.working_area(flight) is None
    flight.work_zone = SimpleNamespace(points=[], radius=SimpleNamespace(meters=1000))
    assert dtc.working_area(flight) is None
    flight.work_zone.points.append(SimpleNamespace(x=0, y=0))
    flight.work_zone.radius.meters = radius
    assert dtc.working_area(flight) is None


def test_mission_cartridges_preserve_points_and_use_each_flights_base(
    tmp_path: Path,
) -> None:
    first = _flight_data(saved=[_saved("waypoint", "Saved", 20.0, 30.0)])
    first.arrival = _recovery_runway()
    second = _flight_data(callsign="SPRINGFIELD11")
    second.arrival = RunwayData(
        "Other base",
        Heading.from_degrees(90),
        "09",
        tacan=TacanChannel(12, TacanBand.Y),
    )
    mission = tmp_path / "navigation.miz"
    with zipfile.ZipFile(mission, "w") as archive:
        archive.writestr("mission", "-- fixture")
    dtc.write_into_mission(_game(), _mission_data(first, second), mission)
    with zipfile.ZipFile(mission) as archive:
        a = json.loads(archive.read("DTC/navigation ENFIELD11.dtc"))["data"]["WYPT"]
        b = json.loads(archive.read("DTC/navigation SPRINGFIELD11.dtc"))["data"]["WYPT"]
    assert a["NAV_SETTINGS"]["TACAN"]["Channel"] == 74
    assert b["NAV_SETTINGS"]["TACAN"]["Channel"] == 12
    assert "ACLS" not in b["NAV_SETTINGS"]
    assert a["mirror_NAV_PTS"] is False
    assert a["NAV_PTS"][-1]["text_note"] == "Saved"
    assert len(a["NAV_PTS"]) == len(first.waypoints) + 1


def test_carrier_runway_keeps_generated_link4_frequency() -> None:
    from game.missiongenerator.tgogenerator import GenericCarrierGenerator

    generator: Any = object.__new__(GenericCarrierGenerator)
    generator.control_point = SimpleNamespace(name="Carrier", full_name="Carrier CVN")
    generator.runways = {}
    frequency = MHz(336, 125)
    generator.add_runway_data(
        Heading.from_degrees(270),
        MHz(250),
        TacanChannel(74, TacanBand.X),
        "CVN",
        11,
        frequency,
    )
    runway = generator.runways["Carrier CVN"]
    assert runway.link4 == frequency
    flight = _flight_data()
    flight.arrival = runway
    assert (
        dtc.HornetCartridge().campaign_sections(_game(), flight)["WYPT"][
            "NAV_SETTINGS"
        ]["ACLS"]["Frequency"]
        == frequency.mhz
    )


def test_the_rings_are_mirrored_rather_than_drawn() -> None:
    """Listing them by hand works and looks wrong -- plain white rings instead of
    DCS's yellow dashed ones -- and needs every threat mapped to a name DCS knows."""
    hornet = dtc.HornetCartridge().sections([], [])
    viper = dtc.ViperCartridge().sections([], [])

    assert hornet["SA"]["mirror_MEZ_THRTS"] is True
    assert viper["MPD"]["mirror_THREAT_PTS"] is True
    # And the list stays empty, so nothing here can name a threat wrongly.
    assert hornet["SA"]["MEZ_THRTS"] == []
    assert "THREAT_PTS" not in viper["MPD"]


def test_the_fronts_are_written_because_no_mirror_invents_them() -> None:
    flot = dtc.HornetCartridge().sections(_fronts(1), [])["SA"]["FAOR_FLOT"]["FLOT"]

    assert len(flot) == 1
    assert flot[0]["id"] == "FLOT_1"
    assert [point["id"] for point in flot[0]["points"]] == [
        "FLOT_1_PT_1",
        "FLOT_1_PT_2",
    ]


@pytest.mark.parametrize("aircraft", ["FA-18C_hornet", "F-16C_50", "AH-64D_BLK_II"])
def test_saved_drawings_keep_route_and_native_line_limits(
    aircraft: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from game.ato.savedpoints import SavedDrawing

    monkeypatch.setattr(
        dtc,
        "fronts_of",
        lambda _: [_bar("FLOT", *((float(n), float(n % 2)) for n in range(40)))],
    )
    flight = _flight_data(aircraft)
    flight.saved_drawings = [
        SavedDrawing("Drawn line", [(100.0 + n, 20.0 + n % 2) for n in range(12)]),
        SavedDrawing("Drawn area", [(0, 0), (1, 0), (1, 1), (0, 1)], True),
    ]
    profile = dtc.CARTRIDGES[aircraft]
    navigation = [dtc.NavPoint(1, "Route", 0, 0, 1000, 1, True)]
    data = dtc.cartridge(
        _game(),
        Player.BLUE,
        aircraft,
        "Test",
        navigation,
        mission_data=_tankers(),
        flight=flight,
    )["data"]
    if aircraft == "FA-18C_hornet":
        lines = data["SA"]["FAOR_FLOT"]["FLOT"]
        assert len(lines) == 3
        assert len(lines[0]["points"]) <= 7
        assert [line["note"] for line in lines[1:]] == ["Drawn line", "Drawn area"]
        assert len(data["WYPT"]["NAV_PTS"]) == len(navigation)
    elif aircraft == "F-16C_50":
        lines = data["MPD"]["GEO_LINES"]
        assert len(lines) <= 25
        assert sum(bool(p["L1"]) for p in lines) >= 10
        assert any(p["note"] == "Drawn line" for p in lines)
        assert len(data["MPD"]["NAV_PTS"]) == len(navigation)
    else:
        mission = data["NAV"]["Mission_1"]
        assert len(mission["Lines"]) <= 15
        assert len(mission["Areas"]) == 1
        assert any(line["note"] == "Drawn line" for line in mission["Lines"])
    assert len(flight.saved_drawings[0].points) == 12


def test_the_page_is_told_which_line_to_show() -> None:
    """DCS spells 4 as NONE and starts there, so a cartridge that says nothing about
    it carries a line nobody is ever shown."""
    assert (
        dtc.HornetCartridge().sections(_fronts(1), [])["SA"]["Default_FLOT_Line"] == 1
    )
    # Nothing to draw, so nothing is selected rather than an empty line.
    assert dtc.HornetCartridge().sections([], [])["SA"]["Default_FLOT_Line"] == dtc.NONE


def test_the_viper_flags_each_line_point_rather_than_nesting_it() -> None:
    """Its twenty-five points are shared between four lines, not split among them."""
    points = dtc.ViperCartridge().sections(_fronts(2), [])["MPD"]["GEO_LINES"]

    assert len(points) == 4
    assert [point["L1"] for point in points] == [True, True, False, False]
    assert [point["L2"] for point in points] == [False, False, True, True]
    assert [point["id"] for point in points] == [
        "GEO_LINES31",
        "GEO_LINES32",
        "GEO_LINES33",
        "GEO_LINES34",
    ]


def test_each_aircraft_keeps_it_somewhere_of_its_own() -> None:
    assert set(dtc.HornetCartridge().sections([], [])) == {"SA"}
    assert set(dtc.ViperCartridge().sections([], [])) == {"MPD"}


@pytest.mark.parametrize("aircraft", ["FA-18E", "FA-18F", "EA-18G"])
def test_the_super_hornets_carry_the_hornet_s_cartridge(aircraft: str) -> None:
    """The CJS mod ships the same sections under another type name, so they are the
    same profile rather than three copies of it."""
    profile = dtc.CARTRIDGES[aircraft]
    hornet = dtc.CARTRIDGES["FA-18C_hornet"]

    assert profile.sections(_fronts(1), []) == hornet.sections(_fronts(1), [])
    assert profile.max_lines == hornet.max_lines


def _bar(name: str, *points: tuple[float, float]) -> dtc.Front:
    return dtc.Front(name, tuple(points))


def test_the_fronts_are_joined_into_one_line_across_the_theater() -> None:
    """Drawn apart they are stubs that do not say which side is hostile."""
    line = dtc.join_fronts(
        [
            _bar("Middle", (30.0, 0.0), (20.0, 0.0)),
            _bar("East", (40.0, 0.0), (50.0, 0.0)),
            _bar("West", (0.0, 0.0), (10.0, 0.0)),
        ]
    )

    assert line is not None
    assert line.name == "FLOT"
    # From one end of the theater to the other, each front turned to continue it.
    assert list(line.points) in (
        [(0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (30.0, 0.0)]
        + [(40.0, 0.0), (50.0, 0.0)],
        [(50.0, 0.0), (40.0, 0.0), (30.0, 0.0), (20.0, 0.0)]
        + [(10.0, 0.0), (0.0, 0.0)],
    )


def test_a_single_front_keeps_its_name() -> None:
    line = dtc.join_fronts([_bar("Front 1", (0.0, 0.0), (10.0, 0.0))])

    assert line == _bar("Front 1", (0.0, 0.0), (10.0, 0.0))
    assert dtc.join_fronts([]) is None


def test_a_line_too_long_for_the_aircraft_loses_its_flattest_points() -> None:
    wavy = [(float(x), 0.0 if x != 4 else 5.0) for x in range(9)]

    kept = dtc.simplified(wavy, 3)

    # Both ends stay, and the one point that bends the line is the one kept.
    assert kept == [(0.0, 0.0), (4.0, 5.0), (8.0, 0.0)]


def test_the_hornet_draws_the_whole_front_on_the_one_line_it_shows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The SA page draws only the selected FLOT line, so a front split over three
    would show a third of itself."""
    bars = [
        _bar(f"Front {n}", (0.0, n * 20.0), (10.0, n * 20.0 + 5.0)) for n in range(5)
    ]
    monkeypatch.setattr(dtc, "fronts_of", lambda theater: bars)

    built = dtc.cartridge(_game(), Player.BLUE, "FA-18C_hornet", "Escalation")
    flot = built["data"]["SA"]["FAOR_FLOT"]["FLOT"]

    assert len(flot) == 1
    assert len(flot[0]["points"]) == dtc.HornetCartridge.max_line_points
    ends = {(p["x"], p["y"]) for p in (flot[0]["points"][0], flot[0]["points"][-1])}
    assert ends == {(0.0, 0.0), (10.0, 85.0)}

    viper = dtc.cartridge(_game(), Player.BLUE, "F-16C_50", "Escalation")
    points = viper["data"]["MPD"]["GEO_LINES"]
    # The Viper has room for all ten, on the first line.
    assert len(points) == 10
    assert all(point["L1"] for point in points)


# ------------------------------------------------------------------ the whole file


def test_only_the_sections_its_profile_fills_are_written() -> None:
    """A partial cartridge is valid -- DCS ships its own defaults as one section --
    so nothing here invents radio presets or countermeasure programmes."""
    built = dtc.cartridge(_game(), Player.BLUE, "F-16C_50", "Escalation")

    assert built["type"] == "F-16C_50"
    data = cast(dict[str, Any], built["data"])
    assert set(data) == {"name", "type", "terrain", "MPD"}
    assert data["terrain"] == "Falklands"


def test_only_crewed_flights_in_an_aircraft_with_a_profile_get_one() -> None:
    game = _game()
    _crewed(
        game,
        ("FA-18C_hornet", 1),
        ("F-16C_50", 0),
        # Its module has nowhere to put a ring or a line, so it gets no cartridge.
        ("A-10C_2", 2),
    )

    assert dtc.player_aircraft(game) == {"FA-18C_hornet"}


def test_the_mission_carries_its_own_cartridges(tmp_path: Path) -> None:
    """A cartridge the player has to go and load is an errand, not a feature."""
    mission = tmp_path / "retribution_nextturn.miz"
    with zipfile.ZipFile(mission, "w") as archive:
        archive.writestr("mission", "-- a mission")
    data = _mission_data(
        _flight_data(callsign="ENFIELD11"),
        _flight_data(aircraft="F-16C_50", callsign="SPRINGFIELD21"),
    )

    written = dtc.write_into_mission(_game(), data, mission)

    assert written == [
        "DTC/retribution_nextturn ENFIELD11.dtc",
        "DTC/retribution_nextturn SPRINGFIELD21.dtc",
    ]
    with zipfile.ZipFile(mission) as archive:
        assert "mission" in archive.namelist()
        card = json.loads(
            archive.read("DTC/retribution_nextturn ENFIELD11.dtc").decode("utf-8")
        )
    assert card["type"] == "FA-18C_hornet"


def test_generated_mission_binds_each_flights_new_dtc_sections(tmp_path: Path) -> None:
    from dcs import Mission
    from dcs.lua import loads
    from dcs.planes import FA_18C_hornet, F_16C_50

    mission = Mission(Caucasus())
    game = _game()
    game.theater.terrain = mission.terrain
    hornet, viper = _attack_flight(), _flight_data("F-16C_50", "VIPER11")
    hornet.arrival = _recovery_runway("Batumi")
    viper.flight_type = FlightType.CAS
    viper.work_zone = SimpleNamespace(
        points=[SimpleNamespace(x=1000, y=2000)], radius=SimpleNamespace(meters=5000)
    )
    for flight, aircraft in ((hornet, FA_18C_hornet), (viper, F_16C_50)):
        group = mission.flight_group(
            mission.country("USA"),
            flight.callsign,
            aircraft,
            airport=None,
            position=Point(-200000, 600000, mission.terrain),
        )
        group.units[0].set_client()
        flight.client_units = group.units
    data = _mission_data(hornet, viper)
    assert dtc.bind_to_units(data, "dtc_validation") == 2
    path = tmp_path / "dtc_validation.miz"
    mission.save(str(path))
    dtc.write_into_mission(game, data, path)
    with zipfile.ZipFile(path) as archive:
        mission_lua = loads(archive.read("mission").decode("utf-8"))["mission"]
        cards = {
            json.loads(archive.read(name))["name"]: json.loads(archive.read(name))[
                "data"
            ]
            for name in archive.namelist()
            if name.endswith(".dtc")
        }
    assert len(cards) == 2
    units = [
        unit
        for country in mission_lua["coalition"]["blue"]["country"].values()
        for group in country.get("plane", {}).get("group", {}).values()
        for unit in group["units"].values()
    ]
    assert len(units) == 2
    for unit in units:
        assert unit["DTC"]["AutoLoad"] is True
        binding = unit["DTC"]["Cartridges"][1]
        assert binding["default"] is True
        assert binding["name"] in cards
    hornet_data = cards["dtc_validation ENFIELD11"]
    assert hornet_data["TCN"][0]["display_name"] == "Batumi"
    assert hornet_data["TCN"][0]["elevation"] > 0
    assert len(hornet_data["SA"]["CORRIDORS"][0]["points"]) == 14
    assert hornet_data["SA"]["mirror_MEZ_THRTS"] is True
    assert hornet_data["WYPT"]["NAV_SETTINGS"]["TACAN"]["Channel"] == 74
    assert len(hornet_data["WYPT"]["NAV_PTS"]) == len(hornet.waypoints)
    assert hornet_data["WYPT"]["mirror_NAV_PTS"] is False
    assert [p["note"] for p in cards["dtc_validation VIPER11"]["MPD"]["GEO_LINES"]] == [
        "CAS"
    ] * 5


def test_nothing_to_carry_leaves_the_mission_alone(tmp_path: Path) -> None:
    mission = tmp_path / "retribution_nextturn.miz"
    with zipfile.ZipFile(mission, "w") as archive:
        archive.writestr("mission", "-- a mission")

    assert dtc.write_into_mission(_game(), _mission_data(), mission) == []

    with zipfile.ZipFile(mission) as archive:
        assert archive.namelist() == ["mission"]


def test_a_copy_goes_where_it_can_be_loaded_by_hand(tmp_path: Path) -> None:
    game = _game()
    _crewed(game, ("FA-18C_hornet", 1))

    written = dtc.write_cartridges(game, tmp_path)

    assert [path.name for path in written] == [
        "Escalation A Campaign FA-18C_hornet.dtc"
    ]
    assert "mirror_MEZ_THRTS" in written[0].read_text(encoding="utf-8")


# ------------------------------------------------- against DCS's own files


DCS = Path("D:/SteamLibrary/steamapps/common/DCSWorld/CoreMods/aircraft")
HORNET = DCS / "FA-18C/DTC/SA"
VIPER = DCS / "F-16C/DTC/MPD"
installed = pytest.mark.skipif(not DCS.is_dir(), reason="DCS is not installed here")


@installed
def test_recovery_settings_match_the_installed_hornet_schema() -> None:
    root = DCS / "FA-18C/DTC"
    definitions = (root / "WYPT/NAV_SETTINGS_defs.lua").read_text(encoding="utf-8")
    loader = (root / "WYPT/NAV_SETTINGS.lua").read_text(encoding="utf-8")
    importer = (root / "FA-18C_hornet_DTC.lua").read_text(encoding="utf-8")
    assert "T_R = 1" in definitions
    assert "X = 1" in definitions
    assert "Y = 2" in definitions
    flight = _flight_data()
    flight.arrival = _recovery_runway()
    settings = dtc.HornetCartridge().campaign_sections(_game(), flight)["WYPT"][
        "NAV_SETTINGS"
    ]
    for section, values in settings.items():
        for field in values:
            assert f"data.WYPT.NAV_SETTINGS.{section}.{field}" in loader
    # Partial WYPT data leaves the default mirrored mission route enabled.
    assert "mirror_NAV_PTS = true" in importer
    assert "if tbl.WYPT.mirror_NAV_PTS ~= nil then" in importer


@installed
def test_the_limits_are_the_ones_each_module_enforces() -> None:
    hornet = dtc.HornetCartridge()
    flot = (HORNET / "FAOR_FLOT.lua").read_text(encoding="utf-8")
    assert f"MAX_FLOT_LINES  = {hornet.max_lines}" in flot
    assert f"MAX_LINE_POINTS = {hornet.max_line_points}" in flot

    viper = dtc.ViperCartridge()
    lines = (VIPER / "GEO_LINES.lua").read_text(encoding="utf-8")
    assert f"#data.MPD.GEO_LINES > {viper.max_line_points - 1}" in lines
    corridors = (HORNET / "CORRIDORS.lua").read_text(encoding="utf-8")
    assert f"MAX_CORRIDOR_POINTS  = {dtc.MAX_CORRIDOR_POINTS}" in corridors
    tacan = (HORNET.parent / "TCN/TACAN.lua").read_text(encoding="utf-8")
    assert f"#data.TCN >= {dtc.MAX_TACAN_STATIONS}" in tacan
    for field in dtc.ground_tacan(_tacan("TEST")) or {}:
        assert f"new_tacan.{field}" in tacan


@installed
def test_none_really_is_what_dcs_calls_four_and_where_it_starts() -> None:
    flot = (HORNET / "FAOR_FLOT.lua").read_text(encoding="utf-8")

    assert f'{{text = "NONE", id = {dtc.NONE}}}' in flot
    assert f'"coLSA_FLOT_Default_FLOT_Line", "selectItem", {dtc.NONE}' in flot


@installed
def test_the_mirror_is_a_switch_the_module_really_reads() -> None:
    """If it were not, the cartridge would be a file DCS ignores."""
    threats = (HORNET / "MEZ_THRTS.lua").read_text(encoding="utf-8")
    viper = (VIPER.parent / "F-16C_50_DTC.lua").read_text(encoding="utf-8")

    assert "data.SA.mirror_MEZ_THRTS" in threats
    assert "mirror_THREAT_PTS" in viper


MOD_DTC = Path(
    "C:/Users/juanj/Saved Games/DCS/Mods/aircraft/"
    "CJS Super Hornet Mod v2.4 Core Module/DTC"
)


@pytest.mark.skipif(
    not MOD_DTC.is_dir(), reason="the Super Hornet mod is not installed here"
)
@pytest.mark.parametrize("aircraft", ["FA-18E", "FA-18F", "EA-18G"])
def test_the_mod_really_does_keep_them_where_the_hornet_does(aircraft: str) -> None:
    """If a mod update moved a section, the cartridge would write into a key nothing
    reads."""
    definition = (MOD_DTC / f"{aircraft}_DTC.lua").read_text(
        encoding="utf-8", errors="replace"
    )

    assert f'type = "{aircraft}"' in definition
    assert "MEZ_THRTS" in definition
    assert "FAOR_FLOT" in definition


def test_the_sa_section_is_written_whole() -> None:
    """A cartridge that draws the rings carries a complete section; one that names
    three keys out of eleven is a shape the loader has never been handed."""
    sa = dtc.HornetCartridge().sections(_fronts(1), [])["SA"]

    assert set(sa) == {
        "CAP_PTS",
        "CORRIDORS",
        "MEZ_THRTS",
        "SETTINGS",
        "FAOR_FLOT",
        "Default_CAP_Point",
        "Default_CORRIDORS_Point",
        "Default_FAOR_Line",
        "Default_FLOT_Line",
        "Default_MEZ_THRTS_Level",
        "mirror_MEZ_THRTS",
    }


def test_a_cartridge_answers_to_exactly_one_name(tmp_path: Path) -> None:
    """File name, the name inside it, and the name the unit asks for: one string.
    Two cartridges answering to the same name is a coin toss nobody wrote down."""
    mission = tmp_path / "retribution_nextturn.miz"
    with zipfile.ZipFile(mission, "w") as archive:
        archive.writestr("mission", "-- a mission")
    game = _game()
    _crewed(game, ("FA-18C_hornet", 1))
    flight = _flight_data(callsign="ENFIELD11")

    written = dtc.write_into_mission(game, _mission_data(flight), mission)
    with zipfile.ZipFile(mission) as archive:
        inside = json.loads(archive.read(written[0]).decode("utf-8"))

    wanted = "retribution_nextturn ENFIELD11"
    assert written == [f"DTC/{wanted}.dtc"]
    assert inside["name"] == wanted
    assert inside["data"]["name"] == wanted
    # And it is the name the units of that flight are sent looking for.
    dtc.bind_to_units(_mission_data(flight), "retribution_nextturn")
    assert getattr(flight.client_units[0], dtc.CARTRIDGE_ON_UNIT) == wanted
    # The copy for the DTC page keeps the campaign's name: that is the list it has to
    # be findable in.
    assert dtc.write_cartridges(game, tmp_path)[0].name.startswith("Escalation")


@installed
def test_every_key_the_module_declares_is_one_we_write() -> None:
    """Read off the module's own data skeleton, so a DCS update that adds a key to
    the SA section fails here rather than in the cockpit."""
    import re

    skeleton = (HORNET.parent / "FA-18C_hornet_DTC.lua").read_text(encoding="utf-8")
    body = skeleton[skeleton.index("SA = {") : skeleton.index("WYPT = {")]
    theirs = set(re.findall(r"(\w+)\s*=", body)) - {"SA"}

    ours = set(dtc.HornetCartridge().sections([], [])["SA"])

    assert theirs <= ours, sorted(theirs - ours)


# ------------------------------------------------ naming the cartridge on the unit


def test_only_a_crewed_aircraft_that_takes_one_is_bound() -> None:
    """A cartridge in the .miz is only on the shelf: the unit has to name it, which
    is what the mission editor writes and what a probe that draws the rings carries."""
    hornets = _flight_data(callsign="ENFIELD11", crewed=2)
    ai = _flight_data(callsign="CHEVY31", crewed=0)
    hogs = _flight_data(aircraft="A-10C_2", callsign="HAWG11")

    bound = dtc.bind_to_units(_mission_data(hornets, ai, hogs), "retribution_nextturn")

    assert bound == 2
    for unit in hornets.client_units:
        assert getattr(unit, dtc.CARTRIDGE_ON_UNIT) == "retribution_nextturn ENFIELD11"
    assert not hasattr(hogs.client_units[0], dtc.CARTRIDGE_ON_UNIT)


def test_each_flight_is_sent_to_its_own_cartridge() -> None:
    """What goes in one is that flight's: its route, and its own saved points."""
    one = _flight_data(callsign="ENFIELD11")
    two = _flight_data(callsign="ENFIELD21")

    dtc.bind_to_units(_mission_data(one, two), "retribution_nextturn")

    assert getattr(one.client_units[0], dtc.CARTRIDGE_ON_UNIT) != getattr(
        two.client_units[0], dtc.CARTRIDGE_ON_UNIT
    )


def test_a_bound_unit_writes_the_table_dcs_reads() -> None:
    """Key for key, the shape SAMRING_03's Hornet carries."""

    class Unit:
        def dict(self) -> dict[str, Any]:
            return {"type": "FA-18C_hornet"}

    dtc.teach_to_write_cartridges(Unit)
    unit = Unit()
    setattr(unit, dtc.CARTRIDGE_ON_UNIT, "retribution_nextturn")

    assert unit.dict()["DTC"] == {
        "AutoLoad": True,
        "Cartridges": [{"name": "retribution_nextturn", "default": True}],
    }


def test_a_unit_that_was_never_bound_writes_nothing_extra() -> None:
    class Unit:
        def dict(self) -> dict[str, Any]:
            return {"type": "MiG-29A"}

    dtc.teach_to_write_cartridges(Unit)

    assert "DTC" not in Unit().dict()


def test_teaching_twice_does_not_wrap_twice() -> None:
    """The mission is generated over and over in one session."""

    class Unit:
        def dict(self) -> dict[str, Any]:
            return {}

    dtc.teach_to_write_cartridges(Unit)
    once = Unit.dict
    dtc.teach_to_write_cartridges(Unit)

    assert Unit.dict is once


# ------------------------------------------- the points the player wrote down


def _nav(profile: dtc.Cartridge, route: int, saved: int) -> list[dtc.NavPoint]:
    points = [_saved("waypoint", f"P{n}", float(n), float(n)) for n in range(saved)]
    return dtc.navigation_set(profile, _route(route), points)


def test_other_profiles_still_mirror_routes_without_saved_points() -> None:
    assert _nav(dtc.ViperCartridge(), route=13, saved=0) == []


@pytest.mark.parametrize(
    "aircraft", ["FA-18C_hornet", "FA-18E", "FA-18F", "EA-18G", "FA-18ET", "FA-18FT"]
)
def test_hornet_preload_includes_only_real_route_points(aircraft: str) -> None:
    profile = dtc.CARTRIDGES[aircraft]
    route = _route(13)
    points = dtc.navigation_set(profile, route, [])
    assert [point.number for point in points] == list(range(13))
    assert [point.name for point in points] == [wp.display_name for wp in route]
    assert [(point.x, point.y, point.alt_m) for point in points] == [
        (wp.position.x, wp.position.y, wp.alt.meters) for wp in route
    ]
    assert all(point.on_route for point in points)
    section = profile.sections([], points)["WYPT"]
    assert section["mirror_NAV_PTS"] is False
    assert len(section["NAV_PTS"]) == len(route)
    assert all(point["R1"] and not point["R2"] for point in section["NAV_PTS"])


@pytest.mark.parametrize("saved", [0, 1])
def test_hornet_preload_never_truncates_an_oversized_route(saved: int) -> None:
    assert _nav(dtc.HornetCartridge(), route=59, saved=saved) == []


def test_hornet_preload_accepts_a_full_route_without_saved_points() -> None:
    points = _nav(dtc.HornetCartridge(), route=58, saved=0)
    assert [point.number for point in points] == list(range(58))


@pytest.mark.parametrize("carrier", [False, True])
@pytest.mark.parametrize(
    "aircraft", ["FA-18C_hornet", "FA-18E", "FA-18F", "EA-18G", "FA-18ET", "FA-18FT"]
)
def test_embedded_hornet_navaids_preload_without_custom_points(
    tmp_path: Path, aircraft: str, carrier: bool
) -> None:
    mission = tmp_path / "navigation.miz"
    with zipfile.ZipFile(mission, "w") as archive:
        archive.writestr("mission", "-- a mission")
    flight = _flight_data(aircraft=aircraft)
    runway = _recovery_runway()
    if not carrier:
        runway = RunwayData(
            "Land base", runway.runway_heading, runway.runway_name, tacan=runway.tacan
        )
    flight.departure = flight.arrival = runway
    dtc.write_into_mission(_game(), _mission_data(flight), mission)
    with zipfile.ZipFile(mission) as archive:
        card = json.loads(archive.read("DTC/navigation ENFIELD11.dtc"))
    section = card["data"]["WYPT"]
    assert section["mirror_NAV_PTS"] is False
    assert [point["text_note"] for point in section["NAV_PTS"]] == [
        wp.display_name for wp in flight.waypoints
    ]
    assert [point["wypt_num"] for point in section["NAV_PTS"]] == list(range(4))
    assert section["NAV_SETTINGS"]["TACAN"] == {
        "Mode": 1,
        "Channel": 74,
        "ChannelMode": 1,
        "OnOff": True,
    }
    assert ("ICLS" in section["NAV_SETTINGS"]) is carrier
    assert ("ACLS" in section["NAV_SETTINGS"]) is carrier
    assert flight.saved_points == []


def test_the_route_comes_first_and_keeps_its_numbers() -> None:
    """With the mirror off the cartridge is the whole navigation set, so the flight
    plan goes in it too, point for point, or the aircraft loses its route."""
    points = _nav(dtc.HornetCartridge(), route=13, saved=2)

    assert [point.number for point in points] == list(range(15))
    assert [point.on_route for point in points] == [True] * 13 + [False] * 2
    assert points[13].name == "P0"


def test_the_flight_plan_is_sequence_one_and_the_saved_points_are_sequence_two() -> (
    None
):
    """Stepping SEQ1 is the route, unchanged. The points the player wrote down are
    one switch away rather than in no sequence at all, which is the only other way
    to reach them -- typing each number into the HSI."""
    section = dtc.HornetCartridge().sections([], _nav(dtc.HornetCartridge(), 13, 2))
    written = section["WYPT"]["NAV_PTS"]

    assert section["WYPT"]["mirror_NAV_PTS"] is False
    assert [point["R1"] for point in written] == [True] * 13 + [False] * 2
    assert [point["R1_order"] for point in written[:13]] == list(range(1, 14))
    assert all(point["R1_order"] is None for point in written[13:])
    assert [point["R2"] for point in written] == [False] * 13 + [True] * 2
    assert [point["R2_order"] for point in written[13:]] == [1, 2]
    assert all(not point["R3"] for point in written)


def test_the_hornet_stops_before_home_and_the_bullseye() -> None:
    """58 is where HOME goes and 59 is the bullseye, so the set stops at 57."""
    points = _nav(dtc.HornetCartridge(), route=13, saved=80)

    assert points[-1].number == 57
    assert len(points) == 58


def test_the_viper_counts_from_one_and_reserves_bullseye_twenty_five() -> None:
    points = _nav(dtc.ViperCartridge(), route=5, saved=40)

    assert [point.number for point in points[:2]] == [1, 2]
    assert points[-1].number == 24


def test_a_route_that_fills_the_module_is_left_alone() -> None:
    """Truncating a flight plan is worse than not adding the points."""
    assert _nav(dtc.ViperCartridge(), route=26, saved=1) == []


def test_the_viper_writes_its_own_record() -> None:
    written = dtc.ViperCartridge().sections([], _nav(dtc.ViperCartridge(), 3, 1))["MPD"]

    assert written["mirror_NAV_PTS"] is False
    assert [point["id"] for point in written["NAV_PTS"]] == [
        "STPT1",
        "STPT2",
        "STPT3",
    ]
    assert [point["R1"] for point in written["NAV_PTS"]] == [True, True, False]
    assert written["NAV_PTS"][0]["type"] == "STPT"


def test_embedded_viper_navigation_preserves_mission_waypoint_numbers(
    tmp_path: Path,
) -> None:
    mission = tmp_path / "navigation.miz"
    with zipfile.ZipFile(mission, "w") as archive:
        archive.writestr("mission", "-- a mission")
    flight = _flight_data(
        aircraft="F-16C_50",
        saved=[_saved("waypoint", "Reference", 100.0, 200.0)],
    )
    dtc.write_into_mission(_game(), _mission_data(flight), mission)

    with zipfile.ZipFile(mission) as archive:
        card = json.loads(archive.read("DTC/navigation ENFIELD11.dtc"))
    mpd = card["data"]["MPD"]
    assert mpd["mirror_NAV_PTS"] is False
    navigation = mpd["NAV_PTS"]
    assert [
        (p["number"], p["note"], p["x"], p["y"]) for p in navigation if p["R1"]
    ] == [
        (i, wp.display_name, wp.position.x, wp.position.y)
        for i, wp in enumerate(flight.waypoints[1:], 1)
    ]
    saved = [p for p in navigation if p["R2"]]
    assert [p["note"] for p in saved] == ["Reference"]
    assert (
        [p["number"] for p in saved] == dtc.steerpoint_numbers("F-16C_50", 4, 1) == [4]
    )


def test_a_saved_point_carries_its_name_and_its_altitude() -> None:
    point = _saved("waypoint", "Smoke over the ridge", 10.0, 20.0, altitude_ft=1000)
    (written,) = dtc.navigation_set(dtc.HornetCartridge(), [], [point])

    assert written.name == "Smoke over the ridge"
    assert (written.x, written.y) == (10.0, 20.0)
    assert round(written.alt_m) == 305


def test_the_mod_s_tanker_super_hornets_read_one_too() -> None:
    """DCS's own DTC editor lists them beside the E and the F, which is the list that
    settles which aircraft can be handed a cartridge."""
    for aircraft in ("FA-18ET", "FA-18FT"):
        assert dtc.CARTRIDGES[aircraft].sections([], []).keys() == {"SA"}
        assert capacity_for(aircraft) == capacity_for("FA-18E")


def test_a_saved_point_is_numbered_as_the_aircraft_numbers_it() -> None:
    """A Hornet whose route is nine points puts the first saved one at 9, and a
    kneeboard that called it 1 was one the player could not read off."""
    assert dtc.steerpoint_numbers("FA-18C_hornet", 9, 2) == [9, 10]
    assert dtc.steerpoint_numbers("F-16C_50", 4, 3) == [4, 5, 6]


def test_the_numbering_stops_where_the_module_does() -> None:
    assert dtc.steerpoint_numbers("F-16C_50", 23, 5) == [23, 24]
    assert dtc.steerpoint_numbers("F-16C_50", 24, 5) == [24]
    assert dtc.steerpoint_numbers("F-16C_50", 25, 5) == []


def test_a10_saved_points_follow_the_native_zero_based_route() -> None:
    assert dtc.steerpoint_numbers("A-10C_2", 6, 2) == [6, 7]
    assert dtc.steerpoint_numbers("A-10C", 6, 2) == [6, 7]


# ------------------------------------------------------------------ the tanker boxes


TERRAIN = Caucasus()


def _orbiting(
    dcs_id: str, callsign: str, start: tuple[float, float], end: tuple[float, float]
) -> Any:
    from game.ato.flighttype import FlightType
    from game.ato.flightwaypointtype import FlightWaypointType

    def at(kind: Any, x: float, y: float) -> Any:
        return SimpleNamespace(waypoint_type=kind, position=Point(x, y, TERRAIN))

    return SimpleNamespace(
        flight_type=FlightType.REFUELING,
        friendly=Player.BLUE,
        callsign=callsign,
        aircraft_type=SimpleNamespace(dcs_id=dcs_id),
        patrol_speed=None,
        waypoints=[
            at(FlightWaypointType.PATROL_TRACK, *start),
            at(FlightWaypointType.PATROL, *end),
        ],
    )


def _striking(target: tuple[float, float]) -> Any:
    from game.ato.flightwaypointtype import FlightWaypointType

    return SimpleNamespace(
        waypoints=[
            SimpleNamespace(
                waypoint_type=FlightWaypointType.TARGET_POINT,
                position=Point(*target, TERRAIN),
            )
        ]
    )


def _tankers() -> Any:
    return SimpleNamespace(
        flights=[
            _orbiting("KC-135", "Shell 1", (0.0, 0.0), (40_000.0, 0.0)),
            _orbiting("KC135MPRS", "Texaco 1", (0.0, 100_000.0), (40_000.0, 100_000.0)),
            _orbiting("S-3B Tanker", "Arco 1", (0.0, 300_000.0), (40_000.0, 300_000.0)),
        ]
    )


def test_each_aircraft_is_shown_only_the_tankers_it_can_use() -> None:
    """A Hornet has a probe and a Viper a receptacle for the boom."""
    hornet = dtc.tanker_boxes(dtc.HornetCartridge(), _tankers())
    viper = dtc.tanker_boxes(dtc.ViperCartridge(), _tankers())

    assert [box.name for box in hornet] == ["Texaco 1", "Arco 1"]
    assert [box.name for box in viper] == ["Shell 1"]


def test_the_tanker_nearest_the_target_comes_first() -> None:
    boxes = dtc.tanker_boxes(
        dtc.HornetCartridge(), _tankers(), _striking((20_000.0, 290_000.0))
    )

    assert [box.name for box in boxes] == ["Arco 1", "Texaco 1"]


def test_a_box_is_closed_and_encloses_the_orbit() -> None:
    (box,) = dtc.tanker_boxes(dtc.ViperCartridge(), _tankers())

    assert len(box.points) == dtc.BOX_POINTS
    assert box.points[0] == box.points[-1]
    xs = [x for x, _ in box.points]
    ys = [y for _, y in box.points]
    # The leg runs north from 0 to 40 km; the box stands off it by the orbit's width
    # on every side.
    assert min(xs) < 0 < 40_000 < max(xs)
    assert min(ys) < 0 < max(ys)


def test_viper_shares_lines_between_distinct_friendly_tracks() -> None:
    from game.ato.flighttype import FlightType

    data = _tankers()
    for name, kind, side in (
        ("Bandit", FlightType.BARCAP, Player.RED),
        ("Ford 1", FlightType.BARCAP, Player.BLUE),
        ("Relief", FlightType.TARCAP, Player.BLUE),
        ("Magic", FlightType.AEWC, Player.BLUE),
    ):
        track = _orbiting("test", name, (0, 0), (50000, 0))
        track.flight_type, track.friendly = kind, side
        data.flights.append(track)
    assert [b.name for b in dtc.viper_boxes(data, Player.BLUE, None)] == [
        "Shell 1",
        "Ford 1",
        "Magic",
    ]
    assert [b.name for b in dtc.viper_boxes(data, Player.RED, None)] == ["Bandit"]


def test_viper_only_collects_exported_visible_operational_rings() -> None:
    from game.missiongenerator.viperhsd import collect
    from game.data.units import UnitClass
    from game.utils import meters

    groups: list[Any] = []
    country = SimpleNamespace(vehicle_group=groups, ship_group=[])
    mission: Any = SimpleNamespace(
        coalition={"red": SimpleNamespace(countries={1: country})}
    )
    registry: Any = SimpleNamespace(theater_objects={}, front_line_units={})
    for name in ("assigned", "hidden", "dead", "offline", "manpad", "culled"):
        site = SimpleNamespace(
            name=name,
            position=Point(20, 30, TERRAIN),
            max_threat_range=lambda n=name: meters(0 if n == "offline" else 15000),
        )
        unit = SimpleNamespace(
            ground_object=site,
            is_anti_air=True,
            alive=name != "dead",
            unit_type=SimpleNamespace(
                display_name="[CH] HQ-17A",
                unit_class=UnitClass.MANPAD if name == "manpad" else UnitClass.SHORAD,
            ),
            threat_range=meters(15000),
        )
        registry.theater_objects[name] = SimpleNamespace(theater_unit=unit)
        native = SimpleNamespace(type="HQ17A", name=name)
        if name != "culled":
            groups.append(
                SimpleNamespace(
                    name=name, units=[native, native], hidden_on_mfd=name == "hidden"
                )
            )
    (ring,) = collect(mission, registry)
    assert (ring.side, ring.name, ring.label, ring.radius) == (
        Player.RED,
        "assigned",
        "H17",
        15000,
    )


def test_viper_exports_every_registered_mod_air_defence_family() -> None:
    from dcs.vehicles import vehicle_map
    from game.data.radar_db import LAUNCHER_TRACKER_PAIRS
    from game.data.units import UnitClass, ANTI_AIR_UNIT_CLASSES
    from game.dcs.groundunittype import GroundUnitType
    from game.missiongenerator.viperhsd import collect, points
    from game.theater.theatergroup import TheaterGroup, TheaterUnit

    covered = set()
    for kind in vehicle_map.values():
        if kind.__module__.startswith("dcs.") and not kind.id.startswith("CHAP_"):
            continue
        variant = next(GroundUnitType.for_dcs_type(kind), None)
        if not variant or variant.unit_class not in ANTI_AIR_UNIT_CLASSES:
            continue
        if variant.unit_class is UnitClass.MANPAD or not kind.threat_range:
            continue
        # Use the real catalogue, including dependent launchers with working radars.
        site: Any = SimpleNamespace(name="XYZ", position=Point(20, 30, TERRAIN))
        units = [
            TheaterUnit(i, str(i), t, site.position, site)
            for i, t in enumerate([kind, *LAUNCHER_TRACKER_PAIRS.get(kind, ())])
        ]
        group = TheaterGroup(1, "Battery", site.position, units, site)
        site.max_threat_range = group.max_threat_range
        native = SimpleNamespace(
            hidden_on_mfd=False,
            units=[SimpleNamespace(type=u.type.id, name=u.name) for u in units],
        )
        country = SimpleNamespace(vehicle_group=[native], ship_group=[])
        mission: Any = SimpleNamespace(
            coalition={"red": SimpleNamespace(countries={1: country})}
        )
        registry: Any = SimpleNamespace(
            theater_objects={u.name: SimpleNamespace(theater_unit=u) for u in units}
        )
        exported = points(collect(mission, registry), Player.BLUE, None)
        assert len(exported) == 1, kind.id
        assert exported[0]["radius"] == kind.threat_range, kind.id
        assert exported[0]["text"] != "XYZ", kind.id
        covered.add(kind.id)
    assert {"HQ17A", "SAMPT_MLT_Blk1", "S-400 51P6A ln", "CH_SkySabre"} <= covered


@pytest.mark.parametrize("ultimate,expected", [(False, 70000), (True, 30000)])
def test_viper_sampt_altitude_matches_campaign_mod(
    ultimate: bool, expected: int
) -> None:
    from game.missiongenerator.viperhsd import Threat

    data = _tankers()
    data.high_digit_sams_ultimate = ultimate
    data.hsd_threats = [
        Threat(Player.RED, "SAMP/T", (1000, 2000), 200000, "SAMPT_MLT_Blk2", "SAM")
    ]
    card = dtc.cartridge(_game(), Player.BLUE, "F-16C_50", "test", mission_data=data)
    assert card["data"]["MPD"]["THREAT_PTS"][0]["alt"] == expected


def test_viper_custom_points_prioritize_target_and_route_before_slot_limit() -> None:
    from game.missiongenerator.viperhsd import Threat
    from game.ato.flightwaypointtype import FlightWaypointType as WP

    data = _tankers()
    data.hsd_threats = [
        Threat(Player.RED, str(i), (100, 500 + i), 10, "other", "CST")
        for i in range(20)
    ] + [
        Threat(Player.RED, "assigned", (1000, 2000), 15, "HQ17A", "H17"),
        Threat(Player.RED, "crossing", (50, 10), 10, "other", "H7"),
        Threat(Player.BLUE, "own", (0, 0), 30, "other", "OWN"),
    ]
    flight = _striking((100, 0))
    flight.waypoints.insert(
        0, SimpleNamespace(waypoint_type=WP.NAV, position=Point(0, 0, TERRAIN))
    )
    flight.package = SimpleNamespace(
        target=SimpleNamespace(name="assigned", position=Point(1000, 2000, TERRAIN))
    )
    card = dtc.cartridge(
        _game(), Player.BLUE, "F-16C_50", "test", mission_data=data, flight=flight
    )
    mpd = card["data"]["MPD"]
    assert not mpd["mirror_THREAT_PTS"]
    points = mpd["THREAT_PTS"]
    assert [p["text"] for p in points] == ["H17", "H7"] + ["CST"] * 13
    assert [p["id"] for p in points] == [f"THREAT_PTS{i}" for i in range(56, 71)]
    assert all(p["def_num"] == 1 and p["ring"] for p in points)
    assert (points[0]["x"], points[0]["y"], points[0]["radius"]) == (1000, 2000, 15)
    crewed = _flight_data("F-16C_50")
    crewed.package, crewed.waypoints = flight.package, flight.waypoints
    data.flights.append(crewed)
    manual = dtc.cartridge(
        _game(), Player.BLUE, "F-16C_50", "manual", mission_data=data
    )
    assert manual["data"]["MPD"]["THREAT_PTS"] == points


def test_the_hornet_takes_the_boxes_on_its_faor_lines() -> None:
    boxes = dtc.tanker_boxes(dtc.HornetCartridge(), _tankers())
    sa = dtc.HornetCartridge().sections([], [], boxes)["SA"]

    faor = sa["FAOR_FLOT"]["FAOR"]
    assert [line["note"] for line in faor] == ["Texaco 1", "Arco 1"]
    assert [point["id"] for point in faor[0]["points"]] == [
        f"FAOR_1_PT_{n}" for n in range(1, 6)
    ]
    # The page draws the selected line only, so the first one has to be selected.
    assert sa["Default_FAOR_Line"] == 1
    assert dtc.HornetCartridge().sections([], [])["SA"]["Default_FAOR_Line"] == (
        dtc.NONE
    )


def test_the_viper_s_boxes_leave_the_front_the_rest_of_its_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    long_front = [
        dtc.Front(f"Front {n}", ((n * 30_000.0, 0.0), (n * 30_000.0 + 10_000.0, 5.0)))
        for n in range(20)
    ]
    monkeypatch.setattr(dtc, "fronts_of", lambda theater: long_front)
    tankers = _tankers()
    tankers.flights.append(
        _orbiting("KC_10_Extender", "Shell 2", (0.0, 50_000.0), (40_000.0, 50_000.0))
    )

    built = dtc.cartridge(
        _game(), Player.BLUE, "F-16C_50", "Escalation", mission_data=tankers
    )
    points = built["data"]["MPD"]["GEO_LINES"]

    assert len(points) == dtc.ViperCartridge.max_line_points
    front = [point for point in points if point["L1"]]
    assert len(front) == 25 - 2 * dtc.BOX_POINTS
    assert [point["note"] for point in points if point["L2"]] == ["Shell 1"] * 5
    assert [point["note"] for point in points if point["L3"]] == ["Shell 2"] * 5


# ------------------------------------------------------- the Viper's countermeasures


def test_the_countermeasure_programs_are_only_written_when_asked_for() -> None:
    viper = dtc.cartridge(_game(), Player.BLUE, "F-16C_50", "Escalation")
    assert "CMDS" not in viper["data"]["MPD"]

    hornet = dtc.cartridge(
        _game(countermeasures=True), Player.BLUE, "FA-18C_hornet", "Escalation"
    )
    assert "CMDS" not in json.dumps(hornet)


def test_man_1_is_flares_and_man_6_chaff_both_from_the_stick() -> None:
    built = dtc.cartridge(
        _game(countermeasures=True), Player.BLUE, "F-16C_50", "Escalation"
    )
    cmds = built["data"]["MPD"]["CMDS"]
    programs = cmds["CMDSProgramSettings"]

    assert list(programs) == [
        "MAN1", "MAN2", "MAN3", "MAN4", "MAN5", "MAN6", "AUTO1", "AUTO2", "AUTO3", "BYP"
    ]  # fmt: skip
    assert programs["MAN1"]["Chaff"]["BurstQuantity"] == 0
    assert programs["MAN1"]["Flare"]["BurstQuantity"] > 0
    assert programs["MAN6"]["Flare"]["BurstQuantity"] == 0
    assert programs["MAN6"]["Chaff"]["BurstQuantity"] > 0
    # Every other program is the module's own, written whole.
    assert programs["MAN5"]["Chaff"]["SalvoQuantity"] == 20
    assert set(programs["AUTO2"]) == {"Chaff", "Flare", "Other1", "Other2"}
    # Automatic choices also come from the module's exported threat table.
    assert set(cmds) == {"CMDSBingoSettings", "CMDSProgramSettings", "CMDSPrograms"}


@installed
def test_the_stock_programs_are_the_module_s_own() -> None:
    """A DCS update that retunes a program fails here rather than in the cockpit."""
    import re

    text = (VIPER / "CMDS_defs.lua").read_text(encoding="utf-8")
    block = text[text.index("CMDSProgramSettings") : text.index("CMDSPrograms =")]
    found = re.findall(
        r"(\w+) = \{\s*BurstQuantity = ([\d.]+),\s*BurstInterval = ([\d.]+),"
        r"\s*SalvoQuantity = ([\d.]+),\s*SalvoInterval = ([\d.]+),?\s*\}",
        block,
    )
    values = [tuple(float(v) for v in match[1:]) for match in found]
    # Four dispensers a program, in the order the file lists the programs.
    assert [match[0] for match in found[:4]] == ["Chaff", "Flare", "Other1", "Other2"]
    ours = [
        dispenser
        for chaff, flare in dtc.STOCK_CMDS_PROGRAMS.values()
        for dispenser in (chaff, flare, dtc.STOCK_OTHER, dtc.STOCK_OTHER)
    ]
    assert values == [tuple(float(v) for v in dispenser) for dispenser in ours]


@installed
def test_the_loader_reads_the_programs_where_they_are_written() -> None:
    """DCS's sample cartridges keep them at data.CMDS, where the loader does not look:
    it reads them inside the MPD section."""
    loader = (VIPER.parent / "F-16C_50_DTC.lua").read_text(encoding="utf-8")

    mpd = loader.index('if i == "MPD"')
    assert loader.index("tbl[i].CMDS.CMDSProgramSettings") > mpd


# ------------------------------------------------------------ the Viper's ROE tab


def test_a_family_takes_the_side_of_whoever_alone_flies_it() -> None:
    game = _game(
        roe=True,
        blue=("F-16C_50", "KC-135", "FA-18C_hornet"),
        red=("MiG-29S", "F-16A", "Tu-95MS"),
    )

    built = dtc.cartridge(game, Player.BLUE, "F-16C_50", "Escalation")
    roe = built["data"]["MPD"]["ROE"]
    sides = {row["group_name"]: row["sovereignty"] for row in roe["List"]}

    assert sides["KC-135"] == sides["F/A-18"] == dtc.FRIENDLY
    assert sides["MiG-29"] == sides["Tu-95"] == dtc.HOSTILE
    # Both fly an F-16, so an F-16 is nobody's until it is identified otherwise.
    assert sides["F-16"] == dtc.UNKNOWN
    # Nobody flies a Tornado: it stays where the module starts it.
    assert sides["Tornado GR4"] == dtc.UNKNOWN
    # Every row, in the module's order, since the loader replaces the list whole.
    assert [row["group_name"] for row in roe["List"]] == list(dtc.ROE_FAMILIES)
    assert roe["Settings"] == {"TypeSovereignty": True, "Mode4Status": True}


def test_the_roe_table_is_left_to_the_module_when_switched_off() -> None:
    built = dtc.cartridge(_game(), Player.BLUE, "F-16C_50", "Escalation")

    assert "ROE" not in built["data"]["MPD"]


@installed
def test_the_families_are_the_module_s_own() -> None:
    """The rows and their order are ROE_defs.lua's, and every unit threat_base.lua
    puts in a family is in ours: a DCS update that adds a variant fails here."""
    import re

    rows = re.findall(
        r'group_name = "([^"]+)"', (VIPER / "ROE_defs.lua").read_text(encoding="utf-8")
    )
    assert rows == list(dtc.ROE_FAMILIES)

    base = (VIPER.parent / "threat_base.lua").read_text(encoding="utf-8")
    for chunk in base.split('group_name = "')[1:]:
        family = chunk[: chunk.index('"')]
        if family not in dtc.ROE_FAMILIES:
            continue
        units = {unit for unit in re.findall(r'unit_type = "([^"]*)"', chunk) if unit}
        assert units <= set(dtc.ROE_FAMILIES[family]), (family, units)


# ---------------------------------------------------------------------- the Apache


def _site(
    name: str,
    x: float,
    *types: str,
    side: Player = Player.RED,
    shown: bool = True,
    dead: bool = False,
    gun: bool = False,
) -> Any:
    from game.data.units import UnitClass

    units = [
        SimpleNamespace(
            alive=True,
            is_anti_air=True,
            type=SimpleNamespace(id=unit_type),
            # A radar reaches nothing; everything else here does.
            threat_range=SimpleNamespace(meters=0.0 if "EWR" in unit_type else 9000.0),
            unit_type=SimpleNamespace(
                unit_class=UnitClass.AAA if gun else UnitClass.LAUNCHER
            ),
        )
        for unit_type in types
    ]
    return SimpleNamespace(
        name=name,
        position=SimpleNamespace(x=x, y=0.0),
        control_point=SimpleNamespace(captured=side),
        is_dead=dead,
        has_aa=bool(units),
        units=units,
        shown=shown,
    )


def _with_sites(monkeypatch: pytest.MonkeyPatch, *sites: Any) -> Any:
    import game.mfd

    monkeypatch.setattr(game.mfd, "shows_on_mfd", lambda site, settings: site.shown)
    built = _game()
    built.theater.ground_objects = list(sites)
    return built


def test_the_apache_keeps_the_flight_plan_the_mission_gives_it() -> None:
    built = dtc.cartridge(_game(), Player.BLUE, "AH-64D_BLK_II", "Escalation")
    mission = built["data"]["NAV"]["Mission_1"]

    assert built["data"]["NAV"]["MissionFile"] == 1
    assert mission["Points"]["WPTHZ"] == {"isEnabled": False, "POINTS": []}
    assert mission["Points"]["CTRLM"]["isEnabled"] is False
    assert not any(route["isEnabled"] for route in mission["Routes"])
    assert mission["ADF"]["isEnabled"] is False
    # And the points the player saves stay on the kneeboard, numbered from the route.
    assert dtc.steerpoint_numbers("AH-64D_BLK_II", 9, 2) == [10, 11]


def test_the_apache_s_front_carries_on_from_line_to_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A TSD line holds four points; the front goes on in the next one."""
    bars = [
        _bar(f"Front {n}", (n * 20.0, 0.0), (n * 20.0 + 10.0, float(n)))
        for n in range(5)
    ]
    monkeypatch.setattr(dtc, "fronts_of", lambda theater: bars)

    built = dtc.cartridge(_game(), Player.BLUE, "AH-64D_BLK_II", "Escalation")
    lines = built["data"]["NAV"]["Mission_1"]["Lines"]

    assert [len(line["vertices"]) for line in lines] == [4, 4, 4]
    assert all(line["type_num"] == dtc.APACHE_FLOT_LINE for line in lines)
    for before, after in zip(lines, lines[1:]):
        assert before["vertices"][-1] == after["vertices"][0]


def test_the_apache_is_shown_the_enemy_air_defence_the_displays_may_show(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    game = _with_sites(
        monkeypatch,
        _site("SA-6 far", 90_000.0, "Kub 2P25 ln", "Kub 1S91 str"),
        _site("Guns", 10_000.0, "ZU-23 Emplacement", gun=True),
        _site("Unknown SAM", 50_000.0, "a mod launcher"),
        _site("Ours", 20_000.0, "Hawk ln", side=Player.BLUE),
        _site("Not on the displays", 30_000.0, "Osa 9A33 ln", shown=False),
        _site("Destroyed", 40_000.0, "Tor 9A331", dead=True),
        _site("Radar", 95_000.0, "55G6 EWR"),
    )
    flight = SimpleNamespace(
        waypoints=[
            SimpleNamespace(
                waypoint_type=SimpleNamespace(name="TARGET_POINT"),
                position=SimpleNamespace(x=100_000.0, y=0.0),
            )
        ]
    )

    built = dtc.cartridge(
        game, Player.BLUE, "AH-64D_BLK_II", "Escalation", flight=flight
    )
    targets = built["data"]["NAV"]["Mission_1"]["Points"]["TGT"]

    assert targets["isEnabled"] is True
    # Nearest the target first, each under the TSD's own symbol when it has one.
    assert [(p["note"], p["id"], p["text"]) for p in targets["POINTS"]] == [
        ("SA-6 far", 8, "T01"),
        ("Unknown SAM", dtc.APACHE_GENERIC_AIR_DEFENCE, "T02"),
        ("Guns", dtc.APACHE_AIR_DEFENCE_GUN, "T03"),
    ]


APACHE = DCS / "AH-64D/DTC/NAV"


@installed
def test_the_apache_symbols_are_the_module_s_own() -> None:
    import re

    points = (APACHE / "Points.lua").read_text(encoding="utf-8")
    start = points.index("TGT = {")
    # The list ends where the table of point kinds does, at the first closing brace
    # in the first column.
    targets = points[start : points.index("\n}", start)]
    symbols = {
        int(number): text
        for text, number in re.findall(r'text = "([^"]+)",\s*id = (\d+)', targets)
    }
    assert symbols[8].startswith("6 (SA-6")
    assert symbols[dtc.APACHE_GENERIC_AIR_DEFENCE].startswith("GU ")
    assert symbols[dtc.APACHE_AIR_DEFENCE_GUN].startswith("AA ")
    assert symbols[dtc.APACHE_NAVAL_AIR_DEFENCE].startswith("NV ")
    assert set(dtc.APACHE_THREAT_SYMBOLS.values()) <= set(symbols)

    lines = (APACHE / "Lines.lua").read_text(encoding="utf-8")
    kinds = re.findall(r'name = "(\w+)",\s*caption', lines)
    assert kinds[dtc.APACHE_FLOT_LINE - 1] == "FLOT"

    routes = (APACHE / "Routes.lua").read_text(encoding="utf-8")
    assert re.findall(r'Name = "([^"]+)"', routes)[:10] == list(dtc.APACHE_ROUTES)


def test_a_point_above_the_ground_is_written_above_sea_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The module keeps a steerpoint's altitude above sea level. A target's 0 above the
    ground, written as it stood, put the point under the ground, and a weapon sent to
    the steerpoint struck short of it."""
    from game import elevation

    monkeypatch.setattr(elevation, "elevation_m", lambda lat, lng: 37.0)

    target = _waypoint("TARGET", 1.0, 1.0, alt_m=0.0, alt_type="RADIO")
    low = _waypoint("LOW", 1.0, 1.0, alt_m=150.0, alt_type="RADIO")
    high = _waypoint("NAV", 1.0, 1.0, alt_m=6096.0)

    assert [dtc.above_sea_level(w) for w in (target, low, high)] == [
        37.0,
        187.0,
        6096.0,
    ]


def test_with_no_elevation_to_be_had_the_point_stays_as_it_was(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from game import elevation

    monkeypatch.setattr(elevation, "elevation_m", lambda lat, lng: None)

    target = _waypoint("TARGET", 1.0, 1.0, alt_m=0.0, alt_type="RADIO")

    assert dtc.above_sea_level(target) == 0.0
