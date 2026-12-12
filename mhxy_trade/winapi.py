"""Windows layer: find the game window, capture its client area, send real mouse/keyboard input.

Coordinates passed to LiveGame are client coordinates; GameWindow.client is in screen coordinates.
"""
from __future__ import annotations

import ctypes
import random
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Literal, Protocol, Sequence

import numpy as np
from PIL import ImageGrab

from .model import Clock, Image, Rect

GAME_EXES = ("mhtab.exe", "mhmain.exe")
_IGNORED_WINDOW_CLASSES = frozenset({"XYWZ_CHAT"})
DEFAULT_SERVER = "默认区服"
PW_CLIENTONLY = 0x1
PW_RENDERFULLCONTENT = 0x2

WM_ACTIVATEAPP = 0x001C
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

_user32 = ctypes.windll.user32
_gdi32 = ctypes.windll.gdi32
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION_CLASS = 20
_ERROR_ACCESS_DENIED = 5

_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_VK_BACK = 0x08
_VK_RETURN = 0x0D
_VK_END = 0x23
# The keys the storage and chat flows tap.
_KEY_NAMES = {
    "alt": 0x12,
    "ctrl": 0x11,
    "a": 0x41,
    "e": 0x45,
    "v": 0x56,
    "f9": 0x78,
    "enter": _VK_RETURN,
    "end": _VK_END,
    "backspace": _VK_BACK,
}
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_CLIPBOARD_LOCK = threading.Lock()
_KEY_HOLD_S = 0.06
_KEY_CHORD_GAP_S = 0.03
_SM_XVIRTUALSCREEN, _SM_YVIRTUALSCREEN, _SM_CXVIRTUALSCREEN, _SM_CYVIRTUALSCREEN = 76, 77, 78, 79

# The pointer travels from its current position to a target in short interpolated absolute moves
# with a small pause between them (``move_path_to``): it arrives the way a hand would, instead of
# jumping.
_PATH_MOVES_MIN, _PATH_MOVES_MAX = 4, 6
_PATH_STEP_SLEEP_MIN_S, _PATH_STEP_SLEEP_MAX_S = 0.008, 0.016


@dataclass(frozen=True)
class GameWindow:
    hwnd: int
    title: str
    cls: str
    pid: int
    client: Rect  # screen coordinates


