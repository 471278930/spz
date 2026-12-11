"""Regenerate mhxy_trade/assets/*.png from the reference screenshots, deterministically.

    python tools/make_assets.py [--server time|changwan|all] [--out DIR]

Most time-server crops come from fixtures 01 (empty window), 02 (other side ticked) and 06 (summons
view), cut at the rectangles mhxy_trade.layout defines.  The enabled 交易 button is fixture 10, which
is not a full screenshot but the 70x23 button crop itself (cut from the live grab
probe_out/client_grab.png by hand); tools/make_assets.py validates its size and copies it.  The
game's cursor sprite and its opacity mask come from docs/reference/cursor-sprite*.png (cut from a
live grab by tools/cursor_sprite_probe.py); the I-beam it shows over a text field comes from
docs/reference/cursor-ibeam*.png (cut from tools/aim_hover_probe.py's zoom images).

Changwan crops come from docs/reference/screenshots/changwan/01..05 and are written to
mhxy_trade/assets/changwan/; the four cursor images are copied from the time-server set because both
clients draw them identically.  If layout.py or any rectangle changes, rerun this and commit the PNGs.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade.assets import ASSET_DIR, ASSET_NAMES, CHANGWAN_ASSET_DIR, SHARED_ASSET_NAMES  # noqa: E402
from mhxy_trade.imaging import load_png, save_png  # noqa: E402
from mhxy_trade.layout import (CLIENT_SIZE, SCREENSHOT_CLIENT_ORIGIN, checkbox_rect, slot_rect,  # noqa: E402
                               summon_row_rect, title_band_rect, trade_button_rect, view_probe_rect)
from mhxy_trade.model import Image  # noqa: E402
from mhxy_trade.server import use_server  # noqa: E402

FIXTURES = ROOT / "docs" / "reference" / "screenshots"
CHANGWAN_FIXTURES = FIXTURES / "changwan"
SOURCE_FIXTURES = (1, 2, 6)
# Fixture 10 is already the 交易 button crop, not a full client-area screenshot (it is the live enabled state).
TRADE_BUTTON_ENABLED_FIXTURE = 10


def load_fixture_frame(n: int) -> Image:
    """Client-area crop (layout.CLIENT_SIZE) of reference screenshot n."""
    matches = sorted(FIXTURES.glob(f"{n:02d}-*.png"))
    if not matches:
        raise FileNotFoundError(f"no reference screenshot {n:02d} in {FIXTURES}")
    ox, oy = SCREENSHOT_CLIENT_ORIGIN
    w, h = CLIENT_SIZE
    return load_png(matches[0])[oy:oy + h, ox:ox + w].copy()


def load_trade_button_enabled_reference() -> Image:
    """The enabled 交易 button reference: fixture 10 is already the 70x23 crop taken from the live grab."""
    matches = sorted(FIXTURES.glob(f"{TRADE_BUTTON_ENABLED_FIXTURE:02d}-*.png"))
    if not matches:
        raise FileNotFoundError(
            f"no enabled 交易 button reference {TRADE_BUTTON_ENABLED_FIXTURE:02d} in {FIXTURES}")
    image = load_png(matches[0])
    rect = trade_button_rect()
    expected = (rect.h, rect.w)
    if image.shape[:2] != expected:
        raise ValueError(
            f"enabled 交易 button reference must be {rect.w}x{rect.h}, got "
            f"{image.shape[1]}x{image.shape[0]}")
    return image.copy()


CURSOR_SPRITE_REFERENCE = ROOT / "docs" / "reference" / "cursor-sprite.png"
CURSOR_SPRITE_MASK_REFERENCE = ROOT / "docs" / "reference" / "cursor-sprite-mask.png"
CURSOR_SPRITE_SIZE = (27, 27)
CURSOR_IBEAM_REFERENCE = ROOT / "docs" / "reference" / "cursor-ibeam.png"
CURSOR_IBEAM_MASK_REFERENCE = ROOT / "docs" / "reference" / "cursor-ibeam-mask.png"
CURSOR_IBEAM_SIZE = (22, 5)     # rows, columns


def _load_pair(paths: tuple[Path, Path], size: tuple[int, int], what: str) -> tuple[Image, Image]:
    images = []
    for path in paths:
        if not path.exists():
            raise FileNotFoundError(f"no {what} reference {path}")
        image = load_png(path)
        if image.shape[:2] != size:
            raise ValueError(f"{path.name} must be {size[1]}x{size[0]}, got {image.shape[1]}x{image.shape[0]}")
        images.append(image.copy())
    return images[0], images[1]


def load_cursor_sprite_references() -> tuple[Image, Image]:
    """The game's cursor sprite and its opacity mask, cut from a live grab (docs/reference)."""
    return _load_pair((CURSOR_SPRITE_REFERENCE, CURSOR_SPRITE_MASK_REFERENCE), CURSOR_SPRITE_SIZE,
                      "cursor sprite")


def load_cursor_ibeam_references() -> tuple[Image, Image]:
    """The game's I-beam cursor (shown over a text field) and its opacity mask (docs/reference)."""
    return _load_pair((CURSOR_IBEAM_REFERENCE, CURSOR_IBEAM_MASK_REFERENCE), CURSOR_IBEAM_SIZE,
                      "cursor I-beam")


