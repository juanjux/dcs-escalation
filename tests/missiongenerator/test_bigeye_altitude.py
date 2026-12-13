"""BigEye reports use the recipient's altitude preference independently of range."""

from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
BIGEYE = ROOT / "resources/plugins/bigeye/bigeye_ewr.lua"
ALTITUDES = ROOT / "resources/plugins/base/message_altitudes.lua"


@pytest.fixture
def runtime() -> Any:
    lua = pytest.importorskip("lupa.lua51").LuaRuntime(unpack_returned_tuples=True)
    lua.execute("""
        local function noop() end
        _SETTINGS=setmetatable({}, {__index=function() return noop end})
        local object={}
        setmetatable(object,{__index=function(_,k)
          return function(self,...) return self end
        end})
        SET_GROUP={New=function() return setmetatable({},getmetatable(object)) end}
        INTEL={New=function() return setmetatable({},getmetatable(object)) end}
        TIMER={New=function() return object end}
        SCHEDULER={New=function() return object end}
        Unit={Category={AIRPLANE=0,HELICOPTER=1}}
        UTILS={NMToMeters=function(n)return n*1852 end,
          MetersToNM=function(n)return n/1852 end,
          Round=function(n,p) local f=10^(p or 0);return math.floor(n*f+0.5)/f end}
        env={info=noop}
        trigger={action={outText=noop,outTextForGroup=function(_,text) lastMessage=text end}}
        local vec={x=0,y=0}
        local targetVec={x=20000,y=0}
        local coordinate={ToStringAspect=function()return 'hot' end}
        COORDINATE={NewFromVec2=function()return coordinate end}
        UNIT={FindByName=function()return {
          GetVec2=function()return vec end, GetAltitude=function()return 3048 end,
          GetHeading=function()return 0 end}
        end}
        testGroup={GetID=function()return 123 end, IsAlive=function()return true end,
          GetVec2=function()return targetVec end,GetAltitude=function()return 3048 end,
          GetCoordinate=function()return coordinate end,CountAliveUnits=function()return 1 end,
          GetNatoReportingName=function()return 'Bandit' end}
        """)
    lua.execute(ALTITUDES.read_text(encoding="utf-8"))
    lua.execute(BIGEYE.read_text(encoding="utf-8"))
    return lua


@pytest.mark.parametrize(
    ("mode", "side", "expected"),
    [
        ("native", "blue", "10000 ft"),
        ("native", "red", "3048 m"),
        ("feet", "blue", "10000 ft"),
        ("feet", "red", "10000 ft"),
        ("meters", "blue", "3048 m"),
        ("meters", "red", "3048 m"),
    ],
)
def test_gci_and_contact_altitude_follow_setting_not_range_menu(
    runtime: Any, mode: str, side: str, expected: str
) -> None:
    runtime.globals().dcsRetribution = runtime.table_from(
        {"messageAltitudeUnits": mode}
    )
    prefs = runtime.table_from(
        {"clientName": "Test", "playerCoalition": side, "reportUnits": "isu"}
    )
    runtime.globals().EWR.playerData[42] = prefs
    group = runtime.globals().testGroup
    runtime.globals().EWR.printGciReport(42, group)
    gci = runtime.globals().lastMessage
    picture = runtime.globals().EWR.getTextReportForGroup(
        group, prefs, runtime.table_from({"x": 0, "y": 0}), True
    )
    assert expected in gci and expected in picture
    assert "020 kilometers" in gci and "020 kilometers" in picture

    prefs["reportUnits"] = "imp"
    runtime.globals().EWR.printGciReport(42, group)
    gci = runtime.globals().lastMessage
    picture = runtime.globals().EWR.getTextReportForGroup(
        group, prefs, runtime.table_from({"x": 0, "y": 0}), True
    )
    assert expected in gci and expected in picture
    assert "011 miles" in gci and "011 miles" in picture


def test_standalone_bigeye_defaults_to_coalition_units(runtime: Any) -> None:
    runtime.globals().EscalationAltitude = None
    report = runtime.globals().EWR.formatReportAltitude
    assert report(3048, "blue") == "10000 ft"
    assert report(3048, "red") == "3048 m"
    assert report(None, "blue") == "NA"
    assert report(999, "blue") == "low"


def test_menu_labels_and_preference_are_explicitly_for_distance(runtime: Any) -> None:
    runtime.execute("""
        menuNames={}
        missionCommands={
          addSubMenuForGroup=function(_,name) menuNames[name]=true;return name end,
          addCommandForGroup=function(_,name) menuNames[name]=true end,
        }
        EWR.getReportSchedulerForPlayerGroup=function()return {} end
        EWR.getGciSchedulerForPlayerGroup=function()return {Stop=function()end} end
        EWR.replacePlayerReportSchedulerWith=function()end
        EWR.setupClientsHelper(7,{GetName=function()return 'Test' end},'blue')
        EWR.setUnitPreference(7,EWR.unitInternationalSystem)
        """)
    assert runtime.globals().menuNames["Distance units"]
    assert runtime.globals().menuNames["distance imperial"]
    assert runtime.globals().menuNames["distance metric"]
    assert runtime.globals().EWR.playerData[7]["reportUnits"] == "isu"
    assert runtime.globals().lastMessage == "Distance units: metric"
