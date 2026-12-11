"""Reference images (cut from the screenshot fixtures by tools/make_assets.py) used for exact-pixel comparison.

The time server's images live in this package's ``assets/`` directory; the Changwan server's in
``assets/changwan/``.  The game's cursor images are identical on both clients and always load from
the root directory.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from functools import lru_cache
from pathlib import Path

from .imaging import load_png
from .model import Image
from .server import Server, resolve_server

ASSET_DIR = Path(__file__).resolve().parent / "assets"
CHANGWAN_ASSET_DIR = ASSET_DIR / "changwan"

# The game draws the same cursor and I-beam on both clients.
SHARED_ASSET_NAMES = frozenset({"cursor_sprite", "cursor_sprite_mask", "cursor_ibeam", "cursor_ibeam_mask"})


@dataclass(frozen=True)
class Assets:
    title_band: Image                  # the window's title bar, proves the trade window is up
    empty_slot: Image                  # an empty item slot (52x52 time / 56x56 changwan, border included)
    empty_summon_row: Image            # an empty summon text row
    items_layout: Image                # view probe: other side's "确认" caption as drawn in the items view
    summons_layout: Image              # view probe: same caption as drawn in the summons view
    checkbox_checked: Image            # ticked box, identical on both sides and both views
    checkbox_unchecked: Image          # own side's unticked box (bluish grey, clickable)
    checkbox_unchecked_other: Image    # other side's unticked box in the items view
    trade_button_enabled: Image        # 交易 button, dark red: both sides confirmed, clicking it starts the trade
    trade_button_disabled: Image       # 交易 button, grey: not clickable yet
    cursor_sprite: Image               # the game's own cursor sprite (27x27); its top-left corner is the click hot spot
    cursor_sprite_mask: Image          # 27x27x3, 255 where the sprite is opaque, 0 where it blends with the background
    cursor_ibeam: Image                # the cursor over a text field (5x22): only its opaque cyan pixels are meaningful
    cursor_ibeam_mask: Image           # 5x22x3, 255 on the 30 opaque cyan pixels, 0 elsewhere


ASSET_NAMES = tuple(f.name for f in fields(Assets))


def asset_dir(server: Server | None = None) -> Path:
    """The directory holding one client's non-shared reference images."""
    return CHANGWAN_ASSET_DIR if resolve_server(server) == "changwan" else ASSET_DIR


def _asset_path(name: str, server: Server) -> Path:
    if name in SHARED_ASSET_NAMES:
        return ASSET_DIR / f"{name}.png"
    return (CHANGWAN_ASSET_DIR if server == "changwan" else ASSET_DIR) / f"{name}.png"


@lru_cache(maxsize=2)
def _load_server_assets(server: Server) -> Assets:
    images = {}
    for name in ASSET_NAMES:
        img = load_png(_asset_path(name, server))
        img.setflags(write=False)
        images[name] = img
    return Assets(**images)


def load_assets() -> Assets:
    """The reference set of the current game client."""
    return _load_server_assets(resolve_server())

