"""The trade window can be dragged; every trade control is found relative to its title band.

2026-12-09 real-machine evidence (`logs/diag/silver-guard-20261209-085940-337754.png`): the player
dragged the trade dialog 27 px left and 8 px up from the reference screenshots.  The window was open
and pixel-identical, but `trade_window_present` compared the title band at the fixed reference
position and refused.  These tests pin the new behaviour: locate the band anywhere in the frame and
shift every trade rect by the same offset, exactly like the bag / warehouse windows.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from mhxy_trade.assets import load_assets
from mhxy_trade.imaging import load_png
from mhxy_trade.layout import (checkbox_rect, dialog_rect, reference_title_band_rect,
                               reset_trade_origin, set_trade_origin, silver_rect, slot_rect,
                               title_band_rect, trade_origin)
from mhxy_trade.server import use_server
from mhxy_trade.ui_state import checkbox_state, detect_view, title_band_diff_count, trade_window_present

SHOTS = Path(__file__).resolve().parent.parent / "docs" / "reference" / "screenshots"
CHANGWAN = SHOTS / "changwan"


def shot(path: Path):
    return load_png(path)


def dragged(frame, dx: int, dy: int):
    """`frame` with the whole trade dialog moved by (dx, dy); the scene behind the old spot is black."""
    r = dialog_rect()
    out = frame.copy()
    patch = frame[r.y:r.y + r.h, r.x:r.x + r.w].copy()
    out[r.y:r.y + r.h, r.x:r.x + r.w] = 0
    out[r.y + dy:r.y + dy + r.h, r.x + dx:r.x + dx + r.w] = patch
    return out


@pytest.fixture
def changwan():
    with use_server("changwan"):
        yield


def test_a_dragged_changwan_window_is_found_and_its_controls_follow(changwan):
    ref = shot(CHANGWAN / "01-trade-empty.png")
    frame = dragged(ref, -27, -8)

    assert trade_window_present(frame)                    # used to be refused at the fixed position
    assert trade_origin() == (-27, -8)
    assert (title_band_rect().x, title_band_rect().y) == (255 - 27, 262 - 8)
    assert title_band_diff_count(frame) == 0
    assert detect_view(frame) == "items"
    assert checkbox_state(frame, "own", "items") == "unchecked"
    assert np.array_equal(slot_rect("other", 0).crop(frame), load_assets().empty_slot)


def test_the_origin_returns_to_the_reference_position(changwan):
    ref = shot(CHANGWAN / "01-trade-empty.png")
    assert trade_window_present(dragged(ref, -27, -8))
    assert trade_origin() == (-27, -8)

    assert trade_window_present(ref)
    assert trade_origin() == (0, 0)
    assert (title_band_rect().x, title_band_rect().y) == (255, 262)


def test_a_frame_without_the_window_changes_nothing(changwan):
    bag = shot(CHANGWAN / "06-bag-open.png")
    assert not trade_window_present(bag)
    assert trade_origin() == (0, 0)


def test_a_dragged_time_window_is_found():
    ref = shot(SHOTS / "01-window-just-opened-empty.png")
    frame = dragged(ref, 35, 20)

    assert trade_window_present(frame)
    assert trade_origin() == (35, 20)
    assert detect_view(frame) == "items"


def test_every_trade_rect_follows_the_origin(changwan):
    reset_trade_origin()
    before = {name: rect() for name, rect in {
        "slot": lambda: slot_rect("other", 0),
        "silver": lambda: silver_rect("own"),
        "checkbox": lambda: checkbox_rect("own", "items"),
        "band": title_band_rect,
    }.items()}
    set_trade_origin((10, -6))
    try:
        for name, rect in before.items():
            moved = {"slot": lambda: slot_rect("other", 0), "silver": lambda: silver_rect("own"),
                     "checkbox": lambda: checkbox_rect("own", "items"),
                     "band": title_band_rect}[name]()
            assert (moved.x, moved.y) == (rect.x + 10, rect.y - 6), name
        assert reference_title_band_rect().x == 255   # the reference position stays origin-free
    finally:
        reset_trade_origin()


def test_tooltip_search_rect_keeps_full_width_when_dragged_to_left_edge(changwan):
    # Real-machine 2026-12-09 (22:28:15, origin=(-211, -159)): dragging near the left edge shrank
    # tooltip_search_rect(0) to 293 px (< 341 px tooltip width), making find_tooltip fail 4 times.
    from mhxy_trade.layout import tooltip_search_rect

    reset_trade_origin()
    ref_w = tooltip_search_rect(0).w
    set_trade_origin((-211, -159))
    try:
        moved = tooltip_search_rect(0)
        assert moved.x == 0 and moved.w == ref_w and moved.w >= 341
    finally:
        reset_trade_origin()


def test_changwan_ui_state_tolerates_subpixel_drag_jitter_but_rejects_occlusion(changwan):
    # Real-machine 2026-12-09 (22:28:15 / 22:28:54 / 22:31:24): dragging Changwan to odd x/y
    # shifted 1-4 anti-aliased edge pixels by 1-55 RGB while real state changes differ by >25%.
    from mhxy_trade.layout import trade_button_rect, view_probe_rect
    from mhxy_trade.ui_state import trade_button_state

    frame = shot(CHANGWAN / "01-trade-empty.png").copy()
    cb = checkbox_rect("own", "items")
    for dy in (0, 1, 18, 19):
        frame[cb.y + dy, cb.x + 19] = np.clip(frame[cb.y + dy, cb.x + 19].astype(int) - 1, 0, 255)
    vp = view_probe_rect("items")
    frame[vp.y + 2, vp.x + 8] = (8, 10, 14)
    btn = trade_button_rect()
    frame[btn.y + 5, btn.x + 36] = (69, 69, 69)

    assert checkbox_state(frame, "own", "items") == "unchecked"
    assert detect_view(frame) == "items"
    assert trade_button_state(frame) == "disabled"

    # Real occlusion (e.g. a tooltip or cursor covering part of the control) must still fail closed.
    occluded = frame.copy()
    occluded[cb.y:cb.y + 8, cb.x:cb.x + 8] = 0
    assert checkbox_state(occluded, "own", "items") == "unknown"
    occluded_vp = frame.copy()
    occluded_vp[vp.y:vp.y + 10, vp.x:vp.x + 10] = 0
    with pytest.raises(ValueError, match="unknown view"):
        detect_view(occluded_vp)


def test_changwan_title_band_tolerates_tiny_subpixel_drift_but_rejects_occlusion(changwan):
    frame = shot(CHANGWAN / "01-trade-empty.png").copy()
    tb = title_band_rect()
    # Two pixels far apart (>33 px, so not a cursor box) shifted by 2 RGB units:
    frame[tb.y + 2, tb.x + 10] = np.clip(frame[tb.y + 2, tb.x + 10].astype(int) - 2, 0, 255)
    frame[tb.y + 20, tb.x + 400] = np.clip(frame[tb.y + 20, tb.x + 400].astype(int) + 2, 0, 255)
    assert trade_window_present(frame)

    occluded = frame.copy()
    occluded[tb.y:tb.y + 10, tb.x + 100:tb.x + 160] = 0
    assert not trade_window_present(occluded)


def test_allow_search_false_checks_known_and_default_without_full_scan(changwan):
    ref = shot(CHANGWAN / "01-trade-empty.png")
    moved = dragged(ref, -27, -8)

    reset_trade_origin()
    # Unknown dragged spot is skipped when allow_search=False, found when allow_search=True.
    assert not trade_window_present(moved, allow_search=False)
    assert trade_window_present(moved, allow_search=True)
    assert trade_origin() == (-27, -8)

    # Once remembered, allow_search=False matches immediately at the remembered spot...
    assert trade_window_present(moved, allow_search=False)
    # ...and also recognizes a return to the default position without a full scan.
    assert trade_window_present(ref, allow_search=False)
    assert trade_origin() == (0, 0)


def test_coarse_locate_finds_dragged_window_with_cursor_and_rejects_warehouse():
    from tests.helpers import paint_cursor

    reset_trade_origin()
    ref = shot(SHOTS / "01-window-just-opened-empty.png")
    moved = dragged(ref, 35, 20)
    tb = reference_title_band_rect()
    paint_cursor(moved, (tb.x + 35 + 120, tb.y + 20 + 5))

    assert trade_window_present(moved)
    assert trade_origin() == (35, 20)

    reset_trade_origin()
    wh = shot(SHOTS / "storage-03-warehouse-open.png")
    assert not trade_window_present(wh)
