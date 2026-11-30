"""Windows layer: find the game window, capture its client area, send real mouse/keyboard input.

Coordinates passed to LiveGame are client coordinates; GameWindow.client is in screen coordinates.
"""
from __future__ import annotations

import ctypes
import math
import random
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Literal, Protocol

import numpy as np
import win32api
import win32con
from PIL import ImageGrab

from .model import Clock, Image, Rect

GAME_EXES = ("mhtab.exe", "mhmain.exe")
PW_CLIENTONLY = 0x1
PW_RENDERFULLCONTENT = 0x2

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_advapi32 = ctypes.windll.advapi32

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION_CLASS = 20

_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_KEYEVENTF_KEYUP = 0x0002
_VK_BACK = 0x08
_SM_XVIRTUALSCREEN, _SM_YVIRTUALSCREEN, _SM_CXVIRTUALSCREEN, _SM_CYVIRTUALSCREEN = 76, 77, 78, 79

# The game stops registering synthetic clicks that teleport the pointer straight onto the target
# after it has seen repeated automated activity.  A click therefore travels from the current cursor
# position to the target in short interpolated absolute moves with a small pause between them, then
# dwells on the target: the pointer arrives the way a hand would, instead of jumping.
_PATH_MOVES_MIN, _PATH_MOVES_MAX = 6, 10
_PATH_STEP_SLEEP_MIN_S, _PATH_STEP_SLEEP_MAX_S = 0.010, 0.025
_PATH_DWELL_MIN_S, _PATH_DWELL_MAX_S = 0.060, 0.120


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


class CursorWarpError(GameWindowNotReady):
    """The OS cursor would not settle near the requested point, so no click was sent.

    梦幻西游 is reported to warp the OS cursor away from where the program moved it
    (``SetCursorPos``) before the button-down.  A few corrective moves normally defeat that; when the
    residual stays too large the click is refused outright so the caller's verified retry can try a
    neighbouring point instead of clicking somewhere unknown.
    """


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
_advapi32.OpenProcessToken.restype = wintypes.BOOL
_advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                       ctypes.POINTER(wintypes.HANDLE)]
_advapi32.GetTokenInformation.restype = wintypes.BOOL
_advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                          wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]


def _token_elevated(process: int) -> bool | None:
    """Read TokenElevation from an already-open process handle; None when it cannot be read."""
    token = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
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
        return None  # access denied or the process is gone
    try:
        return _token_elevated(handle)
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
            found.append(GameWindow(
                hwnd=int(hwnd),
                title=_text(_user32.GetWindowTextW, hwnd),
                cls=_text(_user32.GetClassNameW, hwnd),
                pid=pid.value,
                client=_client_rect_screen(hwnd),
            ))
        return True

    _user32.EnumWindows(visit, 0)
    return found


def _capture_grab(win: GameWindow) -> Image:
    c = win.client
    im = ImageGrab.grab(bbox=(c.x, c.y, c.x + c.w, c.y + c.h), all_screens=True)
    return np.array(im.convert("RGB"), dtype=np.uint8)


def _capture_printwindow(win: GameWindow) -> Image:
    gdi32 = ctypes.windll.gdi32
    w, h = win.client.w, win.client.h
    screen_dc = _user32.GetDC(0)
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bmp = gdi32.CreateCompatibleBitmap(screen_dc, w, h)
    old = gdi32.SelectObject(mem_dc, bmp)
    try:
        if not _user32.PrintWindow(win.hwnd, mem_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT):
            raise OSError("PrintWindow 截图失败")

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bi), 0):
            raise OSError("GetDIBits 读取截图数据失败")
        bgra = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)
        return np.ascontiguousarray(bgra[:, :, 2::-1])
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        _user32.ReleaseDC(0, screen_dc)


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


