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
