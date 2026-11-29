"""Crop helpers shared by the recognition tests. All of them work on client-area frames."""
from __future__ import annotations

from mhxy_trade.layout import (SCREENSHOT_CLIENT_ORIGIN, dialog_rect, qty_rect, silver_rect, slot_rect,
                               summon_row_rect)
from mhxy_trade.model import Image, Rect, Side


def crop_slot(frame: Image, i: int, side: Side = "other") -> Image:
    return slot_rect(side, i).crop(frame).copy()


def crop_row(frame: Image, i: int, side: Side = "other") -> Image:
    return summon_row_rect(side, i).crop(frame).copy()


def crop_qty(frame: Image, side: Side, i: int) -> Image:
    return qty_rect(side, i).crop(frame).copy()


def crop_silver(frame: Image, side: Side) -> Image:
    return silver_rect(side).crop(frame).copy()


def blank(frame: Image) -> Image:
    """Copy of the frame with the whole trade window painted solid black."""
    out = frame.copy()
    r = dialog_rect()
    out[r.y:r.y + r.h, r.x:r.x + r.w] = 0
    return out


def paste_glyphs(base: Image, glyphs: list[Image], *, gap: int = 1, join: bool = True,
                 x: int = 7, y: int = 4) -> Image:
    """Paste real glyph crops left to right; ``join`` puts one foreground pixel in the gap.

    With ``gap=1, join=True`` the glyphs touch through a single pixel, so no column between them
    is all background.  ``gap=2, join=False`` leaves a clean two-column gap.
    """
    box = base.copy()
    for i, glyph in enumerate(glyphs):
        if i:
            x += gap
            if join:
                box[y + glyph.shape[0] // 2, x - gap] = (1, 1, 1)
        box[y:y + glyph.shape[0], x:x + glyph.shape[1]] = glyph
        x += glyph.shape[1]
    return box


def to_client(rect_in_screenshot_coords: Rect) -> Rect:
    ox, oy = SCREENSHOT_CLIENT_ORIGIN
    r = rect_in_screenshot_coords
    return Rect(r.x - ox, r.y - oy, r.w, r.h)


def close_to(a: Rect, b: Rect, tol: int) -> bool:
    """True when x, y, w and h of a are each within tol pixels of b's."""
    return (abs(a.x - b.x) <= tol and abs(a.y - b.y) <= tol
            and abs(a.w - b.w) <= tol and abs(a.h - b.h) <= tol)


def center(rect: Rect) -> tuple[int, int]:
    return rect.center()


def in_rect(rect: Rect, point: tuple[int, int]) -> bool:
    """True when ``point`` lies inside ``rect`` (client coordinates)."""
    return rect.x <= point[0] < rect.x + rect.w and rect.y <= point[1] < rect.y + rect.h
