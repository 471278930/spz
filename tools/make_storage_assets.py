"""Regenerate the storage reference images from the storage screenshots.

    python tools/make_storage_assets.py [--server time|changwan|all] [--out DIR]

The time-server reference screenshots are the user's live client-area grabs (1036x831) stored in
``docs/reference/screenshots/storage-*.png``; coordinates come from ``mhxy_trade.storage_layout``.
The Changwan set is cut from ``docs/reference/screenshots/changwan/06-bag-open.png``,
``07-warehouse-open.png`` and ``08-warehouse-empty-page.png`` and written to
``mhxy_trade/assets/changwan/storage/``.  The flag / NPC / popup / manager images are shared with the
time server and are not rewritten for Changwan (the loader falls back to ``assets/storage/``).

``empty_bag`` and ``empty_bag_in_warehouse`` on the time server are PROVISIONAL: every time-server
screenshot has a full bag (20/20), so there is no empty bag slot to cut.  They are copies of the
warehouse empty-slot templates.  The Changwan screenshots have empty bag slots (11-14) that match the
warehouse empty page pixel for pixel, so its three sets are all cut from 08.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import storage_layout as L  # noqa: E402
from mhxy_trade.imaging import load_png, save_png  # noqa: E402
from mhxy_trade.model import Image  # noqa: E402
from mhxy_trade.server import use_server  # noqa: E402
from mhxy_trade.storage_assets import (  # noqa: E402
    CHANGWAN_ONLY_STORAGE_ASSET_NAMES, CHANGWAN_STORAGE_ASSET_DIR, SHARED_STORAGE_ASSET_NAMES,
    STORAGE_ASSET_DIR, StorageAssets)

SHOTS = ROOT / "docs" / "reference" / "screenshots"
CHANGWAN_SHOTS = SHOTS / "changwan"

# 06/07's four empty bag slots equal 08's empty warehouse page pixel for pixel, so the same
# per-position templates serve all three Changwan grids.
CHANGWAN_EMPTY_SOURCE = "08-warehouse-empty-page.png"

EXPECTED = {
    "bag_title": (L.BAG_TITLE_RECT, "storage-01-bag-open.png"),
    "warehouse_title": (L.WAREHOUSE_TITLE_RECT, "storage-03-warehouse-open.png"),
    "flag_option_text": (L.FLAG_OPTION_TEXT_RECT, "storage-02-flag-dialog.png"),
    "npc_option_text": (L.NPC_OPTION_TEXT_RECT, "storage-05-npc-dialog.png"),
    "popup_text": (L.POPUP_TEXT_RECT, "storage-06-popup.png"),
    "npc_sprite": (L.NPC_SPRITE_RECT, "storage-04-warehouse-npc.png"),
    "flag_icon_0": (L.FLAG_0_RECT, "storage-01-bag-open.png"),
    "flag_icon_1": (L.FLAG_1_RECT, "storage-01-bag-open.png"),
    "flag_icon_0_warehouse": (L.warehouse_bag_slot_rect(0), "storage-08-warehouse-page2.png"),
    "flag_icon_1_warehouse": (L.warehouse_bag_slot_rect(1), "storage-08-warehouse-page2.png"),
    "page_selected": (L.PAGE_SELECTED_STRIP_RECT, "storage-08-warehouse-page2.png"),
    "page_unselected": (L.PAGE_UNSELECTED_STRIP_RECT, "storage-08-warehouse-page2.png"),
}


def _shot(name: str) -> Image:
    return load_png(SHOTS / name)


def _crop(img: Image, rect) -> Image:
    return img[rect.y:rect.y + rect.h, rect.x:rect.x + rect.w].copy()


def build_assets() -> dict[str, Image]:
    images: dict[str, Image] = {}
    for name, (rect, source) in EXPECTED.items():
        images[name] = _crop(_shot(source), rect)

    warehouse_empty = [_crop(_shot("storage-08-warehouse-page2.png"), L.warehouse_slot_rect(i))
                       for i in range(L.SLOT_COUNT)]
    for i, img in enumerate(warehouse_empty):
        images[f"warehouse_empty_{i:02d}"] = img
        images[f"warehouse_bag_empty_{i:02d}"] = img.copy()   # provisional
        images[f"bag_empty_{i:02d}"] = img.copy()             # provisional

    selected = images["page_selected"]
    unselected = images["page_unselected"]
    if np.array_equal(selected, unselected):
        raise ValueError("page_selected and page_unselected strips are identical; "
                         "the page-button constants in storage_layout.py are wrong")
    return images


def write_assets(out_dir: Path) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, img in build_assets().items():
        path = out_dir / f"{name}.png"
        save_png(img, path)
        paths.append(path)
    return paths


def _changwan_shot(name: str) -> Image:
    path = CHANGWAN_SHOTS / name
    if not path.exists():
        raise FileNotFoundError(f"no Changwan storage screenshot {path}")
    return load_png(path)


def build_changwan_assets() -> dict[str, Image]:
    """The Changwan storage reference set, cut at the changwan layout rectangles."""
    with use_server("changwan"):
        f06 = _changwan_shot("06-bag-open.png")
        f07 = _changwan_shot("07-warehouse-open.png")
        f09 = _changwan_shot("09-bag-compact.png")
        f10 = _changwan_shot("10-flag-dialog.png")
        f11 = _changwan_shot("11-warehouse-npc.png")
        f12 = _changwan_shot("12-npc-dialog.png")
        f13 = _changwan_shot("13-popup.png")
        empty_page = _changwan_shot(CHANGWAN_EMPTY_SOURCE)
        toggle_rect = L.reference_bag_toggle_rect()
        assert toggle_rect is not None
        compact_title = (151, 196)
        images: dict[str, Image] = {
            "bag_title": _crop(f06, L.reference_title_rect("bag")),
            "bag_toggle": _crop(f06, toggle_rect),
            "warehouse_title": _crop(f07, L.reference_title_rect("warehouse")),
            "flag_option_text": _crop(f10, L.flag_option_text_rect()),
            "npc_option_text": _crop(f12, L.npc_option_text_rect()),
            "popup_text": _crop(f13, L.popup_text_rect()),
            "npc_sprite": _crop(f11, L.reference_npc_sprite_rect()),
            "flag_icon_0": _crop(f06, L.bag_slot_rect(0)),
            "flag_icon_1": _crop(f06, L.bag_slot_rect(1)),
            "flag_icon_yellow": _crop(f09, L.bag_slot_rect(1, compact_title, compact=True)),
            "flag_icon_cyan": _crop(f09, L.bag_slot_rect(3, compact_title, compact=True)),
            "flag_icon_0_warehouse": _crop(f07, L.warehouse_bag_slot_rect(0)),
            "flag_icon_1_warehouse": _crop(f07, L.warehouse_bag_slot_rect(1)),
        }
        empty = [_crop(empty_page, L.warehouse_slot_rect(i)) for i in range(L.SLOT_COUNT)]
        for i, img in enumerate(empty):
            images[f"warehouse_empty_{i:02d}"] = img
            images[f"warehouse_bag_empty_{i:02d}"] = img.copy()
            images[f"bag_empty_{i:02d}"] = img.copy()
        selected = _crop(f07, L.page_strip_rect(L.page_button_rect(1)))
        unselected = _crop(f07, L.page_strip_rect(L.page_button_rect(2)))
        if np.array_equal(selected, unselected):
            raise ValueError("page_selected and page_unselected strips are identical; "
                             "the page-button constants in storage_layout.py are wrong")
        images["page_selected"] = selected
        images["page_unselected"] = unselected
    return images


def write_changwan_assets(out_dir: Path) -> list[Path]:
    """Write the Changwan set; the four shared dialog/manager images stay in the time-server directory."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    images = build_changwan_assets()
    paths = []
    for name, img in images.items():
        path = out_dir / f"{name}.png"
        save_png(img, path)
        paths.append(path)
    expected = set(_all_asset_names()) - set(SHARED_STORAGE_ASSET_NAMES)
    written = {p.stem for p in out_dir.glob("*.png")}
    if written != expected:
        raise ValueError(f"Changwan storage asset set mismatch: missing {sorted(expected - written)}, "
                         f"extra {sorted(written - expected)}")
    return paths


