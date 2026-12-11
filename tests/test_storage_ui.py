from pathlib import Path

import numpy as np

from mhxy_trade.imaging import load_png
from mhxy_trade.storage_ui import (
    bag_overlay_present, bag_slots, bag_window_present, find_npc, flag_dialog_present,
    flag_present, npc_dialog_present, page_buttons, popup_present, warehouse_page_slots,
    warehouse_window_present)

SHOTS = Path(__file__).resolve().parent.parent / "docs" / "reference" / "screenshots"


def shot(name: str):
    return load_png(SHOTS / name)


def test_bag_window_only_on_the_bag_screenshot():
    assert bag_window_present(shot("storage-01-bag-open.png"))
    assert not bag_window_present(shot("storage-03-warehouse-open.png"))


def test_warehouse_window_only_on_the_warehouse_screenshots():
    assert warehouse_window_present(shot("storage-03-warehouse-open.png"))
    assert warehouse_window_present(shot("storage-08-warehouse-page2.png"))
    assert not warehouse_window_present(shot("storage-01-bag-open.png"))


def test_dialog_presence_distinguishes_the_three_dialogs():
    assert flag_dialog_present(shot("storage-02-flag-dialog.png"))
    assert not flag_dialog_present(shot("storage-05-npc-dialog.png"))
    assert npc_dialog_present(shot("storage-05-npc-dialog.png"))
    assert not npc_dialog_present(shot("storage-02-flag-dialog.png"))
    assert popup_present(shot("storage-06-popup.png"))
    assert not popup_present(shot("storage-02-flag-dialog.png"))


def _hovered_option(frame, rect):
    """Simulate the game with its cursor on an option: the row highlights and the sprite covers it.

    Live 2026-12-06: moving the pointer onto "送我去那里" brightened the whole row's background and
    drew the cursor sprite over part of the text; the yellow glyph pixels stayed put.
    """
    from mhxy_trade.assets import ASSET_DIR

    x, y, w, h = rect.x, rect.y, rect.w, rect.h
    row = frame[y:y + h, x:x + w]
    yellow = (row[:, :, 0] > 200) & (row[:, :, 1] > 200) & (row[:, :, 2] < 120)
    lifted = row.astype(int)
    lifted[~yellow] = np.clip(lifted[~yellow] + 50, 0, 255)
    frame[y:y + h, x:x + w] = lifted.astype(np.uint8)
    sprite = load_png(ASSET_DIR / "cursor_sprite.png")
    mask = load_png(ASSET_DIR / "cursor_sprite_mask.png")[:, :, 0] > 0
    sy, sx = y + 4, x + 36
    region = frame[sy:sy + 27, sx:sx + 27]
    region[mask] = sprite[mask]
    return frame


def test_a_hovered_flag_option_still_reads_as_the_flag_dialog():
    from mhxy_trade.storage_layout import FLAG_OPTION_TEXT_RECT
    frame = _hovered_option(shot("storage-02-flag-dialog.png"), FLAG_OPTION_TEXT_RECT)
    assert flag_dialog_present(frame)
    assert not npc_dialog_present(frame)


def test_a_hovered_npc_option_still_reads_as_the_npc_dialog():
    from mhxy_trade.storage_layout import NPC_OPTION_TEXT_RECT
    frame = _hovered_option(shot("storage-05-npc-dialog.png"), NPC_OPTION_TEXT_RECT)
    assert npc_dialog_present(frame)
    assert not flag_dialog_present(frame)


def test_bag_slots_on_the_full_bag_screenshot():
    assert bag_slots(shot("storage-01-bag-open.png")) == ("occupied",) * 20


def test_warehouse_page_slots_page_one_and_two():
    p1 = warehouse_page_slots(shot("storage-03-warehouse-open.png"))
    assert p1 == tuple("occupied" if i in {3, 4, 5, 10, 11, 15, 16} else "empty"
                       for i in range(20))
    assert warehouse_page_slots(shot("storage-08-warehouse-page2.png")) == ("empty",) * 20


def test_adjacent_selection_glow_bleed_does_not_make_an_empty_slot_unknown():
    """Live 2026-12-06: a skipped 'cannot store' item keeps a glowing yellow border that bleeds 4 px
    into neighboring slots (and 6 px inside its own border); empty slots beside it must still read empty.
    """
    from mhxy_trade.storage_layout import warehouse_slot_rect

    frame = shot("storage-08-warehouse-page2.png")
    # Paint the 4 px outer glow of a selected slot 3 onto slot 2's right edge (rel_x 46..49)
    # and onto slot 4's left edge (rel_x 0..3) and slot 8's top edge (rel_y 0..3).
    r2 = warehouse_slot_rect(2)
    r4 = warehouse_slot_rect(4)
    r8 = warehouse_slot_rect(8)
    frame[r2.y:r2.y + 50, r2.x + 46:r2.x + 50] = (193, 165, 195)
    frame[r4.y:r4.y + 50, r4.x:r4.x + 4] = (193, 165, 195)
    frame[r8.y:r8.y + 4, r8.x:r8.x + 50] = (193, 165, 195)
    slots = warehouse_page_slots(frame)
    assert slots[2] == "empty"
    assert slots[4] == "empty"
    assert slots[8] == "empty"


