"""Where everything sits in the trade window.

Every number below was measured pixel by pixel on the reference screenshots (docs/reference/screenshots), in
*screenshot* coordinates; the public functions subtract SCREENSHOT_CLIENT_ORIGIN and return *client-area*
coordinates (what Game.capture() returns, CLIENT_SIZE). If the origin ever turns out wrong, change that one
constant, rerun tools/make_assets.py and commit the regenerated mhxy_trade/assets/*.png.

Measurements (screenshots 01 and 06, exact box edges, border pixels included):
  * dialog 106..606 x 70..428; title band blue 71..89
  * silver boxes 102x22 at x=220, y=106 (own) / 302 (other)
  * item slots 52x52 at x=124/180/236, y=135 / 331; quantity boxes 52x22 right below, y=193 / 389
  * confirm tick boxes 22x22: items view (299,135) / (299,331), summons view (329,107) / (329,303)
  * summon rows 191x22 at x=130..320, tops 135/165/194 (own) and 332/361/390 (other); summon_row_rect returns only
    their 179-px text area (x 136..314), see _ROW_X below
  * view tabs, trade and cancel buttons 70x23
"""
from __future__ import annotations

from .model import Rect, Side, View

# Verified by the live probe (docs/superpowers/probe-report.md): the client area is exactly the
# reference screenshots (1036x831), so its top-left corner is the top-left of every screenshot.
CLIENT_SIZE = (1036, 831)
SCREENSHOT_CLIENT_ORIGIN = (0, 0)

# ---- seeds, screenshot coordinates ------------------------------------------------------------------------------
_DIALOG = (106, 70, 501, 359)
_TITLE_BAND = (110, 71, 493, 19)             # inside the dialog, clear of the rounded corners (those show the scene)
# "Focus" click point: open ground, clear of every UI panel in the 1036x831 client.  It sits right of
# and below the trade dialog (which ends at x=606, y=428), left of the round bottom-right button
# (x>=968), above the bottom hotbar (y>=755), and below the right icon column / quest tracker
# (y<=315).  Verified on fixture 01: the 11x11 patch around it is textured grass (40+ distinct
# colours, centre pixel (102,147,50)), i.e. scene pixels, not a flat UI surface.
_WARMUP = (900, 580)
# "Neutral" click point: a static, non-interactive spot inside the trade dialog, used to leave the
# silver edit box after typing (it keeps keyboard focus and would otherwise eat the first click on
# the confirm box).  It is the flat dialog strip below the buttons, clear of every silver box, item
# slot, quantity box, checkbox, view tab, trade/cancel button, tooltip search rectangle and view
# probe; fixture 01 shows unchanging dialog-background pixels there in every fixture of this view.
_NEUTRAL = (350, 421)
# The same strip as a target for the aimed defocus click: a 1x1 point cannot take the tip's safety
# margin.  Rows y=414..425, x=107..606 are pixel-identical across fixtures 01-06 and below the buttons
# (which end at y=412) and above the dialog's bottom edge (y=428).
_NEUTRAL_RECT = (310, 414, 100, 12)

_SLOT_XS = (124, 180, 236)
_SLOT_SIZE = 52
_SLOT_Y = {"own": 135, "other": 331}
_QTY_Y = {"own": 193, "other": 389}
_QTY_H = 22
_SILVER = {"own": (220, 106, 102, 22), "other": (220, 302, 102, 22)}
_CHECKBOX_XY = {("own", "items"): (299, 135), ("other", "items"): (299, 331),
                ("own", "summons"): (329, 107), ("other", "summons"): (329, 303)}
_CHECKBOX_SIZE = 22
# Summon rows: the text area only. The rounded row ends sit on the dialog's striped (even/odd line) background, so
# including them would make the crop depend on whether the row's top line is odd or even. x 136..314 does not.
_ROW_X, _ROW_W, _ROW_H = 136, 179, 22
_ROW_Y = {"own": (135, 165, 194), "other": (332, 361, 390)}
_TAB = {"items": (383, 106, 70, 23), "summons": (477, 106, 70, 23)}
_TRADE = (383, 390, 70, 23)
_CANCEL = (477, 390, 70, 23)
# View probes, both on the other side and clear of everything that varies: right of the slots (a hovered slot's glow
# and cursor stop at x=295), left of the backpack panel, below the tick box, below the silver row. They hold only the
# dialog background, the tick box's "确认" caption (static text; it sits under the tick box, so it moves between the
# two views) and, in the summons view, the right-hand ends of the three text rows. Never covered by a tooltip.
_VIEW_PROBE = {"items": (297, 355, 30, 58), "summons": (297, 326, 60, 87)}

