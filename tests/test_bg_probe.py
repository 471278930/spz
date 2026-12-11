"""Unit tests for tools/bg_probe.py (pure helpers + safety gates; no live windows)."""
from __future__ import annotations

import sys

import numpy as np
import pytest

from mhxy_trade import winapi
from mhxy_trade.layout import CLIENT_SIZE, tab_rect
from mhxy_trade.model import Rect
from mhxy_trade.winapi import ElevationMismatch, GameWindow


def test_import_does_not_touch_winapi(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("winapi should not be called on import")

    monkeypatch.setattr(winapi, "find_game_windows", boom)
    monkeypatch.setattr(winapi, "capture_client", boom)
    sys.modules.pop("tools.bg_probe", None)
    import tools.bg_probe  # noqa: F401


def test_make_lparam_and_key_lparam():
    from tools import bg_probe

    assert bg_probe.make_lparam(0, 0) == 0
    assert bg_probe.make_lparam(100, 200) == (200 << 16) | 100
    assert bg_probe.make_lparam(-5, -1) == (0xFFFF << 16) | (0x10000 - 5)

    assert bg_probe.key_lparam(0x1E) == 1 | (0x1E << 16)
    assert bg_probe.key_lparam(0x1E, alt=True) == (1 | (0x1E << 16) | (1 << 29))
    assert bg_probe.key_lparam(0x1E, up=True) == (1 | (0x1E << 16) | (1 << 30) | (1 << 31))
    assert bg_probe.key_lparam(0x12, up=True, alt=True) == (
        1 | (0x12 << 16) | (1 << 29) | (1 << 30) | (1 << 31)
    )


def test_to_target_client():
    from tools import bg_probe

    top = Rect(100, 200, 1036, 831)
    assert bg_probe.to_target_client((50, 60), top, top) == (50, 60)

    child = Rect(120, 240, 800, 600)
    assert bg_probe.to_target_client((50, 60), top, child) == (30, 20)

    # Outside child bounds
    assert bg_probe.to_target_client((10, 20), top, child) is None
    assert bg_probe.to_target_client((920, 240), top, child) is None


def test_inspect_frame_and_choose_best_capture(fixture_frame):
    from tools import bg_probe

    black = np.zeros((CLIENT_SIZE[1], CLIENT_SIZE[0], 3), dtype=np.uint8)
    assert bg_probe.inspect_frame(black) == (False, False, None)

    uniform = np.full((CLIENT_SIZE[1], CLIENT_SIZE[0], 3), 248, dtype=np.uint8)
    assert bg_probe.inspect_frame(uniform) == (False, False, None)

    small = np.full((100, 100, 3), 42, dtype=np.uint8)
    small[0, 0] = 200
    assert bg_probe.inspect_frame(small) == (True, False, None)

    items_frame = fixture_frame(1)
    assert bg_probe.inspect_frame(items_frame) == (True, True, "items")

    summons_frame = fixture_frame(6)
    assert bg_probe.inspect_frame(summons_frame) == (True, True, "summons")

    checks = [
        bg_probe.CaptureCheck(1, "Top", "bitblt_client", True, "", (831, 1036, 3), True, True, "items", 0),
        bg_probe.CaptureCheck(2, "Child", "printwindow_client", True, "", (831, 1036, 3), True, True, "items", 120),
        bg_probe.CaptureCheck(1, "Top", "printwindow_full", True, "", (831, 1036, 3), True, True, "items", 120),
        bg_probe.CaptureCheck(3, "Small", "printwindow_full", True, "", (200, 200, 3), True, False, None, 50),
        bg_probe.CaptureCheck(4, "Black", "printwindow_full", True, "", (831, 1036, 3), False, False, None, 0),
    ]
    best = bg_probe.choose_best_capture(checks)
    assert best is not None
    assert (best.target_hwnd, best.method) == (1, "printwindow_full")

    # When none are usable (only black or wrong size), returns None
    assert bg_probe.choose_best_capture(checks[3:]) is None


def test_classify_click_probe(fixture_frame):
    from tools import bg_probe

    items_frame = fixture_frame(1)
    summons_frame = fixture_frame(6)
    target = tab_rect("summons").center()

    outcome, after_view, roi_diff, tip = bg_probe.classify_click_probe(
        items_frame, summons_frame, "items", "summons", target,
    )
    assert outcome == "switched"
    assert after_view == "summons"
    assert roi_diff > 0
    assert tip is None

    # No view switch, but visible pixels changed inside ROI -> cursor_moved_only
    moved = items_frame.copy()
    moved[target[1] - 5:target[1] + 5, target[0] - 5:target[0] + 5] ^= 0xFF
    outcome2, after_view2, roi_diff2, _ = bg_probe.classify_click_probe(
        items_frame, moved, "items", "summons", target,
    )
    assert outcome2 == "cursor_moved_only"
    assert after_view2 == "items"
    assert roi_diff2 == 100

    # Identical frames -> no_effect
    outcome3, after_view3, roi_diff3, _ = bg_probe.classify_click_probe(
        items_frame, items_frame.copy(), "items", "summons", target,
    )
    assert outcome3 == "no_effect"
    assert after_view3 == "items"
    assert roi_diff3 == 0


def test_main_refuses_elevation_mismatch_and_minimized_window(monkeypatch, tmp_path):
    from tools import bg_probe

    fake_win = GameWindow(0x1234, "梦幻西游 ONLINE - (测试区 - 角色)", "MHXYMainFrame", 42,
                          Rect(0, 0, *CLIENT_SIZE))
    monkeypatch.setattr(winapi, "find_game_windows", lambda: [fake_win])

    def fail_elev(_pid):
        raise ElevationMismatch(winapi.ELEVATION_MISMATCH_MESSAGE)

    monkeypatch.setattr(winapi, "check_input_elevation", fail_elev)
    captured = []
    monkeypatch.setattr(bg_probe, "capture_hwnd", lambda *a, **k: captured.append(a))

    rc = bg_probe.main(["--out", str(tmp_path), "--no-wait"])
    assert rc == 2
    assert captured == []

    # Now elevation passes, but window is minimized (IsIconic -> True)
    monkeypatch.setattr(winapi, "check_input_elevation", lambda _pid: None)
    monkeypatch.setattr(bg_probe, "_is_iconic", lambda _hwnd: True)

    rc2 = bg_probe.main(["--out", str(tmp_path), "--no-wait"])
    assert rc2 == 2
    assert captured == []


def _make_changwan_frame(view: str = "items", *, with_cancel: bool = True) -> np.ndarray:
    from tools import bg_probe

    frame = np.zeros((CLIENT_SIZE[1], CLIENT_SIZE[0], 3), dtype=np.uint8)
    frame[0, 0] = (10, 20, 30)  # non-uniform
    if with_cancel:
        frame[594:594 + 22, 635:635 + 80] = (170, 30, 30)
    it = bg_probe.CHANGWAN_PROFILE.items_tab
    st = bg_probe.CHANGWAN_PROFILE.summons_tab
    if view == "items":
        frame[it.y:it.y + it.h, it.x:it.x + it.w] = (200, 205, 225)
        frame[st.y:st.y + st.h, st.x:st.x + st.w] = (70, 80, 120)
    else:
        frame[it.y:it.y + it.h, it.x:it.x + it.w] = (70, 80, 120)
        frame[st.y:st.y + st.h, st.x:st.x + st.w] = (200, 205, 225)
    return frame


def test_detect_changwan_trade_synthetic():
    from tools import bg_probe

    items_frame = _make_changwan_frame("items")
    assert bg_probe.detect_changwan_trade(items_frame) == (True, "items")
    assert bg_probe.inspect_frame(items_frame) == (True, True, "items")
    profile, view = bg_probe.detect_trade_profile(items_frame)
    assert profile == bg_probe.CHANGWAN_PROFILE
    assert view == "items"

    summons_frame = _make_changwan_frame("summons")
    assert bg_probe.detect_changwan_trade(summons_frame) == (True, "summons")
    assert bg_probe.inspect_frame(summons_frame) == (True, True, "summons")
    profile2, view2 = bg_probe.detect_trade_profile(summons_frame)
    assert profile2 == bg_probe.CHANGWAN_PROFILE
    assert view2 == "summons"

    no_cancel = _make_changwan_frame("items", with_cancel=False)
    assert bg_probe.detect_changwan_trade(no_cancel) == (False, None)
    assert bg_probe.detect_trade_profile(no_cancel) == (None, None)


def test_filter_mhxy_mainframe_skips_chat_window(monkeypatch, tmp_path):
    from tools import bg_probe

    chat_win = GameWindow(0x1111, "梦幻西游 聊天窗口", "XYWZ_CHAT", 101, Rect(8, 56, 1036, 208))
    game_win = GameWindow(0x2222, "梦幻西游 ONLINE - (畅玩服[再续前缘] - 角色)", "MHXYMainFrame", 102,
                          Rect(0, 0, *CLIENT_SIZE))
    monkeypatch.setattr(winapi, "find_game_windows", lambda: [chat_win, game_win])
    checked_pids = []
    monkeypatch.setattr(winapi, "check_input_elevation", lambda pid: checked_pids.append(pid))
    monkeypatch.setattr(bg_probe, "_is_iconic", lambda _hwnd: False)
    monkeypatch.setattr(bg_probe, "_foreground_hwnd", lambda: 0x9999)
    monkeypatch.setattr(bg_probe, "enum_child_windows", lambda _hwnd: [])
    captured_hwnds = []

    def fake_capture(hwnd, client, method):
        captured_hwnds.append(hwnd)
        return _make_changwan_frame("items")

    monkeypatch.setattr(bg_probe, "capture_hwnd", fake_capture)
    monkeypatch.setattr(bg_probe.time, "sleep", lambda _s: None)

    rc = bg_probe.main(["--out", str(tmp_path), "--skip-input", "--no-wait"])
    assert rc == 0
    assert checked_pids == [102]
    assert captured_hwnds and set(captured_hwnds) == {0x2222}
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "XYWZ_CHAT" in report
    assert "0x2222" in report


def test_classify_click_probe_changwan():
    from tools import bg_probe

    items_frame = _make_changwan_frame("items")
    summons_frame = _make_changwan_frame("summons")
    target = bg_probe.CHANGWAN_PROFILE.summons_tab.center()

    outcome, after_view, roi_diff, _ = bg_probe.classify_click_probe(
        items_frame, summons_frame, "items", "summons", target,
        profile=bg_probe.CHANGWAN_PROFILE,
    )
    assert outcome == "switched"
    assert after_view == "summons"
    assert roi_diff > 0

    moved = items_frame.copy()
    pr = bg_probe.CHANGWAN_PROFILE.panel_rect
    moved[pr.y:pr.y + 100, pr.x:pr.x + 100] = 250
    outcome2, after_view2, _, _ = bg_probe.classify_click_probe(
        items_frame, moved, "items", "summons", target,
        profile=bg_probe.CHANGWAN_PROFILE,
    )
    assert outcome2 == "cursor_moved_only"
    assert after_view2 == "items"

    outcome3, after_view3, roi_diff3, _ = bg_probe.classify_click_probe(
        items_frame, items_frame.copy(), "items", "summons", target,
        profile=bg_probe.CHANGWAN_PROFILE,
    )
    assert outcome3 == "no_effect"
    assert after_view3 == "items"
    assert roi_diff3 == 0
