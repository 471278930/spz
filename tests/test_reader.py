import json
import threading
from dataclasses import replace

import numpy as np
import pytest

from mhxy_trade.aiming import AimLog, Aimer, SpriteFinder
from mhxy_trade.digits import NumberRead, enroll_sample, read_number
from mhxy_trade.imaging import load_png
from mhxy_trade.layout import slot_rect, tab_rect, warmup_point
from mhxy_trade.pricebook import PriceBook
from mhxy_trade.reader import (SUMMONS_CLICK_INITIAL_OFFSET, AimCursorLost, ReadError,
                               TradeReader, is_plausible_frame)
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import find_tooltip, text_mask, variant_signature
from mhxy_trade.ui_state import title_band_diff_count
from tests.fakes import CFG, CursorWorld, FakeClock, ScriptedGame, closed_frame, three_item_base
from tests.helpers import center, crop_qty, crop_row, crop_silver, crop_slot, in_rect


def _plus(point: tuple[int, int], offset: tuple[int, int]) -> tuple[int, int]:
    return point[0] + offset[0], point[1] + offset[1]


def _summons_first_click() -> tuple:
    return ("click", *_plus(center(tab_rect("summons")), SUMMONS_CLICK_INITIAL_OFFSET))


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
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert r.items[0].variant == "神佑复生" and r.items[1].variant is None
    assert [s.qty for s in r.items] == [1, 1, 1] and r.other_silver == 0
    assert "tooltip0" not in r.unknown_crops  # a matched variant needs no tooltip evidence
    moves = [a for a in game.actions if a[0] == "move"]
    assert (("move", *center(slot_rect("other", 0))) in game.actions) and not any(
        a for a in moves if a[1:] == center(slot_rect("other", 1)))
    assert [a for a in game.actions if a[0] == "click"] == [
        ("click", *_plus(center(tab_rect("summons")), SUMMONS_CLICK_INITIAL_OFFSET)),
        # The summon switch's compensated hit is remembered as the shared bias, so the round trip
        # to "物品" tries that offset first (no initial offset of its own).
        ("click", *_plus(center(tab_rect("items")), SUMMONS_CLICK_INITIAL_OFFSET))]
    assert game.stray_clicks == []


def test_summons_only_trade(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert all(s.state == "empty" for s in r.items)
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]


def test_starts_in_summons_view(enrolled, fixture_frame):
    game = ScriptedGame()
    game.start_in("summons")
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [a for a in game.actions if a[0] == "click"][0] == ("click", *center(tab_rect("items")))


def test_only_the_summons_tab_gets_the_initial_click_compensation(enrolled, fixture_frame):
    # The "召唤兽" tab's first click is compensated (1, 1) down-right.  The "物品" tab passes no
    # initial offset, so when it is the first switch (the window opens on "召唤兽") its first click
    # is exactly the tab centre.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    TradeReader(game, *enrolled, CFG, FakeClock()).read()
    clicks = [a for a in game.actions if a[0] == "click"]
    assert clicks[0] == _summons_first_click()

    from_items = ScriptedGame()
    from_items.start_in("summons")
    from_items.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    TradeReader(from_items, *enrolled, CFG, FakeClock()).read()
    assert [a for a in from_items.actions if a[0] == "click"][0] == (
        "click", *center(tab_rect("items")))


def test_swallowed_first_tab_click_is_retried(enrolled, base3, fixture_frame):
    # The game swallowed the first 召唤兽 click (window just activated / mouse moved).  The verified
    # click retries at the next spiral offset within the same attempt, which succeeds.
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    game.swallow_tab_clicks(1)
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    summons_rect = tab_rect("summons")
    summons_clicks = [a for a in game.actions
                      if a[0] == "click" and in_rect(summons_rect, a[1:])]
    assert len(summons_clicks) == 2  # the (1, 1)-shifted first click was swallowed, the retry landed
    assert summons_clicks == [_summons_first_click(), ("click", *center(summons_rect))]
    # The successful retry was the spiral origin, so the 物品 round trip tries it first.
    assert [a for a in game.actions if a[0] == "click" and in_rect(tab_rect("items"), a[1:])] == [
        ("click", *center(tab_rect("items")))]
    assert ("click", *warmup_point()) not in game.actions


def test_every_tab_click_swallowed_uses_the_twelve_attempt_budget(enrolled, fixture_frame):
    # The game swallows every click: exactly 12 verified attempts are sent on the 2 px spiral, with
    # no extra warm-up click and with SendInput / SetCursorPos alternating.  The failure detail names
    # the attempt count and every method+offset pair tried.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.swallow_tab_clicks(12)
    with pytest.raises(ReadError) as excinfo:
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    summons = _summons_first_click()
    summons_clicks = [a for a in game.actions
                      if a[0] == "click" and in_rect(tab_rect("summons"), a[1:])]
    assert len(summons_clicks) == 12
    assert summons_clicks[0] == summons
    assert ("click", *warmup_point()) not in game.actions
    message = str(excinfo.value)
    assert "召唤兽" in message and "12" in message
    assert "尝试 12 次，偏移：" in message
    assert "SendInput" in message and "SetCursorPos" in message
    assert message.count("未命中") == 12


