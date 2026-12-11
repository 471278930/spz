"""Regression tests for security & reliability audit fixes (prioritized high to low)."""
from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from mhxy_trade.assets import load_assets
from mhxy_trade.decision import decide
from mhxy_trade.digits import enroll_sample
from mhxy_trade.imaging import paste
from mhxy_trade.layout import checkbox_rect, qty_rect, silver_rect, slot_rect, summon_row_rect, trade_button_rect
from mhxy_trade.pricebook import PriceBook, PriceRow
from mhxy_trade.reader import TradeReader
from mhxy_trade.runner import TradeRunner
from mhxy_trade.templates import TemplateStore
from tests.fakes import AUTO_CFG, DirectAimer, FakeClock, ScriptedGame, StubLogbook, trade_frames


def _make_trade_setup(tmp_path, fixture_frame, *, mode: str = "auto"):
    items, summons = trade_frames(fixture_frame)
    store = TemplateStore(tmp_path)
    store.add_icon("精魄灵石", slot_rect("other", 0).crop(items))
    enroll_sample(qty_rect("other", 0).crop(items), store, "qty", "1")
    f4 = fixture_frame(4)
    enroll_sample(silver_rect("own").crop(f4), store, "silver", "100")
    silver_glyphs = store.glyphs("silver")
    book = PriceBook([PriceRow("物品", "精魄灵石", "图标", "", 100)])
    game = ScriptedGame(silver_glyphs)
    game.set_view_frames(items=items, summons=summons)
    clock = FakeClock()
    stop = threading.Event()
    aimer = DirectAimer()
    cfg = replace(AUTO_CFG, mode=mode)
    reader = TradeReader(game, store, book, cfg, clock, stop, aimer=aimer)
    log = StubLogbook()
    runner = TradeRunner(game, reader, book, store, cfg, log, stop, clock, aimer=aimer)
    return game, runner, store, book, clock, stop, aimer, log


# ---- Step 1: Own-slot checks & pre-commit offer-swap defense -----------------------------------------------
def test_runner_aborts_when_own_item_slot_is_not_empty(tmp_path, fixture_frame):
    game, runner, *_ = _make_trade_setup(tmp_path, fixture_frame, mode="auto")
    items = game._frames["items"].copy()
    # Copy an item icon from other slot 0 into own slot 0.
    paste(items, slot_rect("own", 0), slot_rect("other", 0).crop(items))
    game.set_view_frames(items=items)

    out = runner.run_once()
    assert out.kind == "aborted"
    assert out.reasons == ("OWN_ITEMS_NOT_EMPTY",)
    assert not any(a[0] == "type" for a in game.actions)
    assert not game.own_confirm_checked


def test_runner_aborts_when_own_summon_row_is_not_empty(tmp_path, fixture_frame):
    game, runner, *_ = _make_trade_setup(tmp_path, fixture_frame, mode="auto")
    summons = game._frames["summons"].copy()
    # Fixture 06 has real summon names on the other side; copy one into own summon row 0.
    f6 = fixture_frame(6)
    paste(summons, summon_row_rect("own", 0), summon_row_rect("other", 0).crop(f6))
    game.set_view_frames(summons=summons)

    out = runner.run_once()
    assert out.kind == "aborted"
    assert out.reasons == ("OWN_SUMMONS_NOT_EMPTY",)
    assert not any(a[0] == "type" for a in game.actions)
    assert not game.own_confirm_checked


def test_runner_aborts_on_offer_swap_after_typing_silver(tmp_path, fixture_frame):
    game, runner, *_ = _make_trade_setup(tmp_path, fixture_frame, mode="auto")
    real_type = game.type_digits

    def swap_after_type(text: str) -> None:
        real_type(text)
        # Simulate a scammer swapping out other slot 0 to empty right after we type silver.
        items = game._frames["items"].copy()
        paste(items, slot_rect("other", 0), load_assets().empty_slot)
        game._frames["items"] = items

    game.type_digits = swap_after_type
    out = runner.run_once()
    assert out.kind == "aborted"
    assert out.reasons == ("OFFER_CHANGED",)
    assert not game.own_confirm_checked
    assert not game._gone


