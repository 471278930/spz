"""Unit tests for multi-window concurrent Controller (per-server goods, shared hotkey, isolation)."""
from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from mhxy_trade.goods import Good
from mhxy_trade.gui.controller import Controller, ControllerError
from mhxy_trade.layout import CLIENT_SIZE
from mhxy_trade.model import ItemSlot, Rect, TradeReading
from mhxy_trade.runner import TradeOutcome
from mhxy_trade.winapi import GameWindow


def _add_digits(store):
    for font in ("qty", "silver"):
        for d in "0123456789":
            store.add_glyph(font, d, np.full((3, 2, 3), int(d) + 1, "uint8"))


class _CountingHotkey:
    instances: list["_CountingHotkey"] = []

    def __init__(self, text: str, stop) -> None:
        self.text = text
        self.stop = stop
        self.started = 0
        self.closed = 0
        _CountingHotkey.instances.append(self)

    def start(self) -> None:
        self.started += 1

    def close(self) -> None:
        self.closed += 1


class _FakeWindowGame:
    def __init__(self, win: GameWindow, background: bool) -> None:
        self.win = win
        self.background = background
        self.ok = True

    def window_ok(self) -> bool:
        return self.ok


def _wait_until(pred, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while not pred() and time.time() < deadline:
        time.sleep(0.02)
    assert pred(), "condition timed out"


def _make_controller(tmp_path, wins, *, hotkey_factory=_CountingHotkey, game_factory=None):
    return Controller(
        tmp_path,
        hotkey_factory=hotkey_factory,
        text_reader_factory=lambda: None,
        window_scanner=lambda: list(wins),
        window_game_factory=game_factory or (lambda w, bg: _FakeWindowGame(w, bg)),
    )


def test_scan_windows_parses_servers_and_registers_them(tmp_path):
    w1 = GameWindow(0x101, "梦幻西游 ONLINE - (山东5区[威海卫] - 角色甲[111])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, "梦幻西游 ONLINE - (北京1区[太和殿] - 角色乙[222])", "MHXYMainFrame", 20, Rect(0, 0, *CLIENT_SIZE))
    c = _make_controller(tmp_path, [w1, w2])

    infos = c.scan_windows()
    assert [(i.hwnd, i.server, i.role) for i in infos] == [
        (0x101, "山东5区[威海卫]", "角色甲[111]"),
        (0x202, "北京1区[太和殿]", "角色乙[222]"),
    ]
    servers = c.list_servers()
    assert "山东5区[威海卫]" in servers and "北京1区[太和殿]" in servers


def test_same_server_windows_share_goods_and_accumulate_quota(tmp_path, monkeypatch):
    srv = "山东5区[威海卫]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({srv} - 角色甲[111])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, f"梦幻西游 ONLINE - ({srv} - 角色乙[222])", "MHXYMainFrame", 20, Rect(0, 0, *CLIENT_SIZE))
    c = _make_controller(tmp_path, [w1, w2])
    _add_digits(c.store)
    c.store.add_icon("包子", np.full((24, 24, 3), 9, "uint8"))
    store = c.servers.get(srv)
    store.upsert(Good("物品", "包子", "图标", "", 100, target=2))
    c.servers.save(srv)

    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda *a: (object(), (0, 0)))

    class FakeRunner:
        def __init__(self, game, reader, book, tpl, cfg, logbook, stop, clock, **kw):
            self.game = game
            self.goods = kw["goods"]
            self.book = book
            self.stop = stop

        def run_forever(self, on_completed=None):
            assert self.book.item_price("包子") == 100
            reading = TradeReading(items=(ItemSlot(0, "known", "包子", None, 1),), summons=(), other_silver=0)
            self.goods.record(reading)
            if on_completed:
                on_completed()

    monkeypatch.setattr("mhxy_trade.gui.controller.TradeRunner", FakeRunner)
    c.scan_windows()
    c.save_window_config(0x101, mode="observe", background=True)
    c.save_window_config(0x202, mode="observe", background=True)

    c.start_window(0x101)
    c.start_window(0x202)
    _wait_until(lambda: not c.any_running())

    assert store.get("物品", "包子", "").collected == 2
    assert store.is_full("物品", "包子", "") is True


def test_different_servers_use_their_own_goods_lists_concurrently(tmp_path, monkeypatch):
    s1, s2 = "山东5区[威海卫]", "北京1区[太和殿]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({s1} - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, f"梦幻西游 ONLINE - ({s2} - 乙[2])", "MHXYMainFrame", 20, Rect(0, 0, *CLIENT_SIZE))
    c = _make_controller(tmp_path, [w1, w2])
    _add_digits(c.store)
    c.store.add_icon("包子", np.full((24, 24, 3), 9, "uint8"))
    c.servers.get(s1).upsert(Good("物品", "包子", "图标", "", 111, target=10))
    c.servers.save(s1)
    c.servers.get(s2).upsert(Good("物品", "包子", "图标", "", 222, target=10))
    c.servers.save(s2)

    seen_prices = {}
    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda *a: (object(), (0, 0)))

    class FakeRunner:
        def __init__(self, game, reader, book, tpl, cfg, logbook, stop, clock, **kw):
            seen_prices[game.win.hwnd] = book.item_price("包子")
            self.goods = kw["goods"]

        def run_forever(self, on_completed=None):
            self.goods.record(TradeReading(items=(ItemSlot(0, "known", "包子", None, 1),), summons=(), other_silver=0))

    monkeypatch.setattr("mhxy_trade.gui.controller.TradeRunner", FakeRunner)
    c.scan_windows()
    started, errors = c.start_all_windows()
    assert errors == {} and set(started) == {0x101, 0x202}
    _wait_until(lambda: not c.any_running())

    assert seen_prices == {0x101: 111, 0x202: 222}
    assert c.servers.get(s1).get("物品", "包子", "").collected == 1
    assert c.servers.get(s2).get("物品", "包子", "").collected == 1