def test_tab_retry_honours_the_stop_hotkey_between_clicks(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.swallow_tab_clicks(12)
    clock = FakeClock()
    # The first click lands at ~0.32 s (park guard, travel, move guard and the retry settle); the stop
    # trips at 0.40 s, so the retry's guard must refuse the second click before sending it.
    stop = _ClockStop(clock, after=0.40)
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, clock, stop).read()
    assert [a for a in game.actions if a[0] == "click"] == [_summons_first_click()]


def test_tab_retry_sends_no_click_after_the_trade_window_closes(enrolled, fixture_frame):
    # The first 物品 click is swallowed and the human closes the trade window before the retry.  The
    # verification capture proves it gone, so no further click is sent.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.start_in("summons")
    game.swallow_tab_clicks(2)
    game.close_trade_window_when(lambda g: g.capture_count >= 5)  # after the first click, before the retry
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [a for a in game.actions if a[0] == "click"] == [
        ("click", *center(tab_rect("items")))]


def test_unrecognizable_verification_frame_is_retried(enrolled, fixture_frame):
    # The first verification capture cannot be recognized while the trade window is still present
    # (mid-switch).  That is "not the target": the next fine spiral offset clicks again and reads.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_view_unknown_on_captures(8)  # the first attempt's verification
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    summons_rect = tab_rect("summons")
    assert len([a for a in game.actions if a[0] == "click" and in_rect(summons_rect, a[1:])]) == 2
    assert ("click", *warmup_point()) not in game.actions


def test_unrecognizable_verification_on_all_attempts_raises(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    # Every verification capture of all twelve attempts (five captures per attempt: park guard, move
    # guard, click guard, post-click park guard, verification).
    game.make_view_unknown_on_captures(*(8 + 5 * n for n in range(12)))
    with pytest.raises(ReadError) as excinfo:
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    summons_rect = tab_rect("summons")
    assert len([a for a in game.actions if a[0] == "click" and in_rect(summons_rect, a[1:])]) == 12
    assert "尝试 12 次，偏移：" in str(excinfo.value)
    assert ("click", *warmup_point()) not in game.actions


def test_unrecognizable_verification_with_closed_window_raises_without_another_click(
        enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.close_trade_window_when(lambda g: g.capture_count >= 8)  # first verification is gone
    with pytest.raises(ReadError) as excinfo:
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [a for a in game.actions if a[0] == "click"] == [_summons_first_click()]
    assert "交易窗口已关闭" in str(excinfo.value)
    assert ("click", *warmup_point()) not in game.actions


def test_tooltip_that_never_disappears_aborts(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.ignore_move_away = True
    game.set_view_frames(items=base3, summons=fixture_frame(6),
                         hover={0: fixture_frame(7)})
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, FakeClock()).read()


def test_cursor_over_slot_marks_unknown_not_wrong(enrolled, fixture_frame):
    # Fixture 07 has the cursor and hover highlight on the first other-side slot.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(7), summons=fixture_frame(6))
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert r.items[0].state == "unknown" and "item0" in r.unknown_crops


def test_unreadable_quantity_makes_slot_unknown(tmp_path, enrolled, fixture_frame):
    _, book = enrolled
    store = TemplateStore(tmp_path)  # icon only: no digit templates at all
    store.add_icon("精魄灵石", crop_slot(fixture_frame(2), 0))
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(2), summons=fixture_frame(6))
    r = TradeReader(game, store, book, CFG, FakeClock()).read()
    assert r.items[0].state == "unknown" and r.items[0].qty is None  # never 1


def test_tooltip_that_never_appears_marks_slot_unknown(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={})
    clock = FakeClock()
    r = TradeReader(game, *enrolled, CFG, clock).read()
    assert r.items[0].state == "unknown" and clock.now() >= CFG.step_timeout_s


def test_window_lost_aborts(enrolled, fixture_frame):
    game = ScriptedGame()
    game.window_lost_after(2)
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, FakeClock()).read()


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
    hovered[tooltip_rect.y + ys[0], tooltip_rect.x + xs[0]] = 0  # change the signature
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: hovered})
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert r.items[0].state == "unknown" and r.items[0].qty is None
    assert "item0" in r.unknown_crops and "tooltip0" in r.unknown_crops
    assert np.array_equal(r.unknown_crops["tooltip0"], tooltip_rect.crop(hovered))


def test_window_closing_before_summons_click_sends_no_click(enrolled, fixture_frame):
    # The trade window disappears between the items read and the 召唤兽 tab click.  The guard's fresh
    # capture (the fourth capture: read start, park guard, items frame, click guard) must see it.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(1), summons=fixture_frame(6))
    game.close_trade_window_when(lambda g: g.capture_count >= 4)
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [a for a in game.actions if a[0] == "click"] == []