def _all_asset_names() -> set[str]:
    """Every PNG name the Changwan storage directory must contain."""
    from dataclasses import fields

    names = {f.name for f in fields(StorageAssets)
             if not f.name.startswith("empty_") and f.name != "extra_flag_icons"}
    names.update(CHANGWAN_ONLY_STORAGE_ASSET_NAMES)
    for prefix in ("warehouse_empty", "warehouse_bag_empty", "bag_empty"):
        names.update(f"{prefix}_{i:02d}" for i in range(L.SLOT_COUNT))
    return names - set(SHARED_STORAGE_ASSET_NAMES)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Regenerate the storage reference-image assets.")
    ap.add_argument("--server", choices=("time", "changwan", "all"), default="time",
                    help="which client's storage asset set to generate (default: time)")
    ap.add_argument("--out", default=None,
                    help="output directory (default: mhxy_trade/assets/storage for time, "
                         "mhxy_trade/assets/changwan/storage for changwan; not used with --server all)")
    args = ap.parse_args(argv)
    if args.server == "all":
        if args.out is not None:
            raise SystemExit("--out 只能和单个 --server 一起使用")
        jobs = [(STORAGE_ASSET_DIR, write_assets), (CHANGWAN_STORAGE_ASSET_DIR, write_changwan_assets)]
    elif args.server == "changwan":
        jobs = [(Path(args.out) if args.out else CHANGWAN_STORAGE_ASSET_DIR, write_changwan_assets)]
    else:
        jobs = [(Path(args.out) if args.out else STORAGE_ASSET_DIR, write_assets)]
    for out_dir, writer in jobs:
        paths = writer(out_dir)
        for path in paths:
            print(path)
        print(f"{len(paths)} storage assets written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
