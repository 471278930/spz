"""Unit tests for BackgroundGame, title parsing, and child-window discovery (no live windows)."""
from __future__ import annotations

import sys

import numpy as np
import pytest

from mhxy_trade import winapi
from mhxy_trade.layout import CLIENT_SIZE
from mhxy_trade.model import Rect
from mhxy_trade.winapi import GameWindow, GameWindowNotReady


def test_parse_window_title():
    assert winapi.parse_window_title(
        "梦幻西游 ONLINE - (山东5区[威海卫] - 暮雪厶栖鸦[57286309])"
    ) == ("山东5区[威海卫]", "暮雪厶栖鸦[57286309]")
    assert winapi.parse_window_title(
        "梦幻西游 ONLINE - (畅玩服[再续前缘] - 砰砰砰、[12690565])"
    ) == ("畅玩服[再续前缘]", "砰砰砰、[12690565]")
    assert winapi.parse_window_title(
        "梦幻西游 ONLINE - (畅玩服[再续前缘])"
    ) == ("畅玩服[再续前缘]", "")
    assert winapi.parse_window_title("自定义窗口") == (winapi.DEFAULT_SERVER, "自定义窗口")
    assert winapi.parse_window_title("") == (winapi.DEFAULT_SERVER, "")


def test_find_game_windows_skips_chat_window(monkeypatch):
    class FakeUser32:
        def EnumWindows(self, callback, lparam):
            for hwnd in (101, 202, 303):
                callback(hwnd, lparam)
            return 1

        def IsWindowVisible(self, hwnd):
            return 1

        def GetWindowThreadProcessId(self, hwnd, ref):
            ref._obj.value = 5000 + hwnd
            return 1

        def GetWindowTextW(self, hwnd, buf, n):
            buf.value = {101: "梦幻西游 聊天窗口", 202: "游戏A", 303: "游戏B"}[hwnd]
            return 1

        def GetClassNameW(self, hwnd, buf, n):
            buf.value = "XYWZ_CHAT" if hwnd == 101 else "MHXYMainFrame"
            return 1

    monkeypatch.setattr(winapi, "_user32", FakeUser32())
    monkeypatch.setattr(winapi, "set_dpi_aware", lambda: None)
    monkeypatch.setattr(winapi, "_process_image_name", lambda pid: "mhtab.exe")
    monkeypatch.setattr(winapi, "_client_rect_screen", lambda hwnd: Rect(0, 0, *CLIENT_SIZE))

    found = winapi.find_game_windows()
    assert [w.hwnd for w in found] == [202, 303]


def test_find_input_child_picks_visible_non_empty_wsgame(monkeypatch):
    class FakeUser32:
        def EnumChildWindows(self, parent, callback, lparam):
            for hwnd in (11, 12, 13, 14):
                callback(hwnd, lparam)
            return 1

        def IsWindowVisible(self, hwnd):
            return hwnd in (11, 12, 13)  # 14 is hidden WSGAME tab

        def GetClassNameW(self, hwnd, buf, n):
            buf.value = {
                11: "SysTabControl32",
                12: "WSGAME",
                13: "WSGAME",
                14: "WSGAME",
            }[hwnd]
            return 1

    monkeypatch.setattr(winapi, "_user32", FakeUser32())

    def client_rect(hwnd):
        if hwnd == 12:
            raise GameWindowNotReady("empty")
        return Rect(6, 57, 1024, 768)

    monkeypatch.setattr(winapi, "_client_rect_screen", client_rect)
    assert winapi.find_input_child(100) == 13