@pytest.mark.parametrize("absent_count", [1, 2, 3])
def test_guard_ignores_up_to_three_transient_missing_windows(
        absent_count, enrolled, fixture_frame):
    # The park-move guard's frame (capture 2) and the next (absent_count - 1) samples miss the window
    # mid-redraw; a later sample shows it again, so the move is sent and the read continues.  The
    # guard consumes exactly `absent_count` confirming captures before the move.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(*range(2, 2 + absent_count))
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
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
        TradeReader(game, *enrolled, replace(CFG, log_dir=tmp_path), FakeClock()).read()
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
        TradeReader(game, *enrolled, CFG, clock, stop).read()
    assert game.actions == []
    assert game.capture_count == 2


def test_switch_view_ignores_one_transient_missing_window(enrolled, fixture_frame):
    # The first post-click verification capture (8) misses the window mid-redraw; the sample (9)
    # shows the summons view, so the switch is accepted without sending another attempt.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(8)
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert [a for a in game.actions if a == _summons_first_click()] == [_summons_first_click()]
    assert ("click", *warmup_point()) not in game.actions


def test_switch_view_raises_after_four_absent_samples(tmp_path, enrolled, fixture_frame):
    # The verification capture (8) and its four samples (9-12) all lack the window: the existing
    # ReadError is raised and no further click is sent.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(8, 9, 10, 11, 12)
    with pytest.raises(ReadError) as excinfo:
        TradeReader(game, *enrolled, replace(CFG, log_dir=tmp_path), FakeClock()).read()
    assert "交易窗口已关闭" in str(excinfo.value)
    assert [a for a in game.actions if a[0] == "click"] == [_summons_first_click()]
    assert ("click", *warmup_point()) not in game.actions


def test_confirm_trade_window_samples_four_times_plus_the_callers_capture(
        tmp_path, enrolled, fixture_frame):
    # A caller's absent capture plus exactly four fresh samples, all absent: the message mentions the
    # four samples and only the first/last samples are dumped.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(1, 2, 3, 4, 5)
    reader = TradeReader(game, *enrolled, replace(CFG, log_dir=tmp_path), FakeClock())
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
        TradeReader(game, *enrolled, cfg, FakeClock()).read()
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
    r = TradeReader(game, *enrolled, cfg, FakeClock()).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert not (tmp_path / "diag").exists()


def test_stop_hotkey_aborts_reader_during_tooltip_poll(enrolled, base3, fixture_frame):
    # The global stop hotkey must stop the reader too, even mid-hover-poll, before any further click.
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={})  # tooltip never appears
    clock = FakeClock()
    stop = _ClockStop(clock, after=0.2)
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, clock, stop).read()
    assert [a for a in game.actions if a[0] == "click"] == []


def test_tab_that_only_reacts_at_an_offset_takes_ten_then_one_verified_clicks(enrolled, fixture_frame):
    # The game's effective pointer is 4 px right of the desktop cursor: the centre click misses and
    # the fine 2 px spiral walks out to (+4, 0), which lands.  The learned offset is then tried first,
    # so the round trip back to 物品 costs just one click.
    game = ScriptedGame(tab_hot_offset=(4, 0))
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    sx, sy = center(tab_rect("summons"))
    summons_clicks = [a for a in game.actions
                      if a[0] == "click" and in_rect(tab_rect("summons"), a[1:])]
    offsets = [SUMMONS_CLICK_INITIAL_OFFSET,
               (0, 0), (2, 0), (0, 2), (-2, 0), (0, -2), (2, 2), (2, -2), (-2, 2), (-2, -2),
               (4, 0)]
    assert summons_clicks == [("click", sx + dx, sy + dy) for dx, dy in offsets]
    ix, iy = center(tab_rect("items"))
    items_clicks = [a for a in game.actions
                    if a[0] == "click" and in_rect(tab_rect("items"), a[1:])]
    assert items_clicks == [("click", ix + 4, iy)]  # learned bias first




# ---- aimed clicks: the view tabs are clicked with the game's cursor tip ---------------------------------------------
# An offset big enough that the legacy search (a 12 px spiral around the OS pointer) cannot reach the tab.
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
    assert [a for a in game.actions if a[0] == "click"] == []
    assert game.stray_clicks == []
    summons, items = tab_rect("summons"), tab_rect("items")
    assert [in_rect(summons, p) for p in game.press_points[:1]] == [True]
    assert in_rect(items, game.press_points[-1])


def test_the_legacy_reader_misses_in_the_same_world(enrolled, fixture_frame, tmp_path):
    game = aimed_game(fixture_frame, CursorWorld(offsets=[FAR]))
    cfg = replace(CFG, log_dir=tmp_path)
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, cfg, FakeClock()).read()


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
