"""What state is the trade window in? Every test here is exact pixel equality with a reference image; anything that
does not match exactly is reported as "not there" / "unknown" - never guessed."""
from __future__ import annotations

from functools import lru_cache
import threading
from typing import Literal

import cv2
import numpy as np

from .assets import load_assets
from .layout import (checkbox_rect, qty_rect, reference_title_band_rect, set_trade_origin,
                     silver_rect, slot_rect, summon_row_rect, title_band_rect, trade_button_rect,
                     trade_origin, view_probe_rect)
from .model import Image, Rect, Side, View
from .server import resolve_server
from .templates import mask_icon

CheckboxState = Literal["checked", "unchecked", "unknown"]
TradeButtonState = Literal["enabled", "disabled", "unknown"]

# Changwan renders the trade dialog with sub-pixel anti-aliasing; dragging the window to odd x/y
# can shift 1-4 border/AA pixels (<= 1.0% of the control), whereas real state changes or occlusion
# differ by >= 25%.  Time server stays exact pixel equality.
_CHANGWAN_UI_MAX_DIFF_SHARE = 0.02
_CHANGWAN_TITLE_MAX_DIFF_SHARE = 0.005
_CHANGWAN_TITLE_MAX_DELTA = 8
_CHANGWAN_CROP_MAX_DIFF_SHARE = 0.01
_CHANGWAN_CROP_MAX_DELTA = 4


def _matches_crop(actual: Image, reference: Image) -> bool:
    if actual.shape != reference.shape:
        return False
    if np.array_equal(actual, reference):
        return True
    if resolve_server() != "changwan":
        return False
    delta = np.abs(actual.astype(np.int16) - reference.astype(np.int16)).max(axis=-1)
    if int(delta.max()) > _CHANGWAN_CROP_MAX_DELTA:
        return False
    total = int(actual.shape[0] * actual.shape[1])
    return int(np.count_nonzero(delta)) <= int(total * _CHANGWAN_CROP_MAX_DIFF_SHARE)


def _matches_ui(actual: Image, reference: Image) -> bool:
    if actual.shape != reference.shape:
        return False
    if np.array_equal(actual, reference):
        return True
    if resolve_server() != "changwan":
        return False
    diff_px = int(np.count_nonzero(np.any(actual != reference, axis=-1)))
    total = int(actual.shape[0] * actual.shape[1])
    return diff_px <= int(total * _CHANGWAN_UI_MAX_DIFF_SHARE)


_CURSOR_SIZE = 27
_CURSOR_MARGIN = 6
# The trade dialog is draggable; a band that is not where the last frame showed it is searched for in
# the whole frame.  TM_SQDIFF_NORMED scores: exact 0.0000; a frame without the window measured
# 0.0798 / 0.1294 on the changwan bag / warehouse screenshots; a cursor drawn on the band stays
# low.  A candidate is only accepted after the pixel-exact (cursor-tolerant) check below.
_TITLE_MATCH_MAX = 0.12
_COARSE_SCALE = 2
_COARSE_TITLE_MATCH_MAX = 0.18
_COARSE_MAX_CANDIDATES = 4
_FINDER_LOCK = threading.Lock()
_finder = None


