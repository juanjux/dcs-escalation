from typing import Any

from game.server.frontlines.models import FrontLineJs
from tests.test_armor_movement_planning import world  # noqa: F401
from tests.test_reserve_frontline_integration import front, shift  # noqa: F401


def test_front_line_keeps_both_base_names_as_it_moves(front: Any) -> None:
    theater = front.game.theater
    before = FrontLineJs.for_front_line(theater, front.line)
    shift(front, 0.4, 0.6)
    after = FrontLineJs.for_front_line(theater, front.line)

    assert before.extents != after.extents
    assert before.blue_cp_name == after.blue_cp_name == front.a.name
    assert before.red_cp_name == after.red_cp_name == front.enemy.name
