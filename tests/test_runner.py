import json
import threading
from dataclasses import replace

import numpy as np
import pytest

from mhxy_trade.aiming import AimResult, Aimer, AimLog, SpriteFinder
from mhxy_trade.clicking import within_radius
from mhxy_trade.digits import enroll_sample
from mhxy_trade.layout import (cancel_button_rect, checkbox_rect, neutral_point, neutral_rect,
                               park_point, silver_rect, tab_rect, trade_button_rect)
from mhxy_trade.model import TradeReading
from mhxy_trade.pricebook import PriceBook
from mhxy_trade.reader import (SUMMONS_CLICK_INITIAL_OFFSET, AimCursorLost, ReadError, TradeReader)
from mhxy_trade.runner import TradeRunner
from mhxy_trade.templates import TemplateStore
from mhxy_trade.ui_state import detect_view, trade_window_present
from tests.fakes import (AUTO_CFG, CursorWorld, FakeClock, ScriptedGame, StubLogbook, closed_frame,
                         popup_overlay, trade_frames)
from tests.helpers import center, crop_qty, crop_silver, crop_slot, in_rect

def _shifted(point: tuple[int, int], offset: tuple[int, int]) -> tuple[int, int]:
    return point[0] + offset[0], point[1] + offset[1]


TAB_CENTERS = {center(tab_rect("items")), center(tab_rect("summons"))}
# The 召唤兽 switch's (1, 1) success becomes the shared learned bias, so the following 物品 switch
# tries it first.  Observe mode may therefore click either tab at its centre or at centre+(1, 1).
TAB_CLICK_POINTS = {*TAB_CENTERS,
                    *(_shifted(point, SUMMONS_CLICK_INITIAL_OFFSET) for point in TAB_CENTERS)}

# The own confirm box's first click is deliberately shifted (1, 1) down-right; that success becomes
# the shared learned click bias, so the later 交易 search starts at the button centre + (1, 1).  The
# 交易 call itself passes no initial offset (tabs and the button stay accurate).
LEARNED_BIAS_AFTER_CHECKBOX = (1, 1)


class _Scenario:
    """One scripted trade: the fake game plus everything a TradeRunner needs."""

    def __init__(self, game, store, book, clock, stop, logbook, aimed=False):
        self.game = game
        self.aimed = aimed
        self.store = store
        self.book = book
        self.clock = clock
        self.stop = stop
        self.logbook = logbook
        self.cfg = AUTO_CFG

    def runner(self, mode, reader=None):
        if mode == "auto":
            cfg = self.cfg
        else:
            cfg = replace(self.cfg, mode=mode, max_total=None, max_silver_digits=None)
        aimer = (Aimer(SpriteFinder.from_assets(), self.clock, AimLog(cfg.log_dir))
                 if self.aimed else None)
        if reader is None:
            reader = TradeReader(self.game, self.store, self.book, cfg, self.clock, self.stop,
                                 aimer=aimer)
        return TradeRunner(self.game, reader, self.book, self.store, cfg, self.logbook,
                           self.stop, self.clock, aimer=aimer)

    def run_until_stopped(self):
        self.runner(mode="auto").run_forever()
        return [outcome for outcome, _ in self.logbook.records]


@pytest.fixture
def one_item_trade(tmp_path, fixture_frame):
    """Factory for a single standard trade: fixture 02 items, blanked fixture 06 summons, one
    精魄灵石 worth 100 with quantity 1, and the silver glyphs ("100") from fixture 03."""
    made = {"n": 0}

    def make(*, after_trade="gone", corrupt_typing=False, checkbox_sticks=True,
             other_confirms=True, vanish_after_type=False, popup_after_type=False, window_ok=True,
             lose_window_after_type=False, unreadable_after_type=False,
             trade_button_enable_after_captures=0, trade_button_never_enables=False,
             swallow_trade_clicks=0, swallow_own_confirm_clicks=0,
             own_confirm_hot_offset=None, tab_hot_offset=None,
             require_defocus_for_checkbox=False, cursor_world=None,
             price_table="物品,精魄灵石,图标,,100\n"):
        made["n"] += 1
        root = tmp_path / f"trade{made['n']}"
        store = TemplateStore(root / "store")
        store.add_icon("精魄灵石", crop_slot(fixture_frame(2), 0))
        enroll_sample(crop_qty(fixture_frame(2), "other", 0), store, "qty", "1")
        # Fixture 04's own box has a clean "100"; fixture 03's has the edit-box caret merged into the
        # last glyph, so its segments are not the three digits.
        enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")

        items, summons = trade_frames(fixture_frame)
        if not other_confirms:
            items = fixture_frame(1).copy()

        game = ScriptedGame(
            store.glyphs("silver"),
            after_trade=after_trade,
            corrupt_typing=corrupt_typing,
            checkbox_sticks=checkbox_sticks,
            vanish_after_type=vanish_after_type,
            popup_after_type=popup_after_type,
            window_ok_flag=window_ok,
            lose_window_after_type=lose_window_after_type,
            unreadable_after_type=unreadable_after_type,
            gone_frame=closed_frame(fixture_frame(4)),
            popup_frame=popup_overlay(fixture_frame(4)),
            trade_button_enable_after_captures=trade_button_enable_after_captures,
            trade_button_never_enables=trade_button_never_enables,
            swallow_trade_clicks=swallow_trade_clicks,
            swallow_own_confirm_clicks=swallow_own_confirm_clicks,
            own_confirm_hot_offset=own_confirm_hot_offset,
            tab_hot_offset=tab_hot_offset,
            require_defocus_for_checkbox=require_defocus_for_checkbox,
            cursor_world=cursor_world,
        )
        game.set_view_frames(items=items, summons=summons)

        csv_path = root / "prices.csv"
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        csv_path.write_text("类别,名称,识别方式,变体,单价\n" + price_table, encoding="utf-8")

        return _Scenario(game, store, PriceBook.load(csv_path), FakeClock(),
                         threading.Event(), StubLogbook(), aimed=cursor_world is not None)

    return make


@pytest.fixture
def two_trades(one_item_trade, fixture_frame):
    """Two trades in a row; the second window opens on the summons view."""
    s = one_item_trade(after_trade="gone")
    items, summons = trade_frames(fixture_frame)
    s.game.queue_trade(items, summons, start_view="summons")
    s.logbook = StubLogbook(s.stop, stop_after=2)
    return s


class _FailingReader:
    """A reader that always raises ReadError, optionally taking the game window with it."""

    def __init__(self, game, *, lose_window=False, message="测试原因"):
        self.game = game
        self.lose_window = lose_window
        self.message = message

    def read(self):
        if self.lose_window:
            self.game.lose_window()
        raise ReadError(self.message)


class _VanishingReader:
    """Returns a rejecting reading but closes the trade window while 'reading'."""

    def __init__(self, game):
        self.game = game

    def read(self):
        self.game.close_trade_window()
        return TradeReading(items=(), summons=(), other_silver=0)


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


def _record_trade_click_time(scenario, key="t"):
    """Wrap the fake's click so the clock time of the first 交易 click is recorded in ``key``."""
    marker = {key: None}
    real_click = scenario.game.click

    def click(x, y):
        if marker[key] is None and in_rect(trade_button_rect(), (x, y)):
            marker[key] = scenario.clock.now()
        real_click(x, y)

    scenario.game.click = click
    return marker


