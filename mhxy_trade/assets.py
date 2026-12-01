"""Reference images (cut from the screenshot fixtures by tools/make_assets.py) used for exact-pixel comparison."""
from __future__ import annotations

from dataclasses import dataclass, fields
from functools import lru_cache
from pathlib import Path

from .imaging import load_png
from .model import Image

ASSET_DIR = Path(__file__).resolve().parent / "assets"


@dataclass(frozen=True)
class Assets:
    title_band: Image                  # the window's title bar, proves the trade window is up
    empty_slot: Image                  # an empty item slot (52x52, border included)
    empty_summon_row: Image            # an empty summon text row
    items_layout: Image                # view probe: other side's "确认" caption as drawn in the items view
    summons_layout: Image              # view probe: same caption as drawn in the summons view
    checkbox_checked: Image            # ticked box, identical on both sides
    checkbox_unchecked: Image          # own side's unticked box (bluish grey, clickable)
    checkbox_unchecked_other: Image    # other side's unticked box (plain grey), drawn differently from the own one
    trade_button_enabled: Image        # 交易 button, dark red: both sides confirmed, clicking it starts the trade
    trade_button_disabled: Image       # 交易 button, grey: not clickable yet
    cursor_sprite: Image               # the game's own cursor sprite (27x27); its top-left corner is the click hot spot
    cursor_sprite_mask: Image          # 27x27x3, 255 where the sprite is opaque, 0 where it blends with the background
    cursor_ibeam: Image                # the cursor over a text field (5x22): only its opaque cyan pixels are meaningful
    cursor_ibeam_mask: Image           # 5x22x3, 255 on the 30 opaque cyan pixels, 0 elsewhere


ASSET_NAMES = tuple(f.name for f in fields(Assets))


@lru_cache(maxsize=1)
def load_assets() -> Assets:
    images = {}
    for name in ASSET_NAMES:
        img = load_png(ASSET_DIR / f"{name}.png")
        img.setflags(write=False)
        images[name] = img
    return Assets(**images)
