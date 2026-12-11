"""Where everything sits in the trade window, per game client.

Every number was measured pixel by pixel on the reference screenshots, in *screenshot* coordinates;
the public functions subtract SCREENSHOT_CLIENT_ORIGIN and return *client-area* coordinates (what
Game.capture() returns, CLIENT_SIZE).  The time-server measurements come from
``docs/reference/screenshots/01..09``; the Changwan measurements from
``docs/reference/screenshots/changwan/01..05`` (see progress.md section 1c).  The two clients draw the
same controls at different places, so each function reads the current client's spec
(:func:`mhxy_trade.server.resolve_server`) instead of a module-level constant.

Measurements (screenshots 01 and 06, exact box edges, border pixels included):
  * time: dialog 106..606 x 70..428; title band blue 71..89
  * time: silver boxes 102x22 at x=220, y=106 (own) / 302 (other)
  * time: item slots 52x52 at x=124/180/236, y=135 / 331; quantity boxes 52x22 right below, y=193 / 389
  * time: confirm tick boxes 22x22: items view (299,135) / (299,331), summons view (329,107) / (329,303)
  * time: summon rows 191x22 at x=130..320, tops 135/165/194 (own) and 332/361/390 (other);
    summon_row_rect returns only their 179-px text area (x 136..314)
  * time: view tabs, trade and cancel buttons 70x23
  * changwan: dialog 251..784 x 261..622; title band 255..780 x 262..287
  * changwan: item slots 56x56 at x=264/324/384, y=336 / 526; quantity boxes 50x22, y=397 / 587
  * changwan: tick boxes 20x20 (the outer 22x22 inset 1 px); summon rows 212x24, h=24
  * changwan: tabs / buttons 94x26; tooltips are drawn *below* the other side's slots
"""
from __future__ import annotations

import threading

from .model import Rect, Side, View
from .server import resolve_server

# Verified by the live probe (docs/superpowers/probe-report.md): the client area is exactly the
# reference screenshots (1036x831), so its top-left corner is the top-left of every screenshot.
CLIENT_SIZE = (1036, 831)
SCREENSHOT_CLIENT_ORIGIN = (0, 0)

# Park point: open ground right of and below the trade dialog, more than 100 px from every edge of
# the client.  The margin matters: the game draws its own cursor with a random offset from the
# pointer, seen up to (19,66) and larger, and a tip pushed past the client edge is clipped, so the
# cursor cannot be found (a park point at the top-right portrait failed that way).
_PARK = (900, 540)

# Tooltip search windows, in screenshot coordinates.  The time-server tooltip is drawn *above* the
# other side's slot; the Changwan one is drawn *below* it (its bottom edge stops at y=820, clear of
# the chat bar's white edge at y=824).
_TIME_TOOLTIP = {"left_of_slot": 147, "right_of_slot": 227, "top": 92, "bottom": 331}
_CHANGWAN_TOOLTIP = {"left_of_slot": 180, "right_of_slot": 240, "top": 582, "bottom": 820}

_TIME = {
    "dialog": (106, 70, 501, 359),
    "title_band": (110, 71, 493, 19),          # inside the dialog, clear of the rounded corners
    # The neutral strip: a static, non-interactive part of the trade dialog, aimed at to leave the
    # silver edit box after typing (it keeps keyboard focus and would otherwise eat the first click
    # on the confirm box).  Below the buttons (y=412) and above the dialog's bottom edge (y=428).
    "neutral": (310, 414, 100, 12),
    "slot_xs": (124, 180, 236),
    "slot_size": 52,
    "slot_y": {"own": 135, "other": 331},
    "qty_xs": (124, 180, 236),
    "qty_size": (52, 22),
    "qty_y": {"own": 193, "other": 389},
    "silver": {"own": (220, 106, 102, 22), "other": (220, 302, 102, 22)},
    "checkbox_size": 22,
    "checkbox_xy": {("own", "items"): (299, 135), ("other", "items"): (299, 331),
                    ("own", "summons"): (329, 107), ("other", "summons"): (329, 303)},
    # Summon rows: the text area only.  The rounded row ends sit on the dialog's striped (even/odd
    # line) background, so including them would make the crop depend on whether the row's top line
    # is odd or even.
    "row": (136, 179, 22),
    "row_y": {"own": (135, 165, 194), "other": (332, 361, 390)},
    "tab": {"items": (383, 106, 70, 23), "summons": (477, 106, 70, 23)},
    "trade": (383, 390, 70, 23),
    "cancel": (477, 390, 70, 23),
    # View probes, both on the other side and clear of everything that varies: right of the slots
    # (a hovered slot's glow and cursor stop at x=295), left of the backpack panel, below the tick
    # box, below the silver row.  Never covered by a tooltip.
    "view_probe": {"items": (297, 355, 30, 58), "summons": (297, 326, 60, 87)},
    "tooltip": _TIME_TOOLTIP,
    "chat_input": (100, 802, 502, 21),
}