class _StopAfterTradeClick:
    """A stop event that trips ``delay`` seconds after the first 交易 click."""

    def __init__(self, clock, marker, delay):
        self.clock = clock
        self.marker = marker
        self.delay = delay

    def is_set(self):
        return self.marker["t"] is not None and self.clock.now() >= self.marker["t"] + self.delay

    def set(self):
        pass


class _ForegroundAfter:
    """Wraps a ScriptedGame: window_ok() turns True only after `ready_after` polls (None: never)."""

    def __init__(self, game, ready_after):
        self._game = game
        self._ready_after = ready_after
        self.polls = 0

    def window_ok(self):
        self.polls += 1
        return self._ready_after is not None and self.polls > self._ready_after

    def __getattr__(self, name):
        return getattr(self._game, name)


def test_observe_mode_only_moves_and_clicks_tabs(one_item_trade):
    s = one_item_trade(); out = s.runner(mode="observe").run_once()
    assert out.kind == "observed" and out.total == 100 and not any(a[0] == "type" for a in s.game.actions)
    assert all(a[0] == "move" or (a[0] == "click" and a[1:] in TAB_CLICK_POINTS)
               for a in s.game.actions)


def test_observe_mode_rejection_never_clicks(one_item_trade):
    # Observe mode is read-only: even a rejected trade must not click 取消.
    s = one_item_trade(price_table="")
    out = s.runner(mode="observe").run_once()
    assert out.kind == "rejected"
    assert all(a[0] == "move" or (a[0] == "click" and a[1:] in TAB_CLICK_POINTS)
               for a in s.game.actions)


def test_fill_mode_types_total_checks_box_never_trades(one_item_trade):
    s = one_item_trade(); out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and ("type", "100") in s.game.actions
    box_cx, box_cy = center(checkbox_rect("own", "items"))
    assert ("click", box_cx + 1, box_cy + 1) in s.game.actions
    assert ("click", *center(trade_button_rect())) not in s.game.actions


def test_auto_mode_completes(one_item_trade):
    s = one_item_trade(after_trade="gone")
    assert s.runner(mode="auto").run_once().kind == "completed"
    assert s.game.actions[-1] == ("click", *_shifted(center(trade_button_rect()),
                                                     LEARNED_BIAS_AFTER_CHECKBOX))


# ---- 交易 button state and click retries ---------------------------------------------------------------------
def test_trade_button_enabled_after_a_delay_is_clicked_once_and_completes(one_item_trade):
    # The button is grey for the first few captures after our confirm (the game lagging), then turns
    # dark red.  The runner must wait for "enabled" and send exactly one 交易 click.
    s = one_item_trade(after_trade="gone", trade_button_enable_after_captures=4)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "completed"
    assert s.game.actions.count(("click", *_shifted(center(trade_button_rect()),
                                                    LEARNED_BIAS_AFTER_CHECKBOX))) == 1


def test_trade_button_never_enabled_cancels_without_clicking(one_item_trade):
    s = one_item_trade(trade_button_never_enables=True)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "cancelled" and out.reasons[0] == "TRADE_BUTTON_DISABLED"
    detail = out.reasons[1]
    assert any("一" <= ch <= "鿿" for ch in detail)          # the operator-facing detail is Chinese
    assert ("click", *center(trade_button_rect())) not in s.game.actions
    assert ("click", *center(cancel_button_rect())) not in s.game.actions


def test_swallowed_trade_click_is_retried_until_the_window_closes(one_item_trade):
    s = one_item_trade(after_trade="gone", swallow_trade_clicks=1)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "completed"
    trade_clicks = [a for a in s.game.actions
                    if a[0] == "click" and in_rect(trade_button_rect(), a[1:])]
    assert len(trade_clicks) == 2 and len(trade_clicks) <= 6
    assert trade_clicks[0] == ("click", *_shifted(center(trade_button_rect()),
                                                  LEARNED_BIAS_AFTER_CHECKBOX))
    assert trade_clicks[1] != trade_clicks[0]  # the retry moved to a spiral offset


def test_trade_click_retries_stop_after_six_attempts(one_item_trade):
    # The window never closes and the button stays enabled: the runner tries six offsets, then waits
    # the full finalize timeout before falling back to the existing cancel path.  It never sends a
    # seventh 交易 click.
    s = one_item_trade(after_trade="same")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "cancelled"
    trade_clicks = [a for a in s.game.actions
                    if a[0] == "click" and in_rect(trade_button_rect(), a[1:])]
    assert len(trade_clicks) == 6
    assert s.game.actions[-1] == ("click", *center(cancel_button_rect()))
    detail = out.reasons[1]
    assert "尝试 6 次，偏移：" in detail
    assert "(+0,+0)SendInput发送" in detail


def test_slow_counterparty_after_the_trade_click_is_not_cancelled(one_item_trade):
    # Our 交易 click lands, the button greys out, and the other side takes 25 s to click theirs.  The
    # runner must give it the full finalize timeout: one click, then completed, never 取消.
    s = one_item_trade(after_trade="disabled")
    s.cfg = replace(s.cfg, step_timeout_s=1, finalize_timeout_s=40, settle_s=0.05)
    marker = _record_trade_click_time(s)
    s.game.close_trade_window_when(
        lambda g: marker["t"] is not None and s.clock.now() - marker["t"] >= 25)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "completed"
    trade_clicks = [a for a in s.game.actions
                    if a[0] == "click" and in_rect(trade_button_rect(), a[1:])]
    assert len(trade_clicks) == 1
    assert ("click", *center(cancel_button_rect())) not in s.game.actions


def test_stop_during_the_final_counterparty_wait_aborts_without_cancelling(one_item_trade):
    s = one_item_trade(after_trade="disabled")
    s.cfg = replace(s.cfg, step_timeout_s=1, finalize_timeout_s=40, settle_s=0.05)
    marker = _record_trade_click_time(s)
    s.stop = _StopAfterTradeClick(s.clock, marker, delay=1.5)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and out.reasons == ("STOPPED",)
    trade_clicks = [a for a in s.game.actions
                    if a[0] == "click" and in_rect(trade_button_rect(), a[1:])]
    assert len(trade_clicks) == 1
    assert ("click", *center(cancel_button_rect())) not in s.game.actions


def test_swallowed_checkbox_click_is_retried_and_succeeds_with_two_clicks(one_item_trade):
    s = one_item_trade(swallow_own_confirm_clicks=1)
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_confirm_checked
    box = checkbox_rect("own", "items")
    clicks = [a for a in s.game.actions if a[0] == "click" and in_rect(box, a[1:])]
    cx, cy = center(box)
    assert len(clicks) == 2
    # The first click carries the production down-right compensation; the retry is the bias (0, 0).
    assert clicks[0] == ("click", cx + 1, cy + 1) and clicks[1] != clicks[0]


def test_checkbox_checked_on_first_poll_is_clicked_exactly_once(one_item_trade):
    s = one_item_trade()
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled"
    cx, cy = center(checkbox_rect("own", "items"))
    assert s.game.actions.count(("click", cx + 1, cy + 1)) == 1