def test_stopping_or_failing_one_window_does_not_stop_other_and_hotkey_is_shared(tmp_path, monkeypatch):
    _CountingHotkey.instances.clear()
    s1, s2 = "山东5区[威海卫]", "北京1区[太和殿]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({s1} - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, f"梦幻西游 ONLINE - ({s2} - 乙[2])", "MHXYMainFrame", 20, Rect(0, 0, *CLIENT_SIZE))
    c = _make_controller(tmp_path, [w1, w2])
    _add_digits(c.store)
    for s in (s1, s2):
        c.servers.get(s).upsert(Good("物品", "包子", "图标", "", 100))
        c.servers.save(s)
    c.store.add_icon("包子", np.full((24, 24, 3), 9, "uint8"))
    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda *a: (object(), (0, 0)))

    entered = {}
    stops = {}

    class BlockingRunner:
        def __init__(self, game, reader, book, tpl, cfg, logbook, stop, clock, **kw):
            self.hwnd = game.win.hwnd
            self.stop = stop
            stops[self.hwnd] = stop

        def run_forever(self, on_completed=None):
            entered[self.hwnd] = True
            while not self.stop.is_set():
                time.sleep(0.02)

    monkeypatch.setattr("mhxy_trade.gui.controller.TradeRunner", BlockingRunner)
    c.scan_windows()
    c.start_window(0x101)
    c.start_window(0x202)
    _wait_until(lambda: len(entered) == 2)

    # Shared hotkey registered exactly once for both windows
    assert len(_CountingHotkey.instances) == 1
    hk = _CountingHotkey.instances[0]
    assert hk.started == 1 and hk.closed == 0
    assert c.running_count() == 2

    # Stopping window A leaves window B running
    c.stop_window(0x101)
    _wait_until(lambda: not c.window_running(0x101))
    assert c.window_running(0x202) is True
    assert hk.closed == 0

    # Firing the shared hotkey stops remaining window B and closes hotkey once
    hk.stop.set()
    _wait_until(lambda: not c.any_running())
    assert hk.closed == 1


def test_start_all_returns_partial_errors_when_one_server_has_missing_templates(tmp_path, monkeypatch):
    s1, s2 = "山东5区[威海卫]", "北京1区[太和殿]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({s1} - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, f"梦幻西游 ONLINE - ({s2} - 乙[2])", "MHXYMainFrame", 20, Rect(0, 0, *CLIENT_SIZE))
    c = _make_controller(tmp_path, [w1, w2])
    _add_digits(c.store)
    c.store.add_icon("包子", np.full((24, 24, 3), 9, "uint8"))
    c.servers.get(s1).upsert(Good("物品", "包子", "图标", "", 100))
    c.servers.save(s1)
    # s2 needs 飞行符 which has NO icon template
    c.servers.get(s2).upsert(Good("物品", "飞行符", "图标", "", 500))
    c.servers.save(s2)

    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda *a: (object(), (0, 0)))

    class QuickRunner:
        def __init__(self, *a, **kw):
            pass

        def run_forever(self, on_completed=None):
            return

    monkeypatch.setattr("mhxy_trade.gui.controller.TradeRunner", QuickRunner)
    c.scan_windows()
    started, errors = c.start_all_windows()
    _wait_until(lambda: not c.any_running())
    assert started == [0x101]
    assert 0x202 in errors and "飞行符" in errors[0x202]


