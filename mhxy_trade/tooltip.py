"""Hover tooltips: find the box above a slot, extract only its text pixels, and match a variant signature.

The tooltip is semi-transparent, so nothing outside the text is compared. Three reference screenshots
(07-09, other-side slots 1/2/3) show the layout: a 1-px near-white frame, a large icon on the left, and a text
column whose first glyph starts 119-122 px right of the frame's left edge. Measured colours there:
  * frame and description text: (248,252,248) / (255,255,255) - both pass a "min channel >= 200" test
  * titles and value lines: (255,255,0) - red and green >= 200, blue <= 120
  * olive (150,155,56) is the yellow text's anti-aliased edge; it is not needed (the yellow core is stable)
The 精魄灵石 icon (screenshot 09) contains yellow pixels at frame-relative x < 100, so starting the mask at
x = 120 keeps it out of the text entirely.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Literal

import numpy as np

from .layout import tooltip_search_rect
from .model import Image, Rect
from .templates import TemplateStore

# The frame is drawn in the same near-white as white text: only a long straight run distinguishes it.
# The time server's border is 248,252,248; the Changwan server's is a flat 187,187,187, so the floor
# is 180 (validated against all time-server fixtures 01-09: no false positive).
_FRAME_MIN_CHANNEL = 180
_MIN_ROW_RUN = 150          # observed frame width 314 px; a text line never forms a run this long
_MIN_COL_RUN = 80           # observed frame height 168-170 px
_MIN_FRAME_HEIGHT = 40
_FRAME_FILL = 0.8           # fraction of the opposite border each edge must bridge (cursor/rounded corners eat a few px)

# Start of the text column relative to the frame's left edge (measured 119, 121, 122 on screenshots 07-09).
TEXT_COLUMN_X = 120

_TEXT_MIN_CHANNEL = 200     # white text (255,255,255) and frame white (248,252,248)
_YELLOW_MAX_BLUE = 120      # yellow text (255,255,0)/(255,255,1); excludes every channel of the 0..89 noise

_SIG_MAGIC = b"mhxy-tooltip-v1\n"
# Which text bands identify a variant when the config names none: only the last one (the description
# and the "所带技能"/"五行" line).  The title is not compared: variants are looked up per item, and its
# yellow edge pixels follow whatever the semi-transparent box covers, so the same tooltip over another
# slot differed from the enrolled one by a few title pixels and matched nothing.
DEFAULT_LINES: tuple[int, ...] = (-1,)


def _longest_run(flags: np.ndarray) -> int:
    if not flags.any():
        return 0
    padded = np.concatenate(([False], flags, [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return int((edges[1::2] - edges[0::2]).max())


def find_tooltip(frame: Image, slot_index: int) -> Rect | None:
    """The tooltip box above the other side's slot `slot_index`, in client coordinates, or None if absent.

    A tooltip is recognised by its rectangle of near-white 1-px border: two long horizontal bright runs whose
    ends are joined by two long vertical bright runs. No other bright structure in the search area forms that.
    """
    search = tooltip_search_rect(slot_index)
    if search.w < _MIN_ROW_RUN or search.h < _MIN_COL_RUN:
        return None
    crop = search.crop(frame)
    if crop.size == 0:
        return None
    bright = crop.min(axis=2) >= _FRAME_MIN_CHANNEL

    row_runs = np.array([_longest_run(bright[i]) for i in range(bright.shape[0])])
    rows = np.flatnonzero(row_runs >= _MIN_ROW_RUN)
    if rows.size < 2:
        return None
    top, bottom = int(rows[0]), int(rows[-1])
    if bottom - top < _MIN_FRAME_HEIGHT:
        return None

    rows_span = bright[top:bottom + 1]
    col_runs = np.array([_longest_run(rows_span[:, j]) for j in range(rows_span.shape[1])])
    cols = np.flatnonzero(col_runs >= _MIN_COL_RUN)
    if cols.size < 2:
        return None
    left, right = int(cols[0]), int(cols[-1])
    width, height = right - left + 1, bottom - top + 1
    if width < _MIN_ROW_RUN or height < _MIN_COL_RUN:
        return None

    # the four edges must really form a rectangle, not two unrelated bright lines or columns
    if bright[top, left:right + 1].sum() < _FRAME_FILL * width:
        return None
    if bright[bottom, left:right + 1].sum() < _FRAME_FILL * width:
        return None
    if bright[top:bottom + 1, left].sum() < _FRAME_FILL * height:
        return None
    if bright[top:bottom + 1, right].sum() < _FRAME_FILL * height:
        return None

    return Rect(search.x + left, search.y + top, width, height)


def tooltip_visible(frame: Image) -> bool:
    """True when any of the other side's three slots has a tooltip above it."""
    return any(find_tooltip(frame, i) is not None for i in range(3))


