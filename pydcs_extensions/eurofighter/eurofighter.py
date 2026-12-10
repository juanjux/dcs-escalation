from dcs import task
from dcs.planes import PlaneType
from dcs.unitpropertydescription import UnitPropertyDescription
from dcs.weapons_data import Weapons

from game.modsupport import planemod
from pydcs_extensions.weapon_injector import inject_weapons


class WeaponsEurofighter:
    irist = {"clsid": "{irist}", "name": "IRIS-T", "weight": 85}
    aim132 = {"clsid": "{aim132}", "name": "AIM-132 ASRAAM", "weight": 90}
    Meteor = {"clsid": "{Meteor}", "name": "MBDA Meteor", "weight": 190}
    EF_FuelTank_1000L = {
        "clsid": "{EF_FuelTank_1000L}",
        "name": "Fuel Tank 1000L",
        "weight": 897,
    }
    EF_GBU_48 = {
        "clsid": "{GBU-48}",
        "name": "GBU-48 Enhanced Paveway II",
        "weight": 500,
    }
    EF_GBU_48_Inert = {
        "clsid": "{GBU-48I}",
        "name": "GBU-48 Enhanced Paveway II (Inert)",
        "weight": 934,
    }
    EF_Paveway_IV = {"clsid": "{Paveway4}", "name": "Paveway IV", "weight": 1087}
    EF_FPR = {
        "clsid": "{FPREF}",
        "name": "Flight Profile Recorder Pod (FPR)",
        "weight": 30,
    }
    EF_CATM_2000 = {
        "clsid": "{CATM-2000}",
        "name": "CATM-2000 Captive IRIS-T",
        "weight": 85,
    }
    EF_CATM_120 = {"clsid": "{BOGUS-120}", "name": "CATM-120 BOGUS", "weight": 0}
    EF_No_launcher = {"clsid": "{nolauncher}", "name": "No launcher", "weight": -85}
    EF_BK27_150 = {
        "clsid": "{Lenoxbk27mauser}",
        "name": "Mauser BK-27 (150 rounds)",
        "weight": 147.35,
    }
    EF_BK27_135 = {
        "clsid": "{Lenoxbk27mauser2}",
        "name": "Mauser BK-27 (135 rounds)",
        "weight": 147.35,
    }


inject_weapons(WeaponsEurofighter)


