"""Background capability probe for 梦幻西游 windows (capture, mouse, hover, keyboard).

Run from an administrator terminal while the game window is NOT minimized and is covered by
another window (for example, this terminal):

    python tools/bg_probe.py

Never touches the real OS cursor, never calls SetForegroundWindow/SendInput, and never clicks
trade/cancel/confirm buttons. Saves screenshots and report.md under probe_out/bg/.
"""
from __future__ import annotations

import argparse
import ctypes
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mhxy_trade import layout, storage_ui, tooltip, ui_state, winapi  # noqa: E402
from mhxy_trade.aiming import SpriteFinder  # noqa: E402
from mhxy_trade.assets import load_assets  # noqa: E402
from mhxy_trade.imaging import save_png  # noqa: E402
from mhxy_trade.layout import CLIENT_SIZE  # noqa: E402
from mhxy_trade.model import Image, Rect  # noqa: E402

CAPTURE_METHODS = ("printwindow_full", "printwindow_client", "bitblt_client")
CLICK_STRATEGIES = ("post_move_click", "post_activate_move_click", "send_move_click")
_METHOD_PRIORITY = {"printwindow_full": 3, "printwindow_client": 2, "bitblt_client": 1}

WM_ACTIVATE = 0x0006
WA_ACTIVE = 1
WM_SETFOCUS = 0x0007
WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
HTCLIENT = 1
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

VK_BACK = 0x08
VK_MENU = 0x12
VK_E = 0x45

SMTO_ABORTIFHUNG = 0x0002
_SEND_TIMEOUT_MS = 500
_SRCCOPY = 0x00CC0020

_win32_ready = False


@dataclass(frozen=True)
class TargetWindow:
    hwnd: int
    cls: str
    title: str
    pid: int
    client: Rect
    is_top: bool
    visible: bool


@dataclass(frozen=True)
class CaptureCheck:
    target_hwnd: int
    target_cls: str
    method: str
    ok: bool
    error: str
    shape: tuple[int, ...] | None
    non_black: bool
    trade_present: bool
    view: str | None
    live_diff_pixels: int


@dataclass(frozen=True)
class TradeProfile:
    name: str
    items_tab: Rect
    summons_tab: Rect
    other_slot0: Rect
    own_silver: Rect
    panel_rect: Rect
    tooltip_zone: Rect
    park_point: tuple[int, int]


DIANKA_PROFILE = TradeProfile(
    name="dianka",
    items_tab=layout.tab_rect("items"),
    summons_tab=layout.tab_rect("summons"),
    other_slot0=layout.slot_rect("other", 0),
    own_silver=layout.silver_rect("own"),
    panel_rect=Rect(110, 125, 250, 260),
    tooltip_zone=layout.tooltip_search_rect(0),
    park_point=layout.park_point(),
)

CHANGWAN_PROFILE = TradeProfile(
    name="changwan",
    items_tab=Rect(536, 300, 90, 24),
    summons_tab=Rect(634, 300, 90, 24),
    other_slot0=Rect(264, 512, 52, 52),
    own_silver=Rect(368, 304, 108, 17),
    panel_rect=Rect(495, 338, 253, 227),
    tooltip_zone=Rect(120, 180, 440, 340),
    park_point=(900, 540),
)

_CHANGWAN_CANCEL_FILL = Rect(640, 594, 65, 17)


@dataclass(frozen=True)
class ClickCheck:
    target_hwnd: int
    target_cls: str
    strategy: str
    outcome: str  # switched | switched_no_return | cursor_moved_only | no_effect | out_of_bounds | error
    before_view: str
    after_view: str | None
    roi_diff_pixels: int
    cursor_tip: tuple[int, int] | None
    foreground_changed: bool
    os_cursor_moved: bool
    detail: str


