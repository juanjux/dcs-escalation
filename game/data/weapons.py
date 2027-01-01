from __future__ import annotations

import datetime
import inspect
import logging
import re
from dataclasses import dataclass, field
from enum import unique, Enum
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Iterator, Optional, Any, ClassVar, Dict

import yaml
from dcs.flyingunit import FlyingUnit
from dcs.weapons_data import weapon_ids
from dcs.weapon_settings import WeaponSettings, has_settings, create_settings

from pydcs_extensions import eurofighter, f16_pobit

from game.dcs.aircrafttype import AircraftType
from game.factions.faction import Faction
from game.utils import Distance, nautical_miles

PydcsWeapon = Any
PydcsWeaponAssignment = tuple[int, PydcsWeapon]

# Display names cover both stock stores and mod-specific rack combinations.
# Short designations are needed where a rack omits the descriptive suffix.
_TRAINING_OR_NON_COMBAT = re.compile(
    r"\b(training|practice|captive|inert|dummy|smoke|smokewinder|"
    r"illumination|illum|ACMI|TCTS|CATM|TGM|Trg|BDU|LGTR|LUU|SAB|travel\s+pod)\b",
    re.IGNORECASE,
)
# SM (smoke), IL (illumination) and TP (target practice) are used by DCS
# rocket pods, including multi-pod racks. Scope these to rockets: TP also
# describes the live Mk-84 AIR's parachute, and SM appears in missile names.
_ROCKET_STORE = re.compile(
    r"\b(rkts?|rockets?|hydra|FFAR|SNEB|LAU[- ](?:3|61|68|131))\b",
    re.IGNORECASE,
)
_NON_COMBAT_ROCKET_ROLE = re.compile(r"\b(SM|IL|TP|WP)\b|\bWht\s+Phos\b", re.IGNORECASE)
# The A-10's Mk 1 practice round is labelled "Mk 1 HE" in pydcs.
_HYDRA_MK1_PRACTICE = re.compile(r"\bHydra\s+70\s+Mk\s*1\b", re.IGNORECASE)


def weapons_migrator(name: str) -> str:
    migration_map = {
        "AGM-88C HARM - High Speed Anti-Radiation Missile": "AGM-88C HARM",
        "Kh-25MPU (Updated AS-12 Kegler) - 320kg, ARM, IN & Pas Rdr": "Kh-25MPU",
        "Kh-31P (AS-17 Krypton) - 600kg, ARM, IN & Pas Rdr": "Kh-31P",
        "Kh-58U (AS-11 Kilter) - 640kg, ARM, IN & Pas Rdr": "Kh-58U",
    }
    while name in migration_map:
        name = migration_map[name]
    return name