def test_runner_aborts_on_offer_swap_before_pressing_trade(tmp_path, fixture_frame):
    game, runner, *_ = _make_trade_setup(tmp_path, fixture_frame, mode="auto")
    real_press = game.press

    def swap_after_own_confirm() -> None:
        real_press()
        if game.own_confirm_checked:
            items = game._frames["items"].copy()
            paste(items, slot_rect("other", 0), load_assets().empty_slot)
            game._frames["items"] = items

    game.press = swap_after_own_confirm
    out = runner.run_once()
    assert out.kind == "aborted"
    assert out.reasons == ("OFFER_CHANGED",)
    assert not game._gone


def test_runner_aborts_on_offer_swap_during_read(tmp_path, fixture_frame):
    game, runner, *_ = _make_trade_setup(tmp_path, fixture_frame, mode="auto")
    real_read = runner.reader.read

    def read_then_swap():
        reading = real_read()
        items = game._frames["items"].copy()
        paste(items, slot_rect("other", 0), load_assets().empty_slot)
        game._frames["items"] = items
        return reading

    runner.reader.read = read_then_swap
    out = runner.run_once()
    assert out.kind == "aborted"
    assert out.reasons == ("OFFER_CHANGED",)
    assert not any(a[0] == "type" for a in game.actions)


# ---- Step 2: Live price book, atomic replace_item, match_of & reset_collected -----------------------------
def test_runner_uses_updated_price_immediately_without_restart(tmp_path, fixture_frame):
    from mhxy_trade.goods import Good, GoodsStore

    items, summons = trade_frames(fixture_frame)
    store = TemplateStore(tmp_path / "templates")
    store.add_icon("精魄灵石", slot_rect("other", 0).crop(items))
    enroll_sample(qty_rect("other", 0).crop(items), store, "qty", "1")
    f4 = fixture_frame(4)
    enroll_sample(silver_rect("own").crop(f4), store, "silver", "100")

    goods = GoodsStore(tmp_path / "goods.json")
    goods.upsert(Good("物品", "精魄灵石", "图标", "", 1000))
    initial_book = goods.active_price_book()

    game = ScriptedGame(store.glyphs("silver"))
    game.set_view_frames(items=items, summons=summons)
    clock = FakeClock()
    stop = threading.Event()
    aimer = DirectAimer()
    cfg = replace(AUTO_CFG, mode="auto")
    reader = TradeReader(game, store, initial_book, cfg, clock, stop, aimer=aimer, goods=goods)
    log = StubLogbook()
    runner = TradeRunner(game, reader, initial_book, store, cfg, log, stop, clock, aimer=aimer, goods=goods)

    # Operator lowers the price from 1000 -> 100 while the runner is already running.
    goods.upsert(Good("物品", "精魄灵石", "图标", "", 100))
    out = runner.run_once()
    assert out.kind == "completed"
    assert out.total == 100
    assert game.own_silver_text == "100"


def test_replace_item_preserves_original_on_validation_error(tmp_path):
    from mhxy_trade.goods import Good, GoodsError, GoodsStore

    goods = GoodsStore(tmp_path / "goods.json")
    goods.upsert(Good("物品", "包子", "图标", "", 100))
    goods.upsert(Good("物品", "飞行符", "图标", "", 500))

    # Attempt an invalid edit that collides with an existing key (飞行符) or breaks validation.
    with pytest.raises(GoodsError):
        goods.replace_item(("物品", "包子", ""), Good("物品", "飞行符", "图标", "", 200))
    assert goods.get("物品", "包子", "") is not None
    assert goods.get("物品", "包子", "").price == 100

    with pytest.raises(GoodsError):
        goods.replace_item(("物品", "包子", ""), Good("物品", "包子改", "图标", "", 100, use_group_text=True))
    assert goods.get("物品", "包子", "") is not None


def test_match_of_prefers_enabled_row_over_disabled_row(tmp_path):
    from mhxy_trade.goods import Good, GoodsStore

    goods = GoodsStore(tmp_path / "goods.json")
    goods.upsert(Good("物品", "如意丹", "悬停", "水·魔力", 10000, match="ocr", enabled=False))
    goods.upsert(Good("物品", "如意丹", "悬停", "火·魔力", 30000, match="glyph", enabled=True))
    assert goods.match_of("如意丹") == "glyph"