# ---- pure helpers -------------------------------------------------------------------------------
def make_lparam(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def key_lparam(scan: int, *, up: bool = False, alt: bool = False) -> int:
    val = 1 | ((scan & 0xFF) << 16)
    if alt:
        val |= 1 << 29
    if up:
        val |= (1 << 30) | (1 << 31)
    return val


def to_target_client(point: tuple[int, int], top_client: Rect,
                     target_client: Rect) -> tuple[int, int] | None:
    tx = point[0] + top_client.x - target_client.x
    ty = point[1] + top_client.y - target_client.y
    if 0 <= tx < target_client.w and 0 <= ty < target_client.h:
        return (tx, ty)
    return None


def detect_changwan_trade(frame: Image) -> tuple[bool, str | None]:
    expected = (CLIENT_SIZE[1], CLIENT_SIZE[0], 3)
    if tuple(frame.shape) != expected:
        return False, None
    cancel = _CHANGWAN_CANCEL_FILL.crop(frame)
    mean_r = float(cancel[:, :, 0].mean())
    mean_b = float(cancel[:, :, 2].mean())
    if mean_r < 90.0 or (mean_r - mean_b) < 40.0:
        return False, None
    items_b = float(CHANGWAN_PROFILE.items_tab.crop(frame).mean())
    summons_b = float(CHANGWAN_PROFILE.summons_tab.crop(frame).mean())
    if items_b >= 155.0 and summons_b <= 140.0 and (items_b - summons_b) >= 40.0:
        return True, "items"
    if summons_b >= 155.0 and items_b <= 140.0 and (summons_b - items_b) >= 40.0:
        return True, "summons"
    return False, None


def detect_trade_profile(frame: Image) -> tuple[TradeProfile | None, str | None]:
    expected = (CLIENT_SIZE[1], CLIENT_SIZE[0], 3)
    if tuple(frame.shape) != expected:
        return None, None
    if ui_state.trade_window_present(frame):
        try:
            return DIANKA_PROFILE, ui_state.detect_view(frame)
        except ValueError:
            return DIANKA_PROFILE, None
    cw_ok, cw_view = detect_changwan_trade(frame)
    if cw_ok:
        return CHANGWAN_PROFILE, cw_view
    return None, None


def inspect_frame(frame: Image) -> tuple[bool, bool, str | None]:
    non_black = bool(
        frame.size > 0
        and int(frame.max()) > 0
        and int(frame.max()) != int(frame.min())
    )
    expected = (CLIENT_SIZE[1], CLIENT_SIZE[0], 3)
    if tuple(frame.shape) != expected:
        return non_black, False, None
    profile, view = detect_trade_profile(frame)
    return non_black, profile is not None, view


def diff_pixel_count(a: Image, b: Image) -> int:
    if tuple(a.shape) != tuple(b.shape):
        return -1
    return int(np.count_nonzero(np.any(a != b, axis=-1)))


def roi_around(point: tuple[int, int], pad: int = 80,
               size: tuple[int, int] = CLIENT_SIZE) -> Rect:
    x0 = max(0, point[0] - pad)
    y0 = max(0, point[1] - pad)
    x1 = min(size[0], point[0] + pad)
    y1 = min(size[1], point[1] + pad)
    return Rect(x0, y0, max(0, x1 - x0), max(0, y1 - y0))


def choose_best_capture(checks: Sequence[CaptureCheck],
                        top_hwnd: int | None = None) -> CaptureCheck | None:
    expected = (CLIENT_SIZE[1], CLIENT_SIZE[0], 3)
    usable = [
        c for c in checks
        if c.ok and c.shape == expected and c.non_black
    ]
    if not usable:
        return None

    def rank(c: CaptureCheck) -> tuple[int, int, int, int]:
        return (
            1 if c.trade_present else 0,
            1 if c.live_diff_pixels > 0 else 0,
            _METHOD_PRIORITY.get(c.method, 0),
            1 if (top_hwnd is not None and c.target_hwnd == top_hwnd) else 0,
        )

    return max(usable, key=rank)


def classify_click_probe(
    before_frame: Image,
    after_frame: Image,
    before_view: str,
    target_view: str,
    target_point: tuple[int, int],
    finder: SpriteFinder | None = None,
    profile: TradeProfile | None = None,
) -> tuple[str, str | None, int, tuple[int, int] | None]:
    active_profile = profile or DIANKA_PROFILE
    if active_profile.name == "changwan":
        _, after_view = detect_changwan_trade(after_frame)
    else:
        try:
            after_view = ui_state.detect_view(after_frame)
        except ValueError:
            after_view = None
    roi = roi_around(target_point, pad=80)
    roi_diff = diff_pixel_count(roi.crop(before_frame), roi.crop(after_frame))
    panel_diff = diff_pixel_count(
        active_profile.panel_rect.crop(before_frame),
        active_profile.panel_rect.crop(after_frame),
    )
    tip: tuple[int, int] | None = None
    if finder is not None:
        try:
            hit = finder.find(after_frame, roi)
            if hit is not None:
                tip = (hit[0], hit[1])
        except Exception:  # noqa: BLE001 - diagnostic helper must never fail probe
            tip = None
    if after_view == target_view:
        return ("switched", after_view, roi_diff, tip)
    if tip is not None or roi_diff >= 50 or panel_diff >= 5000:
        return ("cursor_moved_only", after_view, roi_diff, tip)
    return ("no_effect", after_view, roi_diff, tip)


# ---- Win32 helpers (64-bit safe, lazy setup) ----------------------------------------------------
def _setup_win32():
    global _win32_ready
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    if not _win32_ready:
        lresult = getattr(wintypes, "LRESULT", ctypes.c_ssize_t)
        user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]
        user32.EnumChildWindows.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetClientRect.restype = wintypes.BOOL
        user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        user32.ClientToScreen.restype = wintypes.BOOL
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.ReleaseDC.restype = ctypes.c_int
        user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
        user32.PrintWindow.restype = wintypes.BOOL
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
        ]
        user32.SendMessageTimeoutW.restype = lresult
        user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        user32.MapVirtualKeyW.restype = wintypes.UINT

        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.BitBlt.argtypes = [
            wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
        ]
        gdi32.BitBlt.restype = wintypes.BOOL
        gdi32.GetDIBits.argtypes = [
            wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
            ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
        ]
        gdi32.GetDIBits.restype = ctypes.c_int
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.DeleteDC.restype = wintypes.BOOL
        _win32_ready = True
    return user32, gdi32


