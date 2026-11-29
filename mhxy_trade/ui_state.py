"""What state is the trade window in? Every test here is exact pixel equality with a reference image; anything that
does not match exactly is reported as "not there" / "unknown" - never guessed."""
from __future__ import annotations

from typing import Literal

import numpy as np

from .assets import load_assets
from .layout import checkbox_rect, title_band_rect, trade_button_rect, view_probe_rect
from .model import Image, Side, View

CheckboxState = Literal["checked", "unchecked", "unknown"]
TradeButtonState = Literal["enabled", "disabled", "unknown"]


def trade_window_present(frame: Image) -> bool:
    return np.array_equal(title_band_rect().crop(frame), load_assets().title_band)


def title_band_diff_count(frame: Image) -> int:
    """Number of title-band pixels that differ from the reference asset (0 when the window is up)."""
    band = title_band_rect().crop(frame)
    return int(np.count_nonzero(np.any(band != load_assets().title_band, axis=-1)))


def detect_view(frame: Image) -> View:
    """Which tab the window shows. Judged only by the other side's "确认" caption, which sits at a different spot in
    each view: not covered by hover tooltips, not touched by a hovered slot's glow, and independent of whatever the
    two sides have placed. Raises ValueError("unknown view") unless exactly one view's caption matches."""
    assets = load_assets()
    items = np.array_equal(view_probe_rect("items").crop(frame), assets.items_layout)
    summons = np.array_equal(view_probe_rect("summons").crop(frame), assets.summons_layout)
    if items and not summons:
        return "items"
    if summons and not items:
        return "summons"
    raise ValueError("unknown view")


def checkbox_state(frame: Image, side: Side, view: View) -> CheckboxState:
    """Tick box of `side` in `view`. "unknown" when it matches neither reference (covered by a tooltip or the mouse
    cursor, wrong view, window absent...)."""
    assets = load_assets()
    box = checkbox_rect(side, view).crop(frame)
    if np.array_equal(box, assets.checkbox_checked):
        return "checked"
    unchecked = assets.checkbox_unchecked if side == "own" else assets.checkbox_unchecked_other
    if np.array_equal(box, unchecked):
        return "unchecked"
    return "unknown"


def trade_button_state(frame: Image) -> TradeButtonState:
    """The 交易 button: dark red once both sides confirmed, grey while still unavailable.  "unknown" when the crop
    matches neither reference exactly, so a partly covered or redrawn button is never clicked on a guess."""
    assets = load_assets()
    button = trade_button_rect().crop(frame)
    if np.array_equal(button, assets.trade_button_enabled):
        return "enabled"
    if np.array_equal(button, assets.trade_button_disabled):
        return "disabled"
    return "unknown"
