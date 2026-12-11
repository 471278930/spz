"""Periodic idle-gap shouting: send the latest shout text into the bottom-left chat box.

Runs synchronously inside ``TradeRunner.run_forever``'s idle wait loop, so it never races with an
active trade or storage run.  Every step checks ``stop``, ``game.window_ok()`` and
``not trade_window_present(frame)``; if a trade window opens mid-flow, shouting aborts immediately
without pressing Enter so the trade runner takes over cleanly.

Input channels (verified on live 2026-12-10 probes):
  * Background mode (``chat_needs_click == False``): never clicks the chat box (clicking it pops a
    covered game window to the top of Z-order).  If leftover bright text pixels are visible inside
    the chat box, silently clears them via ``clear_chat_text`` (End + Backspace), then silently
    posts ``input_chat_text`` (``WM_CHAR``) and ``submit_chat`` (``VK_RETURN``).
  * Foreground mode (``chat_needs_click == True``): aims and clicks ``chat_input_rect()`` (with an
    upward-staging fallback near the bottom edge where the 27x27 arrow would clip), clears via
    ``clear_chat_text`` (Ctrl+A + Backspace), pastes via clipboard (``input_chat_text``), submits
    via Enter, and parks the cursor at ``park_point()``.
"""
from __future__ import annotations

import random
import re
import threading
from collections.abc import Callable

from .aiming import AIM_TOL, LOCATE_WAIT_S, OUTCOME_AIMED, OUTCOME_CURSOR_NOT_FOUND, OUTCOME_PRESSED, Aimer, aim
from .clicking import TRAVEL_S
from .config import Config
from .layout import chat_input_rect, park_point
from .model import Clock, Game, Image, Rect
from .ui_state import trade_window_present
from .winapi import GameWindowNotReady

_WHITESPACE_LINES = re.compile(r"[\r\n]+")
_CHAT_INTERIOR_INSET = 3
# Bright text threshold inside the dark chat box interior; a 1x16 blinking caret contributes ~16 px.
_CHAT_BRIGHT_RGB = 140
_CHAT_TEXT_MIN_PIXELS = 30
_MAX_CLEAR_ROUNDS = 6
_CLEAR_BACKSPACES_PER_ROUND = 20
_UPWARD_STAGE_Y = 755


def normalize_shout_text(text: str) -> str:
    """Collapse multi-line text from the sidebar editor into one clean chat line."""
    if not text:
        return ""
    single = _WHITESPACE_LINES.sub(" ", text)
    return " ".join(single.split()).strip()


def has_chat_text(frame: Image, rect: Rect) -> bool:
    """True when the chat input box interior contains visible text (ignoring the blinking caret)."""
    inset = _CHAT_INTERIOR_INSET
    if rect.w <= 2 * inset or rect.h <= 2 * inset:
        return False
    inner = Rect(rect.x + inset, rect.y + inset, rect.w - 2 * inset, rect.h - 2 * inset)
    crop = inner.crop(frame)
    if crop.size == 0:
        return False
    bright = int((crop.max(axis=2) > _CHAT_BRIGHT_RGB).sum())
    return bright > _CHAT_TEXT_MIN_PIXELS