def test_own_confirm_that_only_reacts_at_an_offset_is_found_by_the_spiral(one_item_trade):
    # The effective pointer needs the box clicked 2 px right of centre: the initial down-right
    # compensation misses, the learnt bias (0, 0) misses, then the 2 px spiral's (2, 0) ticks the
    # box (through the alternate input channel); exactly three clicks, no fourth (which would untick).
    s = one_item_trade(own_confirm_hot_offset=(2, 0))
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_confirm_checked
    box = checkbox_rect("own", "items")
    clicks = [a for a in s.game.actions if a[0] == "click" and in_rect(box, a[1:])]
    cx, cy = center(box)
    assert clicks == [("click", cx + 1, cy + 1), ("click", cx, cy), ("click", cx + 2, cy)]


def test_checkbox_mismatch_reports_the_tried_offsets_and_last_cursor_offset(one_item_trade, tmp_path):
    # When the tick never sticks, the Chinese detail must name every method+offset pair tried and the
    # game's last cursor offset (unknown on the fake, which does not expose LiveGame.last_click_offset).
    s = one_item_trade(checkbox_sticks=False)
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "rejected" and out.reasons[0] == "CHECKBOX_NOT_CHECKED"
    detail = out.reasons[1]
    assert "尝试 30 次，偏移：" in detail and "最后光标偏移：" in detail
    assert "未命中" in detail
    assert "(+1,+1)" in detail and "(+0,+0)" in detail and "(+2,+0)" in detail
    assert detail.index("(+1,+1)") < detail.index("(+0,+0)")  # the compensation is tried first
    assert "SendInput" in detail and "SetCursorPos" in detail  # the input methods alternate
    # One 2 px spiral offset per attempt, thirty attempts capped.
    assert detail.count("未命中") == 30


def test_every_trade_click_is_preceded_by_fresh_pointer_travel(one_item_trade):
    s = one_item_trade(after_trade="gone")
    assert s.runner(mode="auto").run_once().kind == "completed"
    actions = s.game.actions
    trade_point = _shifted(center(trade_button_rect()), LEARNED_BIAS_AFTER_CHECKBOX)
    click_at = actions.index(("click", *trade_point))
    assert actions[click_at - 2] == ("move", *park_point())     # park on open ground...
    assert actions[click_at - 1] == ("move", *trade_point)      # ...then onto the button


def test_neutral_defocus_click_is_sent_once_between_typing_and_the_checkbox(one_item_trade):
    s = one_item_trade()
    assert s.runner(mode="fill").run_once().kind == "filled"
    actions = s.game.actions
    neutral = ("click", *neutral_point())
    assert actions.count(neutral) == 1
    type_at = max(i for i, action in enumerate(actions) if action[0] == "type")
    neutral_at = actions.index(neutral)
    box = checkbox_rect("own", "items")
    first_checkbox = next(i for i, action in enumerate(actions)
                          if action[0] == "click" and in_rect(box, action[1:]))
    assert type_at < neutral_at < first_checkbox


def test_a_checkbox_that_only_reacts_after_a_defocus_click_still_fills(one_item_trade):
    # Live model: while the silver edit box keeps keyboard focus, the first click elsewhere is
    # consumed as "leave the box".  The neutral click clears it, so the verified click still ticks.
    s = one_item_trade(require_defocus_for_checkbox=True)
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_confirm_checked


def test_no_neutral_click_in_observe_mode(one_item_trade):
    s = one_item_trade()
    assert s.runner(mode="observe").run_once().kind == "observed"
    assert ("click", *neutral_point()) not in s.game.actions


def test_neutral_click_is_not_part_of_the_trade_button_path(one_item_trade):
    s = one_item_trade(after_trade="gone")
    assert s.runner(mode="auto").run_once().kind == "completed"
    actions = s.game.actions
    neutral = ("click", *neutral_point())
    assert actions.count(neutral) == 1  # one defocus click only, never retried
    trade_at = actions.index(("click", *_shifted(center(trade_button_rect()),
                                                 LEARNED_BIAS_AFTER_CHECKBOX)))
    assert actions.index(neutral) < trade_at
    assert neutral not in actions[trade_at - 2:trade_at]


def test_checkbox_budget_is_at_most_thirty_attempts(one_item_trade):
    s = one_item_trade(checkbox_sticks=False)
    s.runner(mode="auto").run_once()
    box = checkbox_rect("own", "items")
    clicks = [a for a in s.game.actions if a[0] == "click" and in_rect(box, a[1:])]
    assert len(clicks) == 30  # the production budget, never a 31st click


def test_trade_retry_never_clicks_near_the_cancel_button(one_item_trade):
    # A retry after a swallowed 交易 click moves to a spiral offset, which stays far from 取消.
    s = one_item_trade(after_trade="gone", swallow_trade_clicks=1)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "completed"
    trade_clicks = [a for a in s.game.actions
                    if a[0] == "click" and in_rect(trade_button_rect(), a[1:])]
    assert len(trade_clicks) == 2
    cancel_centre = center(cancel_button_rect())
    trade_centre = center(trade_button_rect())
    assert all(not within_radius(a[1:], cancel_centre, 12) for a in trade_clicks)
    assert all(within_radius(a[1:], trade_centre, 12) for a in trade_clicks)



def test_unknown_item_is_cancelled_and_logged(one_item_trade):
    s = one_item_trade(price_table=""); out = s.runner(mode="auto").run_once()      # 价格表里没有精魄灵石
    assert out.kind == "rejected" and "NOT_IN_TABLE" in out.reasons
    assert s.game.actions[-1] == ("click", *center(cancel_button_rect())) and s.logbook.records[-1][0] == out


def test_silver_readback_mismatch_cancels_without_confirming(one_item_trade):
    s = one_item_trade(corrupt_typing=True); out = s.runner(mode="auto").run_once()
    box = checkbox_rect("own", "items")
    assert out.kind == "rejected"
    assert not any(a[0] == "click" and in_rect(box, a[1:]) for a in s.game.actions)


def test_checkbox_not_sticking_cancels(one_item_trade):
    s = one_item_trade(checkbox_sticks=False); out = s.runner(mode="auto").run_once()
    assert out.kind == "rejected" and s.game.actions[-1] == ("click", *center(cancel_button_rect()))


def test_silver_mismatch_reports_per_poll_evidence_and_saves_frame(one_item_trade, tmp_path):
    # The box is permanently unreadable after typing: the rejection must name every poll's result,
    # the expected total and the poll count, and keep the last frame as evidence.
    s = one_item_trade(unreadable_after_type=True)
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "rejected" and out.reasons[0] == "SILVER_MISMATCH"
    box = checkbox_rect("own", "items")
    assert not any(a[0] == "click" and in_rect(box, a[1:]) for a in s.game.actions)
    detail = out.reasons[1]
    assert "读回：" in detail and "期望 100" in detail
    observed = detail.split("读回：", 1)[1].split("，期望", 1)[0].split(", ")
    assert observed and set(observed) == {"unreadable"}
    assert f"共 {len(observed)} 次轮询" in detail
    dumps = list((tmp_path / "logs" / "diag").glob("silver-mismatch-*.png"))
    assert len(dumps) == 1 and str(dumps[0]) in detail


