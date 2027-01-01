"""Selectable stores from the F-16V PoBIT 3.5.6 mission-editor catalogue."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from dcs.weapons_data import weapon_ids

from .f16i_idf.f16i_idf import F16IDFPylon4, F16IDFPylon6

VARIANT = "F-16V PoBIT"
VERSION = "3.5.6"
DCS_ID = "F-16C_50"
AUX = "{F16V_aux_02}"
PIDS = "{F16V_pids_plus_EWNS}"
PIDSU = "{POBIT_F16V_PIDSU_FUM}"
PIDS_SELECTORS = {PIDS, PIDSU}
PIDS_CONFLICT_MESSAGE = (
    "PIDS+ and PIDSU require both wing racks. Remove air-to-air missiles, "
    "ACMI pods, LAU-88 racks or explicit Clean selections from stations 3 and 7."
)
CFT = "{F16V_cft_03}"
CFT2 = "{POBIT_F16V_CFT2}"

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

# Beast Loadouts also adds mounts for existing DCS stores. Keep their stock
# stations and definitions intact for the other variants sharing this DCS ID.
extra_stations = {
    "{GBU-38}": (4, 6),
    "{BRU57_2*GBU-38}": (4, 6),
    "{BRU57_2*CBU-103}": (4, 6),
    "{BRU57_2*CBU-105}": (4, 6),
    "{TER_9A_2L*GBU-12}": (4,),
    "{TER_9A_2R*GBU-12}": (6,),
    "{TER_9A_2L*BDU-50LGB}": (4,),
    "{TER_9A_2R*BDU-50LGB}": (6,),
}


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


_store(AUX, "AUX Type 1 - landing drag chute", 0, (14,))
for number in (2, 3):
    _store(f"{{POBIT_F16V_AUX_TYPE{number}}}", f"AUX Type {number}", 0, (14,))
for number, tank in enumerate((CFT, CFT2), 1):
    _store(
        tank,
        f"CFT{number} - Conformal tanks - 1388 kg fuel (3060 lb)",
        408.2 + 3060 * 0.45359237,
        (13,),
    )
_store("{F16V_aaq13_pod}", "AN/AAQ-13 navigation pod", 204.6, (10,))
_pids_defaults = {
    "F16V_PIDS_L_CHAFF": 60,
    "F16V_PIDS_L_FLARE": 30,
    "F16V_PIDS_R_CHAFF": 30,
    "F16V_PIDS_R_FLARE": 60,
}
_pids_settings = [
    {
        "id": key,
        "label": label,
        "control": "comboList",
        "defValue": _pids_defaults[key],
        "values": [{"id": n, "dispName": str(n)} for n in (0, 30, 60, 90)],
    }
    for key, label in (
        ("F16V_PIDS_L_CHAFF", "Left chaff"),
        ("F16V_PIDS_L_FLARE", "Left flares"),
        ("F16V_PIDS_R_CHAFF", "Right chaff"),
        ("F16V_PIDS_R_FLARE", "Right flares"),
    )
]
_store(PIDS, "PIDS+ (AAR-57 MWS and ALQ-165)", 0, (15,), _pids_settings)
_store(PIDSU, "PIDSU FUM", 0, (15,), _pids_settings)


def pids_load(
    settings: Mapping[str, Any], body_chaff: int, body_flare: int
) -> tuple[int, int, dict[str, int]]:
    """Mirror PIDSLoad.lua's rearm step when writing a mission outside the editor."""
    saved = {
        "F16V_PIDS_BODY_CHAFF": body_chaff,
        "F16V_PIDS_BODY_FLARE": body_flare,
        "F16V_PIDS_MAGAZINES": 1,
    }

    def rounded(key: str, capacity: int) -> int:
        # Older presets used individual rounds. Each rack takes three magazines.
        count = int(settings.get(key, _pids_defaults[key]))
        return max(0, min(capacity, (count + 15) // 30 * 30))

    chaff, flare = body_chaff, body_flare
    for side in ("L", "R"):
        prefix = f"F16V_PIDS_{side}_"
        saved[prefix + "FITTED"] = 1
        c = saved[prefix + "CHAFF"] = rounded(prefix + "CHAFF", 90)
        f = saved[prefix + "FLARE"] = rounded(prefix + "FLARE", 90 - c)
        chaff += c
        flare += f
    return chaff, flare, saved


for model, label in (("D", "AIM-120D3"), ("C7", "AIM-120C-7")):
    _store(f"{{POBIT_F16V_AIM120{model}}}", label, 161.48, (1, 2, 3, 7, 8, 9))
_store("{POBIT_F16V_AIM2000}", "AIM-2000 IRIS-T", 112.49090776, (1, 2, 3, 7, 8, 9))

gbu12: Any = weapon_ids["{DB769D48-67D7-42ED-A2BE-108D566C8B1E}"]
laser_settings = [s for s in gbu12.get("settings", []) if s["id"] == "laser_code"]
jdam: Any = weapon_ids["{GBU-38}"]
ljdam_settings = jdam.get("settings", []) + laser_settings
for suffix, name, weight, mounts, options in (
    ("LJDAM_ER", "GBU-62 LJDAM-ER", 241, wing, ljdam_settings),
    (
        "BRU57_2_LJDAM_ER",
        "BRU-57 - 2 x GBU-62 LJDAM-ER",
        594,
        outer_wing,
        ljdam_settings,
    ),
    ("GBU54", "GBU-54/B LJDAM", 241, wing, ljdam_settings),
    ("BRU57_2_GBU54", "BRU-57 - 2 x GBU-54/B LJDAM", 573, wing, ljdam_settings),
    ("TER9_3_GBU38", "TER-9/A - 3 x GBU-38 JDAM", 770.6, wing, jdam["settings"]),
    ("TER9_3_GBU54", "TER-9/A - 3 x GBU-54/B LJDAM", 770.6, wing, ljdam_settings),
    ("BRU57_2_GBU12", "BRU-57 - 2 x GBU-12", 645, wing, gbu12["settings"]),
):
    _store(f"{{POBIT_F16V_{suffix}}}", name, weight, mounts, options)

for sdb, label in ((39, "GBU-39/B SDB"), (53, "GBU-53/B SDB II")):
    for count in range(1, 5):
        _store(
            f"{{F16V_BRU61_{count}*GBU{sdb}}}",
            f"BRU-61/A - {count} x {label}",
            145 + 130 * count,
            outer_wing,
            laser_settings if sdb == 53 else None,
        )

for model, source in (
    ("M151", "{LAU-131 - 7 AGR-20A}"),
    ("M282", "{LAU-131 - 7 AGR-20 M282}"),
):
    pod: Any = weapon_ids[source]
    for suffix, pods, stations in (
        ("", 1, wing),
        ("_BRU42_2L", 2, (3, 4)),
        ("_BRU42_2R", 2, (6, 7)),
        ("_BRU42_3", 3, wing),
    ):
        _store(
            f"{{POBIT_F16V_APKWS_{model}{suffix}}}",
            f"TER-9/A - {pods} x LAU-131 - {7 * pods} x APKWS {model}",
            pod["weight"] * pods + 47.6,
            stations,
            pod.get("settings"),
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

all_mounts = stations_by_clsid | extra_stations

# PIDSLoad.lua disables both wing racks if either station loses its rack.
# An empty station keeps the rack, whereas DCS's explicit <CLEAN> removes it.
_pids_conflicts = {
    "<CLEAN>",
    "{AIS_ASQ_T50}",
    "{9BFD8C90-F7AE-4e90-833B-BFD0CED0E536}",
    "{AIM-9P3}",
    "{AIM-9P5}",
    "{AIM-9L}",
    "{6CEB49FC-DED8-4DED-B053-E1F033FF72D3}",
    "{5CE2FF2A-645A-4197-B48D-8720AC69394F}",
    "CATM-9M",
    "{C8E06185-7CD6-4C90-959F-044679E90751}",
    "{40EF17B7-F508-45de-8566-6FFECC0C1AB8}",
    "{POBIT_F16V_AIM120D}",
    "{POBIT_F16V_AIM120C7}",
    "{POBIT_F16V_AIM2000}",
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
        if station in (4, 6) and clsid in extra_stations:
            if not is_pobit or station not in extra_stations[clsid]:
                return False
        has_pids |= clsid in PIDS_SELECTORS
        conflicts_with_pids |= station in (3, 7) and clsid in _pids_conflicts
    return not (has_pids and conflicts_with_pids)
