"""Where everything sits in the bag / warehouse / NPC screens used by the storage flow, per game client.

Every number was measured pixel by pixel on ``docs/reference/screenshots/storage-*.png`` on
2026-12-05 for the time server (see ``progress.md`` section 1b) and on
``docs/reference/screenshots/changwan/06..08`` on 2026-12-07 for the Changwan server (section 1c).
Screenshot coordinates equal client-area coordinates: ``layout.CLIENT_SIZE`` is 1036x831 and the
screenshots are the live client area.  Public functions read the current client
(:mod:`mhxy_trade.server`), so the module-level constants that remain below are the time server's
reference values only: runtime recognisers must call the accessor functions instead.

The three grids are all 5 columns x 4 rows but sit at different places.

Time server:
  * standalone bag (storage-01): interior x 504,554,605,656,707 / y 349,399,450,501
  * warehouse left (storage-03/08): x 239,289,340,391,442 / y 347,397,448,499
  * warehouse right bag (storage-03/08): x 545,595,646,697,748 / y 347,397,448,499

Changwan server (06/07/08):
  * standalone bag: grid origin (500,326), pitch 55, slot 56
  * warehouse left: grid origin (210,284)
  * warehouse right bag: grid origin (549,284)

A slot rect is the cell including its 1 px border; its comparison interior starts 6 px in.  The time
server's interior is 38x38 (clearing both the 4 px outer glow of an adjacent selected slot and the
6 px inner glow of its own); the Changwan interior is 44x44.
"""
from __future__ import annotations

from .model import Rect
from .server import resolve_server

CLIENT_SIZE = (1036, 831)
# Fixed open-ground park point for the storage flow, independent of any dragged trade-dialog origin.
STORAGE_PARK_POINT = (900, 540)

SLOT_COLS = 5
SLOT_ROWS = 4
SLOT_COUNT = 20

# ---- time-server reference values (kept for the asset tool and the existing tests) -----------------
SLOT_PITCH = 51
SLOT_SIZE = 52
SLOT_INNER_OFFSET = 6
SLOT_INNER_SIZE = 38
EMPTY_BG_RGB = (185, 177, 218)
EMPTY_NONBG_MAX = 200
PAGE_BUTTON_FIRST_CENTER = (249, 566)
PAGE_BUTTON_PITCH_X = 21
PAGE_BUTTON_ROW_GAP = 30          # UNVERIFIED
PAGE_BUTTON_W = 20
PAGE_BUTTON_H = 22
PAGE_BUTTONS_PER_ROW = 10
PAGE_BUTTON_ROWS = 3
PAGE_BUTTON_VERIFIED_MAX = 10
BAG_GRID_ORIGIN = (503, 348)
WAREHOUSE_GRID_ORIGIN = (238, 346)
WAREHOUSE_BAG_GRID_ORIGIN = (544, 346)
BAG_TITLE_RECT = Rect(489, 295, 56, 13)             # "道具行囊" on the standalone bag
WAREHOUSE_TITLE_RECT = Rect(504, 262, 28, 14)       # "仓库" on the warehouse window
WAREHOUSE_CLOSE_RECT = Rect(799, 261, 18, 16)       # the top-right X of the warehouse window
PAGE_SELECTED_STRIP_RECT = Rect(272, 561, 4, 10)    # page 2 button (selected) in storage-08
PAGE_UNSELECTED_STRIP_RECT = Rect(251, 561, 4, 10)  # page 1 button (unselected) in storage-08
ICON_INTERIOR = Rect(6, 6, 40, 40)
BAG_TITLE_POS = (BAG_TITLE_RECT.x, BAG_TITLE_RECT.y)
WAREHOUSE_TITLE_POS = (WAREHOUSE_TITLE_RECT.x, WAREHOUSE_TITLE_RECT.y)