def clsid_migrator(clsid: str) -> str:
    migration_map = {
        # CurrentHill Russia 2.0.1 and the DCS Currenthill Assets Pack use these IDs.
        "{Tu160M2_Kh101x6}": "{CH_Tu160M2_Kh101x6}",
        "{CH_Kh555x6}": "{CHAP_Kh555x6}",
        "{SUPERHORNET_PYLON_03_IB_FT_1X_FPU-8A}": "{SUPERHORNET_PYLON_03_IB_FT_1X_FPU-12A}",
        "{SUPERHORNET_PYLON_04_IB_FT_1X_FPU-8A}": "{SUPERHORNET_PYLON_04_IB_FT_1X_FPU-12A}",
        "{SUPERHORNET_PYLON_08_IB_FT_1X_FPU-8A}": "{SUPERHORNET_PYLON_08_IB_FT_1X_FPU-12A}",
        "{SUPERHORNET_PYLON_09_IB_FT_1X_FPU-8A}": "{SUPERHORNET_PYLON_09_IB_FT_1X_FPU-12A}",
        "{SUPERHORNET_PYLON_03_MB_FT_1X_FPU-8A}": "{SUPERHORNET_PYLON_03_MB_FT_1X_FPU-12A}",
        "{SUPERHORNET_PYLON_09_MB_FT_1X_FPU-8A}": "{SUPERHORNET_PYLON_09_MB_FT_1X_FPU-12A}",
        "{SUPERHORNET_PYLON_03_IB_FT_1X_FPU-8A_HV}": "{SUPERHORNET_PYLON_03_IB_FT_1X_FPU-12A_HV}",
        "{SUPERHORNET_PYLON_04_IB_FT_1X_FPU-8A_HV}": "{SUPERHORNET_PYLON_04_IB_FT_1X_FPU-12A_HV}",
        # Su-57 Felon Project registers its R-77PD launcher under this ID.
        "{RVV-AE}": "{RVV-PD}",
        "{SUPERHORNET_PYLON_08_IB_FT_1X_FPU-8A_HV}": "{SUPERHORNET_PYLON_08_IB_FT_1X_FPU-12A_HV}",
        "{SUPERHORNET_PYLON_09_IB_FT_1X_FPU-8A_HV}": "{SUPERHORNET_PYLON_09_IB_FT_1X_FPU-12A_HV}",
        "{SUPERHORNET_PYLON_03_MB_FT_1X_FPU-8A_HV}": "{SUPERHORNET_PYLON_03_MB_FT_1X_FPU-12A_HV}",
        "{SUPERHORNET_PYLON_09_MB_FT_1X_FPU-8A_HV}": "{SUPERHORNET_PYLON_09_MB_FT_1X_FPU-12A_HV}",
        # Centerline (station 6) tank was omitted from the FPU-8A->FPU-12A rename above,
        # so CAP/AntiShip loadouts silently lost their fuselage tank on CJS 2.4.5.
        "{SUPERHORNET_PYLON_06_FT_1X_FPU-8A}": "{SUPERHORNET_PYLON_06_FT_1X_FPU-12A}",
        "{SUPERHORNET_PYLON_06_FT_1X_FPU-8A_HV}": "{SUPERHORNET_PYLON_06_FT_1X_FPU-12A_HV}",
        "{OH-6 M60 Door}": "{OH-6_M60_Door}",
        "{OH-6 M134 Minigun}": "{OH-6_M134_Minigun}",
        # CJS 2.4.5 renamed the JSOW BRU->BRU55 clsids; we deliberately DON'T remap them.
        # The pydcs_data fallback passes the installed mod's own clsid straight to the .miz,
        # so a loadout works on whichever CJS version is installed. The old 02_MB remap sent
        # JSOW-C to a BRU55/AGM-154A clsid absent from mod 2.4.4, silently emptying that pylon.
    }
    while clsid in migration_map:
        clsid = migration_map[clsid]
    return clsid


def weapons_migrator_lib(name: str) -> str:
    # Splitting this from our own migrations
    if "KH" in name:
        return "Kh" + name[2:]
    # UNCOMMENT BELOW WHEN IT BECOMES APPLICABLE
    # migration_map = {}
    # while name in migration_map:
    #     name = migration_map[name]
    return name


