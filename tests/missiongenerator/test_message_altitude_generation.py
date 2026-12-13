"""Verify the saved altitude preference reaches the generated mission Lua."""

from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import patch

import pytest
from dcs import Mission
from dcs.action import DoScript, DoScriptFile
from dcs.translation import String
from dcs.triggers import TriggerStart

from game.missiongenerator.luagenerator import LuaGenerator
from game.missiongenerator.missiondata import MissionData
from game.settings import Settings
from game.settings.settings import MessageAltitudeUnits


@pytest.mark.parametrize("units", list(MessageAltitudeUnits))
def test_altitude_units_exported_to_mission(units: MessageAltitudeUnits) -> None:
    settings = Settings(message_altitude_units=units, gps_jamming_enabled=False)
    game: Any = NS(
        settings=settings,
        theater=NS(
            controlpoints=[],
            iads_network=NS(advanced_iads=False, skynet_nodes=lambda _: []),
        ),
    )
    mission = Mission()
    LuaGenerator(game, mission, MissionData()).generate_plugin_data()
    data = next(
        action
        for trigger in mission.triggerrules.triggers
        for action in trigger.actions
        if isinstance(action, DoScript) and "dcsRetribution" in action.text.id
    )
    lua = pytest.importorskip("lupa.lua51").LuaRuntime(unpack_returned_tuples=True)
    lua.execute("env={info=function()end}")
    lua.execute(data.text.id)
    assert lua.eval("dcsRetribution.messageAltitudeUnits") == units.value


def test_altitude_formatter_is_loaded_before_mission_plugins() -> None:
    settings = Settings(
        message_altitude_units=MessageAltitudeUnits.METERS,
        gps_jamming_enabled=False,
        mission_log_enabled=False,
    )
    game: Any = NS(
        settings=settings,
        theater=NS(
            controlpoints=[],
            iads_network=NS(advanced_iads=False, skynet_nodes=lambda _: []),
        ),
    )
    mission = Mission()
    existing = TriggerStart(comment="Existing mission startup")
    existing.add_action(DoScript(String("assert(EscalationAltitude ~= nil)")))
    mission.triggerrules.triggers.append(existing)
    generator = LuaGenerator(game, mission, MissionData())

    def inject_test_plugin() -> None:
        trigger = TriggerStart(comment="Test plugin")
        trigger.add_action(
            DoScript(String("assert(EscalationAltitude.format(304.8, 2) == '305 m')"))
        )
        mission.triggerrules.triggers.append(trigger)

    with (
        patch("game.missiongenerator.luagenerator.prepare_campaign", return_value=None),
        patch("game.missiongenerator.luagenerator.inject_campaign"),
        patch("game.missiongenerator.luagenerator.imac.options", return_value={}),
        patch("game.missiongenerator.luagenerator.imac.configure"),
        patch("game.missiongenerator.luagenerator.imac.inject"),
        patch("game.missiongenerator.luagenerator.flightoutcomes.inject"),
        patch.object(generator, "inject_plugins", side_effect=inject_test_plugin),
        patch.object(generator, "_inject_aircraft_maintenance"),
        patch.object(generator, "_seed_scenery_objectives"),
        patch.object(generator, "_seed_persistent_damage"),
        patch.object(generator, "_inject_barcap_refuelling"),
        patch.object(generator, "_inject_sam_transit_defense"),
    ):
        generator.generate()

    triggers = mission.triggerrules.triggers
    assert [t.comment for t in triggers] == [
        "Set DCS Escalation data",
        "Message altitude formatting",
        "Test plugin",
        "Existing mission startup",
    ]
    lua = pytest.importorskip("lupa.lua51").LuaRuntime(unpack_returned_tuples=True)
    lua.execute("env={info=function()end}")
    for trigger in triggers:
        for action in trigger.actions:
            if isinstance(action, DoScript):
                lua.execute(action.text.id)
            elif isinstance(action, DoScriptFile):
                source = mission.map_resource.files["DEFAULT"][action.file_res_key.key]
                with open(source, encoding="utf-8-sig") as file:
                    lua.execute(file.read())
