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
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal, Protocol

from .aiming import (AIM_CLICK_ATTEMPTS, OUTCOME_PRESSED, OUTCOME_REFUSED, Aimer, all_cursor_lost,
                     describe_aim_attempts)
from .clicking import RETRY_SETTLE_S, TRAVEL_S, click_verified
from .config import Config
from .decision import decide
from .digits import read_number
from .imaging import save_png
from .layout import (cancel_button_rect, checkbox_rect, neutral_rect, park_point, silver_rect,
                     trade_button_rect)
from .model import Clock, Game, Image, Rect, TradeReading
from .pricebook import PriceBook
from .reader import TRADE_WINDOW_SAMPLES, AimCursorLost, ReadError, TradeReader
from .server import set_server
from .templates import TemplateStore
from .ui_state import (checkbox_state, detect_view, other_offer_matches, other_offer_snapshot,
                       own_items_empty, trade_button_state, trade_window_present)

Kind = Literal["completed", "observed", "filled", "rejected", "cancelled", "aborted"]

# Reasons the input guard can return; they abort exactly like a refused input.
_GUARD_REASONS = frozenset({"STOPPED", "WINDOW_LOST", "NO_WINDOW", "UNKNOWN_SCREEN"})

# The settle after a move or a press of the confirm box (the live game drops an occasional press).
CHECKBOX_CLICK_SETTLE_S = RETRY_SETTLE_S
# Pressing a neutral spot after typing leaves the silver edit box, whose keyboard focus otherwise
# consumes the first click on the confirm box; a short settle is enough before parking again.
NEUTRAL_CLICK_SETTLE_S = 0.15
# During idle waiting, known positions (last seen + default) are checked on every poll tick; a
# full-frame search for a newly dragged trade window only needs to run at this cadence.
_IDLE_FULL_SEARCH_INTERVAL_S = 1.0

# Controls that are pressed once and not verified (``_click``); named in the aim log.  Resolved at
# call time: the rectangles (and which one is which) move between game clients.
def _aim_control_name(rect: Rect) -> str:
    if rect == silver_rect("own"):
        return "己方银两框"
    if rect == cancel_button_rect():
        return "取消按钮"
    return "控件"

