"""DCS mission data for the SYNTAX Typhoon FGR4."""

from dcs import task
from dcs.planes import PlaneType
from dcs.unitpropertydescription import UnitPropertyDescription
from dcs.weapons_data import Weapons

from game.modsupport import planemod
from pydcs_extensions.weapon_injector import inject_weapons

__all__ = ["SYN_TyphoonFGR4"]


class WeaponsSyntaxTyphoon:
    ASRAAM = {"clsid": "{SYN_ASRAAM}", "name": "AIM-132 ASRAAM", "weight": 118}
    ASRAAM_Captive = {
        "clsid": "{SYN_ASRAAM_CAPTIVE}",
        "name": "AIM-132 ASRAAM captive training round",
        "weight": 118,
    }
    IRIS_T = {"clsid": "{SYN_IRIST}", "name": "IRIS-T", "weight": 117.4}
    Meteor = {"clsid": "{SYN_METEOR}", "name": "Meteor", "weight": 200}
    Paveway_IV = {"clsid": "{SYN_PAVEWAY_IV}", "name": "Paveway IV", "weight": 230}
    Brimstone_2 = {
        "clsid": "{SYN_BRIMSTONE2_x3}",
        "name": "Brimstone 2 x 3",
        "weight": 205,
    }
    Brimstone_RF = {
        "clsid": "{SYN_BRIMSTONE_L_x3}",
        "name": "Brimstone RF x 3",
        "weight": 205,
    }
    Storm_Shadow = {
        "clsid": "{SYN_STORM_SHADOW}",
        "name": "Storm Shadow",
        "weight": 1300,
    }
    Litening_III = {
        "clsid": "{SYN_LITENING_III}",
        "name": "Litening III",
        "weight": 208,
    }
    Tank_1000L = {
        "clsid": "{SYN_TANK_1000L}",
        "name": "Fuel tank 1,000 l",
        "weight": 933,
    }


inject_weapons(WeaponsSyntaxTyphoon)


