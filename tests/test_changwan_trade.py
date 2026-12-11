"""Changwan-server trade windows, measured on docs/reference/screenshots/changwan/01..05."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from mhxy_trade.assets import ASSET_DIR, load_assets
from mhxy_trade.imaging import load_png
from mhxy_trade.layout import (cancel_button_rect, checkbox_rect, dialog_rect, neutral_rect, park_point,
                               qty_rect, silver_rect, slot_rect, summon_row_rect, tab_rect,
                               title_band_rect, tooltip_search_rect, trade_button_rect,
                               view_probe_rect)
from mhxy_trade.model import Rect
from mhxy_trade.server import use_server
from mhxy_trade.ui_state import checkbox_state, detect_view, trade_button_state, trade_window_present

SHOTS = Path(__file__).resolve().parent.parent / "docs" / "reference" / "screenshots" / "changwan"


def shot(name: str):
    return load_png(SHOTS / name)


def crop(image, rect: Rect):
    return rect.crop(image)


@pytest.fixture
def changwan():
    with use_server("changwan"):
        yield


@pytest.mark.parametrize("name", ["01-trade-empty.png", "02-trade-other-confirmed.png",
                                  "03-trade-both-confirmed.png", "04-trade-summons.png",
                                  "05-trade-tooltip.png"])
def test_window_present_on_the_trade_shots(changwan, name):
    assert trade_window_present(shot(name))


@pytest.mark.parametrize("name", ["06-bag-open.png", "07-warehouse-open.png", "08-warehouse-empty-page.png"])
def test_window_absent_on_the_bag_and_warehouse_shots(changwan, name):
    assert not trade_window_present(shot(name))


@pytest.mark.parametrize("name,view", [("01-trade-empty.png", "items"),
                                       ("02-trade-other-confirmed.png", "items"),
                                       ("03-trade-both-confirmed.png", "items"),
                                       ("04-trade-summons.png", "summons")])
def test_view_detection(changwan, name, view):
    assert detect_view(shot(name)) == view


@pytest.mark.parametrize("name,own,other,button", [
    ("01-trade-empty.png", "unchecked", "unchecked", "disabled"),
    ("02-trade-other-confirmed.png", "unchecked", "checked", "disabled"),
    ("03-trade-both-confirmed.png", "checked", "checked", "enabled"),
])
def test_items_view_states(changwan, name, own, other, button):
    frame = shot(name)
    assert checkbox_state(frame, "own", "items") == own
    assert checkbox_state(frame, "other", "items") == other
    assert trade_button_state(frame) == button


def test_summons_view_states(changwan):
    frame = shot("04-trade-summons.png")
    assert checkbox_state(frame, "own", "summons") == "unchecked"
    # The other side had already confirmed before the view switched to summons.
    assert checkbox_state(frame, "other", "summons") == "checked"
    assert trade_button_state(frame) == "disabled"


def test_geometry(changwan):
    assert dialog_rect() == Rect(251, 261, 534, 362)
    assert title_band_rect() == Rect(255, 262, 526, 26)
    assert neutral_rect() == Rect(530, 610, 100, 11)
    assert park_point() == (900, 540)
    for i, x in enumerate((264, 324, 384)):
        assert slot_rect("own", i) == Rect(x, 336, 56, 56)
        assert slot_rect("other", i) == Rect(x, 526, 56, 56)
    for i, x in enumerate((267, 327, 387)):
        assert qty_rect("own", i) == Rect(x, 397, 50, 22)
        assert qty_rect("other", i) == Rect(x, 587, 50, 22)
    assert silver_rect("own") == Rect(369, 301, 108, 22)
    assert silver_rect("other") == Rect(369, 495, 108, 22)
    assert checkbox_rect("own", "items") == Rect(455, 337, 20, 20)
    assert checkbox_rect("other", "items") == Rect(455, 527, 20, 20)
    assert checkbox_rect("own", "summons") == Rect(489, 302, 20, 20)
    assert checkbox_rect("other", "summons") == Rect(489, 492, 20, 20)
    for i, y in enumerate((336, 368, 400)):
        assert summon_row_rect("own", i) == Rect(266, y, 212, 24)
    for i, y in enumerate((522, 554, 586)):
        assert summon_row_rect("other", i) == Rect(266, y, 212, 24)
    assert tab_rect("items") == Rect(535, 299, 94, 26)
    assert tab_rect("summons") == Rect(633, 299, 94, 26)
    assert trade_button_rect() == Rect(532, 584, 94, 26)
    assert cancel_button_rect() == Rect(638, 584, 94, 26)
    assert view_probe_rect("items") == Rect(450, 552, 32, 28)
    assert view_probe_rect("summons") == Rect(484, 518, 32, 28)


def test_tooltip_search_lies_below_the_other_slots(changwan):
    for i, x in enumerate((264, 324, 384)):
        search = tooltip_search_rect(i)
        assert search.x == max(0, x - 180) and search.w == min(1036, x + 240) - search.x
        assert search.y == 582 and search.y + search.h == 820
        assert search.y >= slot_rect("other", 0).y + slot_rect("other", 0).h


def test_assets_match_the_reference_crops(changwan):
    a = load_assets()
    f1, f2, f3, f4 = (shot(n) for n in ("01-trade-empty.png", "02-trade-other-confirmed.png",
                                        "03-trade-both-confirmed.png", "04-trade-summons.png"))
    expected = {
        "title_band": crop(f1, title_band_rect()),
        "empty_slot": crop(f1, slot_rect("other", 0)),
        "empty_summon_row": crop(f4, summon_row_rect("own", 0)),
        "items_layout": crop(f1, view_probe_rect("items")),
        "summons_layout": crop(f4, view_probe_rect("summons")),
        "checkbox_checked": crop(f2, checkbox_rect("other", "items")),
        "checkbox_unchecked": crop(f1, checkbox_rect("own", "items")),
        "checkbox_unchecked_other": crop(f1, checkbox_rect("other", "items")),
        "trade_button_enabled": crop(f3, trade_button_rect()),
        "trade_button_disabled": crop(f1, trade_button_rect()),
    }
    for name, image in expected.items():
        assert np.array_equal(getattr(a, name), image), name
    # The ticked box is drawn identically on both sides and in both views (04's other side is ticked).
    assert np.array_equal(crop(f3, checkbox_rect("own", "items")),
                          crop(f3, checkbox_rect("other", "items")))
    assert np.array_equal(crop(f4, checkbox_rect("other", "summons")), a.checkbox_checked)
    # The game's cursors are shared with the time server.
    for name in ("cursor_sprite", "cursor_sprite_mask", "cursor_ibeam", "cursor_ibeam_mask"):
        assert np.array_equal(getattr(a, name), load_png(ASSET_DIR / f"{name}.png")), name


def test_time_geometry_is_unchanged(changwan):
    with use_server("time"):
        assert slot_rect("own", 0) == Rect(124, 135, 52, 52)
        assert checkbox_rect("own", "items") == Rect(299, 135, 22, 22)
        assert tooltip_search_rect(0) == Rect(0, 92, 351, 239)