@planemod
class Eurofighter(PlaneType):
    id = "Eurofighter"
    flyable = True
    height = 5.29
    width = 10.95
    length = 15.96
    fuel_max = 4756
    max_speed = 2469.6
    chaff = 320
    flare = 36
    charge_total = 356
    chaff_charge_size = 1
    flare_charge_size = 1
    eplrs = True
    # pydcs uses this category to serialize NATO callsigns.
    category = "Interceptor"
    radio_frequency = 127.5
    livery_name = "EUROFIGHTER"
    pylons = set(range(1, 15))

    property_defaults = {"IRST": False, "Helmet": False, "DA": False}
    properties = {
        "IRST": UnitPropertyDescription(
            "IRST", "checkbox", "PIRATE IRST System", default=False
        ),
        "Helmet": UnitPropertyDescription(
            "Helmet", "checkbox", "Striker II/ACS", default=False
        ),
        "DA": UnitPropertyDescription(
            "DA", "checkbox", "Is Development Aircraft 1", default=False
        ),
    }

    class Pylon1:
        irist = (1, WeaponsEurofighter.irist)
        EF_FPR = (1, WeaponsEurofighter.EF_FPR)
        EF_CATM_2000 = (1, WeaponsEurofighter.EF_CATM_2000)
        aim132 = (1, WeaponsEurofighter.aim132)
        AIM_9M_Sidewinder_IR_AAM = (1, Weapons.AIM_9M_Sidewinder_IR_AAM)
        Smokewinder___red = (1, Weapons.Smokewinder___red)
        Smokewinder___green = (1, Weapons.Smokewinder___green)
        Smokewinder___blue = (1, Weapons.Smokewinder___blue)
        Smokewinder___white = (1, Weapons.Smokewinder___white)
        Smokewinder___yellow = (1, Weapons.Smokewinder___yellow)
        Smokewinder___orange = (1, Weapons.Smokewinder___orange)
        AN_ASQ_T50_TCTS_Pod___ACMI_Pod = (1, Weapons.AN_ASQ_T50_TCTS_Pod___ACMI_Pod)

    class Pylon2:
        EF_GBU_48 = (2, WeaponsEurofighter.EF_GBU_48)
        EF_GBU_48_Inert = (2, WeaponsEurofighter.EF_GBU_48_Inert)
        EF_Paveway_IV = (2, WeaponsEurofighter.EF_Paveway_IV)
        AIM_120C_AMRAAM___Active_Radar_AAM = (
            2,
            Weapons.AIM_120C_AMRAAM___Active_Radar_AAM,
        )
        irist = (2, WeaponsEurofighter.irist)
        EF_FPR = (2, WeaponsEurofighter.EF_FPR)
        EF_CATM_2000 = (2, WeaponsEurofighter.EF_CATM_2000)
        aim132 = (2, WeaponsEurofighter.aim132)
        AIM_9M_Sidewinder_IR_AAM = (2, Weapons.AIM_9M_Sidewinder_IR_AAM)
        Meteor = (2, WeaponsEurofighter.Meteor)
        AIM_120B_AMRAAM___Active_Radar_AAM = (
            2,
            Weapons.AIM_120B_AMRAAM___Active_Radar_AAM,
        )
        EF_No_launcher = (2, WeaponsEurofighter.EF_No_launcher)

    class Pylon3:
        EF_FuelTank_1000L = (3, WeaponsEurofighter.EF_FuelTank_1000L)

    class Pylon4:
        EF_GBU_48 = (4, WeaponsEurofighter.EF_GBU_48)
        EF_GBU_48_Inert = (4, WeaponsEurofighter.EF_GBU_48_Inert)
        EF_Paveway_IV = (4, WeaponsEurofighter.EF_Paveway_IV)

    class Pylon5:
        AIM_120C_AMRAAM___Active_Radar_AAM = (
            5,
            Weapons.AIM_120C_AMRAAM___Active_Radar_AAM,
        )
        EF_CATM_120 = (5, WeaponsEurofighter.EF_CATM_120)
        Meteor = (5, WeaponsEurofighter.Meteor)
        AIM_120B_AMRAAM___Active_Radar_AAM = (
            5,
            Weapons.AIM_120B_AMRAAM___Active_Radar_AAM,
        )

    class Pylon6:
        AIM_120C_AMRAAM___Active_Radar_AAM = (
            6,
            Weapons.AIM_120C_AMRAAM___Active_Radar_AAM,
        )
        EF_CATM_120 = (6, WeaponsEurofighter.EF_CATM_120)
        Meteor = (6, WeaponsEurofighter.Meteor)
        AIM_120B_AMRAAM___Active_Radar_AAM = (
            6,
            Weapons.AIM_120B_AMRAAM___Active_Radar_AAM,
        )

    class Pylon7:
        EF_FuelTank_1000L = (7, WeaponsEurofighter.EF_FuelTank_1000L)
        AN_AAQ_28_LITENING___Targeting_Pod = (
            7,
            Weapons.AN_AAQ_28_LITENING___Targeting_Pod,
        )

    class Pylon8:
        AIM_120C_AMRAAM___Active_Radar_AAM = (
            8,
            Weapons.AIM_120C_AMRAAM___Active_Radar_AAM,
        )
        EF_CATM_120 = (8, WeaponsEurofighter.EF_CATM_120)
        Meteor = (8, WeaponsEurofighter.Meteor)
        AIM_120B_AMRAAM___Active_Radar_AAM = (
            8,
            Weapons.AIM_120B_AMRAAM___Active_Radar_AAM,
        )

    class Pylon9:
        AIM_120C_AMRAAM___Active_Radar_AAM = (
            9,
            Weapons.AIM_120C_AMRAAM___Active_Radar_AAM,
        )
        EF_CATM_120 = (9, WeaponsEurofighter.EF_CATM_120)
        Meteor = (9, WeaponsEurofighter.Meteor)
        AIM_120B_AMRAAM___Active_Radar_AAM = (
            9,
            Weapons.AIM_120B_AMRAAM___Active_Radar_AAM,
        )

    class Pylon10:
        EF_GBU_48 = (10, WeaponsEurofighter.EF_GBU_48)
        EF_GBU_48_Inert = (10, WeaponsEurofighter.EF_GBU_48_Inert)
        EF_Paveway_IV = (10, WeaponsEurofighter.EF_Paveway_IV)

    class Pylon11:
        EF_FuelTank_1000L = (11, WeaponsEurofighter.EF_FuelTank_1000L)

    class Pylon12:
        EF_GBU_48 = (12, WeaponsEurofighter.EF_GBU_48)
        EF_GBU_48_Inert = (12, WeaponsEurofighter.EF_GBU_48_Inert)
        EF_Paveway_IV = (12, WeaponsEurofighter.EF_Paveway_IV)
        AIM_120C_AMRAAM___Active_Radar_AAM = (
            12,
            Weapons.AIM_120C_AMRAAM___Active_Radar_AAM,
        )
        irist = (12, WeaponsEurofighter.irist)
        EF_CATM_2000 = (12, WeaponsEurofighter.EF_CATM_2000)
        EF_FPR = (12, WeaponsEurofighter.EF_FPR)
        aim132 = (12, WeaponsEurofighter.aim132)
        AIM_9M_Sidewinder_IR_AAM = (12, Weapons.AIM_9M_Sidewinder_IR_AAM)
        Meteor = (12, WeaponsEurofighter.Meteor)
        AIM_120B_AMRAAM___Active_Radar_AAM = (
            12,
            Weapons.AIM_120B_AMRAAM___Active_Radar_AAM,
        )
        EF_No_launcher = (12, WeaponsEurofighter.EF_No_launcher)

    class Pylon13:
        irist = (13, WeaponsEurofighter.irist)
        EF_FPR = (13, WeaponsEurofighter.EF_FPR)
        EF_CATM_2000 = (13, WeaponsEurofighter.EF_CATM_2000)
        aim132 = (13, WeaponsEurofighter.aim132)
        AIM_9M_Sidewinder_IR_AAM = (13, Weapons.AIM_9M_Sidewinder_IR_AAM)
        Smokewinder___red = (13, Weapons.Smokewinder___red)
        Smokewinder___green = (13, Weapons.Smokewinder___green)
        Smokewinder___blue = (13, Weapons.Smokewinder___blue)
        Smokewinder___white = (13, Weapons.Smokewinder___white)
        Smokewinder___yellow = (13, Weapons.Smokewinder___yellow)
        Smokewinder___orange = (13, Weapons.Smokewinder___orange)

    class Pylon14:
        EF_BK27_150 = (14, WeaponsEurofighter.EF_BK27_150)
        EF_BK27_135 = (14, WeaponsEurofighter.EF_BK27_135)

    tasks = [
        task.CAP,
        task.Escort,
        task.FighterSweep,
        task.Intercept,
        task.Reconnaissance,
        task.GroundAttack,
        task.CAS,
        task.AFAC,
        task.SEAD,
        task.RunwayAttack,
        task.AntishipStrike,
    ]
    task_default = task.CAP


def supports_store(station: int, clsid: str) -> bool:
    if station not in Eurofighter.pylons:
        return False
    if clsid in ("", "<CLEAN>"):
        return True
    pylon = getattr(Eurofighter, f"Pylon{station}")
    return any(
        entry[1]["clsid"] == clsid
        for entry in vars(pylon).values()
        if isinstance(entry, tuple)
    )