def _is_iconic(hwnd: int) -> bool:
    user32, _ = _setup_win32()
    return bool(user32.IsIconic(hwnd))


def _foreground_hwnd() -> int:
    user32, _ = _setup_win32()
    return int(user32.GetForegroundWindow() or 0)


def _cursor_pos() -> tuple[int, int] | None:
    user32, _ = _setup_win32()
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return None
    return (int(pt.x), int(pt.y))


def _safe_client_rect(hwnd: int) -> Rect:
    user32, _ = _setup_win32()
    rc = wintypes.RECT()
    pt = wintypes.POINT(0, 0)
    if not user32.GetClientRect(hwnd, ctypes.byref(rc)) or not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        return Rect(0, 0, 0, 0)
    w = max(0, int(rc.right - rc.left))
    h = max(0, int(rc.bottom - rc.top))
    return Rect(int(pt.x), int(pt.y), w, h)


def enum_child_windows(parent_hwnd: int) -> list[TargetWindow]:
    user32, _ = _setup_win32()
    children: list[TargetWindow] = []
    cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @cb_type
    def visit(hwnd, _lparam):
        try:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            cls_buf = ctypes.create_unicode_buffer(256)
            title_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls_buf, len(cls_buf))
            user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
            children.append(TargetWindow(
                hwnd=int(hwnd),
                cls=cls_buf.value,
                title=title_buf.value,
                pid=int(pid.value),
                client=_safe_client_rect(int(hwnd)),
                is_top=False,
                visible=bool(user32.IsWindowVisible(hwnd)),
            ))
        except Exception:  # noqa: BLE001 - never let exceptions cross ctypes callback
            pass
        return True

    user32.EnumChildWindows(parent_hwnd, cb_type_ptr := visit, 0)
    del cb_type_ptr
    return children


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def capture_hwnd(hwnd: int, client: Rect, method: str) -> Image:
    if client.w <= 0 or client.h <= 0:
        raise OSError(f"目标窗口客户区为空（{client.w}x{client.h}）")
    user32, gdi32 = _setup_win32()
    w, h = client.w, client.h
    screen_dc = user32.GetDC(0)
    if not screen_dc:
        raise OSError("GetDC(0) 失败")
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bmp = gdi32.CreateCompatibleBitmap(screen_dc, w, h)
    old = gdi32.SelectObject(mem_dc, bmp)
    src_dc = None
    try:
        if method == "printwindow_full":
            ok = user32.PrintWindow(hwnd, mem_dc, winapi.PW_CLIENTONLY | winapi.PW_RENDERFULLCONTENT)
            if not ok:
                raise OSError("PrintWindow(PW_CLIENTONLY|PW_RENDERFULLCONTENT) 返回 0")
        elif method == "printwindow_client":
            ok = user32.PrintWindow(hwnd, mem_dc, winapi.PW_CLIENTONLY)
            if not ok:
                raise OSError("PrintWindow(PW_CLIENTONLY) 返回 0")
        elif method == "bitblt_client":
            src_dc = user32.GetDC(hwnd)
            if not src_dc:
                raise OSError("GetDC(hwnd) 失败")
            if not gdi32.BitBlt(mem_dc, 0, 0, w, h, src_dc, 0, 0, _SRCCOPY):
                raise OSError("BitBlt 返回 0")
        else:
            raise ValueError(f"未知的截图方式：{method!r}")

        bi = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bi), 0):
            raise OSError("GetDIBits 读取像素失败")
        bgra = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)
        return np.ascontiguousarray(bgra[:, :, 2::-1])
    finally:
        if src_dc:
            user32.ReleaseDC(hwnd, src_dc)
        if old:
            gdi32.SelectObject(mem_dc, old)
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, screen_dc)


def _post(hwnd: int, msg: int, wparam: int, lparam: int) -> None:
    user32, _ = _setup_win32()
    if not user32.PostMessageW(hwnd, msg, wparam, lparam):
        err = ctypes.get_last_error()
        raise OSError(f"PostMessageW(0x{msg:x}) 失败（winerr={err}）")