def text_mask(frame: Image, rect: Rect) -> np.ndarray:
    """Bool mask (shape rect.h x rect.w) of the tooltip's text pixels, text column only.

    The frame border (first/last row, last column) is excluded structurally; its white is the same colour as the
    description text. The icon column (x < TEXT_COLUMN_X) is excluded so the icon's yellow cannot enter the mask.
    """
    crop = rect.crop(frame)
    mask = np.zeros((rect.h, rect.w), dtype=bool)
    if crop.size == 0:
        return mask
    r, g, b = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
    white = (r >= _TEXT_MIN_CHANNEL) & (g >= _TEXT_MIN_CHANNEL) & (b >= _TEXT_MIN_CHANNEL)
    yellow = (r >= _TEXT_MIN_CHANNEL) & (g >= _TEXT_MIN_CHANNEL) & (b <= _YELLOW_MAX_BLUE)
    text = white | yellow
    ch, cw = text.shape
    mask[1:ch - 1, TEXT_COLUMN_X:cw - 1] = text[1:ch - 1, TEXT_COLUMN_X:cw - 1]
    return mask


def _line_segments(mask: np.ndarray) -> list[tuple[int, int]]:
    """Row bands that contain any text pixel, as half-open (start, end) pairs."""
    segments: list[tuple[int, int]] = []
    start: int | None = None
    for i, has_text in enumerate(mask.any(axis=1)):
        if has_text and start is None:
            start = i
        elif not has_text and start is not None:
            segments.append((start, i))
            start = None
    if start is not None:
        segments.append((start, mask.shape[0]))
    return segments


def variant_signature(mask: np.ndarray, lines: tuple[int, ...] = DEFAULT_LINES) -> bytes:
    """Canonical bytes for the selected text lines of `mask`; independent of where the mask sits.

    Lines are the row bands of the horizontal projection. `lines` indexes them (negative indices allowed;
    out of range raises ValueError). Each selected band is cropped to the bounding box of its pixels, and the
    crop's shape is serialised together with its packed bits so equal bit counts in different layouts cannot
    collide.
    """
    mask = np.asarray(mask, dtype=bool)
    if mask.ndim != 2:
        raise ValueError(f"mask must be 2-D, got shape {mask.shape!r}")
    segments = _line_segments(mask)
    crops = []
    for line in lines:
        try:
            y0, y1 = segments[line]
        except IndexError:
            raise ValueError(f"line index {line} out of range for {len(segments)} text line(s)") from None
        band = mask[y0:y1]
        xs = np.flatnonzero(band.any(axis=0))
        crops.append(band[:, xs[0]:xs[-1] + 1])

    out = bytearray(_SIG_MAGIC)
    out += struct.pack("<I", len(crops))
    for crop in crops:
        out += struct.pack("<II", crop.shape[0], crop.shape[1])
        out += np.packbits(crop, axis=None).tobytes()
    return bytes(out)


@dataclass(frozen=True)
class TooltipRead:
    state: Literal["matched", "unknown", "absent"]
    variant: str | None


def read_tooltip(frame: Image, slot_index: int, item: str, store: TemplateStore,
                 lines: tuple[int, ...] = DEFAULT_LINES) -> TooltipRead:
    """Find the slot's tooltip and look its text up among `item`'s enrolled variants.

    A present tooltip whose text cannot be used (no text bands, or `lines` names a band it does not have) is
    unreadable, not an error: it reads as "unknown", the same safe direction as no matching variant.
    """
    rect = find_tooltip(frame, slot_index)
    if rect is None:
        return TooltipRead("absent", None)
    try:
        signature = variant_signature(text_mask(frame, rect), lines)
    except ValueError:  # variant_signature's only ValueError: no such text band for the configured `lines`
        return TooltipRead("unknown", None)
    variant = store.match_variant(item, signature)
    if variant is None:
        return TooltipRead("unknown", None)
    return TooltipRead("matched", variant)
