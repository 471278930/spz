"""The scripted game's cursor world: the game draws its own cursor, and decides a click by its tip."""
from __future__ import annotations

import pytest

from mhxy_trade import layout, ui_state
from mhxy_trade.aiming import SpriteFinder, aim_roi
from mhxy_trade.layout import slot_rect
from mhxy_trade.model import Rect
from mhxy_trade.tooltip import find_tooltip
from tests.fakes import (AIM_CONTROL_RECTS, NATIVE_CURSOR_TIPS, CursorWorld, ScriptedGame,
                         three_item_base, tooltip_over)

SUMMONS_CENTRE = layout.tab_rect("summons").center()


@pytest.fixture(scope="module")
def finder() -> SpriteFinder:
    return SpriteFinder.from_assets()


def make_game(fixture_frame, world: CursorWorld | None) -> ScriptedGame:
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=fixture_frame(1), summons=fixture_frame(6))
    return game


def test_the_sprite_is_painted_at_pointer_plus_offset(finder, fixture_frame):
    game = make_game(fixture_frame, CursorWorld(offsets=[(14, -6)]))
    game.move_to(300, 140)
    hit = finder.find(game.capture(), aim_roi(Rect(295, 135, 11, 11)))
    assert hit is not None and hit[:2] == (314, 134)
    assert game.pointer_client() == (300, 140)


def test_press_hits_the_control_under_the_tip_not_the_pointer(fixture_frame):
    game = make_game(fixture_frame, CursorWorld(offsets=[(14, -6)]))
    cx, cy = SUMMONS_CENTRE
    game.move_to(cx + 30, cy - 8)             # the pointer is on the tab, the tip (+14,-6) is off it
    game.press()
    assert ui_state.detect_view(game.capture()) == "items"
    game.move_to(cx - 14, cy + 6)             # now the tip is on the tab centre
    game.press()
    assert ui_state.detect_view(game.capture()) == "summons"
    assert ("press",) in game.actions and game.press_points == [(cx + 44, cy - 14), (cx, cy)]


def test_a_pointer_hit_world_clicks_at_the_pointer(fixture_frame):
    game = make_game(fixture_frame, CursorWorld(offsets=[(14, -6)], hit="pointer"))
    game.move_to(*SUMMONS_CENTRE)
    game.press()
    assert ui_state.detect_view(game.capture()) == "summons"


def test_reroll_modes():
    world = CursorWorld(offsets=[(1, 1), (2, 2), (3, 3)], reroll="long", long_move_px=30)
    game = ScriptedGame(cursor_world=world)
    assert world.offset == (1, 1)
    game.move_to(100, 100)                    # a long move from the start position re-rolls
    assert world.offset == (2, 2)
    game.move_path_to(110, 100)               # a 10 px correction keeps it
    assert world.offset == (2, 2)
    game.move_to(200, 100)
    assert world.offset == (3, 3)
    every = CursorWorld(offsets=[(1, 1), (2, 2), (3, 3)], reroll="every")
    g2 = ScriptedGame(cursor_world=every)
    for point, expect in (((10, 10), (2, 2)), ((11, 10), (3, 3)), ((12, 10), (1, 1))):
        g2.move_to(*point)
        assert every.offset == expect
    never = CursorWorld(offsets=[(1, 1), (2, 2)], reroll="never")
    g3 = ScriptedGame(cursor_world=never)
    g3.move_to(500, 500)
    g3.move_to(10, 10)
    assert never.offset == (1, 1)


def test_the_sprite_can_be_hidden_from_the_start_or_after_some_presses(finder, fixture_frame):
    hidden = make_game(fixture_frame, CursorWorld(sprite_visible=False))
    hidden.move_to(300, 140)
    assert finder.find(hidden.capture(), aim_roi(Rect(295, 135, 11, 11))) is None

    fading = make_game(fixture_frame, CursorWorld(offsets=[(14, -6)], hide_after_presses=1))
    fading.move_to(300, 140)
    assert finder.find(fading.capture(), aim_roi(Rect(295, 135, 11, 11))) is not None
    fading.press()
    assert finder.find(fading.capture(), aim_roi(Rect(295, 135, 11, 11))) is None


def test_without_a_cursor_world_the_pointer_is_the_click_point(fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(1), summons=fixture_frame(6))
    game.move_path_to(*SUMMONS_CENTRE)
    assert game.pointer_client() == SUMMONS_CENTRE
    game.press()
    assert game.press_points == [SUMMONS_CENTRE]
    assert ui_state.detect_view(game.capture()) == "summons"


@pytest.mark.parametrize("n", sorted(range(1, 7)))
def test_native_sprites_in_fixtures_01_to_06_never_sit_fully_inside_an_aim_roi(n):
    """The reference screenshots already carry the game's cursor; a second sprite in a search window
    would make the finder (rightly) call it ambiguous, so the fake frames must stay clear of them."""
    tx, ty = NATIVE_CURSOR_TIPS[n]
    for rect in AIM_CONTROL_RECTS:
        roi = aim_roi(rect)
        inside = (roi.x <= tx and tx + 27 <= roi.x + roi.w and roi.y <= ty and ty + 27 <= roi.y + roi.h)
        assert not inside, f"fixture {n:02d}'s own cursor sits inside the aim window of {rect}"


def test_a_slot_is_hovered_by_the_tip_not_the_pointer(fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld(offsets=[(40, 10)]))
    idle = three_item_base(fixture_frame)
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, fixture_frame(7), 0),
                                            1: tooltip_over(idle, fixture_frame(8), 1)})
    cx, cy = slot_rect("other", 0).center()
    game.move_to(cx, cy)                          # the pointer is in slot 0, the tip (+40,+10) in slot 1
    assert find_tooltip(game.capture(), 1) is not None
    game.move_to(cx - 40, cy - 10)                # now the tip is on slot 0's centre
    assert find_tooltip(game.capture(), 0) is not None


def test_a_pointer_hit_world_hovers_by_the_pointer(fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld(offsets=[(40, 10)], hit="pointer"))
    idle = three_item_base(fixture_frame)
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, fixture_frame(7), 0)})
    game.move_to(*slot_rect("other", 0).center())
    assert find_tooltip(game.capture(), 0) is not None
