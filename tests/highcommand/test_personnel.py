from types import SimpleNamespace as NS
from typing import Any
from uuid import uuid4
from unittest.mock import patch, PropertyMock

import pytest
from faker import Faker

from game.highcommand.orders import HighCommand, Ticket, Order
from game.highcommand.prizes import CannotGive, kind_of
from game.squadrons.pilot import Pilot
from game.squadrons.squadron import Squadron
from game.squadrons.experience import PilotOutcomes, XP_COMMAND
from game.theater import Player
from game.ato import FlightType
from tests.highcommand.test_prizes import _prize
from tests.squadrons.test_pilot_limit import _squadron
from tests.squadrons.test_pilot_experience import _processor, _PromotingSquadron


def test_recruitment_limits_and_expiry() -> None:
    s = _squadron(limit=2)
    s.settings.enable_squadron_aircraft_limits = True
    s.id, s.max_size, s.aircraft, s.nickname = uuid4(), 8, "Test", None
    s.location = NS(name="Airfield", position=None)
    s.available_pilots = [Pilot("Owner", player=True), Pilot("Retiring")]
    s.current_roster = list(s.available_pilots)
    cmd = HighCommand()
    game: Any = NS(
        turn=6,
        settings=s.settings,
        high_command_for=lambda side: cmd,
        coalition_for=lambda side: NS(air_wing=NS(iter_squadrons=lambda: [s])),
    )
    s.coalition.game = game

    def spend(kind: str, *picks: str) -> None:
        t = Ticket(_prize(kind, 8), "Test", 6)
        cmd.tickets = [t]
        cmd.spend(game, t, (str(s.id), *picks))
        assert not cmd.tickets

    with patch.object(
        Squadron, "faker", new_callable=PropertyMock, return_value=Faker()
    ):
        with pytest.raises(CannotGive):
            spend("ace", str(s.current_roster[0].id))
        assert cmd.tickets and len(s.available_pilots) == 2
        spend("ace", str(s.current_roster[1].id))
        assert s.living_pilots[-1].record.xp == s.settings.live_pilots_rank_excellent_xp
        spend("pilots")
        assert len(s.available_pilots) == 6
        spend("pilot-limit")
        spend("aircraft-limit")
        assert (s.pilot_limit, s.unfilled_pilot_slots(), s.max_size) == (10, 8, 16)
        game.turn = 10
        s.tend_morale = lambda turn: None
        s.replenish_lost_pilots = lambda: None
        s.deliver_orders = lambda: None
        s.end_turn()
        assert len(s.living_pilots) == len(s.available_pilots) == 2
        assert s.living_pilots[0].player


def test_xp_bonuses_apply_to_the_credited_package_and_side() -> None:
    p = Pilot("Pilot")
    f = NS(
        squadron=_PromotingSquadron(),
        unit_type="Test",
        flight_type=FlightType.BARCAP,
        roster=NS(iter_pilots=lambda: [p]),
    )
    target = NS(name="Depot", control_point=NS(captured=Player.RED))
    unit = NS(ground_object=target, alive=True)
    target.units = [unit]
    package = NS(flights=[f], target=target)
    f.package = package
    f.squadron.player = Player.BLUE
    cmd = HighCommand(orders=[Order("Depot", 0, 1, 6, _prize("package-xp", 8))])
    game: Any = NS(
        turn=3, high_command_for=lambda side: cmd, theater=NS(ground_objects=[target])
    )
    mapping = NS(theater_unit=unit)
    d: Any = NS(
        pilot_outcomes=PilotOutcomes(),
        state_data=NS(kill_details=[dict(initiator="pilot", target="target")]),
        resolve_killed_object=lambda name: mapping,
        ground_object_losses=[],
        scenery_object_losses=[],
        unit_map=NS(flight=lambda name: NS(flight=f)),
    )
    assert not cmd.package_bonuses(game, d)
    d.ground_object_losses = [mapping]
    proc = _processor()
    proc.game.settings = _squadron().settings
    proc.game.settings.morale_enabled = False
    proc._package_bonuses = cmd.package_bonuses(game, d)
    assert proc._package_bonuses == {id(package): 8}
    prize = _prize("faction-xp", 4)
    kind = kind_of(prize)
    assert kind and kind.give
    kind.give(game, prize, ())
    proc._faction_bonuses = {True: cmd.effects[0].xp_percent}
    ato: Any = NS(packages=[package])
    proc._commit_pilot_experience(ato, d, {})
    assert p.record.xp == 550
    assert d.pilot_outcomes.xp_awards[0].reasons[XP_COMMAND] == 50
    game.turn = 5
    assert cmd.end_effects(game) and not cmd.effects
