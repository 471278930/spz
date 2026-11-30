"""Drive one trade window through the ``Game`` protocol and turn it into a ``TradeReading``.

The step order is fixed (design 6.1) because the game's visible state depends on it:

1. capture, detect the view; when the window opens on the summons view, click "物品" and capture again;
2. park the mouse on the title bar (no hover, no tooltip);
3. capture once and read *everything* that a tooltip could cover: the three item icons, each known
   slot's quantity, and the other side's silver.  Icons must be read before hovering: a hovered slot
   is highlighted and carries the mouse pointer, so its pixels no longer match the enrolled icon;
4. for every known item whose price-table mode is 悬停, hover its slot, poll for the tooltip, match a
   variant, then park and prove the tooltip is gone before touching the next slot;
5. click "召唤兽", capture, read the three summon rows;
6. click back to "物品" and require the items view.

Anything unreadable is kept as "unknown" (never guessed) and its crop is saved for the log.  A lost
window raises ``ReadError`` at any point.
"""
from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import NoReturn

import numpy as np

from .aiming import AIM_CLICK_ATTEMPTS, Aimer, all_cursor_lost, describe_aim_attempts
from .clicking import (FINE_SPIRAL_STEP, RETRY_SETTLE_S, SEARCH_RADIUS, VIEW_CLICK_ATTEMPTS,
                       click_verified, describe_attempts)
from .config import Config
from .digits import read_number
from .imaging import save_png
from .layout import (park_point, qty_rect, silver_rect, slot_rect, summon_row_rect, tab_rect,
                     title_band_rect)
from .model import Clock, Game, Image, ItemSlot, TradeReading, View
from .pricebook import PriceBook
from .recognize import read_item_icons, read_summon_rows
from .templates import TemplateStore
from .tooltip import TooltipRead, find_tooltip, read_tooltip, tooltip_visible
from .ui_state import detect_view, title_band_diff_count, trade_window_present


class ReadError(Exception):
    """The trade window could not be read safely (lost window, wrong view, tooltip stuck)."""


class AimCursorLost(ReadError):
    """Aimed clicking cannot find the game's cursor sprite at all, so no click can be trusted.

    Every aimed attempt failed with "cursor not found" (a skin, scale or game update changed the
    sprite).  The reader has already set the stop event: continuing would abort every further trade
    and leave its window open.
    """


# A synthetic click can be swallowed (the window was just activated, or the human moved the mouse at
# the same instant) and the game keeps its effective pointer offset from the desktop cursor, so a
# view-tab switch is searched with the shared verified-click helper: up to ``VIEW_CLICK_ATTEMPTS``
# clicks on a fine 2 px spiral out to 12 px, trying the remembered click offset first and alternating
# SendInput and SetCursorPos between attempts.  Every attempt starts with a fresh park -> tab travel.
# ``RETRY_SETTLE_S`` keeps the burst tight; the game drops individual clicks randomly, so the budget
# matches what live runs need (the same tab click has needed one try in one run and ~20 in another).
VIEW_SWITCH_TRIES = VIEW_CLICK_ATTEMPTS
# The game paints the whole dialog as a solid black rectangle while it redraws (observed on a view
# switch).  An absent window is therefore sampled this many times, ``settle_s`` apart, before the
# read is abandoned: the first frame that shows the window wins.
TRADE_WINDOW_SAMPLES = 4
_PLAUSIBLE_SHARE = 0.95
_VIEW_LABELS = {"items": "物品", "summons": "召唤兽"}
# Live evidence: the first click on the "召唤兽" tab lands up-left of the requested point, so it is
# compensated 1 px down-right.  The "物品" tab is accurate and always passes no initial offset.
SUMMONS_CLICK_INITIAL_OFFSET = (1, 1)


def is_plausible_frame(frame: Image) -> bool:
    """True when a capture looks like a rendering frame rather than the trade UI.

    A frame whose title band is at least 95 % one colour (e.g. the solid black rectangle the game
    paints during a redraw) is almost certainly not a rendered window.  This is *diagnostic only*:
    presence is still decided by the exact title-band match in ``trade_window_present``.
    """
    band = title_band_rect().crop(frame)
    _colours, counts = np.unique(band.reshape(-1, band.shape[-1]), axis=0, return_counts=True)
    return bool(counts.max() / counts.sum() >= _PLAUSIBLE_SHARE)