def test_per_window_config_logs_isolation_and_server_busy_guard(tmp_path, monkeypatch):
    s1, s2 = "山东5区[威海卫]", "北京1区[太和殿]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({s1} - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, f"梦幻西游 ONLINE - ({s2} - 乙[2])", "MHXYMainFrame", 20, Rect(0, 0, *CLIENT_SIZE))
    c = _make_controller(tmp_path, [w1, w2])
    _add_digits(c.store)
    c.store.add_icon("包子", np.full((24, 24, 3), 9, "uint8"))
    for s in (s1, s2):
        c.servers.get(s).upsert(Good("物品", "包子", "图标", "", 100))
        c.servers.save(s)

    c.scan_windows()
    c.save_window_config(0x101, mode="fill", max_total=50000, background=True)
    c.save_window_config(0x202, mode="observe", max_total=10000, background=False)
    assert c.window_config(0x101)["mode"] == "fill"
    assert c.window_config(0x202)["mode"] == "observe"
    assert c.window_config(0x202)["background"] is False

    # Reload controller -> window configs persist under stable key
    c2 = _make_controller(tmp_path, [w1, w2])
    c2.scan_windows()
    assert c2.window_config(0x101)["max_total"] == 50000
    assert c2.window_config(0x202)["background"] is False

    # Server busy guard on import_excel / copy_goods_from_server
    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda *a: (object(), (0, 0)))

    class HoldRunner:
        def __init__(self, game, reader, book, tpl, cfg, logbook, stop, clock, **kw):
            self.stop = stop
            self.logbook = logbook

        def run_forever(self, on_completed=None):
            self.logbook.record(TradeOutcome("observed", (), 100), None, None)
            while not self.stop.is_set():
                time.sleep(0.02)

    monkeypatch.setattr("mhxy_trade.gui.controller.TradeRunner", HoldRunner)
    c2.start_window(0x101)
    _wait_until(lambda: len(c2.window_results(0x101)) >= 1)

    xlsx = c2.export_excel(tmp_path / "out.xlsx", server=s1)
    with pytest.raises(ControllerError, match="运行"):
        c2.import_excel(xlsx, server=s1)
    # Different server s2 is NOT busy, so import succeeds on s2
    assert c2.import_excel(xlsx, server=s2) == 1

    c2.stop_all_windows()
    _wait_until(lambda: not c2.any_running())
    assert c2.window_logs(0x101)
    assert not any("本笔结果" in line for line in c2.window_logs(0x202))


def test_background_collect_icon_uses_selected_hwnd_without_foreground(tmp_path, fixture_frame):
    from tests.fakes import CursorWorld, ScriptedGame

    w1 = GameWindow(0x101, "梦幻西游 ONLINE - (山东5区[威海卫] - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    game = ScriptedGame(cursor_world=CursorWorld())
    game.set_view_frames(items=fixture_frame(2))

    seen = []

    def factory(win, bg):
        seen.append((win.hwnd, bg))
        return game

    c = _make_controller(tmp_path, [w1], game_factory=factory)
    c.scan_windows()
    c.collect_icon("精魄灵石", 0, hwnd=0x101)
    _wait_until(lambda: not c.busy)
    assert seen == [(0x101, True)]
    assert c.store.has_icon("精魄灵石")


def test_shared_text_reader_exposes_read_method_and_serializes_calls(tmp_path):
    # Real-machine 2026-12-09: _LockedTextReader defined read_line() instead of read(), so the
    # first OCR hover item in the GUI crashed with AttributeError: no attribute 'read'.
    from mhxy_trade.gui.controller import _LockedTextReader

    calls = []

    class FakeRapid:
        def read(self, tooltip):
            calls.append(tooltip.shape)
            return ["种类 爪刺，等级 90"] * 3

    wrapped = _LockedTextReader(FakeRapid())
    img = np.zeros((20, 40, 3), dtype=np.uint8)
    assert wrapped.read(img) == ["种类 爪刺，等级 90"] * 3
    assert calls == [(20, 40, 3)]


def test_window_busy_is_false_immediately_when_idle_event_is_emitted(tmp_path, monkeypatch):
    # Real-machine 2026-12-09: when a window worker crashed/exited and emitted ("win_state",
    # (hwnd, "idle")), worker.alive still saw thread.is_alive() == True, leaving the GUI button
    # stuck on "停止" forever.
    srv = "山东5区[威海卫]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({srv} - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    c = _make_controller(tmp_path, [w1])
    _add_digits(c.store)
    c.store.add_icon("包子", np.full((24, 24, 3), 9, "uint8"))
    c.servers.get(srv).upsert(Good("物品", "包子", "图标", "", 100))
    c.servers.save(srv)

    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda *a: (object(), (0, 0)))

    class CrashingRunner:
        def __init__(self, *a, **kw):
            pass

        def run_forever(self, on_completed=None):
            raise RuntimeError("boom")

    monkeypatch.setattr("mhxy_trade.gui.controller.TradeRunner", CrashingRunner)
    busy_at_idle = []
    real_put = c.events.put

    def spy_put(item):
        if item == ("win_state", (0x101, "idle")):
            busy_at_idle.append(c.window_busy(0x101))
        return real_put(item)

    c.events.put = spy_put
    c.scan_windows()
    c.start_window(0x101)
    _wait_until(lambda: len(busy_at_idle) == 1)
    assert busy_at_idle == [False]