_CHANGWAN = {
    "dialog": (251, 261, 534, 362),
    "title_band": (255, 262, 526, 26),
    # Buttons end at y=609; this strip is identical on fixtures 01-05.
    "neutral": (530, 610, 100, 11),
    "slot_xs": (264, 324, 384),
    "slot_size": 56,
    "slot_y": {"own": 336, "other": 526},
    # The quantity box's outer frame is 56x24; the 50x22 interior below it is zero-noise after
    # digits._MARGIN_X=5, _MARGIN_Y=1.
    "qty_xs": (267, 327, 387),
    "qty_size": (50, 22),
    "qty_y": {"own": 397, "other": 587},
    "silver": {"own": (369, 301, 108, 22), "other": (369, 495, 108, 22)},
    "checkbox_size": 20,
    "checkbox_xy": {("own", "items"): (455, 337), ("other", "items"): (455, 527),
                    ("own", "summons"): (489, 302), ("other", "summons"): (489, 492)},
    "row": (266, 212, 24),
    "row_y": {"own": (336, 368, 400), "other": (522, 554, 586)},
    "tab": {"items": (535, 299, 94, 26), "summons": (633, 299, 94, 26)},
    "trade": (532, 584, 94, 26),
    "cancel": (638, 584, 94, 26),
    "view_probe": {"items": (450, 552, 32, 28), "summons": (484, 518, 32, 28)},
    "tooltip": _CHANGWAN_TOOLTIP,
    "chat_input": (89, 801, 371, 23),
}

_SPECS = {"time": _TIME, "changwan": _CHANGWAN}

# The trade dialog is draggable (real machine 2026-12-09: the player had moved it (-27, -8)).  Every
# trade rect is the reference position plus this offset, which `ui_state.locate_trade_window` re-measures
# on each frame (the bag / warehouse windows are handled the same way, by title).  It is per thread:
# the GUI runs one worker per game window, each aiming at its own client.
_ORIGIN = threading.local()


def trade_origin() -> tuple[int, int]:
    """The offset of the trade dialog from the reference screenshots, in client coordinates."""
    return getattr(_ORIGIN, "value", (0, 0))


def set_trade_origin(origin: tuple[int, int]) -> None:
    _ORIGIN.value = (int(origin[0]), int(origin[1]))


def reset_trade_origin() -> None:
    """Back to the reference position (the default of every fresh context, e.g. a test or a new run)."""
    _ORIGIN.value = (0, 0)


def _spec() -> dict:
    return _SPECS[resolve_server()]


def _check_side(side: Side) -> None:
    if side not in ("own", "other"):
        raise ValueError(f"bad side: {side!r}")


def _check_view(view: View) -> None:
    if view not in ("items", "summons"):
        raise ValueError(f"bad view: {view!r}")


def _check_index(i: int) -> None:
    if i not in (0, 1, 2):
        raise ValueError(f"bad slot/row index: {i!r}")


def _client(x: int, y: int, w: int, h: int) -> Rect:
    ox, oy = SCREENSHOT_CLIENT_ORIGIN
    dx, dy = trade_origin()
    return Rect(x - ox + dx, y - oy + dy, w, h)


def _clamped(x0: int, y0: int, x1: int, y1: int) -> Rect:
    """Client-area rect for screenshot-coordinate edges x0..x1, y0..y1 (exclusive end), clipped to the client area.

    When a dragged trade window pushes the search window past an edge (e.g. left of x=0 on
    Changwan at dx=-211), the game clamps the tooltip onto the screen instead of shrinking it;
    sliding the window back inside the client area preserves at least the reference (origin=(0,0))
    width and height so wide tooltips are still found.
    """
    ox, oy = SCREENSHOT_CLIENT_ORIGIN
    dx, dy = trade_origin()
    min_w = min(CLIENT_SIZE[0], x1 - ox) - max(0, x0 - ox)
    min_h = min(CLIENT_SIZE[1], y1 - oy) - max(0, y0 - oy)
    cx0, cy0 = max(0, x0 - ox + dx), max(0, y0 - oy + dy)
    cx1, cy1 = min(CLIENT_SIZE[0], x1 - ox + dx), min(CLIENT_SIZE[1], y1 - oy + dy)
    if cx1 - cx0 < min_w:
        if cx0 == 0:
            cx1 = min(CLIENT_SIZE[0], min_w)
        else:
            cx0 = max(0, CLIENT_SIZE[0] - min_w)
    if cy1 - cy0 < min_h:
        if cy0 == 0:
            cy1 = min(CLIENT_SIZE[1], min_h)
        else:
            cy0 = max(0, CLIENT_SIZE[1] - min_h)
    return Rect(cx0, cy0, cx1 - cx0, cy1 - cy0)