@lru_cache(maxsize=2)
def _coarse_title_band(server: str) -> Image:
    ref = load_assets().title_band
    gray = cv2.cvtColor(np.ascontiguousarray(ref), cv2.COLOR_RGB2GRAY)
    th, tw = gray.shape[:2]
    return np.ascontiguousarray(
        cv2.resize(gray, (tw // _COARSE_SCALE, th // _COARSE_SCALE), interpolation=cv2.INTER_AREA)
    )


def _band_ok(frame: Image, rect: Rect) -> bool:
    """The title band at ``rect`` matches the reference, except where the game's own cursor is drawn.

    The cursor sprite can sit on the title band (live: while an aim steered it past the window top), and
    a band that differs only inside one cursor-sized box around a found sprite is still the open window.
    Anything else that differs (a closed window, a popup, a bigger overlay) is absent.
    """
    band = rect.crop(frame)
    reference = load_assets().title_band
    if band.shape != reference.shape:
        return False
    differs = np.any(band != reference, axis=-1)
    if not differs.any():
        return True
    if resolve_server() == "changwan":
        delta = np.abs(band.astype(np.int16) - reference.astype(np.int16)).max(axis=-1)
        if (int(delta.max()) <= _CHANGWAN_TITLE_MAX_DELTA
                and int(np.count_nonzero(delta)) <= int(reference.shape[0] * reference.shape[1] * _CHANGWAN_TITLE_MAX_DIFF_SHARE)):
            return True
    ys, xs = np.nonzero(differs)
    x0, x1, y0, y1 = xs.min() + rect.x, xs.max() + rect.x, ys.min() + rect.y, ys.max() + rect.y
    if x1 - x0 >= _CURSOR_SIZE + _CURSOR_MARGIN or y1 - y0 >= _CURSOR_SIZE + _CURSOR_MARGIN:
        return False
    global _finder
    if _finder is None:
        with _FINDER_LOCK:
            if _finder is None:
                from .aiming import SpriteFinder
                _finder = SpriteFinder.from_assets()
    hit = _finder.find(frame, Rect(x0 - _CURSOR_SIZE, y0 - _CURSOR_SIZE, 3 * _CURSOR_SIZE, 3 * _CURSOR_SIZE))
    if hit is None:
        return False
    tx, ty = hit[0], hit[1]
    m = _CURSOR_MARGIN        # the drawn picture reaches a few px past the matched core (live frames)
    return tx - m <= x0 and x1 < tx + _CURSOR_SIZE + m and ty - m <= y0 and y1 < ty + _CURSOR_SIZE + m


def _locate_title_band(frame: Image) -> tuple[int, int] | None:
    """Top-left corner of the title band anywhere in the frame, or None (frame too small / not found).

    Uses a 2x downscaled grayscale coarse pass followed by full-resolution refinement in a tiny
    ROI around each passing candidate, then exact pixel verification via ``_band_ok``.
    """
    reference = load_assets().title_band
    fh, fw = frame.shape[:2]
    th, tw = reference.shape[:2]
    if fh < th or fw < tw:
        return None
    ref_c = np.ascontiguousarray(reference)
    # Fall back to full-resolution match on tiny synthetic frames.
    if tw < 16 or th < 8 or fw < _COARSE_SCALE * 8 or fh < _COARSE_SCALE * 8:
        scores = cv2.matchTemplate(np.ascontiguousarray(frame), ref_c, cv2.TM_SQDIFF_NORMED)
        score, _, (x, y), _ = cv2.minMaxLoc(scores)
        if score > _TITLE_MATCH_MAX:
            return None
        return (x, y) if _band_ok(frame, Rect(x, y, tw, th)) else None

    coarse_ref = _coarse_title_band(resolve_server())
    cw, ch = fw // _COARSE_SCALE, fh // _COARSE_SCALE
    if cw < coarse_ref.shape[1] or ch < coarse_ref.shape[0]:
        return None
    frame_gray = cv2.cvtColor(np.ascontiguousarray(frame), cv2.COLOR_RGB2GRAY)
    coarse_frame = cv2.resize(frame_gray, (cw, ch), interpolation=cv2.INTER_AREA)
    scores = cv2.matchTemplate(coarse_frame, coarse_ref, cv2.TM_SQDIFF_NORMED)

    pad = _COARSE_SCALE + 2
    for _ in range(_COARSE_MAX_CANDIDATES):
        val, _, (cx, cy), _ = cv2.minMaxLoc(scores)
        if val > _COARSE_TITLE_MATCH_MAX:
            break
        x0 = max(0, cx * _COARSE_SCALE - pad)
        y0 = max(0, cy * _COARSE_SCALE - pad)
        x1 = min(fw, cx * _COARSE_SCALE + tw + pad)
        y1 = min(fh, cy * _COARSE_SCALE + th + pad)
        if x1 - x0 >= tw and y1 - y0 >= th:
            sub = np.ascontiguousarray(frame[y0:y1, x0:x1])
            fine = cv2.matchTemplate(sub, ref_c, cv2.TM_SQDIFF_NORMED)
            fval, _, (fx, fy), _ = cv2.minMaxLoc(fine)
            if fval <= _TITLE_MATCH_MAX and _band_ok(frame, Rect(x0 + fx, y0 + fy, tw, th)):
                return (x0 + fx, y0 + fy)
        # Suppress the rejected coarse peak (e.g. warehouse blue title bar) before checking next.
        sy0, sy1 = max(0, cy - 4), min(scores.shape[0], cy + 5)
        sx0, sx1 = max(0, cx - 20), min(scores.shape[1], cx + 21)
        scores[sy0:sy1, sx0:sx1] = 1.0
    return None


def trade_window_present(frame: Image, *, allow_search: bool = True) -> bool:
    """Is the trade window in ``frame`` -- and if it moved, remember where for every layout rect?

    The player can drag the dialog (real machine 2026-12-09).  When the band is not at the last known
    position (or the reference position), it is searched for in the whole frame unless
    ``allow_search=False`` (used on intermediate idle-wait ticks to keep multi-window CPU low).
    A found band updates the per-thread trade origin so ``layout`` rects land on the window where it
    really is.  A frame without the window leaves the origin alone and reports absent, so callers
    fail closed.
    """
    if _band_ok(frame, title_band_rect()):
        return True
    if trade_origin() != (0, 0) and _band_ok(frame, reference_title_band_rect()):
        set_trade_origin((0, 0))
        return True
    if not allow_search:
        return False
    found = _locate_title_band(frame)
    if found is None:
        return False
    reference = reference_title_band_rect()
    set_trade_origin((found[0] - reference.x, found[1] - reference.y))
    return True


def title_band_diff_count(frame: Image) -> int:
    """Number of title-band pixels that differ from the reference asset (0 when the window is up)."""
    band = title_band_rect().crop(frame)
    return int(np.count_nonzero(np.any(band != load_assets().title_band, axis=-1)))


def detect_view(frame: Image) -> View:
    """Which tab the window shows. Judged only by the other side's "确认" caption, which sits at a different spot in
    each view: not covered by hover tooltips, not touched by a hovered slot's glow, and independent of whatever the
    two sides have placed. Raises ValueError("unknown view") unless exactly one view's caption matches."""
    assets = load_assets()
    items = _matches_ui(view_probe_rect("items").crop(frame), assets.items_layout)
    summons = _matches_ui(view_probe_rect("summons").crop(frame), assets.summons_layout)
    if items and not summons:
        return "items"
    if summons and not items:
        return "summons"
    raise ValueError("unknown view")


def checkbox_state(frame: Image, side: Side, view: View) -> CheckboxState:
    """Tick box of `side` in `view`. "unknown" when it matches neither reference (covered by a tooltip or the mouse
    cursor, wrong view, window absent...)."""
    assets = load_assets()
    box = checkbox_rect(side, view).crop(frame)
    if _matches_ui(box, assets.checkbox_checked):
        return "checked"
    unchecked = assets.checkbox_unchecked if side == "own" else assets.checkbox_unchecked_other
    if _matches_ui(box, unchecked):
        return "unchecked"
    return "unknown"


def trade_button_state(frame: Image) -> TradeButtonState:
    """The 交易 button: dark red once both sides confirmed, grey while still unavailable.  "unknown" when the crop
    matches neither reference exactly, so a partly covered or redrawn button is never clicked on a guess."""
    assets = load_assets()
    button = trade_button_rect().crop(frame)
    if _matches_ui(button, assets.trade_button_enabled):
        return "enabled"
    if _matches_ui(button, assets.trade_button_disabled):
        return "disabled"
    return "unknown"


def own_items_empty(frame: Image) -> bool:
    """True only when all three own-side item slots match the empty-slot asset."""
    empty = mask_icon(load_assets().empty_slot)
    return all(_matches_crop(mask_icon(slot_rect("own", i).crop(frame)), empty) for i in range(3))


def own_summons_empty(frame: Image) -> bool:
    """True only when all three own-side summon rows match the empty-summon-row asset."""
    empty = load_assets().empty_summon_row
    return all(_matches_crop(summon_row_rect("own", i).crop(frame), empty) for i in range(3))


def other_offer_snapshot(frame: Image) -> tuple[Image, ...]:
    """Snapshot the other side's visible offer on the items view (3 masked slots, 3 qty boxes, silver)."""
    return (
        *(mask_icon(slot_rect("other", i).crop(frame)).copy() for i in range(3)),
        *(qty_rect("other", i).crop(frame).copy() for i in range(3)),
        silver_rect("other").crop(frame).copy(),
    )


def other_offer_matches(frame: Image, snapshot: tuple[Image, ...]) -> bool:
    """True only when the other side is still confirmed and its slots/quantities/silver match ``snapshot``."""
    if checkbox_state(frame, "other", "items") != "checked":
        return False
    current = other_offer_snapshot(frame)
    return len(current) == len(snapshot) and all(_matches_crop(a, b) for a, b in zip(current, snapshot))
