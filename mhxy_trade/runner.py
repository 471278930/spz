"""Drive one face-to-face trade from "trade window appeared" to completed / rejected / aborted.

Implements design 6.1.  The runner is the only component that types silver and clicks 交易, so it is
built to fail closed: every input is preceded by a stop-event and game-window check, every value that
matters is read back, and any doubt (lost window, unreadable screen, unconfirmed readback) stops all
further input.  All waiting goes through the injected ``Clock``; nothing here sleeps for real.

``run_once`` handles a trade that is already visible; ``run_forever`` waits for trade windows and
calls ``run_once`` until the stop event is set.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Literal, Protocol

from .config import Config
from .decision import decide
from .digits import read_number
from .layout import cancel_button_rect, checkbox_rect, silver_rect, trade_button_rect
from .model import Clock, Game, Image, Rect, TradeReading
from .pricebook import PriceBook
from .reader import ReadError, TradeReader
from .templates import TemplateStore
from .ui_state import checkbox_state, detect_view, trade_window_present

Kind = Literal["completed", "observed", "filled", "rejected", "cancelled", "aborted"]


@dataclass(frozen=True)
class TradeOutcome:
    kind: Kind
    reasons: tuple[str, ...]
    total: int | None


class Logbook(Protocol):
    """What the runner needs from the log: one record per attempt (Task 11 implements it)."""

    def record(self, outcome: TradeOutcome, reading: TradeReading | None,
               frame: Image | None) -> None: ...


class TradeRunner:
    def __init__(self, game: Game, reader: TradeReader, book: PriceBook, store: TemplateStore,
                 cfg: Config, logbook: Logbook, stop: threading.Event, clock: Clock) -> None:
        self.game = game
        self.reader = reader
        self.book = book
        self.store = store
        self.cfg = cfg
        self.logbook = logbook
        self.stop = stop
        self.clock = clock
        self._last_frame: Image | None = None
        self._decision_frame: Image | None = None  # pre-own-input frame the decision was made on

    # ---- entry points ---------------------------------------------------------------------------------------
    def run_once(self) -> TradeOutcome:
        """Handle the trade window that is visible right now, through to its end."""
        self._last_frame = None
        self._decision_frame = None
        if self.stop.is_set():
            return self._finish("aborted", ("STOPPED",), None, None)
        if not self.game.window_ok():
            return self._finish("aborted", ("WINDOW_LOST",), None, None)
        if not trade_window_present(self._capture()):
            return self._finish("aborted", ("NO_WINDOW",), None, None)

        # 1. The other side must tick its box before anything becomes visible.
        stopped = self._wait_confirm()
        if stopped is not None:
            return stopped

        # 2. Read the trade and decide.  A read failure may still leave a live window to cancel.
        try:
            reading = self.reader.read()
        except ReadError:
            return self._handle_read_error()
        decision = decide(reading, self.book, self.cfg)
        if not decision.accept:
            if self.cfg.mode == "observe":
                return self._finish("rejected", decision.reasons, None, reading)
            # The window may have vanished or turned into a popup between reader.read() and this
            # click; the guarded cancel re-captures before any input.
            failed = self._guarded_cancel(reading)
            if failed is not None:
                return failed
            return self._finish("rejected", decision.reasons, None, reading)
        total = decision.total
        if total is None:  # decide() cannot accept without a total; never type from a partial result
            return self._finish("aborted", ("NO_TOTAL",), None, reading)
        if self.cfg.mode == "observe":
            return self._finish("observed", (), total, reading)

        # 3. Type the total into our silver box and prove it reads back.
        if not self._click(silver_rect("own")):
            return self._finish("aborted", ("INPUT_BLOCKED",), None, reading)
        if not self._type(str(total)):
            return self._finish("aborted", ("INPUT_BLOCKED",), None, reading)
        failed = self._verify_silver(total, reading)
        if failed is not None:
            return failed

        # 4. Tick our own confirm box and prove it is ticked.
        if not self._click(checkbox_rect("own", "items")):
            return self._finish("aborted", ("INPUT_BLOCKED",), None, reading)
        failed = self._verify_checkbox(reading)
        if failed is not None:
            return failed

        if self.cfg.mode == "fill":
            return self._finish("filled", (), total, reading)

        # 5. Full auto: click 交易 and wait for the window to close.
        return self._finalize(total, reading)

    def run_forever(self) -> None:
        """Wait for trade windows and run each one until ``stop`` is set."""
        while not self.stop.is_set():
            if not self._wait_for_window():
                return
            self.run_once()

    # ---- steps ----------------------------------------------------------------------------------------------
    def _wait_confirm(self) -> TradeOutcome | None:
        """Wait for the other side to tick.  On timeout cancel (except in observe mode) and give up."""
        deadline = self.clock.now() + self.cfg.wait_confirm_s
        while True:
            if self.stop.is_set():
                return self._finish("aborted", ("STOPPED",), None, None)
            if not self.game.window_ok():
                return self._finish("aborted", ("WINDOW_LOST",), None, None)
            frame = self._capture()
            if not trade_window_present(frame):
                return self._finish("aborted", ("NO_WINDOW",), None, None)
            view = self._view_of(frame)
            if view is None:
                # A screen with the title band but no recognisable view is not a trade window we can
                # act on; in a run_forever loop it must be terminal, not re-entered forever.
                self.stop.set()
                return self._finish("aborted", ("UNKNOWN_VIEW",), None, None)
            if checkbox_state(frame, "other", view) == "checked":
                self._decision_frame = frame
                return None
            if self.clock.now() >= deadline:
                if self.cfg.mode != "observe":
                    failed = self._guarded_cancel(None)
                    if failed is not None:
                        return failed
                return self._finish("cancelled", ("CONFIRM_TIMEOUT",), None, None)
            self.clock.sleep(self._poll())

    def _handle_read_error(self) -> TradeOutcome:
        """R5: cancel a still-live window after a read failure; otherwise abort without clicking.

        Observe mode never clicks 取消, so it reports the failure without touching the window.
        """
        if self.stop.is_set() or not self.game.window_ok():
            return self._finish("aborted", ("READ_ERROR",), None, None)
        frame = self._capture()
        if not trade_window_present(frame):
            return self._finish("aborted", ("READ_ERROR",), None, None)
        if self.cfg.mode == "observe":
            return self._finish("rejected", ("READ_ERROR",), None, None)
        if self._view_of(frame) is None:
            # A popup can leave the title band visible; never click 取消 on an unknown screen.  Keep
            # the popup as the alarm evidence in the log.
            self.stop.set()
            return self._finish("aborted", ("READ_ERROR",), None, None, frame=frame)
        if not self._click(cancel_button_rect()):
            return self._finish("aborted", ("READ_ERROR",), None, None)
        return self._finish("rejected", ("READ_ERROR",), None, None)

    def _verify_silver(self, total: int, reading: TradeReading) -> TradeOutcome | None:
        """Poll the own silver box until it reads ``total``; cancel (reject) on timeout."""
        deadline = self.clock.now() + self.cfg.step_timeout_s
        while True:
            if self.stop.is_set():
                return self._finish("aborted", ("STOPPED",), None, reading)
            if not self.game.window_ok():
                return self._finish("aborted", ("WINDOW_LOST",), None, reading)
            frame = self._capture()
            if not trade_window_present(frame):
                return self._finish("aborted", ("NO_WINDOW",), None, reading)
            read = read_number(silver_rect("own").crop(frame), "silver", self.store)
            if read.kind == "number" and read.value == total:
                return None
            if self.clock.now() >= deadline:
                failed = self._guarded_cancel(reading)
                if failed is not None:
                    return failed
                return self._finish("rejected", ("SILVER_MISMATCH",), None, reading)
            self.clock.sleep(self._poll())

    def _verify_checkbox(self, reading: TradeReading) -> TradeOutcome | None:
        """Poll the own confirm box until it is evidently ticked; cancel (reject) on timeout."""
        deadline = self.clock.now() + self.cfg.step_timeout_s
        while True:
            if self.stop.is_set():
                return self._finish("aborted", ("STOPPED",), None, reading)
            if not self.game.window_ok():
                return self._finish("aborted", ("WINDOW_LOST",), None, reading)
            frame = self._capture()
            if not trade_window_present(frame):
                return self._finish("aborted", ("NO_WINDOW",), None, reading)
            if checkbox_state(frame, "own", "items") == "checked":
                return None
            if self.clock.now() >= deadline:
                failed = self._guarded_cancel(reading)
                if failed is not None:
                    return failed
                return self._finish("rejected", ("CHECKBOX_NOT_CHECKED",), None, reading)
            self.clock.sleep(self._poll())

    def _finalize(self, total: int, reading: TradeReading) -> TradeOutcome:
        """Auto mode: click 交易, then wait for the window to close (design 6.1's post-交易 branch)."""
        if self.stop.is_set():
            return self._finish("aborted", ("STOPPED",), None, reading)
        if not self.game.window_ok():
            return self._finish("aborted", ("WINDOW_LOST",), None, reading)
        if not trade_window_present(self._capture()):
            return self._finish("aborted", ("NO_WINDOW",), None, reading)
        if not self._click(trade_button_rect()):
            return self._finish("aborted", ("INPUT_BLOCKED",), None, reading)

        deadline = self.clock.now() + self.cfg.finalize_timeout_s
        while True:
            if self.stop.is_set():
                return self._finish("aborted", ("STOPPED",), None, reading)
            if not self.game.window_ok():
                return self._finish("aborted", ("WINDOW_LOST",), None, reading)
            frame = self._capture()
            if not trade_window_present(frame):
                return self._finish("completed", (), total, reading)
            if self.clock.now() >= deadline:
                return self._after_finalize_timeout(frame, total, reading)
            self.clock.sleep(self._poll())

    def _after_finalize_timeout(self, frame: Image, total: int,
                                reading: TradeReading) -> TradeOutcome:
        """Still a trade window: cancel and give up.  Any other screen: stop all input, don't click."""
        if self._view_of(frame) is None:
            self.stop.set()
            return self._finish("aborted", ("UNKNOWN_SCREEN",), None, reading, frame=frame)
        failed = self._guarded_cancel(reading)
        if failed is not None:
            return failed
        return self._finish("cancelled", ("FINALIZE_TIMEOUT",), None, reading)

    # ---- run_forever helpers --------------------------------------------------------------------------------
    def _wait_for_window(self) -> bool:
        """Block until a trade window is visible; False once stop is set."""
        while not self.stop.is_set():
            if not self.game.window_ok():
                self.clock.sleep(self._poll())
                continue
            if trade_window_present(self._capture()):
                return True
            self.clock.sleep(self._poll())
        return False

    # ---- primitives -----------------------------------------------------------------------------------------
    def _poll(self) -> float:
        # Config allows settle_s = 0; never busy-spin the timeout loops with a frozen clock.
        return self.cfg.settle_s if self.cfg.settle_s > 0 else 0.001

    def _capture(self) -> Image:
        frame = self.game.capture()
        self._last_frame = frame
        return frame

    def _ready(self) -> bool:
        return not self.stop.is_set() and self.game.window_ok()

    def _click(self, rect: Rect) -> bool:
        if not self._ready():
            return False
        self.game.click(*rect.center())
        self.clock.sleep(self.cfg.settle_s)
        return True

    def _type(self, text: str) -> bool:
        if not self._ready():
            return False
        self.game.type_digits(text)
        self.clock.sleep(self.cfg.settle_s)
        return True

    def _guarded_cancel(self, reading: TradeReading | None) -> TradeOutcome | None:
        """Click 取消 exactly once only after a fresh capture proves a live, detectable window.

        Returns None when the click happened; otherwise the aborted outcome (with no click).  A title
        band with no detectable view is an unknown popup: it is logged as the alarm evidence and
        ``stop`` is set, so a ``run_forever`` loop cannot re-enter it forever.
        """
        if self.stop.is_set():
            return self._finish("aborted", ("STOPPED",), None, reading, frame=self._last_frame)
        if not self.game.window_ok():
            return self._finish("aborted", ("WINDOW_LOST",), None, reading, frame=self._last_frame)
        frame = self._capture()
        if not trade_window_present(frame):
            return self._finish("aborted", ("NO_WINDOW",), None, reading, frame=frame)
        if self._view_of(frame) is None:
            self.stop.set()
            return self._finish("aborted", ("UNKNOWN_SCREEN",), None, reading, frame=frame)
        if not self._click(cancel_button_rect()):
            return self._finish("aborted", ("INPUT_BLOCKED",), None, reading, frame=frame)
        return None

    def _view_of(self, frame: Image) -> str | None:
        try:
            return detect_view(frame)
        except ValueError:
            return None

    def _finish(self, kind: Kind, reasons: tuple[str, ...], total: int | None,
                reading: TradeReading | None, frame: Image | None = None) -> TradeOutcome:
        outcome = TradeOutcome(kind, reasons, total)
        if frame is None:
            # Design 6.5 wants the trade-window screenshot from when the decision was made.  That is
            # the pre-own-input frame captured as soon as the other side's tick was seen; later
            # captures may be the post-typing screen or the closed (black) window after 交易.
            # Callers that have a more relevant screen (an unknown popup) pass it explicitly.
            frame = self._decision_frame if self._decision_frame is not None else self._last_frame
        self.logbook.record(outcome, reading, frame)
        return outcome