def test_reset_collected_resets_safely(tmp_path):
    from mhxy_trade.goods import Good, GoodsStore

    goods = GoodsStore(tmp_path / "goods.json")
    goods.upsert(Good("物品", "包子", "图标", "", 100, collected=5))
    assert goods.reset_collected("物品", "包子", "") is True
    assert goods.get("物品", "包子", "").collected == 0
    assert goods.reset_collected("物品", "不存在", "") is False


# ---- Step 3: Glyphtext strictness & textread normalization ------------------------------------------------
def test_glyphtext_rejects_unenrolled_lookalike_within_old_8px_distance(tmp_path, fixture_frame):
    import numpy as np
    from mhxy_trade.glyphtext import _lookup, enroll_line
    from mhxy_trade.tooltip import find_tooltip

    f7 = fixture_frame(7)
    box = find_tooltip(f7, 0).crop(f7).copy()
    store = TemplateStore(tmp_path)
    enroll_line(box, store, "所带技能：神佑复生")
    glyphs = store.glyphs("text")

    # Perturb '神' by 5 pixels (a lookalike character not enrolled in the library).
    shen = (glyphs["神"][:, :, 0] > 0).copy()
    ys, xs = np.nonzero(~shen)
    for y, x in zip(ys[:5], xs[:5]):
        shen[y, x] = True
    # Previously _MAX_DIST=8 accepted this as '神'; now _MAX_DIST=3 fails closed (None).
    assert _lookup(shen, {"神": glyphs["神"]}) is None


def test_glyphtext_ignores_bright_pixels_left_of_text_column(fixture_frame):
    from mhxy_trade.glyphtext import cells_of
    from mhxy_trade.tooltip import find_tooltip

    f7 = fixture_frame(7)
    box = find_tooltip(f7, 0).crop(f7).copy()
    # Paint bright yellow icon pixels at x=112..118 (inside old _TEXT_X=112, outside TEXT_COLUMN_X=120).
    box[20:40, 113:119] = (255, 255, 0)
    assert len(cells_of(box)) == len("所带技能：神佑复生")


def test_textread_normalizes_period_after_digits_while_keeping_decimals():
    from mhxy_trade.textread import normalize, variant_from_readings

    assert normalize("1.5") == "1.5"
    assert normalize("等级90.种类爪刺") == "等级90，种类爪刺"
    assert normalize("种类 爪刺，等级 90.") == "种类爪刺，等级90，"
    assert variant_from_readings(
        ["种类 爪刺，等级 90"],
        ["种类 爪刺，等级 90.", "种类 爪刺，等级 90."],
    ) == "种类 爪刺，等级 90"


# ---- Step 4: 2-frame completion verify, quota reservation, hotkey restart ----------------------------------
def test_single_transient_black_frame_after_trade_press_does_not_mark_completed(tmp_path, fixture_frame):
    game, runner, *_ = _make_trade_setup(tmp_path, fixture_frame, mode="auto")
    game.after_trade = "disabled"  # window stays open waiting for counterparty after we press 交易
    real_press = game.press
    transient_set = False

    def press_then_glitch_once() -> None:
        nonlocal transient_set
        real_press()
        if not transient_set and game._trade_pending:
            transient_set = True
            # Make ONLY the very next capture transiently absent (solid-black redraw glitch).
            game.make_trade_window_absent_on_captures(game.capture_count + 1)

    game.press = press_then_glitch_once
    out = runner.run_once()
    # Must NOT falsely mark completed from the single black frame; times out waiting and cancels.
    assert out.kind == "cancelled"
    assert out.reasons[0] == "FINALIZE_TIMEOUT"


def test_concurrent_quota_reservation_blocks_second_window_and_releases_on_abort(tmp_path):
    from mhxy_trade.goods import Good, GoodsStore
    from mhxy_trade.model import ItemSlot, TradeReading

    goods = GoodsStore(tmp_path / "goods.json")
    goods.upsert(Good("物品", "包子", "图标", "", 100, target=1, collected=0))
    reading = TradeReading(items=(ItemSlot(0, "known", "包子", None, 1),), summons=(), other_silver=0)

    token = goods.reserve(reading)
    assert token is not None
    # While window 1 holds the reservation, window 2 sees the good as full and cannot reserve.
    assert goods.is_full("物品", "包子", "") is True
    assert goods.reserve(reading) is None

    # When window 1 aborts and releases, the quota is available again.
    goods.release(token)
    assert goods.is_full("物品", "包子", "") is False
    assert goods.reserve(reading) is not None


