"""Exact-pixel number reading for the quantity box and the silver box.

The box crops from layout.qty_rect/silver_rect include the box frame: a 1-px outline on the top and bottom rows
and rounded-corner shading that reaches at most 5 px in from the left/right edges (rows 1-4 and 17-20).
Those pixels are not background, so before segmenting we trim a fixed margin (_MARGIN_X, _MARGIN_Y); everything
a caret or digit can occupy lies inside the trimmed interior.

Background = most frequent colour of the interior. Segments = runs of columns that are not entirely background;
each glyph is cropped to its own bounding box, so templates do not depend on position.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

from .model import Image
from .templates import TemplateStore

Font = Literal["qty", "silver"]

_MARGIN_X = 5
_MARGIN_Y = 1


@dataclass(frozen=True)
class NumberRead:
    kind: Literal["blank", "number", "unreadable"]
    value: int | None


def _interior(box: Image) -> Image:
    h, w = box.shape[:2]
    if h <= 2 * _MARGIN_Y or w <= 2 * _MARGIN_X:
        return box
    return box[_MARGIN_Y:h - _MARGIN_Y, _MARGIN_X:w - _MARGIN_X]


def _foreground(inner: Image) -> np.ndarray:
    flat = np.ascontiguousarray(inner).reshape(-1, 3)
    colours, counts = np.unique(flat, axis=0, return_counts=True)
    bg = colours[np.argmax(counts)]
    return (inner != bg).any(axis=2)


def _segments(box: Image) -> list[Image]:
    inner = _interior(box)
    fg = _foreground(inner)
    cols = fg.any(axis=0)
    out: list[Image] = []
    x = 0
    w = fg.shape[1]
    while x < w:
        if not cols[x]:
            x += 1
            continue
        x0 = x
        while x < w and cols[x]:
            x += 1
        rows = np.flatnonzero(fg[:, x0:x].any(axis=1))
        out.append(inner[rows[0]:rows[-1] + 1, x0:x].copy())
    return out


def segment_glyphs(box: Image) -> list[Image]:
    return _segments(box)


def read_number(box: Image, font: Font, store: TemplateStore) -> NumberRead:
    segs = _segments(box)
    if not segs:
        return NumberRead("blank", None)
    known = store.glyphs(font)
    digits = []
    for seg in segs:
        hits = [ch for ch, g in known.items() if g.shape == seg.shape and np.array_equal(g, seg)]
        if len(hits) != 1:
            return NumberRead("unreadable", None)
        digits.append(hits[0])
    text = "".join(digits)
    if not text.isdigit():
        return NumberRead("unreadable", None)
    return NumberRead("number", int(text))


def enroll_sample(store: TemplateStore, font: Font, text: str, box: Image) -> None:
    segs = _segments(box)
    if len(segs) != len(text):
        raise ValueError(f"sample has {len(segs)} glyphs but text {text!r} has {len(text)}")
    for ch, seg in zip(text, segs):
        store.add_glyph(font, ch, seg)