class TradeReader:
    def __init__(self, game: Game, store: TemplateStore, book: PriceBook, cfg: Config,
                 clock: Clock, stop: threading.Event | None = None,
                 aimer: Aimer | None = None) -> None:
        self.game = game
        self.store = store
        self.book = book
        self.cfg = cfg
        self.clock = clock
        # The global stop hotkey must stop the reader too ("随时立即停止"): every mouse move/click
        # and every hover/poll loop checks it and abandons the read with ReadError.
        self.stop = stop
        # With an aimer the view tabs are clicked by steering the game's cursor tip onto them
        # (mhxy_trade.aiming); without one the legacy spiral search runs exactly as before.
        self.aimer = aimer

    def read(self) -> TradeReading:
        frame = self._capture()
        if self._view_of(frame) == "summons":
            self._switch_view("items")

        self._move(park_point())
        items_frame = self._capture()
        unknown: dict[str, Image] = {}
        items = self._read_items(items_frame, unknown)
        items = self._read_tooltips(items, items_frame, unknown)
        other_silver = self._read_other_silver(items_frame)

        summons_frame = self._switch_view("summons")
        summons = read_summon_rows(summons_frame, self.store)
        for row in summons:
            if row.state == "unknown":
                unknown[f"summon{row.index}"] = summon_row_rect("other", row.index).crop(summons_frame).copy()

        self._switch_view("items")

        return TradeReading(tuple(items), summons, other_silver, unknown)

    # ---- steps ----------------------------------------------------------------------------------------------
    def _read_items(self, frame: Image, unknown: dict[str, Image]) -> list[ItemSlot]:
        """Icons and quantities, both read before any hovering."""
        out: list[ItemSlot] = []
        for slot in read_item_icons(frame, self.store):
            if slot.state != "known":
                if slot.state == "unknown":
                    unknown[f"item{slot.index}"] = slot_rect("other", slot.index).crop(frame).copy()
                out.append(slot)
                continue
            qty = read_number(qty_rect("other", slot.index).crop(frame), "qty", self.store)
            if qty.kind == "number" and qty.value is not None:
                out.append(replace(slot, qty=qty.value))
            else:  # blank or unreadable: never 0 or 1
                out.append(ItemSlot(slot.index, "unknown", note=f"{slot.name}: quantity {qty.kind}", qty=None))
                unknown[f"item{slot.index}"] = slot_rect("other", slot.index).crop(frame).copy()
        return out

    def _read_tooltips(self, items: list[ItemSlot], frame: Image, unknown: dict[str, Image]) -> list[ItemSlot]:
        """Hover only the price table's 悬停 items and resolve their variants."""
        out: list[ItemSlot] = []
        for slot in items:
            if slot.state == "known" and slot.name and self.book.item_mode(slot.name) == "悬停":
                read, tooltip_crop = self._hover_tooltip(slot.index, slot.name)
                if read.state == "matched":
                    out.append(replace(slot, variant=read.variant))
                else:
                    out.append(ItemSlot(slot.index, "unknown", note=f"{slot.name}: tooltip {read.state}",
                                        qty=None))
                    unknown[f"item{slot.index}"] = slot_rect("other", slot.index).crop(frame).copy()
                    if tooltip_crop is not None:
                        # Design 6.2: a new variant must be enrolled from BOTH the icon and the
                        # tooltip; the logbook saves every unknown_crops entry.
                        unknown[f"tooltip{slot.index}"] = tooltip_crop
            else:
                out.append(slot)
        return out

    def _read_other_silver(self, frame: Image) -> int | None:
        read = read_number(silver_rect("other").crop(frame), "silver", self.store)
        if read.kind == "blank":
            return 0
        return read.value  # None when unreadable

    def _hover_tooltip(self, index: int, name: str) -> tuple[TooltipRead, Image | None]:
        """Hover one slot, poll for its tooltip, then park and wait until every tooltip is gone.

        Returns the read plus a copy of the tooltip box exactly as it was when read, so an unmatched
        variant can be logged as evidence; ``None`` when no tooltip ever appeared.
        """
        lines = self.cfg.tooltip_lines.get(name, (0, -1))
        self._move(slot_rect("other", index).center())

        tooltip_crop: Image | None = None
        deadline = self.clock.now() + self.cfg.step_timeout_s
        while True:
            self._check_stop()
            self.clock.sleep(self._poll_delay())
            frame = self._capture()
            read = read_tooltip(frame, index, name, self.store, lines)
            if read.state != "absent":
                rect = find_tooltip(frame, index)
                if rect is not None:
                    tooltip_crop = rect.crop(frame).copy()
                break
            if self.clock.now() >= deadline:
                break

        self._move(park_point())
        deadline = self.clock.now() + self.cfg.step_timeout_s
        while True:
            self._check_stop()
            self.clock.sleep(self._poll_delay())
            if not tooltip_visible(self._capture()):
                return read, tooltip_crop
            if self.clock.now() >= deadline:
                raise ReadError(f"物品 {name!r} 的悬停提示没有消失（可能被遮挡）")

    def _switch_view(self, target: View) -> Image:
        """Click ``target``'s tab until a settled capture shows that view (up to 12 attempts).

        A single trusted click is not enough: the game randomly swallows synthetic clicks after the
        window is activated, and its effective pointer can sit a few pixels off the requested point.
        Each attempt goes through ``click_verified``, which parks the game's pointer on open ground,
        dwells, moves onto the tab, clicks, parks again and only then captures to require
        ``detect_view == target``.  Up to ``VIEW_SWITCH_TRIES`` attempts walk the fine 2 px spiral
        (radius 12 px); the last offset that worked is tried first and the input channel alternates
        between SendInput and SetCursorPos.  The "召唤兽" tab's first attempt is shifted by
        ``SUMMONS_CLICK_INITIAL_OFFSET`` because live first clicks land up-left; "物品" is accurate
        and passes no initial offset.  Every click, move and park goes through ``_guard_input``,
        so the fresh-presence guard, the stop hotkey and ``window_ok()`` apply to all of them; the
        capture after each click proves the switch before anything is read from it.
        """
        if self.aimer is not None:
            return self._switch_view_aimed(target)
        point = tab_rect(target).center()
        verified: list[Image] = []
        attempts: list[tuple[tuple[int, int], bool, str]] = []

        def matches(frame: Image) -> bool:
            try:
                view = detect_view(frame)
            except ValueError:
                # An unrecognizable verification frame is "not the target" (it is retried); the
                # trade window itself was already confirmed by the capturing guard.
                return False
            if view == target:
                verified.append(frame)
                return True
            return False

        if click_verified(self.game, *point, verify=matches, settle=RETRY_SETTLE_S,
                          clock=self.clock, radius=SEARCH_RADIUS, tries=VIEW_SWITCH_TRIES,
                          step=FINE_SPIRAL_STEP,
                          initial_offset=(SUMMONS_CLICK_INITIAL_OFFSET
                                          if target == "summons" else None),
                          click=self._click_guarded, click_alt=self._click_alt_guarded,
                          capture=self._capture_confirmed,
                          park=self._park_move, move=self._move_guarded,
                          record=lambda offset, hit, method: attempts.append(
                              (offset, hit, method))):
            return verified[-1]
        label = _VIEW_LABELS[target]
        raise ReadError(f"连续 {VIEW_SWITCH_TRIES} 次点击“{label}”后，交易窗口仍未切换到{label}视图；"
                        f"{describe_attempts(attempts)}")

    def _switch_view_aimed(self, target: View) -> Image:
        """Switch to ``target`` by aiming the game's cursor tip at its tab (``AIM_CLICK_ATTEMPTS`` tries).

        Every attempt (``click_verified`` in aimed mode) parks, walks onto the tab, aims and presses
        once, then parks again and requires ``detect_view == target``.  Every capture, move and
        press goes through ``_guard_input``/``_capture_confirmed``, so the stop hotkey, the game
        window and the trade window are checked each time.  When every attempt failed only because
        the cursor sprite was never found, the whole run is stopped (``AimCursorLost``).
        """
        rect = tab_rect(target)
        label = _VIEW_LABELS[target]
        verified: list[Image] = []
        attempts: list[tuple[str, bool | None]] = []
        last: dict[str, Image | None] = {"frame": None}
        aimer = self.aimer
        assert aimer is not None

        def capture() -> Image:
            frame = self._capture_confirmed()
            last["frame"] = frame
            return frame

        def matches(frame: Image) -> bool:
            try:
                view = detect_view(frame)
            except ValueError:
                return False
            if view == target:
                verified.append(frame)
                return True
            return False

        def aim() -> str:
            return aimer.aim_press(self.game, rect, capture=capture, move=self._move_path_guarded,
                                   press=self._press_guarded).outcome

        def record(outcome: str, hit: bool | None) -> None:
            attempts.append((outcome, hit))
            aimer.log(f"视图标签：{label}", hit)

        if click_verified(self.game, *rect.center(), verify=matches, settle=RETRY_SETTLE_S,
                          clock=self.clock, tries=AIM_CLICK_ATTEMPTS, capture=capture,
                          park=self._park_move, move=self._move_path_guarded, aim=aim,
                          record_aim=record):
            return verified[-1]
        self._save_aim_failure(last["frame"])
        detail = describe_aim_attempts(attempts)
        if all_cursor_lost(attempts):
            if self.stop is not None:
                self.stop.set()
            raise AimCursorLost(f"找不到游戏光标，瞄准点击无法工作，已停止；点击“{label}”时{detail}")
        raise ReadError(f"连续 {AIM_CLICK_ATTEMPTS} 次尝试点击“{label}”后，交易窗口仍未切换到{label}视图；"
                        f"{detail}")

    def _save_aim_failure(self, frame: Image | None) -> None:
        """Keep the last frame of an exhausted aimed click under ``log_dir/diag`` (best effort)."""
        if frame is None:
            return
        try:
            diag_dir = Path(self.cfg.log_dir) / "diag"
            diag_dir.mkdir(parents=True, exist_ok=True)
            save_png(frame, diag_dir / f"aim-fail-{datetime.now().strftime('%Y%m%d-%H%M%S')}.png")
        except Exception:  # noqa: BLE001 - a failed diagnostic never masks the real failure
            pass

    # ---- Game helpers ---------------------------------------------------------------------------------------
    def _capture(self) -> Image:
        self._require_window()
        frame = self.game.capture()
        self._require_window()
        return frame

    def _move(self, point: tuple[int, int]) -> None:
        self._guard_input()
        self.game.move_to(*point)
        self.clock.sleep(self.cfg.settle_s)
        self._require_window()

    def _click_guarded(self, x: int, y: int) -> bool:
        """One click through the full input guard, without settling (the caller settles)."""
        self._guard_input()
        self.game.click(x, y)
        self._require_window()
        return True

    def _click_alt_guarded(self, x: int, y: int) -> bool:
        """One SetCursorPos + mouse_event click through the same input guard."""
        self._guard_input()
        self.game.click_alt(x, y)
        self._require_window()
        return True

    def _park_move(self) -> bool:
        """Move to the safe park point through the input guard (no settle; the helper settles).

        ``click_verified`` calls this before every target move (so the click starts from open ground)
        and after every click (before each verification capture).  The game's own pointer is thus off
        the tab and cannot change what the capture shows.  A refused guard raises ``ReadError``
        exactly like a refused click; it never returns False.
        """
        self._guard_input()
        self.game.move_to(*park_point())
        self._require_window()
        return True

    def _move_guarded(self, x: int, y: int) -> bool:
        """Move onto ``(x, y)`` through the input guard (no settle; the helper settles).

        This gives every tab click real pointer travel from the park point, so the game sees a fresh
        hover instead of a burst of clicks at one position.  A refused guard raises ``ReadError``.
        """
        self._guard_input()
        self.game.move_to(x, y)
        self._require_window()
        return True

    def _move_path_guarded(self, x: int, y: int) -> bool:
        """Walk the pointer onto ``(x, y)`` along a paced path through the input guard (aimed mode)."""
        self._guard_input()
        self.game.move_path_to(x, y)
        self._require_window()
        return True

    def _press_guarded(self) -> bool:
        """Press the left button where the pointer is, through the input guard (aimed mode)."""
        self._guard_input()
        assert self.aimer is not None
        pressed = self.aimer.press_in_place(self.game)
        self._require_window()
        return pressed

    def _capture_confirmed(self) -> Image:
        """Capture and double-confirm the trade window is present; raise if it truly closed."""
        frame = self._confirm_trade_window(self._capture())
        if frame is None:
            raise ReadError("交易窗口已关闭，已停止输入") from None
        return frame

    def _check_stop(self) -> None:
        if self.stop is not None and self.stop.is_set():
            raise ReadError("已按下停止热键，读取中止")

    def _guard_input(self) -> None:
        """Immediately before *every* move/click: prove the input can land safely, else ReadError.

        A fresh capture must still show the trade window with a detectable view, the game window must
        be healthy, and the stop hotkey must not be set.  Without this, a tab click could land in the
        game world after the human closed the window mid-read.
        """
        self._check_stop()
        if not self.game.window_ok():
            raise ReadError("发送输入前游戏窗口丢失、被遮挡或交易窗口已关闭")
        try:
            frame = self.game.capture()
        except (OSError, RuntimeError) as exc:
            raise ReadError("无法截取游戏画面") from exc
        frame = self._confirm_trade_window(frame)
        if frame is None:
            raise ReadError("交易窗口已关闭，已停止输入")
        try:
            detect_view(frame)
        except ValueError as exc:
            raise ReadError("无法识别交易窗口当前的视图") from exc

    def _confirm_trade_window(self, frame: Image) -> Image | None:
        """Sample an apparently absent trade window until it is seen or ``TRADE_WINDOW_SAMPLES`` fail.

        A single ``grab`` can transiently miss the window while it is still open (tearing / redraw:
        the game paints the dialog solid black during a view switch), which must not be read as
        "closed".  When ``frame`` shows the window, it is returned as-is.  Otherwise capture up to
        ``TRADE_WINDOW_SAMPLES`` fresh frames, ``settle_s`` apart on the injected clock: return the
        first one that shows the window again (the transient is ignored).  Only when every sample
        lacks the window (it truly is gone) raise ``ReadError``, after dumping the first and last
        samples to ``log_dir/diag``.  The stop hotkey and the game window are re-checked between
        samples, and a lost game window fails closed with ``ReadError``.
        """
        if trade_window_present(frame):
            return frame
        samples: list[Image] = []
        for _ in range(TRADE_WINDOW_SAMPLES):
            self._check_stop()
            self.clock.sleep(self.cfg.settle_s)
            self._check_stop()
            try:
                sample = self._capture()
            except (OSError, RuntimeError) as exc:
                raise ReadError("无法截取游戏画面") from exc
            if trade_window_present(sample):
                return sample
            samples.append(sample)
        self._raise_window_absent(samples)

    def _raise_window_absent(self, samples: list[Image]) -> NoReturn:
        """Dump the first and last absent samples, then fail closed with their evidence.

        This is the only place that saves diagnostic images; it never sends input, never captures
        again and runs only after every sample was already confirmed to lack the window.  A failed
        save must not mask the safe abort, so it is ignored; the counts are always reported.
        """
        diffs = [title_band_diff_count(sample) for sample in samples]
        oks = [self.game.window_ok() for _ in samples]
        first, last = samples[0], samples[-1]
        first_render = "是" if is_plausible_frame(first) else "否"
        last_render = "是" if is_plausible_frame(last) else "否"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        diag_dir = Path(self.cfg.log_dir) / "diag"
        first_path = diag_dir / f"absent-{stamp}-1.png"
        last_path = diag_dir / f"absent-{stamp}-{len(samples)}.png"
        try:
            diag_dir.mkdir(parents=True, exist_ok=True)
            save_png(first, first_path)
            save_png(last, last_path)
        except Exception:  # noqa: BLE001 - the diagnostic must never change the safe abort
            pass
        raise ReadError(
            f"交易窗口已关闭，已停止输入（{len(samples)} 次采样，"
            f"标题栏差异 {'/'.join(str(diff) for diff in diffs)} 像素，"
            f"window_ok {'/'.join(str(ok) for ok in oks)}，渲染帧 {first_render}/{last_render}，"
            f"截图 {first_path} / {last_path}）"
        )

    def _require_window(self) -> None:
        if not self.game.window_ok():
            raise ReadError("读取过程中游戏窗口丢失、被遮挡或交易窗口已关闭")

    def _view_of(self, frame: Image) -> str:
        try:
            return detect_view(frame)
        except ValueError as exc:
            raise ReadError("无法识别交易窗口当前的视图") from exc

    def _poll_delay(self) -> float:
        # Config allows settle_s = 0; never busy-spin the timeout loops with a frozen clock.
        return self.cfg.settle_s if self.cfg.settle_s > 0 else 0.001
