"""On-disk template library: PNG files plus one JSON index, exact-pixel lookup via a hash of the bytes.

Layout under the store root:
  index.json              {"version": 1, "icons": {name: file}, "summons": {name: file},
                           "glyphs": {font: {char: file}}, "variants": {item: {variant: hex signature}}}
  icons/<hash>.png        file names are a hash of the name, never the name itself
  summons/<hash>.png
New template kinds (glyphs, variants) are added as further sections of the index and further sub-directories.
Variant signatures are opaque bytes (see tooltip.variant_signature), so they are kept as hex in the index
rather than in files.  Icon templates are stored and matched with the two dynamic-overlay corners (stack badge,
lock mark) blanked (see ``mask_icon``); every other pixel must still match exactly.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np

from .imaging import load_png, save_png
from .model import Image
from .server import resolve_server

# On Changwan, dragging the translucent trade dialog can drift 1-few slot-border pixels by +-1 RGB
# (real-machine 2026-12-09 22:43:32: pixel (3,53) drifted by 1 RGB unit on 12007422).  Different
# items differ on hundreds of pixels by >100 RGB, so a <=1% / <=4-RGB fallback is unambiguous.
_CHANGWAN_ICON_MAX_DIFF_SHARE = 0.01
_CHANGWAN_ICON_MAX_DELTA = 4

_INDEX = "index.json"
_VERSION = 1

# Dynamic overlays the game draws on an item slot icon: a stack-count badge at the top-left and,
# for locked items, a lock mark at the top-right.  Both live inside a fixed 24x24 corner square
# of the 52x52 slot crop.  They are blanked to a sentinel before an icon is stored or matched, so
# a stack of 20 enrolled at one moment still matches a stack of 1 at another.  Everything outside
# these two squares is compared exactly.
_ICON_OVERLAY_SIZE = 24
_ICON_SENTINEL = np.array([0, 0, 0], dtype=np.uint8)


def mask_icon(img: Image) -> Image:
    """Copy of a slot crop with both dynamic-overlay corners blanked to a sentinel.

    Only a crop large enough to hold the fixed 24x24 overlay squares is masked; smaller images
    (synthetic test icons) have no overlay geometry and are returned unchanged.
    """
    out = np.ascontiguousarray(img, dtype=np.uint8).copy()
    h, w = out.shape[:2]
    if h < _ICON_OVERLAY_SIZE or w < _ICON_OVERLAY_SIZE:
        return out
    out[0:_ICON_OVERLAY_SIZE, 0:_ICON_OVERLAY_SIZE] = _ICON_SENTINEL
    out[0:_ICON_OVERLAY_SIZE, w - _ICON_OVERLAY_SIZE:w] = _ICON_SENTINEL
    return out


class DuplicateIcon(Exception):
    def __init__(self, existing: str):
        super().__init__(f"identical icon pixels already enrolled as {existing!r}")
        self.existing = existing


def _pixel_key(img: Image) -> tuple:
    arr = np.ascontiguousarray(img, dtype=np.uint8)
    return (arr.shape, hashlib.sha1(arr.tobytes()).digest())


def _file_for(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:24] + ".png"


class _Section:
    """One kind of template: name -> image, plus pixel-key -> names for O(1) lookup.

    ``transform`` (icons only) is applied to every image before it is remembered, stored or
    matched, so the on-disk template and every query share the same masked pixels.
    """

    def __init__(self, root: Path, kind: str, files: dict[str, str],
                 transform: Callable[[Image], Image] | None = None):
        self.dir = root / kind
        self.files = dict(files)
        self.transform = transform or (lambda img: img)
        self.images: dict[str, Image] = {}
        self.by_key: dict[tuple, list[str]] = {}
        for name, fname in self.files.items():
            self._remember(name, self.transform(load_png(self.dir / fname)))

    def _remember(self, name: str, img: Image) -> None:
        self.images[name] = img
        self.by_key.setdefault(_pixel_key(img), []).append(name)

    def _forget(self, name: str) -> None:
        key = _pixel_key(self.images.pop(name))
        names = self.by_key[key]
        names.remove(name)
        if not names:
            del self.by_key[key]

    def put(self, name: str, img: Image) -> None:
        img = self.transform(np.ascontiguousarray(img, dtype=np.uint8).copy())
        if name in self.images:
            self._forget(name)
        self.dir.mkdir(parents=True, exist_ok=True)
        fname = _file_for(name)
        save_png(img, self.dir / fname)
        self.files[name] = fname
        self._remember(name, img)

    def match(self, img: Image) -> list[str]:
        img = self.transform(img)
        key = _pixel_key(img)
        # the hash narrows to candidates; compare shape and bytes for real so a hash collision cannot matter
        return [n for n in self.by_key.get(key, []) if np.array_equal(self.images[n], img)]


class TemplateStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        index_path = self.root / _INDEX
        index = {}
        if index_path.exists():
            index = json.loads(index_path.read_text(encoding="utf-8"))
        self._icons = _Section(self.root, "icons", index.get("icons", {}), mask_icon)
        self._summons = _Section(self.root, "summons", index.get("summons", {}))
        # glyphs: one section per font, stored under glyphs/<font>/, index key "glyphs": {font: {char: file}}
        self._glyphs = {font: _Section(self.root / "glyphs", font, files)
                        for font, files in index.get("glyphs", {}).items()}
        # variants: item -> variant -> signature bytes (hex in the index, see tooltip.variant_signature)
        self._variants: dict[str, dict[str, bytes]] = {
            item: {variant: bytes.fromhex(sig) for variant, sig in variants.items()}
            for item, variants in index.get("variants", {}).items()}

    def _save_index(self) -> None:
        with self._lock:
            index = {"version": _VERSION, "icons": self._icons.files, "summons": self._summons.files,
                     "glyphs": {font: sec.files for font, sec in self._glyphs.items()},
                     "variants": {item: {variant: sig.hex() for variant, sig in variants.items()}
                                  for item, variants in self._variants.items()}}
            tmp = self.root / (_INDEX + ".tmp")
            tmp.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.root / _INDEX)

    def add_icon(self, name: str, img: Image) -> None:
        with self._lock:
            for existing in self._icons.match(img):
                if existing != name:
                    raise DuplicateIcon(existing)
            self._icons.put(name, img)
            self._save_index()

    def match_icon(self, img: Image) -> list[str]:
        with self._lock:
            exact = self._icons.match(img)
            if exact or resolve_server() != "changwan":
                return exact
            masked = self._icons.transform(img)
            hits: list[str] = []
            for name, ref in self._icons.images.items():
                if ref.shape != masked.shape:
                    continue
                delta = np.abs(masked.astype(np.int16) - ref.astype(np.int16)).max(axis=-1)
                if int(delta.max()) > _CHANGWAN_ICON_MAX_DELTA:
                    continue
                if int(np.count_nonzero(delta)) <= int(ref.shape[0] * ref.shape[1] * _CHANGWAN_ICON_MAX_DIFF_SHARE):
                    hits.append(name)
            return hits

    def has_icon(self, name: str) -> bool:
        with self._lock:
            return name in self._icons.files

    def add_summon(self, name: str, row_img: Image) -> None:
        with self._lock:
            self._summons.put(name, row_img)
            self._save_index()

    def match_summon(self, row_img: Image) -> list[str]:
        with self._lock:
            return self._summons.match(row_img)

    def has_summon(self, name: str) -> bool:
        with self._lock:
            return name in self._summons.files

    def add_glyph(self, font: str, ch: str, img: Image) -> None:
        with self._lock:
            sec = self._glyphs.get(font)
            if sec is not None:
                for existing in sec.match(img):
                    if existing != ch:
                        raise ValueError(f"glyph pixels already enrolled as {existing!r} in font {font!r}")
            else:
                sec = self._glyphs[font] = _Section(self.root / "glyphs", font, {})
            sec.put(ch, img)
            self._save_index()

    def glyphs(self, font: str) -> dict[str, Image]:
        with self._lock:
            sec = self._glyphs.get(font)
            return dict(sec.images) if sec else {}

    def add_variant(self, item: str, variant: str, signature: bytes) -> None:
        """Enrol `signature` as `variant` of `item`; re-adding the same pair overwrites the old signature.

        A signature already enrolled under a different variant of the same item is ambiguous and rejected.
        The same signature may be used by different items (matching is always scoped to one item).
        """
        signature = bytes(signature)
        with self._lock:
            variants = self._variants.setdefault(item, {})
            for other, sig in variants.items():
                if other != variant and sig == signature:
                    raise ValueError(f"identical variant signature already enrolled as {other!r} for item {item!r}")
            variants[variant] = signature
            self._save_index()

    def match_variant(self, item: str, signature: bytes) -> str | None:
        signature = bytes(signature)
        with self._lock:
            for variant, sig in self._variants.get(item, {}).items():
                if sig == signature:
                    return variant
            return None

    def variants(self, item: str) -> list[str]:
        with self._lock:
            return list(self._variants.get(item, {}))