# Tooltips (screenshots 07-09): 314x170, bottom edge 13..36 px above the hovered slot, left edge 107..127 px left of
# the slot's left edge. Search window: that range plus ~20 px slack on each side, from just under the title band
# down to the top of the other side's slots.
_TOOLTIP_LEFT_OF_SLOT = 147
_TOOLTIP_RIGHT_OF_SLOT = 227
_TOOLTIP_TOP = 92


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
    return Rect(x - ox, y - oy, w, h)


def _clamped(x0: int, y0: int, x1: int, y1: int) -> Rect:
    """Client-area rect for screenshot-coordinate edges x0..x1, y0..y1 (exclusive end), clipped to the client area."""
    ox, oy = SCREENSHOT_CLIENT_ORIGIN
    cx0, cy0 = max(0, x0 - ox), max(0, y0 - oy)
    cx1, cy1 = min(CLIENT_SIZE[0], x1 - ox), min(CLIENT_SIZE[1], y1 - oy)
    return Rect(cx0, cy0, cx1 - cx0, cy1 - cy0)


def dialog_rect() -> Rect:
    return _client(*_DIALOG)


def title_band_rect() -> Rect:
    return _client(*_TITLE_BAND)


def slot_rect(side: Side, i: int) -> Rect:
    _check_side(side)
    _check_index(i)
    return _client(_SLOT_XS[i], _SLOT_Y[side], _SLOT_SIZE, _SLOT_SIZE)


def qty_rect(side: Side, i: int) -> Rect:
    _check_side(side)
    _check_index(i)
    return _client(_SLOT_XS[i], _QTY_Y[side], _SLOT_SIZE, _QTY_H)


def silver_rect(side: Side) -> Rect:
    _check_side(side)
    return _client(*_SILVER[side])


def checkbox_rect(side: Side, view: View) -> Rect:
    _check_side(side)
    _check_view(view)
    x, y = _CHECKBOX_XY[(side, view)]
    return _client(x, y, _CHECKBOX_SIZE, _CHECKBOX_SIZE)


def summon_row_rect(side: Side, i: int) -> Rect:
    _check_side(side)
    _check_index(i)
    return _client(_ROW_X, _ROW_Y[side][i], _ROW_W, _ROW_H)


def tab_rect(view: View) -> Rect:
    _check_view(view)
    return _client(*_TAB[view])


def trade_button_rect() -> Rect:
    return _client(*_TRADE)


def cancel_button_rect() -> Rect:
    return _client(*_CANCEL)


def view_probe_rect(view: View) -> Rect:
    """Region whose exact pixels tell which view (items / summons) the window is showing."""
    _check_view(view)
    return _client(*_VIEW_PROBE[view])


def park_point() -> tuple[int, int]:
    """A point on open game ground where parking the mouse affects no detection.

    The game draws its own mouse pointer at the cursor position.  Parking on the title bar put that
    pointer inside ``title_band_rect()``, so ``trade_window_present`` compared a title band with a
    cursor drawn on it and reported the open window as closed.  This is the same open-ground point
    as ``warmup_point()``: clear of the title band, every checkbox/tab/button/slot/row rect and every
    tooltip search rectangle, so a parked cursor cannot change what detection sees.
    """
    return warmup_point()


def warmup_point() -> tuple[int, int]:
    """A point on open game ground, away from every UI panel.

    The game sometimes swallows the first synthetic click(s) after its window gains the
    foreground; one harmless click at this point makes it accept the following input.  It lies
    outside the trade window, the bag/left panels, the right icon column and the bottom hotbar
    (see ``_WARMUP``), and fixture 01 shows grass-scene pixels there, not a UI surface.
    """
    return _client(_WARMUP[0], _WARMUP[1], 1, 1).center()


def tooltip_search_rect(slot_index: int) -> Rect:
    """Where a hover tooltip for the other side's slot `slot_index` can appear (it is drawn above the slot)."""
    _check_index(slot_index)
    slot_x = _SLOT_XS[slot_index]
    return _clamped(slot_x - _TOOLTIP_LEFT_OF_SLOT, _TOOLTIP_TOP, slot_x + _TOOLTIP_RIGHT_OF_SLOT, _SLOT_Y["other"])


def neutral_rect() -> Rect:
    """The static, non-interactive strip of the dialog the aimed defocus click aims at (client coordinates)."""
    return _client(*_NEUTRAL_RECT)


def neutral_point() -> tuple[int, int]:
    """A static, non-interactive point inside the trade dialog (client coordinates).

    Clicking it after typing the amount takes keyboard focus away from the silver edit box, which
    otherwise consumes the first synthetic click (the confirm box then never toggles).  The point
    lies on the dialog's unchanging background strip below the buttons, clear of every control and
    of the tooltip search rectangles, so the click cannot hit anything (see ``_NEUTRAL``).
    """
    return _client(_NEUTRAL[0], _NEUTRAL[1], 1, 1).center()