def _send_timeout(hwnd: int, msg: int, wparam: int, lparam: int) -> None:
    user32, _ = _setup_win32()
    result = ctypes.c_size_t()
    ok = user32.SendMessageTimeoutW(
        hwnd, msg, wparam, lparam, SMTO_ABORTIFHUNG, _SEND_TIMEOUT_MS, ctypes.byref(result),
    )
    if not ok:
        raise OSError(f"SendMessageTimeoutW(0x{msg:x}) 失败或超时")


def _dispatch(strategy: str) -> tuple[Callable[[int, int, int, int], None], bool]:
    if strategy == "post_move_click":
        return _post, False
    if strategy == "post_activate_move_click":
        return _post, True
    if strategy == "send_move_click":
        return _send_timeout, True
    raise ValueError(f"未知的点击策略：{strategy!r}")


def send_bg_move(hwnd: int, x: int, y: int, strategy: str) -> None:
    sender, activate = _dispatch(strategy)
    if activate:
        sender(hwnd, WM_ACTIVATE, WA_ACTIVE, 0)
        sender(hwnd, WM_SETFOCUS, 0, 0)
        sender(hwnd, WM_SETCURSOR, hwnd, make_lparam(HTCLIENT, WM_MOUSEMOVE))
    sender(hwnd, WM_MOUSEMOVE, 0, make_lparam(x, y))


def send_bg_click(hwnd: int, x: int, y: int, strategy: str,
                  sleep_fn: Callable[[float], None] = time.sleep) -> None:
    sender, activate = _dispatch(strategy)
    lp = make_lparam(x, y)
    if activate:
        sender(hwnd, WM_ACTIVATE, WA_ACTIVE, 0)
        sender(hwnd, WM_SETFOCUS, 0, 0)
        sender(hwnd, WM_SETCURSOR, hwnd, make_lparam(HTCLIENT, WM_MOUSEMOVE))
    sender(hwnd, WM_MOUSEMOVE, 0, lp)
    sleep_fn(0.08)
    if activate:
        sender(hwnd, WM_MOUSEACTIVATE, hwnd, make_lparam(HTCLIENT, WM_LBUTTONDOWN))
    sender(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp)
    sleep_fn(0.06)
    sender(hwnd, WM_LBUTTONUP, 0, lp)


def _scan(vk: int) -> int:
    user32, _ = _setup_win32()
    return int(user32.MapVirtualKeyW(vk, 0))


def send_bg_digit_and_backspace(hwnd: int, char: str, *, use_send: bool = False,
                                backspaces: int = 0,
                                sleep_fn: Callable[[float], None] = time.sleep) -> None:
    sender = _send_timeout if use_send else _post
    if char:
        vk = ord(char)
        sc = _scan(vk)
        sender(hwnd, WM_KEYDOWN, vk, key_lparam(sc))
        sender(hwnd, WM_CHAR, vk, key_lparam(sc))
        sleep_fn(0.04)
        sender(hwnd, WM_KEYUP, vk, key_lparam(sc, up=True))
    if backspaces > 0:
        sc_bs = _scan(VK_BACK)
        for _ in range(backspaces):
            sender(hwnd, WM_KEYDOWN, VK_BACK, key_lparam(sc_bs))
            sleep_fn(0.04)
            sender(hwnd, WM_KEYUP, VK_BACK, key_lparam(sc_bs, up=True))
            sleep_fn(0.04)


def send_bg_alt_e(hwnd: int, *, use_send: bool = False,
                  sleep_fn: Callable[[float], None] = time.sleep) -> None:
    sender = _send_timeout if use_send else _post
    sc_alt = _scan(VK_MENU)
    sc_e = _scan(VK_E)
    sender(hwnd, WM_SYSKEYDOWN, VK_MENU, key_lparam(sc_alt, alt=True))
    sleep_fn(0.03)
    sender(hwnd, WM_SYSKEYDOWN, VK_E, key_lparam(sc_e, alt=True))
    sleep_fn(0.06)
    sender(hwnd, WM_SYSKEYUP, VK_E, key_lparam(sc_e, up=True, alt=True))
    sleep_fn(0.03)
    sender(hwnd, WM_KEYUP, VK_MENU, key_lparam(sc_alt, up=True))


