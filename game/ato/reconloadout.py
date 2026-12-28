"""Choose a reconnaissance loadout from the aircraft's DCS stations."""

from __future__ import annotations

import datetime
import re
from collections import defaultdict
from collections.abc import Iterable
from itertools import product

from game.data.weapons import Pylon, Weapon, WeaponType
from game.dcs.aircrafttype import AircraftType
from game.factions.faction import Faction

# Some DCS modules and mods define missiles outside the campaign catalogue.
_EXTRA_AAM = re.compile(
    r"\bAAM\b|air-to-air missile|^(?:MICA |PL-5EII|Matra Magic|LAU-7 with Magic|"
    r"IRIS-T|AIM-132|R-73 |ATAM - )",
    re.IGNORECASE,
)
_DOUBLE_RACK = re.compile(r"\b2\s*x|\bx\s*2\b", re.IGNORECASE)
# FLIR and TV pods with no laser designator are also useful for observation.
_OBSERVATION_PODS = {"T220 FLIR/LDT pod", "AN/AAR-45 FLIR pod", "Mercury LLTV pod"}
_PAIRED_ECM = {
    "L005 Sorbtsiya ECM pod",
    "L175V Khibiny ECM pod",
    "MPS-410",
    "RKL609 ECM Pod",
    "SAP-518 ECM pod",
}


def missile_count(store: Weapon) -> int:
    if store.is_training_or_non_combat or "ASM/AShM" in store.name:
        return 0
    group = store.weapon_group
    if group.type is WeaponType.AAM or (
        group.type is WeaponType.UNKNOWN and _EXTRA_AAM.search(store.name)
    ):
        return 2 if _DOUBLE_RACK.search(f"{group.name} {store.name}") else 1
    return 0


def equipment(stores: Iterable[Weapon]) -> tuple[int, bool, bool]:
    missiles = 0
    tgp = ecm = False
    for store in stores:
        missiles += missile_count(store)
        tgp |= (
            store.weapon_group.type is WeaponType.TGP
            or store.weapon_group.name in _OBSERVATION_PODS
        )
        ecm |= store.weapon_group.type is WeaponType.JAMMER
    return min(missiles, 2), tgp, ecm


def _preference(store: Weapon) -> tuple[int, float, str]:
    return (
        -(store.weapon_group.introduction_year or 0),
        store.pydcs_data.get("weight") or 0,
        store.clsid,
    )


def recon_pylons(
    aircraft: AircraftType,
    restrictions: tuple[datetime.date, Faction] | None = None,
) -> dict[int, Weapon]:
    """Fit the available equipment together, including on shared stations."""
    singles: dict[int, Weapon] = {}
    doubles: dict[int, Weapon] = {}
    sensors: list[dict[int, Weapon]] = []
    cameras: list[dict[int, Weapon]] = []
    jammers: list[dict[int, Weapon]] = []
    pairs: dict[str, dict[int, Weapon]] = defaultdict(dict)
    for pylon in Pylon.iter_pylons(aircraft):
        n = pylon.number
        allowed = pylon.available_on(*restrictions) if restrictions else pylon.allowed
        for store in sorted(allowed, key=_preference):
            group = store.weapon_group
            if store.is_training_or_non_combat or "AI Only" in store.name:
                continue
            if not aircraft.supports_payload({n: {"CLSID": store.clsid}}):
                continue
            if group.type is WeaponType.TGP:
                sensors.append({n: store})
            elif group.name in _OBSERVATION_PODS:
                cameras.append({n: store})
            elif group.type is WeaponType.JAMMER:
                if group.name in _PAIRED_ECM:
                    pairs[group.name][n] = store
                else:
                    jammers.append({n: store})
            elif count := missile_count(store):
                (doubles if count == 2 else singles).setdefault(n, store)
    # Some mods expose a whole ECM fit as a single selectable station.
    jammers.extend(pairs.values())
    sensors.extend(cameras)
    if jammers:
        stations = sorted({station for option in jammers for station in option})
        middle = stations[(len(stations) - 1) // 2]
        jammers.sort(key=lambda option: abs(next(iter(option)) - middle))

    # Try the pod combinations before reserving missile stations. For example,
    # an A-10 can carry two Sidewinders on one rail and ECM on the other.
    best: dict[int, Weapon] = {}
    score = (0, False, False)
    for sensor, jammer in product([*sensors, {}], [*jammers, {}]):
        if sensor.keys() & jammer.keys():
            continue
        fit = sensor | jammer
        free = sorted(singles.keys() - fit.keys())
        dual = sorted(doubles.keys() - fit.keys())
        if len(free) >= 2:
            for n in (free[0], free[-1]):
                fit[n] = singles[n]
        elif dual:
            fit[dual[0]] = doubles[dual[0]]
        elif free:
            fit[free[0]] = singles[free[0]]
        if not aircraft.supports_payload(
            {n: {"CLSID": w.clsid} for n, w in fit.items()}
        ):
            continue
        candidate = equipment(fit.values())
        if candidate > score:
            best, score = fit, candidate
    return best
