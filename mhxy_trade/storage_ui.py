"""Recognise the bag / warehouse / dialog screens of the storage flow.

Everything here is exact-pixel matching against the storage reference assets: window titles, dialog
option text, per-position empty-slot templates, page-button strips and the warehouse manager sprite.
Window titles are located anywhere in the frame (the windows are draggable); dialog options are
compared on their yellow glyph pixels so a hovered row still counts.  A region that differs (other
than under the game's own cursor) is reported as absent; a slot that matches neither the empty
template nor the occupied colour count is ``"unknown"``.  Callers must stop on ``unknown`` --
never guess.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

from .model import Image, Rect
from .storage_assets import load_storage_assets
from .storage_layout import (
    NPC_BODY_IN_SPRITE, NPC_CORR_MIN, NPC_SEARCH_RECT, SLOT_COUNT, bag_slot_rect, bag_toggle_rect,
    empty_bg_rgb, empty_nonbg_max, flag_interior, flag_option_text_rect, has_compact_bag,
    npc_option_text_rect, overlay_white_run_min, page_button_rect, page_button_verified,
    page_buttons_per_row, page_button_rows, page_strip_rect, popup_text_rect, slot_inner,
    slot_size, warehouse_bag_slot_rect, warehouse_slot_rect)

SlotState = Literal["empty", "occupied", "unknown"]

_CURSOR_SIZE = 27
_CURSOR_MARGIN = 6
# Window titles are found anywhere in the frame: the operator can drag the bag / warehouse
# windows, so their absolute position is not fixed.  A clean match is exact (live score 0.0000);
# the best false match measured 0.0785, and a game cursor covering part of the live title raised
# it to 0.0884, which the cursor-tolerant comparison still accepts.
TITLE_MATCH_MAX = 0.02
TITLE_MATCH_CURSOR_MAX = 0.10

# Dialog option rows: the game paints the hovered row's background brighter (live 2026-12-06:
# (16,28,32) -> (70,92,102)) and draws its cursor sprite over part of the text, but the yellow
# glyph pixels do not move.  Presence is therefore checked on the yellow glyph mask only: at
# least OPTION_TEXT_YELLOW_KEEP of the reference glyphs must be yellow and at least
# OPTION_TEXT_YELLOW_PREC of the crop's yellow pixels must belong to those glyphs (rejecting solid
# yellow clutter and other option rows).  Measured across all Time/Changwan screenshots: clean
# hits 1.00/1.00, hovered+cursor hits 0.87/0.80, worst non-match 0.45/0.57.
OPTION_TEXT_YELLOW_KEEP = 0.60
OPTION_TEXT_YELLOW_PREC = 0.65
_DIALOG_SEARCH_Y0 = 422
_DIALOG_SEARCH_Y1 = 640
_DIALOG_POPUP_Y1 = 520
_DIALOG_SEARCH_X_PAD = 6
_OVERLAY_WHITE_MIN = 245
_OVERLAY_SCAN_MARGIN_X = 250
_finder = None


def _sprite_finder():
    """The trade cursor sprite finder, used only to forgive differences under the game's cursor."""
    global _finder
    if _finder is None:
        from .aiming import SpriteFinder
        _finder = SpriteFinder.from_assets()
    return _finder


def region_matches(frame: Image, rect: Rect, template: Image) -> bool:
    """True when ``rect`` matches ``template`` pixel-for-pixel, except under one game-cursor-sized box.

    The game draws its own cursor over whatever the mouse rests on.  A window title or dialog line
    that differs only inside a box fitting one cursor sprite is still present; anything else (a
    closed window, another dialog, a larger overlay) is absent.
    """
    crop = rect.crop(frame)
    if crop.shape != template.shape:
        return False
    differs = np.any(crop != template, axis=-1)
    if not differs.any():
        return True
    ys, xs = np.nonzero(differs)
    x0, x1 = int(xs.min()) + rect.x, int(xs.max()) + rect.x
    y0, y1 = int(ys.min()) + rect.y, int(ys.max()) + rect.y
    if x1 - x0 >= _CURSOR_SIZE + _CURSOR_MARGIN or y1 - y0 >= _CURSOR_SIZE + _CURSOR_MARGIN:
        return False
    hit = _sprite_finder().find(
        frame, Rect(x0 - _CURSOR_SIZE, y0 - _CURSOR_SIZE, 3 * _CURSOR_SIZE, 3 * _CURSOR_SIZE))
    if hit is None:
        return False
    tx, ty = hit[0], hit[1]
    m = _CURSOR_MARGIN
    return tx - m <= x0 and x1 < tx + _CURSOR_SIZE + m and ty - m <= y0 and y1 < ty + _CURSOR_SIZE + m


