"""Exact-pixel number reading for the quantity box and the silver box.

The box crops from layout.qty_rect/silver_rect include the box frame: a 1-px outline on the top and bottom rows
and rounded-corner shading that reaches at most 5 px in from the left/right edges (rows 1-4 and 17-20).
Those pixels are not background, so before segmenting we trim a fixed margin (_MARGIN_X, _MARGIN_Y); everything
a caret or digit can occupy lies inside the trimmed interior.

Background = most frequent colour of the interior. Segments = runs of columns that are not entirely background;
each glyph is cropped to its own bounding box, so templates do not depend on position.  Matching compares each
glyph's foreground *mask* (every pixel that is not the background colour), not its raw RGB pixels, so the same
digit matches whether its box is focused or not; the mask shape and every boolean must be identical.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np

from .model import Image
from .templates import TemplateStore

Font = Literal["qty", "silver"]

_MARGIN_X = 5
_MARGIN_Y = 1

# A real digit is much larger than this.  Anything narrower/shorter is a text caret sliver or
# noise, never a glyph; storing it would poison every later read.
MIN_GLYPH_WIDTH = 2
MIN_GLYPH_HEIGHT = 5

# A digit in this font is about 11 px tall and 7 px wide.  Anything wider/taller is two digits
# that touch (a merged pair) or a caret glued to a digit, never one glyph.
MAX_GLYPH_WIDTH = 14
MAX_GLYPH_HEIGHT = 12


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


def _split_at_valleys(fg_columns: np.ndarray, parts: int) -> list[tuple[int, int]]:
    """Partition an ink span into ``parts`` ranges, cutting at the lowest-ink columns.

    ``fg_columns`` is the foreground-pixel count of every column in the overall ink span.  The
    cut column is treated as a separator and belongs to neither side, so two glyphs that touch
    through a single anti-aliased pixel can be separated cleanly.  Primary cost is the total ink
    on the cut columns; ties are broken towards equal part widths (even spacing).  Every part
    must be non-empty and contain at least one foreground pixel.
    """
    counts = np.asarray(fg_columns, dtype=np.int64)
    n = int(counts.shape[0])
    if parts <= 0 or n < 2 * parts - 1:
        return []
    if parts == 1:
        return [(0, n)] if bool(counts.any()) else []
    ink_prefix = np.concatenate(([0], np.cumsum(counts > 0)))
    ideal_width = n / parts

    def has_ink(start: int, end: int) -> bool:
        return bool(ink_prefix[end] - ink_prefix[start])

    best: dict[tuple[int, int], tuple[float, float, tuple[int, ...]] | None] = {}

    def solve(start: int, left: int) -> tuple[float, float, tuple[int, ...]] | None:
        """Best (cut ink, spacing error, cuts) for counts[start:] split into ``left`` parts."""
        key = (start, left)
        if key in best:
            return best[key]
        if left == 1:
            result = (0.0, (n - start - ideal_width) ** 2, ()) if has_ink(start, n) else None
            best[key] = result
            return result
        result = None
        # A cut at `cut` removes that column; both sides must still hold `left` parts total.
        for cut in range(start + 1, n):
            if not has_ink(start, cut):
                continue
            rest = solve(cut + 1, left - 1)
            if rest is None:
                continue
            candidate = (float(counts[cut]) + rest[0],
                         (cut - start - ideal_width) ** 2 + rest[1],
                         (cut,) + rest[2])
            if result is None or candidate[:2] < result[:2]:
                result = candidate
        best[key] = result
        return result

    solved = solve(0, parts)
    if solved is None:
        return []
    ranges: list[tuple[int, int]] = []
    start = 0
    for cut in solved[2]:
        ranges.append((start, cut))
        start = cut + 1
    ranges.append((start, n))
    return ranges


def _crop_part(inner: Image, fg: np.ndarray, start: int, end: int) -> Image | None:
    """Crop columns [start, end) to their own foreground bounding box (or None when empty)."""
    part = fg[:, start:end]
    rows = np.flatnonzero(part.any(axis=1))
    cols = np.flatnonzero(part.any(axis=0))
    if len(rows) == 0 or len(cols) == 0:
        return None
    x0, x1 = start + int(cols[0]), start + int(cols[-1]) + 1
    y0, y1 = int(rows[0]), int(rows[-1]) + 1
    return inner[y0:y1, x0:x1].copy()


def _valley_segments(box: Image, expected: int) -> tuple[list[Image], tuple[int, ...]]:
    """Split the overall ink span into ``expected`` glyphs when zero-gap segmentation is short.

    Returns the glyph crops and the absolute cut columns (relative to the trimmed interior), or
    ``([], ())`` when the span cannot be split into exactly ``expected`` non-empty glyphs.
    """
    inner = _interior(box)
    fg = _foreground(inner)
    ink = np.flatnonzero(fg.any(axis=0))
    if len(ink) == 0:
        return [], ()
    span_start, span_end = int(ink[0]), int(ink[-1]) + 1
    counts = fg[:, span_start:span_end].sum(axis=0)
    ranges = _split_at_valleys(counts, expected)
    if len(ranges) != expected:
        return [], ()
    cuts = tuple(span_start + end for _, end in ranges[:-1])
    out: list[Image] = []
    for start, end in ranges:
        part = _crop_part(inner, fg, span_start + start, span_start + end)
        if part is None:
            return [], ()
        out.append(part)
    return out, cuts


def segment_glyphs(box: Image, expected: int | None = None) -> list[Image]:
    """Return one cropped image per glyph.

    Without ``expected`` this is exactly the old all-background-column split.  ``expected`` is the
    operator-provided character count; it is only used when zero-gap segmentation found too few
    glyphs, which is the case when two glyphs touch.  If zero-gap segmentation already found
    ``expected`` or more glyphs, its result is returned unchanged, so clean gaps and count
    mismatches keep their previous behaviour.
    """
    segs = _segments(box)
    if expected is None or expected <= 0 or len(segs) >= expected:
        return segs
    split, _ = _valley_segments(box, expected)
    return split if len(split) == expected else segs


def _split_prompt(text: str, zero_gap_count: int, cuts: tuple[int, ...]) -> str:
    cut_text = "、".join(str(cut) for cut in cuts)
    hint = ""
    if text.startswith("0") and zero_gap_count < len(text):
        hint = (f"提示：游戏输入框可能隐藏了开头的 0，框里显示的数字可能比「{text}」少一位；"
                "如果框里实际显示的不是这个数字，请回答 n。")
    return (f"框内字形粘连：检测到 {zero_gap_count} 段，按「{text}」切成 {len(text)} 段"
            f"（切分列：{cut_text}）。{hint}请确认交易框里显示的数字确实是 {text} [y/N]: ")


def confirmed_valley_segments(box: Image, text: str, zero_gap_count: int,
                              confirm: Callable[[str], bool] | None) -> list[Image]:
    """Split ``box`` into ``len(text)`` glyphs, asking ``confirm`` before trusting the split.

    Returns ``[]`` when the ink span cannot be split into exactly ``len(text)`` non-empty parts.
    When cuts are needed but no ``confirm`` is available, or it refuses, a ``ValueError`` is
    raised so nothing is written.  ``zero_gap_count`` is only used for the prompt/hint text.
    """
    split, cuts = _valley_segments(box, len(text))
    if len(split) != len(text):
        return []
    if cuts:
        if confirm is None:
            raise ValueError("框内字形粘连，无法自动确认位数；请交互运行时确认")
        if not confirm(_split_prompt(text, zero_gap_count, cuts)):
            raise ValueError("未确认字形粘连切分，没有录入任何字模")
    return split


def segment_count(box: Image) -> int:
    """Number of zero-gap foreground segments, i.e. the split :func:`read_number` sees."""
    return len(_segments(box))


def valley_split_count(box: Image, expected: int) -> int:
    """How many glyphs valley-splitting would yield, or 0 when it cannot split exactly."""
    split, _ = _valley_segments(box, expected)
    return len(split)


def implausible_glyph_index(segments: list[Image]) -> int | None:
    """Position of the first segment too small to be a digit, or None when all look real.

    A blinking caret can be captured as a very narrow/tall sliver and a stray pixel as a 1x1
    crop; both would otherwise be stored as (and later matched instead of) a digit.
    """
    for i, segment in enumerate(segments):
        height, width = segment.shape[:2]
        if width < MIN_GLYPH_WIDTH or height < MIN_GLYPH_HEIGHT:
            return i
    return None


def oversized_glyph_index(segments: list[Image]) -> int | None:
    """Position of the first segment too large to be one digit, or None when all look plausible.

    A digit here is about 11 px tall and 7 px wide; a segment wider than 14 or taller than 12 px
    is two touching digits (a merged pair) or a caret glued to a digit.  Storing it as one glyph
    would make every later read of that box fail.
    """
    for i, segment in enumerate(segments):
        height, width = segment.shape[:2]
        if width > MAX_GLYPH_WIDTH or height > MAX_GLYPH_HEIGHT:
            return i
    return None


def segments_for_enrollment(box: Image, text: str,
                            confirm: Callable[[str], bool] | None = None) -> list[Image]:
    """Segments for enrollment; valley splitting requires explicit human confirmation.

    ``text`` is the operator-provided number.  Zero-gap segmentation is used whenever it already
    has at least as many segments as ``text`` has characters, so clean single/gap-segmented boxes
    never prompt.  When glyphs touch (zero-gap produced fewer segments) the span is split, but
    only after ``confirm`` accepts the described split; if no ``confirm`` is supplied or it
    returns False, ValueError is raised before anything is written.  Cut columns are absolute
    indexes in the trimmed interior.
    """
    zero_gap = _segments(box)
    if not text or len(zero_gap) >= len(text) or not zero_gap:
        return zero_gap
    split = confirmed_valley_segments(box, text, len(zero_gap), confirm)
    return split if len(split) == len(text) else zero_gap


_MAX_SPLIT_DEPTH = 3


def _glyph_mask(glyph: Image) -> np.ndarray:
    """Boolean foreground mask of a glyph crop: every pixel except the box background colour.

    The background is chosen by the same most-frequent-colour rule used for the whole box
    (:func:`_foreground`), so the mask is independent of the *exact* background colour: the own
    silver box and the other side's silver box draw different backgrounds, but the boolean shape
    of a digit is the same in both.  The raw crop is still what enrollment stores.
    """
    return _foreground(glyph)


def glyph_matches(segment: Image, glyph: Image) -> bool:
    """True when a segment and a template have the identical foreground shape mask.

    Same rule the reader uses (``_match_glyph``): mask shape and every boolean must match, with
    no tolerance, so the comparison is independent of the box's focus/background colour.
    """
    seg_mask = _glyph_mask(segment)
    mask = _glyph_mask(glyph)
    return mask.shape == seg_mask.shape and np.array_equal(mask, seg_mask)


def _match_glyph(seg: Image, known: dict[str, Image]) -> str | None:
    """Exact shape match: identical mask shape and every boolean identical, no tolerance."""
    hits = [ch for ch, glyph in known.items() if glyph_matches(seg, glyph)]
    return hits[0] if len(hits) == 1 else None


def _valley_candidates(counts: np.ndarray) -> list[int]:
    """Interior columns that are local ink minima, i.e. candidate glyph boundaries."""
    if counts.shape[0] < 3:
        return []
    inner = counts[1:-1]
    mask = (inner <= counts[:-2]) & (inner <= counts[2:])
    return [int(i) + 1 for i in np.flatnonzero(mask)]


def _parse_span(seg: Image, known: dict[str, Image], depth: int,
                cache: dict[tuple, str | None]) -> str | None:
    """Parse one connected ink span, splitting at valleys, or None when absent/ambiguous.

    A span is accepted only when it is one known glyph or when exactly one valley split yields
    two halves that each parse unambiguously.  Two or more valid split positions are ambiguous
    and therefore unreadable; the parser never guesses.  ``depth`` limits nested splits.
    """
    key = (seg.shape, seg.tobytes(), depth)
    if key in cache:
        return cache[key]
    hit = _match_glyph(seg, known)
    if hit is not None or depth <= 0:
        cache[key] = hit
        return hit

    fg = _foreground(seg)
    counts = fg.sum(axis=0)
    width = int(counts.shape[0])
    valid: list[str] = []
    for cut in _valley_candidates(counts):
        left = _crop_part(seg, fg, 0, cut)
        right = _crop_part(seg, fg, cut + 1, width)
        if left is None or right is None:
            continue
        left_text = _parse_span(left, known, depth - 1, cache)
        if left_text is None:
            continue
        right_text = _parse_span(right, known, depth - 1, cache)
        if right_text is None:
            continue
        valid.append(left_text + right_text)
    result = valid[0] if len(valid) == 1 else None
    cache[key] = result
    return result


def read_number(box: Image, font: Font, store: TemplateStore) -> NumberRead:
    segs = _segments(box)
    if not segs:
        return NumberRead("blank", None)
    known = store.glyphs(font)
    cache: dict[tuple, str | None] = {}
    digits = []
    for seg in segs:
        parsed = _parse_span(seg, known, _MAX_SPLIT_DEPTH, cache)
        if parsed is None:
            return NumberRead("unreadable", None)
        digits.append(parsed)
    text = "".join(digits)
    if not text.isdigit():
        return NumberRead("unreadable", None)
    return NumberRead("number", int(text))


def enroll_sample(box: Image, store: TemplateStore, font: Font, text: str,
                  confirm: Callable[[str], bool] | None = None) -> None:
    segs = segments_for_enrollment(box, text, confirm)
    if len(segs) != len(text):
        raise ValueError(f"sample has {len(segs)} glyphs but text {text!r} has {len(text)}")
    for ch, seg in zip(text, segs):
        store.add_glyph(font, ch, seg)
