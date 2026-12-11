"""Changwan-server bag / warehouse screens, measured on docs/reference/screenshots/changwan/06..08."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from mhxy_trade.imaging import load_png
from mhxy_trade.model import Rect
from mhxy_trade.server import use_server
from mhxy_trade.storage_assets import load_storage_assets
from mhxy_trade.storage_layout import (bag_slot_rect, empty_bg_rgb, page_button_rect,
                                       page_button_verified, page_buttons_per_row,
                                       page_button_rows, page_strip_rect, slot_inner, slot_size,
                                       warehouse_bag_slot_rect, warehouse_close_rect,
                                       warehouse_slot_rect)
from mhxy_trade.storage_ui import (bag_slots, bag_window_pos, bag_window_present,
                                   flag_present, page_buttons, warehouse_page_slots,
                                   warehouse_window_pos, warehouse_window_present)

SHOTS = Path(__file__).resolve().parent.parent / "docs" / "reference" / "screenshots" / "changwan"


def shot(name: str):
    return load_png(SHOTS / name)


@pytest.fixture
def f06():
    return shot("06-bag-open.png")


@pytest.fixture
def f07():
    return shot("07-warehouse-open.png")


@pytest.fixture
def f08():
    return shot("08-warehouse-empty-page.png")


@pytest.fixture
def changwan():
    with use_server("changwan"):
        yield


def test_bag_window_on_the_bag_shot(changwan, f06):
    assert bag_window_pos(f06) == (485, 254)
    assert bag_window_present(f06)
    assert warehouse_window_pos(f06) is None


def test_bag_window_absent_on_the_warehouse_shots(changwan, f07, f08):
    assert not bag_window_present(f07)
    assert not bag_window_present(f08)


def test_warehouse_window_on_the_warehouse_shots(changwan, f07, f08):
    assert warehouse_window_pos(f07) == (504, 182)
    assert warehouse_window_pos(f08) == (504, 182)
    assert warehouse_window_present(f07) and warehouse_window_present(f08)


def test_standalone_bag_slots(changwan, f06):
    states = bag_slots(f06)
    assert len(states) == 20
    assert list(states) == ["occupied"] * 11 + ["empty"] * 4 + ["occupied"] * 5
    assert "unknown" not in states


def test_bag_inside_the_warehouse(changwan, f07, f08):
    for frame in (f07, f08):
        states = bag_slots(frame, in_warehouse=True)
        assert list(states) == ["occupied"] * 11 + ["empty"] * 4 + ["occupied"] * 5
        assert "unknown" not in states


def test_warehouse_page_slots(changwan, f07, f08):
    page1 = warehouse_page_slots(f07)
    occupied = {i for i, state in enumerate(page1) if state == "occupied"}
    assert occupied == {0, 1, 2, 3, 5, 9, 12, 14, 15, 16, 17}
    assert "unknown" not in page1
    assert set(warehouse_page_slots(f08)) == {"empty"}


def test_flags_are_recognised_in_both_windows(changwan, f06, f07):
    for frame in (f06, f07):
        assert flag_present(frame, 0, in_warehouse=frame is f07)
        assert flag_present(frame, 1, in_warehouse=frame is f07)
        assert not flag_present(frame, 2, in_warehouse=frame is f07)


def test_page_buttons_on_page_one(changwan, f07):
    buttons = page_buttons(f07)
    assert len(buttons) == 25
    by_page = {b.page: b for b in buttons}
    assert by_page[1].selected is True
    for page in range(2, 8):
        assert by_page[page].selected is False, page
    for page in range(8, 26):
        assert by_page[page].selected is None, page
    assert all(b.verified for b in buttons)


def test_page_buttons_on_page_two(changwan, f08):
    by_page = {b.page: b for b in page_buttons(f08)}
    assert by_page[1].selected is False
    assert by_page[2].selected is True


def test_storage_geometry(changwan):
    assert slot_size() == 56
    assert slot_inner(Rect(0, 0, 56, 56)) == Rect(6, 6, 44, 44)
    assert empty_bg_rgb() == (177, 185, 224)
    assert bag_slot_rect(0) == Rect(500, 326, 56, 56)
    assert bag_slot_rect(19) == Rect(500 + 4 * 55, 326 + 3 * 55, 56, 56)
    assert warehouse_slot_rect(0) == Rect(210, 284, 56, 56)
    assert warehouse_bag_slot_rect(0) == Rect(549, 284, 56, 56)
    assert warehouse_close_rect() == Rect(827, 181, 18, 17)
    assert page_button_rect(1) == Rect(221, 566, 114, 26)
    assert page_button_rect(5) == Rect(221 + 4 * 115, 566, 114, 26)
    assert page_button_rect(6) == Rect(221, 566 + 27, 114, 26)
    assert page_button_rect(25) == Rect(221 + 4 * 115, 566 + 4 * 27, 114, 26)
    assert page_buttons_per_row() == 5 and page_button_rows() == 5
    assert page_button_verified(25) and page_button_verified(1)
    assert page_strip_rect(page_button_rect(1)) == Rect(229, 574, 4, 10)


def test_storage_assets(changwan, f06, f07, f08):
    a = load_storage_assets()
    assert a.bag_title.shape[:2] == (20, 66)
    assert a.warehouse_title.shape[:2] == (14, 30)
    assert a.flag_icon_0.shape[:2] == (56, 56)
    assert a.flag_icon_0_warehouse.shape[:2] == (56, 56)
    assert all(img.shape[:2] == (56, 56) for img in a.empty_warehouse)
    assert all(img.shape[:2] == (56, 56) for img in a.empty_bag)
    assert a.page_selected.shape[:2] == (10, 4)
    assert a.page_unselected.shape[:2] == (10, 4)
    assert not np.array_equal(a.page_selected, a.page_unselected)
    # Shared dialogs and the manager come from the time-server directory.
    with use_server("time"):
        shared = load_storage_assets()
    for name in ("flag_option_text", "npc_option_text", "popup_text", "npc_sprite"):
        assert np.array_equal(getattr(a, name), getattr(shared, name)), name
    # Empty slots are identical on all three grids; the reference page carries the corner decoration.
    assert np.array_equal(a.empty_warehouse[0], a.empty_bag[0])
    assert np.array_equal(a.empty_warehouse[0][6:50, 6:50], f08[290:334, 216:260])


def test_time_storage_geometry_is_unchanged(changwan):
    with use_server("time"):
        assert slot_size() == 52
        assert slot_inner(Rect(0, 0, 52, 52)) == Rect(6, 6, 38, 38)
        assert empty_bg_rgb() == (185, 177, 218)
        assert bag_slot_rect(0) == Rect(503, 348, 52, 52)
        assert warehouse_slot_rect(0) == Rect(238, 346, 52, 52)
        assert page_button_rect(1) == Rect(239, 555, 20, 22)
        assert page_buttons_per_row() == 10 and page_button_rows() == 3
        assert page_button_verified(10) and not page_button_verified(11)
        assert page_strip_rect(page_button_rect(1)) == Rect(251, 561, 4, 10)
        assert len(load_storage_assets().empty_warehouse) == 20