def test_checkbox_mismatch_reports_per_poll_evidence_and_saves_frame(one_item_trade, tmp_path):
    # The tick never sticks: the rejection details each poll's observed state and saves the frame.
    s = one_item_trade(checkbox_sticks=False)
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "rejected" and out.reasons[0] == "CHECKBOX_NOT_CHECKED"
    detail = out.reasons[1]
    assert "勾选状态：" in detail
    observed = detail.split("勾选状态：", 1)[1].split("，共", 1)[0].split(", ")
    assert observed and set(observed) == {"unchecked"}
    assert f"共 {len(observed)} 次轮询" in detail
    dumps = list((tmp_path / "logs" / "diag").glob("checkbox-mismatch-*.png"))
    assert len(dumps) == 1 and str(dumps[0]) in detail


def test_successful_fill_saves_no_diagnostics(one_item_trade, tmp_path):
    s = one_item_trade()
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    assert s.runner(mode="fill").run_once().kind == "filled"
    assert not (tmp_path / "logs" / "diag").exists()


def test_other_never_confirms_times_out(one_item_trade):
    s = one_item_trade(other_confirms=False); out = s.runner(mode="auto").run_once()
    assert out.kind == "cancelled" and s.clock.now() >= s.cfg.wait_confirm_s


def test_window_disappears_mid_flow_sends_no_more_input(one_item_trade):
    s = one_item_trade(vanish_after_type=True); out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and s.game.actions[-1][0] == "type"                # 之后没有任何点击


def test_unknown_screen_after_trade_click_stops_without_clicking(one_item_trade):
    s = one_item_trade(after_trade="popup"); out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and s.stop.is_set()
    assert s.game.actions[-1] == ("click", *_shifted(center(trade_button_rect()),
                                                     LEARNED_BIAS_AFTER_CHECKBOX))


def test_still_trade_window_after_timeout_cancels(one_item_trade):
    s = one_item_trade(after_trade="same"); out = s.runner(mode="auto").run_once()
    assert out.kind == "cancelled" and s.game.actions[-1] == ("click", *center(cancel_button_rect()))


def test_stop_event_prevents_all_input(one_item_trade):
    s = one_item_trade(); s.stop.set()
    assert s.runner(mode="auto").run_once().kind == "aborted" and s.game.actions == []


def test_window_not_ok_prevents_all_input(one_item_trade):
    s = one_item_trade(window_ok=False)
    assert s.runner(mode="auto").run_once().kind == "aborted" and s.game.actions == []


def test_read_error_cancels_when_window_present(one_item_trade):
    s = one_item_trade()
    out = s.runner(mode="auto", reader=_FailingReader(s.game)).run_once()
    assert out.kind == "rejected" and out.reasons == ("READ_ERROR", "测试原因")
    assert s.game.actions[-1] == ("click", *center(cancel_button_rect()))
    assert s.logbook.records[-1][0] == out
    assert s.logbook.records[-1][0].reasons == ("READ_ERROR", "测试原因")


def test_read_error_aborts_when_window_lost(one_item_trade):
    s = one_item_trade()
    out = s.runner(mode="auto", reader=_FailingReader(s.game, lose_window=True)).run_once()
    assert out.kind == "aborted" and out.reasons == ("READ_ERROR", "测试原因")
    assert all(a[0] != "click" for a in s.game.actions)
    assert s.logbook.records[-1][0].reasons == ("READ_ERROR", "测试原因")


def test_read_error_in_observe_mode_reports_detail_without_clicking(one_item_trade):
    s = one_item_trade()
    out = s.runner(mode="observe", reader=_FailingReader(s.game)).run_once()
    assert out.kind == "rejected" and out.reasons == ("READ_ERROR", "测试原因")
    assert all(a[0] != "click" for a in s.game.actions)
    assert s.logbook.records[-1][0].reasons == ("READ_ERROR", "测试原因")


def test_read_error_empty_message_uses_a_chinese_fallback(one_item_trade):
    s = one_item_trade()
    out = s.runner(mode="auto", reader=_FailingReader(s.game, message="")).run_once()
    assert out.kind == "rejected" and out.reasons[0] == "READ_ERROR"
    detail = out.reasons[1]
    assert detail and any("一" <= ch <= "鿿" for ch in detail)
    assert s.logbook.records[-1][0].reasons == out.reasons


def test_run_forever_handles_two_trades_in_a_row(two_trades):
    outcomes = two_trades.run_until_stopped()
    assert len(outcomes) == 2 and outcomes[0].kind == "completed" and outcomes[1].kind == "completed"


def test_decision_frame_is_logged_not_the_closed_window(one_item_trade):
    # Design 6.5: the logged screenshot is the trade window when the decision was made, not the
    # post-close black frame (completed) or the post-typing screen.
    completed = one_item_trade(after_trade="gone")
    assert completed.runner(mode="auto").run_once().kind == "completed"
    done_frame = completed.logbook.frames[-1]
    assert trade_window_present(done_frame)

    filled = one_item_trade()
    assert filled.runner(mode="fill").run_once().kind == "filled"
    fill_frame = filled.logbook.frames[-1]
    assert trade_window_present(fill_frame)

    rejected = one_item_trade(price_table="")
    assert rejected.runner(mode="auto").run_once().kind == "rejected"
    reject_frame = rejected.logbook.frames[-1]
    assert trade_window_present(reject_frame)

    assert np.array_equal(done_frame, fill_frame) and np.array_equal(fill_frame, reject_frame)


def test_reject_does_not_click_when_window_vanishes_after_reading(one_item_trade):
    s = one_item_trade()
    out = s.runner(mode="auto", reader=_VanishingReader(s.game)).run_once()
    assert out.kind == "aborted"
    assert ("click", *center(cancel_button_rect())) not in s.game.actions


def test_unknown_view_sets_stop_and_aborts(one_item_trade, fixture_frame):
    s = one_item_trade()
    popup = popup_overlay(fixture_frame(4))
    s.game.set_view_frames(items=popup, summons=popup)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and s.stop.is_set()
    assert s.game.actions == []


def test_run_forever_stops_on_unknown_view_instead_of_spinning(one_item_trade, fixture_frame):
    s = one_item_trade()
    popup = popup_overlay(fixture_frame(4))
    s.game.set_view_frames(items=popup, summons=popup)
    s.runner(mode="auto").run_forever()
    assert s.stop.is_set()
    assert [outcome.kind for outcome, _ in s.logbook.records] == ["aborted"]


def test_run_forever_idle_path_advances_the_clock(one_item_trade, fixture_frame):
    s = one_item_trade()
    closed = closed_frame(fixture_frame(4))
    s.game.set_view_frames(items=closed, summons=closed)  # no trade window is ever present
    s.stop = _ClockStop(s.clock, after=0.01)
    s.logbook = StubLogbook(s.stop)
    assert s.run_until_stopped() == []
    assert s.clock.now() > 0


# ---- Finding 2: a trade window is ready only in the foreground ------------------------------------------------
def test_wait_for_window_waits_while_not_foreground(one_item_trade):
    # The operator is in the terminal: the trade window is already on screen, but window_ok() is
    # false for the first polls.  _wait_for_window must not return True until the game is in front.
    s = one_item_trade()
    runner = s.runner(mode="auto")
    runner.game = _ForegroundAfter(s.game, ready_after=3)
    assert runner._wait_for_window() is True
    assert runner.game.polls >= 4        # it recounted every not-ready poll before returning
    assert s.clock.now() > 0
    assert s.game.actions == []          # only polls/captures, never an input


