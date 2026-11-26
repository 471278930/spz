import numpy as np
import pytest

from mhxy_trade.digits import NumberRead, enroll_sample, read_number
from mhxy_trade.layout import slot_rect, tab_rect
from mhxy_trade.pricebook import PriceBook
from mhxy_trade.reader import ReadError, TradeReader
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import find_tooltip, text_mask, variant_signature
from tests.fakes import CFG, FakeClock, ScriptedGame, three_item_base
from tests.helpers import center, crop_qty, crop_row, crop_silver, crop_slot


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
        ("click", *center(tab_rect("summons"))), ("click", *center(tab_rect("items")))]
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
    assert game.actions[0] == ("click", *center(tab_rect("items")))


def test_swallowed_first_tab_click_is_retried(enrolled, base3, fixture_frame):
    # The game swallowed the first 召唤兽 click (window just activated / mouse moved).  The reader must
    # verify the view and click again, then read the summons rows from the actual summons frame.
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    game.swallow_tab_clicks(1)
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    summons_clicks = [a for a in game.actions if a == ("click", *center(tab_rect("summons")))]
    assert len(summons_clicks) == 2  # first click swallowed, retry succeeded; exactly two target clicks
    assert [a for a in game.actions if a == ("click", *center(tab_rect("items")))]  # round trip sent


def test_three_swallowed_tab_clicks_raise(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.swallow_tab_clicks(3)
    with pytest.raises(ReadError) as excinfo:
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [a for a in game.actions if a[0] == "click"] == [
        ("click", *center(tab_rect("summons")))] * 3
    assert "召唤兽" in str(excinfo.value)


def test_tab_retry_honours_the_stop_hotkey_between_attempts(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.swallow_tab_clicks(3)
    clock = FakeClock()
    # The park move consumed 0.05 s; the first swallowed click consumes another 0.05 s.  The stop
    # trips at 0.10 s, so the guard must refuse the second attempt before sending it.
    stop = _ClockStop(clock, after=0.10)
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, clock, stop).read()
    assert [a for a in game.actions if a[0] == "click"] == [
        ("click", *center(tab_rect("summons")))]


def test_tab_retry_sends_no_click_after_the_trade_window_closes(enrolled, fixture_frame):
    # The first 物品 click is swallowed and the human closes the trade window before the retry.  The
    # guard's fresh capture (the fourth capture) must see it gone, so no second click is sent.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.start_in("summons")
    game.swallow_tab_clicks(1)
    game.close_trade_window_when(lambda g: g.capture_count >= 4)
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [a for a in game.actions if a[0] == "click"] == [
        ("click", *center(tab_rect("items")))]


def test_unrecognizable_verification_frame_is_retried(enrolled, fixture_frame):
    # The first post-click verification capture cannot be recognized while the trade window is still
    # present (mid-switch).  That is "not the target", not a reason to abort: click again and read.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_view_unknown_on_captures(5)  # capture 5 is the first 召唤兽 verification
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert [a for a in game.actions if a == ("click", *center(tab_rect("summons")))] == [
        ("click", *center(tab_rect("summons")))] * 2


def test_unrecognizable_verification_on_all_attempts_raises(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_view_unknown_on_captures(5, 7, 9)  # every 召唤兽 verification capture
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [a for a in game.actions if a[0] == "click"] == [
        ("click", *center(tab_rect("summons")))] * 3


def test_unrecognizable_verification_with_closed_window_raises_without_another_click(
        enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.close_trade_window_when(lambda g: g.capture_count >= 5)  # first verification is gone
    with pytest.raises(ReadError) as excinfo:
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [a for a in game.actions if a[0] == "click"] == [
        ("click", *center(tab_rect("summons")))]
    assert "交易窗口已关闭" in str(excinfo.value)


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


def test_guard_ignores_one_transient_missing_window(enrolled, fixture_frame):
    # The park-move guard's first capture (capture 2) misses the window mid-redraw; the fresh
    # recheck capture (3) shows it again, so the move is sent and the read continues normally.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(2)
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert [a for a in game.actions if a[0] == "move"]


def test_guard_raises_when_both_captures_lack_the_window(enrolled, fixture_frame):
    # Capture 2 (guard) and its recheck (3) both miss the window: it truly is gone, so no input.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(2, 3)
    with pytest.raises(ReadError) as excinfo:
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert "交易窗口已关闭" in str(excinfo.value)
    assert game.actions == []
    assert game.capture_count == 3


def test_guard_stop_during_the_double_confirm_sends_no_input(enrolled, fixture_frame):
    # The stop hotkey trips while the guard waits for the recheck capture: no second capture, no move.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(2, 3)
    clock = FakeClock()
    stop = _ClockStop(clock, after=CFG.settle_s)
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, clock, stop).read()
    assert game.actions == []
    assert game.capture_count == 2


def test_switch_view_ignores_one_transient_missing_window(enrolled, fixture_frame):
    # The first post-click verification capture (5) misses the window mid-redraw; the recheck (6)
    # shows the summons view, so the switch is accepted without sending another click.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(5)
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert [a for a in game.actions if a == ("click", *center(tab_rect("summons")))] == [
        ("click", *center(tab_rect("summons")))]


def test_switch_view_raises_when_both_captures_lack_the_window(enrolled, fixture_frame):
    # Both the verification capture (5) and its recheck (6) lack the window: the existing ReadError
    # is raised and no further click is sent.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    game.make_trade_window_absent_on_captures(5, 6)
    with pytest.raises(ReadError) as excinfo:
        TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert "交易窗口已关闭" in str(excinfo.value)
    assert [a for a in game.actions if a[0] == "click"] == [
        ("click", *center(tab_rect("summons")))]


def test_stop_hotkey_aborts_reader_during_tooltip_poll(enrolled, base3, fixture_frame):
    # The global stop hotkey must stop the reader too, even mid-hover-poll, before any further click.
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={})  # tooltip never appears
    clock = FakeClock()
    stop = _ClockStop(clock, after=0.2)
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, clock, stop).read()
    assert [a for a in game.actions if a[0] == "click"] == []

