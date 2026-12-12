import json
import threading
from dataclasses import replace

import numpy as np
import pytest

from mhxy_trade.aiming import AIM_CLICK_ATTEMPTS, AimLog, Aimer, SpriteFinder
from mhxy_trade.clicking import VERIFY_POLLS
from mhxy_trade.digits import NumberRead, enroll_sample, read_number
from mhxy_trade.imaging import load_png, paste
from mhxy_trade.layout import slot_rect, tab_rect
from mhxy_trade.pricebook import PriceBook
from mhxy_trade.reader import AimCursorLost, ReadError, TradeReader, is_plausible_frame
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import find_tooltip, text_mask, variant_signature
from mhxy_trade.ui_state import title_band_diff_count
from tests.fakes import (CFG, CursorWorld, DirectAimer, FakeClock, ScriptedGame, closed_frame,
                         three_item_base, tooltip_over)
from tests.helpers import center, crop_qty, crop_row, crop_silver, crop_slot, in_rect


# A read that opens on the items view starts with three captures (read start, park guard, items frame);
# the first 召唤兽 attempt skips the opening park (already parked) and takes three guard/aim captures
# (move, aim, post-press park), so its first verification poll is the 7th capture.  Subsequent retry
# attempts add an opening park guard (4 guard/aim captures plus VERIFY_POLLS).
FIRST_VERIFICATION = 7
CAPTURES_PER_ATTEMPT = 4 + VERIFY_POLLS


def make_reader(game, enrolled, cfg=CFG, clock=None, stop=None, aimer=None) -> TradeReader:
    """A reader for flow tests: the pointer is the click point and nothing is drawn (``DirectAimer``)."""
    return TradeReader(game, *enrolled, cfg, clock or FakeClock(), stop,
                       aimer=aimer or DirectAimer())


class _ClockStop:
    """A stop event that trips once the fake clock reaches a deadline."""

    def __init__(self, clock, after):
        self.clock = clock
        self.after = after
        self._set = False

    def is_set(self):
        return self._set or self.clock.now() >= self.after

    def set(self):
        self._set = True


@pytest.fixture
def enrolled(tmp_path, fixture_frame):
    """A store enrolled from the reference screenshots, plus the matching price table.

    The store lives in a sub-directory so a test can build its own (empty) TemplateStore at tmp_path.
    """
    store = TemplateStore(tmp_path / "enrolled")
    # Icons: cut from slots that are NOT hovered in their source screenshot (the hovered slot's pixels are
    # changed by the highlight and the mouse pointer). Fixture 07 hovers slot 0, 08 slot 1, 09 slot 2.
    store.add_icon("魔兽要诀", crop_slot(fixture_frame(8), 0))
    store.add_icon("九眼天珠", crop_slot(fixture_frame(9), 1))
    store.add_icon("精魄灵石", crop_slot(fixture_frame(8), 2))
    f7 = fixture_frame(7)
    store.add_variant("魔兽要诀", "神佑复生",
                      variant_signature(text_mask(f7, find_tooltip(f7, 0))))
    enroll_sample(crop_qty(fixture_frame(2), "other", 0), store, "qty", "1")
    enroll_sample(crop_silver(fixture_frame(2), "other"), store, "silver", "0")
    for i, name in enumerate(["大海龟", "树怪", "赌徒"]):
        store.add_summon(name, crop_row(fixture_frame(6), i))

    csv_path = tmp_path / "prices.csv"
    csv_path.write_text(
        "类别,名称,识别方式,变体,单价\n"
        "物品,魔兽要诀,悬停,神佑复生,2000\n"
        "物品,材料甲,图标,,1000\n",
        encoding="utf-8",
    )
    return store, PriceBook.load(csv_path)


@pytest.fixture
def base3(fixture_frame):
    """Fixture 01 (empty trade window) with three un-hovered other-side item cells, their "1" quantity
    boxes and the other side's ticked box pasted in. Only 魔兽要诀 is listed as 悬停."""
    return three_item_base(fixture_frame)


