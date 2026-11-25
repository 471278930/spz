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

from dataclasses import replace

from .config import Config
from .digits import read_number
from .layout import park_point, qty_rect, silver_rect, slot_rect, summon_row_rect, tab_rect
from .model import Clock, Game, Image, ItemSlot, TradeReading
from .pricebook import PriceBook
from .recognize import read_item_icons, read_summon_rows
from .templates import TemplateStore
from .tooltip import TooltipRead, read_tooltip, tooltip_visible
from .ui_state import detect_view


class ReadError(Exception):
    """The trade window could not be read safely (lost window, wrong view, tooltip stuck)."""


class TradeReader:
    def __init__(self, game: Game, store: TemplateStore, book: PriceBook, cfg: Config,
                 clock: Clock) -> None:
        self.game = game
        self.store = store
        self.book = book
        self.cfg = cfg
        self.clock = clock

    def read(self) -> TradeReading:
        frame = self._capture()
        if self._view_of(frame) == "summons":
            self._click(tab_rect("items").center())
            frame = self._capture()
            if self._view_of(frame) != "items":
                raise ReadError("点击“物品”后交易窗口没有切回物品视图")

        self._move(park_point())
        items_frame = self._capture()
        unknown: dict[str, Image] = {}
        items = self._read_items(items_frame, unknown)
        items = self._read_tooltips(items, items_frame, unknown)
        other_silver = self._read_other_silver(items_frame)

        self._click(tab_rect("summons").center())
        summons_frame = self._capture()
        summons = read_summon_rows(summons_frame, self.store)
        for row in summons:
            if row.state == "unknown":
                unknown[f"summon{row.index}"] = summon_row_rect("other", row.index).crop(summons_frame).copy()

        self._click(tab_rect("items").center())
        if self._view_of(self._capture()) != "items":
            raise ReadError("读完召唤兽后交易窗口没有切回物品视图")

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
                read = self._hover_tooltip(slot.index, slot.name)
                if read.state == "matched":
                    out.append(replace(slot, variant=read.variant))
                else:
                    out.append(ItemSlot(slot.index, "unknown", note=f"{slot.name}: tooltip {read.state}",
                                        qty=None))
                    unknown[f"item{slot.index}"] = slot_rect("other", slot.index).crop(frame).copy()
            else:
                out.append(slot)
        return out

    def _read_other_silver(self, frame: Image) -> int | None:
        read = read_number(silver_rect("other").crop(frame), "silver", self.store)
        if read.kind == "blank":
            return 0
        return read.value  # None when unreadable

    def _hover_tooltip(self, index: int, name: str) -> TooltipRead:
        """Hover one slot, poll for its tooltip, then park and wait until every tooltip is gone."""
        lines = self.cfg.tooltip_lines.get(name, (0, -1))
        self._move(slot_rect("other", index).center())

        deadline = self.clock.now() + self.cfg.step_timeout_s
        while True:
            self.clock.sleep(self._poll_delay())
            read = read_tooltip(self._capture(), index, name, self.store, lines)
            if read.state != "absent" or self.clock.now() >= deadline:
                break

        self._move(park_point())
        deadline = self.clock.now() + self.cfg.step_timeout_s
        while True:
            self.clock.sleep(self._poll_delay())
            if not tooltip_visible(self._capture()):
                return read
            if self.clock.now() >= deadline:
                raise ReadError(f"物品 {name!r} 的悬停提示没有消失（可能被遮挡）")

    # ---- Game helpers ---------------------------------------------------------------------------------------
    def _capture(self) -> Image:
        self._require_window()
        frame = self.game.capture()
        self._require_window()
        return frame

    def _move(self, point: tuple[int, int]) -> None:
        self._require_window()
        self.game.move_to(*point)
        self.clock.sleep(self.cfg.settle_s)
        self._require_window()

    def _click(self, point: tuple[int, int]) -> None:
        self._require_window()
        self.game.click(*point)
        self.clock.sleep(self.cfg.settle_s)
        self._require_window()

    def _require_window(self) -> None:
        if not self.game.window_ok():
            raise ReadError("游戏窗口丢失、被遮挡或交易窗口已关闭")

    def _view_of(self, frame: Image) -> str:
        try:
            return detect_view(frame)
        except ValueError as exc:
            raise ReadError("无法识别交易窗口当前的视图") from exc

    def _poll_delay(self) -> float:
        # Config allows settle_s = 0; never busy-spin the timeout loops with a frozen clock.
        return self.cfg.settle_s if self.cfg.settle_s > 0 else 0.001