def test_wait_for_window_stops_without_foreground(one_item_trade):
    s = one_item_trade()
    s.stop = _ClockStop(s.clock, after=0.2)
    runner = s.runner(mode="auto")
    runner.game = _ForegroundAfter(s.game, ready_after=None)
    assert runner._wait_for_window() is False
    assert s.clock.now() >= 0.2
    assert s.game.actions == []


def test_run_forever_aborts_without_input_when_foreground_never_arrives(one_item_trade):
    s = one_item_trade()
    s.stop = _ClockStop(s.clock, after=0.2)
    runner = s.runner(mode="auto")
    runner.game = _ForegroundAfter(s.game, ready_after=None)
    runner.run_forever()
    assert s.logbook.records == [] and s.game.actions == []


def test_unknown_screen_logs_the_popup_frame_not_the_decision_frame(one_item_trade):
    s = one_item_trade(after_trade="popup")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and s.stop.is_set()
    popup_frame = s.logbook.frames[-1]
    assert trade_window_present(popup_frame)  # the title band is still there...
    with pytest.raises(ValueError):           # ...but the view is undetectable: an unknown screen
        detect_view(popup_frame)

    completed = one_item_trade(after_trade="gone")
    assert completed.runner(mode="auto").run_once().kind == "completed"
    decision_frame = completed.logbook.frames[-1]
    assert trade_window_present(decision_frame)
    assert not np.array_equal(popup_frame, decision_frame)  # alarms keep the popup, not a stale decision frame


def test_popup_before_silver_cancel_aborts_without_clicking(one_item_trade):
    # The silver readback fails and the screen becomes a popup before the timeout cancel: the guarded
    # 取消 must not fire into the unknown screen.
    s = one_item_trade(corrupt_typing=True, popup_after_type=True)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and s.stop.is_set()
    assert ("click", *center(cancel_button_rect())) not in s.game.actions


# ---- Critical 1: one pass per window -------------------------------------------------------------------------
def test_run_forever_fill_makes_one_pass_per_still_open_window(one_item_trade):
    s = one_item_trade()
    s.stop = _ClockStop(s.clock, after=2.0)
    s.runner(mode="fill").run_forever()
    # The window never closes, yet the clock advanced well past one pass: it was not re-processed.
    assert [outcome.kind for outcome, _ in s.logbook.records] == ["filled"]
    assert [a for a in s.game.actions if a[0] == "type"] == [("type", "100")]
    box_cx, box_cy = center(checkbox_rect("own", "items"))
    assert s.game.actions.count(("click", box_cx + 1, box_cy + 1)) == 1
    assert s.game.own_silver_text == "100" and s.game.own_confirm_checked
    assert s.game.trades_presented == 1
    assert s.clock.now() >= 2.0


def test_run_forever_observe_makes_one_pass_per_still_open_window(one_item_trade):
    s = one_item_trade()
    s.stop = _ClockStop(s.clock, after=2.0)
    s.runner(mode="observe").run_forever()
    assert [outcome.kind for outcome, _ in s.logbook.records] == ["observed"]
    # One 召唤兽 view switch = one verified click, at the production (1, 1) compensation.
    assert s.game.actions.count(
        ("click", *_shifted(center(tab_rect("summons")), SUMMONS_CLICK_INITIAL_OFFSET))) == 1
    assert s.game.trades_presented == 1
    assert s.clock.now() >= 2.0


def test_run_forever_handles_a_second_window_after_the_first_closes(one_item_trade, fixture_frame):
    s = one_item_trade()
    items, summons = trade_frames(fixture_frame)
    s.game.queue_trade(items, summons, start_view="summons")
    s.game.close_trade_window_after_idle_captures(8)  # the human closes the first window
    s.logbook = StubLogbook(s.stop, stop_after=2)
    s.runner(mode="fill").run_forever()
    assert [outcome.kind for outcome, _ in s.logbook.records] == ["filled", "filled"]
    assert [a for a in s.game.actions if a[0] == "type"] == [("type", "100"), ("type", "100")]
    assert s.game.trades_presented == 2  # the second pass really was a different window


# ---- redraw glitch: one absent capture must not end the pass -------------------------------------------------
def test_single_absent_capture_does_not_start_a_second_pass(one_item_trade):
    # The window stays open in fill mode; a one-frame black redraw right after the pass must not be
    # read as "gone" (which would let the same window be processed and typed into again).
    s = one_item_trade()
    runner = s.runner(mode="fill")
    assert runner.run_once().kind == "filled"
    glitch = s.game.capture_count + 1
    s.game.make_trade_window_absent_on_captures(glitch)
    runner.stop = _ClockStop(s.clock, after=s.clock.now() + 0.2)
    assert runner._wait_for_window_gone() is False
    assert s.game.capture_count > glitch  # it kept polling past the glitch
    assert [a for a in s.game.actions if a[0] == "type"] == [("type", "100")]
    assert s.game.trades_presented == 1


def test_wait_for_window_gone_returns_true_after_two_absent_captures(one_item_trade):
    s = one_item_trade()
    s.game.make_trade_window_absent_on_captures(1, 2)
    runner = s.runner(mode="fill")
    assert runner._wait_for_window_gone() is True
    assert s.game.capture_count == 2
    assert s.game.actions == []


def test_wait_for_window_gone_honours_stop(one_item_trade):
    s = one_item_trade()
    s.stop = _ClockStop(s.clock, after=s.cfg.settle_s)
    runner = s.runner(mode="fill")
    s.game.make_trade_window_absent_on_captures(1, 2)
    assert runner._wait_for_window_gone() is False
    assert s.game.capture_count == 1  # the confirming capture was refused by stop
    assert s.game.actions == []


def test_window_lost_mid_trade_sets_stop_and_does_not_reprocess(one_item_trade):
    s = one_item_trade(lose_window_after_type=True)
    s.runner(mode="auto").run_forever()
    assert s.stop.is_set()
    assert [outcome.kind for outcome, _ in s.logbook.records] == ["aborted"]
    assert s.logbook.records[0][0].reasons == ("WINDOW_LOST",)
    assert [a for a in s.game.actions if a[0] == "type"] == [("type", "100")]
    assert ("click", *center(cancel_button_rect())) not in s.game.actions
    assert s.game.trades_presented == 1


def test_fake_silver_appends_and_confirm_toggles(one_item_trade):
    # Locks in the two models that make a second pass on one window visible: the edit box appends and
    # the confirm box toggles (so a second pass would type "100100" and untick our 确认).
    s = one_item_trade()
    runner = s.runner(mode="fill")
    assert runner._type("100") and runner._click(checkbox_rect("own", "items"))
    assert s.game.own_silver_text == "100" and s.game.own_confirm_checked
    assert runner._click(checkbox_rect("own", "items"))
    assert not s.game.own_confirm_checked
    assert runner._type("100")
    assert s.game.own_silver_text == "100100"


# ---- Important 2: own side must be untouched ----------------------------------------------------------------
def test_user_typed_silver_aborts_without_input(one_item_trade):
    s = one_item_trade()
    s.game.set_own_silver("10")  # the human typed into our box during the wait
    s.game.actions.clear()
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and out.reasons == ("OWN_SILVER_NOT_BLANK",)
    assert not any(a[0] == "type" for a in s.game.actions)
    assert ("click", *center(cancel_button_rect())) not in s.game.actions


