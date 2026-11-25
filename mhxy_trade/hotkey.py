"""Global stop hotkey: parse a hotkey string and listen for it on a dedicated message thread.

``parse_hotkey`` turns ``"ctrl+alt+f12"`` into a ``(modifier_mask, virtual_key)`` pair using
``win32con`` constants.  :class:`StopHotkey` registers that hotkey on its own thread, blocks in a
``GetMessage`` loop, and sets the supplied ``threading.Event`` when the ``WM_HOTKEY`` arrives.  The
message loop is not unit-tested here; Task 13 exercises it against a live Windows session.
"""
from __future__ import annotations

import threading

import pywintypes
import win32api
import win32con
import win32gui

_MODIFIERS: dict[str, int] = {
    "ctrl": win32con.MOD_CONTROL,
    "alt": win32con.MOD_ALT,
    "shift": win32con.MOD_SHIFT,
}


def parse_hotkey(text: str) -> tuple[int, int]:
    """Return ``(modifier_mask, vk_code)`` for e.g. ``"ctrl+alt+f12"`` or ``"shift+q"``.

    Supports any combination of ctrl/alt/shift plus exactly one of f1-f12, a single letter a-z, or a
    single digit 0-9.  Raises ``ValueError`` (with a Chinese message) for anything else.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("热键不能为空")
    raw = text.strip()
    parts = [part.strip() for part in raw.lower().split("+")]

    modifier_mask = 0
    key: str | None = None
    for part in parts:
        if not part:
            raise ValueError(f"热键格式错误（多余的 +）：{text!r}")
        modifier = _MODIFIERS.get(part)
        if modifier is not None:
            if modifier_mask & modifier:
                raise ValueError(f"修饰键重复：{part}")
            modifier_mask |= modifier
            continue
        if key is not None:
            raise ValueError(f"热键只能有一个按键：{text!r}")
        key = part

    if key is None:
        raise ValueError(f"热键缺少按键（如 f9、q 或 1）：{text!r}")
    return modifier_mask, _key_vk(key)


def _key_vk(key: str) -> int:
    if len(key) == 1:
        if "a" <= key <= "z" or "0" <= key <= "9":
            return ord(key.upper())
        raise ValueError(f"不支持的按键：{key!r}（只支持 f1-f12、单个字母或数字）")
    if key.startswith("f") and key[1:].isdigit():
        number = int(key[1:])
        if 1 <= number <= 12:
            return getattr(win32con, f"VK_F{number}")
    raise ValueError(f"不支持的按键：{key!r}（只支持 f1-f12、单个字母或数字）")


class StopHotkey:
    """Register a global hotkey on a background thread; set ``stop`` when it fires."""

    _HOTKEY_ID = 1

    def __init__(self, text: str, stop: threading.Event) -> None:
        self.text = text
        self.stop = stop
        # Parse eagerly so a bad config fails at construction, before any thread exists.
        self.mods, self.vk = parse_hotkey(text)
        self._thread: threading.Thread | None = None
        self._tid: int | None = None
        self._ready = threading.Event()
        self._error: RuntimeError | None = None
        self._closed = False

    def start(self) -> None:
        """Start the listener thread and wait until the hotkey is registered."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="mhxy-stop-hotkey", daemon=True)
        self._thread.start()
        self._ready.wait()
        if self._error is not None:
            raise self._error

    def close(self) -> None:
        """Ask the listener thread to quit, then wait for it (it unregisters in its finally block)."""
        if self._thread is None or self._closed:
            return
        self._closed = True
        if self._tid is not None:
            try:
                win32api.PostThreadMessage(self._tid, win32con.WM_QUIT, 0, 0)
            except pywintypes.error:
                pass  # the thread already left its loop (e.g. the hotkey fired)
        self._thread.join()

    def _run(self) -> None:
        try:
            try:
                result = win32gui.RegisterHotKey(None, self._HOTKEY_ID, self.mods, self.vk)
                if result == 0:  # pywin32 normally raises instead; be robust if it returns FALSE
                    raise RuntimeError(
                        f"注册全局热键 {self.text} 失败（Windows 错误码 {win32api.GetLastError()}）")
            except pywintypes.error as exc:
                code = (getattr(exc, "winerror", None)
                        or (exc.args[0] if exc.args else None)
                        or win32api.GetLastError())
                raise RuntimeError(f"注册全局热键 {self.text} 失败（Windows 错误码 {code}）") from exc
            self._tid = win32api.GetCurrentThreadId()
        except RuntimeError as exc:
            self._error = exc
            self._ready.set()
            return
        self._ready.set()

        try:
            while True:
                # GetMessage returns (ret, (hwnd, message, wParam, lParam, time, pt)); ret is 0 on
                # WM_QUIT and -1 on error, so any non-positive value ends the loop.
                ret, msg = win32gui.GetMessage(None, 0, 0)
                if ret <= 0:
                    break
                if msg[1] == win32con.WM_HOTKEY and msg[2] == self._HOTKEY_ID:
                    self.stop.set()
                    break
        finally:
            try:
                win32gui.UnregisterHotKey(None, self._HOTKEY_ID)
            except pywintypes.error:
                pass
