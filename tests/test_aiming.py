"""The cursor-sprite finder and the closed-loop aim (pure logic: no Windows, no live game)."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from mhxy_trade.aiming import (AIM_ITERS, LOCATE_TRIES, LOCATE_WAIT_S, AimLog, AimResult, Aimer,
                               AimSetupError, SpriteFinder, aim, aim_roi, all_cursor_lost,
                               build_aimer, describe_aim_attempts, locate, tip_inside)
from mhxy_trade.layout import park_point
from mhxy_trade.model import Rect
from tests.fakes import CFG, NATIVE_CURSOR_TIPS, CursorWorld, FakeClock, ScriptedGame
from tests.helpers import paint_cursor, paint_ibeam

# Where the game's own cursor sits in the live reference screenshots (their ground truth).
NATIVE_SPRITES = NATIVE_CURSOR_TIPS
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


# ---- the I-beam: over a text field (the own silver box) the game swaps the arrow for it ------------------
@pytest.mark.parametrize("tip", [(271, 117), (240, 112), (300, 120)])
def test_a_text_field_finder_locates_the_ibeam_at_its_hot_spot(finder, fixture_frame, tip):
    frame = fixture_frame(1)
    paint_ibeam(frame, tip)
    roi = aim_roi(Rect(tip[0] - 5, tip[1] - 5, 11, 11))
    hit = finder.find(frame, roi, text_field=True)
    assert hit is not None and hit[:2] == tip and hit[2] < 0.01


def test_an_ordinary_finder_ignores_the_ibeam(finder, fixture_frame):
    # Only an aim at a text field may take an I-beam for the cursor; everywhere else it is not one.
    frame = fixture_frame(1)
    paint_ibeam(frame, (271, 117))
    assert finder.find(frame, aim_roi(Rect(266, 112, 11, 11))) is None


def test_a_text_field_finder_still_finds_the_arrow(finder, fixture_frame):
    frame = fixture_frame(1)
    paint_cursor(frame, (300, 140))
    hit = finder.find(frame, aim_roi(Rect(295, 135, 11, 11)), text_field=True)
    assert hit is not None and hit[:2] == (300, 140)


def test_an_arrow_and_an_ibeam_in_view_are_two_cursors_and_so_ambiguous(finder, fixture_frame):
    frame = fixture_frame(1)
    paint_cursor(frame, (300, 140))
    paint_ibeam(frame, (271, 117))
    assert finder.find(frame, aim_roi(Rect(285, 128, 11, 11)), text_field=True) is None


@pytest.mark.parametrize("n", sorted(NATIVE_SPRITES))
def test_the_ibeam_never_matches_anything_in_the_reference_fixtures(finder, fixture_raw, n):
    # Matching the thin cyan shape loosely would pick it out of any bluish area: the arrow must
    # still be the one cursor found, at its native tip, with the text-field shape enabled.
    hit = finder.find(fixture_raw(n), FULL_FRAME, text_field=True)
    assert hit is not None and hit[:2] == NATIVE_SPRITES[n]


def test_a_text_field_aim_accepts_a_loose_x_but_keeps_y_tight():
    # The I-beam's hot spot is exact in y but wanders a few px in x; the box is 102 px wide.
    world = World([(-5, 0)], reroll=False, start=(335, 111))          # the tip starts 5 px left of the centre
    loose = run_aim(world, tol=(8, 1))
    assert loose.outcome == "aimed" and loose.errors == ((5, 0),) and world.moves() == []
    world = World([(-5, 0)], reroll=False, start=(335, 111))
    default = run_aim(world)
    assert default.outcome == "aimed" and default.errors == ((5, 0), (0, 0))     # the default still corrects it
    world = World([(0, -3)], reroll=False, start=(335, 111))          # 3 px off in y: too much even for text
    assert run_aim(world, tol=(8, 1)).errors == ((0, 3), (0, 0))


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
    seq = SequenceFinder([(10, 10), (20, 20)] * (LOCATE_TRIES // 2 + 1))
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


# ---- Aimer, the aim log and the attempt diagnostics ---------------------------------------------
PRESSED = AimResult("pressed", (335, 111), (335, 111), (323, 116), ((-12, 5), (0, 0)))


def test_aim_log_appends_one_json_line_per_record(tmp_path):
    log = AimLog(tmp_path, now=lambda: datetime(2026, 11, 30, 21, 5, 6))
    log.record("召唤兽标签", PRESSED)
    log.record("己方确认框", AimResult("CURSOR_NOT_FOUND", (310, 146), None, None, ()), hit=False)
    lines = (tmp_path / "20261130" / "aim.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first, second = json.loads(lines[0]), json.loads(lines[1])
    assert first["control"] == "召唤兽标签" and first["time"] == "21:05:06"
    assert first["outcome"] == "pressed" and first["steps"] == 2
    assert first["offset"] == [12, -5] and first["hit"] is None
    assert first["target"] == [335, 111] and first["tip"] == [335, 111] and first["pointer"] == [323, 116]
    assert second["offset"] is None and second["hit"] is False and second["steps"] == 0


def test_aim_log_swallows_write_errors(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")
    AimLog(blocker).record("x", PRESSED)     # must not raise


def make_aimer(world: World, visible: bool = True, log: AimLog | None = None) -> Aimer:
    return Aimer(WorldFinder(world, visible), FakeClock(), log)


def test_aim_press_presses_exactly_once_when_aimed(tmp_path):
    world = World([(12, -5)], reroll=False, start=(335, 111))
    game = SimpleNamespace(pointer_client=world.read_pointer)
    presses = []
    aimer = make_aimer(world, log=AimLog(tmp_path, now=lambda: datetime(2026, 11, 30)))
    result = aimer.aim_press(game, RECT, capture=world.capture, move=world.move,
                             press=lambda: presses.append(1) or True)
    assert result.outcome == "pressed" and len(presses) == 1
    assert aimer.last is result
    assert not (tmp_path / "20261130").exists()          # aim_press itself writes no log
    aimer.log("视图标签", hit=True)
    row = json.loads((tmp_path / "20261130" / "aim.jsonl").read_text(encoding="utf-8"))
    assert row["control"] == "视图标签" and row["hit"] is True and row["outcome"] == "pressed"


def test_aim_press_never_presses_when_the_aim_fails():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    game = SimpleNamespace(pointer_client=world.read_pointer)
    presses = []
    result = make_aimer(world, visible=False).aim_press(
        game, RECT, capture=world.capture, move=world.move, press=lambda: presses.append(1) or True)
    assert result.outcome == "CURSOR_NOT_FOUND" and presses == []


def test_a_refused_press_is_reported_as_refused():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    game = SimpleNamespace(pointer_client=world.read_pointer)
    result = make_aimer(world).aim_press(game, RECT, capture=world.capture, move=world.move,
                                         press=lambda: False)
    assert result.outcome == "REFUSED"


def test_aim_hover_aims_and_never_presses():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    game = SimpleNamespace(pointer_client=world.read_pointer,
                           press=lambda: pytest.fail("a hover must never press"))
    aimer = make_aimer(world)
    result = aimer.aim_hover(game, RECT, capture=world.capture, move=world.move)
    assert result.outcome == "aimed" and result.tip == (335, 111)
    assert aimer.last is result
    assert world.events[-1] == ("capture",)      # the last thing is a measurement: the pointer stays put


def test_aim_hover_reports_a_lost_cursor_and_a_refusal():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    game = SimpleNamespace(pointer_client=world.read_pointer)
    lost = make_aimer(world, visible=False).aim_hover(game, RECT, capture=world.capture, move=world.move)
    assert lost.outcome == "CURSOR_NOT_FOUND"
    refused = make_aimer(world).aim_hover(game, RECT, capture=lambda: None, move=world.move)
    assert refused.outcome == "REFUSED"


def test_tip_inside_now_is_true_only_for_a_found_tip_inside_the_rect():
    world = World([(12, -5)], reroll=False, start=(323, 116))      # tip (335, 111): RECT's centre
    game = SimpleNamespace(pointer_client=world.read_pointer)
    assert make_aimer(world).tip_inside_now(game, RECT, capture=world.capture) is True
    assert make_aimer(world, visible=False).tip_inside_now(game, RECT, capture=world.capture) is False
    assert make_aimer(world).tip_inside_now(game, RECT, capture=lambda: None) is False
    world.pointer = (200, 200)                                     # tip (212, 195): outside RECT
    assert make_aimer(world).tip_inside_now(game, RECT, capture=world.capture) is False


class _TextAwareFinder(WorldFinder):
    def __init__(self, world):
        super().__init__(world)
        self.text_field_flags = []

    def find(self, frame, roi, text_field=False):
        self.text_field_flags.append(text_field)
        return super().find(frame, roi)


def test_aim_press_for_a_text_field_looks_for_the_ibeam_and_takes_a_loose_x():
    world = World([(-5, 0)], reroll=False, start=(335, 111))          # 5 px left of the centre
    finder = _TextAwareFinder(world)
    aimer = Aimer(finder, FakeClock())
    game = SimpleNamespace(pointer_client=world.read_pointer)
    result = aimer.aim_press(game, RECT, capture=world.capture, move=world.move,
                             press=lambda: True, text_field=True)
    assert result.outcome == "pressed" and result.errors == ((5, 0),) and world.moves() == []
    assert set(finder.text_field_flags) == {True}
    plain = _TextAwareFinder(world)
    Aimer(plain, FakeClock()).aim_press(game, RECT, capture=world.capture, move=world.move,
                                        press=lambda: True)
    assert set(plain.text_field_flags) == {False}


def test_press_in_place_presses_when_the_pointer_has_not_moved():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    pressed = []
    game = SimpleNamespace(pointer_client=world.read_pointer, press=lambda: pressed.append(world.pointer))
    aimer = make_aimer(world)
    result = aimer.aim_press(game, RECT, capture=world.capture, move=world.move,
                             press=lambda: aimer.press_in_place(game))
    assert result.outcome == "pressed" and pressed == [world.pointer]


def test_press_in_place_refuses_when_the_pointer_moved_after_the_last_measurement():
    # Someone nudged the mouse (or the game warped it) between the final measurement and the press:
    # the measured tip no longer says where the click would land, so nothing may be pressed.
    world = World([(12, -5)], reroll=False, start=(335, 111))
    pressed = []
    game = SimpleNamespace(pointer_client=world.read_pointer, press=lambda: pressed.append(world.pointer))
    aimer = make_aimer(world)

    def press_after_a_nudge() -> bool:
        world.pointer = (world.pointer[0] + 60, world.pointer[1])
        return aimer.press_in_place(game)

    result = aimer.aim_press(game, RECT, capture=world.capture, move=world.move, press=press_after_a_nudge)
    assert pressed == []
    assert result.outcome == "NOT_CONVERGED"            # an aim failure to retry, not a guard refusal


def test_aim_press_right_uses_right_press_in_place():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    pressed = []
    game = SimpleNamespace(pointer_client=world.read_pointer,
                           press=lambda: pressed.append("left"),
                           right_press=lambda: pressed.append("right"))
    aimer = make_aimer(world)
    result = aimer.aim_press(game, RECT, capture=world.capture, move=world.move,
                             press=lambda: aimer.press_in_place(game), button="right")
    assert result.outcome == "pressed"
    assert pressed == ["right"]


def test_log_without_a_last_result_or_a_log_does_nothing(tmp_path):
    world = World([(12, -5)], reroll=False, start=(335, 111))
    make_aimer(world).log("x")                                    # no AimLog
    make_aimer(world, log=AimLog(tmp_path)).log("x")              # nothing aimed yet
    assert list(tmp_path.iterdir()) == []


def test_describe_aim_attempts_is_chinese_and_counts_every_try():
    attempts = [("CURSOR_NOT_FOUND", None), ("NOT_CONVERGED", None), ("pressed", False),
                ("pressed", True), ("pressed", None)]
    assert describe_aim_attempts(attempts) == (
        "尝试 5 次：第 1 次找不到游戏光标、第 2 次瞄准未收敛、第 3 次已点击但未命中、"
        "第 4 次命中、第 5 次已点击（无法验证）")
    assert describe_aim_attempts([]) == "尝试 0 次：无"


def test_describe_aim_attempts_covers_hover_attempts():
    assert describe_aim_attempts([("aimed", True), ("aimed", False)]) == (
        "尝试 2 次：第 1 次读到提示框、第 2 次没读到提示框（或光标已离开这一格）")


def test_all_cursor_lost():
    assert not all_cursor_lost([])
    assert all_cursor_lost([("CURSOR_NOT_FOUND", None)] * 3)
    assert not all_cursor_lost([("CURSOR_NOT_FOUND", None), ("NOT_CONVERGED", None)])


# ---- startup self-check -------------------------------------------------------------------------------------
def _check_game(fixture_frame, world: CursorWorld) -> ScriptedGame:
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=fixture_frame(1), summons=fixture_frame(6))
    return game


def test_build_aimer_reports_the_offset(fixture_frame, tmp_path):
    game = _check_game(fixture_frame, CursorWorld(offsets=[(14, -6)]))
    aimer, offset = build_aimer(game, replace(CFG, log_dir=tmp_path), FakeClock())
    assert offset == (14, -6)
    assert game.pointer_client() == park_point()
    assert isinstance(aimer, Aimer)
    assert game.actions == [("move", *park_point())]       # a self-check never presses anything


def test_build_aimer_refuses_when_the_cursor_cannot_be_found(fixture_frame, tmp_path):
    game = _check_game(fixture_frame, CursorWorld(sprite_visible=False))
    with pytest.raises(AimSetupError, match="找不到游戏光标"):
        build_aimer(game, replace(CFG, log_dir=tmp_path), FakeClock())
    assert not any(a[0] == "press" for a in game.actions)


def test_build_aimer_saves_the_frame_it_could_not_find_the_cursor_in(fixture_frame, tmp_path):
    game = _check_game(fixture_frame, CursorWorld(sprite_visible=False))
    with pytest.raises(AimSetupError):
        build_aimer(game, replace(CFG, log_dir=tmp_path), FakeClock())
    assert list((tmp_path / "diag").glob("aim-setup-fail-*.png"))


def test_tip_inside_now_reuses_tooltip_frame_and_rejects_drifted_pointer():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    game = SimpleNamespace(pointer_client=world.read_pointer)
    step_moves = []
    aimer = make_aimer(world)
    res = aimer.aim_hover(game, RECT, capture=world.capture, move=world.move,
                          step_move=lambda x, y: step_moves.append((x, y)) or world.move(x, y))
    assert res.outcome == "aimed" and len(step_moves) == 1
    captured_frame = world.capture()
    before_captures = world.events.count(("capture",))
    # Same frame + unchanged pointer: verifies with 0 extra captures.
    assert aimer.tip_inside_now(game, RECT, capture=world.capture, frame=captured_frame) is True
    assert world.events.count(("capture",)) == before_captures
    # Pointer drifted after aim_hover: immediately rejected even with the old frame.
    world.pointer = (world.pointer[0] + 60, world.pointer[1])
    assert aimer.tip_inside_now(game, RECT, capture=world.capture, frame=captured_frame) is False