def test_hotkey_restarts_cleanly_after_global_stop_while_another_window_still_winding_down(tmp_path):
    from mhxy_trade.gui.controller import Controller

    created: list[tuple] = []

    class FakeHotkey:
        def __init__(self, text, stop_ev):
            self.text = text
            self.stop_ev = stop_ev
            self.closed = False
            created.append((self, stop_ev))

        def start(self):
            pass

        def close(self):
            self.closed = True

    c = Controller(tmp_path, hotkey_factory=FakeHotkey)
    ev1 = c._acquire_hotkey("ctrl+alt+f12")
    ev2 = c._acquire_hotkey("ctrl+alt+f12")
    assert len(created) == 1

    # Global stop fires; window 1 exits while window 2 is still winding down.
    created[0][1].set()
    assert ev1.is_set() and ev2.is_set()
    c._release_hotkey()  # refcount 2 -> 1

    # Starting a fresh window must get a clean, non-tripped stop event and a fresh hotkey instance.
    ev3 = c._acquire_hotkey("ctrl+alt+f12")
    assert not ev3.is_set()
    assert ev2.is_set()  # winding-down window 2 stays stopped
    assert len(created) == 2
    assert created[0][0].closed is True


# ---- Step 5: Storage parking, page wrap-around, black loading screen, 0-store loop & threshold ------------
def test_storage_park_point_is_independent_of_dragged_trade_origin(tmp_path):
    from mhxy_trade.config import Config
    from mhxy_trade.layout import reset_trade_origin, set_trade_origin
    from mhxy_trade.storage import StorageRunner
    from mhxy_trade.storage_layout import STORAGE_PARK_POINT
    from tests.fakes import ScriptedStorageWorld

    set_trade_origin((-211, -159))
    try:
        world = ScriptedStorageWorld(tmp_path, occupied=16)
        cfg = Config(mode="observe", settle_s=0.01, step_timeout_s=1,
                     data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
        runner = StorageRunner(world, DirectAimer(), cfg, world.clock, threading.Event(), threshold=17)
        assert runner._park() is True
        assert world.pointer_client() == STORAGE_PARK_POINT
    finally:
        reset_trade_origin()


def test_storage_wraps_around_to_earlier_page_when_opened_on_full_page_two(tmp_path):
    from mhxy_trade.config import Config
    from mhxy_trade.storage import StorageRunner
    from tests.fakes import ScriptedStorageWorld

    world = ScriptedStorageWorld(tmp_path, occupied=18, full_pages={2, 3})
    world._page_occupied[1] = set()  # page 1 has 20 free slots for the 16 items
    # Override opening page to 2 (full) while page 1 still has free slots.
    real_press = world.press

    def open_on_page_two():
        was_npc = world.phase == "npc_dialog"
        real_press()
        if was_npc and world.phase == "warehouse":
            world._current_page = 2

    world.press = open_on_page_two
    cfg = Config(mode="observe", settle_s=0.01, step_timeout_s=1,
                 data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    outcome = StorageRunner(world, DirectAimer(), cfg, world.clock, threading.Event()).check_and_run()
    assert outcome.kind == "stored"
    assert 1 in world.used_pages


def test_storage_return_ignores_black_loading_screen(tmp_path):
    import numpy as np
    from mhxy_trade.config import Config
    from mhxy_trade.storage import StorageRunner
    from tests.fakes import ScriptedStorageWorld

    world = ScriptedStorageWorld(tmp_path, occupied=18, teleport_captures=2)
    real_capture = world.capture
    dark_sent = 0

    def capture_with_black_loading():
        nonlocal dark_sent
        if world.phase == "teleporting_back" and dark_sent < 3:
            dark_sent += 1
            return np.zeros((831, 1036, 3), dtype=np.uint8)
        return real_capture()

    world.capture = capture_with_black_loading
    cfg = Config(mode="observe", settle_s=0.01, step_timeout_s=1,
                 data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    outcome = StorageRunner(world, DirectAimer(), cfg, world.clock, threading.Event()).check_and_run()
    assert outcome.kind == "stored"
    assert dark_sent == 3
    assert world.phase == "trade_spot"


def test_storage_skips_repeat_auto_trip_after_zero_stored(tmp_path):
    from mhxy_trade.config import Config
    from mhxy_trade.storage import StorageRunner
    from tests.fakes import ScriptedStorageWorld

    # All 16 non-flag slots are un-storable -> first run stores 0, second auto check must skip.
    world = ScriptedStorageWorld(tmp_path, occupied=18, cannot_store=set(range(2, 18)))
    cfg = Config(mode="observe", settle_s=0.01, step_timeout_s=1,
                 data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    runner = StorageRunner(world, DirectAimer(), cfg, world.clock, threading.Event(), threshold=17)
    out1 = runner.check_and_run(skip_if_trade_window=True)
    assert out1.kind == "stored" and out1.stored == 0
    out2 = runner.check_and_run(skip_if_trade_window=True)
    assert out2.kind == "not_needed"


def test_format_storage_outcome_preserves_custom_threshold():
    from mhxy_trade.cli import format_storage_outcome
    from mhxy_trade.storage import StorageOutcome

    out = StorageOutcome("not_needed", 0, 9, (), "背包占用 9 格，少于 10 格")
    assert "少于 10 格" in format_storage_outcome(out)


# ---- Step 6: WinAPI guards, client mismatch guard, log cap ------------------------------------------------
def test_background_press_releases_button_even_on_interrupt(monkeypatch):
    from mhxy_trade import winapi
    from mhxy_trade.model import Rect

    posted = []
    monkeypatch.setattr(winapi, "_post_message", lambda h, m, w, l: posted.append((h, m, w, l)))
    monkeypatch.setattr(winapi, "_client_rect_screen", lambda h: Rect(0, 0, 1036, 831))

    win = winapi.GameWindow(100, "t", "c", 1, Rect(0, 0, 1036, 831))
    game = winapi.BackgroundGame(win, input_hwnd=200)
    monkeypatch.setattr(game, "window_ok", lambda: True)
    monkeypatch.setattr(game, "_resolve_input_hwnd", lambda: 200)
    game._pointer = (50, 60)

    def boom(_s):
        raise KeyboardInterrupt

    monkeypatch.setattr(game, "_sleep", boom)
    with pytest.raises(KeyboardInterrupt):
        game.press()
    msgs = [m for _, m, _, _ in posted]
    assert winapi.WM_LBUTTONDOWN in msgs
    assert msgs[-1] == winapi.WM_LBUTTONUP


def test_live_type_digits_stops_mid_typing_if_window_lost_and_releases_key(monkeypatch):
    from mhxy_trade import winapi
    from mhxy_trade.model import Rect

    sent = []
    monkeypatch.setattr(winapi, "_send", lambda *xs: sent.extend(xs))
    win = winapi.GameWindow(100, "t", "c", 1, Rect(0, 0, 1036, 831))
    game = winapi.LiveGame(win, clock=FakeClock())
    checks = iter([True, True, False])  # ready at start, ready for digit 1, lost before digit 2
    monkeypatch.setattr(game, "window_ok", lambda: next(checks, False))

    with pytest.raises(winapi.GameWindowNotReady):
        game.type_digits("123")
    # Only digit '1' (down + up) was sent; '2' and '3' were never typed.
    assert len(sent) == 2
    assert sent[0].ki.dwFlags == 0
    assert sent[1].ki.dwFlags == winapi._KEYEVENTF_KEYUP


def test_client_mismatch_blocks_changwan_window_under_time_server(tmp_path):
    from mhxy_trade.gui.controller import Controller, ControllerError
    from mhxy_trade.model import Rect
    from mhxy_trade.winapi import GameWindow

    cw_win = GameWindow(0x1234, "梦幻西游 ONLINE - (畅玩服[再续前缘] - 测试[1])", "MHXYMainFrame", 99,
                        Rect(0, 0, 1036, 831))
    c = Controller(tmp_path, window_scanner=lambda: [cw_win])
    c.scan_windows()
    assert c.server == "time"
    with pytest.raises(ControllerError, match="畅玩服"):
        c.start_window(0x1234)


def test_controller_caps_in_memory_log_buffer(tmp_path):
    from mhxy_trade.gui.controller import Controller, _MAX_MEMORY_LOGS

    c = Controller(tmp_path)
    for i in range(_MAX_MEMORY_LOGS + 50):
        c.log(f"line-{i}")
    logs = c.all_logs()
    assert len(logs) == _MAX_MEMORY_LOGS
    assert logs[-1] == f"line-{_MAX_MEMORY_LOGS + 49}"