def dialog_rect() -> Rect:
    return _client(*_spec()["dialog"])


def title_band_rect() -> Rect:
    return _client(*_spec()["title_band"])


def reference_title_band_rect() -> Rect:
    """The title band at the reference screenshot position, independent of the measured origin."""
    x, y, w, h = _spec()["title_band"]
    ox, oy = SCREENSHOT_CLIENT_ORIGIN
    return Rect(x - ox, y - oy, w, h)


def slot_rect(side: Side, i: int) -> Rect:
    _check_side(side)
    _check_index(i)
    spec = _spec()
    return _client(spec["slot_xs"][i], spec["slot_y"][side], spec["slot_size"], spec["slot_size"])


def qty_rect(side: Side, i: int) -> Rect:
    _check_side(side)
    _check_index(i)
    spec = _spec()
    w, h = spec["qty_size"]
    return _client(spec["qty_xs"][i], spec["qty_y"][side], w, h)


def silver_rect(side: Side) -> Rect:
    _check_side(side)
    return _client(*_spec()["silver"][side])


def checkbox_rect(side: Side, view: View) -> Rect:
    _check_side(side)
    _check_view(view)
    spec = _spec()
    x, y = spec["checkbox_xy"][(side, view)]
    size = spec["checkbox_size"]
    return _client(x, y, size, size)


def summon_row_rect(side: Side, i: int) -> Rect:
    _check_side(side)
    _check_index(i)
    spec = _spec()
    x, w, h = spec["row"]
    return _client(x, spec["row_y"][side][i], w, h)


def tab_rect(view: View) -> Rect:
    _check_view(view)
    return _client(*_spec()["tab"][view])


def trade_button_rect() -> Rect:
    return _client(*_spec()["trade"])


def cancel_button_rect() -> Rect:
    return _client(*_spec()["cancel"])


def view_probe_rect(view: View) -> Rect:
    """Region whose exact pixels tell which view (items / summons) the window is showing."""
    _check_view(view)
    return _client(*_spec()["view_probe"][view])


def park_point() -> tuple[int, int]:
    """A point on open game ground where parking the mouse affects no detection.

    The game draws its own mouse pointer at the cursor position.  Parking on the title bar put that
    pointer inside ``title_band_rect()``, so ``trade_window_present`` compared a title band with a
    cursor drawn on it and reported the open window as closed.  This point is clear of the title
    band, every checkbox/tab/button/slot/row rect and every tooltip search rectangle, so a parked
    cursor cannot change what detection sees.  It lies outside the trade window, the bag/left
    panels, the right icon column and the bottom hotbar (see ``_PARK``), and fixture 01 shows
    grass-scene pixels there, not a UI surface.  Both clients use the same point.  It follows the
    dragged dialog (the old spot may be covered by the scene once the window moved) and is clamped
    to the client area.
    """
    return _park_with_origin()


def _park_with_origin() -> tuple[int, int]:
    """The park point follows the dragged dialog (it is chosen relative to the window) and is clipped
    to the client area so a move can never be sent outside the game."""
    dx, dy = trade_origin()
    x = min(max(_PARK[0] + dx, 0), CLIENT_SIZE[0] - 1)
    y = min(max(_PARK[1] + dy, 0), CLIENT_SIZE[1] - 1)
    return (x, y)


def tooltip_search_rect(slot_index: int) -> Rect:
    """Where a hover tooltip for the other side's slot `slot_index` can appear, in client coordinates."""
    _check_index(slot_index)
    spec = _spec()
    tooltip = spec["tooltip"]
    slot_x = spec["slot_xs"][slot_index]
    return _clamped(slot_x - tooltip["left_of_slot"], tooltip["top"],
                    slot_x + tooltip["right_of_slot"], tooltip["bottom"])


def neutral_rect() -> Rect:
    """The static, non-interactive strip of the dialog the aimed defocus click aims at (client coordinates)."""
    return _client(*_spec()["neutral"])


def chat_input_rect() -> Rect:
    """Bottom-left chat input box (fixed client coordinates; does not follow ``trade_origin``)."""
    x, y, w, h = _spec()["chat_input"]
    ox, oy = SCREENSHOT_CLIENT_ORIGIN
    return Rect(x - ox, y - oy, w, h)