class ShoutScheduler:
    """Fires once immediately upon entering idle, then every ``interval + jitter`` seconds."""

    def __init__(
        self,
        game: Game,
        aimer: Aimer,
        cfg: Config,
        clock: Clock,
        stop: threading.Event,
        *,
        text_provider: Callable[[], str],
        status: Callable[[str], None] | None = None,
        jitter_rng: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.game = game
        self.aimer = aimer
        self.cfg = cfg
        self.clock = clock
        self.stop = stop
        self._text_provider = text_provider
        self._status = status
        self._jitter_rng = jitter_rng
        self._next_due: float | None = None  # None => fire immediately on first idle tick

    def _say(self, text: str) -> None:
        if self._status is not None:
            self._status(text)

    def _next_delay(self) -> float:
        jitter = float(self._jitter_rng(self.cfg.shout_jitter_min_s, self.cfg.shout_jitter_max_s))
        return max(0.0, self.cfg.shout_interval_s + jitter)

    def _idle_frame(self) -> Image | None:
        """Capture and verify we are still idle (not stopped, window ready, no trade window)."""
        if self.stop.is_set() or not self.game.window_ok():
            return None
        try:
            frame = self.game.capture()
        except (GameWindowNotReady, OSError):
            return None
        if trade_window_present(frame):
            return None
        return frame

    def _click_chat_box_foreground(self, rect: Rect) -> bool:
        """Aim and click the chat box in foreground mode, with upward staging if bottom-edge clipped."""
        def guard_capture() -> Image | None:
            return self._idle_frame()

        def guard_move(x: int, y: int) -> bool:
            if self._idle_frame() is None:
                return False
            self.game.move_path_to(x, y)
            return True

        def guard_press() -> bool:
            if self._idle_frame() is None:
                return False
            return self.aimer.press_in_place(self.game)

        if self._idle_frame() is None:
            return False
        self.game.move_to(*park_point())
        self.clock.sleep(TRAVEL_S)
        if not guard_move(*rect.center()):
            return False
        self.clock.sleep(self.cfg.settle_s)
        res = self.aimer.aim_press(
            self.game, rect, capture=guard_capture, move=guard_move, press=guard_press, text_field=True,
        )
        if res.outcome == OUTCOME_PRESSED:
            self.clock.sleep(self.cfg.settle_s)
            return True
        if res.outcome != OUTCOME_CURSOR_NOT_FOUND or not hasattr(self.aimer, "finder"):
            return False

        # Fallback: stage the 27x27 arrow safely above the bottom-edge chat bar, then step down.
        cx, cy = rect.center()
        stage = Rect(cx - 4, _UPWARD_STAGE_Y, 9, 9)
        if not guard_move(*stage.center()):
            return False
        self.clock.sleep(self.cfg.settle_s)
        staged = aim(
            stage, finder=self.aimer.finder, capture=guard_capture, pointer=self.game.pointer_client,
            move=guard_move, sleep=self.clock.sleep, tol=(AIM_TOL, AIM_TOL), text_field=False,
        )
        if staged.outcome != OUTCOME_AIMED or staged.tip is None or staged.pointer is None:
            return False
        dx, dy = cx - staged.tip[0], cy - staged.tip[1]
        if not guard_move(staged.pointer[0] + dx, staged.pointer[1] + dy):
            return False
        self.clock.sleep(LOCATE_WAIT_S)
        if self._idle_frame() is None:
            return False
        self.game.press()
        self.clock.sleep(self.cfg.settle_s)
        return True

    def _clear_leftover_background(self, rect: Rect, initial_frame: Image) -> bool:
        frame = initial_frame
        for _ in range(_MAX_CLEAR_ROUNDS):
            if not has_chat_text(frame, rect):
                return True
            self.game.clear_chat_text(_CLEAR_BACKSPACES_PER_ROUND)
            self.clock.sleep(self.cfg.settle_s)
            frame = self._idle_frame()
            if frame is None:
                return False
        return True

    def maybe_shout(self) -> bool:
        """Send one shout if enabled, due, and safely idle. Returns True when a shout was sent."""
        if not self.cfg.auto_shout:
            return False
        if self.stop.is_set() or not self.game.window_ok():
            return False
        now = self.clock.now()
        if self._next_due is not None and now < self._next_due:
            return False

        text = normalize_shout_text(self._text_provider())
        if not text:
            delay = self._next_delay()
            self._next_due = self.clock.now() + delay
            self._say("定时喊话跳过：当前喊话文本为空。")
            return False

        frame = self._idle_frame()
        if frame is None:
            return False

        rect = chat_input_rect()
        needs_click = bool(getattr(self.game, "chat_needs_click", False))
        try:
            if needs_click:
                if not self._click_chat_box_foreground(rect):
                    return False
                if self._idle_frame() is None:
                    return False
                self.game.clear_chat_text(_CLEAR_BACKSPACES_PER_ROUND)
                self.clock.sleep(self.cfg.settle_s)
            else:
                if not self._clear_leftover_background(rect, frame):
                    return False

            if self._idle_frame() is None:
                return False
            self.game.input_chat_text(text)
            self.clock.sleep(self.cfg.settle_s)

            # Re-verify no trade window opened during typing before pressing Enter.
            if self._idle_frame() is None:
                return False
            self.game.submit_chat()
            self.clock.sleep(self.cfg.settle_s)

            if needs_click and self._idle_frame() is not None:
                self.game.move_to(*park_point())
        except (GameWindowNotReady, OSError) as exc:
            self._say(f"定时喊话中止：{exc}")
            return False

        delay = self._next_delay()
        self._next_due = self.clock.now() + delay
        preview = text if len(text) <= 42 else text[:42] + "…"
        self._say(f"已自动喊话（下次约 {delay:.1f} 秒后）：{preview}")
        return True