def _make_bg_game(monkeypatch, *, top_rect=Rect(100, 200, 1036, 831),
                  child_rect=Rect(106, 257, 1024, 768), child_hwnd=0x4a09ca):
    state = {
        "top_valid": True,
        "top_visible": True,
        "top_iconic": False,
        "child_valid": True,
        "child_visible": True,
        "foreground": 0x999999,  # completely different foreground window
        "posts": [],
    }

    class FakeUser32:
        def IsWindow(self, hwnd):
            if hwnd == 0x3c0b20:
                return state["top_valid"]
            if hwnd == child_hwnd:
                return state["child_valid"]
            return 0

        def IsWindowVisible(self, hwnd):
            if hwnd == 0x3c0b20:
                return state["top_visible"]
            if hwnd == child_hwnd:
                return state["child_visible"]
            return 0

        def IsIconic(self, hwnd):
            return 1 if state["top_iconic"] else 0

        def GetForegroundWindow(self):
            return state["foreground"]

    monkeypatch.setattr(winapi, "_user32", FakeUser32())
    monkeypatch.setattr(winapi, "_client_rect_screen",
                        lambda hwnd: child_rect if hwnd == child_hwnd else top_rect)
    monkeypatch.setattr(winapi, "find_input_child", lambda top_hwnd: child_hwnd)
    monkeypatch.setattr(winapi, "_post_message",
                        lambda hwnd, msg, wp, lp: state["posts"].append((hwnd, msg, wp, lp)))
    monkeypatch.setattr(winapi, "_scan_code", lambda vk: vk + 10)
    monkeypatch.setattr(winapi, "_get_cursor_pos",
                        lambda: (_ for _ in ()).throw(AssertionError("BackgroundGame must not read OS cursor")))
    monkeypatch.setattr(winapi, "_send",
                        lambda *a: (_ for _ in ()).throw(AssertionError("BackgroundGame must not use SendInput")))

    class FakeClock:
        def __init__(self):
            self.sleeps = []

        def now(self):
            return sum(self.sleeps)

        def sleep(self, s):
            self.sleeps.append(s)

    clock = FakeClock()
    win = GameWindow(0x3c0b20, "梦幻西游 ONLINE - (山东5区[威海卫] - 测试[1])", "MHXYMainFrame", 42, top_rect)
    game = winapi.BackgroundGame(win, clock=clock)
    return game, state, clock


def test_background_window_ok_ignores_foreground_and_rejects_minimized(monkeypatch):
    game, state, _ = _make_bg_game(monkeypatch)
    assert game.window_ok() is True

    state["top_iconic"] = True
    assert game.window_ok() is False
    state["top_iconic"] = False

    state["child_visible"] = False
    assert game.window_ok() is False


def test_background_capture_uses_printwindow(monkeypatch):
    game, _, _ = _make_bg_game(monkeypatch)
    seen = []
    fake_img = np.zeros((CLIENT_SIZE[1], CLIENT_SIZE[0], 3), dtype=np.uint8)
    monkeypatch.setattr(winapi, "capture_client", lambda win, method: (seen.append((win.hwnd, method)), fake_img)[1])
    frame = game.capture()
    assert frame is fake_img
    assert seen == [(0x3c0b20, "printwindow")]


def test_background_move_translates_coords_and_updates_virtual_pointer(monkeypatch):
    game, state, clock = _make_bg_game(monkeypatch)
    with pytest.raises(GameWindowNotReady, match="指针"):
        game.pointer_client()

    game.move_to(500, 400)
    assert game.pointer_client() == (500, 400)
    # top=(100,200), child=(106,257) => delta=(-6, -57) => (494, 343)
    assert state["posts"] == [
        (0x4a09ca, winapi.WM_ACTIVATEAPP, 1, 0),
        (0x4a09ca, winapi.WM_MOUSEMOVE, 0, winapi._make_lparam(494, 343)),
    ]

    state["posts"].clear()
    game.move_path_to(600, 500)
    assert state["posts"][0] == (0x4a09ca, winapi.WM_ACTIVATEAPP, 1, 0)
    moves = state["posts"][1:]
    assert winapi._PATH_MOVES_MIN <= len(moves) <= winapi._PATH_MOVES_MAX
    assert all(msg == winapi.WM_MOUSEMOVE for _, msg, _, _ in moves)
    assert moves[-1] == (0x4a09ca, winapi.WM_MOUSEMOVE, 0, winapi._make_lparam(594, 443))
    assert game.pointer_client() == (600, 500)
    assert len(clock.sleeps) == len(moves)