def test_custom_shout_text_persists_per_server_and_can_be_cleared(tmp_path):
    s1, s2 = "畅玩服[再续前缘]", "山东5区[威海卫]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({s1} - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, f"梦幻西游 ONLINE - ({s2} - 乙[2])", "MHXYMainFrame", 11, Rect(0, 0, *CLIENT_SIZE))
    c = _make_controller(tmp_path, [w1, w2])
    c.servers.get(s1).upsert(Good("物品", "包子", "图标", "", 30000))
    c.servers.get(s2).upsert(Good("物品", "包子", "图标", "", 50000))
    c.servers.save(s1)
    c.servers.save(s2)

    assert c.has_custom_shout_text(s1) is False
    assert "3W" in c.effective_shout_text(s1)
    assert "5W" in c.effective_shout_text(s2)

    c.save_custom_shout_text("#Y手改文本一", server=s1)
    assert c.has_custom_shout_text(s1) is True
    assert c.has_custom_shout_text(s2) is False
    assert c.effective_shout_text(s1) == "#Y手改文本一"
    assert "5W" in c.effective_shout_text(s2)

    # Persists across restart
    c2 = _make_controller(tmp_path, [w1, w2])
    assert c2.has_custom_shout_text(s1) is True
    assert c2.effective_shout_text(s1) == "#Y手改文本一"

    c2.clear_custom_shout_text(s1)
    assert c2.has_custom_shout_text(s1) is False
    assert "3W" in c2.effective_shout_text(s1)


def test_window_auto_shout_wires_on_idle_and_reads_latest_custom_text(tmp_path, monkeypatch):
    srv = "山东5区[威海卫]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({srv} - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    sent = []

    class FakeBgGame:
        chat_needs_click = False

        def window_ok(self):
            return True

        def capture(self):
            return np.full((CLIENT_SIZE[1], CLIENT_SIZE[0], 3), 20, dtype=np.uint8)

        def clear_chat_text(self, times=20):
            pass

        def input_chat_text(self, text):
            sent.append(text)

        def submit_chat(self):
            pass

    c = _make_controller(tmp_path, [w1], game_factory=lambda win, bg: FakeBgGame())
    _add_digits(c.store)
    c.store.add_icon("包子", np.full((24, 24, 3), 9, "uint8"))
    c.servers.get(srv).upsert(Good("物品", "包子", "图标", "", 30000))
    c.servers.save(srv)
    c.scan_windows()

    assert c.window_config(0x101)["auto_shout"] is False
    assert c.window_config(0x101)["shout_interval_s"] == 30
    c.save_window_config(0x101, auto_shout=True, shout_interval_s=25)
    c.save_custom_shout_text("#Y实时手改喊话", server=srv)

    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda *a: (object(), (0, 0)))

    class IdleOnceRunner:
        def __init__(self, *a, **kw):
            pass

        def run_forever(self, on_completed=None, on_idle=None):
            assert on_idle is not None
            on_idle()

    monkeypatch.setattr("mhxy_trade.gui.controller.TradeRunner", IdleOnceRunner)
    c.start_window(0x101)
    _wait_until(lambda: not c.window_busy(0x101))
    assert sent == ["#Y实时手改喊话"]