def test_user_ticked_confirm_aborts_without_input(one_item_trade):
    s = one_item_trade()
    s.game.click(*center(checkbox_rect("own", "items")))  # the human ticked 确认 during the wait
    s.game.actions.clear()
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and out.reasons == ("OWN_CONFIRM_CHECKED",)
    assert not any(a[0] == "type" for a in s.game.actions)
    assert ("click", *center(cancel_button_rect())) not in s.game.actions


def test_unknown_own_confirm_aborts_without_input(one_item_trade):
    s = one_item_trade()
    s.game.corrupt_own_confirm()  # e.g. the cursor/tooltip obscures the box
    s.game.actions.clear()
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and out.reasons == ("OWN_CONFIRM_UNKNOWN",)
    assert not any(a[0] == "type" for a in s.game.actions)
    assert ("click", *center(cancel_button_rect())) not in s.game.actions


# ---- Important 3: input guard --------------------------------------------------------------------------------
def test_runner_type_refuses_when_window_vanished(one_item_trade):
    s = one_item_trade()
    runner = s.runner(mode="fill")
    s.game.close_trade_window()
    s.game.actions.clear()
    assert runner._type("100") is False
    assert s.game.actions == [] and runner._guard_reason == "NO_WINDOW"


def test_runner_click_refuses_when_window_vanished(one_item_trade):
    s = one_item_trade()
    runner = s.runner(mode="fill")
    s.game.close_trade_window()
    s.game.actions.clear()
    assert runner._click(silver_rect("own")) is False
    assert s.game.actions == [] and runner._guard_reason == "NO_WINDOW"


# ---- carry-in: park before the first confirm read -----------------------------------------------------------
def test_wait_confirm_parks_before_first_checkbox_read(one_item_trade):
    s = one_item_trade()
    box = checkbox_rect("other", "items")
    s.game.cursor_obstructs = box          # the cursor covers the other side's confirm box...
    s.game.place_mouse(*center(box))       # ...and it starts there
    out = s.runner(mode="auto").run_once()
    # Parking happens before the first checkbox_state read: if it did not, checkbox_state would read
    # "unknown" for the whole wait and the run would be cancelled instead of completed.
    assert out.kind == "completed"
    assert s.game.actions[0] == ("move", *park_point())


# ---- park the pointer before reading back --------------------------------------------------------------------
class _StopAfterType:
    """A stop event that trips once the fake game has recorded a type action."""

    def __init__(self, game):
        self._game = game
        self._set = False

    def is_set(self):
        return self._set or any(a[0] == "type" for a in self._game.actions)

    def set(self):
        self._set = True


def test_silver_readback_parks_after_typing_before_capture(one_item_trade):
    s = one_item_trade()
    assert s.runner(mode="fill").run_once().kind == "filled"
    actions = s.game.actions
    type_at = actions.index(("type", "100"))
    assert actions[type_at + 1] == ("move", *park_point())   # nothing else between type and park
    calls = s.game.calls
    park_at = calls.index(("move", *park_point()), calls.index(("type", "100")))
    first_capture = calls.index(("capture",), park_at + 1)
    # No move/click/type between the park and the successful read-back capture (pointer stays parked).
    assert all(c[0] not in ("move", "click", "type") for c in calls[park_at + 1:first_capture])


def test_checkbox_verification_parks_after_click_before_capture(one_item_trade):
    s = one_item_trade()
    assert s.runner(mode="fill").run_once().kind == "filled"
    actions = s.game.actions
    box_cx, box_cy = center(checkbox_rect("own", "items"))
    first_click = ("click", box_cx + 1, box_cy + 1)  # production down-right compensation
    click_at = actions.index(first_click)
    assert actions[click_at + 1] == ("move", *park_point())  # nothing else between click and park
    calls = s.game.calls
    park_at = calls.index(("move", *park_point()), calls.index(first_click))
    first_capture = calls.index(("capture",), park_at + 1)
    assert all(c[0] not in ("move", "click", "type") for c in calls[park_at + 1:first_capture])


def test_own_side_check_parks_before_its_capture(one_item_trade):
    s = one_item_trade()
    s.game.pointer_segment_in_silver = True
    s.game.place_mouse(*center(silver_rect("own")))  # the operator left the pointer in our box
    runner = s.runner(mode="fill")
    s.game.actions.clear()
    s.game.calls.clear()
    problem, _ = runner._own_side_problem()
    assert problem is None
    assert s.game.actions == [("move", *park_point())]
    park_at = s.game.calls.index(("move", *park_point()))
    assert s.game.calls[park_at + 1] == ("capture",)  # the clean check capture follows the park


def test_pointer_left_in_silver_box_is_readable_only_after_park(one_item_trade):
    # Clicking to type leaves the game's pointer in the box; without the park every poll is
    # unreadable (SILVER_MISMATCH).  Parking first lets fill complete.
    s = one_item_trade()
    s.game.pointer_segment_in_silver = True
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_silver_text == "100"


def test_pointer_on_own_checkbox_is_readable_only_after_park(one_item_trade):
    # The click leaves the pointer on our confirm box, where it makes checkbox_state read unknown.
    s = one_item_trade()
    s.game.cursor_obstructs = checkbox_rect("own", "items")
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_confirm_checked


def test_stop_before_park_sends_no_further_input(one_item_trade):
    s = one_item_trade()
    s.stop = _StopAfterType(s.game)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and out.reasons == ("STOPPED",)
    assert s.game.actions[-1] == ("type", "100")  # the refused park moved nothing


def test_window_loss_before_park_sends_no_further_input(one_item_trade):
    s = one_item_trade(lose_window_after_type=True)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and out.reasons == ("WINDOW_LOST",)
    assert s.game.actions[-1] == ("type", "100")  # the refused park moved nothing



# ---- aimed clicks: single clicks (the own silver box, 取消) and a lost cursor -------------------------------------
# The legacy search cannot reach controls with this offset, so passing proves the tip is what is aimed.
FAR = (-17, -12)
NON_CONVERGING = [(14, -12), (-9, 7), (3, 13), (-14, 2), (8, -8), (5, 15), (-6, -6), (10, 1), (0, 9)]