def _locate(frame: Image, template: Image) -> tuple[int, int] | None:
    """The top-left of ``template`` anywhere in ``frame``, or None.

    The game draws its own cursor over whatever the mouse rests on, so a match that differs only
    under a cursor sprite is still accepted.  Anything else above ``TITLE_MATCH_MAX`` is absent.
    """
    scores = cv2.matchTemplate(np.ascontiguousarray(frame), template, cv2.TM_SQDIFF_NORMED)
    scores = np.nan_to_num(scores, nan=1.0, posinf=1.0, neginf=1.0)
    best, _, (bx, by), _ = cv2.minMaxLoc(scores)
    if float(best) <= TITLE_MATCH_MAX:
        return (bx, by)
    if float(best) <= TITLE_MATCH_CURSOR_MAX:
        rect = Rect(bx, by, template.shape[1], template.shape[0])
        if region_matches(frame, rect, template):
            return (bx, by)
    return None


def bag_window_pos(frame: Image) -> tuple[int, int] | None:
    """Top-left of the live bag's title, wherever the operator dragged the window."""
    return _locate(frame, load_storage_assets().bag_title)


def warehouse_window_pos(frame: Image) -> tuple[int, int] | None:
    """Top-left of the live warehouse window's title."""
    return _locate(frame, load_storage_assets().warehouse_title)


def bag_window_layout(frame: Image) -> tuple[tuple[int, int], bool] | None:
    """Top-left of the live bag's title and whether it is in compact (vertical) layout."""
    pos = bag_window_pos(frame)
    if pos is None:
        return None
    if not has_compact_bag():
        return (pos, False)
    toggle = load_storage_assets().bag_toggle
    if toggle is None:
        return (pos, False)
    if region_matches(frame, bag_toggle_rect(pos, compact=True), toggle):
        return (pos, True)
    if region_matches(frame, bag_toggle_rect(pos, compact=False), toggle):
        return (pos, False)
    return None


def bag_window_present(frame: Image) -> bool:
    return bag_window_layout(frame) is not None


def bag_overlay_present(frame: Image) -> bool:
    """True when a white-bordered game toast/banner overlaps the standalone bag's slot grid."""
    layout = bag_window_layout(frame)
    if layout is None:
        return False
    pos, compact = layout
    r0 = bag_slot_rect(0, pos, compact=compact)
    r_last = bag_slot_rect(SLOT_COUNT - 1, pos, compact=compact)
    grid_x0, grid_y0 = r0.x, r0.y
    grid_x1, grid_y1 = r_last.x + r_last.w, r_last.y + r_last.h
    h, w = frame.shape[:2]
    x0, x1 = max(0, grid_x0 - _OVERLAY_SCAN_MARGIN_X), min(w, grid_x1 + _OVERLAY_SCAN_MARGIN_X)
    y0, y1 = max(0, grid_y0), min(h, grid_y1)
    if x0 >= x1 or y0 >= y1:
        return False
    sub = frame[y0:y1, x0:x1]
    white = ((sub[..., 0] >= _OVERLAY_WHITE_MIN)
             & (sub[..., 1] >= _OVERLAY_WHITE_MIN)
             & (sub[..., 2] >= _OVERLAY_WHITE_MIN))
    run_min = overlay_white_run_min()
    for ry in range(white.shape[0]):
        row = white[ry]
        if int(row.sum()) < run_min:
            continue
        padded = np.concatenate(([False], row, [False]))
        starts = np.flatnonzero(padded[1:] & ~padded[:-1])
        ends = np.flatnonzero(~padded[1:] & padded[:-1])
        for s, e in zip(starts, ends):
            ax0, ax1 = x0 + int(s), x0 + int(e)
            if (ax1 - ax0) >= run_min and ax1 > grid_x0 and ax0 < grid_x1:
                return True
    return False


def warehouse_window_present(frame: Image) -> bool:
    return warehouse_window_pos(frame) is not None


def _yellow_glyphs(image: Image) -> np.ndarray:
    """The bright yellow pixels the game uses for dialog option text."""
    return (image[..., 0] > 200) & (image[..., 1] > 200) & (image[..., 2] < 120)


def option_text_present(frame: Image, rect: Rect, template: Image) -> bool:
    """True when ``rect`` still shows the option text, even while the game cursor hovers it.

    The hover highlight changes the background and the sprite covers a part of the glyphs, so the
    comparison is on the yellow glyph mask: a wrong dialog or a closed one keeps none of it.
    """
    crop = rect.crop(frame)
    if crop.shape != template.shape:
        return False
    ref = _yellow_glyphs(template)
    total = int(ref.sum())
    if total == 0:
        return False
    crop_y = _yellow_glyphs(crop)
    crop_total = int(crop_y.sum())
    if crop_total == 0:
        return False
    kept = int((crop_y & ref).sum())
    return (kept >= OPTION_TEXT_YELLOW_KEEP * total
            and kept >= OPTION_TEXT_YELLOW_PREC * crop_total)


