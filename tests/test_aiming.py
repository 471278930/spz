"""The cursor-sprite finder and the closed-loop aim (pure logic: no Windows, no live game)."""
from __future__ import annotations

import numpy as np
import pytest

from mhxy_trade.aiming import (AIM_ITERS, LOCATE_TRIES, LOCATE_WAIT_S, SpriteFinder, aim, aim_roi,
                               locate, tip_inside)
from mhxy_trade.model import Rect
from tests.helpers import paint_cursor

# Where the game's own cursor sits in the live reference screenshots (their ground truth).
NATIVE_SPRITES = {1: (668, 259), 2: (664, 357), 3: (405, 285), 4: (508, 255), 5: (410, 253),
                  6: (481, 303), 7: (136, 348), 8: (210, 346), 9: (269, 364)}
FULL_FRAME = Rect(0, 0, 1036, 831)


@pytest.fixture(scope="module")
def finder() -> SpriteFinder:
    return SpriteFinder.from_assets()


@pytest.mark.parametrize("n", sorted(NATIVE_SPRITES))
def test_finder_locates_the_native_sprite_in_the_reference_fixtures(finder, fixture_raw, n):
    hit = finder.find(fixture_raw(n), FULL_FRAME)
    assert hit is not None
    x, y, score = hit
    assert (x, y) == NATIVE_SPRITES[n]
    assert score <= 0.06


@pytest.mark.parametrize("tip", [(300, 140), (520, 110), (410, 400), (350, 415)])
def test_painted_sprite_is_found_at_the_exact_tip(finder, fixture_frame, tip):
    frame = fixture_frame(1)
    paint_cursor(frame, tip)
    hit = finder.find(frame, aim_roi(Rect(tip[0] - 5, tip[1] - 5, 11, 11)))
    assert hit is not None
    assert hit[:2] == tip
    assert hit[2] < 0.01


def test_two_sprites_in_the_roi_are_ambiguous(finder, fixture_frame):
    frame = fixture_frame(1)
    roi = aim_roi(Rect(310, 135, 20, 20))
    paint_cursor(frame, (300, 140))
    assert finder.find(frame, roi) is not None
    paint_cursor(frame, (340, 140))
    assert finder.find(frame, roi) is None


def test_a_roi_smaller_than_the_template_or_off_the_frame_returns_none(finder, fixture_frame):
    frame = fixture_frame(1)
    paint_cursor(frame, (300, 140))
    assert finder.find(frame, Rect(300, 100, 20, 20)) is None
    assert finder.find(frame, Rect(2000, 2000, 100, 100)) is None


@pytest.mark.parametrize("fill", [0, 128])
def test_non_finite_or_flat_scores_are_no_match(finder, fill):
    assert finder.find(np.full((831, 1036, 3), fill, np.uint8), FULL_FRAME) is None


def test_a_black_redraw_frame_does_not_hide_or_fake_the_sprite(finder):
    # The game paints the dialog solid black while it redraws; masked matching then divides by zero
    # (NaN/inf scores) everywhere except at the sprite itself.
    frame = np.zeros((831, 1036, 3), np.uint8)
    paint_cursor(frame, (300, 140))
    hit = finder.find(frame, aim_roi(Rect(310, 150, 10, 10)))
    assert hit is not None and hit[:2] == (300, 140) and np.isfinite(hit[2])


