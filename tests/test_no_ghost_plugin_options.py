"""No code may make a RAISING read of a plugin that is not shipped.

Settings.plugin_option raises on a missing key, and a dropped plugin never gets its
defaults written, so one read of it takes down mission generation.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: The raising form only. plugin_option_or takes a default and cannot fail;
#: set_plugin_option only writes.
CALL = re.compile(r"""(?<![_\w])plugin_option\(\s*['"]([^'"]+)['"]""")


def _shipped_plugins() -> set[str]:
    return {p.name for p in (REPO / "resources/plugins").iterdir() if p.is_dir()}


def _sources() -> list[Path]:
    return [path for root in ("game", "qt_ui") for path in (REPO / root).rglob("*.py")]


def test_old_settings_cannot_reactivate_airboss_or_markerops() -> None:
    from game.plugins import LuaPluginManager
    from game.settings import Settings

    retired = {"airboss", "MooseMarkerOps"}
    legacy = {
        "airboss": True,
        "airboss.enableTanker": True,
        "MooseMarkerOps": True,
        "bigeye": False,
        "airboss_custom": True,
    }
    preset = Settings.deserialize_state_dict({"plugins": legacy})
    assert preset["plugins"] == {"bigeye": False, "airboss_custom": True}
    assert legacy["airboss"] is True
    assert retired.isdisjoint(p.identifier for p in LuaPluginManager.plugins())
    assert retired.isdisjoint(_shipped_plugins())


def test_no_raising_read_of_a_plugin_that_is_not_shipped() -> None:
    shipped = _shipped_plugins()
    ghosts: dict[str, set[str]] = {}
    for path in _sources():
        for match in CALL.finditer(path.read_text(encoding="utf-8", errors="ignore")):
            plugin = match.group(1).split(".")[0]
            if plugin not in shipped:
                ghosts.setdefault(plugin, set()).add(path.relative_to(REPO).as_posix())
    assert not ghosts, f"raising reads of plugins that are not shipped: {ghosts}"


def test_the_check_can_see_a_real_read() -> None:
    """Otherwise a broken pattern would pass by finding nothing at all."""
    found = {
        match.group(1).split(".")[0]
        for path in _sources()
        for match in CALL.finditer(path.read_text(encoding="utf-8", errors="ignore"))
    }
    assert found, "the pattern matched nothing anywhere, so it proves nothing"