def locate_option_text(frame: Image, expected_rect: Rect, template: Image) -> Rect | None:
    """Live rect of a yellow dialog option inside the dialog column, or None.

    Dialogs shift option rows vertically depending on whether an NPC portrait is shown (+20 px on
    Changwan without a portrait) or how many lines the intro wraps.  Checks ``expected_rect`` first
    and falls back to searching the dialog column's yellow glyph mask.
    """
    if option_text_present(frame, expected_rect, template):
        return expected_rect
    h, w = frame.shape[:2]
    th, tw = template.shape[:2]
    x0 = max(0, expected_rect.x - _DIALOG_SEARCH_X_PAD)
    x1 = min(w, expected_rect.x + expected_rect.w + _DIALOG_SEARCH_X_PAD)
    y0 = max(0, _DIALOG_SEARCH_Y0)
    y1 = min(h, _DIALOG_SEARCH_Y1)
    if x1 - x0 < tw or y1 - y0 < th:
        return None
    ref = _yellow_glyphs(template)
    if not ref.any():
        return None
    sub_y = _yellow_glyphs(frame[y0:y1, x0:x1])
    if not sub_y.any():
        return None
    scores = cv2.matchTemplate(sub_y.astype(np.float32), ref.astype(np.float32), cv2.TM_CCORR)
    _, _, _, (bx, by) = cv2.minMaxLoc(scores)
    cand = Rect(x0 + bx, y0 + by, tw, th)
    return cand if option_text_present(frame, cand, template) else None


def flag_dialog_option_rect(frame: Image) -> Rect | None:
    return locate_option_text(frame, flag_option_text_rect(),
                              load_storage_assets().flag_option_text)


def npc_dialog_option_rect(frame: Image) -> Rect | None:
    return locate_option_text(frame, npc_option_text_rect(),
                              load_storage_assets().npc_option_text)


def flag_dialog_present(frame: Image) -> bool:
    return flag_dialog_option_rect(frame) is not None


def npc_dialog_present(frame: Image) -> bool:
    return npc_dialog_option_rect(frame) is not None


def locate_popup_text(frame: Image) -> Rect | None:
    """Live rect of the "不能帮你保存这样东西。" popup text inside the dialog box, or None."""
    a = load_storage_assets()
    expected = popup_text_rect()
    if region_matches(frame, expected, a.popup_text):
        return expected
    h, w = frame.shape[:2]
    th, tw = a.popup_text.shape[:2]
    x0 = max(0, expected.x - _DIALOG_SEARCH_X_PAD)
    x1 = min(w, expected.x + expected.w + _DIALOG_SEARCH_X_PAD)
    y0 = max(0, _DIALOG_SEARCH_Y0)
    y1 = min(h, _DIALOG_POPUP_Y1)
    if x1 - x0 < tw or y1 - y0 < th:
        return None
    sub = np.ascontiguousarray(frame[y0:y1, x0:x1])
    scores = cv2.matchTemplate(sub, a.popup_text, cv2.TM_SQDIFF_NORMED)
    scores = np.nan_to_num(scores, nan=1.0, posinf=1.0, neginf=1.0)
    best, _, (bx, by), _ = cv2.minMaxLoc(scores)
    if float(best) > TITLE_MATCH_CURSOR_MAX:
        return None
    cand = Rect(x0 + bx, y0 + by, tw, th)
    return cand if region_matches(frame, cand, a.popup_text) else None


def popup_present(frame: Image) -> bool:
    return locate_popup_text(frame) is not None


def _slot_state(frame: Image, rect: Rect, empty_template: Image) -> SlotState:
    inner = slot_inner(rect).crop(frame)
    ref = slot_inner(Rect(0, 0, slot_size(), slot_size())).crop(empty_template)
    if np.array_equal(inner, ref):
        return "empty"
    non_bg = int(np.count_nonzero(np.any(inner != np.array(empty_bg_rgb()), axis=-1)))
    return "occupied" if non_bg > empty_nonbg_max() else "unknown"


def bag_slots(frame: Image, *, in_warehouse: bool = False) -> tuple[SlotState, ...]:
    """The 20 slots of the standalone bag, or of the bag shown inside the warehouse window.

    A frame without the owning window's title gets all ``unknown`` (the caller must stop).
    """
    a = load_storage_assets()
    if in_warehouse:
        pos = warehouse_window_pos(frame)
        if pos is None:
            return ("unknown",) * 20
        rects, templates = (lambda i: warehouse_bag_slot_rect(i, pos)), a.empty_bag_in_warehouse
    else:
        layout = bag_window_layout(frame)
        if layout is None:
            return ("unknown",) * 20
        pos, compact = layout
        rects, templates = (lambda i: bag_slot_rect(i, pos, compact=compact)), a.empty_bag
    return tuple(_slot_state(frame, rects(i), templates[i]) for i in range(20))