def test_page_buttons_report_the_selected_page():
    p1 = page_buttons(shot("storage-03-warehouse-open.png"))
    p2 = page_buttons(shot("storage-08-warehouse-page2.png"))
    assert [b.page for b in p1[:3]] == [1, 2, 3]
    assert [b.selected for b in p1[:3]] == [True, False, False]
    assert [b.selected for b in p2[:3]] == [False, True, False]
    assert all(b.verified for b in p1[:3])


def test_find_npc_returns_the_warehouse_manager_centre():
    assert find_npc(shot("storage-04-warehouse-npc.png")) == (452, 393)
    assert find_npc(shot("storage-03-warehouse-open.png")) is None


def test_a_hovered_warehouse_manager_with_cursor_and_red_name_is_still_found():
    """Live 2026-12-06: hovering the manager brightens him, turns his name red, and puts the cursor on him."""
    from mhxy_trade.assets import ASSET_DIR
    from mhxy_trade.storage_layout import NPC_SPRITE_RECT

    frame = shot("storage-04-warehouse-npc.png")
    x, y, w, h = NPC_SPRITE_RECT.x, NPC_SPRITE_RECT.y, NPC_SPRITE_RECT.w, NPC_SPRITE_RECT.h
    # Live measured lift on the hovered NPC body: ~+30..+33 RGB, plus red nameplate at the bottom.
    body = frame[y + 13:y + 88, x + 18:x + 68]
    frame[y + 13:y + 88, x + 18:x + 68] = np.clip(body.astype(int) + 32, 0, 255).astype(np.uint8)
    frame[y + 90:y + 107, x + 10:x + 76] = (220, 25, 25)
    sprite = load_png(ASSET_DIR / "cursor_sprite.png")
    mask = load_png(ASSET_DIR / "cursor_sprite_mask.png")[:, :, 0] > 0
    region = frame[393:393 + 27, 452:452 + 27]
    region[mask] = sprite[mask]
    assert find_npc(frame) == (452, 393)


def test_find_npc_returns_none_on_blank_frames():
    assert find_npc(np.zeros((831, 1036, 3), dtype=np.uint8)) is None
    assert find_npc(np.full((831, 1036, 3), 255, dtype=np.uint8)) is None


def test_flag_icons_are_per_slot_and_per_grid():
    bag = shot("storage-01-bag-open.png")
    wh = shot("storage-08-warehouse-page2.png")
    assert flag_present(bag, 0) and flag_present(bag, 1)
    assert not flag_present(bag, 2)
    assert flag_present(wh, 0, in_warehouse=True)
    assert flag_present(wh, 1, in_warehouse=True)


def moved(frame, dy: int, dx: int = 0):
    """The same screen with its draggable window carried to another place.

    The live game lets the operator drag the bag and warehouse windows; the 2026-12-06 run had the
    bag 16 px higher than the reference screenshot, which broke every fixed pixel coordinate.
    """
    return np.roll(frame, shift=(dy, dx), axis=(0, 1))


def test_a_moved_bag_window_is_still_found_and_measured():
    bag = moved(shot("storage-01-bag-open.png"), -16, -7)
    assert bag_window_present(bag)
    assert bag_slots(bag) == ("occupied",) * 20
    assert flag_present(bag, 0) and flag_present(bag, 1)
    assert not flag_present(bag, 2)


def test_a_moved_warehouse_window_is_still_found_and_measured():
    wh = moved(shot("storage-08-warehouse-page2.png"), -16, -7)
    assert warehouse_window_present(wh)
    assert warehouse_page_slots(wh) == ("empty",) * 20
    assert flag_present(wh, 0, in_warehouse=True)
    assert flag_present(wh, 1, in_warehouse=True)
    buttons = page_buttons(wh)
    assert [b.page for b in buttons[:3]] == [1, 2, 3]
    assert [b.selected for b in buttons[:3]] == [False, True, False]


def _paint_toast(frame, x0: int, y0: int, x1: int) -> None:
    frame[y0, x0:x1] = (255, 255, 255)
    frame[y0 + 1:y0 + 23, x0:x1] = (40, 60, 75)
    frame[y0 + 23, x0:x1] = (255, 255, 255)


def test_bag_overlay_present_ignores_clean_and_non_bag_screens():
    assert not bag_overlay_present(shot("storage-01-bag-open.png"))
    assert not bag_overlay_present(shot("storage-02-flag-dialog.png"))
    assert not bag_overlay_present(moved(shot("storage-01-bag-open.png"), -16, -7))


def test_bag_overlay_present_detects_toast_crossing_default_or_moved_bag_grid():
    clean = shot("storage-01-bag-open.png")
    with_toast = clean.copy()
    _paint_toast(with_toast, 362, 440, 674)
    assert bag_overlay_present(with_toast)

    moved_bag = moved(clean, -16, -7)
    _paint_toast(moved_bag, 355, 424, 667)
    assert bag_overlay_present(moved_bag)


def test_bag_overlay_present_ignores_white_bar_outside_the_bag_grid():
    clean = shot("storage-01-bag-open.png")
    _paint_toast(clean, 260, 440, 480)
    assert not bag_overlay_present(clean)