_TRADE_BUTTON_STATE_ZH = {"enabled": "可用（深红）", "disabled": "灰显（不可用）", "unknown": "未知"}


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
                 cfg: Config, logbook: Logbook, stop: threading.Event, clock: Clock, *,
                 aimer: Aimer, status: Callable[[str], None] | None = None, goods=None) -> None:
        set_server(cfg.server)
        self.game = game
        # One-line progress messages for the operator (the CLI prints them); without it the run is silent.
        self.status = status
        # Every click steers the game's cursor tip onto its control (mhxy_trade.aiming).
        self.aimer = aimer
        self.goods = goods        # a GoodsStore: the cumulative quota and the completed-trade count
        self.reader = reader
        self.book = book
        self.store = store
        self.cfg = cfg
        self.logbook = logbook
        self.stop = stop
        self.clock = clock
        self._last_frame: Image | None = None
        self._decision_frame: Image | None = None  # pre-own-input frame the decision was made on
        self._offer_snapshot: tuple[Image, ...] | None = None  # other-side crops pinned at read time
        self._guard_reason: str | None = None     # why the most recent input guard refused
        self._guard_frame: Image | None = None     # the capture that guard refused on
        self._window_confirmed_gone: bool = False  # True once _finalize saw two absent captures

    # ---- entry points ---------------------------------------------------------------------------------------
    def run_once(self) -> TradeOutcome:
        """Handle the trade window that is visible right now, through to its end."""
        self._last_frame = None
        self._decision_frame = None
        self._offer_snapshot = None
        self._window_confirmed_gone = False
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
        except ReadError as exc:
            return self._handle_read_error(exc)

        # 2a. The own side must be untouched (blank silver, unticked confirm, empty own item/summon
        # slots) and the other side's confirmed offer must still match what was just read.
        own_problem, own_frame = self._own_side_problem(reading)
        if own_problem is not None:
            if own_problem in _GUARD_REASONS:
                return self._input_failure(reading, reason=own_problem, frame=own_frame)
            return self._finish("aborted", (own_problem,), None, reading, frame=own_frame)

        book = self._current_book()
        decision = decide(reading, book, self.cfg, self.goods)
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

        # Atomically claim quota for this in-flight trade so concurrent windows sharing a GoodsStore
        # cannot both pass is_full() when only 1 slot remains.
        reservation = None
        if self.goods is not None and hasattr(self.goods, "reserve"):
            reservation = self.goods.reserve(reading)
            if reservation is None:
                failed = self._guarded_cancel(reading)
                if failed is not None:
                    return failed
                return self._finish("rejected", ("QUOTA_FULL",), None, reading)

        try:
            # 3. Type the total into our silver box and prove it reads back.
            if not self._click(silver_rect("own"), already_parked=self._is_at_park()):
                return self._input_failure(reading)
            if not self._type(str(total)):
                return self._input_failure(reading)
            failed = self._verify_silver(total, reading)
            if failed is not None:
                return failed

            # 4. Tick our own confirm box and prove it is ticked (verified click, with position retry).
            failed = self._confirm_own(reading)
            if failed is not None:
                return failed

            if self.cfg.mode == "fill":
                return self._finish("filled", (), total, reading)

            # 5. Full auto: click 交易 and wait for the window to close.
            return self._finalize(total, reading)
        finally:
            if reservation is not None and self.goods is not None and hasattr(self.goods, "release"):
                self.goods.release(reservation)

    def run_forever(self, on_completed: Callable[[], None] | None = None,
                    on_idle: Callable[[], None] | None = None) -> None:
        """Wait for trade windows and run each one until ``stop`` is set.

        Exactly one pass per window: whatever ``run_once`` returns, the next pass only starts once a
        fresh capture proves the trade window is gone.  In observe/fill the window normally stays
        open until the human acts, so this is the normal path -- without it the same window would be
        read (and, in fill, typed into and re-ticked) over and over.

        ``on_completed`` runs once after a ``completed`` trade's window is gone (the storage hook);
        it is not called for rejected, aborted, observed or filled trades, nor after stop.
        ``on_idle`` runs during idle ticks while waiting for a trade window (the periodic shout hook).
        """
        while not self.stop.is_set():
            if not self._wait_for_window(on_idle=on_idle):
                return
            outcome = self.run_once()
            if "WINDOW_LOST" in outcome.reasons:
                # The game window went away mid-flow: the runner cannot know what the human did
                # manually, so this is terminal -- never resume the abandoned window.
                self.stop.set()
                return
            if not (outcome.kind == "completed" and self._window_confirmed_gone):
                if not self._wait_for_window_gone():
                    return
            if outcome.kind == "completed" and on_completed is not None and not self.stop.is_set():
                on_completed()

    # ---- steps ----------------------------------------------------------------------------------------------
    def _say(self, text: str) -> None:
        if self.status is not None:
            self.status(text)

    def _wait_confirm(self) -> TradeOutcome | None:
        """Wait for the other side to tick.  On timeout cancel (except in observe mode) and give up."""
        # Park the cursor on the title bar before the first poll.  If it were left resting on the
        # other side's confirm box, checkbox_state would read "unknown" for the whole wait.
        reason, frame = self._input_problem()
        if reason is not None:
            return self._input_failure(None, reason=reason, frame=frame)
        self.game.move_to(*park_point())
        self.clock.sleep(self.cfg.settle_s)
        self._say(f"发现交易窗口，等待对方勾选确认（最多 {self.cfg.wait_confirm_s:g} 秒）……")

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
                self._say("对方已确认，开始读取交易内容……")
                return None
            if self.clock.now() >= deadline:
                failed = None
                if self.cfg.mode != "observe":
                    failed = self._guarded_cancel(None)
                # A cancel decision moves the cursor (or leaves it on the box in observe mode);
                # park it again so the next window starts from a clean position.
                self._park_if_window_present()
                if failed is not None:
                    return failed
                return self._finish("cancelled", ("CONFIRM_TIMEOUT",), None, None)
            self.clock.sleep(self._poll())

    def _handle_read_error(self, exc: ReadError) -> TradeOutcome:
        """R5: cancel a still-live window after a read failure; otherwise abort without clicking.

        Observe mode never clicks 取消, so it reports the failure without touching the window.  The
        exception's Chinese step message is kept next to the machine reason so the operator can tell
        which read step failed.
        """
        if isinstance(exc, AimCursorLost):
            # The cursor sprite is gone for good: every later aimed click would fail too, so stop the
            # whole run instead of aborting (and leaving open) one trade window after another.
            self.stop.set()
            return self._finish("aborted", ("AIM_CURSOR_LOST", str(exc)), None, None)
        detail = str(exc) or "读取交易窗口失败（未提供详细原因）"
        reasons = ("READ_ERROR", detail)
        if self.stop.is_set() or not self.game.window_ok():
            return self._finish("aborted", reasons, None, None)
        frame = self._capture()
        if not trade_window_present(frame):
            return self._finish("aborted", reasons, None, None)
        if self.cfg.mode == "observe":
            return self._finish("rejected", reasons, None, None)
        if self._view_of(frame) is None:
            # A popup can leave the title band visible; never click 取消 on an unknown screen.  Keep
            # the popup as the alarm evidence in the log.
            self.stop.set()
            return self._finish("aborted", reasons, None, None, frame=frame)
        if not self._click(cancel_button_rect()):
            return self._input_failure(None)
        return self._finish("rejected", reasons, None, None)

    def _verify_silver(self, total: int, reading: TradeReading) -> TradeOutcome | None:
        """Poll the own silver box until it reads ``total``; cancel (reject) on timeout.

        Every poll's ``(kind, value)`` is kept so a mismatch can report exactly what the box showed
        (design: per-poll evidence).  On timeout the last poll's frame is saved to ``log_dir/diag``
        and its path is part of the Chinese detail; a failed save must not mask the mismatch abort.
        """
        # The click left the game's own pointer inside our silver box; park it on open ground
        # first so the pointer's pixels are not segmented and read as part of the amount.
        if not self._park(settle=False):
            return self._input_failure(reading)
        self.clock.sleep(min(self.cfg.settle_s, 0.10))
        deadline = self.clock.now() + self.cfg.step_timeout_s
        observed: list[str] = []
        last_frame: Image | None = None
        while True:
            if self.stop.is_set():
                return self._finish("aborted", ("STOPPED",), None, reading)
            if not self.game.window_ok():
                return self._finish("aborted", ("WINDOW_LOST",), None, reading)
            frame = self._capture()
            last_frame = frame
            if not trade_window_present(frame):
                return self._finish("aborted", ("NO_WINDOW",), None, reading)
            read = read_number(silver_rect("own").crop(frame), "silver", self.store)
            observed.append(f"{read.kind} {read.value}" if read.kind == "number" else read.kind)
            if read.kind == "number" and read.value == total:
                return None
            if self.clock.now() >= deadline:
                failed = self._guarded_cancel(reading)
                if failed is not None:
                    return failed
                assert last_frame is not None  # a poll always captures before the deadline check
                path = self._save_diag_frame(last_frame, "silver-mismatch")
                detail = self._diag_detail("读回", observed, (f"期望 {total}",), path)
                return self._finish("rejected", ("SILVER_MISMATCH", detail), None, reading)
            self.clock.sleep(self._fast_poll())

    def _confirm_own(self, reading: TradeReading) -> TradeOutcome | None:
        """Tick our own confirm box with a verified aimed click.

        Every attempt (``click_verified``) reads the box on a clean parked frame, walks onto it,
        aims the game's cursor tip at it and presses once, then parks again and requires
        ``checkbox_state == "checked"``.  If the focused silver edit box consumes the first click
        as "leave the edit box", ``click_verified`` observes ``unchecked`` and immediately retries
        with a second verified aimed click -- avoiding a separate ~2.5 s neutral-strip aim while
        keeping the tip far away from the trade/cancel buttons.  Before every attempt the box is
        read: ``checked`` succeeds without pressing (the live game never unticks the box, and
        ticking it locks the offer), ``unchecked`` is safe to press, anything else fails closed.
        """
        observed: list[str] = []
        aim_attempts: list[tuple[str, bool | None]] = []
        last: dict[str, object] = {"frame": None, "guard": None, "offer_changed": None}
        aimer = self.aimer

        def capture() -> Image:
            # The helper parked first; the capture that follows is therefore free of the pointer.
            frame = self._capture()
            last["frame"] = frame
            return frame

        def park() -> bool:
            # Move only: the helper waits before it captures.
            if not self._park(settle=False):
                last["guard"] = (self._guard_reason, self._guard_frame)
                return False
            return True

        def precheck(frame: Image) -> str:
            if self._offer_snapshot is not None and not other_offer_matches(frame, self._offer_snapshot):
                last["offer_changed"] = frame
                return "blocked"
            state = checkbox_state(frame, "own", "items")
            if state == "checked":
                return "done"
            if state == "unchecked":
                return "proceed"
            return "blocked"

        def verify(frame: Image) -> bool:
            state = checkbox_state(frame, "own", "items")
            observed.append(state)
            return state == "checked"

        box = checkbox_rect("own", "items")

        def aim_capture() -> Image | None:
            frame = self._aim_capture()
            if frame is None:
                last["guard"] = (self._guard_reason, self._guard_frame)
                return None
            last["frame"] = frame
            return frame

        def aim_move(px: int, py: int) -> bool:
            if not self._aim_move(px, py):
                last["guard"] = (self._guard_reason, self._guard_frame)
                return False
            return True

        def aim_step_move(px: int, py: int) -> bool:
            if not self._aim_step_move(px, py):
                last["guard"] = (self._guard_reason, self._guard_frame)
                return False
            return True

        def aim_press() -> bool:
            if not self._aim_press_after_aim():
                last["guard"] = (self._guard_reason, self._guard_frame)
                return False
            return True

        def aim() -> str:
            kw = {"step_move": aim_step_move} if isinstance(aimer, Aimer) else {}
            return aimer.aim_press(self.game, box, capture=aim_capture, move=aim_move,
                                   press=aim_press, **kw).outcome

        def record_aim(outcome: str, hit: bool | None) -> None:
            aim_attempts.append((outcome, hit))
            aimer.log("己方确认框", hit)

        if click_verified(*box.center(), verify=verify, settle=CHECKBOX_CLICK_SETTLE_S,
                          clock=self.clock, tries=AIM_CLICK_ATTEMPTS, capture=capture, park=park,
                          move=aim_move, precheck=precheck, aim=aim, record_aim=record_aim,
                          already_parked=self._is_at_park()):
            return None
        guard = last["guard"]
        if guard is not None:
            reason, frame = guard  # type: ignore[misc]
            return self._input_failure(reading, reason=reason, frame=frame)
        if last["offer_changed"] is not None:
            return self._finish("aborted", ("OFFER_CHANGED",), None, reading,
                                frame=last["offer_changed"])  # type: ignore[arg-type]
        frame = last["frame"]
        if frame is None:  # pragma: no cover - every sent press captures before it can finish
            return self._input_failure(reading)
        if all_cursor_lost(aim_attempts):
            # The sprite was never found: aimed clicking cannot work at all, so stop the whole run
            # (even the cancel would have to be aimed) instead of aborting every trade from now on.
            self.stop.set()
            return self._finish(
                "aborted",
                ("AIM_CURSOR_LOST",
                 f"找不到游戏光标，瞄准点击无法工作，已停止；点击己方确认框时{describe_aim_attempts(aim_attempts)}"),
                None, reading, frame=frame)  # type: ignore[arg-type]
        failed = self._guarded_cancel(reading)
        if failed is not None:
            return failed
        path = self._save_diag_frame(frame, "checkbox-mismatch")  # type: ignore[arg-type]
        detail = self._diag_detail("勾选状态", observed, (), path)
        detail = f"{detail}，{describe_aim_attempts(aim_attempts)}"
        return self._finish("rejected", ("CHECKBOX_NOT_CHECKED", detail), None, reading)

    def _finalize(self, total: int, reading: TradeReading) -> TradeOutcome:
        """Auto mode: wait until 交易 is enabled, press it with the cursor tip, and wait out the counterparty.

        The button is grey until both sides have confirmed; pressing it then does nothing.  Polling
        its exact state before every press (and never aiming at it while grey/unknown) prevents the
        "press did not land" failures operators saw.
        """
        not_ready = self._wait_trade_button_enabled(reading)
        if not_ready is not None:
            return not_ready
        return self._press_trade_button(total, reading)

    def _press_trade_button(self, total: int, reading: TradeReading) -> TradeOutcome:
        """Press 交易 with the game's cursor tip and wait for the window to close.

        At most ``AIM_CLICK_ATTEMPTS`` attempts; an aim failure counts as one.  Every attempt walks
        from open ground onto the button, re-proves from the parked capture that the button is
        still ``enabled`` (never aimed at while grey/unknown), aims the tip at it and presses once.
        After a press the window is polled for ``step_timeout_s``: closed -> ``completed``; still
        open with the button still ``enabled`` (probably swallowed) and attempts left -> aim again;
        the button changed (our confirm registered) or the attempts are used up -> wait the full
        ``finalize_timeout_s`` for a slow counterparty, then the timeout/cancel path.  When no
        attempt could even find the cursor, the run stops (``AIM_CURSOR_LOST``).  The 取消 button is
        24 px away from 交易, so a tip kept inside 交易 can never reach it.
        """
        aimer = self.aimer
        button = trade_button_rect()
        attempts: list[tuple[str, bool | None]] = []

        def confirm_closed_gap() -> float:
            # Short gap between two absent captures so a single transient black redraw frame never
            # falsely marks an open trade as completed, while keeping immediate closes fast.
            return min(self.cfg.settle_s / 2, 0.08) if self.cfg.settle_s > 0 else 0.001

        def poll(deadline: float) -> tuple[str, TradeOutcome | None, Image | None]:
            """Poll until two consecutive captures lack the window, stop/window loss, or ``deadline``."""
            frame = None
            absent_streak = 0
            while True:
                if self.stop.is_set():
                    return "stop", self._finish("aborted", ("STOPPED",), None, reading), frame
                if not self.game.window_ok():
                    return "stop", self._finish("aborted", ("WINDOW_LOST",), None, reading), frame
                frame = self._capture()
                if not trade_window_present(frame):
                    absent_streak += 1
                    if absent_streak >= 2:
                        self._window_confirmed_gone = True
                        return "closed", self._finish("completed", (), total, reading), frame
                    self.clock.sleep(confirm_closed_gap())
                    continue
                absent_streak = 0
                if self.clock.now() >= deadline:
                    return "timeout", None, frame
                self.clock.sleep(self._fast_poll())

        for index in range(AIM_CLICK_ATTEMPTS):
            if not (index == 0 and self._is_at_park()):
                if not self._park(settle=False):
                    return self._input_failure(reading)
                self.clock.sleep(TRAVEL_S)
            reason, frame = self._input_problem()
            self._guard_reason, self._guard_frame = reason, frame
            if reason is not None:
                return self._input_failure(reading, reason=reason, frame=frame)
            if self._offer_snapshot is not None and not other_offer_matches(frame, self._offer_snapshot):
                return self._finish("aborted", ("OFFER_CHANGED",), None, reading, frame=frame)
            if trade_button_state(frame) != "enabled":
                # Grey/unknown now (popup, redraw, the other side changed something): never aim at it.
                return self._after_finalize_timeout(frame, total, reading)
            if not self._aim_move(*button.center()):
                return self._input_failure(reading)
            # Keep the full fresh-capture guard right before pressing 交易 (highest-stakes button).
            kw = {"step_move": self._aim_step_move} if isinstance(aimer, Aimer) else {}
            result = aimer.aim_press(self.game, button, capture=self._aim_capture,
                                     move=self._aim_move, press=self._aim_press, **kw)
            aimer.log("交易按钮")
            if result.outcome == OUTCOME_REFUSED:
                return self._input_failure(reading)
            if result.outcome != OUTCOME_PRESSED:
                attempts.append((result.outcome, None))
                continue
            attempts.append((OUTCOME_PRESSED, None))
            pressed_at = self.clock.now()
            self.clock.sleep(min(self.cfg.settle_s, 0.12))
            # If the window already closed right after pressing 交易, confirm with a second absent
            # capture (guards against a single transient black redraw frame) and report completion
            # without burning TRADE_WINDOW_SAMPLES extra polls inside _park_if_window_present.
            if self.stop.is_set():
                return self._finish("aborted", ("STOPPED",), None, reading)
            if not self.game.window_ok():
                return self._finish("aborted", ("WINDOW_LOST",), None, reading)
            if not trade_window_present(self._capture()):
                self.clock.sleep(confirm_closed_gap())
                if self.stop.is_set():
                    return self._finish("aborted", ("STOPPED",), None, reading)
                if not self.game.window_ok():
                    return self._finish("aborted", ("WINDOW_LOST",), None, reading)
                if not trade_window_present(self._capture()):
                    self._window_confirmed_gone = True
                    return self._finish("completed", (), total, reading)
            # Park before the captures that read the button's state: the game's drawn cursor resting
            # on it would turn "enabled" into "unknown".
            self._park_if_window_present()
            status, outcome, frame = poll(pressed_at + self.cfg.step_timeout_s)
            if status != "timeout":
                return outcome  # type: ignore[return-value]
            still_enabled = frame is not None and trade_button_state(frame) == "enabled"
            if index + 1 < AIM_CLICK_ATTEMPTS and still_enabled:
                continue  # "nothing changed": the press was swallowed, aim again
            status, outcome, frame = poll(pressed_at + self.cfg.finalize_timeout_s)
            if status != "timeout":
                return outcome  # type: ignore[return-value]
            return self._after_finalize_timeout(self._capture(), total, reading,
                                                detail=describe_aim_attempts(attempts))
        if all_cursor_lost(attempts):
            self.stop.set()
            return self._finish(
                "aborted",
                ("AIM_CURSOR_LOST",
                 f"找不到游戏光标，瞄准点击无法工作，已停止；点击交易按钮时{describe_aim_attempts(attempts)}"),
                None, reading)
        return self._after_finalize_timeout(self._capture(), total, reading,
                                            detail=describe_aim_attempts(attempts))

    def _wait_trade_button_enabled(self, reading: TradeReading) -> TradeOutcome | None:
        """Poll 交易 until it is exactly ``enabled``; cancel without any click on timeout.

        While the button is grey (or unreadable) the trade is not ready.  Clicking anyway is what the
        operator reported as "the click does not land", so this returns a ``cancelled`` outcome with
        the machine reason ``TRADE_BUTTON_DISABLED`` and a Chinese detail instead of clicking.
        """
        deadline = self.clock.now() + self.cfg.step_timeout_s
        observed: list[str] = []
        while True:
            if self.stop.is_set():
                return self._finish("aborted", ("STOPPED",), None, reading)
            if not self.game.window_ok():
                return self._finish("aborted", ("WINDOW_LOST",), None, reading)
            frame = self._capture()
            if not trade_window_present(frame):
                return self._finish("aborted", ("NO_WINDOW",), None, reading)
            state = trade_button_state(frame)
            observed.append(state)
            if state == "enabled":
                return None
            if self.clock.now() >= deadline:
                seen = "、".join(_TRADE_BUTTON_STATE_ZH[s] for s in observed)
                detail = (f"交易按钮在 {self.cfg.step_timeout_s:g} 秒内始终不可用"
                          f"（观察到：{seen}），未点击交易")
                return self._finish("cancelled", ("TRADE_BUTTON_DISABLED", detail), None, reading)
            self.clock.sleep(self._fast_poll())

    def _after_finalize_timeout(self, frame: Image, total: int,
                                reading: TradeReading,
                                detail: str | None = None) -> TradeOutcome:
        """Still a trade window: cancel and give up.  Any other screen: stop all input, don't click."""
        if self._view_of(frame) is None:
            self.stop.set()
            return self._finish("aborted", ("UNKNOWN_SCREEN",), None, reading, frame=frame)
        failed = self._guarded_cancel(reading)
        if failed is not None:
            return failed
        reasons = ("FINALIZE_TIMEOUT", detail) if detail else ("FINALIZE_TIMEOUT",)
        return self._finish("cancelled", reasons, None, reading)

    # ---- run_forever helpers --------------------------------------------------------------------------------
    def _wait_for_window(self, on_idle: Callable[[], None] | None = None) -> bool:
        """Block until a foreground trade window is visible; False once stop is set.

        A trade window only counts as ready when the game window is also in the foreground: while
        the operator is in the terminal a trade that arrives must wait, not start a pass that would
        immediately abort for a lost foreground.  The foreground is re-checked after the (possibly
        slow) capture so a window that left the front meanwhile keeps waiting.
        """
        next_full_search = float("-inf")
        while not self.stop.is_set():
            if not self.game.window_ok():
                self.clock.sleep(self._poll())
                continue
            now = self.clock.now()
            allow_search = now >= next_full_search
            if trade_window_present(self._capture(), allow_search=allow_search) and self.game.window_ok():
                return True
            if allow_search:
                next_full_search = now + _IDLE_FULL_SEARCH_INTERVAL_S
            if on_idle is not None and not self.stop.is_set():
                on_idle()
            self.clock.sleep(self._poll())
        return False

    def _wait_for_window_gone(self) -> bool:
        """Block until two consecutive fresh captures no longer show a trade window.

        One absent capture is not proof: the game paints the dialog solid black during a redraw, and
        ending the pass on that glitch would let the still-open window be reprocessed.  Two absent
        captures ``settle_s`` apart are required.  False once stop is set.
        """
        absent_streak = 0
        while not self.stop.is_set():
            if not self.game.window_ok():
                # No capture happened, so a stale streak must not confirm the window is gone.
                absent_streak = 0
                self.clock.sleep(self._poll())
                continue
            if trade_window_present(self._capture()):
                absent_streak = 0
            else:
                absent_streak += 1
                if absent_streak >= 2:
                    return True
            self.clock.sleep(self._fast_poll())
        return False

    # ---- primitives -----------------------------------------------------------------------------------------
    def _poll(self) -> float:
        # Config allows settle_s = 0; never busy-spin the timeout loops with a frozen clock.
        return self.cfg.settle_s if self.cfg.settle_s > 0 else 0.001

    def _fast_poll(self) -> float:
        return min(self._poll(), 0.08)

    def _is_at_park(self) -> bool:
        try:
            return self.game.pointer_client() == park_point()
        except Exception:  # noqa: BLE001 - uninitialized pointer falls back to explicit park
            return False

    def _capture(self) -> Image:
        frame = self.game.capture()
        self._last_frame = frame
        return frame

    def _save_diag_frame(self, frame: Image, prefix: str) -> Path | None:
        """Save a diagnostic frame under ``log_dir/diag`` like the reader does; None when not saved.

        A diagnostic write must never change the safe abort, so any failure (permissions, disk) is
        swallowed and only reported as a missing path in the rejection detail.
        """
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        diag_dir = Path(self.cfg.log_dir) / "diag"
        path = diag_dir / f"{prefix}-{stamp}.png"
        try:
            diag_dir.mkdir(parents=True, exist_ok=True)
            save_png(frame, path)
        except Exception:  # noqa: BLE001 - the diagnostic must never mask the real failure
            return None
        return path

    @staticmethod
    def _diag_detail(label: str, observed: list[str], extras: tuple[str, ...],
                     path: Path | None) -> str:
        """Compact Chinese evidence: observed sequence, extras, poll count and saved screenshot."""
        parts = [f"{label}：{', '.join(observed) if observed else '无'}"]
        parts.extend(extras)
        parts.append(f"共 {len(observed)} 次轮询")
        parts.append(f"截图 {path}" if path is not None else "截图保存失败")
        return "，".join(parts)

    def _input_problem(self) -> tuple[str | None, Image | None]:
        """Fresh proof that input is safe *right now*; ``(None, frame)`` means go.

        Every input (click / type / move) goes through this: a trade window can close between the
        last read and the next event (Esc, a disconnect), and a click at the old tab/button
        coordinates would land in the game world.  The predicate is the same one the cancel guard
        has always used: not stopped, game window healthy, a fresh capture still shows the trade
        window, and its view is detectable.

        Aimed clicking runs this guard on every measurement, move and press (10-20 times a click),
        so one transiently black or half-drawn grab would otherwise end an otherwise good click.
        An apparently absent window or unrecognisable view is therefore sampled again
        (``TRADE_WINDOW_SAMPLES`` in all, ``settle_s`` apart, like the reader's double-check);
        only a problem that persists through every sample refuses.  A stop or a lost game window
        refuses at once.
        """
        reason, frame = self._input_problem_once()
        for _ in range(TRADE_WINDOW_SAMPLES - 1):
            if reason not in ("NO_WINDOW", "UNKNOWN_SCREEN"):
                break
            self.clock.sleep(self.cfg.settle_s)
            reason, frame = self._input_problem_once()
        return reason, frame

    def _input_problem_once(self) -> tuple[str | None, Image | None]:
        if self.stop.is_set():
            return "STOPPED", self._last_frame
        if not self.game.window_ok():
            return "WINDOW_LOST", self._last_frame
        frame = self._capture()
        if not trade_window_present(frame):
            return "NO_WINDOW", frame
        if self._view_of(frame) is None:
            return "UNKNOWN_SCREEN", frame
        return None, frame

    def _input_failure(self, reading: TradeReading | None, *,
                       reason: str | None = None,
                       frame: Image | None = None) -> TradeOutcome:
        """Abort without input, mapping the guard's refusal to an outcome.

        An unknown screen is logged as the alarm evidence and sets ``stop``; a lost game window is
        terminal (``_finish`` also sets ``stop``); a closed trade window is a plain abort that
        ``run_forever`` waits out before the next window.
        """
        reason = reason if reason is not None else (self._guard_reason or "INPUT_BLOCKED")
        frame = frame if frame is not None else self._guard_frame
        if reason in ("UNKNOWN_SCREEN", "WINDOW_LOST", "AIM_CURSOR_LOST"):
            self.stop.set()
        return self._finish("aborted", (reason,), None, reading, frame=frame)

    def _defocus_after_typing(self) -> bool:
        """Take keyboard focus away from the silver edit box before ticking the confirm box.

        The amount was just typed into the edit box, which keeps focus; the game may then treat the
        first click elsewhere as "leave the edit box" and throw it away, so the confirm box never
        toggles.  One aimed press on the neutral, non-interactive strip of the dialog clears the
        focus.  It is tried once and is not part of the checkbox search: a refused guard fails
        closed with the reason recorded for the caller.
        """
        reason, frame = self._input_problem()
        self._guard_reason, self._guard_frame = reason, frame
        if reason is not None:
            return False
        # One try at the neutral strip, best effort.  Leaving the edit box is only a precaution (the
        # confirm box's own verified clicks retry a swallowed one), so a tip that cannot be aimed
        # there skips the step; only a guard refusal fails closed.
        outcome = self._aimed_click(neutral_rect(), "中性点失焦", attempts=1)
        if outcome == OUTCOME_REFUSED:
            return False
        if outcome == OUTCOME_PRESSED:
            self.clock.sleep(NEUTRAL_CLICK_SETTLE_S)
        return self._park()

    # ---- aimed clicks ---------------------------------------------------------------------------------------
    def _aim_guard(self) -> bool:
        """The input guard for one aim step; False (with the reason kept) when it refuses."""
        reason, frame = self._input_problem()
        self._guard_reason, self._guard_frame = reason, frame
        return reason is None

    def _aim_capture(self) -> Image | None:
        reason, frame = self._input_problem()
        self._guard_reason, self._guard_frame = reason, frame
        return frame if reason is None else None

    def _aim_move(self, x: int, y: int) -> bool:
        if not self._aim_guard():
            return False
        self.game.move_path_to(x, y)
        return True

    def _aim_step_move(self, x: int, y: int) -> bool:
        """Short in-aim correction immediately after ``locate()`` confirmed the trade window."""
        if self.stop.is_set():
            self._guard_reason, self._guard_frame = "STOPPED", self._last_frame
            return False
        if not self.game.window_ok():
            self._guard_reason, self._guard_frame = "WINDOW_LOST", self._last_frame
            return False
        self.game.move_to(x, y)
        return True

    def _aim_press(self) -> bool:
        if not self._aim_guard():
            return False
        return self.aimer.press_in_place(self.game)

    def _aim_press_after_aim(self) -> bool:
        """Press immediately after ``locate()`` confirmed the trade window and cursor tip."""
        if self.stop.is_set():
            self._guard_reason, self._guard_frame = "STOPPED", self._last_frame
            return False
        if not self.game.window_ok():
            self._guard_reason, self._guard_frame = "WINDOW_LOST", self._last_frame
            return False
        return self.aimer.press_in_place(self.game)

    def _aimed_click(self, rect: Rect, control: str, *, attempts: int = AIM_CLICK_ATTEMPTS,
                     text_field: bool = False, already_parked: bool = False) -> str:
        """Aim the cursor tip at ``rect`` and press once, without verifying the result.

        Each attempt starts from open ground (park, dwell, walk onto the control) and is guarded at
        every capture, move and press.  Returns ``"pressed"``, ``"REFUSED"`` (a guard refused; the
        reason is in ``_guard_reason``), ``"AIM_CURSOR_LOST"`` (every attempt failed because the
        sprite was never found) or ``"AIM_FAILED"``.  An exhausted click keeps its last frame under
        ``log_dir/diag`` as ``aim-fail-*.png``.  ``text_field`` is for the own silver box, where the
        live game draws an I-beam instead of its arrow (``Aimer.aim_press``).
        """
        failures: list[tuple[str, bool | None]] = []
        for attempt in range(attempts):
            if not (already_parked and attempt == 0):
                if not self._park(settle=False):
                    return OUTCOME_REFUSED
                self.clock.sleep(TRAVEL_S)
            if not self._aim_move(*rect.center()):
                return OUTCOME_REFUSED
            kw = {"step_move": self._aim_step_move} if isinstance(self.aimer, Aimer) else {}
            result = self.aimer.aim_press(self.game, rect, capture=self._aim_capture,
                                          move=self._aim_move, press=self._aim_press_after_aim,
                                          text_field=text_field, **kw)
            self.aimer.log(control)
            if result.outcome == OUTCOME_PRESSED:
                self.clock.sleep(min(self.cfg.settle_s, 0.08))
                return OUTCOME_PRESSED
            if result.outcome == OUTCOME_REFUSED:
                return OUTCOME_REFUSED
            failures.append((result.outcome, None))
        if self._last_frame is not None:
            self._save_diag_frame(self._last_frame, "aim-fail")
        return "AIM_CURSOR_LOST" if all_cursor_lost(failures) else "AIM_FAILED"

    def _click(self, rect: Rect, *, already_parked: bool = False) -> bool:
        """Press ``rect`` once with the cursor tip, unverified (the silver box, the cancel button)."""
        outcome = self._aimed_click(rect, _aim_control_name(rect),
                                    text_field=rect == silver_rect("own"),
                                    already_parked=already_parked)
        if outcome == OUTCOME_PRESSED:
            return True
        if outcome != OUTCOME_REFUSED:
            self._guard_reason, self._guard_frame = outcome, self._last_frame
        return False

    def _type(self, text: str) -> bool:
        reason, frame = self._input_problem()
        self._guard_reason, self._guard_frame = reason, frame
        if reason is not None:
            return False
        self.game.type_digits(text)
        self.clock.sleep(min(self.cfg.settle_s, 0.03))
        return True

    def _park_if_window_present(self) -> None:
        """Park on the title bar if -- and only if -- the trade window is still safely there."""
        reason, _ = self._input_problem()
        if reason is None:
            self.game.move_to(*park_point())
            self.clock.sleep(self.cfg.settle_s)

    def _park(self, *, settle: bool = True) -> bool:
        """Move to the safe park point through the input guard; False (with the reason) on refusal.

        The game draws its pointer at the cursor.  Left inside our silver box it becomes extra
        segments in the amount read-back; left on our confirm box it makes ``checkbox_state`` read
        ``unknown``.  This is the same guard every other input uses (stop, game window healthy, a
        fresh capture that still shows a detectable trade window), so a refused park sends no move.
        ``settle=False`` leaves the settle to ``click_verified``, which sleeps it before capturing.
        """
        reason, frame = self._input_problem()
        self._guard_reason, self._guard_frame = reason, frame
        if reason is not None:
            return False
        self.game.move_to(*park_point())
        if settle:
            self.clock.sleep(self.cfg.settle_s)
        return True

    def _guarded_cancel(self, reading: TradeReading | None) -> TradeOutcome | None:
        """Click 取消 exactly once only after a fresh capture proves a live, detectable window.

        Returns None when the click happened; otherwise the aborted outcome (with no click).  A title
        band with no detectable view is an unknown popup: it is logged as the alarm evidence and
        ``stop`` is set, so a ``run_forever`` loop cannot re-enter it forever.
        """
        reason, frame = self._input_problem()
        if reason is not None:
            return self._input_failure(reading, reason=reason, frame=frame)
        if not self._click(cancel_button_rect()):
            return self._input_failure(reading)
        return None

    def _own_side_problem(self, reading: TradeReading | None = None) -> tuple[str | None, Image | None]:
        """Park, then capture once and check that the human's own side is untouched and the offer matches.

        The operator may have left the pointer in our silver box or on our confirm box during the
        wait; its pixels would read as an amount or hide the tick state.  The guarded park runs
        first so the check sees the clean window.  A refused park (stopped / game window gone /
        trade window gone / unknown screen) is returned as that guard reason so the caller aborts
        before any input, exactly like a refused click or keystroke.

        The bot appends to whatever the own silver box already shows, a ticked own confirm box
        locks the offer, and any item/summon left in our own slots would be given away on trade.
        The other side's offer is also re-checked against what was just read so a cancel-and-reopen
        swap during the read can never be paid with the previous trade's total.
        """
        if self._is_at_park():
            reason, frame = self._input_problem()
            self._guard_reason, self._guard_frame = reason, frame
            if reason is not None:
                return reason, frame
            assert frame is not None
        else:
            if not self._park():
                return self._guard_reason, self._guard_frame
            frame = self._capture()
        if reading is not None and reading.own_summons_non_empty:
            return "OWN_SUMMONS_NOT_EMPTY", frame
        if not own_items_empty(frame):
            return "OWN_ITEMS_NOT_EMPTY", frame
        silver = read_number(silver_rect("own").crop(frame), "silver", self.store)
        if silver.kind == "number":
            return "OWN_SILVER_NOT_BLANK", frame
        if silver.kind == "unreadable":
            return "OWN_SILVER_UNREADABLE", frame
        state = checkbox_state(frame, "own", "items")
        if state == "checked":
            return "OWN_CONFIRM_CHECKED", frame
        if state == "unknown":
            return "OWN_CONFIRM_UNKNOWN", frame
        snapshot = reading.offer_snapshot if reading is not None else None
        if snapshot is not None:
            if not other_offer_matches(frame, snapshot):
                return "OFFER_CHANGED", frame
            self._offer_snapshot = snapshot
        else:
            if checkbox_state(frame, "other", "items") != "checked":
                return "OFFER_CHANGED", frame
            self._offer_snapshot = other_offer_snapshot(frame)
        return None, frame

    def _current_book(self) -> PriceBook:
        """Read the live enabled price book so mid-run price edits take effect immediately."""
        if self.goods is not None and hasattr(self.goods, "active_price_book"):
            return self.goods.active_price_book()
        return self.book

    def _view_of(self, frame: Image) -> str | None:
        try:
            return detect_view(frame)
        except ValueError:
            return None

    def _finish(self, kind: Kind, reasons: tuple[str, ...], total: int | None,
                reading: TradeReading | None, frame: Image | None = None) -> TradeOutcome:
        if "WINDOW_LOST" in reasons:
            # The game window is gone: whatever the human did manually from here is unknowable, so
            # never resume this window.  ``run_forever`` treats this outcome as terminal.
            self.stop.set()
        outcome = TradeOutcome(kind, reasons, total)
        if kind == "completed" and self.goods is not None and reading is not None:
            self.goods.record(reading)      # only a trade that really closed counts toward the quota
        if frame is None:
            # Design 6.5 wants the trade-window screenshot from when the decision was made.  That is
            # the pre-own-input frame captured as soon as the other side's tick was seen; later
            # captures may be the post-typing screen or the closed (black) window after 交易.
            # Callers that have a more relevant screen (an unknown popup) pass it explicitly.
            frame = self._decision_frame if self._decision_frame is not None else self._last_frame
        self.logbook.record(outcome, reading, frame)
        return outcome
