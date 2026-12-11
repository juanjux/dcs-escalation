"""Runway ILS frequencies survive missing links in the airport catalog."""

from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest
from dcs.terrain import Kola
from dcs.terrain.terrain import Runway, RunwayApproach

from game.dcs.beacons import BeaconType, Beacons
from game.missiongenerator.kneeboard import BriefingPage
from game.runways import RunwayData


@pytest.mark.parametrize("name, hertz", [("14", 110300000), ("32", 109900000)])
def test_kallax_ils_reaches_the_kneeboard(name: str, hertz: int) -> None:
    terrain = Kola()
    theater = cast(Any, SimpleNamespace(terrain=terrain))
    airport = terrain.airports["Kallax"]
    runway = next(
        r
        for r in RunwayData.for_pydcs_airport(theater, airport)
        if r.runway_name == name
    )
    assert runway.ils is not None and runway.ils.hertz == hertz
    page = cast(Any, SimpleNamespace(format_frequency=str))
    row = BriefingPage.airfield_info_row(page, "Arrival", runway)
    assert row[4] == str(runway.ils) and row[5] == name


@pytest.mark.parametrize(
    "change",
    [
        {"direction": None},
        {"direction": float("nan")},
        {"direction": 90},
        {"position_x": 1000000},
        {"hertz": None},
    ],
)
def test_incomplete_or_unrelated_localizer_is_not_used(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    terrain = Kola()
    theater = cast(Any, SimpleNamespace(terrain=terrain))
    airport = terrain.airports["Kallax"]
    localizer = replace(Beacons.with_id("airfield15_1", theater), **change)
    glideslope = Beacons.with_id("airfield15_2", theater)
    monkeypatch.setattr(
        Beacons, "for_airport", classmethod(lambda *_: iter([localizer, glideslope]))
    )
    assert (
        RunwayData.for_pydcs_runway_runway(
            theater, airport, airport.runways[0].main
        ).ils
        is None
    )


def test_localizer_without_a_glideslope_is_not_reported_as_ils(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    terrain = Kola()
    theater = cast(Any, SimpleNamespace(terrain=terrain))
    airport = terrain.airports["Kallax"]
    localizer = Beacons.with_id("airfield15_1", theater)
    monkeypatch.setattr(
        Beacons, "for_airport", classmethod(lambda *_: iter([localizer]))
    )
    assert (
        RunwayData.for_pydcs_runway_runway(
            theater, airport, airport.runways[0].main
        ).ils
        is None
    )


def test_unlinked_ils_does_not_guess_between_parallel_runways() -> None:
    terrain = Kola()
    theater = cast(Any, SimpleNamespace(terrain=terrain))
    airport = terrain.airports["Kallax"]
    airport.runways.append(
        Runway(
            None,
            "14R-32L",
            RunwayApproach("14R", 140, []),
            RunwayApproach("32L", 320, []),
        )
    )
    assert all(r.ils is None for r in RunwayData.for_pydcs_airport(theater, airport))


def test_linked_ils_is_not_reused_for_the_opposite_runway() -> None:
    terrain = Kola()
    theater = cast(Any, SimpleNamespace(terrain=terrain))
    runways = list(
        RunwayData.for_pydcs_airport(theater, terrain.airports["Kemi Tornio"])
    )
    assert runways[0].runway_name == "18" and runways[0].ils is None
    assert runways[1].runway_name == "36"
    assert runways[1].ils is not None and runways[1].ils.hertz == 110900000


def test_ils_frequency_must_be_in_the_receiver_band() -> None:
    terrain = Kola()
    theater = cast(Any, SimpleNamespace(terrain=terrain))
    # DCS labels these as ILS beacons, but their frequency is 212 MHz.
    assert all(
        runway.ils is None
        for runway in RunwayData.for_pydcs_airport(theater, terrain.airports["Ivalo"])
    )


def test_airport_beacons_require_the_exact_airport_id() -> None:
    theater = cast(Any, SimpleNamespace(terrain=Kola()))
    beacons = list(Beacons.for_airport(theater, 15))
    assert len(beacons) == 4
    assert {beacon.name for beacon in beacons} == {"KALLAX"}
    assert (
        sum(b.beacon_type is BeaconType.BEACON_TYPE_ILS_GLIDESLOPE for b in beacons)
        == 2
    )