def build_assets(frames: dict[int, Image], trade_button_enabled: Image,
                 cursor_sprite: Image, cursor_sprite_mask: Image,
                 cursor_ibeam: Image, cursor_ibeam_mask: Image) -> dict[str, Image]:
    f1, f2, f6 = frames[1], frames[2], frames[6]
    crops = {
        "title_band": title_band_rect().crop(f1),
        "empty_slot": slot_rect("other", 0).crop(f1),
        "empty_summon_row": summon_row_rect("own", 0).crop(f6),
        "items_layout": view_probe_rect("items").crop(f1),
        "summons_layout": view_probe_rect("summons").crop(f6),
        "checkbox_checked": checkbox_rect("other", "items").crop(f2),
        "checkbox_unchecked": checkbox_rect("own", "items").crop(f1),
        "checkbox_unchecked_other": checkbox_rect("other", "items").crop(f1),
        "trade_button_enabled": trade_button_enabled,
        "trade_button_disabled": trade_button_rect().crop(f1),
        "cursor_sprite": cursor_sprite,
        "cursor_sprite_mask": cursor_sprite_mask,
        "cursor_ibeam": cursor_ibeam,
        "cursor_ibeam_mask": cursor_ibeam_mask,
    }
    assert set(crops) == set(ASSET_NAMES), "make_assets and mhxy_trade.assets.Assets disagree on the asset list"
    return {name: img.copy() for name, img in crops.items()}


def write_assets(out_dir: Path) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sprite, sprite_mask = load_cursor_sprite_references()
    ibeam, ibeam_mask = load_cursor_ibeam_references()
    images = build_assets({n: load_fixture_frame(n) for n in SOURCE_FIXTURES},
                          load_trade_button_enabled_reference(), sprite, sprite_mask, ibeam, ibeam_mask)
    paths = []
    for name in ASSET_NAMES:
        path = out_dir / f"{name}.png"
        save_png(images[name], path)
        paths.append(path)
    return paths


def _changwan_shot(name: str) -> Image:
    path = CHANGWAN_FIXTURES / name
    if not path.exists():
        raise FileNotFoundError(f"no Changwan reference screenshot {path}")
    return load_png(path)


def build_changwan_assets() -> dict[str, Image]:
    """The Changwan trade-window reference set, cut at the changwan layout rectangles."""
    with use_server("changwan"):
        f1 = _changwan_shot("01-trade-empty.png")
        f2 = _changwan_shot("02-trade-other-confirmed.png")
        f3 = _changwan_shot("03-trade-both-confirmed.png")
        f4 = _changwan_shot("04-trade-summons.png")
        crops = {
            "title_band": title_band_rect().crop(f1),
            "empty_slot": slot_rect("other", 0).crop(f1),
            "empty_summon_row": summon_row_rect("own", 0).crop(f4),
            "items_layout": view_probe_rect("items").crop(f1),
            "summons_layout": view_probe_rect("summons").crop(f4),
            "checkbox_checked": checkbox_rect("other", "items").crop(f2),
            "checkbox_unchecked": checkbox_rect("own", "items").crop(f1),
            "checkbox_unchecked_other": checkbox_rect("other", "items").crop(f1),
            "trade_button_enabled": trade_button_rect().crop(f3),
            "trade_button_disabled": trade_button_rect().crop(f1),
        }
    return crops


def write_changwan_assets(out_dir: Path) -> list[Path]:
    """Write the Changwan set; the four cursor images are copied from the time-server assets."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    images = build_changwan_assets()
    paths = []
    for name, image in images.items():
        path = out_dir / f"{name}.png"
        save_png(image, path)
        paths.append(path)
    for name in SHARED_ASSET_NAMES:
        source = ASSET_DIR / f"{name}.png"
        if not source.exists():
            raise FileNotFoundError(f"missing shared cursor asset {source}; run --server time first")
        target = out_dir / f"{name}.png"
        shutil.copyfile(source, target)
        paths.append(target)
    if sorted(p.name for p in out_dir.glob("*.png")) != sorted(f"{n}.png" for n in ASSET_NAMES):
        raise ValueError("Changwan asset set does not match mhxy_trade.assets.ASSET_NAMES")
    return paths


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Regenerate the reference-image assets from the screenshot fixtures.")
    ap.add_argument("--server", choices=("time", "changwan", "all"), default="time",
                    help="which client's asset set to generate (default: time)")
    ap.add_argument("--out", default=None,
                    help="output directory (default: mhxy_trade/assets for time, "
                         "mhxy_trade/assets/changwan for changwan; not used with --server all)")
    args = ap.parse_args(argv)
    if args.server == "all":
        if args.out is not None:
            raise SystemExit("--out 只能和单个 --server 一起使用")
        targets = [(ASSET_DIR, write_assets, "time"), (CHANGWAN_ASSET_DIR, write_changwan_assets, "changwan")]
    elif args.server == "changwan":
        targets = [(Path(args.out) if args.out else CHANGWAN_ASSET_DIR, write_changwan_assets, "changwan")]
    else:
        targets = [(Path(args.out) if args.out else ASSET_DIR, write_assets, "time")]
    for out_dir, writer, _server in targets:
        for path in writer(out_dir):
            print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