def set_dpi_aware() -> None:
    """Per-monitor DPI awareness; must run before any window geometry is queried."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (OSError, AttributeError):
        try:
            _user32.SetProcessDPIAware()
        except (OSError, AttributeError):
            pass


def dpi_scale_percent(hwnd: int | None = None) -> int:
    try:
        dpi = _user32.GetDpiForWindow(hwnd) if hwnd else _user32.GetDpiForSystem()
        return round(dpi * 100 / 96)
    except (OSError, AttributeError):
        return 100


def _process_image_name(pid: int) -> str:
    h = _kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        _kernel32.CloseHandle(h)


class GameWindowNotReady(RuntimeError):
    """The game window is gone, hidden, minimized, not in front, or has no usable client area."""


class ElevationMismatch(RuntimeError):
    """The game runs elevated but this process does not, so Windows UIPI drops synthetic input."""


ELEVATION_MISMATCH_MESSAGE = (
    "游戏以管理员身份运行，而本程序不是以管理员身份运行；Windows UIPI 会拦截普通权限进程的"
    "模拟鼠标键盘，点击和输入不会有任何效果。请右键以管理员身份重新打开终端，再运行本程序。"
)


class _TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


# Explicit signatures keep 64-bit handles from being truncated to a C int (the ctypes default).
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_kernel32.GetCurrentProcess.argtypes = []
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
_advapi32.OpenProcessToken.restype = wintypes.BOOL
_advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                       ctypes.POINTER(wintypes.HANDLE)]
_advapi32.GetTokenInformation.restype = wintypes.BOOL
_advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                          wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]

_LRESULT = getattr(wintypes, "LRESULT", ctypes.c_ssize_t)
_user32.IsWindow.restype = wintypes.BOOL
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetForegroundWindow.argtypes = []
_user32.EnumChildWindows.restype = wintypes.BOOL
_user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.MapVirtualKeyW.restype = wintypes.UINT
_user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
_user32.GetDC.restype = wintypes.HDC
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.ReleaseDC.restype = ctypes.c_int
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.PrintWindow.restype = wintypes.BOOL
_user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.argtypes = []
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.argtypes = []
_user32.GetClipboardData.restype = wintypes.HANDLE
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
_user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]

_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
_gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.GetDIBits.restype = ctypes.c_int
_gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
]
_gdi32.DeleteObject.restype = wintypes.BOOL
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteDC.restype = wintypes.BOOL
_gdi32.DeleteDC.argtypes = [wintypes.HDC]


def _token_elevated(process: int, *, infer_denied_as_elevated: bool = False) -> bool | None:
    """Read TokenElevation from an already-open process handle; None when it cannot be read."""
    token = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
        if (infer_denied_as_elevated and ctypes.get_last_error() == _ERROR_ACCESS_DENIED
                and current_process_elevated() is False):
            return True
        return None
    try:
        info = _TOKEN_ELEVATION()
        size = wintypes.DWORD()
        if not _advapi32.GetTokenInformation(token, _TOKEN_ELEVATION_CLASS, ctypes.byref(info),
                                              ctypes.sizeof(info), ctypes.byref(size)):
            return None
        return bool(info.TokenIsElevated)
    finally:
        _kernel32.CloseHandle(token)


def token_elevated(pid: int) -> bool | None:
    """True if process ``pid`` runs elevated, False if not, None if it cannot be determined."""
    try:
        handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except (OSError, AttributeError):
        return None
    if not handle:
        if ctypes.get_last_error() == _ERROR_ACCESS_DENIED and current_process_elevated() is False:
            return True
        return None  # process is gone or another error
    try:
        return _token_elevated(handle, infer_denied_as_elevated=True)
    finally:
        _kernel32.CloseHandle(handle)


def current_process_elevated() -> bool | None:
    """True if this process runs elevated, False if not, None if it cannot be determined.

    ``GetCurrentProcess`` returns a pseudo-handle that must not be closed.
    """
    try:
        return _token_elevated(_kernel32.GetCurrentProcess())
    except (OSError, AttributeError):
        return None


def check_input_elevation(game_pid: int) -> None:
    """Refuse to run when the game is elevated and this process is not (Windows UIPI drops input).

    Returns normally when both sides match, or when either elevation cannot be determined; the
    per-input window guards still protect that case.
    """
    if not token_elevated(game_pid):
        return  # not elevated, or unknown: do not block
    if current_process_elevated() is False:
        raise ElevationMismatch(ELEVATION_MISMATCH_MESSAGE)


def _client_rect_screen(hwnd: int) -> Rect:
    rc = wintypes.RECT()
    pt = wintypes.POINT(0, 0)
    if not _user32.GetClientRect(hwnd, ctypes.byref(rc)) or not _user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        raise GameWindowNotReady("无法读取游戏窗口的客户区位置")
    w, h = rc.right - rc.left, rc.bottom - rc.top
    if w <= 0 or h <= 0:
        raise GameWindowNotReady(f"游戏窗口的客户区为空（{w}x{h}）")
    return Rect(pt.x, pt.y, w, h)


def _text(fn, hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    fn(hwnd, buf, len(buf))
    return buf.value


def parse_window_title(title: str) -> tuple[str, str]:
    """Extract ``(server, role)`` from a 梦幻西游 window title.

    Examples::
        '梦幻西游 ONLINE - (山东5区[威海卫] - 暮雪厶栖鸦[57286309])' -> ('山东5区[威海卫]', '暮雪厶栖鸦[57286309]')
        '梦幻西游 ONLINE - (畅玩服[再续前缘])' -> ('畅玩服[再续前缘]', '')
        '自定义窗口' -> (DEFAULT_SERVER, '自定义窗口')
    """
    text = (title or "").strip()
    if not text:
        return DEFAULT_SERVER, ""
    marker = "- ("
    idx = text.find(marker)
    if idx != -1 and text.endswith(")"):
        inner = text[idx + len(marker):-1].strip()
        if inner:
            if " - " in inner:
                server, role = inner.split(" - ", 1)
                return (server.strip() or DEFAULT_SERVER, role.strip())
            return (inner, "")
    return DEFAULT_SERVER, text


def find_game_windows() -> list[GameWindow]:
    set_dpi_aware()
    found: list[GameWindow] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        if not _user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if _process_image_name(pid.value) in GAME_EXES:
            cls = _text(_user32.GetClassNameW, hwnd)
            if cls in _IGNORED_WINDOW_CLASSES:
                return True
            try:
                client = _client_rect_screen(hwnd)
            except GameWindowNotReady:
                # The game process also owns helper windows with a 0x0 client area.  They are not
                # the game window; skip them and keep enumerating (an exception must never escape
                # this ctypes callback, and a FALSE return would end the scan early).
                return True
            found.append(GameWindow(
                hwnd=int(hwnd),
                title=_text(_user32.GetWindowTextW, hwnd),
                cls=cls,
                pid=pid.value,
                client=client,
            ))
        return True

    _user32.EnumWindows(visit, 0)
    return found


def find_input_child(top_hwnd: int) -> int | None:
    """Return the visible ``WSGAME`` child HWND with a non-empty client area, or None."""
    found: int | None = None
    cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @cb_type
    def visit(hwnd, _lparam):
        nonlocal found
        if found is not None:
            return True
        try:
            if not _user32.IsWindowVisible(hwnd):
                return True
            if _text(_user32.GetClassNameW, hwnd) != "WSGAME":
                return True
            _client_rect_screen(int(hwnd))
            found = int(hwnd)
        except Exception:  # noqa: BLE001 - never let exceptions escape ctypes callback
            pass
        return True

    cb = visit
    _user32.EnumChildWindows(top_hwnd, cb, 0)
    del cb
    return found


def _capture_grab(win: GameWindow) -> Image:
    c = win.client
    im = ImageGrab.grab(bbox=(c.x, c.y, c.x + c.w, c.y + c.h), all_screens=True)
    return np.array(im.convert("RGB"), dtype=np.uint8)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class _PrintWindowBuffer:
    """Per-thread reusable GDI DC + DIB buffer for PrintWindow captures of a given ``(w, h)``."""

    def __init__(self, w: int, h: int) -> None:
        self.w = w
        self.h = h
        self.mem_dc = 0
        self.bmp = 0
        self.old = 0
        screen_dc = _user32.GetDC(0)
        if not screen_dc:
            raise OSError("无法获取屏幕 DC")
        try:
            self.mem_dc = _gdi32.CreateCompatibleDC(screen_dc)
            if not self.mem_dc:
                raise OSError("创建兼容 DC 失败")
            self.bmp = _gdi32.CreateCompatibleBitmap(screen_dc, w, h)
            if not self.bmp:
                raise OSError("创建兼容位图失败")
            self.old = _gdi32.SelectObject(self.mem_dc, self.bmp)
        except BaseException:
            self.close()
            raise
        finally:
            _user32.ReleaseDC(0, screen_dc)
        self.bi = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.buf = ctypes.create_string_buffer(w * h * 4)

    def close(self) -> None:
        if self.mem_dc and self.old:
            try:
                _gdi32.SelectObject(self.mem_dc, self.old)
            except Exception:
                pass
            self.old = 0
        if self.bmp:
            try:
                _gdi32.DeleteObject(self.bmp)
            except Exception:
                pass
            self.bmp = 0
        if self.mem_dc:
            try:
                _gdi32.DeleteDC(self.mem_dc)
            except Exception:
                pass
            self.mem_dc = 0

    def __del__(self) -> None:
        self.close()


_PW_LOCAL = threading.local()


def _capture_printwindow(win: GameWindow) -> Image:
    w, h = win.client.w, win.client.h
    cache: _PrintWindowBuffer | None = getattr(_PW_LOCAL, "buf", None)
    if cache is None or cache.w != w or cache.h != h or not cache.mem_dc or not cache.bmp:
        if cache is not None:
            cache.close()
        cache = _PrintWindowBuffer(w, h)
        _PW_LOCAL.buf = cache
    if not _user32.PrintWindow(win.hwnd, cache.mem_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT):
        cache.close()
        _PW_LOCAL.buf = None
        raise OSError("PrintWindow 截图失败")
    if not _gdi32.GetDIBits(cache.mem_dc, cache.bmp, 0, h, cache.buf, ctypes.byref(cache.bi), 0):
        cache.close()
        _PW_LOCAL.buf = None
        raise OSError("GetDIBits 读取截图数据失败")
    bgra = np.frombuffer(cache.buf, dtype=np.uint8).reshape(h, w, 4)
    return np.ascontiguousarray(bgra[:, :, 2::-1])


def capture_client(win: GameWindow, method: Literal["grab", "printwindow"]) -> Image:
    if method == "grab":
        return _capture_grab(win)
    if method == "printwindow":
        return _capture_printwindow(win)
    raise ValueError(f"未知的截图方式：{method!r}")


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send(*inputs: _INPUT) -> None:
    arr = (_INPUT * len(inputs))(*inputs)
    if _user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT)) != len(inputs):
        raise OSError("发送模拟输入失败（SendInput）")


def _mouse(flags: int, dx: int = 0, dy: int = 0) -> _INPUT:
    i = _INPUT(type=_INPUT_MOUSE)
    i.mi = _MOUSEINPUT(dx, dy, 0, flags, 0, 0)
    return i


def _scan_code(vk: int) -> int:
    try:
        return int(_user32.MapVirtualKeyW(vk, 0))
    except (OSError, AttributeError):
        return 0


def _key(vk: int, up: bool) -> _INPUT:
    i = _INPUT(type=_INPUT_KEYBOARD)
    i.ki = _KEYBDINPUT(vk, _scan_code(vk), _KEYEVENTF_KEYUP if up else 0, 0, 0)
    return i


def _unicode_key(codepoint: int, up: bool) -> _INPUT:
    i = _INPUT(type=_INPUT_KEYBOARD)
    flags = _KEYEVENTF_UNICODE | (_KEYEVENTF_KEYUP if up else 0)
    i.ki = _KEYBDINPUT(0, codepoint & 0xFFFF, flags, 0, 0)
    return i


def _get_clipboard_text() -> str | None:
    if not _user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
        return None
    for _ in range(5):
        if _user32.OpenClipboard(0):
            break
        time.sleep(0.02)
    else:
        return None
    try:
        handle = _user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def _set_clipboard_text(text: str) -> bool:
    raw = (text + "\x00").encode("utf-16-le")
    for _ in range(5):
        if _user32.OpenClipboard(0):
            break
        time.sleep(0.02)
    else:
        return False
    hmem = 0
    try:
        _user32.EmptyClipboard()
        hmem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
        if not hmem:
            return False
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            _kernel32.GlobalFree(hmem)
            hmem = 0
            return False
        try:
            ctypes.memmove(ptr, raw, len(raw))
        finally:
            _kernel32.GlobalUnlock(hmem)
        if not _user32.SetClipboardData(_CF_UNICODETEXT, hmem):
            _kernel32.GlobalFree(hmem)
            hmem = 0
            return False
        hmem = 0  # owned by the OS once SetClipboardData succeeds
        return True
    finally:
        if hmem:
            _kernel32.GlobalFree(hmem)
        _user32.CloseClipboard()


_user32.GetCursorPos.restype = wintypes.BOOL
_user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]


def _get_cursor_pos() -> tuple[int, int] | None:
    """Current OS cursor position in screen coordinates, or None when it cannot be read."""
    pt = wintypes.POINT()
    try:
        if not _user32.GetCursorPos(ctypes.byref(pt)):
            return None
    except (OSError, AttributeError):
        return None
    return (int(pt.x), int(pt.y))


class LiveGame:
    chat_needs_click: bool = True

    def __init__(self, win: GameWindow, method: str = "grab", clock: Clock | None = None):
        self.win = win
        self.method = method
        # Optional injected clock (tests use it to observe the paced sleeps); without one, real time.
        self._clock = clock

    @staticmethod
    def validate_digits(text: str) -> None:
        if not text or any(ch not in "0123456789" for ch in text):
            raise ValueError(f"只允许 0-9 的数字，收到 {text!r}")

    def _client(self) -> Rect:
        return _client_rect_screen(self.win.hwnd)

    def capture(self) -> Image:
        return capture_client(GameWindow(self.win.hwnd, self.win.title, self.win.cls, self.win.pid, self._client()),
                              self.method)  # type: ignore[arg-type]

    def window_ok(self) -> bool:
        h = self.win.hwnd
        return bool(_user32.IsWindow(h) and _user32.IsWindowVisible(h)
                    and not _user32.IsIconic(h) and _user32.GetForegroundWindow() == h)

    def _require_ready(self) -> None:
        if not self.window_ok():
            raise GameWindowNotReady("游戏窗口不可见或不在最前，未发送任何输入")

    def _abs_move(self, x: int, y: int) -> _INPUT:
        c = self._client()
        return self._abs_move_screen(c.x + x, c.y + y)

    def _abs_move_screen(self, sx: int, sy: int) -> _INPUT:
        vx, vy = _user32.GetSystemMetrics(_SM_XVIRTUALSCREEN), _user32.GetSystemMetrics(_SM_YVIRTUALSCREEN)
        vw, vh = _user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN), _user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN)
        nx = ((sx - vx) * 65536 + vw // 2) // vw
        ny = ((sy - vy) * 65536 + vh // 2) // vh
        return _mouse(_MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK, nx, ny)

    def move_to(self, x: int, y: int) -> None:
        self._require_ready()
        _send(self._abs_move(x, y))

    def _sleep(self, seconds: float) -> None:
        (self._clock.sleep if self._clock is not None else time.sleep)(seconds)

    def _move_point(self, point: tuple[int, int]) -> None:
        _send(self._abs_move_screen(*point))

    def _travel_to(self, target: tuple[int, int], client: Rect) -> None:
        """Walk the pointer from the current cursor position to ``target`` in a paced path.

        The path is 6-10 interpolated absolute moves (the last one exactly ``target``), each followed
        by a short randomized pause; every point is clamped to the game's client area.  Without a
        readable cursor position it falls back to a single move, since there is nothing to start from.
        """
        start = _get_cursor_pos()
        if start is None:
            self._move_point(target)
            return
        steps = random.randint(_PATH_MOVES_MIN, _PATH_MOVES_MAX)
        max_x, max_y = client.x + client.w - 1, client.y + client.h - 1
        for i in range(1, steps + 1):
            if i == steps:
                point = target
            else:
                fraction = i / steps
                point = (round(start[0] + (target[0] - start[0]) * fraction),
                         round(start[1] + (target[1] - start[1]) * fraction))
            point = (min(max(point[0], client.x), max_x), min(max(point[1], client.y), max_y))
            self._require_ready()
            self._move_point(point)
            self._sleep(random.uniform(_PATH_STEP_SLEEP_MIN_S, _PATH_STEP_SLEEP_MAX_S))

    def move_path_to(self, x: int, y: int) -> None:
        """Move to client (x, y) along the paced interpolated path (used for a fresh park -> target).

        Parking itself can stay a single ``move_to`` jump; this is the travel that must not teleport.
        """
        self._require_ready()
        c = self._client()
        self._travel_to((c.x + x, c.y + y), c)

    def pointer_client(self) -> tuple[int, int]:
        """The OS pointer in client coordinates (``GetCursorPos`` minus the client origin)."""
        pos = _get_cursor_pos()
        if pos is None:
            raise GameWindowNotReady("读不到系统指针位置")
        c = self._client()
        return (pos[0] - c.x, pos[1] - c.y)

    def press(self) -> None:
        """Press and release the left button right where the pointer is, without moving it.

        The aimed click measures the game's cursor sprite and steers the pointer first; this is the
        press that must follow without any further movement.  The guards are ``click``'s: ready
        before the down, and a window lost between down and up still releases the button before
        failing closed.
        """
        self._require_ready()
        _send(_mouse(_MOUSEEVENTF_LEFTDOWN))
        try:
            self._sleep(0.05)
            still_ok = self.window_ok()
        finally:
            # Never leave the left button held, even on KeyboardInterrupt or a lost foreground.
            _send(_mouse(_MOUSEEVENTF_LEFTUP))
        if not still_ok:
            raise GameWindowNotReady(
                "游戏窗口在按下与松开鼠标左键之间离开了最前；"
                "左键已松开，未再发送任何输入")

    def right_press(self) -> None:
        """Press and release the right button where the pointer is, with the same guards as ``press``.

        Used by the storage flow to deposit an item with one right click; like the left press, it
        must not move the pointer (the aim has already steered the game's cursor tip onto the slot).
        """
        self._require_ready()
        _send(_mouse(_MOUSEEVENTF_RIGHTDOWN))
        try:
            self._sleep(0.05)
            still_ok = self.window_ok()
        finally:
            _send(_mouse(_MOUSEEVENTF_RIGHTUP))
        if not still_ok:
            raise GameWindowNotReady(
                "游戏窗口在按下与松开鼠标右键之间离开了最前；"
                "右键已松开，未再发送任何输入")

    def tap_key(self, name: str) -> None:
        """Press and release one named key (``alt`` / ``e`` / ``f9``)."""
        self.tap_keys((name,))

    def tap_keys(self, keys: Sequence[str]) -> None:
        """Press ``keys`` in order, hold briefly, then release them in reverse order.

        Used for Alt+E (open/close the bag) and F9 (hide players).  Unknown names are rejected
        before anything is sent.  If the window leaves the foreground while the keys are held, every
        key is released first and then the call fails closed, so no key is left stuck down.
        """
        vks = []
        for name in keys:
            vk = _KEY_NAMES.get(name)
            if vk is None:
                raise ValueError(f"不认识的按键：{name!r}（只支持 {', '.join(_KEY_NAMES)}）")
            vks.append(vk)
        if not vks:
            return
        self._require_ready()
        pressed: list[int] = []
        try:
            for idx, vk in enumerate(vks):
                if idx > 0:
                    self._sleep(_KEY_CHORD_GAP_S)
                _send(_key(vk, False))
                pressed.append(vk)
            self._sleep(_KEY_HOLD_S)
            if not self.window_ok():
                raise GameWindowNotReady(
                    "游戏窗口在按键按下与松开之间离开了最前；"
                    "按键已全部松开，未再发送任何输入")
        finally:
            for idx, vk in enumerate(reversed(pressed)):
                if idx > 0:
                    self._sleep(_KEY_CHORD_GAP_S)
                _send(_key(vk, True))

    def type_digits(self, text: str) -> None:
        self.validate_digits(text)
        self._require_ready()
        for ch in text:
            self._require_ready()
            vk = 0x30 + int(ch)
            _send(_key(vk, False))
            try:
                self._sleep(0.02)
            finally:
                _send(_key(vk, True))
            self._sleep(0.02)

    def press_backspaces(self, times: int) -> None:
        """Send ``times`` Backspace presses to clear the focused edit box."""
        if times < 0:
            raise ValueError(f"退格次数不能为负数（收到 {times}）")
        self._require_ready()
        for _ in range(times):
            self._require_ready()
            _send(_key(_VK_BACK, False))
            try:
                self._sleep(0.03)
            finally:
                _send(_key(_VK_BACK, True))
            self._sleep(0.03)

    def clear_chat_text(self, times: int = 20) -> None:
        """Select all and delete in the foreground chat input box."""
        if times < 0:
            raise ValueError(f"退格次数不能为负数（收到 {times}）")
        self.tap_keys(("ctrl", "a"))
        self._sleep(0.03)
        self.tap_key("backspace")

    def input_chat_text(self, text: str) -> None:
        """Paste ``text`` into the foreground chat box via clipboard (restoring previous clipboard);
        fall back to ``KEYEVENTF_UNICODE`` if the clipboard cannot be opened."""
        if not text:
            return
        self._require_ready()
        with _CLIPBOARD_LOCK:
            previous = _get_clipboard_text()
            if _set_clipboard_text(text):
                try:
                    self._sleep(0.03)
                    self.tap_keys(("ctrl", "v"))
                    self._sleep(0.05)
                finally:
                    if previous is not None:
                        _set_clipboard_text(previous)
                return
        # Clipboard unavailable: send Unicode characters directly.
        for ch in text:
            self._require_ready()
            raw = ch.encode("utf-16-le")
            for idx in range(0, len(raw), 2):
                code = int.from_bytes(raw[idx:idx + 2], "little")
                _send(_unicode_key(code, False))
                try:
                    self._sleep(0.015)
                finally:
                    _send(_unicode_key(code, True))
            self._sleep(0.015)

    def submit_chat(self) -> None:
        """Press Enter in the foreground chat input box."""
        self.tap_key("enter")


def _make_lparam(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def _key_lparam(scan: int, *, up: bool = False, alt: bool = False) -> int:
    val = 1 | ((scan & 0xFF) << 16)
    if alt:
        val |= 1 << 29
    if up:
        val |= (1 << 30) | (1 << 31)
    return val


def _post_message(hwnd: int, msg: int, wparam: int, lparam: int) -> None:
    if not _user32.PostMessageW(hwnd, msg, wparam, lparam):
        raise OSError(f"后台发送窗口消息失败（PostMessageW 0x{msg:x}）")


class BackgroundGame:
    """Control one game window in the background via PrintWindow + PostMessageW to its WSGAME child.

    Coordinates accepted by all methods are top-level client coordinates (``1036x831``). Mouse moves
    and clicks are translated into the ``WSGAME`` child's client coordinates and posted without
    moving the physical OS pointer or stealing foreground focus.
    """
    chat_needs_click: bool = False

    def __init__(self, win: GameWindow, method: str = "printwindow",
                 clock: Clock | None = None, input_hwnd: int | None = None):
        self.win = win
        self.method = method
        self._clock = clock
        self._input_hwnd: int | None = input_hwnd if input_hwnd is not None else find_input_child(win.hwnd)
        self._pointer: tuple[int, int] | None = None

    @staticmethod
    def validate_digits(text: str) -> None:
        LiveGame.validate_digits(text)

    def _client(self) -> Rect:
        return _client_rect_screen(self.win.hwnd)

    def _sleep(self, seconds: float) -> None:
        (self._clock.sleep if self._clock is not None else time.sleep)(seconds)

    def _resolve_input_hwnd(self) -> int:
        if self._input_hwnd is None or not _user32.IsWindow(self._input_hwnd):
            self._input_hwnd = find_input_child(self.win.hwnd)
        if self._input_hwnd is None or not _user32.IsWindow(self._input_hwnd) or not _user32.IsWindowVisible(self._input_hwnd):
            raise GameWindowNotReady("找不到可见的游戏画面子窗口（WSGAME），无法发送后台输入")
        return self._input_hwnd

    def window_ok(self) -> bool:
        h = self.win.hwnd
        if not (_user32.IsWindow(h) and _user32.IsWindowVisible(h) and not _user32.IsIconic(h)):
            return False
        try:
            self._client()
            if self._input_hwnd is None or not _user32.IsWindow(self._input_hwnd):
                self._input_hwnd = find_input_child(h)
            if self._input_hwnd is None:
                return False
            if not (_user32.IsWindow(self._input_hwnd) and _user32.IsWindowVisible(self._input_hwnd)):
                return False
            _client_rect_screen(self._input_hwnd)
        except GameWindowNotReady:
            return False
        return True

    def _require_ready(self) -> None:
        if not self.window_ok():
            raise GameWindowNotReady("游戏窗口不可用或已最小化，未发送任何后台输入")

    def capture(self) -> Image:
        win = GameWindow(self.win.hwnd, self.win.title, self.win.cls, self.win.pid, self._client())
        return capture_client(win, self.method)  # type: ignore[arg-type]

    def _to_input_coords(self, x: int, y: int) -> tuple[int, int, int]:
        child = self._resolve_input_hwnd()
        top_c = self._client()
        child_c = _client_rect_screen(child)
        return child, int(x) + top_c.x - child_c.x, int(y) + top_c.y - child_c.y

    @staticmethod
    def _ensure_bg_active(child: int) -> None:
        """Keep ``WSGAME`` internally active for background text-field I-beam & key handling.

        Live 2026-12-10 probe (``bg-msg-20261210-090934.txt``): when a sibling game window owns
        foreground, an inactive ``WSGAME`` draws the blue arrow on plain controls but draws neither
        arrow nor I-beam over ``silver_rect('own')``.  ``WM_ACTIVATE`` (0x0006) steals foreground
        focus from sibling game windows, whereas ``WM_ACTIVATEAPP(1, 0)`` restores I-beam rendering
        without changing OS foreground or Z-order.
        """
        _post_message(child, WM_ACTIVATEAPP, 1, 0)

    def move_to(self, x: int, y: int) -> None:
        self._require_ready()
        child, tx, ty = self._to_input_coords(x, y)
        self._ensure_bg_active(child)
        _post_message(child, WM_MOUSEMOVE, 0, _make_lparam(tx, ty))
        self._pointer = (int(x), int(y))

    def move_path_to(self, x: int, y: int) -> None:
        self._require_ready()
        c = self._client()
        target = (min(max(int(x), 0), c.w - 1), min(max(int(y), 0), c.h - 1))
        if self._pointer is None:
            self.move_to(*target)
            return
        start = self._pointer
        steps = random.randint(_PATH_MOVES_MIN, _PATH_MOVES_MAX)
        child = self._resolve_input_hwnd()
        child_c = _client_rect_screen(child)
        self._ensure_bg_active(child)
        for i in range(1, steps + 1):
            if i == steps:
                pt = target
            else:
                frac = i / steps
                pt = (
                    min(max(round(start[0] + (target[0] - start[0]) * frac), 0), c.w - 1),
                    min(max(round(start[1] + (target[1] - start[1]) * frac), 0), c.h - 1),
                )
            _post_message(child, WM_MOUSEMOVE, 0, _make_lparam(pt[0] + c.x - child_c.x, pt[1] + c.y - child_c.y))
            self._pointer = pt
            self._sleep(random.uniform(_PATH_STEP_SLEEP_MIN_S, _PATH_STEP_SLEEP_MAX_S))

    def pointer_client(self) -> tuple[int, int]:
        if self._pointer is None:
            raise GameWindowNotReady("后台虚拟指针尚未初始化")
        return self._pointer

    def _press_button(self, down_msg: int, down_wparam: int, up_msg: int, label: str) -> None:
        self._require_ready()
        if self._pointer is None:
            raise GameWindowNotReady("后台虚拟指针尚未初始化")
        child, tx, ty = self._to_input_coords(*self._pointer)
        lp = _make_lparam(tx, ty)
        self._ensure_bg_active(child)
        _post_message(child, down_msg, down_wparam, lp)
        try:
            self._sleep(0.05)
            still_ok = self.window_ok()
        finally:
            try:
                _post_message(child, up_msg, 0, lp)
            except OSError:
                pass
        if not still_ok:
            raise GameWindowNotReady(f"游戏窗口在按下与松开鼠标{label}之间不可用；{label}已松开，未再发送任何输入")

    def press(self) -> None:
        self._press_button(WM_LBUTTONDOWN, MK_LBUTTON, WM_LBUTTONUP, "左键")

    def right_press(self) -> None:
        self._press_button(WM_RBUTTONDOWN, MK_RBUTTON, WM_RBUTTONUP, "右键")

    def tap_key(self, name: str) -> None:
        self.tap_keys((name,))

    def tap_keys(self, keys: Sequence[str]) -> None:
        vks: list[tuple[str, int]] = []
        for name in keys:
            vk = _KEY_NAMES.get(name)
            if vk is None:
                raise ValueError(f"不认识的按键：{name!r}（只支持 {', '.join(_KEY_NAMES)}）")
            vks.append((name, vk))
        if not vks:
            return
        self._require_ready()
        child = self._resolve_input_hwnd()
        self._ensure_bg_active(child)
        pressed: list[tuple[str, int, bool]] = []
        alt_held = False
        try:
            for idx, (name, vk) in enumerate(vks):
                if idx > 0:
                    self._sleep(_KEY_CHORD_GAP_S)
                if name == "alt":
                    alt_held = True
                use_sys = alt_held
                msg = WM_SYSKEYDOWN if use_sys else WM_KEYDOWN
                _post_message(child, msg, vk, _key_lparam(_scan_code(vk), alt=use_sys))
                pressed.append((name, vk, use_sys))
            self._sleep(_KEY_HOLD_S)
            if not self.window_ok():
                raise GameWindowNotReady("游戏窗口在按键按下与松开之间不可用；按键已全部松开，未再发送任何输入")
        finally:
            for idx, (name, vk, was_sys) in enumerate(reversed(pressed)):
                if idx > 0:
                    self._sleep(_KEY_CHORD_GAP_S)
                if name == "alt":
                    msg = WM_KEYUP
                    alt_bit = False
                else:
                    msg = WM_SYSKEYUP if was_sys else WM_KEYUP
                    alt_bit = was_sys
                _post_message(child, msg, vk, _key_lparam(_scan_code(vk), up=True, alt=alt_bit))

    def type_digits(self, text: str) -> None:
        self.validate_digits(text)
        self._require_ready()
        child = self._resolve_input_hwnd()
        self._ensure_bg_active(child)
        for ch in text:
            vk = 0x30 + int(ch)
            sc = _scan_code(vk)
            _post_message(child, WM_KEYDOWN, vk, _key_lparam(sc))
            self._sleep(0.02)
            _post_message(child, WM_KEYUP, vk, _key_lparam(sc, up=True))
            self._sleep(0.02)

    def press_backspaces(self, times: int) -> None:
        if times < 0:
            raise ValueError(f"退格次数不能为负数（收到 {times}）")
        self._require_ready()
        child = self._resolve_input_hwnd()
        self._ensure_bg_active(child)
        sc = _scan_code(_VK_BACK)
        for _ in range(times):
            _post_message(child, WM_KEYDOWN, _VK_BACK, _key_lparam(sc))
            self._sleep(0.03)
            _post_message(child, WM_KEYUP, _VK_BACK, _key_lparam(sc, up=True))
            self._sleep(0.03)

    def clear_chat_text(self, times: int = 20) -> None:
        """Silently clear leftover chat input with End + Backspace (no WM_ACTIVATEAPP, no click)."""
        if times < 0:
            raise ValueError(f"退格次数不能为负数（收到 {times}）")
        self._require_ready()
        child = self._resolve_input_hwnd()
        end_sc = _scan_code(_VK_END)
        _post_message(child, WM_KEYDOWN, _VK_END, _key_lparam(end_sc))
        self._sleep(0.02)
        _post_message(child, WM_KEYUP, _VK_END, _key_lparam(end_sc, up=True))
        self._sleep(0.02)
        back_sc = _scan_code(_VK_BACK)
        for _ in range(times):
            if not self.window_ok():
                raise GameWindowNotReady("游戏窗口不可用或已最小化，未继续清空聊天框")
            _post_message(child, WM_KEYDOWN, _VK_BACK, _key_lparam(back_sc))
            self._sleep(0.015)
            _post_message(child, WM_KEYUP, _VK_BACK, _key_lparam(back_sc, up=True))
            self._sleep(0.015)

    def input_chat_text(self, text: str) -> None:
        """Silently write ``text`` into the covered chat box via WM_CHAR (no click, no Z-order pop).

        Live 2026-12-10 probes proved clipboard paste fails in background and clicking the chat box
        pops the covered game window to the top, whereas pure ``PostMessageW(WSGAME, WM_CHAR)``
        writes Chinese and ASCII cleanly without stealing focus or changing Z-order.
        """
        if not text:
            return
        self._require_ready()
        child = self._resolve_input_hwnd()
        for ch in text:
            if not self.window_ok():
                raise GameWindowNotReady("游戏窗口不可用或已最小化，未继续输入喊话文本")
            _post_message(child, WM_CHAR, ord(ch), 1)
            self._sleep(0.015)

    def submit_chat(self) -> None:
        """Silently press Enter in the covered chat box (no WM_ACTIVATEAPP, no Z-order pop)."""
        self._require_ready()
        child = self._resolve_input_hwnd()
        sc = _scan_code(_VK_RETURN)
        _post_message(child, WM_KEYDOWN, _VK_RETURN, _key_lparam(sc))
        self._sleep(0.04)
        _post_message(child, WM_KEYUP, _VK_RETURN, _key_lparam(sc, up=True))
        self._sleep(0.03)


_FOREGROUND_POLL_S = 0.2


class _ForegroundCheckable(Protocol):
    def window_ok(self) -> bool: ...


def foreground_hint(timeout_s: float) -> str:
    """The Chinese instruction shown once while waiting for the game to come to the front."""
    return f"请在 {timeout_s:g} 秒内点击游戏窗口，让游戏位于最前；程序会在游戏窗口位于最前时继续。"


def wait_for_foreground(win: _ForegroundCheckable, timeout_s: float, clock: Clock | None = None,
                        on_wait: Callable[[], None] | None = None,
                        is_stopped: Callable[[], bool] | None = None) -> bool:
    """Wait until ``win.window_ok()`` is true, polling every 0.2 s, up to ``timeout_s``.

    The caller starts the CLI from a terminal, so the terminal owns the foreground and the game is
    not ready for input until the operator clicks it.  ``on_wait`` is called once, the first time the
    window is not ready, so the instruction is printed a single time; it is not called when the
    window is already in front.  ``clock`` is the injected clock (``now``/``sleep``); without one,
    real time is used.  ``is_stopped`` (normally the stop event's ``is_set``) lets the stop hotkey
    cancel the wait: it is checked first on every poll and returns False as soon as it is true.
    Returns True when ready, False on timeout or cancellation.
    """
    now = clock.now if clock is not None else time.monotonic
    sleep = clock.sleep if clock is not None else time.sleep
    deadline = now() + timeout_s
    told = False
    while True:
        if is_stopped is not None and is_stopped():
            return False
        if win.window_ok():
            return True
        if not told:
            if on_wait is not None:
                on_wait()
            told = True
        if now() >= deadline:
            return False
        sleep(_FOREGROUND_POLL_S)
