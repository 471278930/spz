"""read_hover: the aimed hover shared by the reader and `enroll variant`."""
import json

import pytest

from mhxy_trade.aiming import AIM_CLICK_ATTEMPTS, AimLog, Aimer, SpriteFinder, all_cursor_lost
from mhxy_trade.hovering import read_hover
from mhxy_trade.layout import park_point, slot_rect
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import DEFAULT_LINES, TooltipRead, find_tooltip, text_mask, variant_signature
from tests.fakes import CursorWorld, FakeClock, ScriptedGame, three_item_base, tooltip_over
from tests.helpers import crop_slot, in_rect

OFFSET = (40, 10)     # unaimed, a pointer on slot 0's centre would put the tip inside slot 1
ITEM, SLOT0 = "魔兽要诀", slot_rect("other", 0)


def make_scene(fixture_frame, tmp_path, world, *, hover=True):
    idle, f7 = three_item_base(fixture_frame), fixture_frame(7)
    store = TemplateStore(tmp_path / "store")
    store.add_icon(ITEM, crop_slot(idle, 0))
    store.add_variant(ITEM, "甲", variant_signature(text_mask(f7, find_tooltip(f7, 0))))
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, f7, 0)} if hover else {})
    return game, store


def hover(game, store, clock=None, log=None, **overrides):
    clock = clock or FakeClock()
    aimer = overrides.pop("aimer", None) or Aimer(SpriteFinder.from_assets(), clock, log)
    kwargs = dict(capture=lambda: game.capture(),
                  park=lambda: game.move_to(*park_point()) or True,
                  move=lambda x, y: game.move_path_to(x, y) or True,
                  clock=clock, settle_s=0.05, poll_s=0.05, timeout_s=1.0)
    kwargs.update(overrides)
    return read_hover(game, aimer, store, 0, ITEM, DEFAULT_LINES, **kwargs), aimer


def test_the_slot_is_read_when_the_tip_is_a_slot_away_from_the_pointer(fixture_frame, tmp_path):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    result, _ = hover(game, store)
    assert result.read == TooltipRead("matched", "甲")
    assert result.attempts == (("aimed", True),) and not result.refused
    assert in_rect(SLOT0, game.cursor_world.tip(game.pointer_client()))
    assert game.press_points == []                       # a hover never presses
    rect = find_tooltip(game.capture(), 0)
    assert result.tooltip is not None and result.tooltip.shape[:2] == (rect.h, rect.w)


def test_a_tip_that_leaves_the_slot_voids_the_attempt(fixture_frame, tmp_path):
    # Review focus 2: the tooltip is on screen, but the pointer is nudged one slot over before the tip
    # is measured again -- that reading must not be trusted; the next attempt re-aims and succeeds.
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    clock = FakeClock()
    aimer = Aimer(SpriteFinder.from_assets(), clock)
    real, done = game.capture, []

    def capture():
        frame = real()
        if aimer.last is not None and not done:          # the first capture after the aim: the poll
            done.append(1)
            x, y = game.pointer_client()
            game.move_to(x + 56, y)
        return frame

    game.capture = capture
    result, _ = hover(game, store, aimer=aimer, clock=clock)
    assert result.attempts == (("aimed", False), ("aimed", True))
    assert result.read == TooltipRead("matched", "甲")


def test_a_lost_cursor_uses_every_attempt_and_is_reported_as_lost(fixture_frame, tmp_path):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(sprite_visible=False))
    result, _ = hover(game, store)
    assert result.read.state == "absent" and result.tooltip is None
    assert result.attempts == (("CURSOR_NOT_FOUND", None),) * AIM_CLICK_ATTEMPTS
    assert all_cursor_lost(result.attempts) and game.press_points == []


def test_a_tooltip_that_never_shows_costs_every_attempt(fixture_frame, tmp_path):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]), hover=False)
    clock = FakeClock()
    result, _ = hover(game, store, clock=clock)
    assert result.read.state == "absent"
    assert result.attempts == (("aimed", False),) * AIM_CLICK_ATTEMPTS
    assert clock.now() >= AIM_CLICK_ATTEMPTS * 1.0


def test_an_unlisted_variant_is_unknown_after_a_single_attempt(fixture_frame, tmp_path):
    game, _store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    bare = TemplateStore(tmp_path / "empty")             # the icon is known, no variant is enrolled
    bare.add_icon(ITEM, crop_slot(three_item_base(fixture_frame), 0))
    result, _ = hover(game, bare)
    assert result.read.state == "unknown" and result.tooltip is not None
    assert result.attempts == (("aimed", True),)


@pytest.mark.parametrize("guard", ["capture", "park", "move"])
def test_a_refusing_guard_ends_the_hover_at_once(fixture_frame, tmp_path, guard):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    refuse = {"capture": dict(capture=lambda: None), "park": dict(park=lambda: False),
              "move": dict(move=lambda x, y: False)}[guard]
    result, _ = hover(game, store, **refuse)
    assert result.refused and result.read.state == "absent" and game.press_points == []


def test_every_attempt_is_logged_under_the_hover_control_name(fixture_frame, tmp_path):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    hover(game, store, log=AimLog(tmp_path / "logs"))
    rows = [json.loads(line) for line in
            next((tmp_path / "logs").glob("*/aim.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert [(r["control"], r["outcome"], r["hit"]) for r in rows] == [("悬停：魔兽要诀", "aimed", True)]