def test_different_accounts_on_same_server_shout_independent_texts(tmp_path, monkeypatch):
    srv = "山东5区[威海卫]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({srv} - 账号甲[1001])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, f"梦幻西游 ONLINE - ({srv} - 账号乙[1002])", "MHXYMainFrame", 11, Rect(0, 0, *CLIENT_SIZE))
    sent_by_hwnd: dict[int, list[str]] = {0x101: [], 0x202: []}

    class FakeBgGame:
        chat_needs_click = False

        def __init__(self, hwnd):
            self._hwnd = hwnd

        def window_ok(self):
            return True

        def capture(self):
            return np.full((CLIENT_SIZE[1], CLIENT_SIZE[0], 3), 20, dtype=np.uint8)

        def clear_chat_text(self, times=20):
            pass

        def input_chat_text(self, text):
            sent_by_hwnd[self._hwnd].append(text)

        def submit_chat(self):
            pass

    c = _make_controller(tmp_path, [w1, w2], game_factory=lambda win, bg: FakeBgGame(win.hwnd))
    _add_digits(c.store)
    c.store.add_icon("包子", np.full((24, 24, 3), 9, "uint8"))
    c.servers.get(srv).upsert(Good("物品", "包子", "图标", "", 30000))
    c.servers.save(srv)
    c.scan_windows()

    c.save_window_config(0x101, auto_shout=True, shout_interval_s=30)
    c.save_window_config(0x202, auto_shout=True, shout_interval_s=30)
    c.save_custom_shout_text("#Y账号甲收兽决", hwnd=0x101)
    c.save_custom_shout_text("#Y账号乙收环装", hwnd=0x202)

    assert c.has_custom_shout_text(hwnd=0x101) is True
    assert c.has_custom_shout_text(hwnd=0x202) is True
    assert c.effective_shout_text(hwnd=0x101) == "#Y账号甲收兽决"
    assert c.effective_shout_text(hwnd=0x202) == "#Y账号乙收环装"

    # Reload controller -> per-account shout texts persist independently
    c2 = _make_controller(tmp_path, [w1, w2], game_factory=lambda win, bg: FakeBgGame(win.hwnd))
    c2.scan_windows()
    assert c2.effective_shout_text(hwnd=0x101) == "#Y账号甲收兽决"
    assert c2.effective_shout_text(hwnd=0x202) == "#Y账号乙收环装"

    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda *a: (object(), (0, 0)))

    class IdleOnceRunner:
        def __init__(self, *a, **kw):
            pass

        def run_forever(self, on_completed=None, on_idle=None):
            assert on_idle is not None
            on_idle()

    monkeypatch.setattr("mhxy_trade.gui.controller.TradeRunner", IdleOnceRunner)
    c2.start_window(0x101)
    c2.start_window(0x202)
    _wait_until(lambda: not c2.any_running())
    assert sent_by_hwnd[0x101] == ["#Y账号甲收兽决"]
    assert sent_by_hwnd[0x202] == ["#Y账号乙收环装"]

    # Clearing account 1 reverts ONLY account 1 to auto-generated text; account 2 stays untouched
    c2.clear_custom_shout_text(hwnd=0x101)
    assert c2.has_custom_shout_text(hwnd=0x101) is False
    assert "3W" in c2.effective_shout_text(hwnd=0x101)
    assert c2.effective_shout_text(hwnd=0x202) == "#Y账号乙收环装"


def test_key_logs_persist_to_global_and_per_window_daily_files(tmp_path):
    from datetime import datetime
    from mhxy_trade.gui.controller import _WindowWorker, _safe_window_log_dir

    srv = "山东5区[威海卫]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({srv} - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    c = _make_controller(tmp_path, [w1])
    infos = c.scan_windows()
    worker = c._workers[infos[0].hwnd]

    c.log("等待交易窗口出现……")
    c.log("开始运行（模式：auto）")
    c._win_log(worker, "已自动喊话：#Y收货")
    c._win_log(worker, "本笔结果：已成交，合计 30000 两")
    c._win_log(worker, "出错了：RuntimeError: boom")

    day = datetime.now().strftime("%Y%m%d")
    global_log = (tmp_path / "logs" / "events" / f"{day}.log").read_text(encoding="utf-8")
    win_log = (
        tmp_path / "logs" / "windows" / _safe_window_log_dir(worker.info) / "events" / f"{day}.log"
    ).read_text(encoding="utf-8")

    # Key events persisted to both global and per-window daily files
    assert "开始运行（模式：auto）" in global_log
    assert "本笔结果：已成交，合计 30000 两" in global_log
    assert "出错了：RuntimeError: boom" in global_log
    assert "本笔结果：已成交，合计 30000 两" in win_log
    assert "出错了：RuntimeError: boom" in win_log
    assert worker.info.label in global_log
    # High-frequency non-key noise is NOT written to key event files
    assert "等待交易窗口出现" not in global_log
    assert "已自动喊话" not in global_log
    assert "已自动喊话" not in win_log