# All three dialogs (flag, NPC, "cannot store") share this frame on both clients, and so do the
# option rows, the popup and the warehouse manager.
DIALOG_RECT = Rect(182, 422, 686, 218)
FLAG_OPTION_RECT = Rect(205, 463, 110, 20)      # "送我去那里"
NPC_OPTION_RECT = Rect(205, 505, 150, 24)       # "我要进行仓库操作"
POPUP_BODY_RECT = Rect(205, 433, 180, 20)       # "不能帮你保存这样东西。"
POPUP_CLOSE_RECT = Rect(842, 426, 18, 16)       # the top-right X
NPC_SEARCH_RECT = Rect(300, 250, 400, 350)
NPC_BODY_IN_SPRITE = Rect(18, 13, 50, 75)
NPC_CORR_MIN = 0.55
FLAG_OPTION_TEXT_RECT = Rect(210, 465, 79, 16)      # "送我去那里"
NPC_OPTION_TEXT_RECT = Rect(210, 509, 127, 17)      # "我要进行仓库操作"
POPUP_TEXT_RECT = Rect(201, 435, 160, 17)           # "不能帮你保存这样东西。"
NPC_SPRITE_RECT = Rect(410, 339, 84, 109)           # the manager crop in storage-04

# ---- per-client specs ------------------------------------------------------------------------------
_TIME = {
    "slot_pitch": 51,
    "slot_size": 52,
    "inner_offset": 6,
    "inner_size": 38,
    "empty_bg": (185, 177, 218),
    "empty_nonbg_max": 200,
    "bag_grid_origin": (503, 348),
    "bag_compact_grid_offset": None,
    "bag_toggle_rect": None,
    "bag_compact_toggle_offset": None,
    "warehouse_grid_origin": (238, 346),
    "warehouse_bag_grid_origin": (544, 346),
    "bag_title": Rect(489, 295, 56, 13),
    "warehouse_title": Rect(504, 262, 28, 14),
    "warehouse_close": Rect(799, 261, 18, 16),
    # Page-number buttons: 25 pages, 10 per row on the time server.  Rows 2 and 3 have never been
    # seen; their gap is unverified, so page_button_verified() refuses pages 11..25 until storage-09.
    "page_first_topleft": (239, 555),
    "page_pitch_x": 21,
    "page_pitch_y": 30,
    "page_size": (20, 22),
    "page_per_row": 10,
    "page_rows": 3,
    "page_verified_max": 10,
    "page_strip": (12, 6, 4, 10),
    # Flag icons are checked in the middle 40x40 of the 52x52 slot (clear of the border and the
    # corner decoration).
    "icon_interior": Rect(6, 6, 40, 40),
    "page_selected_strip": Rect(272, 561, 4, 10),
    "page_unselected_strip": Rect(251, 561, 4, 10),
    "flag_option_text_rect": FLAG_OPTION_TEXT_RECT,
    "npc_option_rect": NPC_OPTION_RECT,
    "npc_option_text_rect": NPC_OPTION_TEXT_RECT,
    "popup_text_rect": POPUP_TEXT_RECT,
    "npc_sprite_rect": NPC_SPRITE_RECT,
}

_CHANGWAN = {
    "slot_pitch": 55,
    "slot_size": 56,
    "inner_offset": 6,
    "inner_size": 44,
    "empty_bg": (177, 185, 224),
    "empty_nonbg_max": 200,
    "bag_grid_origin": (500, 326),
    # Compact (vertical) standalone bag toggled by the top-left red button (measured on 09-bag-compact.png:
    # title at (151, 196), slot 0 at (46, 415), toggle button at (15, 196); wide toggle at (220, 254)).
    "bag_compact_grid_offset": (-105, 219),
    "bag_toggle_rect": Rect(220, 254, 22, 20),
    "bag_compact_toggle_offset": (-136, 0),
    "warehouse_grid_origin": (210, 284),
    "warehouse_bag_grid_origin": (549, 284),
    "bag_title": Rect(485, 254, 66, 20),
    "warehouse_title": Rect(504, 182, 30, 14),
    "warehouse_close": Rect(827, 181, 18, 17),
    # 25 pages, 5 columns x 5 rows, button 114x26; page 1's top-left is (221,566).
    "page_first_topleft": (221, 566),
    "page_pitch_x": 115,
    "page_pitch_y": 27,
    "page_size": (114, 26),
    "page_per_row": 5,
    "page_rows": 5,
    "page_verified_max": 25,
    "page_strip": (8, 8, 4, 10),
    "icon_interior": Rect(6, 6, 44, 44),
    "page_selected_strip": Rect(229, 574, 4, 10),     # page 1 button (selected) in 07
    "page_unselected_strip": Rect(344, 574, 4, 10),   # page 2 button (unselected) in 07
    "flag_option_text_rect": Rect(208, 465, 78, 14),  # "送我去那里" in 10-flag-dialog.png
    "npc_option_rect": Rect(205, 483, 140, 22),       # "我要进行仓库操作" click rect in 12-npc-dialog.png
    "npc_option_text_rect": Rect(208, 487, 126, 14),  # "我要进行仓库操作" text in 12-npc-dialog.png
    "popup_text_rect": Rect(199, 435, 165, 14),       # "不能帮你保存这样东西。" in 13-popup.png
    "npc_sprite_rect": Rect(366, 368, 84, 109),       # warehouse manager in 11-warehouse-npc.png
}

