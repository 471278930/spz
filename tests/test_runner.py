import threading
from dataclasses import replace

import pytest

from mhxy_trade.digits import enroll_sample
from mhxy_trade.layout import (cancel_button_rect, checkbox_rect, tab_rect, trade_button_rect)
from mhxy_trade.pricebook import PriceBook
from mhxy_trade.reader import ReadError, TradeReader
from mhxy_trade.runner import TradeRunner
from mhxy_trade.templates import TemplateStore
from tests.fakes import (AUTO_CFG, FakeClock, ScriptedGame, StubLogbook, closed_frame,
                         popup_overlay, trade_frames)
from tests.helpers import center, crop_qty, crop_silver, crop_slot

TAB_CENTERS = {center(tab_rect("items")), center(tab_rect("summons"))}


class _Scenario:
    """One scripted trade: the fake game plus everything a TradeRunner needs."""

    def __init__(self, game, store, book, clock, stop, logbook):
        self.game = game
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
        if reader is None:
            reader = TradeReader(self.game, self.store, self.book, cfg, self.clock)
        return TradeRunner(self.game, reader, self.book, self.store, cfg, self.logbook,
                           self.stop, self.clock)

    def run_until_stopped(self):
        self.runner(mode="auto").run_forever()
        return [outcome for outcome, _ in self.logbook.records]


@pytest.fixture
def one_item_trade(tmp_path, fixture_frame):
    """Factory for a single standard trade: fixture 02 items, blanked fixture 06 summons, one
    精魄灵石 worth 100 with quantity 1, and the silver glyphs ("100") from fixture 03."""
    made = {"n": 0}

    def make(*, after_trade="gone", corrupt_typing=False, checkbox_sticks=True,
             other_confirms=True, vanish_after_type=False, window_ok=True,
             price_table="物品,精魄灵石,图标,,100\n"):
        made["n"] += 1
        root = tmp_path / f"trade{made['n']}"
        store = TemplateStore(root / "store")
        store.add_icon("精魄灵石", crop_slot(fixture_frame(2), 0))
        enroll_sample(store, "qty", "1", crop_qty(fixture_frame(2), "other", 0))
        # Fixture 04's own box has a clean "100"; fixture 03's has the edit-box caret merged into the
        # last glyph, so its segments are not the three digits.
        enroll_sample(store, "silver", "100", crop_silver(fixture_frame(4), "own"))

        items, summons = trade_frames(fixture_frame)
        if not other_confirms:
            items = fixture_frame(1).copy()

        game = ScriptedGame(
            store.glyphs("silver"),
            after_trade=after_trade,
            corrupt_typing=corrupt_typing,
            checkbox_sticks=checkbox_sticks,
            vanish_after_type=vanish_after_type,
            window_ok_flag=window_ok,
            gone_frame=closed_frame(fixture_frame(4)),
            popup_frame=popup_overlay(fixture_frame(4)),
        )
        game.set_view_frames(items=items, summons=summons)

        csv_path = root / "prices.csv"
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        csv_path.write_text("类别,名称,识别方式,变体,单价\n" + price_table, encoding="utf-8")

        return _Scenario(game, store, PriceBook.load(csv_path), FakeClock(),
                         threading.Event(), StubLogbook())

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

    def __init__(self, game, *, lose_window=False):
        self.game = game
        self.lose_window = lose_window

    def read(self):
        if self.lose_window:
            self.game.lose_window()
        raise ReadError("simulated read failure")


def test_observe_mode_only_moves_and_clicks_tabs(one_item_trade):
    s = one_item_trade(); out = s.runner(mode="observe").run_once()
    assert out.kind == "observed" and out.total == 100 and not any(a[0] == "type" for a in s.game.actions)
    assert all(a[0] == "move" or (a[0] == "click" and a[1:] in TAB_CENTERS) for a in s.game.actions)


def test_observe_mode_rejection_never_clicks(one_item_trade):
    # Observe mode is read-only: even a rejected trade must not click 取消.
    s = one_item_trade(price_table="")
    out = s.runner(mode="observe").run_once()
    assert out.kind == "rejected"
    assert all(a[0] == "move" or (a[0] == "click" and a[1:] in TAB_CENTERS) for a in s.game.actions)


def test_fill_mode_types_total_checks_box_never_trades(one_item_trade):
    s = one_item_trade(); out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and ("type", "100") in s.game.actions
    assert ("click", *center(checkbox_rect("own", "items"))) in s.game.actions
    assert ("click", *center(trade_button_rect())) not in s.game.actions


def test_auto_mode_completes(one_item_trade):
    s = one_item_trade(after_trade="gone")
    assert s.runner(mode="auto").run_once().kind == "completed"
    assert s.game.actions[-1] == ("click", *center(trade_button_rect()))


def test_unknown_item_is_cancelled_and_logged(one_item_trade):
    s = one_item_trade(price_table=""); out = s.runner(mode="auto").run_once()      # 价格表里没有精魄灵石
    assert out.kind == "rejected" and "NOT_IN_TABLE" in out.reasons
    assert s.game.actions[-1] == ("click", *center(cancel_button_rect())) and s.logbook.records[-1][0] == out


def test_silver_readback_mismatch_cancels_without_confirming(one_item_trade):
    s = one_item_trade(corrupt_typing=True); out = s.runner(mode="auto").run_once()
    assert out.kind == "rejected" and ("click", *center(checkbox_rect("own", "items"))) not in s.game.actions


def test_checkbox_not_sticking_cancels(one_item_trade):
    s = one_item_trade(checkbox_sticks=False); out = s.runner(mode="auto").run_once()
    assert out.kind == "rejected" and s.game.actions[-1] == ("click", *center(cancel_button_rect()))


def test_other_never_confirms_times_out(one_item_trade):
    s = one_item_trade(other_confirms=False); out = s.runner(mode="auto").run_once()
    assert out.kind == "cancelled" and s.clock.now() >= s.cfg.wait_confirm_s


def test_window_disappears_mid_flow_sends_no_more_input(one_item_trade):
    s = one_item_trade(vanish_after_type=True); out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and s.game.actions[-1][0] == "type"                # 之后没有任何点击


def test_unknown_screen_after_trade_click_stops_without_clicking(one_item_trade):
    s = one_item_trade(after_trade="popup"); out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and s.stop.is_set() and s.game.actions[-1] == ("click", *center(trade_button_rect()))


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
    assert out.kind == "rejected" and "READ_ERROR" in out.reasons
    assert s.game.actions[-1] == ("click", *center(cancel_button_rect()))
    assert s.logbook.records[-1][0] == out


def test_read_error_aborts_when_window_lost(one_item_trade):
    s = one_item_trade()
    out = s.runner(mode="auto", reader=_FailingReader(s.game, lose_window=True)).run_once()
    assert out.kind == "aborted" and "READ_ERROR" in out.reasons
    assert all(a[0] != "click" for a in s.game.actions)


def test_run_forever_handles_two_trades_in_a_row(two_trades):
    outcomes = two_trades.run_until_stopped()
    assert len(outcomes) == 2 and outcomes[0].kind == "completed" and outcomes[1].kind == "completed"