@dataclass(frozen=True)
class Weapon:
    """Wrapper for DCS weapons."""

    #: The CLSID used by DCS.
    clsid: str

    #: The group this weapon belongs to.
    weapon_group: WeaponGroup = field(compare=False)

    _by_clsid: ClassVar[dict[str, Weapon]] = {}
    _loaded: ClassVar[bool] = False
    _jsow_a1: ClassVar[bool] = False

    @classmethod
    def set_installation(cls, directory: str) -> None:
        """The optional JSOW replacement keeps the stock single and rack IDs."""
        cls._jsow_a1 = False
        if not directory:
            return
        path = Path(directory) / "CoreMods/aircraft/AircraftWeaponPack/glide_bombs.lua"
        try:
            definitions = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return
        cls._jsow_a1 = (
            re.search(
                r"(?m)^[ \t]*AGM_154A\s*=\s*\{[^{}]*?"
                r'^[ \t]*user_name\s*=\s*_\(\s*"AGM-154A-1"\s*\)',
                definitions,
            )
            is not None
        )

    def __str__(self) -> str:
        return self.name

    @cached_property
    def pydcs_data(self) -> PydcsWeapon:
        if self.clsid == "<CLEAN>":
            # Special case for a "weapon" that isn't exposed by pydcs.
            return {
                "clsid": self.clsid,
                "name": "Clean",
                "weight": 0,
            }
        try:
            return weapon_ids[self.clsid]
        except KeyError:
            # CLSID present in a loadout/save but absent from the weapon DB — typically a
            # mod weapon our bundled pydcs_extensions don't mirror (e.g. a CJS Super
            # Hornet pylon variant the mod exposes but our copy lacks). Don't abort the
            # whole mission generation: pass the CLSID through verbatim so it lands in the
            # .miz (DCS has the mod and will load it). Weight is unknown → planning as 0.
            logging.warning(
                "Weapon CLSID %r not in the weapon DB (unmirrored mod weapon); passing "
                "it through to the mission with placeholder metadata.",
                self.clsid,
            )
            return {"clsid": self.clsid, "name": self.clsid, "weight": 0}

    @property
    def name(self) -> str:
        if self._jsow_a1 and self.clsid in {
            "{AGM-154A}",
            "{BRU55_2*AGM-154A}",
            "{BRU57_2*AGM-154A}",
        }:
            return (
                self.pydcs_data["name"].partition("AGM-154A")[0]
                + "AGM-154A-1 - JSOW (unitary)"
            )
        return self.pydcs_data["name"]

    @property
    def is_training_or_non_combat(self) -> bool:
        """Whether this store should be hidden by the loadout UI filter.

        Do not classify by weapon group: captive and live missiles can share one.
        Defensive flare/chaff dispensers, tanks and combat support pods stay visible.
        """
        text = f"{self.name} {self.clsid}".replace("_", " ")
        return (
            _TRAINING_OR_NON_COMBAT.search(text) is not None
            or _HYDRA_MK1_PRACTICE.search(self.name) is not None
            or (
                _ROCKET_STORE.search(self.name) is not None
                and _NON_COMBAT_ROCKET_ROLE.search(self.name) is not None
            )
        )

    def __setstate__(self, state: dict[str, Any]) -> None:
        # Update any existing models with new data on load.
        updated = Weapon.with_clsid(state["clsid"])
        if updated is not None:
            # Saved payloads can cache a migrated CLSID or an older PoBIT label.
            if (
                updated.clsid != state["clsid"]
                or updated.clsid in f16_pobit.stations_by_clsid
            ):
                state.pop("pydcs_data", None)
            state.update(updated.__dict__)
        self.__dict__.update(state)

    @classmethod
    def register(cls, weapon: Weapon) -> None:
        if weapon.clsid in cls._by_clsid:
            duplicate = cls._by_clsid[weapon.clsid]
            raise ValueError(
                "Weapon CLSID used in more than one weapon type: "
                f"{duplicate.name} and {weapon.name}: {weapon.clsid}"
            )
        cls._by_clsid[weapon.clsid] = weapon

    @classmethod
    def with_clsid(cls, clsid: str) -> Optional[Weapon]:
        if not cls._loaded:
            cls._load_all()
        clsid = clsid_migrator(clsid)
        return cls._by_clsid.get(clsid)

    @classmethod
    def _load_all(cls) -> None:
        WeaponGroup.load_all()
        cls._loaded = True

    def available_on(self, date: datetime.date, faction: Faction) -> bool:
        introduction_year = self.weapon_group.introduction_year
        faction_introduction_year_overrides = getattr(
            faction, "weapons_introduction_year_overrides", {}
        )
        if self.weapon_group.name in faction_introduction_year_overrides:
            introduction_year = faction_introduction_year_overrides[
                self.weapon_group.name
            ]
        if introduction_year is None:
            return True
        return date >= datetime.date(introduction_year, 1, 1)

    @property
    def fallbacks(self) -> Iterator[Weapon]:
        yield self
        fallback: Optional[WeaponGroup] = self.weapon_group
        while fallback is not None:
            yield from fallback.weapons
            fallback = fallback.fallback

    @property
    def launch_range(self) -> Optional[Distance]:
        """The maximum stand-off launch range of this weapon, if known."""
        return self.weapon_group.launch_range

    def has_settings(self) -> bool:
        try:
            return has_settings(self.pydcs_data)
        except Exception:
            return False

    def accepts_laser_code(self) -> bool:
        try:
            settings = self.pydcs_data.get("settings")
        except Exception:
            return False
        if not isinstance(settings, list):
            return False
        return any(
            isinstance(s, dict) and s.get("id") == "laser_code" for s in settings
        )

    def create_settings(
        self, initial_values: Optional[Dict[str, Any]] = None
    ) -> Optional[WeaponSettings]:
        """Create settings, optionally loading initial values."""
        ws = create_settings(self.pydcs_data)
        if ws and initial_values:
            ws.from_dict(initial_values)
        return ws

    @lru_cache(maxsize=1)
    def get_target_overrides(self, targets: tuple[Any]) -> Dict[str, Any]:
        """
        Get weapon settings overrides for specific targets.

        Args:
            targets: Tuple of target IDs (strings)

        Returns:
            Dictionary of setting overrides, empty dict if none apply

        The target_overrides in weapon YAML is a list of override rules.
        Each rule has unit_ids (list) and settings (dict).
        First matching rule wins.
        """
        if targets and self.weapon_group.target_overrides:
            target_overrides_list = self.weapon_group.target_overrides
            target_ids = set(targets)

            for override_rule in target_overrides_list:
                rule_unit_ids = set(override_rule.get("unit_ids", []))
                try:
                    if target_ids & rule_unit_ids:
                        return override_rule["settings"].copy()
                except Exception as e:
                    raise ValueError(
                        f"Error processing target overrides for {self.name}, targets: {targets}: {e}"
                    )
            return dict(getattr(self.weapon_group, "target_overrides_fallback", {}))
        return {}

    def settings_for_target(
        self, stored: Optional[Dict[str, Any]], targets: tuple[Any, ...]
    ) -> Optional[Dict[str, Any]]:
        """The pylon settings to fly against these target unit ids.

        A target-matched value replaces only a setting left at its default, so a
        hand-set seeker head survives. The result is the full table, because DCS
        reads an absent key as not fitted.
        """
        matched = self.get_target_overrides(targets)
        if not matched:
            return stored
        settings = self.create_settings(stored)
        if settings is None:
            return stored
        defaults = self._default_settings()
        for key, value in matched.items():
            current = (stored or {}).get(key, defaults.get(key))
            if current == defaults.get(key):
                settings.set_value(key, value)
        return {**(stored or {}), **settings.to_dict()}

    def strip_target_settings(
        self,
        saved: Dict[str, Any],
        targets: tuple[Any, ...],
        stored: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Undo `settings_for_target` for a value the player left as matched.

        Stored at its default, it keeps following the target if the target changes.
        """
        matched = self.get_target_overrides(targets)
        defaults = self._default_settings()
        result = dict(saved)
        for key, value in matched.items():
            if (
                key in result
                and result[key] == value
                and key in defaults
                and (stored or {}).get(key, defaults[key]) == defaults[key]
            ):
                result[key] = defaults[key]
        return result

    def _default_settings(self) -> Dict[str, Any]:
        settings = self.create_settings()
        return settings.to_dict() if settings is not None else {}


@unique
class WeaponType(Enum):
    AAM = "AAM"
    ARM = "ARM"
    LGB = "LGB"
    TGP = "TGP"
    SUPPORT = "SUPPORT"
    DECOY = "DECOY"
    JAMMER = "JAMMER"
    OFFENSIVE_JAMMER = "OFFENSIVE_JAMMER"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class WeaponGroup:
    """Group of "identical" weapons loaded from resources/weapons.

    DCS has multiple unique "weapons" for each type of weapon. There are four distinct
    class IDs for the AIM-7M, some unique to certain aircraft. We group them in the
    resources to make year/fallback data easier to track.
    """

    #: The name of the weapon group in the resource file.
    name: str

    #: The type of the weapon group.
    type: WeaponType = field(compare=False)

    #: The year of introduction.
    introduction_year: Optional[int] = field(compare=False)

    #: The name of the fallback weapon group.
    fallback_name: Optional[str] = field(compare=False)

    #: The maximum stand-off launch range of the weapon, if known. Populated from the
    #: optional ``range`` key (in nautical miles) in the weapon resource file and used
    #: by the mission planner to place the ingress point at a realistic launch distance.
    launch_range: Optional[Distance] = field(default=None, compare=False)

    #: The specific weapons that belong to this weapon group.
    weapons: list[Weapon] = field(init=False, default_factory=list)

    #: Target-based overrides for weapon settings
    target_overrides: list[Dict[str, Any]] = field(init=False, default_factory=list)

    #: Settings for a target that no override rule names
    target_overrides_fallback: Dict[str, Any] = field(init=False, default_factory=dict)

    _by_name: ClassVar[dict[str, WeaponGroup]] = {}
    _loaded: ClassVar[bool] = False

    def __str__(self) -> str:
        return self.name

    @property
    def fallback(self) -> Optional[WeaponGroup]:
        if self.fallback_name is None:
            return None
        return WeaponGroup.named(self.fallback_name)

    def __setstate__(self, state: dict[str, Any]) -> None:
        # Update any existing models with new data on load.
        name = weapons_migrator(state["name"])
        name = weapons_migrator_lib(name)
        updated = WeaponGroup.named(name)
        state.update(updated.__dict__)
        self.__dict__.update(state)

    @classmethod
    def register(cls, group: WeaponGroup) -> None:
        if group.name in cls._by_name:
            duplicate = cls._by_name[group.name]
            raise ValueError(
                "Weapon group name used in more than one weapon type: "
                f"{duplicate.name} and {group.name}"
            )
        cls._by_name[group.name] = group

    @classmethod
    def named(cls, name: str) -> WeaponGroup:
        if not cls._loaded:
            cls.load_all()
        return cls._by_name[name]

    @classmethod
    def _each_weapon_group(cls) -> Iterator[WeaponGroup]:
        names = []
        links = []
        for group_file_path in Path("resources/weapons").glob("**/*.yaml"):
            with group_file_path.open(encoding="utf8") as group_file:
                data = yaml.safe_load(group_file)
            name = data["name"]
            names.append(name)
            try:
                weapon_type = WeaponType(data["type"])
            except KeyError:
                weapon_type = (
                    WeaponType.AAM
                    if group_file_path.parent.name == "a2a-missiles"
                    else WeaponType.UNKNOWN
                )
            year = data.get("year")
            fallback_name = data.get("fallback")
            if fallback_name:
                links.append((name, fallback_name))
            range_nm = data.get("range")
            launch_range = nautical_miles(range_nm) if range_nm is not None else None
            group = WeaponGroup(name, weapon_type, year, fallback_name, launch_range)

            target_overrides = data.get("target_overrides", {})
            object.__setattr__(group, "target_overrides", target_overrides)
            object.__setattr__(
                group,
                "target_overrides_fallback",
                data.get("target_overrides_fallback", {}),
            )

            for clsid in data["clsids"]:
                weapon = Weapon(clsid, group)
                Weapon.register(weapon)
                group.weapons.append(weapon)
            yield group

        for name, fb in links:
            if fb not in names:
                sn = "Unknown"
                for n in names:
                    if fb in n:
                        sn = n
                        break
                logging.error(
                    f"Weapon '{name}' has invalid fallback '{fb}': suggested = {sn}"
                )

    @classmethod
    def register_clean_pylon(cls) -> None:
        group = WeaponGroup(
            "Clean pylon",
            type=WeaponType.UNKNOWN,
            introduction_year=None,
            fallback_name=None,
        )
        cls.register(group)
        weapon = Weapon("<CLEAN>", group)
        Weapon.register(weapon)
        group.weapons.append(weapon)

    @classmethod
    def register_unknown_weapons(cls, seen_clsids: set[str]) -> None:
        unknown_weapons = set(weapon_ids.keys()) - seen_clsids
        group = WeaponGroup(
            "Unknown",
            type=WeaponType.UNKNOWN,
            introduction_year=None,
            fallback_name=None,
        )
        cls.register(group)
        for clsid in unknown_weapons:
            weapon = Weapon(clsid, group)
            Weapon.register(weapon)
            group.weapons.append(weapon)

    @classmethod
    def load_all(cls) -> None:
        if cls._loaded:
            return
        seen_clsids: set[str] = set()
        for group in cls._each_weapon_group():
            cls.register(group)
            seen_clsids.update(w.clsid for w in group.weapons)
        cls.register_clean_pylon()
        cls.register_unknown_weapons(seen_clsids)
        cls._loaded = True


@dataclass(frozen=True)
class Pylon:
    number: int
    allowed: set[Weapon]
    is_pobit: bool = False

    def can_equip(self, weapon: Weapon) -> bool:
        # TODO: Fix pydcs to support the <CLEAN> "weapon".
        # <CLEAN> is a special case because pydcs doesn't know about that "weapon", so
        # it's not compatible with *any* pylon. Just trust the loadout and try to equip
        # it.
        #
        # A similar hack exists in QPylonEditor to forcibly add "Clean" to the list of
        # valid configurations for that pylon if a loadout has been seen with that
        # configuration.
        return weapon in self.allowed or weapon.clsid == "<CLEAN>"

    def equip(
        self,
        unit: FlyingUnit,
        weapon: Weapon,
        settings: Optional[Dict[str, Any]] = None,
    ) -> None:
        if not self.can_equip(weapon):
            logging.error(f"Pylon {self.number} cannot equip {weapon.name}")
            if (
                unit.unit_type is eurofighter.Eurofighter
                or self.is_pobit
                or weapon.clsid in f16_pobit.stations_by_clsid
            ):
                return
        if weapon.clsid in f16_pobit.PIDS_SELECTORS:
            unit.chaff, unit.flare, settings = f16_pobit.pids_load(
                settings or {}, unit.unit_type.chaff, unit.unit_type.flare
            )
        assignment = self.make_pydcs_assignment(weapon, settings)
        if self.is_pobit and self.number not in unit.unit_type.pylons:
            # pydcs only knows the stock airframe's stations. DCS reads the
            # extra stations from the same payload table as the stock ones.
            data = assignment[1]
            unit.pylons[self.number] = {"CLSID": data["clsid"]}
            if "settings" in data:
                unit.pylons[self.number]["settings"] = data["settings"]
            return
        unit.load_pylon(assignment, self.number)

    def make_pydcs_assignment(
        self, weapon: Weapon, settings: Optional[Dict[str, Any]] = None
    ) -> PydcsWeaponAssignment:
        weapon_data = dict(weapon.pydcs_data)
        # Add settings if provided and weapon supports them
        if settings and weapon.has_settings():
            weapon_data["settings"] = settings
        elif self.is_pobit:
            # The catalogue's list describes editor controls, not saved values.
            weapon_data.pop("settings", None)
        return self.number, weapon_data

    def available_on(self, date: datetime.date, faction: Faction) -> Iterator[Weapon]:
        for weapon in self.allowed:
            if weapon.available_on(date, faction):
                yield weapon

    @classmethod
    def for_aircraft(cls, aircraft: AircraftType, number: int) -> Pylon:
        # In pydcs these are all arbitrary inner classes of the aircraft type.
        # The only way to identify them is by their name.
        pylons = [
            v
            for v in aircraft.dcs_unit_type.__dict__.values()
            if inspect.isclass(v) and v.__name__.startswith("Pylon")
        ]

        # And that Pylon class has members with irrelevant names that have
        # values of (pylon number, allowed weapon).
        allowed = set()
        for pylon in pylons:
            for key, value in pylon.__dict__.items():
                if key.startswith("__"):
                    continue
                pylon_number, weapon = value
                if pylon_number != number:
                    continue
                allowed_weapon = Weapon.with_clsid(weapon["clsid"])
                if allowed_weapon is not None:
                    allowed.add(allowed_weapon)

        if getattr(aircraft, "variant_id", None) == f16_pobit.VARIANT:
            if number > 12:
                allowed.clear()
            elif number in (4, 6):
                allowed = {w for w in allowed if w.clsid not in f16_pobit.idf_stores}
            for clsid, stations in f16_pobit.all_mounts.items():
                if (
                    number in stations
                    and (store := Weapon.with_clsid(clsid)) is not None
                ):
                    allowed.add(store)
            return cls(number, allowed, is_pobit=True)
        return cls(number, allowed)

    @classmethod
    def iter_pylons(cls, aircraft: AircraftType) -> Iterator[Pylon]:
        numbers = (
            range(1, 16)
            if getattr(aircraft, "variant_id", None) == f16_pobit.VARIANT
            else sorted(aircraft.dcs_unit_type.pylons)
        )
        for pylon in numbers:
            yield cls.for_aircraft(aircraft, pylon)