def test_aimed_cancel_hits_the_cancel_button_with_a_17px_offset(one_item_trade, tmp_path):
    s = one_item_trade(price_table="", cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "rejected" and "NOT_IN_TABLE" in out.reasons
    assert not trade_window_present(s.game.capture())            # the cancel really landed
    assert in_rect(cancel_button_rect(), s.game.press_points[-1])
    assert s.game.stray_clicks == []


def test_a_cancel_that_cannot_be_aimed_aborts_with_aim_failed(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld(offsets=NON_CONVERGING, reroll="every"))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto", reader=_FailingReader(s.game)).run_once()
    assert out.kind == "aborted" and out.reasons == ("AIM_FAILED",)
    assert not s.stop.is_set() and s.game.press_points == []
    assert list((tmp_path / "logs" / "diag").glob("aim-fail-*.png"))


def test_a_cancel_with_no_visible_cursor_aborts_and_stops_the_run(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld(sprite_visible=False))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto", reader=_FailingReader(s.game)).run_once()
    assert out.kind == "aborted" and out.reasons == ("AIM_CURSOR_LOST",)
    assert s.stop.is_set() and s.game.press_points == []


def test_an_aim_cursor_lost_read_error_stops_the_run_without_any_click(one_item_trade):
    s = one_item_trade(cursor_world=CursorWorld())
    message = "找不到游戏光标，瞄准点击无法工作，已停止"

    class _Lost:
        def read(self):
            raise AimCursorLost(message)

    out = s.runner(mode="auto", reader=_Lost()).run_once()
    assert out.kind == "aborted" and out.reasons == ("AIM_CURSOR_LOST", message)
    assert s.stop.is_set()
    assert not any(a[0] in ("click", "press") for a in s.game.actions)


# ---- aimed clicks: defocus and the own confirm box -----------------------------------------------------------------
def test_aimed_confirm_ticks_the_box_with_a_17px_offset(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_confirm_checked
    regions = [silver_rect("own"), neutral_rect(), checkbox_rect("own", "items")]
    assert [in_rect(r, p) for r, p in zip(regions, s.game.press_points[-3:])] == [True, True, True]
    # the silver box and the neutral strip are not hit-tested controls in the fake: both are 'strays'
    assert len(s.game.stray_clicks) == 2
    assert in_rect(silver_rect("own"), s.game.stray_clicks[0]) and in_rect(neutral_rect(), s.game.stray_clicks[1])


def test_a_swallowed_confirm_press_is_retried_until_it_ticks(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR]), swallow_own_confirm_clicks=1)
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_confirm_checked
    box = checkbox_rect("own", "items")
    assert sum(in_rect(box, p) for p in s.game.press_points) == 2


def test_confirm_exhaustion_cancels_and_lists_the_aim_attempts(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR]), swallow_own_confirm_clicks=99)
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="fill").run_once()
    assert out.kind == "rejected" and out.reasons[0] == "CHECKBOX_NOT_CHECKED"
    assert "尝试 4 次" in out.reasons[1] and "已点击但未命中" in out.reasons[1]
    assert in_rect(cancel_button_rect(), s.game.press_points[-1])
    assert list((tmp_path / "logs" / "diag").glob("checkbox-mismatch-*.png"))


def test_confirm_with_a_vanished_cursor_stops_the_run_without_cancelling(one_item_trade, tmp_path):
    # Two tab presses, the silver box and the defocus click use the first four presses; then the
    # sprite is gone (a skin change), so every confirm attempt finds no cursor.
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR], hide_after_presses=4))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="fill").run_once()
    assert out.kind == "aborted" and out.reasons[0] == "AIM_CURSOR_LOST"
    assert "找不到游戏光标" in out.reasons[1] and "尝试 4 次" in out.reasons[1]
    assert s.stop.is_set() and len(s.game.press_points) == 4


class _StubAimer:
    """An aimer whose aim always ends the same way (no pressing, no logging)."""

    def __init__(self, outcome):
        self.outcome = outcome

    def aim_press(self, game, rect, *, capture, move, press, text_field=False):
        return AimResult(self.outcome, rect.center(), None, None, ())

    def log(self, control, hit=None):
        pass


def test_the_defocus_step_is_skipped_when_it_cannot_be_aimed(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld())
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    runner = s.runner(mode="fill")
    runner.aimer = _StubAimer("NOT_CONVERGED")
    assert runner._defocus_after_typing() is True            # best effort: carry on
    assert s.game.press_points == []
    runner.aimer = _StubAimer("REFUSED")
    assert runner._defocus_after_typing() is False           # a guard refusal still fails closed


# ---- aimed clicks: the 交易 button -------------------------------------------------------------------------------
# Presses before the trade button in an auto run: two tab switches, the silver box, the defocus
# strip and the confirm box.
PRESSES_BEFORE_TRADE = 5


def _trade_presses(game):
    return [p for p in game.press_points if in_rect(trade_button_rect(), p)]


def _record_trade_press_time(scenario, key="t"):
    marker = {key: None}
    real_press = scenario.game.press

    def press():
        real_press()
        if marker[key] is None and in_rect(trade_button_rect(), scenario.game.press_points[-1]):
            marker[key] = scenario.clock.now()

    scenario.game.press = press
    return marker


def _break_aiming_after_the_confirm_press(scenario):
    """From the 交易 stage on every move re-rolls the cursor offset, so no aim can converge."""
    world, real_press = scenario.game.cursor_world, scenario.game.press

    def press():
        real_press()
        if len(scenario.game.press_points) == PRESSES_BEFORE_TRADE:
            world.offsets, world.reroll = NON_CONVERGING, "every"

    scenario.game.press = press