def test_aim_roi_is_centred_on_the_rect():
    roi = aim_roi(Rect(300, 100, 70, 23))
    assert (roi.x + roi.w // 2, roi.y + roi.h // 2) == (335, 111)
    assert roi.w == roi.h == 181


# ---- the aim loop against a stub world (the offset logic, not the images) ------------------------
class World:
    """Pointer + game-cursor offset.  The finder reports tip = pointer + offset."""

    def __init__(self, offsets, reroll: bool, start: tuple[int, int]) -> None:
        self.offsets, self.reroll, self.pointer, self.i = list(offsets), reroll, start, 0
        self.events: list[tuple] = []
        self.frame = np.zeros((4, 4, 3), np.uint8)

    @property
    def offset(self) -> tuple[int, int]:
        return self.offsets[self.i % len(self.offsets)]

    def capture(self):
        self.events.append(("capture",))
        return self.frame

    def read_pointer(self):
        return self.pointer

    def move(self, x: int, y: int) -> bool:
        self.events.append(("move", x, y))
        self.pointer = (x, y)
        if self.reroll:
            self.i += 1
        return True

    def sleep(self, seconds: float) -> None:
        self.events.append(("sleep", seconds))

    def moves(self) -> list[tuple]:
        return [e for e in self.events if e[0] == "move"]


class WorldFinder:
    def __init__(self, world: World, visible: bool = True) -> None:
        self.world, self.visible = world, visible

    def find(self, frame, roi):
        if not self.visible:
            return None
        return (self.world.pointer[0] + self.world.offset[0],
                self.world.pointer[1] + self.world.offset[1], 0.01)


class SequenceFinder:
    """Reports one scripted tip per capture (None entries mean 'no sprite')."""

    def __init__(self, tips) -> None:
        self.tips = list(tips)

    def find(self, frame, roi):
        tip = self.tips.pop(0)
        return None if tip is None else (tip[0], tip[1], 0.01)


RECT = Rect(300, 100, 70, 23)          # centre (335, 111)


def run_aim(world: World, finder=None, **overrides):
    kwargs = dict(finder=finder or WorldFinder(world), capture=world.capture,
                  pointer=world.read_pointer, move=world.move, sleep=world.sleep)
    kwargs.update(overrides)
    return aim(RECT, **kwargs)


def test_aim_converges_in_two_measurements_for_a_stable_offset():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    result = run_aim(world)
    assert result.outcome == "aimed"
    assert result.errors == ((-12, 5), (0, 0))
    assert result.tip == (335, 111) and result.pointer == (323, 116)
    assert world.events[-1] == ("capture",)       # no move between the last measurement and the press


def test_aim_gives_up_when_every_move_rerolls_the_offset():
    world = World([(12, -5), (-9, 7), (3, 3), (-14, 2), (8, -8), (5, 5), (-6, -6), (10, 1), (0, 9)],
                  reroll=True, start=(335, 111))
    result = run_aim(world)
    assert result.outcome == "NOT_CONVERGED"
    assert len(result.errors) == AIM_ITERS
    assert len(world.moves()) == AIM_ITERS - 1     # no pointless move after the last measurement


def test_aim_reports_cursor_not_found_after_the_locate_tries():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    result = run_aim(world, finder=WorldFinder(world, visible=False))
    assert result.outcome == "CURSOR_NOT_FOUND"
    assert result.tip is None and result.errors == ()
    assert world.events.count(("capture",)) == LOCATE_TRIES
    assert world.events[0] == ("sleep", LOCATE_WAIT_S)
    assert world.moves() == []


def test_locate_needs_two_identical_consecutive_measurements():
    world = World([(0, 0)], reroll=False, start=(0, 0))
    seq = SequenceFinder([(10, 10), (20, 20), (20, 20)])
    assert locate(seq, RECT, world.capture, world.sleep) == (20, 20)
    assert world.events.count(("capture",)) == 3
    world = World([(0, 0)], reroll=False, start=(0, 0))
    seq = SequenceFinder([(10, 10), (20, 20), (10, 10), (20, 20)])
    assert locate(seq, RECT, world.capture, world.sleep) is None


def test_a_refused_capture_or_move_stops_at_once():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    result = run_aim(world, capture=lambda: None)
    assert result.outcome == "REFUSED" and world.moves() == []
    world = World([(12, -5)], reroll=False, start=(335, 111))
    result = run_aim(world, move=lambda x, y: False)
    assert result.outcome == "REFUSED"


def test_tip_inside_uses_the_margin():
    r = Rect(383, 106, 70, 23)
    cy = r.y + r.h // 2
    assert not tip_inside((r.x + 2, cy), r)
    assert tip_inside((r.x + 3, cy), r)
    assert tip_inside((r.x + r.w - 1 - 3, cy), r)
    assert not tip_inside((r.x + r.w - 1 - 2, cy), r)
    with pytest.raises(ValueError):
        tip_inside((12, 12), Rect(10, 10, 5, 5))
