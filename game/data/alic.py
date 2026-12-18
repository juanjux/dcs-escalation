import re
from functools import lru_cache
from pathlib import Path
from typing import ClassVar

from dcs import lua
from dcs.vehicles import AirDefence

from game.theater.theatergroup import TheaterUnit


@lru_cache(maxsize=4)
def _read_string_ids(path: Path, _modified_ns: int, _size: int) -> dict[str, int]:
    try:
        text = path.read_text(encoding="utf-8-sig")
        # DCS and the CurrentHill patch put literal unit IDs in this table,
        # after the native assignments that reference other cockpit scripts.
        start = re.search(r"(?m)^[ \t]*symbols_stringsID\s*=\s*\{", text)
        if start is None:
            return {}
        rows = lua.loads(text[start.start() :]).get("symbols_stringsID")
    except (OSError, ValueError, SyntaxError):
        return {}
    if not isinstance(rows, dict):
        return {}
    codes: dict[str, int] = {}
    for row in rows.values():
        if not isinstance(row, dict):
            continue
        code = row.get(1)
        if type(code) is not int:
            continue
        for index, unit_id in row.items():
            if index != 1 and isinstance(unit_id, str):
                codes.setdefault(unit_id, code)
    return codes


class AlicCodes:
    _table_path: ClassVar[Path | None] = None

    CODES = {
        AirDefence.x_1L13_EWR.id: 101,
        AirDefence.x_55G6_EWR.id: 102,
        AirDefence.S_300PS_40B6MD_sr.id: 103,
        AirDefence.S_300PS_64H6E_sr.id: 104,
        AirDefence.SA_11_Buk_SR_9S18M1.id: 107,
        AirDefence.Kub_1S91_str.id: 108,
        AirDefence.Dog_Ear_radar.id: 109,
        AirDefence.S_300PS_40B6M_tr.id: 110,
        AirDefence.SA_11_Buk_LN_9A310M1.id: 115,
        AirDefence.Osa_9A33_ln.id: 117,
        AirDefence.Strela_10M3.id: 118,
        AirDefence.Tor_9A331.id: 119,
        AirDefence.x_2S6_Tunguska.id: 120,
        AirDefence.ZSU_23_4_Shilka.id: 121,
        AirDefence.p_19_s_125_sr.id: 122,
        AirDefence.snr_s_125_tr.id: 123,
        AirDefence.rapier_fsa_blindfire_radar.id: 124,
        AirDefence.rapier_fsa_launcher.id: 125,
        AirDefence.SNR_75V.id: 126,
        AirDefence.HQ_7_LN_SP.id: 127,
        AirDefence.HQ_7_STR_SP.id: 128,
        AirDefence.RLS_19J6.id: 130,
        AirDefence.CHAP_PantsirS1.id: 134,
        AirDefence.Roland_ADS.id: 201,
        AirDefence.Patriot_str.id: 202,
        AirDefence.Hawk_sr.id: 203,
        AirDefence.Hawk_tr.id: 204,
        AirDefence.Roland_Radar.id: 205,
        AirDefence.Hawk_cwar.id: 206,
        AirDefence.Gepard.id: 207,
        AirDefence.Vulcan.id: 208,
        AirDefence.NASAMS_Radar_MPQ64F1.id: 209,
    }

    @classmethod
    def set_installation(cls, directory: str) -> None:
        cls._table_path = (
            Path(directory) / "Scripts/Aircrafts/_Common/Cockpit/AN_ALR_HarmIDs.lua"
            if directory
            else None
        )

    @classmethod
    def code_for(cls, unit: TheaterUnit) -> int:
        unit_id = unit.type.id
        path = cls._table_path
        if path is not None:
            try:
                stat = path.stat()
            except OSError:
                pass
            else:
                codes = _read_string_ids(path, stat.st_mtime_ns, stat.st_size)
                if unit_id in codes:
                    return codes[unit_id]
        return cls.CODES[unit_id]
