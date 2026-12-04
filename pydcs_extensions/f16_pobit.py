"""Selectable stores from the F-16V PoBIT 2.95 mission-editor catalogue."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from dcs.weapons_data import weapon_ids

from .f16i_idf.f16i_idf import F16IDFPylon4, F16IDFPylon6

VARIANT = "F-16V PoBIT"
DCS_ID = "F-16C_50"
AUX = "{F16V_aux_02}"
PIDS = "{F16V_pids_plus_EWNS}"
CFT = "{F16V_cft_03}"

# The IDF extension can add these stores to the same pydcs Block 50 at runtime.
idf_stores = {
    assignment[1]["clsid"]
    for pylon in (F16IDFPylon4, F16IDFPylon6)
    for assignment in vars(pylon).values()
    if isinstance(assignment, tuple)
}

# Membership is variant-specific even though DCS uses the Block 50 unit and payload file.
stations_by_clsid: dict[str, tuple[int, ...]] = {}
wing = (3, 4, 6, 7)
outer_wing = (3, 7)


def _store(
    clsid: str,
    name: str,
    weight: float,
    stations: tuple[int, ...],
    settings: list[dict[str, Any]] | None = None,
) -> None:
    data: dict[str, Any] = {"clsid": clsid, "name": name, "weight": weight}
    if settings:
        data["settings"] = settings
    weapon_ids[clsid] = data
    stations_by_clsid[clsid] = stations


_store(AUX, "AUX - landing drag chute", 0, (14,))
_store(
    CFT, "Conformal tanks - 1388 kg fuel (3060 lb)", 408.2 + 3060 * 0.45359237, (13,)
)
_store("{F16V_aaq13_pod}", "AN/AAQ-13 navigation pod", 204.6, (10,))
_store(
    PIDS,
    "PIDS+ (AAR-57 MWS and ALQ-165)",
    0,
    (15,),
    [
        {
            "id": f"F16V_PIDS_{side}_{kind}",
            "label": f"{label} {kind.lower()}",
            "control": "spinbox",
            "defValue": default,
            "min": 0,
            "max": 90,
        }
        for side, label, kind, default in (
            ("L", "Left", "CHAFF", 60),
            ("L", "Left", "FLARE", 30),
            ("R", "Right", "CHAFF", 30),
            ("R", "Right", "FLARE", 60),
        )
    ],
)

for model in ("D", "C7"):
    _store(
        f"{{POBIT_F16V_AIM120{model}}}", f"AIM-120{model}", 161.48, (1, 2, 3, 7, 8, 9)
    )

gbu12: Any = weapon_ids["{DB769D48-67D7-42ED-A2BE-108D566C8B1E}"]
laser_settings = [s for s in gbu12.get("settings", []) if s["id"] == "laser_code"]
for sdb in (39, 53):
    for count in range(1, 5):
        _store(
            f"{{F16V_BRU61_{count}*GBU{sdb}}}",
            f"BRU-61/A - {count} x GBU-{sdb}/B",
            145 + 130 * count,
            outer_wing,
            laser_settings if sdb == 53 else None,
        )

for model, mass in (("M151", 134.5), ("M282", 148.5)):
    for suffix, pods, stations in (
        ("", 1, wing),
        ("_BRU42_2L", 2, (3, 4)),
        ("_BRU42_2R", 2, (6, 7)),
        ("_BRU42_3", 3, wing),
    ):
        _store(
            f"{{POBIT_F16V_APKWS_{model}{suffix}}}",
            f"{pods} x LAU-131 - {7 * pods} x APKWS {model}",
            mass * pods + (47.6 if pods > 1 else 0),
            stations,
        )

for suffix, name, weight, mounts in (
    ("SIAW", "AGM-88J SiAW", 361, wing),
    ("AGM88E", "AGM-88E AARGM", 406.4, wing),
    ("AGM88F", "AGM-88F HARM", 406.4, wing),
    ("AGM154C", "AGM-154C JSOW", 485, outer_wing),
    ("BRU57_2_AGM154C", "BRU-57 - 2 x AGM-154C JSOW", 1082, outer_wing),
    ("AGM158", "AGM-158B JASSM-ER", 675, outer_wing),
    ("AGM84H", "AGM-84H SLAM-ER", 675, wing),
    ("AGM84K", "AGM-84K SLAM-ER", 675, wing),
    ("AWW13", "AN/AWW-13 data link pod", 200, (5,)),
):
    _store(f"{{POBIT_F16V_{suffix}}}", name, weight, mounts)

# On the current mod PIDS+ is a single EWNS entry. The old per-store PIDS+
# aliases are marked obsolete. LAU-88 racks on either wing conflict with EWNS.
_pids_conflicts = {
    "LAU_88_AGM_65D_ONE",
    "{DAC53A2F-79CA-42FF-A77A-F5649B601308}",
    "LAU_88_AGM_65H",
    "LAU_88_AGM_65H_3",
    "{E6A6262A-CA08-4B3D-B030-E1A993B98452}",
    "{E6A6262A-CA08-4B3D-B030-E1A993B98453}",
    "LAU_88_AGM_65H_2_L",
    "LAU_88_AGM_65H_2_R",
}


def compatible_payload(is_pobit: bool, pylons: Iterable[tuple[int, str]]) -> bool:
    has_pids = False
    conflicts_with_pids = False
    for station, clsid in pylons:
        allowed = stations_by_clsid.get(clsid)
        if is_pobit and clsid in idf_stores:
            return False
        if (
            is_pobit
            and station > 12
            and clsid not in ("", "<CLEAN>")
            and allowed is None
        ):
            return False
        if allowed is not None and (not is_pobit or station not in allowed):
            return False
        has_pids |= clsid == PIDS
        conflicts_with_pids |= station in (3, 7) and clsid in _pids_conflicts
    return not (has_pids and conflicts_with_pids)