def test_three_items_only_hovers_the_hover_item(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6),
                         hover={0: fixture_frame(7)})
    r = make_reader(game, enrolled).read()
    assert [s.name for s in r.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert r.items[0].variant == "神佑复生" and r.items[1].variant is None
    assert [s.qty for s in r.items] == [1, 1, 1] and r.other_silver == 0
    assert "tooltip0" not in r.unknown_crops  # a matched variant needs no tooltip evidence
    moves = [a for a in game.actions if a[0] == "move"]
    assert (("move", *center(slot_rect("other", 0))) in game.actions) and not any(
        a for a in moves if a[1:] == center(slot_rect("other", 1)))
    assert game.press_points == [center(tab_rect("summons")), center(tab_rect("items"))]
    assert game.stray_clicks == []


def test_reads_a_dragged_trade_window(tmp_path, base3):
    # The operator can drag the trade dialog (real machine 2026-12-09: (-27, -8) on changwan).  The
    # reader must locate the window in the frame and read every control where it really is.
    from mhxy_trade.layout import dialog_rect

    store = TemplateStore(tmp_path / "moved")
    for name, slot in (("魔兽要诀", 0), ("九眼天珠", 1), ("精魄灵石", 2)):
        store.add_icon(name, crop_slot(base3, slot))
    enroll_sample(crop_qty(base3, "other", 0), store, "qty", "1")
    csv_path = tmp_path / "moved.csv"
    csv_path.write_text("类别,名称,识别方式,变体,单价\n物品,魔兽要诀,图标,,2000\n", encoding="utf-8")

    r = dialog_rect()
    dx, dy = -27, -8
    moved = base3.copy()
    patch = moved[r.y:r.y + r.h, r.x:r.x + r.w].copy()
    moved[r.y:r.y + r.h, r.x:r.x + r.w] = 0
    moved[r.y + dy:r.y + dy + r.h, r.x + dx:r.x + dx + r.w] = patch
    game = ScriptedGame()
    game.set_view_frames(items=moved)

    reading = make_reader(game, (store, PriceBook.load(csv_path)),
                          cfg=replace(CFG, trade_kind="items")).read()

    assert [s.name for s in reading.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert [s.qty for s in reading.items] == [1, 1, 1]


def test_summons_only_trade(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = make_reader(game, enrolled).read()
    assert all(s.state == "empty" for s in r.items)
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]


def test_starts_in_summons_view(enrolled, fixture_frame):
    game = ScriptedGame()
    game.start_in("summons")
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    make_reader(game, enrolled).read()
    assert game.press_points[0] == center(tab_rect("items"))


def test_trade_kind_items_only_never_touches_the_summons_tab(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    r = make_reader(game, enrolled, cfg=replace(CFG, trade_kind="items")).read()
    assert [s.name for s in r.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert r.summons == ()
    assert game.press_points == []


def test_trade_kind_items_only_switches_from_the_summons_view_to_items(enrolled, fixture_frame):
    game = ScriptedGame()
    game.start_in("summons")
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = make_reader(game, enrolled, cfg=replace(CFG, trade_kind="items")).read()
    assert r.summons == ()
    assert game.press_points == [center(tab_rect("items"))]


def test_trade_kind_summons_only_goes_straight_to_the_summons_view_and_back(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = make_reader(game, enrolled, cfg=replace(CFG, trade_kind="summons")).read()
    assert r.items == ()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert r.other_silver == 0
    assert game.press_points == [center(tab_rect("summons")), center(tab_rect("items"))]


def test_trade_kind_summons_only_already_on_the_summons_view_only_switches_back(enrolled, fixture_frame):
    game = ScriptedGame()
    game.start_in("summons")
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = make_reader(game, enrolled, cfg=replace(CFG, trade_kind="summons")).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert game.press_points == [center(tab_rect("items"))]


def test_swallowed_first_tab_press_is_retried(enrolled, base3, fixture_frame):
    # The game swallowed the first 召唤兽 press (window just activated / mouse moved).  The verified
    # click aims and presses again in its next attempt, which lands.
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    game.swallow_tab_clicks(1)
    r = make_reader(game, enrolled).read()
    assert [s.name for s in r.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert game.press_points == [center(tab_rect("summons"))] * 2 + [center(tab_rect("items"))]


def test_every_tab_press_swallowed_uses_the_whole_attempt_budget(enrolled, fixture_frame):
    # The game swallows every press: exactly AIM_CLICK_ATTEMPTS aimed presses are sent, and the
    # failure names the attempt count and that every one of them missed.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.swallow_tab_clicks(20)
    with pytest.raises(ReadError) as excinfo:
        make_reader(game, enrolled).read()
    assert game.press_points == [center(tab_rect("summons"))] * AIM_CLICK_ATTEMPTS
    message = str(excinfo.value)
    assert "召唤兽" in message and f"连续 {AIM_CLICK_ATTEMPTS} 次" in message
    assert message.count("已点击但未命中") == AIM_CLICK_ATTEMPTS


class _StopAfterPresses:
    """A stop event that trips once the game has received ``n`` presses."""

    def __init__(self, game, n):
        self.game, self.n = game, n

    def is_set(self):
        return len(self.game.press_points) >= self.n

    def set(self):  # pragma: no cover - the reader only sets it for a lost cursor
        pass


def test_tab_retry_honours_the_stop_hotkey_between_presses(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.swallow_tab_clicks(12)
    # The stop trips right after the first press: the retry's guard must refuse the second one.
    with pytest.raises(ReadError):
        make_reader(game, enrolled, stop=_StopAfterPresses(game, 1)).read()
    assert game.press_points == [center(tab_rect("summons"))]


def test_tab_retry_sends_no_press_after_the_trade_window_closes(enrolled, fixture_frame):
    # The first 物品 press is swallowed and the human closes the trade window before the retry.  The
    # next guard proves it gone, so no further press is sent.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.start_in("summons")
    game.swallow_tab_clicks(2)
    game.close_trade_window_when(lambda g: len(g.press_points) >= 1)
    with pytest.raises(ReadError):
        make_reader(game, enrolled).read()
    assert game.press_points == [center(tab_rect("items"))]


def test_an_unrecognizable_verification_frame_is_polled_again_not_pressed_again(enrolled, fixture_frame):
    # The first verification capture cannot be recognized while the trade window is still present
    # (mid-switch).  That is "not the target yet": the verification looks again before it calls the
    # press a miss, so the 召唤兽 tab is pressed only once.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_view_unknown_on_captures(FIRST_VERIFICATION)
    r = make_reader(game, enrolled).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert game.press_points.count(center(tab_rect("summons"))) == 1


def test_unrecognizable_verification_on_all_attempts_raises(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    # Every verification capture of every attempt: AIM_CLICK_ATTEMPTS attempts of CAPTURES_PER_ATTEMPT
    # captures each, the last VERIFY_POLLS of them being the verification polls.
    game.make_view_unknown_on_captures(*(
        FIRST_VERIFICATION + CAPTURES_PER_ATTEMPT * n + poll
        for n in range(AIM_CLICK_ATTEMPTS) for poll in range(VERIFY_POLLS)))
    with pytest.raises(ReadError) as excinfo:
        make_reader(game, enrolled).read()
    assert game.press_points == [center(tab_rect("summons"))] * AIM_CLICK_ATTEMPTS
    assert f"连续 {AIM_CLICK_ATTEMPTS} 次" in str(excinfo.value)


def test_unrecognizable_verification_with_closed_window_raises_without_another_press(
        enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.close_trade_window_when(lambda g: g.capture_count >= FIRST_VERIFICATION)  # the verification finds it gone
    with pytest.raises(ReadError) as excinfo:
        make_reader(game, enrolled).read()
    assert game.press_points == [center(tab_rect("summons"))]
    assert "交易窗口已关闭" in str(excinfo.value)


def test_tooltip_that_never_disappears_aborts(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.ignore_move_away = True
    game.set_view_frames(items=base3, summons=fixture_frame(6),
                         hover={0: fixture_frame(7)})
    with pytest.raises(ReadError):
        make_reader(game, enrolled).read()


def test_cursor_over_slot_marks_unknown_not_wrong(enrolled, fixture_frame):
    # Fixture 07 has the cursor and hover highlight on the first other-side slot.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(7), summons=fixture_frame(6))
    r = make_reader(game, enrolled).read()
    assert r.items[0].state == "unknown" and "item0" in r.unknown_crops


def test_unreadable_quantity_makes_slot_unknown(tmp_path, enrolled, fixture_frame):
    _, book = enrolled
    store = TemplateStore(tmp_path)  # icon only: no digit templates at all
    store.add_icon("精魄灵石", crop_slot(fixture_frame(2), 0))
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(2), summons=fixture_frame(6))
    r = make_reader(game, (store, book)).read()
    assert r.items[0].state == "unknown" and r.items[0].qty is None  # never 1


def test_tooltip_that_never_appears_marks_slot_unknown(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={})
    clock = FakeClock()
    r = make_reader(game, enrolled, clock=clock).read()
    assert r.items[0].state == "unknown" and clock.now() >= CFG.step_timeout_s


def test_window_lost_aborts(enrolled, fixture_frame):
    game = ScriptedGame()
    game.window_lost_after(2)
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    with pytest.raises(ReadError):
        make_reader(game, enrolled).read()


def test_scripted_game_renders_typed_silver(tmp_path, fixture_frame):
    # Locks in the fake's type_digits behaviour that Task 10 will rely on.
    store = TemplateStore(tmp_path)
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    game = ScriptedGame(silver_glyphs=store.glyphs("silver"))
    game.set_view_frames(items=fixture_frame(1), summons=fixture_frame(6))
    game.type_digits("100")
    assert read_number(crop_silver(game.capture(), "own"), "silver", store) == NumberRead("number", 100)
    assert game.actions[-1] == ("type", "100")
    # ...and a second input appends, modelling the real edit box (the dangerous behaviour).
    game.type_digits("100")
    assert game.own_silver_text == "100100"
    assert read_number(crop_silver(game.capture(), "own"), "silver", store) == NumberRead("number", 100100)


def test_unmatched_tooltip_saves_item_and_tooltip_crops(enrolled, base3, fixture_frame):
    # Design 6.2: an unknown hover variant must leave both the slot icon and the tooltip screenshot
    # for later enrolment.  Fixture 07's tooltip belongs to slot 0 but its text is altered so it
    # matches no enrolled 魔兽要诀 variant.
    hovered = fixture_frame(7).copy()
    tooltip_rect = find_tooltip(hovered, 0)
    assert tooltip_rect is not None
    ys, xs = np.nonzero(text_mask(hovered, tooltip_rect))
    hovered[tooltip_rect.y + ys[-1], tooltip_rect.x + xs[-1]] = 0  # change the signature (last band: the title is not compared)
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: hovered})
    r = make_reader(game, enrolled).read()
    assert r.items[0].state == "unknown" and r.items[0].qty is None
    assert "item0" in r.unknown_crops and "tooltip0" in r.unknown_crops
    assert np.array_equal(r.unknown_crops["tooltip0"], tooltip_rect.crop(hovered))


def test_window_closing_before_the_summons_tab_is_pressed_sends_no_press(enrolled, fixture_frame):
    # The trade window disappears between the items read and the 召唤兽 tab press.  The guard's fresh
    # capture (the fourth capture: read start, park guard, items frame, the attempt's park guard)
    # must see it.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(1), summons=fixture_frame(6))
    game.close_trade_window_when(lambda g: g.capture_count >= 4)
    with pytest.raises(ReadError):
        make_reader(game, enrolled).read()
    assert game.press_points == []


@pytest.mark.parametrize("absent_count", [1, 2, 3])
def test_guard_ignores_up_to_three_transient_missing_windows(
        absent_count, enrolled, fixture_frame):
    # The park-move guard's frame (capture 2) and the next (absent_count - 1) samples miss the window
    # mid-redraw; a later sample shows it again, so the move is sent and the read continues.  The
    # guard consumes exactly `absent_count` confirming captures before the move.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(*range(2, 2 + absent_count))
    r = make_reader(game, enrolled).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert [a for a in game.actions if a[0] == "move"]
    first_move = next(i for i, call in enumerate(game.calls) if call[0] == "move")
    captures_before_move = sum(1 for call in game.calls[:first_move] if call[0] == "capture")
    assert captures_before_move == 2 + absent_count  # read start, guard frame, absent samples


def test_guard_raises_after_four_absent_samples(tmp_path, enrolled, fixture_frame):
    # The guard frame (2) and all four samples (3-6) miss the window: it truly is gone, so no input.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(2, 3, 4, 5, 6)
    with pytest.raises(ReadError) as excinfo:
        make_reader(game, enrolled, replace(CFG, log_dir=tmp_path)).read()
    assert "交易窗口已关闭" in str(excinfo.value)
    assert game.actions == []
    assert game.capture_count == 6  # read start + guard frame + 4 confirming samples


def test_guard_stop_during_the_rechecks_sends_no_input(enrolled, fixture_frame):
    # The stop hotkey trips while the guard waits before its first recheck: no sample capture, no move.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(2)
    clock = FakeClock()
    stop = _ClockStop(clock, after=CFG.settle_s)
    with pytest.raises(ReadError):
        make_reader(game, enrolled, clock=clock, stop=stop).read()
    assert game.actions == []
    assert game.capture_count == 2


def test_switch_view_ignores_one_transient_missing_window(enrolled, fixture_frame):
    # The first post-press verification capture misses the window mid-redraw; the sample shows the
    # summons view, so the switch is accepted without another attempt.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(FIRST_VERIFICATION)
    r = make_reader(game, enrolled).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert game.press_points.count(center(tab_rect("summons"))) == 1


def test_switch_view_raises_after_four_absent_samples(tmp_path, enrolled, fixture_frame):
    # The verification capture and its four samples all lack the window: the existing ReadError is
    # raised and no further press is sent.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(*range(FIRST_VERIFICATION, FIRST_VERIFICATION + 5))
    with pytest.raises(ReadError) as excinfo:
        make_reader(game, enrolled, replace(CFG, log_dir=tmp_path)).read()
    assert "交易窗口已关闭" in str(excinfo.value)
    assert game.press_points == [center(tab_rect("summons"))]


def test_confirm_trade_window_samples_four_times_plus_the_callers_capture(
        tmp_path, enrolled, fixture_frame):
    # A caller's absent capture plus exactly four fresh samples, all absent: the message mentions the
    # four samples and only the first/last samples are dumped.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(1, 2, 3, 4, 5)
    reader = make_reader(game, enrolled, replace(CFG, log_dir=tmp_path))
    caller_frame = game.capture()  # the caller's capture (capture 1)
    with pytest.raises(ReadError) as excinfo:
        reader._confirm_trade_window(caller_frame)
    assert game.capture_count == 5  # 4 samples + the caller's capture
    message = str(excinfo.value)
    assert "4 次采样" in message
    diag = tmp_path / "diag"
    assert next(diag.glob("absent-*-1.png"))
    assert next(diag.glob("absent-*-4.png"))
    assert not list(diag.glob("absent-*-2.png"))


def test_absent_window_dumps_first_and_last_samples_and_reports_evidence(
        tmp_path, enrolled, fixture_frame):
    # The guard frame (2) and all four samples (3-6) lack the window.  The raised message must carry
    # the four title-band diff counts, all window_ok values, the render-frame diagnostic and the two
    # saved capture paths (first and last sample).
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(2, 3, 4, 5, 6)
    cfg = replace(CFG, log_dir=tmp_path)
    with pytest.raises(ReadError) as excinfo:
        make_reader(game, enrolled, cfg).read()
    message = str(excinfo.value)
    expected_diff = title_band_diff_count(closed_frame(fixture_frame(5)))
    assert f"标题栏差异 {expected_diff}/{expected_diff}/{expected_diff}/{expected_diff} 像素" in message
    assert "4 次采样" in message
    assert "window_ok True/True/True/True" in message
    assert "渲染帧 是/是" in message  # a solid black title band is not a rendered window

    diag = tmp_path / "diag"
    first = next(diag.glob("absent-*-1.png"))
    last = next(diag.glob("absent-*-4.png"))
    assert str(first) in message and str(last) in message
    absent = closed_frame(fixture_frame(5))
    assert np.array_equal(load_png(first), absent)
    assert np.array_equal(load_png(last), absent)
    assert game.capture_count == 6  # read start + guard frame + 4 samples; no diagnostic capture
    assert game.actions == []


def test_is_plausible_frame_flags_a_solid_black_redraw(fixture_frame):
    # Diagnostic only: a normal rendered window is plausible, the game's black redraw is not.
    assert not is_plausible_frame(fixture_frame(5))
    assert is_plausible_frame(closed_frame(fixture_frame(5)))


def test_transient_absent_window_writes_no_diagnostic(tmp_path, enrolled, fixture_frame):
    # Only the guard's first capture (2) misses the window; its recheck (3) shows it again, so the
    # read continues and no diagnostic image is written.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(2)
    cfg = replace(CFG, log_dir=tmp_path)
    r = make_reader(game, enrolled, cfg).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert not (tmp_path / "diag").exists()


def test_stop_hotkey_aborts_reader_during_tooltip_poll(enrolled, base3, fixture_frame):
    # The global stop hotkey must stop the reader too, even mid-hover-poll, before any further click.
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={})  # tooltip never appears
    clock = FakeClock()
    stop = _ClockStop(clock, after=0.2)
    with pytest.raises(ReadError):
        make_reader(game, enrolled, clock=clock, stop=stop).read()
    assert game.press_points == []




# ---- the view tabs are pressed with the game's cursor tip ---------------------------------------------------------
# An offset far enough that a press at the OS pointer would miss the tab altogether.
FAR = (14, -20)


def aimed_game(fixture_frame, world: CursorWorld) -> ScriptedGame:
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    return game


def aimed_reader(game, enrolled, tmp_path, *, stop=None, log=None, clock=None) -> TradeReader:
    clock = clock or FakeClock()
    aimer = Aimer(SpriteFinder.from_assets(), clock, log)
    return TradeReader(game, *enrolled, replace(CFG, log_dir=tmp_path), clock, stop, aimer=aimer)


def test_aimed_reader_switches_views_when_the_cursor_is_far_off(enrolled, fixture_frame, tmp_path):
    game = aimed_game(fixture_frame, CursorWorld(offsets=[FAR]))
    r = aimed_reader(game, enrolled, tmp_path).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert game.stray_clicks == []
    summons, items = tab_rect("summons"), tab_rect("items")
    assert [in_rect(summons, p) for p in game.press_points[:1]] == [True]
    assert in_rect(items, game.press_points[-1])


def test_a_swallowed_aimed_press_is_retried_with_a_fresh_aim(enrolled, fixture_frame, tmp_path):
    game = aimed_game(fixture_frame, CursorWorld(offsets=[FAR]))
    game.swallow_tab_clicks(1)
    aimed_reader(game, enrolled, tmp_path).read()
    summons, items = tab_rect("summons"), tab_rect("items")
    assert len(game.press_points) == 3                      # swallowed, retried, then back to 物品
    assert all(in_rect(summons, p) for p in game.press_points[:2])
    assert in_rect(items, game.press_points[2])


def test_a_nudged_mouse_does_not_press_where_the_tip_was_not_measured(enrolled, fixture_frame, tmp_path):
    # The pointer is moved in the gap between the final measurement and the press: the press must be
    # withheld and the aim redone, never sent at the stale position.
    game = aimed_game(fixture_frame, CursorWorld(offsets=[FAR]))
    centre = tab_rect("summons").center()
    real, seen = game.capture, [0]

    def capture():
        if game.cursor_world.tip(game.pointer_client()) == centre:
            seen[0] += 1
            if seen[0] == 3:                              # the guard's own capture before the press
                game.move_to(600 - FAR[0], 300 - FAR[1])
        return real()

    game.capture = capture
    r = aimed_reader(game, enrolled, tmp_path).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert game.stray_clicks == []
    assert all(in_rect(tab_rect("summons"), p) or in_rect(tab_rect("items"), p) for p in game.press_points)


def test_cursor_never_found_raises_aim_cursor_lost_and_sets_stop(enrolled, fixture_frame, tmp_path):
    game = aimed_game(fixture_frame, CursorWorld(sprite_visible=False))
    stop = threading.Event()
    with pytest.raises(AimCursorLost) as excinfo:
        aimed_reader(game, enrolled, tmp_path, stop=stop).read()
    assert "找不到游戏光标" in str(excinfo.value) and "尝试 4 次" in str(excinfo.value)
    assert stop.is_set() and game.press_points == []
    assert list((tmp_path / "diag").glob("aim-fail-*.png"))


# Consecutive offsets differ by more than the aim tolerance everywhere, and by at most 21 px upwards, so the
# wandering sprite never covers the title band (which would read as a closed trade window).
NON_CONVERGING = [(14, -12), (-9, 7), (3, 13), (-14, 2), (8, -8), (5, 15), (-6, -6), (10, 1), (0, 9)]


def test_a_non_converging_aim_raises_a_plain_read_error_and_presses_nothing(enrolled, fixture_frame, tmp_path):
    game = aimed_game(fixture_frame, CursorWorld(offsets=NON_CONVERGING, reroll="every"))
    stop = threading.Event()
    with pytest.raises(ReadError) as excinfo:
        aimed_reader(game, enrolled, tmp_path, stop=stop).read()
    assert not isinstance(excinfo.value, AimCursorLost)
    assert "瞄准未收敛" in str(excinfo.value) and "召唤兽" in str(excinfo.value)
    assert not stop.is_set() and game.press_points == []


class _StopWhenAimed:
    """A stop event that trips the moment the cursor tip sits on the target (just before the press)."""

    def __init__(self, game, target) -> None:
        self.game, self.target = game, target

    def is_set(self) -> bool:
        return self.game.cursor_world.tip(self.game.pointer_client()) == self.target

    def set(self) -> None:  # pragma: no cover - the reader only sets it for a lost cursor
        pass


def test_stop_during_the_aim_sends_no_press(enrolled, fixture_frame, tmp_path):
    game = aimed_game(fixture_frame, CursorWorld(offsets=[FAR]))
    stop = _StopWhenAimed(game, center(tab_rect("summons")))
    with pytest.raises(ReadError):
        aimed_reader(game, enrolled, tmp_path, stop=stop).read()
    assert game.press_points == []


def test_the_aim_log_has_one_line_per_attempt(enrolled, fixture_frame, tmp_path):
    game = aimed_game(fixture_frame, CursorWorld(offsets=[FAR]))
    aimed_reader(game, enrolled, tmp_path, log=AimLog(tmp_path)).read()
    files = list(tmp_path.glob("*/aim.jsonl"))
    assert len(files) == 1
    rows = [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2                                    # 物品 -> 召唤兽 -> 物品: two switches
    assert all(row["hit"] is True and "视图标签" in row["control"] and row["outcome"] == "pressed"
               for row in rows)


# ---- hovering aims the tip into the slot --------------------------------------------------------------------------
SLOT_OFFSET = (40, 10)     # unaimed, a pointer on slot 0's centre puts the tip inside slot 1


def hover_scene(fixture_frame, world, *, two_items=False):
    """base3 plus the tooltips of fixtures 07 (slot 0) and 08 (slot 1); optionally slot 1 also holds 魔兽要诀."""
    idle = three_item_base(fixture_frame)
    if two_items:
        paste(idle, slot_rect("other", 1), slot_rect("other", 0).crop(idle).copy())
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=idle, summons=fixture_frame(6),
                         hover={0: tooltip_over(idle, fixture_frame(7), 0),
                                1: tooltip_over(idle, fixture_frame(8), 1)})
    return game


def test_aimed_hover_reads_the_slot_even_when_the_tip_is_a_slot_away(enrolled, fixture_frame, tmp_path):
    game = hover_scene(fixture_frame, CursorWorld(offsets=[SLOT_OFFSET]))
    r = aimed_reader(game, enrolled, tmp_path).read()
    assert r.items[0].variant == "神佑复生" and game.stray_clicks == []
    assert [in_rect(tab_rect(v), p) for v, p in zip(("summons", "items"), game.press_points)] == [True, True]
    assert len(game.press_points) == 2                  # only the two view tabs: a hover never presses


def test_adjacent_slots_of_the_same_item_each_read_their_own_variant(enrolled, fixture_frame, tmp_path):
    # Review focus 1.  Slot 1's tooltip (fixture 08's text) stands in for a second skill of the same icon.
    store, _book = enrolled
    f8 = fixture_frame(8)
    store.add_variant("魔兽要诀", "技能乙", variant_signature(text_mask(f8, find_tooltip(f8, 1))))
    game = hover_scene(fixture_frame, CursorWorld(offsets=[SLOT_OFFSET]), two_items=True)
    r = aimed_reader(game, enrolled, tmp_path).read()
    assert [s.variant for s in r.items[:2]] == ["神佑复生", "技能乙"]


def test_a_cursor_that_is_never_found_stops_the_run_at_the_hover(enrolled, fixture_frame, tmp_path):
    # Review focus 3.
    game = hover_scene(fixture_frame, CursorWorld(sprite_visible=False))
    stop = threading.Event()
    with pytest.raises(AimCursorLost) as excinfo:
        aimed_reader(game, enrolled, tmp_path, stop=stop).read()
    assert "悬停" in str(excinfo.value) and "魔兽要诀" in str(excinfo.value)
    assert stop.is_set() and game.press_points == []
    assert list((tmp_path / "diag").glob("aim-fail-*.png"))


def test_stop_during_the_hover_aim_sends_nothing_more(enrolled, fixture_frame, tmp_path):
    # Review focus 4.
    game = hover_scene(fixture_frame, CursorWorld(offsets=[SLOT_OFFSET]))
    stop = _StopWhenAimed(game, center(slot_rect("other", 0)))
    with pytest.raises(ReadError):
        aimed_reader(game, enrolled, tmp_path, stop=stop).read()
    assert game.press_points == []


def test_the_hover_attempt_is_in_the_aim_log(enrolled, fixture_frame, tmp_path):
    game = hover_scene(fixture_frame, CursorWorld(offsets=[SLOT_OFFSET]))
    aimed_reader(game, enrolled, tmp_path, log=AimLog(tmp_path)).read()
    rows = [json.loads(line) for line in
            next(tmp_path.glob("*/aim.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert [(r["outcome"], r["hit"]) for r in rows if r["control"] == "悬停：魔兽要诀"] == [("aimed", True)]


# ---- hover variants named by the tooltip text (no enrolled signature needed) ---------------------------------------
class FakeTextReader:
    """Returns the scripted readings for each tooltip it is shown, in order."""

    def __init__(self, *per_tooltip):
        self.per_tooltip, self.seen = list(per_tooltip), []

    def read(self, tooltip):
        self.seen.append(tooltip.shape)
        return self.per_tooltip.pop(0)


def text_book(tmp_path, *rows):
    path = tmp_path / "text-prices.csv"
    path.write_text("类别,名称,识别方式,变体,单价\n" + "".join(f"物品,魔兽要诀,悬停,{v},{p}\n" for v, p in rows),
                    encoding="utf-8")
    return PriceBook.load(path)


def text_reader_for(game, enrolled, tmp_path, text_reader, rows=(("否定信仰", 1), ("神佑复生", 2))):
    store, _ = enrolled
    store._variants.clear()                      # nothing enrolled: only the text can name the variant
    return TradeReader(game, store, text_book(tmp_path, *rows), CFG, FakeClock(), None,
                       aimer=DirectAimer(), text_reader=text_reader)


def test_a_variant_nobody_enrolled_is_named_by_its_tooltip_text(enrolled, base3, fixture_frame, tmp_path):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    ok = "所带技能：否定信仰"
    r = text_reader_for(game, enrolled, tmp_path, FakeTextReader([ok, ok, ok])).read()
    assert r.items[0].state == "known" and r.items[0].variant == "否定信仰"
    assert "tooltip0" not in r.unknown_crops


def test_a_tooltip_the_text_cannot_name_is_unknown_and_kept_as_evidence(enrolled, base3, fixture_frame, tmp_path):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    bad = "所带技能：申佑复生"
    r = text_reader_for(game, enrolled, tmp_path, FakeTextReader([bad, bad, bad])).read()
    assert r.items[0].state == "unknown" and "tooltip0" in r.unknown_crops
    assert "魔兽要诀" in r.items[0].note and "OCR未匹配" in r.items[0].note and bad in r.items[0].note


def test_two_slots_of_the_same_item_are_each_named_by_their_own_text(enrolled, fixture_frame, tmp_path):
    idle = three_item_base(fixture_frame)
    paste(idle, slot_rect("other", 1), slot_rect("other", 0).crop(idle).copy())
    game = ScriptedGame()
    game.set_view_frames(items=idle, summons=fixture_frame(6),
                         hover={0: tooltip_over(idle, fixture_frame(7), 0),
                                1: tooltip_over(idle, fixture_frame(8), 1)})
    a, b = "所带技能：否定信仰", "所带技能：神佑复生"
    r = text_reader_for(game, enrolled, tmp_path, FakeTextReader([a] * 3, [b] * 3)).read()
    assert [s.variant for s in r.items[:2]] == ["否定信仰", "神佑复生"]


def test_without_a_text_reader_an_unenrolled_variant_stays_unknown(enrolled, base3, fixture_frame, tmp_path):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    store, _ = enrolled
    store._variants.clear()
    reader = TradeReader(game, store, text_book(tmp_path, ("否定信仰", 1)), CFG, FakeClock(), None,
                         aimer=DirectAimer())
    assert reader.read().items[0].state == "unknown"


# ---- the recognition method is chosen per item (goods.json) --------------------------------------------------------
def goods_for(tmp_path, match, variant="神佑复生"):
    from mhxy_trade.goods import Good, GoodsStore
    goods = GoodsStore(tmp_path / "goods.json")
    goods.upsert(Good("物品", "魔兽要诀", "悬停", variant, 100, match=match))
    return goods


def glyph_reader_for(game, enrolled, tmp_path, match, text_reader=None):
    store, _ = enrolled
    store._variants.clear()
    goods = goods_for(tmp_path, match)
    return store, goods, TradeReader(game, store, goods.price_book(), CFG, FakeClock(), None,
                                     aimer=DirectAimer(), text_reader=text_reader, goods=goods)


def test_a_glyph_item_is_named_by_the_enrolled_characters(enrolled, base3, fixture_frame, tmp_path):
    from mhxy_trade.glyphtext import enroll_line
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    store, goods, reader = glyph_reader_for(game, enrolled, tmp_path, "glyph")
    f7 = fixture_frame(7)
    enroll_line(find_tooltip(f7, 0).crop(f7).copy(), store, "所带技能：神佑复生")
    assert reader.read().items[0].variant == "神佑复生"


def test_a_glyph_item_with_an_unenrolled_character_is_unknown(enrolled, base3, fixture_frame, tmp_path):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    _store, _goods, reader = glyph_reader_for(game, enrolled, tmp_path, "glyph")
    r = reader.read()
    assert r.items[0].state == "unknown" and "tooltip0" in r.unknown_crops
    assert "魔兽要诀" in r.items[0].note and "逐字未匹配" in r.items[0].note and "?" in r.items[0].note


def test_an_ocr_item_ignores_the_glyph_library_and_a_glyph_item_ignores_ocr(enrolled, base3, fixture_frame, tmp_path):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    ok = "所带技能：神佑复生"
    _s, _g, ocr_item = glyph_reader_for(game, enrolled, tmp_path, "ocr", FakeTextReader([ok] * 3))
    assert ocr_item.read().items[0].variant == "神佑复生"
    game2 = ScriptedGame()
    game2.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    _s, _g, glyph_item = glyph_reader_for(game2, enrolled, tmp_path, "glyph", FakeTextReader([ok] * 3))
    assert glyph_item.read().items[0].state == "unknown"          # OCR would have named it; glyph must not use it


def test_ocr_and_glyph_items_are_not_overridden_by_a_stale_legacy_variant_signature(
        enrolled, base3, fixture_frame, tmp_path):
    """Live 2026-12-06: a wrong legacy signature stored under 否定信仰 overrode OCR for 神佑复生."""
    from mhxy_trade.glyphtext import enroll_line
    from mhxy_trade.goods import Good, GoodsStore
    from mhxy_trade.tooltip import DEFAULT_LINES, text_mask, variant_signature

    store, _ = enrolled
    f7 = fixture_frame(7)
    box = find_tooltip(f7, 0)
    # Poison the legacy pixel signature table: store the 神佑复生 tooltip under 否定信仰.
    store._variants.clear()
    store.add_variant("魔兽要诀", "否定信仰", variant_signature(text_mask(f7, box), DEFAULT_LINES))

    goods_ocr = GoodsStore(tmp_path / "goods_ocr.json")
    goods_ocr.upsert(Good("物品", "魔兽要诀", "悬停", "否定信仰", 10000, match="ocr"))
    goods_ocr.upsert(Good("物品", "魔兽要诀", "悬停", "神佑复生", 20000, match="ocr"))
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: f7})
    r_ocr = TradeReader(game, store, goods_ocr.price_book(), CFG, FakeClock(), None,
                        aimer=DirectAimer(), text_reader=FakeTextReader(["所带技能：神佑复生"] * 3),
                        goods=goods_ocr).read()
    assert r_ocr.items[0].variant == "神佑复生"

    enroll_line(box.crop(f7).copy(), store, "所带技能：神佑复生")
    goods_glyph = GoodsStore(tmp_path / "goods_glyph.json")
    goods_glyph.upsert(Good("物品", "魔兽要诀", "悬停", "否定信仰", 10000, match="glyph"))
    goods_glyph.upsert(Good("物品", "魔兽要诀", "悬停", "神佑复生", 20000, match="glyph"))
    game2 = ScriptedGame()
    game2.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: f7})
    r_glyph = TradeReader(game2, store, goods_glyph.price_book(), CFG, FakeClock(), None,
                          aimer=DirectAimer(), goods=goods_glyph).read()
    assert r_glyph.items[0].variant == "神佑复生"