def warehouse_page_slots(frame: Image) -> tuple[SlotState, ...]:
    """The 20 slots of the warehouse page currently shown on the left."""
    a = load_storage_assets()
    pos = warehouse_window_pos(frame)
    if pos is None:
        return ("unknown",) * 20
    return tuple(_slot_state(frame, warehouse_slot_rect(i, pos), a.empty_warehouse[i])
                 for i in range(20))


@dataclass(frozen=True)
class PageButton:
    page: int                 # 1..25
    rect: Rect                # the click target
    selected: bool | None     # None: neither the selected nor the unselected strip matched
    verified: bool            # False for rows 2/3 until storage-09 has been measured


def page_buttons(frame: Image) -> tuple[PageButton, ...]:
    """The 25 page-number buttons at the live warehouse title's position (empty without it)."""
    a = load_storage_assets()
    pos = warehouse_window_pos(frame)
    if pos is None:
        return ()
    out = []
    for page in range(1, page_buttons_per_row() * page_button_rows() + 1):
        rect = page_button_rect(page, pos)
        strip = page_strip_rect(rect).crop(frame)
        if np.array_equal(strip, a.page_selected):
            selected: bool | None = True
        elif np.array_equal(strip, a.page_unselected):
            selected = False
        else:
            selected = None
        out.append(PageButton(page, rect, selected, page_button_verified(page)))
    return tuple(out)


def find_npc(frame: Image) -> tuple[int, int] | None:
    """Centre of the warehouse manager in the fixed warehouse scene, or None.

    Matches only the manager's figure sub-crop (``NPC_BODY_IN_SPRITE`` inside ``npc_sprite``) with
    ``TM_CCOEFF_NORMED`` so hover highlighting, the red hovered nameplate, nearby player names,
    stall bubbles behind the NPC, and the game's cursor over the NPC do not trip the guard while
    aiming.  A second match at least 40 px away at or above ``NPC_CORR_MIN`` is ambiguous and
    counts as not found (fail closed).
    """
    a = load_storage_assets()
    roi = NPC_SEARCH_RECT
    sub = roi.crop(frame)
    inner = NPC_BODY_IN_SPRITE
    body = np.ascontiguousarray(inner.crop(a.npc_sprite))
    sh, sw = a.npc_sprite.shape[:2]
    th, tw = body.shape[:2]
    if sub.shape[0] < th or sub.shape[1] < tw:
        return None
    scores = cv2.matchTemplate(np.ascontiguousarray(sub), body, cv2.TM_CCOEFF_NORMED)
    scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, best, _, (bx, by) = cv2.minMaxLoc(scores)
    if float(best) < NPC_CORR_MIN:
        return None
    rest = scores.copy()
    rest[max(0, by - 40 + 1):by + 40, max(0, bx - 40 + 1):bx + 40] = -1.0
    if float(rest.max()) >= NPC_CORR_MIN:
        return None
    sprite_x = roi.x + bx - inner.x
    sprite_y = roi.y + by - inner.y
    return (sprite_x + sw // 2, sprite_y + sh // 2)


def flag_present(frame: Image, slot: int, *, in_warehouse: bool = False) -> bool:
    """Slots 0/1 must each hold a single-point guidance flag (any known colour, in either order)."""
    if slot not in (0, 1):
        return False
    a = load_storage_assets()
    if in_warehouse:
        pos = warehouse_window_pos(frame)
        if pos is None:
            return False
        rect = warehouse_bag_slot_rect(slot, pos)
        refs = a.flag_icons_warehouse
        empty0 = a.empty_bag_in_warehouse[0]
    else:
        layout = bag_window_layout(frame)
        if layout is None:
            return False
        pos, compact = layout
        rect = bag_slot_rect(slot, pos, compact=compact)
        refs = a.flag_icons
        empty0 = a.empty_bag[0]
    local_inner = flag_interior(Rect(0, 0, slot_size(), slot_size()))
    # Mask out slot 0's corner-decoration pixels so templates from slot 0 and non-corner slots
    # both match bit-for-bit regardless of which colour flag sits in slot 0 vs slot 1.
    clean = np.all(local_inner.crop(empty0) == np.array(empty_bg_rgb(), dtype=np.uint8), axis=-1)
    crop = flag_interior(rect).crop(frame)
    if crop.shape[:2] != clean.shape:
        return False
    crop_clean = crop[clean]
    return any(np.array_equal(crop_clean, local_inner.crop(ref)[clean]) for ref in refs)
