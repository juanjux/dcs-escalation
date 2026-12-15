from __future__ import annotations

import logging
import random
from typing import TYPE_CHECKING, Iterator, Optional

from game.armedforces.forcegroup import ForceGroup
from game.data.groups import GroupTask
from game.layout import LAYOUTS
from game.profiling import logged_duration

if TYPE_CHECKING:
    from game.factions.faction import Faction


class ArmedForces:
    """Represents all ForceGroups which are available to the faction"""

    def __init__(self, faction: Faction):
        self.catalog_version = 1
        self.forces: list[ForceGroup] = []
        with logged_duration(f"Loading armed forces for {faction.name}"):
            self._load_forces(faction)

    def migrate_catalog(self, faction: Faction) -> None:
        """Refresh saved buy options once, preserving later faction edits."""
        if getattr(self, "catalog_version", 0) >= 1:
            return
        from game.dcs.groundunittype import GroundUnitType

        changed = faction.move_misclassified_missiles()
        # Only extend the original roster of the two affected stock factions.
        if faction.name in {"Blufor Current", "USA 2020"} and {
            u.dcs_id for u in faction.missiles
        } == {"CH_M270A1_ATACMS"}:
            faction.missiles = set(faction.missiles) | {
                GroundUnitType.named("MLRS M142 HIMARS ATACMS HE [CH]"),
                GroundUnitType.named("MLRS M142 HIMARS ATACMS CM [CH]"),
            }
            faction.__dict__.pop("accessible_units", None)
            changed = True
        if changed:
            self.forces = ArmedForces(faction).forces
        self.catalog_version = 1

    def add_or_update_force_group(self, new_group: ForceGroup) -> None:
        """Adds or update a forcegroup depending if a forcegroup with the exact same
        tasking already exists"""
        # Check if a force group with the same tasking already exists
        for force_group in self.forces:
            if force_group.tasks == new_group.tasks:
                # Update existing group if tasks are equal
                force_group.merge_group(new_group)
                return
        # Add a new force group
        self.forces.append(new_group)

    def _load_forces(self, faction: Faction) -> None:
        """Initialize the ArmedForces for the given faction.
        This will create a ForceGroup for each generic Layout and PresetGroup"""

        # Generate ForceGroup for all generic layouts by iterating over
        # all layouts which are usable by the given faction.
        for layout in LAYOUTS.layouts:
            if layout.generic and layout.usable_by_faction(faction):
                # Creates a faction compatible ForceGroup
                self.add_or_update_force_group(ForceGroup.for_layout(layout, faction))

        # Add all preset groups afterwards to prevent them being merged with generics
        for preset_group in faction.preset_groups:
            try:
                self.forces.append(preset_group.initialize_for_faction(faction))
            except Exception as ex:
                logging.error(
                    "Skipping unusable preset group '%s' for faction '%s': %s",
                    preset_group.name,
                    faction.name,
                    ex,
                )

    def groups_for_task(self, group_task: GroupTask) -> Iterator[ForceGroup]:
        for force_group in self.forces:
            if group_task in force_group.tasks:
                yield force_group

    def groups_for_tasks(self, tasks: list[GroupTask]) -> list[ForceGroup]:
        groups = []
        for task in tasks:
            for group in self.groups_for_task(task):
                if group not in groups:
                    groups.append(group)
        return sorted(groups, key=lambda g: g.name)

    def random_group_for_task(self, group_task: GroupTask) -> Optional[ForceGroup]:
        # never_random groups stay out of the roll but stay in groups_for_task, so a
        # player can still buy one where the band allows it.
        unit_groups = [
            g for g in self.groups_for_task(group_task) if not g.never_random
        ]
        return random.choice(unit_groups) if unit_groups else None