def _key(vk: int, up: bool) -> _INPUT:
    i = _INPUT(type=_INPUT_KEYBOARD)
    i.ki = _KEYBDINPUT(vk, 0, _KEYEVENTF_KEYUP if up else 0, 0, 0)
    return i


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


def _offset_exceeds(actual: tuple[int, int], target: tuple[int, int], limit: int) -> bool:
    dx, dy = actual[0] - target[0], actual[1] - target[1]
    return dx * dx + dy * dy > limit * limit


class LiveGame:
    def __init__(self, win: GameWindow, method: str = "grab", clock: Clock | None = None):
        self.win = win
        self.method = method
        # Optional injected clock (tests use it to observe the paced sleeps); without one, real time.
        self._clock = clock
        # Signed residual (actual - intended) of the most recent click's cursor position, in screen
        # pixels.  Exposed for diagnostics; (0, 0) before the first click or when it cannot be read.
        self.last_click_offset: tuple[int, int] = (0, 0)
        # Offset from the requested point at which a verified click last reached its control; the
        # click offset drifts during a session, so click_verified tries this first and updates it.
        # Shared across every control of this game window (see clicking.click_verified).
        self.click_bias: tuple[int, int] = (0, 0)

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

    def _move_point(self, point: tuple[int, int], *, setcursor: bool) -> None:
        if setcursor:
            win32api.SetCursorPos(point)
        else:
            _send(self._abs_move_screen(*point))

    def _travel_to(self, target: tuple[int, int], client: Rect, *, setcursor: bool = False) -> None:
        """Walk the pointer from the current cursor position to ``target`` in a paced path.

        The path is 6-10 interpolated absolute moves (the last one exactly ``target``), each followed
        by a short randomized pause; every point is clamped to the game's client area.  Without a
        readable cursor position it falls back to a single move, since there is nothing to start from.
        """
        start = _get_cursor_pos()
        if start is None:
            self._move_point(target, setcursor=setcursor)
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
            self._move_point(point, setcursor=setcursor)
            self._sleep(random.uniform(_PATH_STEP_SLEEP_MIN_S, _PATH_STEP_SLEEP_MAX_S))

    def move_path_to(self, x: int, y: int) -> None:
        """Move to client (x, y) along the paced interpolated path (used for a fresh park -> target).

        Parking itself can stay a single ``move_to`` jump; this is the travel that must not teleport.
        """
        self._require_ready()
        c = self._client()
        self._travel_to((c.x + x, c.y + y), c)

    def click(self, x: int, y: int) -> None:
        """Move to client (x, y), defeat the game's cursor warp, then press and release the left button.

        The game is reported to keep its drawn/effective mouse position offset from the desktop
        cursor and to warp the OS cursor (``SetCursorPos``) between our absolute move and the
        button-down, so a click can land somewhere other than the requested point.  The pointer is
        first walked to the target in a paced interpolated path (``_travel_to``) and dwells there
        briefly.  After that the real cursor is read back; a residual above 2 px earns a corrective
        move to ``p + (p - actual)`` (which cancels an additive warp), for up to 3 corrections.  The
        final residual is kept in ``last_click_offset``.  When the cursor still cannot be brought
        within 6 px the click is refused without pressing a button; a 2..6 px residual is accepted
        (the cursor is right there, within the control).  Foreground re-checks between the move and
        the down, and between the down and the up, are unchanged, and a loss between down and up
        still releases the button before failing closed.
        """
        self._require_ready()
        c = self._client()
        target = (c.x + x, c.y + y)
        self._travel_to(target, c)
        self._sleep(random.uniform(_PATH_DWELL_MIN_S, _PATH_DWELL_MAX_S))
        actual = _get_cursor_pos()
        corrections = 0
        while actual is not None and _offset_exceeds(actual, target, 2) and corrections < 3:
            # Pre-compensate: if the game adds its own offset to every command, this lands on target.
            _send(self._abs_move_screen(2 * target[0] - actual[0], 2 * target[1] - actual[1]))
            self._sleep(0.05)
            actual = _get_cursor_pos()
            corrections += 1
        if actual is None:
            self.last_click_offset = (0, 0)
        else:
            dx, dy = actual[0] - target[0], actual[1] - target[1]
            self.last_click_offset = (dx, dy)
            if _offset_exceeds(actual, target, 2) and _offset_exceeds(actual, target, 6):
                distance = math.hypot(dx, dy)
                raise CursorWarpError(
                    f"游戏把鼠标指针移到了离目标 {distance:.0f} 像素之外（偏差 {dx},{dy}），"
                    f"校正 {corrections} 次后仍不可靠；为避免点错位置，未点击。")
        # Re-check between the move(s) and the button-down: if the window left the foreground while
        # we were correcting, a down+up would land on whatever is now in front.
        self._require_ready()
        _send(_mouse(_MOUSEEVENTF_LEFTDOWN))
        self._sleep(0.05)
        if not self.window_ok():
            # Never leave the left button held: release it first, then fail closed.
            _send(_mouse(_MOUSEEVENTF_LEFTUP))
            raise GameWindowNotReady(
                "游戏窗口在按下与松开鼠标左键之间离开了最前；"
                "左键已松开，未再发送任何输入")
        _send(_mouse(_MOUSEEVENTF_LEFTUP))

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
        self._sleep(0.05)
        if not self.window_ok():
            # Never leave the left button held: release it first, then fail closed.
            _send(_mouse(_MOUSEEVENTF_LEFTUP))
            raise GameWindowNotReady(
                "游戏窗口在按下与松开鼠标左键之间离开了最前；"
                "左键已松开，未再发送任何输入")
        _send(_mouse(_MOUSEEVENTF_LEFTUP))

    def click_alt(self, x: int, y: int) -> None:
        """Click the same client point through the alternate input channel.

        ``SetCursorPos`` walks the pointer to the target along the same paced interpolated path,
        then ``mouse_event`` presses and releases the left button -- the same sequence the input
        probe found also switches the trade view.  ``click`` (SendInput) is left unchanged; the
        verified click alternates the two because the game does not swallow both in the same way.
        The readiness checks are the same as ``click``: before moving, before pressing, and between
        the press and the release (a window lost then still releases the button before failing
        closed).  The residual cursor position is kept in ``last_click_offset`` for diagnostics.
        """
        self._require_ready()
        c = self._client()
        target = (c.x + x, c.y + y)
        self._travel_to(target, c, setcursor=True)
        self._sleep(random.uniform(_PATH_DWELL_MIN_S, _PATH_DWELL_MAX_S))
        actual = _get_cursor_pos()
        if actual is None:
            self.last_click_offset = (0, 0)
        else:
            self.last_click_offset = (actual[0] - target[0], actual[1] - target[1])
        # Re-check between the move and the button-down: the window may have left the foreground.
        self._require_ready()
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        self._sleep(0.05)
        if not self.window_ok():
            # Never leave the left button held: release it first, then fail closed.
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            raise GameWindowNotReady(
                "游戏窗口在按下与松开鼠标左键之间离开了最前；"
                "左键已松开，未再发送任何输入")
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)

    def type_digits(self, text: str) -> None:
        self.validate_digits(text)
        self._require_ready()
        for ch in text:
            vk = 0x30 + int(ch)
            _send(_key(vk, False))
            time.sleep(0.03)
            _send(_key(vk, True))
            time.sleep(0.03)

    def press_backspaces(self, times: int) -> None:
        """Send ``times`` Backspace presses to clear the focused edit box."""
        if times < 0:
            raise ValueError(f"退格次数不能为负数（收到 {times}）")
        self._require_ready()
        for _ in range(times):
            _send(_key(_VK_BACK, False))
            time.sleep(0.03)
            _send(_key(_VK_BACK, True))
            time.sleep(0.03)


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
