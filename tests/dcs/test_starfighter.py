"""The stock Starfighter keeps the legacy variant name in saved campaigns."""

from pathlib import Path
import pickle

import pytest

from game import persistency
from game.dcs.aircrafttype import AircraftType


def test_starfighter_variants(tmp_path: Path) -> None:
    persistency.setup(str(tmp_path), False, 16898)
    stock = AircraftType.named("F-104G Starfighter")
    vsn = AircraftType.named("[VSN] F-104G Starfighter")
    assert stock.dcs_id == "F-104G"
    assert vsn.dcs_id == "VSN_F104G"
    assert str(stock.intra_flight_radio) == str(stock.inter_flight_radio) == "ARC-552"
    for aircraft in (stock, vsn):
        assert pickle.loads(pickle.dumps(aircraft)).dcs_id == aircraft.dcs_id


def test_starfighter_payloads_use_stock_stations() -> None:
    from dcs.planes import F_104G

    lua = pytest.importorskip("lupa.lua51").LuaRuntime()
    path = Path("resources/customized_payloads/F-104G.lua")
    data = lua.execute(path.read_text(encoding="utf-8"))
    assert data.unitType == F_104G.id
    assert len(data.payloads) > 0
    for payload in data.payloads.values():
        assert len(payload.pylons) > 0
        for station in payload.pylons.values():
            assert station.num in F_104G.pylons
            pylon = getattr(F_104G, f"Pylon{station.num}")
            assert station.CLSID in {
                weapon[1]["clsid"]
                for weapon in vars(pylon).values()
                if isinstance(weapon, tuple)
            }