def test_background_press_and_right_press_and_mid_press_release(monkeypatch):
    game, state, _ = _make_bg_game(monkeypatch)
    game.move_to(300, 250)  # child (294, 193)
    state["posts"].clear()

    game.press()
    expected_lp = winapi._make_lparam(294, 193)
    assert state["posts"] == [
        (0x4a09ca, winapi.WM_ACTIVATEAPP, 1, 0),
        (0x4a09ca, winapi.WM_LBUTTONDOWN, winapi.MK_LBUTTON, expected_lp),
        (0x4a09ca, winapi.WM_LBUTTONUP, 0, expected_lp),
    ]

    state["posts"].clear()
    game.right_press()
    assert state["posts"] == [
        (0x4a09ca, winapi.WM_ACTIVATEAPP, 1, 0),
        (0x4a09ca, winapi.WM_RBUTTONDOWN, winapi.MK_RBUTTON, expected_lp),
        (0x4a09ca, winapi.WM_RBUTTONUP, 0, expected_lp),
    ]

    # Window minimized between down and up: still posts UP, then raises GameWindowNotReady
    state["posts"].clear()
    calls = iter([True, False])
    monkeypatch.setattr(game, "window_ok", lambda: next(calls))
    with pytest.raises(GameWindowNotReady, match="左键已松开"):
        game.press()
    assert state["posts"][-1] == (0x4a09ca, winapi.WM_LBUTTONUP, 0, expected_lp)


def test_background_digits_backspaces_and_tap_keys(monkeypatch):
    game, state, _ = _make_bg_game(monkeypatch)

    with pytest.raises(ValueError):
        game.type_digits("12a")
    assert state["posts"] == []

    game.type_digits("702")
    assert state["posts"][0] == (0x4a09ca, winapi.WM_ACTIVATEAPP, 1, 0)
    key_posts = state["posts"][1:]
    msgs = [m for _, m, _, _ in key_posts]
    # Single-channel WM_KEYDOWN + WM_KEYUP only (no WM_CHAR to avoid double typing!)
    assert msgs == [
        winapi.WM_KEYDOWN, winapi.WM_KEYUP,
        winapi.WM_KEYDOWN, winapi.WM_KEYUP,
        winapi.WM_KEYDOWN, winapi.WM_KEYUP,
    ]
    assert [wp for _, _, wp, _ in key_posts] == [0x37, 0x37, 0x30, 0x30, 0x32, 0x32]

    state["posts"].clear()
    with pytest.raises(ValueError):
        game.press_backspaces(-1)
    game.press_backspaces(2)
    assert state["posts"][0] == (0x4a09ca, winapi.WM_ACTIVATEAPP, 1, 0)
    assert [(m, wp) for _, m, wp, _ in state["posts"][1:]] == [
        (winapi.WM_KEYDOWN, winapi._VK_BACK),
        (winapi.WM_KEYUP, winapi._VK_BACK),
        (winapi.WM_KEYDOWN, winapi._VK_BACK),
        (winapi.WM_KEYUP, winapi._VK_BACK),
    ]

    state["posts"].clear()
    with pytest.raises(ValueError, match="不认识的按键"):
        game.tap_keys(("alt", "q"))
    game.tap_keys(("alt", "e"))
    assert state["posts"][0] == (0x4a09ca, winapi.WM_ACTIVATEAPP, 1, 0)
    assert [(m, wp) for _, m, wp, _ in state["posts"][1:]] == [
        (winapi.WM_SYSKEYDOWN, 0x12),
        (winapi.WM_SYSKEYDOWN, 0x45),
        (winapi.WM_SYSKEYUP, 0x45),
        (winapi.WM_KEYUP, 0x12),
    ]

    state["posts"].clear()
    game.tap_keys(("f9",))
    assert state["posts"][0] == (0x4a09ca, winapi.WM_ACTIVATEAPP, 1, 0)
    assert [(m, wp) for _, m, wp, _ in state["posts"][1:]] == [
        (winapi.WM_KEYDOWN, 0x78),
        (winapi.WM_KEYUP, 0x78),
    ]


def test_background_never_posts_wm_activate_which_steals_focus(monkeypatch):
    """WM_ACTIVATE (0x0006) steals foreground from sibling MHXY windows; only WM_ACTIVATEAPP is safe."""
    game, state, _ = _make_bg_game(monkeypatch)
    game.move_to(418, 310)
    game.move_path_to(420, 310)
    game.press()
    game.type_digits("5")
    game.press_backspaces(1)
    game.tap_keys(("alt", "e"))
    posted_msgs = {msg for _, msg, _, _ in state["posts"]}
    assert winapi.WM_ACTIVATEAPP in posted_msgs
    assert 0x0006 not in posted_msgs  # WM_ACTIVATE must never be sent


