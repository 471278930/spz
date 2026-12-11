from mhxy_trade.model import Rect
from mhxy_trade.storage_layout import (
    EMPTY_BG_RGB, bag_slot_rect, page_button_rect, page_button_verified,
    slot_inner, warehouse_bag_slot_rect, warehouse_close_rect, warehouse_slot_rect)


def test_grids_are_five_columns_by_four_rows():
    assert [bag_slot_rect(i).x for i in range(5)] == [503, 554, 605, 656, 707]
    assert [bag_slot_rect(i).y for i in range(0, 20, 5)] == [348, 399, 450, 501]
    assert bag_slot_rect(0) == Rect(503, 348, 52, 52)
    assert warehouse_slot_rect(0) == Rect(238, 346, 52, 52)
    assert warehouse_bag_slot_rect(0) == Rect(544, 346, 52, 52)


def test_slot_inner_is_the_38_by_38_interior():
    assert slot_inner(bag_slot_rect(0)) == Rect(509, 354, 38, 38)


def test_rects_follow_a_dragged_window_title():
    """The bag / warehouse windows are draggable; their contents move with the title."""
    assert bag_slot_rect(0, (482, 279)) == Rect(496, 332, 52, 52)
    assert warehouse_slot_rect(0, (497, 246)) == Rect(231, 330, 52, 52)
    assert warehouse_bag_slot_rect(0, (497, 246)) == Rect(537, 330, 52, 52)
    assert page_button_rect(1, (497, 246)) == Rect(232, 539, 20, 22)
    assert warehouse_close_rect() == Rect(799, 261, 18, 16)
    assert warehouse_close_rect((497, 246)) == Rect(792, 245, 18, 16)


def test_page_buttons_first_row_and_unverified_rows():
    assert page_button_rect(1) == Rect(239, 555, 20, 22)
    assert page_button_rect(2) == Rect(260, 555, 20, 22)
    assert page_button_verified(1) and page_button_verified(10)
    assert not page_button_verified(11)   # 第 2 行未量


def test_empty_background_is_rgb():
    assert EMPTY_BG_RGB == (185, 177, 218)


def test_storage_assets_have_the_measured_shapes():
    from mhxy_trade.storage_assets import load_storage_assets
    a = load_storage_assets()
    assert a.bag_title.shape[:2] == (13, 56)
    assert a.warehouse_title.shape[:2] == (14, 28)
    assert a.flag_option_text.shape[:2] == (16, 79)
    assert a.npc_option_text.shape[:2] == (17, 127)
    assert a.popup_text.shape[:2] == (17, 160)
    assert a.npc_sprite.shape[:2] == (109, 84)
    assert len(a.empty_warehouse) == len(a.empty_bag_in_warehouse) == len(a.empty_bag) == 20
    assert all(img.shape[:2] == (52, 52) for img in a.empty_warehouse)
    assert a.page_selected.shape[:2] == (10, 4)
    assert a.page_unselected.shape[:2] == (10, 4)
    assert a.flag_icon_0.shape[:2] == (52, 52)
    assert a.flag_icon_0_warehouse.shape[:2] == (52, 52)