def test_aimed_trade_click_completes_with_a_17px_offset(one_item_trade, tmp_path):
    s = one_item_trade(after_trade="gone", cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "completed"
    assert len(_trade_presses(s.game)) == 1
    assert all(in_rect(silver_rect("own"), p) or in_rect(neutral_rect(), p) for p in s.game.stray_clicks)


def test_a_swallowed_trade_press_is_retried_with_a_fresh_aim(one_item_trade, tmp_path):
    s = one_item_trade(after_trade="gone", swallow_trade_clicks=1, cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    assert s.runner(mode="auto").run_once().kind == "completed"
    assert len(_trade_presses(s.game)) == 2


def test_the_aimed_trade_budget_is_four_presses_and_never_nears_cancel(one_item_trade, tmp_path):
    # The window never closes and the button stays enabled: four aimed presses, then the full
    # finalize wait, then the existing cancel path.  Never a fifth press, never near 取消.
    s = one_item_trade(after_trade="same", cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "cancelled" and out.reasons[0] == "FINALIZE_TIMEOUT"
    assert "尝试 4 次" in out.reasons[1]
    presses = _trade_presses(s.game)
    assert len(presses) == 4
    assert not any(in_rect(cancel_button_rect(), p) for p in presses)
    assert in_rect(cancel_button_rect(), s.game.press_points[-1])      # then the (aimed) cancel


def test_aim_failures_never_press_the_trade_button(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    _break_aiming_after_the_confirm_press(s)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and out.reasons == ("AIM_FAILED",)    # the cancel cannot be aimed either
    assert _trade_presses(s.game) == [] and not s.stop.is_set()


def test_a_cursor_that_vanishes_before_the_trade_button_stops_the_run(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR], hide_after_presses=PRESSES_BEFORE_TRADE))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and out.reasons[0] == "AIM_CURSOR_LOST"
    assert "交易按钮" in out.reasons[1] and s.stop.is_set()
    assert _trade_presses(s.game) == [] and len(s.game.press_points) == PRESSES_BEFORE_TRADE


def test_a_slow_counterparty_after_the_aimed_press_is_not_cancelled(one_item_trade, tmp_path):
    s = one_item_trade(after_trade="disabled", cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, step_timeout_s=1, finalize_timeout_s=40, settle_s=0.05,
                    log_dir=tmp_path / "logs")
    marker = _record_trade_press_time(s)
    s.game.close_trade_window_when(
        lambda g: marker["t"] is not None and s.clock.now() - marker["t"] >= 25)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "completed"
    assert len(_trade_presses(s.game)) == 1
    assert not any(in_rect(cancel_button_rect(), p) for p in s.game.press_points)


def test_a_grey_button_is_never_aimed_at(one_item_trade, tmp_path):
    s = one_item_trade(trade_button_never_enables=True, cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="auto").run_once()
    assert out.kind == "cancelled" and out.reasons[0] == "TRADE_BUTTON_DISABLED"
    assert _trade_presses(s.game) == []


# ---- the last gate before a 交易 press: stop, window loss, close, glitches and a nudged mouse --------------------
def _on_nth_capture_with_tip_on_the_trade_button(scenario, nth, action):
    """Run ``action(game)`` just before the nth capture taken while the sprite tip sits on 交易.

    With one offset and one correction move, capture 1 and 2 are the two agreeing final
    measurements of the aim, and capture 3 is the input guard's own capture right before the press.
    """
    game, world = scenario.game, scenario.game.cursor_world
    real, seen, centre = game.capture, [0], trade_button_rect().center()

    def capture():
        if world.tip(game.pointer_client()) == centre:
            seen[0] += 1
            if seen[0] == nth:
                action(game)
        return real()

    game.capture = capture


def _lose_window(game):
    game.window_ok_flag = False


@pytest.mark.parametrize("nth,action_name", [(2, "stop"), (2, "window_lost"), (3, "closed")])
def test_nothing_is_pressed_when_the_run_is_cut_off_at_the_last_gate(one_item_trade, tmp_path, nth, action_name):
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    action = {"stop": lambda g: s.stop.set(), "window_lost": _lose_window,
              "closed": lambda g: g.close_trade_window_when(lambda _: True)}[action_name]
    _on_nth_capture_with_tip_on_the_trade_button(s, nth, action)
    out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted"
    assert _trade_presses(s.game) == []
    assert len(s.game.press_points) == PRESSES_BEFORE_TRADE


def test_a_nudged_mouse_never_presses_the_cancel_button_instead_of_trade(one_item_trade, tmp_path):
    # Between the last measurement and the press the pointer is moved so that the sprite tip would
    # land on 取消.  Pressing there would close the window, which the runner reads as "completed".
    s = one_item_trade(after_trade="gone", cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    cx, cy = cancel_button_rect().center()

    def nudge(game):
        game.move_to(cx - FAR[0], cy - FAR[1])

    _on_nth_capture_with_tip_on_the_trade_button(s, 3, nudge)
    out = s.runner(mode="auto").run_once()
    assert not any(in_rect(cancel_button_rect(), p) for p in s.game.press_points)
    assert out.kind == "completed" and len(_trade_presses(s.game)) == 1     # the next attempt re-aimed


@pytest.mark.parametrize("nth", [1, 2, 3])
def test_one_transient_absent_frame_does_not_stop_an_aimed_trade_press(one_item_trade, tmp_path, nth):
    # A single grab can miss the window while it is still open (tearing / redraw).  The reader
    # already samples again; the aimed guards, which now run on every measurement, must too.
    s = one_item_trade(after_trade="gone", cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    _on_nth_capture_with_tip_on_the_trade_button(
        s, nth, lambda g: g.make_trade_window_absent_on_captures(g.capture_count + 1))
    out = s.runner(mode="auto").run_once()
    assert out.kind == "completed" and len(_trade_presses(s.game)) == 1


# ---- the own silver box: the live game draws an I-beam there instead of its arrow --------------------------------
def test_the_silver_box_is_aimed_through_the_ibeam_the_game_draws_over_it(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR], ibeam_over_text=True))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_silver_text == "100"
    silver_presses = [p for p in s.game.press_points if in_rect(silver_rect("own"), p)]
    assert len(silver_presses) == 1
    rows = [json.loads(line) for line in (tmp_path / "logs").glob("*/aim.jsonl").__next__()
            .read_text(encoding="utf-8").splitlines()]
    assert any(r["control"] == "己方银两框" and r["outcome"] == "pressed" for r in rows)


def test_the_silver_box_still_works_where_the_game_keeps_the_arrow(one_item_trade, tmp_path):
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR], ibeam_over_text=False))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_silver_text == "100"


def test_other_controls_do_not_take_an_ibeam_for_the_cursor(one_item_trade, tmp_path):
    # An I-beam is only the cursor at a text field: with the arrow gone and an I-beam drawn over the
    # confirm box instead, the confirm box aim must find no cursor (and so stop), never press.
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR]))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    world = s.game.cursor_world
    world.ibeam_over_text = True
    real = s.game._maybe_paint_sprite
    box = checkbox_rect("own", "items")

    def paint(frame):
        tip = world.tip(s.game.pointer_client())
        if box.x - 40 <= tip[0] <= box.x + box.w + 40 and box.y - 40 <= tip[1] <= box.y + box.h + 40:
            from tests.helpers import paint_ibeam
            paint_ibeam(frame, tip)
        else:
            real(frame)

    s.game._maybe_paint_sprite = paint
    out = s.runner(mode="fill").run_once()
    assert out.kind == "aborted" and out.reasons[0] == "AIM_CURSOR_LOST"
    assert not any(in_rect(box, p) for p in s.game.press_points)


# ---- the cursor lingers on the confirm box right after the park (seen live) -------------------------------------
def test_a_lingering_cursor_does_not_turn_a_good_confirm_press_into_a_miss(one_item_trade, tmp_path):
    # The press ticked the box, but the first frame after the park still shows the game's cursor on it
    # (checkbox "unknown").  The verification must look again instead of calling the press a miss.
    s = one_item_trade(cursor_world=CursorWorld(offsets=[FAR], park_lag_captures=1))
    s.cfg = replace(s.cfg, log_dir=tmp_path / "logs")
    out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and s.game.own_confirm_checked
    rows = [json.loads(line) for line in next((tmp_path / "logs").glob("*/aim.jsonl")).read_text(
        encoding="utf-8").splitlines()]
    confirm = [r for r in rows if r["control"] == "己方确认框"]
    assert [r["hit"] for r in confirm] == [True]
    assert sum(in_rect(checkbox_rect("own", "items"), p) for p in s.game.press_points) == 1


# ---- telling the operator what the run is waiting for -------------------------------------------------------------
def _runner_with_status(scenario, mode, messages):
    runner = scenario.runner(mode=mode)
    runner.status = messages.append
    return runner


def test_the_runner_says_it_is_waiting_for_the_other_side_and_then_that_it_confirmed(one_item_trade):
    s = one_item_trade()
    messages = []
    out = _runner_with_status(s, "observe", messages).run_once()
    assert out.kind == "observed"
    assert messages[0].startswith("发现交易窗口，等待对方勾选确认")
    assert f"{s.cfg.wait_confirm_s:g}" in messages[0]
    assert messages[1].startswith("对方已确认")


def test_the_runner_reports_nothing_when_no_status_hook_is_set(one_item_trade):
    s = one_item_trade()
    assert s.runner(mode="observe").run_once().kind == "observed"      # status defaults to None


def test_a_confirm_timeout_is_announced_as_a_wait_not_as_a_hang(one_item_trade):
    s = one_item_trade(other_confirms=False)
    s.cfg = replace(s.cfg, wait_confirm_s=2)
    messages = []
    out = _runner_with_status(s, "observe", messages).run_once()
    assert out.kind == "cancelled" and out.reasons == ("CONFIRM_TIMEOUT",)
    assert messages == [f"发现交易窗口，等待对方勾选确认（最多 2 秒）……"]