_SPECS = {"time": _TIME, "changwan": _CHANGWAN}


def _spec() -> dict:
    return _SPECS[resolve_server()]


def slot_pitch() -> int:
    return _spec()["slot_pitch"]


def slot_size() -> int:
    return _spec()["slot_size"]


def slot_inner_offset() -> int:
    return _spec()["inner_offset"]


def slot_inner_size() -> int:
    return _spec()["inner_size"]


def empty_bg_rgb() -> tuple[int, int, int]:
    return _spec()["empty_bg"]


def empty_nonbg_max() -> int:
    return _spec()["empty_nonbg_max"]


def page_buttons_per_row() -> int:
    return _spec()["page_per_row"]


def page_button_rows() -> int:
    return _spec()["page_rows"]


def page_button_verified_max() -> int:
    return _spec()["page_verified_max"]


def overlay_white_run_min() -> int:
    """Shortest white run that counts as a game toast/banner over the bag grid (one slot wide)."""
    return slot_size()


def reference_title_pos(kind: str) -> tuple[int, int]:
    """The title position of the reference screenshots for the current client (``bag`` / ``warehouse``)."""
    rect = reference_title_rect(kind)
    return rect.x, rect.y


def reference_title_rect(kind: str) -> Rect:
    """The title reference-image rect of the current client (``bag`` / ``warehouse``)."""
    if kind not in ("bag", "warehouse"):
        raise ValueError(f"窗口类型必须是 bag / warehouse（收到 {kind!r}）")
    return _spec()[f"{kind}_title"]


def _check_slot(i: int) -> None:
    if not 0 <= i < SLOT_COUNT:
        raise ValueError(f"格子编号必须是 0..{SLOT_COUNT - 1}（收到 {i}）")


def slot_inner(rect: Rect) -> Rect:
    """The comparison interior of a slot rect, clear of adjacent/own selection-border glow."""
    offset = slot_inner_offset()
    size = slot_inner_size()
    return Rect(rect.x + offset, rect.y + offset, size, size)


def _grid_slot(origin: tuple[int, int], i: int) -> Rect:
    row, col = divmod(i, SLOT_COLS)
    pitch = slot_pitch()
    return Rect(origin[0] + col * pitch, origin[1] + row * pitch, slot_size(), slot_size())


def _title_pos(kind: str, title_pos: tuple[int, int] | None) -> tuple[int, int]:
    return reference_title_pos(kind) if title_pos is None else title_pos


def _grid_from_title(kind: str, grid_key: str) -> tuple[int, int]:
    spec = _spec()
    title = spec[f"{kind}_title"]
    origin = spec[grid_key]
    return origin[0] - title.x, origin[1] - title.y


def has_compact_bag() -> bool:
    """Whether this client has a measured compact (vertical) standalone bag layout."""
    return _spec()["bag_compact_grid_offset"] is not None


def reference_bag_toggle_rect() -> Rect | None:
    """Reference rect of the standalone bag's wide/compact layout toggle button, or None."""
    return _spec()["bag_toggle_rect"]


def bag_toggle_rect(title_pos: tuple[int, int] | None = None, *, compact: bool = False) -> Rect:
    """Rect of the standalone bag's wide/compact toggle button at the live title position."""
    spec = _spec()
    ref = spec["bag_toggle_rect"]
    if ref is None:
        raise ValueError("当前区服没有定义背包切换按钮位置")
    pos = _title_pos("bag", title_pos)
    if compact:
        offset = spec["bag_compact_toggle_offset"]
        if offset is None:
            raise ValueError("当前区服没有定义竖版背包切换按钮偏移")
        dx, dy = offset
    else:
        title = spec["bag_title"]
        dx, dy = ref.x - title.x, ref.y - title.y
    return Rect(pos[0] + dx, pos[1] + dy, ref.w, ref.h)


