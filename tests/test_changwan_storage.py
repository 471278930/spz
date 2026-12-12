"""Changwan-server bag / warehouse screens, measured on docs/reference/screenshots/changwan/06..08."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from mhxy_trade.imaging import load_png
from mhxy_trade.model import Rect
from mhxy_trade.server import use_server
from mhxy_trade.storage_assets import load_storage_assets
from mhxy_trade.storage_layout import (NPC_BODY_IN_SPRITE, bag_slot_rect, bag_toggle_rect,
                                       empty_bg_rgb, flag_option_text_rect, has_compact_bag,
                                       npc_option_rect, npc_option_text_rect, page_button_rect,
                                       page_button_verified, page_buttons_per_row, page_button_rows,
                                       page_strip_rect, popup_text_rect, reference_npc_sprite_rect,
                                       slot_inner, slot_size, warehouse_bag_slot_rect,
                                       warehouse_close_rect, warehouse_slot_rect)
from mhxy_trade.storage_ui import (bag_overlay_present, bag_slots, bag_window_layout,
                                   bag_window_pos, bag_window_present, find_npc,
                                   flag_dialog_option_rect, flag_dialog_present, flag_present,
                                   locate_popup_text, npc_dialog_option_rect, npc_dialog_present,
                                   page_buttons, popup_present, warehouse_page_slots,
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
def f09():
    return shot("09-bag-compact.png")


@pytest.fixture
def f10():
    return shot("10-flag-dialog.png")


@pytest.fixture
def f11():
    return shot("11-warehouse-npc.png")


@pytest.fixture
def f12():
    return shot("12-npc-dialog.png")


@pytest.fixture
def f13():
    return shot("13-popup.png")


@pytest.fixture
def f14():
    return shot("14-flag-dialog-no-portrait.png")


@pytest.fixture
def changwan():
    with use_server("changwan"):
        yield


def test_bag_window_on_the_bag_shot(changwan, f06, f09):
    assert bag_window_pos(f06) == (485, 254)
    assert bag_window_layout(f06) == ((485, 254), False)
    assert bag_window_present(f06)
    assert warehouse_window_pos(f06) is None
    assert bag_window_pos(f09) == (151, 196)
    assert bag_window_layout(f09) == ((151, 196), True)
    assert bag_window_present(f09)
    assert warehouse_window_pos(f09) is None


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


def test_compact_bag_slots_flags_and_moved_window(changwan, f09):
    expected = tuple("empty" if i in {12, 15, 19} else "occupied" for i in range(20))
    assert bag_slots(f09) == expected
    assert not bag_overlay_present(f09)
    assert flag_present(f09, 0)
    assert flag_present(f09, 1)
    assert not flag_present(f09, 2)

    moved = np.roll(f09, shift=(20, 40), axis=(0, 1))
    assert bag_window_layout(moved) == ((191, 216), True)
    assert bag_slots(moved) == expected
    assert flag_present(moved, 0) and flag_present(moved, 1)

    with_toast = f09.copy()
    with_toast[500, 30:350] = (255, 255, 255)
    assert bag_overlay_present(with_toast)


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


def test_flags_are_recognised_in_both_windows(changwan, f06, f07, f09):
    for frame in (f06, f07, f09):
        in_wh = frame is f07
        assert flag_present(frame, 0, in_warehouse=in_wh)
        assert flag_present(frame, 1, in_warehouse=in_wh)
        assert not flag_present(frame, 2, in_warehouse=in_wh)


def test_flags_accept_any_known_colour_in_either_slot_and_reject_synthesised_flags(changwan, f06, f07, f09):
    a = load_storage_assets()
    # Swap yellow/cyan/red/purple into slot 0 and slot 1 in both standalone bag and warehouse right bag.
    for frame, rect_fn, in_wh in (
        (f06, bag_slot_rect, False),
        (f07, warehouse_bag_slot_rect, True),
    ):
        for icon0, icon1 in (
            (a.flag_icon_1, a.flag_icon_0),
            (a.extra_flag_icons[0], a.extra_flag_icons[1]),
            (a.extra_flag_icons[0], a.extra_flag_icons[0]),
        ):
            modified = frame.copy()
            r0, r1 = rect_fn(0), rect_fn(1)
            modified[r0.y:r0.y + r0.h, r0.x:r0.x + r0.w] = icon0
            modified[r1.y:r1.y + r1.h, r1.x:r1.x + r1.w] = icon1
            assert flag_present(modified, 0, in_warehouse=in_wh)
            assert flag_present(modified, 1, in_warehouse=in_wh)

    # Multi-point synthesised flags (slots 16..19 of 06-bag-open.png) must be rejected.
    for synth_slot in (16, 17, 18, 19):
        modified = f06.copy()
        rs = bag_slot_rect(synth_slot)
        r0 = bag_slot_rect(0)
        r1 = bag_slot_rect(1)
        patch = f06[rs.y:rs.y + rs.h, rs.x:rs.x + rs.w]
        modified[r0.y:r0.y + r0.h, r0.x:r0.x + r0.w] = patch
        modified[r1.y:r1.y + r1.h, r1.x:r1.x + r1.w] = patch
        assert not flag_present(modified, 0)
        assert not flag_present(modified, 1)


def test_flag_dialog_on_changwan_shot(changwan, f06, f09, f10, f14):
    assert flag_dialog_present(f10)
    assert flag_dialog_option_rect(f10) == Rect(208, 465, 78, 14)
    # Without an NPC portrait above the dialog, the game adds 20 px top padding inside the box.
    assert flag_dialog_present(f14)
    assert flag_dialog_option_rect(f14) == Rect(208, 485, 78, 14)
    assert not flag_dialog_present(f06)
    assert not flag_dialog_present(f09)

    # Hovering the option brightens the background while leaving the yellow glyphs intact.
    for frame, rect in ((f10, flag_option_text_rect()), (f14, Rect(208, 485, 78, 14))):
        hovered = frame.copy()
        row = hovered[rect.y:rect.y + rect.h, rect.x:rect.x + rect.w]
        yellow = (row[:, :, 0] > 200) & (row[:, :, 1] > 200) & (row[:, :, 2] < 120)
        lifted = row.astype(int)
        lifted[~yellow] = np.clip(lifted[~yellow] + 50, 0, 255)
        hovered[rect.y:rect.y + rect.h, rect.x:rect.x + rect.w] = lifted.astype(np.uint8)
        assert flag_dialog_present(hovered)
        assert flag_dialog_option_rect(hovered) == rect


def test_npc_dialog_on_changwan_shot(changwan, f06, f10, f12, f14):
    assert npc_dialog_present(f12)
    assert npc_dialog_option_rect(f12) == Rect(208, 487, 126, 14)
    assert not npc_dialog_present(f06)
    assert not npc_dialog_present(f10)
    assert not npc_dialog_present(f14)
    assert not flag_dialog_present(f12)

    click_rect = npc_option_rect()
    text_rect = npc_option_text_rect()
    cx, cy = click_rect.center()
    assert text_rect.x <= cx < text_rect.x + text_rect.w
    assert text_rect.y <= cy < text_rect.y + text_rect.h

    hovered = f12.copy()
    row = hovered[text_rect.y:text_rect.y + text_rect.h, text_rect.x:text_rect.x + text_rect.w]
    yellow = (row[:, :, 0] > 200) & (row[:, :, 1] > 200) & (row[:, :, 2] < 120)
    lifted = row.astype(int)
    lifted[~yellow] = np.clip(lifted[~yellow] + 50, 0, 255)
    hovered[text_rect.y:text_rect.y + text_rect.h, text_rect.x:text_rect.x + text_rect.w] = lifted.astype(np.uint8)
    assert npc_dialog_present(hovered)


def test_popup_on_changwan_shot(changwan, f07, f10, f12, f13):
    from mhxy_trade.assets import ASSET_DIR

    assert popup_present(f13)
    assert locate_popup_text(f13) == Rect(199, 435, 165, 14)
    assert not popup_present(f07)
    assert not popup_present(f10)
    assert not popup_present(f12)
    assert not flag_dialog_present(f13)
    assert not npc_dialog_present(f13)

    # Shifted popup text (e.g. +20 px without NPC portrait) is still found dynamically.
    shifted = f13.copy()
    pr = popup_text_rect()
    patch = f13[pr.y:pr.y + pr.h, pr.x:pr.x + pr.w].copy()
    shifted[pr.y:pr.y + pr.h, pr.x:pr.x + pr.w] = f13[560:560 + pr.h, pr.x:pr.x + pr.w]
    shifted[pr.y + 20:pr.y + 20 + pr.h, pr.x:pr.x + pr.w] = patch
    assert popup_present(shifted)
    assert locate_popup_text(shifted) == Rect(pr.x, pr.y + 20, pr.w, pr.h)

    # Game cursor sitting over the popup text is still tolerated by region_matches.
    with_cursor = f13.copy()
    rect = popup_text_rect()
    sprite = load_png(ASSET_DIR / "cursor_sprite.png")
    mask = load_png(ASSET_DIR / "cursor_sprite_mask.png")[:, :, 0] > 0
    sy, sx = rect.y - 4, rect.x + 60
    reg = with_cursor[sy:sy + 27, sx:sx + 27]
    reg[mask] = sprite[mask]
    assert popup_present(with_cursor)

    # Selection glow around the skipped slot 5 must not disturb empty slot 4 next to it.
    states = bag_slots(f13, in_warehouse=True)
    assert states[2] == "empty" and states[3] == "empty" and states[4] == "occupied"


def test_find_npc_on_changwan_warehouse_shot(changwan, f06, f07, f09, f10, f11):
    from mhxy_trade.assets import ASSET_DIR

    assert find_npc(f11) == (408, 422)
    for other in (f06, f07, f09, f10):
        assert find_npc(other) is None

    # Hovered manager with brighter body, red nameplate, and game cursor still matches.
    hovered = f11.copy()
    r = reference_npc_sprite_rect()
    bx = r.x + NPC_BODY_IN_SPRITE.x
    by = r.y + NPC_BODY_IN_SPRITE.y
    body = hovered[by:by + NPC_BODY_IN_SPRITE.h, bx:bx + NPC_BODY_IN_SPRITE.w]
    hovered[by:by + NPC_BODY_IN_SPRITE.h, bx:bx + NPC_BODY_IN_SPRITE.w] = np.clip(
        body.astype(int) + 32, 0, 255).astype(np.uint8)
    sprite = load_png(ASSET_DIR / "cursor_sprite.png")
    mask = load_png(ASSET_DIR / "cursor_sprite_mask.png")[:, :, 0] > 0
    reg = hovered[422:422 + 27, 408:408 + 27]
    reg[mask] = sprite[mask]
    assert find_npc(hovered) == (408, 422)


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
    assert has_compact_bag()
    assert bag_slot_rect(0) == Rect(500, 326, 56, 56)
    assert bag_slot_rect(19) == Rect(500 + 4 * 55, 326 + 3 * 55, 56, 56)
    assert bag_slot_rect(0, (151, 196), compact=True) == Rect(46, 415, 56, 56)
    assert bag_toggle_rect((485, 254), compact=False) == Rect(220, 254, 22, 20)
    assert bag_toggle_rect((151, 196), compact=True) == Rect(15, 196, 22, 20)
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
    assert a.bag_toggle is not None and a.bag_toggle.shape[:2] == (20, 22)
    assert a.warehouse_title.shape[:2] == (14, 30)
    assert a.flag_option_text.shape[:2] == (14, 78)
    assert a.npc_option_text.shape[:2] == (14, 126)
    assert a.popup_text.shape[:2] == (14, 165)
    assert a.npc_sprite.shape[:2] == (109, 84)
    assert a.flag_icon_0.shape[:2] == (56, 56)
    assert a.flag_icon_0_warehouse.shape[:2] == (56, 56)
    assert len(a.flag_icons) == 4
    assert len(a.flag_icons_warehouse) == 4
    assert all(img.shape[:2] == (56, 56) for img in a.empty_warehouse)
    assert all(img.shape[:2] == (56, 56) for img in a.empty_bag)
    assert a.page_selected.shape[:2] == (10, 4)
    assert a.page_unselected.shape[:2] == (10, 4)
    assert not np.array_equal(a.page_selected, a.page_unselected)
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
