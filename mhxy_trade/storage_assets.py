"""Reference images for the storage flow, per game client (cut by tools/make_storage_assets.py).

Kept separate from :mod:`mhxy_trade.assets` because the trade asset set is a flat one-image-per-field
dataclass; the storage set needs 20 per-position empty-slot templates for each of three grids.

The time server's images live in ``assets/storage/``; the Changwan server's in
``assets/changwan/storage/``.  Each client now carries its own complete storage asset set.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from .assets import ASSET_DIR
from .imaging import load_png
from .model import Image
from .server import Server, resolve_server

STORAGE_ASSET_DIR = ASSET_DIR / "storage"
CHANGWAN_STORAGE_ASSET_DIR = ASSET_DIR / "changwan" / "storage"
SLOT_TEMPLATE_COUNT = 20

SHARED_STORAGE_ASSET_NAMES: frozenset[str] = frozenset()
CHANGWAN_EXTRA_FLAG_NAMES = ("flag_icon_yellow", "flag_icon_cyan")
CHANGWAN_ONLY_STORAGE_ASSET_NAMES = frozenset({"bag_toggle", *CHANGWAN_EXTRA_FLAG_NAMES})


@dataclass(frozen=True)
class StorageAssets:
    bag_title: Image                  # "道具行囊", the standalone bag's title
    warehouse_title: Image            # "仓库", the warehouse window's title
    flag_option_text: Image           # "送我去那里" in the flag dialog (shared)
    npc_option_text: Image            # "我要进行仓库操作" in the NPC dialog (shared)
    popup_text: Image                 # "不能帮你保存这样东西。" (shared)
    npc_sprite: Image                 # the warehouse manager (84x109, shared)
    flag_icon_0: Image                # the first flag in bag slot 0
    flag_icon_1: Image                # the second flag in bag slot 1
    flag_icon_0_warehouse: Image      # the same flag as drawn in the warehouse's right bag panel
    flag_icon_1_warehouse: Image      # the same flag as drawn in the warehouse's right bag panel
    empty_warehouse: tuple[Image, ...]        # 20 slots of an empty warehouse page
    empty_bag_in_warehouse: tuple[Image, ...]
    empty_bag: tuple[Image, ...]
    page_selected: Image              # a 4x10 strip of the selected page button
    page_unselected: Image            # a 4x10 strip of an unselected page button
    bag_toggle: Image | None = None   # Changwan wide/compact layout toggle button on bag title bar
    extra_flag_icons: tuple[Image, ...] = ()  # Additional single-point flag colours (Changwan)

    @property
    def flag_icons(self) -> tuple[Image, ...]:
        """Every single-point guidance flag template accepted in standalone bag slots 0/1."""
        return (self.flag_icon_0, self.flag_icon_1, *self.extra_flag_icons)

    @property
    def flag_icons_warehouse(self) -> tuple[Image, ...]:
        """Every single-point guidance flag template accepted in warehouse right-bag slots 0/1."""
        return (self.flag_icon_0_warehouse, self.flag_icon_1_warehouse, *self.extra_flag_icons)


def storage_asset_dir(server: Server | None = None):
    """The directory holding one client's non-shared storage images."""
    return CHANGWAN_STORAGE_ASSET_DIR if resolve_server(server) == "changwan" else STORAGE_ASSET_DIR


def _storage_asset_path(name: str, server: Server):
    if server == "changwan" and name not in SHARED_STORAGE_ASSET_NAMES:
        return CHANGWAN_STORAGE_ASSET_DIR / f"{name}.png"
    return STORAGE_ASSET_DIR / f"{name}.png"


@lru_cache(maxsize=2)
def _load_storage_assets(server: Server) -> StorageAssets:
    def one(name: str) -> Image:
        img = load_png(_storage_asset_path(name, server))
        img.setflags(write=False)
        return img

    def slots(prefix: str) -> tuple[Image, ...]:
        return tuple(one(f"{prefix}_{i:02d}") for i in range(SLOT_TEMPLATE_COUNT))

    return StorageAssets(
        bag_title=one("bag_title"),
        warehouse_title=one("warehouse_title"),
        flag_option_text=one("flag_option_text"),
        npc_option_text=one("npc_option_text"),
        popup_text=one("popup_text"),
        npc_sprite=one("npc_sprite"),
        flag_icon_0=one("flag_icon_0"),
        flag_icon_1=one("flag_icon_1"),
        flag_icon_0_warehouse=one("flag_icon_0_warehouse"),
        flag_icon_1_warehouse=one("flag_icon_1_warehouse"),
        empty_warehouse=slots("warehouse_empty"),
        empty_bag_in_warehouse=slots("warehouse_bag_empty"),
        empty_bag=slots("bag_empty"),
        page_selected=one("page_selected"),
        page_unselected=one("page_unselected"),
        bag_toggle=one("bag_toggle") if server == "changwan" else None,
        extra_flag_icons=(tuple(one(name) for name in CHANGWAN_EXTRA_FLAG_NAMES)
                          if server == "changwan" else ()),
    )


def load_storage_assets() -> StorageAssets:
    """The storage reference set of the current game client."""
    return _load_storage_assets(resolve_server())