@planemod
class SYN_TyphoonFGR4(PlaneType):
    id = "SYN_TyphoonFGR4"
    livery_name = "SYN_TYPHOONFGR4"
    flyable = True
    category = "Interceptor"
    height = 5.28
    width = 10.95
    length = 15.96
    fuel_max = 4996
    max_speed = 2494.8
    chaff = 320
    flare = 32
    charge_total = 352
    chaff_charge_size = 1
    flare_charge_size = 1
    radio_frequency = 251
    panel_radio = {
        index: {"channels": {channel: base + channel for channel in range(1, 25)}}
        for index, base in ((1, 250), (2, 300))
    }

    property_defaults = {
        "SYN_RadarFit": 2,
        "LaserCode100": 6,
        "LaserCode10": 8,
        "LaserCode1": 8,
    }
    properties = {
        "SYN_RadarFit": UnitPropertyDescription(
            "SYN_RadarFit",
            "comboList",
            "Radar fit",
            player_only=True,
            default=2,
            values={2: "Captor-M", 1: "ECRS Mk2"},
        ),
        "LaserCode100": UnitPropertyDescription(
            "LaserCode100",
            "spinbox",
            "Ordnance laser code (hundreds)",
            player_only=True,
            default=6,
            minimum=5,
            maximum=7,
        ),
        "LaserCode10": UnitPropertyDescription(
            "LaserCode10",
            "spinbox",
            "Ordnance laser code (tens)",
            player_only=True,
            default=8,
            minimum=1,
            maximum=8,
        ),
        "LaserCode1": UnitPropertyDescription(
            "LaserCode1",
            "spinbox",
            "Ordnance laser code (units)",
            player_only=True,
            default=8,
            minimum=1,
            maximum=8,
        ),
    }

    class Pylon1:
        pass

    class Pylon2:
        ASRAAM = (2, WeaponsSyntaxTyphoon.ASRAAM)
        ASRAAM_Captive = (2, WeaponsSyntaxTyphoon.ASRAAM_Captive)
        IRIS_T = (2, WeaponsSyntaxTyphoon.IRIS_T)
        AIM_9M = (2, Weapons.AIM_9M_Sidewinder_IR_AAM)
        ACMI = (2, Weapons.AN_ASQ_T50_TCTS_Pod___ACMI_Pod)
        Smoke_red = (2, Weapons.Smokewinder___red)
        Smoke_green = (2, Weapons.Smokewinder___green)
        Smoke_blue = (2, Weapons.Smokewinder___blue)
        Smoke_white = (2, Weapons.Smokewinder___white)

    class Pylon3:
        Paveway_IV = (3, WeaponsSyntaxTyphoon.Paveway_IV)
        Brimstone_2 = (3, WeaponsSyntaxTyphoon.Brimstone_2)
        Brimstone_RF = (3, WeaponsSyntaxTyphoon.Brimstone_RF)
        AIM_120C = (3, Weapons.AIM_120C_AMRAAM___Active_Radar_AAM)
        Meteor = (3, WeaponsSyntaxTyphoon.Meteor)
        APKWS = (
            3,
            Weapons.LAU_131___7_x_Laser_Guided_Rkts__70_mm_Hydra_70_M151_HE_APKWS,
        )
        ASRAAM_Captive = (3, WeaponsSyntaxTyphoon.ASRAAM_Captive)
        ASRAAM = (3, WeaponsSyntaxTyphoon.ASRAAM)
        IRIS_T = (3, WeaponsSyntaxTyphoon.IRIS_T)
        AIM_9M = (3, Weapons.AIM_9M_Sidewinder_IR_AAM)

    class Pylon4:
        Tank_1000L = (4, WeaponsSyntaxTyphoon.Tank_1000L)
        Paveway_IV = (4, WeaponsSyntaxTyphoon.Paveway_IV)
        AIM_120C = (4, Weapons.AIM_120C_AMRAAM___Active_Radar_AAM)
        Meteor = (4, WeaponsSyntaxTyphoon.Meteor)
        APKWS = (
            4,
            Weapons.LAU_131___7_x_Laser_Guided_Rkts__70_mm_Hydra_70_M151_HE_APKWS,
        )
        Storm_Shadow = (4, WeaponsSyntaxTyphoon.Storm_Shadow)

    class Pylon5:
        Meteor = (5, WeaponsSyntaxTyphoon.Meteor)
        AIM_120C = (5, Weapons.AIM_120C_AMRAAM___Active_Radar_AAM)

    class Pylon6:
        Meteor = (6, WeaponsSyntaxTyphoon.Meteor)
        AIM_120C = (6, Weapons.AIM_120C_AMRAAM___Active_Radar_AAM)

    class Pylon7:
        Tank_1000L = (7, WeaponsSyntaxTyphoon.Tank_1000L)
        Litening_III = (7, WeaponsSyntaxTyphoon.Litening_III)
        Paveway_IV = (7, WeaponsSyntaxTyphoon.Paveway_IV)

    class Pylon8:
        Meteor = (8, WeaponsSyntaxTyphoon.Meteor)
        AIM_120C = (8, Weapons.AIM_120C_AMRAAM___Active_Radar_AAM)

    class Pylon9:
        Meteor = (9, WeaponsSyntaxTyphoon.Meteor)
        AIM_120C = (9, Weapons.AIM_120C_AMRAAM___Active_Radar_AAM)
        Litening_III = (9, WeaponsSyntaxTyphoon.Litening_III)

    class Pylon10:
        Tank_1000L = (10, WeaponsSyntaxTyphoon.Tank_1000L)
        Paveway_IV = (10, WeaponsSyntaxTyphoon.Paveway_IV)
        AIM_120C = (10, Weapons.AIM_120C_AMRAAM___Active_Radar_AAM)
        Meteor = (10, WeaponsSyntaxTyphoon.Meteor)
        APKWS = (
            10,
            Weapons.LAU_131___7_x_Laser_Guided_Rkts__70_mm_Hydra_70_M151_HE_APKWS,
        )
        Storm_Shadow = (10, WeaponsSyntaxTyphoon.Storm_Shadow)

    class Pylon11:
        Paveway_IV = (11, WeaponsSyntaxTyphoon.Paveway_IV)
        Brimstone_2 = (11, WeaponsSyntaxTyphoon.Brimstone_2)
        Brimstone_RF = (11, WeaponsSyntaxTyphoon.Brimstone_RF)
        AIM_120C = (11, Weapons.AIM_120C_AMRAAM___Active_Radar_AAM)
        Meteor = (11, WeaponsSyntaxTyphoon.Meteor)
        APKWS = (
            11,
            Weapons.LAU_131___7_x_Laser_Guided_Rkts__70_mm_Hydra_70_M151_HE_APKWS,
        )
        ASRAAM_Captive = (11, WeaponsSyntaxTyphoon.ASRAAM_Captive)
        ASRAAM = (11, WeaponsSyntaxTyphoon.ASRAAM)
        IRIS_T = (11, WeaponsSyntaxTyphoon.IRIS_T)
        AIM_9M = (11, Weapons.AIM_9M_Sidewinder_IR_AAM)

    class Pylon12:
        ASRAAM = (12, WeaponsSyntaxTyphoon.ASRAAM)
        ASRAAM_Captive = (12, WeaponsSyntaxTyphoon.ASRAAM_Captive)
        IRIS_T = (12, WeaponsSyntaxTyphoon.IRIS_T)
        AIM_9M = (12, Weapons.AIM_9M_Sidewinder_IR_AAM)
        ACMI = (12, Weapons.AN_ASQ_T50_TCTS_Pod___ACMI_Pod)
        Smoke_red = (12, Weapons.Smokewinder___red)
        Smoke_green = (12, Weapons.Smokewinder___green)
        Smoke_blue = (12, Weapons.Smokewinder___blue)
        Smoke_white = (12, Weapons.Smokewinder___white)

    class Pylon13:
        pass

    class Pylon14:
        Paveway_IV = (14, WeaponsSyntaxTyphoon.Paveway_IV)
        Meteor = (14, WeaponsSyntaxTyphoon.Meteor)

    class Pylon15:
        Paveway_IV = (15, WeaponsSyntaxTyphoon.Paveway_IV)
        Meteor = (15, WeaponsSyntaxTyphoon.Meteor)

    pylons = set(range(1, 16))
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
        task.PinpointStrike,
        task.RunwayAttack,
        task.AntishipStrike,
    ]
    task_default = task.CAP
