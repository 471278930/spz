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


def paint_cursor(frame: Image, tip: tuple[int, int]) -> None:
    """Paint the game's cursor sprite into ``frame`` in place, its top-left corner (the tip) at ``tip``.

    Only the opaque pixels (mask 255) are written, so whatever is behind the sprite stays visible
    around it, like the real game drawing it.  Parts outside the frame are clipped.
    """
    from mhxy_trade.assets import load_assets

    assets = load_assets()
    sprite, opaque = assets.cursor_sprite, assets.cursor_sprite_mask[:, :, 0] == 255
    h, w = sprite.shape[:2]
    fh, fw = frame.shape[:2]
    x0, y0 = tip
    sx0, sy0 = max(0, -x0), max(0, -y0)
    sx1, sy1 = min(w, fw - x0), min(h, fh - y0)
    if sx0 >= sx1 or sy0 >= sy1:
        return
    region = frame[y0 + sy0:y0 + sy1, x0 + sx0:x0 + sx1]
    visible = opaque[sy0:sy1, sx0:sx1]
    region[visible] = sprite[sy0:sy1, sx0:sx1][visible]


def paint_ibeam(frame: Image, tip: tuple[int, int]) -> None:
    """Paint the game's I-beam cursor (shown over a text field) into ``frame`` in place.

    ``tip`` is the game's mouse position, which sits ``IBEAM_HOTSPOT`` inside the picture, so the
    picture's top-left corner is drawn at ``tip - IBEAM_HOTSPOT``.  Only the opaque cyan pixels are
    written; parts outside the frame are clipped.
    """
    from mhxy_trade.aiming import IBEAM_HOTSPOT
    from mhxy_trade.assets import load_assets

    assets = load_assets()
    shape, opaque = assets.cursor_ibeam, assets.cursor_ibeam_mask[:, :, 0] == 255
    h, w = shape.shape[:2]
    fh, fw = frame.shape[:2]
    x0, y0 = tip[0] - IBEAM_HOTSPOT[0], tip[1] - IBEAM_HOTSPOT[1]
    for sy in range(h):
        for sx in range(w):
            if opaque[sy, sx] and 0 <= x0 + sx < fw and 0 <= y0 + sy < fh:
                frame[y0 + sy, x0 + sx] = shape[sy, sx]
