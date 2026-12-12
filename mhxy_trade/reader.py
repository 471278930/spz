"""Drive one trade window through the ``Game`` protocol and turn it into a ``TradeReading``.

The step order is fixed (design 6.1) because the game's visible state depends on it:

1. capture, detect the view; when the window opens on the summons view, click "物品" and capture again;
2. park the mouse on the title bar (no hover, no tooltip);
3. capture once and read *everything* that a tooltip could cover: the three item icons, each known
   slot's quantity, and the other side's silver.  Icons must be read before hovering: a hovered slot
   is highlighted and carries the mouse pointer, so its pixels no longer match the enrolled icon;
4. for every known item whose price-table mode is 悬停, aim the game's cursor tip into its slot (the tip,
   not the OS pointer, decides the hover), poll for the tooltip, match a variant, prove the tip never
   left the slot, then park and prove the tooltip is gone before touching the next slot;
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
from .clicking import RETRY_SETTLE_S, click_verified
from .config import Config
from .digits import read_number
from .glyphtext import GlyphTextReader
from .hovering import read_hover
from .imaging import save_png
from .layout import (park_point, qty_rect, silver_rect, slot_rect, summon_row_rect, tab_rect,
                     title_band_rect)
from .model import Clock, Game, Image, ItemSlot, SummonSlot, TradeReading, View
from .pricebook import PriceBook
from .recognize import read_item_icons, read_summon_rows
from .server import set_server
from .templates import TemplateStore
from .textread import explain_readings
from .tooltip import DEFAULT_LINES, TooltipRead, tooltip_visible
from .ui_state import (detect_view, other_offer_snapshot, own_summons_empty,
                       title_band_diff_count, trade_window_present)


class ReadError(Exception):
    """The trade window could not be read safely (lost window, wrong view, tooltip stuck)."""


class AimCursorLost(ReadError):
    """Aimed clicking cannot find the game's cursor sprite at all, so no click can be trusted.

    Every aimed attempt failed with "cursor not found" (a skin, scale or game update changed the
    sprite).  The reader has already set the stop event: continuing would abort every further trade
    and leave its window open.
    """


# The game paints the whole dialog as a solid black rectangle while it redraws (observed on a view
# switch).  An absent window is therefore sampled this many times, ``settle_s`` apart, before the
# read is abandoned: the first frame that shows the window wins.
TRADE_WINDOW_SAMPLES = 4
_PLAUSIBLE_SHARE = 0.95
_VIEW_LABELS = {"items": "物品", "summons": "召唤兽"}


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
                 clock: Clock, stop: threading.Event | None = None, *, aimer: Aimer,
                 text_reader=None, goods=None) -> None:
        set_server(cfg.server)
        self.game = game
        self.store = store
        self.book = book
        self.cfg = cfg
        self.clock = clock
        # The global stop hotkey must stop the reader too ("随时立即停止"): every mouse move/click
        # and every hover/poll loop checks it and abandons the read with ReadError.
        self.stop = stop
        # The view tabs are clicked by steering the game's cursor tip onto them (mhxy_trade.aiming).
        self.aimer = aimer
        # Names a hover variant from its tooltip text when no enrolled signature matched (textread).
        self.text_reader = text_reader
        # A GoodsStore: which recognition each hover item uses ("ocr" / "glyph" / "signature").
        self.goods = goods

    def read(self) -> TradeReading:
        frame = self._capture_confirmed()
        if self.cfg.trade_kind == "items":
            if self._view_of(frame) == "summons":
                self._switch_view("items")
            return self._read_items_only()
        if self.cfg.trade_kind == "summons":
            if self._view_of(frame) == "items":
                self._switch_view("summons")
            return self._read_summons_only()

        if self._view_of(frame) == "summons":
            self._switch_view("items")

        self._move(park_point())
        items_frame = self._capture()
        offer_snapshot = other_offer_snapshot(items_frame)
        unknown: dict[str, Image] = {}
        items = self._read_items(items_frame, unknown)
        items = self._read_tooltips(items, items_frame, unknown)
        other_silver = self._read_other_silver(items_frame)

        summons_frame = self._switch_view("summons", already_parked=True)
        summons = self._read_summons(summons_frame, unknown)
        own_summons_non_empty = not own_summons_empty(summons_frame)

        self._switch_view("items", already_parked=True)

        return TradeReading(tuple(items), summons, other_silver, unknown,
                            own_summons_non_empty=own_summons_non_empty,
                            offer_snapshot=offer_snapshot)

    # ---- trade-kind branches --------------------------------------------------------------------------------
    def _read_items_only(self) -> TradeReading:
        """Items only: the summons tab is never touched (the other side's summons are not read or paid for)."""
        self._move(park_point())
        frame = self._capture()
        offer_snapshot = other_offer_snapshot(frame)
        unknown: dict[str, Image] = {}
        items = self._read_items(frame, unknown)
        items = self._read_tooltips(items, frame, unknown)
        other_silver = self._read_other_silver(frame)
        return TradeReading(tuple(items), (), other_silver, unknown,
                            offer_snapshot=offer_snapshot)

    def _read_summons_only(self) -> TradeReading:
        """Summons only: read the summons view, then go back to items.

        The runner's verified confirm-box clicks use the items view's coordinates, so the read must
        leave the window on the items view even when no items are read.
        """
        self._move(park_point())
        frame = self._capture()
        unknown: dict[str, Image] = {}
        summons = self._read_summons(frame, unknown)
        own_summons_non_empty = not own_summons_empty(frame)
        other_silver = self._read_other_silver(frame)
        items_frame = self._switch_view("items", already_parked=True)
        return TradeReading((), summons, other_silver, unknown,
                            own_summons_non_empty=own_summons_non_empty,
                            offer_snapshot=other_offer_snapshot(items_frame))

    def _read_summons(self, frame: Image, unknown: dict[str, Image]) -> tuple[SummonSlot, ...]:
        summons = read_summon_rows(frame, self.store)
        for row in summons:
            if row.state == "unknown":
                unknown[f"summon{row.index}"] = summon_row_rect("other", row.index).crop(frame).copy()
        return summons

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

    def _current_book(self) -> PriceBook:
        """Always read the latest enabled price book when backed by a live GoodsStore."""
        if self.goods is not None and hasattr(self.goods, "active_price_book"):
            return self.goods.active_price_book()
        return self.book

    def _read_tooltips(self, items: list[ItemSlot], frame: Image, unknown: dict[str, Image]) -> list[ItemSlot]:
        """Hover only the price table's 悬停 items and resolve their variants."""
        book = self._current_book()
        out: list[ItemSlot] = []
        for slot in items:
            if slot.state == "known" and slot.name and book.item_mode(slot.name) == "悬停":
                read, tooltip_crop = self._hover_tooltip(slot.index, slot.name, already_parked=True)
                read, detail = self._name_by_text(slot.name, read, tooltip_crop, book=book)
                if read.state == "matched":
                    out.append(replace(slot, variant=read.variant))
                else:
                    note = f"{slot.name}: {detail}" if detail else f"{slot.name}: tooltip {read.state}"
                    out.append(ItemSlot(slot.index, "unknown", note=note, qty=None))
                    unknown[f"item{slot.index}"] = slot_rect("other", slot.index).crop(frame).copy()
                    if tooltip_crop is not None:
                        # Design 6.2: a new variant must be enrolled from BOTH the icon and the
                        # tooltip; the logbook saves every unknown_crops entry.
                        unknown[f"tooltip{slot.index}"] = tooltip_crop
            else:
                out.append(slot)
        return out

    def _name_by_text(self, name: str, read: TooltipRead, tooltip: Image | None,
                      *, book: PriceBook | None = None) -> tuple[TooltipRead, str]:
        """Resolve a hover tooltip's variant by OCR / glyph template (or legacy pixel signature).

        When ``goods`` configures an explicit text method (``ocr`` / ``glyph``), that method is
        authoritative so a stale or mis-enrolled legacy signature in ``index.json["variants"]`` can
        never silently override what the operator set in the GUI.  Without ``goods`` (legacy
        price.csv flow), an enrolled signature still takes priority and OCR is the fallback.
        """
        if read.state == "absent" or tooltip is None:
            return read, "未弹出提示框"
        active_book = book if book is not None else self._current_book()
        if self.goods is not None:
            match = self.goods.match_of(name)
            if match == "glyph":
                variant, why = explain_readings(
                    active_book.variants(name), GlyphTextReader(self.store).read(tooltip), min_votes=1
                )
                if variant is not None:
                    return TooltipRead("matched", variant), ""
                return TooltipRead("unknown", None), f"逐字未匹配：{why}"
            if match == "ocr":
                if self.text_reader is None:
                    return TooltipRead("unknown", None), "OCR未启用"
                variant, why = explain_readings(active_book.variants(name), self.text_reader.read(tooltip))
                if variant is not None:
                    return TooltipRead("matched", variant), ""
                return TooltipRead("unknown", None), f"OCR未匹配：{why}"
            return read, ("" if read.state == "matched" else "像素签名未匹配")
        if read.state != "unknown":
            return read, ""
        if self.text_reader is None:
            return read, "像素签名未匹配"
        variant, why = explain_readings(active_book.variants(name), self.text_reader.read(tooltip))
        if variant is not None:
            return TooltipRead("matched", variant), ""
        return read, f"OCR未匹配：{why}"

    def _read_other_silver(self, frame: Image) -> int | None:
        read = read_number(silver_rect("other").crop(frame), "silver", self.store)
        if read.kind == "blank":
            return 0
        return read.value  # None when unreadable

    def _hover_tooltip(self, index: int, name: str, *,
                       already_parked: bool = False) -> tuple[TooltipRead, Image | None]:
        """Aim the tip into one slot, read its tooltip, then park and wait until every tooltip is gone.

        The hover is aimed like a click (``hovering.read_hover``): the game decides a hover by the
        cursor's tip, which can sit in the neighbouring slot.  Returns the read plus a copy of the
        tooltip box exactly as it was when read, so an unmatched variant can be logged as evidence;
        ``None`` when no tooltip could be read.  A sprite that is never found stops the whole run.
        """
        lines = self.cfg.tooltip_lines.get(name, DEFAULT_LINES)
        result = read_hover(self.game, self.aimer, self.store, index, name, lines,
                            capture=self._capture_confirmed, park=self._park_move,
                            move=self._move_path_guarded, clock=self.clock,
                            settle_s=self.cfg.settle_s, poll_s=self._fast_poll_delay(),
                            timeout_s=self.cfg.step_timeout_s, check_stop=self._check_stop,
                            step_move=self._move_step_guarded, already_parked=already_parked)
        if all_cursor_lost(result.attempts):
            self._save_aim_failure(result.frame)
            if self.stop is not None:
                self.stop.set()
            raise AimCursorLost(f"找不到游戏光标，瞄准悬停无法工作，已停止；悬停“{name}”时"
                                f"{describe_aim_attempts(result.attempts)}")

        self._park_move()
        deadline = self.clock.now() + self.cfg.step_timeout_s
        while True:
            self._check_stop()
            self.clock.sleep(self._fast_poll_delay())
            if not tooltip_visible(self._capture()):
                return result.read, result.tooltip
            if self.clock.now() >= deadline:
                raise ReadError(f"物品 {name!r} 的悬停提示没有消失（可能被遮挡）")

    def _switch_view(self, target: View, *, already_parked: bool = False) -> Image:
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
            kw = {"step_move": self._move_step_guarded} if isinstance(aimer, Aimer) else {}
            return aimer.aim_press(self.game, rect, capture=capture, move=self._move_path_guarded,
                                   press=self._press_after_aim, **kw).outcome

        def record(outcome: str, hit: bool | None) -> None:
            attempts.append((outcome, hit))
            aimer.log(f"视图标签：{label}", hit)

        if click_verified(*rect.center(), verify=matches, settle=RETRY_SETTLE_S,
                          clock=self.clock, tries=AIM_CLICK_ATTEMPTS, capture=capture,
                          park=self._park_move, move=self._move_path_guarded, aim=aim,
                          record_aim=record, already_parked=already_parked):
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

    def _move_path_guarded(self, x: int, y: int) -> bool:
        """Walk the pointer onto ``(x, y)`` along a paced path through the input guard (aimed mode)."""
        self._guard_input()
        self.game.move_path_to(x, y)
        self._require_window()
        return True

    def _move_step_guarded(self, x: int, y: int) -> bool:
        """Short in-aim correction immediately after ``locate()`` confirmed the trade window."""
        self._check_stop()
        self._require_window()
        self.game.move_to(x, y)
        self._require_window()
        return True

    def _press_guarded(self) -> bool:
        """Press the left button where the pointer is, through the input guard (aimed mode)."""
        self._guard_input()
        assert self.aimer is not None
        pressed = self.aimer.press_in_place(self.game)
        self._require_window()
        return pressed

    def _press_after_aim(self) -> bool:
        """Press immediately after ``locate()`` confirmed the trade window and cursor tip."""
        self._check_stop()
        self._require_window()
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

    def _fast_poll_delay(self) -> float:
        return min(self._poll_delay(), 0.08)