# ---- report formatting --------------------------------------------------------------------------
def _write_report(out_dir: Path, lines: list[str]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _emit(lines: list[str], out_dir: Path) -> None:
    _write_report(out_dir, lines)
    print("\n".join(lines))


# ---- main probe pipeline ------------------------------------------------------------------------
def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="探测梦幻西游窗口在后台被遮挡时，截图、鼠标、悬停与键盘消息是否生效。",
    )
    ap.add_argument("--hwnd", type=lambda s: int(s, 0), help="多个游戏窗口时指定顶层句柄（如 0xae16d8）")
    ap.add_argument("--out", default=str(ROOT / "probe_out" / "bg"), help="截图与报告输出目录")
    ap.add_argument("--skip-input", action="store_true", help="只测窗口树和后台截图，不发送消息")
    ap.add_argument("--no-wait", action="store_true", help="跳过按回车确认提示，立即开始探测")
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    wins = winapi.find_game_windows()
    if not wins:
        print("未找到游戏窗口（mhtab.exe / mhmain.exe 的可见顶层窗口）。请先打开游戏窗口。")
        return 1

    lines = [f"# 后台能力探测报告（{datetime.now():%Y-%m-%d %H:%M:%S}）", ""]
    lines.append(f"## 0. 顶层窗口列表（共 {len(wins)} 个）")
    for w in wins:
        lines.append(f"- hwnd=`{w.hwnd:#x}` pid={w.pid} cls=`{w.cls}` title={w.title!r} client={w.client}")
    lines.append("")

    if args.hwnd is not None:
        wins = [w for w in wins if w.hwnd == args.hwnd]
        if not wins:
            print(f"候选窗口中没有句柄 {args.hwnd:#x}。")
            return 1
    else:
        main_wins = [w for w in wins if w.cls == "MHXYMainFrame"]
        if main_wins:
            wins = main_wins
        if len(wins) > 1:
            print("发现多个游戏窗口，请用 --hwnd 指定其中一个：")
            for w in wins:
                print(f"  {w.hwnd:#x}  {w.title}")
            _write_report(out_dir, lines + ["多个候选窗口，请使用 `--hwnd` 指定目标窗口。", ""])
            return 2

    win = wins[0]
    try:
        winapi.check_input_elevation(win.pid)
    except winapi.ElevationMismatch as exc:
        print(str(exc))
        return 2

    if not args.no_wait:
        print("准备探测后台能力（不会抢焦点，也不会点交易/取消/确认框）。请确认：")
        print("  1. 游戏窗口处于还原状态（不要最小化）；")
        print("  2. 游戏里打开一个交易窗口（建议停在“物品”页，对方第 1 格放魔兽要诀/带提示物品，己方银两留空）；")
        print("  3. 用本终端或其他窗口挡住游戏窗口（让游戏处于后台非激活状态）。")
        input("准备好后请按回车开始探测...")

    if _is_iconic(win.hwnd):
        print("游戏窗口当前已最小化，Windows 不会渲染最小化窗口；请还原窗口并仅用其他窗口遮挡后再重试。")
        return 2

    fg_before = _foreground_hwnd()
    in_bg = fg_before != win.hwnd
    lines.append("## 1. 探测前置状态")
    lines.append(f"- 目标顶层窗口：`{win.hwnd:#x}`（{win.title}）")
    lines.append(f"- 前台状态：{'后台被遮挡/非激活（符合探测要求）' if in_bg else '当前游戏仍在最前（建议用终端挡住后再复测）'}（foreground=`{fg_before:#x}`）")
    lines.append("")

    # Stage 1: child window tree
    children = enum_child_windows(win.hwnd)
    lines.append(f"## 2. 子窗口树（共 {len(children)} 个）")
    if not children:
        lines.append("- （无子窗口）")
    else:
        for ch in children:
            lines.append(
                f"- hwnd=`{ch.hwnd:#x}` cls=`{ch.cls}` visible={ch.visible} "
                f"client={ch.client} title={ch.title!r}"
            )
    lines.append("")

    top_target = TargetWindow(
        hwnd=win.hwnd, cls=win.cls, title=win.title, pid=win.pid,
        client=win.client, is_top=True, visible=True,
    )
    large_children = [
        c for c in children
        if c.visible and c.client.w >= 100 and c.client.h >= 100
    ]
    targets = [top_target] + large_children
    wsgame_children = [c for c in large_children if c.cls == "WSGAME"]
    other_children = [c for c in large_children if c.cls != "WSGAME"]
    input_targets = wsgame_children + [top_target] + other_children

    # Stage 2: background capture
    out_dir.mkdir(parents=True, exist_ok=True)
    cap_checks: list[CaptureCheck] = []
    lines.append("## 3. 后台截图探测")
    for tgt in targets:
        for method in CAPTURE_METHODS:
            try:
                f1 = capture_hwnd(tgt.hwnd, tgt.client, method)
                time.sleep(1.0)
                f2 = capture_hwnd(tgt.hwnd, tgt.client, method)
                non_black, trade_present, view = inspect_frame(f1)
                live_diff = diff_pixel_count(f1, f2)
                if non_black:
                    save_png(f1, out_dir / f"cap_{tgt.hwnd:x}_{method}_1.png")
                    save_png(f2, out_dir / f"cap_{tgt.hwnd:x}_{method}_2.png")
                chk = CaptureCheck(
                    target_hwnd=tgt.hwnd, target_cls=tgt.cls, method=method, ok=True, error="",
                    shape=tuple(f1.shape), non_black=non_black, trade_present=trade_present,
                    view=view, live_diff_pixels=live_diff,
                )
                lines.append(
                    f"- `{tgt.hwnd:#x}`（{tgt.cls}）[{method}]：成功 shape={chk.shape} "
                    f"非纯黑/纯色={non_black} 识别交易框={trade_present} 视图={view or '未知'} "
                    f"1秒画面变化像素={live_diff}"
                )
            except Exception as exc:  # noqa: BLE001 - report capture errors per target/method
                chk = CaptureCheck(
                    target_hwnd=tgt.hwnd, target_cls=tgt.cls, method=method, ok=False,
                    error=f"{type(exc).__name__}: {exc}", shape=None, non_black=False,
                    trade_present=False, view=None, live_diff_pixels=-1,
                )
                lines.append(f"- `{tgt.hwnd:#x}`（{tgt.cls}）[{method}]：失败（{chk.error}）")
            cap_checks.append(chk)
    lines.append("")

    best = choose_best_capture(cap_checks, top_hwnd=win.hwnd)
    if best is None:
        lines.append("## 结论")
        lines.append("- **后台截图不可用**：所有窗口和方式均无法在后台获取有效画面。")
        _emit(lines, out_dir)
        return 0

    best_target = next(t for t in targets if t.hwnd == best.target_hwnd)

    def grab_best() -> Image:
        return capture_hwnd(best_target.hwnd, best_target.client, best.method)

    init_profile, init_view = detect_trade_profile(grab_best())
    if init_profile is not None:
        lines.append(f"- 交易界面识别：**{init_profile.name}**（视图：{init_view or '未知'}）")
        lines.append("")

    # Stage 3: background mouse click probe
    click_checks: list[ClickCheck] = []
    winning_click: tuple[TargetWindow, str] | None = None
    lines.append("## 4. 后台鼠标点击探测（测试 物品/召唤兽 页签切换）")
    if args.skip_input:
        lines.append("- 已跳过（`--skip-input`）。")
    elif init_profile is None or init_view not in ("items", "summons"):
        lines.append(
            f"- 已跳过：当前最佳截图未识别到明确的交易窗口或页签"
            f"（profile={init_profile.name if init_profile else None}, view={init_view}）。"
        )
    else:
        finder = SpriteFinder.from_assets()
        for tgt in input_targets:
            for s_idx, strategy in enumerate(CLICK_STRATEGIES):
                before = grab_best()
                cur_profile, cur_view = detect_trade_profile(before)
                active_profile = cur_profile or init_profile
                if cur_view not in ("items", "summons"):
                    cur_view = init_view
                target_view = "summons" if cur_view == "items" else "items"
                top_pt = (
                    active_profile.summons_tab.center()
                    if target_view == "summons"
                    else active_profile.items_tab.center()
                )
                local_pt = to_target_client(top_pt, win.client, tgt.client)
                if local_pt is None:
                    click_checks.append(ClickCheck(
                        tgt.hwnd, tgt.cls, strategy, "out_of_bounds",
                        cur_view, None, 0, None, False, False, "目标坐标超出窗口客户区",
                    ))
                    continue

                fg_0 = _foreground_hwnd()
                pos_0 = _cursor_pos()
                try:
                    send_bg_click(tgt.hwnd, local_pt[0], local_pt[1], strategy)
                    time.sleep(0.35)
                    after = grab_best()
                except Exception as exc:  # noqa: BLE001
                    click_checks.append(ClickCheck(
                        tgt.hwnd, tgt.cls, strategy, "error",
                        cur_view, None, 0, None, False, False, f"{type(exc).__name__}: {exc}",
                    ))
                    lines.append(f"- `{tgt.hwnd:#x}` [{strategy}]：发送失败（{exc}）")
                    continue

                fg_1 = _foreground_hwnd()
                pos_1 = _cursor_pos()
                fg_changed = fg_1 != fg_0
                os_moved = (pos_0 is not None and pos_1 is not None and pos_1 != pos_0)

                outcome, after_view, roi_diff, tip = classify_click_probe(
                    before, after, cur_view, target_view, top_pt,
                    finder=finder, profile=active_profile,
                )
                if s_idx == 0 or outcome != "no_effect":
                    save_png(after, out_dir / f"click_{tgt.hwnd:x}_{strategy}_after.png")

                if outcome == "switched":
                    back_top_pt = (
                        active_profile.items_tab.center()
                        if cur_view == "items"
                        else active_profile.summons_tab.center()
                    )
                    back_pt = to_target_client(back_top_pt, win.client, tgt.client)
                    if back_pt is not None:
                        try:
                            send_bg_click(tgt.hwnd, back_pt[0], back_pt[1], strategy)
                            time.sleep(0.35)
                            back_frame = grab_best()
                            _, back_view = detect_trade_profile(back_frame)
                            if back_view != cur_view:
                                outcome = "switched_no_return"
                        except Exception:  # noqa: BLE001
                            outcome = "switched_no_return"

                chk = ClickCheck(
                    tgt.hwnd, tgt.cls, strategy, outcome, cur_view, after_view,
                    roi_diff, tip, fg_changed, os_moved, "",
                )
                click_checks.append(chk)
                lines.append(
                    f"- `{tgt.hwnd:#x}`（{tgt.cls}）[{strategy}]：结果={outcome} "
                    f"({cur_view}->{after_view or '未知'}) ROI变化像素={roi_diff} "
                    f"游戏光标尖端={tip} 抢焦点={fg_changed} 动物理鼠标={os_moved}"
                )
                if outcome in ("switched", "switched_no_return") and winning_click is None:
                    winning_click = (tgt, strategy)
            if winning_click is not None:
                break
    lines.append("")

    # Stage 4: background hover tooltip probe
    hover_verdict = "未测试"
    lines.append("## 5. 后台悬停提示框探测")
    if args.skip_input:
        lines.append("- 已跳过（`--skip-input`）。")
    elif init_profile is None:
        lines.append("- 已跳过：未检测到交易窗口。")
    else:
        frame = grab_best()
        cur_profile, cur_view = detect_trade_profile(frame)
        active_profile = cur_profile or init_profile
        if cur_view != "items":
            lines.append(f"- 已跳过：当前视图为 `{cur_view}`，需要处于物品页才能测对方第 1 格悬停。")
            hover_verdict = f"跳过（当前非物品页：{cur_view}）"
        else:
            skip_empty = False
            if active_profile.name == "dianka":
                empty_slot = load_assets().empty_slot
                slot0 = active_profile.other_slot0.crop(frame)
                if np.array_equal(slot0, empty_slot):
                    skip_empty = True
            if skip_empty:
                lines.append("- 已跳过：对方物品第 1 格为空，无法测悬停提示框。")
                hover_verdict = "跳过（对方第 1 格为空）"
            else:
                hover_pairs = (
                    [winning_click]
                    if winning_click is not None
                    else [(t, "post_activate_move_click") for t in input_targets[:2]]
                )
                for hover_tgt, hover_strat in hover_pairs:
                    pt = to_target_client(active_profile.other_slot0.center(), win.client, hover_tgt.client)
                    if pt is None:
                        lines.append(f"- 目标 `{hover_tgt.hwnd:#x}`：第 1 格坐标超出目标窗口。")
                        hover_verdict = "越界"
                        continue
                    try:
                        before_hover = grab_best()
                        send_bg_move(hover_tgt.hwnd, pt[0], pt[1], hover_strat)
                        time.sleep(0.45)
                        after_hover = grab_best()
                        save_png(after_hover, out_dir / f"hover_{hover_tgt.hwnd:x}_after.png")
                        tip_diff = diff_pixel_count(
                            active_profile.tooltip_zone.crop(before_hover),
                            active_profile.tooltip_zone.crop(after_hover),
                        )
                        tip_rect = tooltip.find_tooltip(after_hover, 0)
                        any_tip = tooltip.tooltip_visible(after_hover)
                        if active_profile.name == "dianka":
                            hover_verdict = (
                                f"成功弹出提示框（{tip_rect}，提示区变化={tip_diff} 像素）"
                                if tip_rect is not None
                                else f"未弹出第 1 格提示框（tooltip_visible={any_tip}，提示区变化={tip_diff} 像素）"
                            )
                        else:
                            hover_verdict = (
                                f"提示区变化 {tip_diff} 像素"
                                f"（find_tooltip={tip_rect}，tooltip_visible={any_tip}）"
                            )
                        lines.append(f"- 目标 `{hover_tgt.hwnd:#x}`（{hover_tgt.cls}）[{hover_strat}]：{hover_verdict}")
                        park_pt = to_target_client(active_profile.park_point, win.client, hover_tgt.client)
                        if park_pt is not None:
                            send_bg_move(hover_tgt.hwnd, park_pt[0], park_pt[1], hover_strat)
                            time.sleep(0.2)
                    except Exception as exc:  # noqa: BLE001
                        hover_verdict = f"异常（{exc}）"
                        lines.append(f"- 目标 `{hover_tgt.hwnd:#x}` 失败：{exc}")
    lines.append("")

    # Stage 5: background keyboard probe
    kb_silver_verdict = "未测试"
    kb_bag_verdict = "未测试"
    lines.append("## 6. 后台键盘输入探测")
    if args.skip_input:
        lines.append("- 已跳过（`--skip-input`）。")
    else:
        kb_targets = [winning_click[0]] if winning_click is not None else input_targets[:2]
        use_send = (winning_click is not None and winning_click[1] == "send_move_click")
        strat = winning_click[1] if winning_click is not None else "post_activate_move_click"

        if init_profile is not None:
            for t_idx, tgt in enumerate(kb_targets):
                silver_pt = to_target_client(init_profile.own_silver.center(), win.client, tgt.client)
                if silver_pt is None:
                    continue
                before_full = grab_best()
                before_s = init_profile.own_silver.crop(before_full)
                try:
                    send_bg_click(tgt.hwnd, silver_pt[0], silver_pt[1], strat)
                    time.sleep(0.2)
                    send_bg_digit_and_backspace(tgt.hwnd, "1", use_send=use_send)
                    time.sleep(0.25)
                    after_full = grab_best()
                    after_s = init_profile.own_silver.crop(after_full)
                    s_diff = diff_pixel_count(before_s, after_s)
                    if s_diff > 0 or (t_idx == 0 and tgt.cls == "WSGAME"):
                        save_png(after_full, out_dir / f"silver_{tgt.hwnd:x}_after.png")
                    if s_diff > 0:
                        send_bg_digit_and_backspace(tgt.hwnd, "", use_send=use_send, backspaces=2)
                        time.sleep(0.2)
                        restored_s = init_profile.own_silver.crop(grab_best())
                        r_diff = diff_pixel_count(before_s, restored_s)
                        kb_silver_verdict = f"生效（输入'1'变化 {s_diff} 像素，退格后差异 {r_diff} 像素）"
                        lines.append(f"- 银两框 `{tgt.hwnd:#x}`（{tgt.cls}）：{kb_silver_verdict}")
                        break
                    lines.append(f"- 银两框 `{tgt.hwnd:#x}`（{tgt.cls}）：无变化（diff={s_diff}）")
                    kb_silver_verdict = "无反应"
                except Exception as exc:  # noqa: BLE001
                    kb_silver_verdict = f"异常（{exc}）"
                    lines.append(f"- 银两框 `{tgt.hwnd:#x}` 失败：{exc}")

        frame_now = grab_best()
        if storage_ui.bag_window_pos(frame_now) is None:
            trade_open_note = "（当前开着交易窗口，部分客户端在交易中会忽略 Alt+E）" if init_profile is not None else ""
            for t_idx, tgt in enumerate(kb_targets):
                try:
                    send_bg_alt_e(tgt.hwnd, use_send=use_send)
                    time.sleep(0.45)
                    after_bag = grab_best()
                    pos = storage_ui.bag_window_pos(after_bag)
                    bag_diff = diff_pixel_count(frame_now, after_bag)
                    if (t_idx == 0 and tgt.cls == "WSGAME") or pos is not None or bag_diff > 5000:
                        save_png(after_bag, out_dir / f"bag_{tgt.hwnd:x}_after.png")
                    if pos is not None:
                        send_bg_alt_e(tgt.hwnd, use_send=use_send)
                        time.sleep(0.35)
                        kb_bag_verdict = f"生效（Alt+E 成功打开背包于 {pos} 并已关闭恢复）"
                        lines.append(f"- 快捷键 Alt+E `{tgt.hwnd:#x}`（{tgt.cls}）：{kb_bag_verdict}")
                        break
                    lines.append(
                        f"- 快捷键 Alt+E `{tgt.hwnd:#x}`（{tgt.cls}）：未检测到点卡背包标题"
                        f"（整帧变化={bag_diff} 像素）{trade_open_note}"
                    )
                    kb_bag_verdict = f"无反应或未识别（整帧变化={bag_diff} 像素）{trade_open_note}"
                except Exception as exc:  # noqa: BLE001
                    kb_bag_verdict = f"异常（{exc}）"
                    lines.append(f"- 快捷键 Alt+E `{tgt.hwnd:#x}` 失败：{exc}")
        else:
            kb_bag_verdict = "跳过（背包原本已打开）"
            lines.append(f"- 快捷键 Alt+E：{kb_bag_verdict}")
    lines.append("")

    # Summary
    lines.append("## 7. 总结与建议路线")
    lines.append(
        f"- 后台截图：**可用**（最佳：`{best.target_hwnd:#x}` [{best.method}]，"
        f"1秒变化 {best.live_diff_pixels} 像素，识别交易框={best.trade_present}）"
    )
    if click_checks:
        best_click = next(
            (c for c in click_checks if c.outcome in ("switched", "switched_no_return")),
            next((c for c in click_checks if c.outcome == "cursor_moved_only"), click_checks[0]),
        )
        lines.append(
            f"- 后台鼠标点击：`{best_click.outcome}`（目标 `{best_click.target_hwnd:#x}` [{best_click.strategy}]）"
        )
    else:
        lines.append("- 后台鼠标点击：未执行")
    lines.append(f"- 后台悬停提示框：{hover_verdict}")
    lines.append(f"- 后台键盘输入：银两框={kb_silver_verdict}；Alt+E={kb_bag_verdict}")

    _emit(lines, out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