def test_background_chat_primitives_are_silent_and_never_activate_or_click(monkeypatch):
    game, state, _ = _make_bg_game(monkeypatch)
    assert game.chat_needs_click is False

    game.clear_chat_text(2)
    assert [(m, wp) for _, m, wp, _ in state["posts"]] == [
        (winapi.WM_KEYDOWN, winapi._VK_END),
        (winapi.WM_KEYUP, winapi._VK_END),
        (winapi.WM_KEYDOWN, winapi._VK_BACK),
        (winapi.WM_KEYUP, winapi._VK_BACK),
        (winapi.WM_KEYDOWN, winapi._VK_BACK),
        (winapi.WM_KEYUP, winapi._VK_BACK),
    ]

    state["posts"].clear()
    game.input_chat_text("#Y测1")
    assert [(m, wp) for _, m, wp, _ in state["posts"]] == [
        (winapi.WM_CHAR, ord("#")),
        (winapi.WM_CHAR, ord("Y")),
        (winapi.WM_CHAR, ord("测")),
        (winapi.WM_CHAR, ord("1")),
    ]

    state["posts"].clear()
    game.submit_chat()
    assert [(m, wp) for _, m, wp, _ in state["posts"]] == [
        (winapi.WM_KEYDOWN, winapi._VK_RETURN),
        (winapi.WM_KEYUP, winapi._VK_RETURN),
    ]


def test_printwindow_buffer_reuses_same_size_and_rebuilds_on_resize_or_error(monkeypatch):
    stats = {"create_dc": 0, "create_bmp": 0, "del_dc": 0, "del_bmp": 0, "pw_ok": True}

    class FakeUser32:
        def GetDC(self, hwnd):
            return 100

        def ReleaseDC(self, hwnd, dc):
            return 1

        def PrintWindow(self, hwnd, dc, flags):
            return 1 if stats["pw_ok"] else 0

    class FakeGdi32:
        def CreateCompatibleDC(self, dc):
            stats["create_dc"] += 1
            return 200 + stats["create_dc"]

        def CreateCompatibleBitmap(self, dc, w, h):
            stats["create_bmp"] += 1
            return 300 + stats["create_bmp"]

        def SelectObject(self, dc, obj):
            return 400

        def DeleteObject(self, obj):
            stats["del_bmp"] += 1
            return 1

        def DeleteDC(self, dc):
            stats["del_dc"] += 1
            return 1

        def GetDIBits(self, dc, bmp, start, lines, buf, bi, usage):
            return lines

    monkeypatch.setattr(winapi, "_user32", FakeUser32())
    monkeypatch.setattr(winapi, "_gdi32", FakeGdi32())
    old_cache = getattr(winapi._PW_LOCAL, "buf", None)
    winapi._PW_LOCAL.buf = None
    try:
        win_a = GameWindow(0x1, "t", "c", 1, Rect(0, 0, 8, 6))
        f1 = winapi._capture_printwindow(win_a)
        f2 = winapi._capture_printwindow(win_a)
        assert f1.shape == (6, 8, 3) and f2.shape == (6, 8, 3)
        assert f1 is not f2
        assert stats["create_dc"] == 1 and stats["create_bmp"] == 1

        # Resizing tears down the old GDI objects and allocates once for the new size.
        win_b = GameWindow(0x1, "t", "c", 1, Rect(0, 0, 10, 4))
        f3 = winapi._capture_printwindow(win_b)
        assert f3.shape == (4, 10, 3)
        assert stats["create_dc"] == 2 and stats["del_dc"] == 1 and stats["del_bmp"] == 1

        # A PrintWindow failure invalidates and cleans up the cached buffer.
        stats["pw_ok"] = False
        with pytest.raises(OSError, match="PrintWindow"):
            winapi._capture_printwindow(win_b)
        assert winapi._PW_LOCAL.buf is None
        assert stats["del_dc"] == 2 and stats["del_bmp"] == 2
    finally:
        cur = getattr(winapi._PW_LOCAL, "buf", None)
        if cur is not None:
            cur.close()
        winapi._PW_LOCAL.buf = old_cache