def bag_slot_rect(i: int, title_pos: tuple[int, int] | None = None, *, compact: bool = False) -> Rect:
    """Slot ``i`` (row-major, 0..19) of the standalone bag at the live title position."""
    _check_slot(i)
    pos = _title_pos("bag", title_pos)
    if compact:
        offset = _spec()["bag_compact_grid_offset"]
        if offset is None:
            raise ValueError("当前区服没有定义竖版背包格子偏移")
        dx, dy = offset
    else:
        dx, dy = _grid_from_title("bag", "bag_grid_origin")
    return _grid_slot((pos[0] + dx, pos[1] + dy), i)


def warehouse_slot_rect(i: int, title_pos: tuple[int, int] | None = None) -> Rect:
    """Slot ``i`` of the current warehouse page (left grid) at the live title position."""
    _check_slot(i)
    pos = _title_pos("warehouse", title_pos)
    dx, dy = _grid_from_title("warehouse", "warehouse_grid_origin")
    return _grid_slot((pos[0] + dx, pos[1] + dy), i)


def warehouse_bag_slot_rect(i: int, title_pos: tuple[int, int] | None = None) -> Rect:
    """Slot ``i`` of the bag shown on the right side of the warehouse window."""
    _check_slot(i)
    pos = _title_pos("warehouse", title_pos)
    dx, dy = _grid_from_title("warehouse", "warehouse_bag_grid_origin")
    return _grid_slot((pos[0] + dx, pos[1] + dy), i)


def warehouse_close_rect(title_pos: tuple[int, int] | None = None) -> Rect:
    """Click rect of the warehouse window's top-right close X at the live title position."""
    spec = _spec()
    pos = _title_pos("warehouse", title_pos)
    title = spec["warehouse_title"]
    close = spec["warehouse_close"]
    return Rect(pos[0] + close.x - title.x, pos[1] + close.y - title.y, close.w, close.h)


def page_button_rect(page: int, title_pos: tuple[int, int] | None = None) -> Rect:
    """Click rect of page-number button ``page`` (1..25) at the live title position."""
    spec = _spec()
    per_row, rows = spec["page_per_row"], spec["page_rows"]
    if not 1 <= page <= per_row * rows:
        raise ValueError(f"页号必须是 1..{per_row * rows}（收到 {page}）")
    pos = _title_pos("warehouse", title_pos)
    title = spec["warehouse_title"]
    first = spec["page_first_topleft"]
    w, h = spec["page_size"]
    row, col = divmod(page - 1, per_row)
    x = pos[0] + (first[0] - title.x) + col * spec["page_pitch_x"]
    y = pos[1] + (first[1] - title.y) + row * spec["page_pitch_y"]
    return Rect(x, y, w, h)


def page_strip_rect(button_rect: Rect) -> Rect:
    """The small background strip whose exact pixels tell a page button's selected state."""
    dx, dy, w, h = _spec()["page_strip"]
    return Rect(button_rect.x + dx, button_rect.y + dy, w, h)


def page_button_verified(page: int) -> bool:
    """Whether this client's page-button geometry for ``page`` has been measured."""
    return 1 <= page <= page_button_verified_max()


def reference_npc_sprite_rect() -> Rect:
    """Reference crop rect of the warehouse manager sprite for the current client."""
    return _spec()["npc_sprite_rect"]


def flag_option_text_rect() -> Rect:
    """Rect of the "送我去那里" option text in the flag dialog for the current client."""
    return _spec()["flag_option_text_rect"]


def npc_option_rect() -> Rect:
    """Click rect of the "我要进行仓库操作" option row for the current client."""
    return _spec()["npc_option_rect"]


def npc_option_text_rect() -> Rect:
    """Rect of the "我要进行仓库操作" option text in the NPC dialog for the current client."""
    return _spec()["npc_option_text_rect"]


def popup_text_rect() -> Rect:
    """Rect of the "不能帮你保存这样东西。" popup text for the current client."""
    return _spec()["popup_text_rect"]


def flag_interior(slot_rect: Rect) -> Rect:
    """The middle of a flag slot, where the icon itself is compared."""
    inner = _spec()["icon_interior"]
    return Rect(slot_rect.x + inner.x, slot_rect.y + inner.y, inner.w, inner.h)


# The two flags are different pictures; cut each from its own slot (time-server reference positions).
FLAG_0_RECT = bag_slot_rect(0)
FLAG_1_RECT = bag_slot_rect(1)
