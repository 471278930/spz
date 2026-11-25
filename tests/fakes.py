"""Fakes for driving TradeReader without a live game.

ScriptedGame is a fake of the game's *visible* behaviour, not of the reader's internals: it owns a
current view and a mouse position, returns the current view's frame, replaces that frame with the
hover frame while a slot is hovered, switches views when a tab's centre is clicked, and paints typed
digits into the own silver box.  Every call is recorded so tests can assert the reader's actions.
"""
from __future__ import annotations

import numpy as np

from mhxy_trade.config import Config
from mhxy_trade.imaging import paste
from mhxy_trade.layout import checkbox_rect, qty_rect, silver_rect, slot_rect, tab_rect
from mhxy_trade.model import Image, Rect, View

# The simulated UI settles instantly, so tests can use a short (but non-zero) settle time and a
# one-second step timeout; neither is ever slept for real (FakeClock only accumulates).
CFG = Config(mode="observe", max_total=None, max_silver_digits=None,
             settle_s=0.05, step_timeout_s=1)

# Own silver-box drawing geometry, measured on fixture 04 ("100" typed, no caret):
# digits.read_number trims 5 px left/right and 1 px top/bottom from the box; the first glyph starts
# 5 px into that interior and 5 px down; glyphs are laid out left to right with a small gap.
_SILVER_MARGIN_X, _SILVER_MARGIN_Y = 5, 1
_FIRST_GLYPH_X, _FIRST_GLYPH_Y, _GLYPH_GAP = 5, 5, 2


class FakeClock:
    """A clock whose time only advances when the code under test asks it to sleep."""

    def __init__(self) -> None:
        self._now = 0.0

    def now(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now += seconds


class ScriptedGame:
    def __init__(self, silver_glyphs: dict[str, Image] | None = None) -> None:
        self.actions: list[tuple] = []        # ("move",x,y) / ("click",x,y) / ("type",text)
        self.calls: list[tuple] = []          # every Game call, including capture/window_ok
        self.stray_clicks: list[tuple[int, int]] = []
        self.ignore_move_away = False         # simulate a tooltip that stays after the mouse leaves
        self.silver_glyphs = dict(silver_glyphs or {})
        self._frames: dict[View, Image | None] = {"items": None, "summons": None}
        self._view: View = "items"
        self._hover: dict[int, Image] = {}
        self._hovered: int | None = None
        self._x, self._y = -1, -1
        self._lost_after: int | None = None

    # ---- test setup -----------------------------------------------------------------------------------------
    def set_view_frames(self, items: Image | None = None, summons: Image | None = None,
                        hover: dict[int, Image] | None = None) -> None:
        if items is not None:
            self._frames["items"] = items
        if summons is not None:
            self._frames["summons"] = summons
        if hover is not None:
            self._hover = dict(hover)

    def start_in(self, view: View) -> None:
        if view not in ("items", "summons"):
            raise ValueError(f"bad view: {view!r}")
        self._view = view

    def window_lost_after(self, n: int) -> None:
        """window_ok() starts returning False once more than n Game calls have happened."""
        self._lost_after = n

    # ---- Game protocol --------------------------------------------------------------------------------------
    def capture(self) -> Image:
        self._record(("capture",))
        if self._view == "items" and self._hovered is not None and self._hovered in self._hover:
            return self._hover[self._hovered].copy()
        frame = self._frames[self._view]
        if frame is None:
            raise RuntimeError(f"no frame set for the {self._view!r} view")
        return frame.copy()

    def move_to(self, x: int, y: int) -> None:
        self._record(("move", x, y))
        self._set_mouse(x, y)

    def click(self, x: int, y: int) -> None:
        self._record(("click", x, y))
        self._set_mouse(x, y)
        if (x, y) == tab_rect("items").center():
            self._view = "items"
        elif (x, y) == tab_rect("summons").center():
            self._view = "summons"
        else:
            self.stray_clicks.append((x, y))

    def type_digits(self, text: str) -> None:
        self._record(("type", text))
        self._paint_own_silver(text)

    def window_ok(self) -> bool:
        self._record(("window_ok",))
        return self._lost_after is None or len(self.calls) <= self._lost_after

    # ---- internals ------------------------------------------------------------------------------------------
    def _record(self, call: tuple) -> None:
        self.calls.append(call)
        if call[0] in ("move", "click", "type"):
            self.actions.append(call)

    def _set_mouse(self, x: int, y: int) -> None:
        self._x, self._y = x, y
        hit = self._slot_at(x, y)
        if hit is not None:
            self._hovered = hit
        elif not self.ignore_move_away:
            self._hovered = None

    def _slot_at(self, x: int, y: int) -> int | None:
        for i in range(3):
            r = slot_rect("other", i)
            if r.x <= x < r.x + r.w and r.y <= y < r.y + r.h:
                return i
        return None

    def _paint_own_silver(self, text: str) -> None:
        if self._frames["items"] is None:
            raise RuntimeError("no items frame set")
        missing = sorted({ch for ch in text if ch not in self.silver_glyphs})
        if missing:
            raise ValueError(f"no silver glyph for {missing!r}")
        frame = self._frames["items"].copy()  # never mutate a frame handed in by a test
        box = silver_rect("own")
        inner = frame[box.y + _SILVER_MARGIN_Y:box.y + box.h - _SILVER_MARGIN_Y,
                      box.x + _SILVER_MARGIN_X:box.x + box.w - _SILVER_MARGIN_X]
        colours, counts = np.unique(inner.reshape(-1, 3), axis=0, return_counts=True)
        inner[:] = colours[np.argmax(counts)]  # clear whatever was there, as the game's edit box would
        x = box.x + _SILVER_MARGIN_X + _FIRST_GLYPH_X
        for ch in text:
            glyph = self.silver_glyphs[ch]
            gh, gw = glyph.shape[:2]
            paste(frame, Rect(x, box.y + _SILVER_MARGIN_Y + _FIRST_GLYPH_Y, gw, gh), glyph)
            x += gw + _GLYPH_GAP
        self._frames["items"] = frame


def three_item_base(frame) -> Image:
    """Fixture 01 (empty trade window) plus three un-hovered other-side item cells, their quantity
    boxes and the other side's ticked confirm box.

    Each cell is cut from a screenshot in which that slot is NOT hovered (fixture 07 hovers slot 0,
    08 slot 1, 09 slot 2): slot 0 from 08, slot 1 from 09, slot 2 from 08.  Those are the exact pixels
    the `enrolled` fixture enrols as icons and as the "1" quantity glyph.
    """
    base = frame(1).copy()
    f8, f9 = frame(8), frame(9)
    sources = {0: f8, 1: f9, 2: f8}
    for i, src in sources.items():
        paste(base, slot_rect("other", i), slot_rect("other", i).crop(src))
        paste(base, qty_rect("other", i), qty_rect("other", i).crop(src))
    checked = checkbox_rect("other", "items")
    paste(base, checked, checked.crop(f8))
    return base
