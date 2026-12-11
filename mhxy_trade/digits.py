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

# The input caret is a 1-2 px wide bar taller than the digits, and it touches the digit it
# follows, so zero-gap segmentation merges them into one over-tall segment.  A caret bar is
# trimmed by dropping the over-tall edge run, never a wider body (that is a merged pair).  When
# no glyph height is known, the trim target is capped at 13 px so a clean digit is never shaved.
_TRIM_CAP = 13
_TRIM_MAX_SIDE = 3
_TRIM_MAX_RUN = 2
_TRIM_MIN_WIDTH = 4

# A caret that is not glued to a digit survives segmentation as its own 1-2 px wide, tall bar.
# A focused but empty box shows exactly this, so a caret-only segment means "no number", not an
# unknown glyph.  A genuine ``1`` is at least 4 px wide, so this rule never hides a digit.
_CARET_MAX_WIDTH = 2
_CARET_MIN_HEIGHT = 8

# Background pixels of a segment are repainted to this colour when the segment is cropped out of the
# box.  The box-level background detection (solid or row-striped) is reliable on the whole box but not
# on a small glyph crop, where the strokes can outnumber the background on one row parity; a uniform
# sentinel makes every later mask computation see one plain background.  (0,0,0) never occurs as the
# background of either box style, and a pasted join pixel of (1,1,1) still counts as ink.
_NORMALISED_BG = (0, 0, 0)


@dataclass(frozen=True)
class NumberRead:
    kind: Literal["blank", "number", "unreadable"]
    value: int | None


def _interior(box: Image) -> Image:
    h, w = box.shape[:2]
    if h <= 2 * _MARGIN_Y or w <= 2 * _MARGIN_X:
        return box
    return box[_MARGIN_Y:h - _MARGIN_Y, _MARGIN_X:w - _MARGIN_X]


def _most_frequent_colour(pixels: np.ndarray) -> tuple[np.ndarray, float]:
    """The most frequent colour in a flat Nx3 array and the share of pixels it covers."""
    flat = np.ascontiguousarray(pixels).reshape(-1, 3)
    colours, counts = np.unique(flat, axis=0, return_counts=True)
    best = int(np.argmax(counts))
    return colours[best], float(counts[best]) / float(flat.shape[0])


def _foreground(inner: Image) -> np.ndarray:
    """Bool mask of every pixel that differs from the box background.

    The Changwan server paints the other side's silver box with a 1 px horizontal double stripe: even
    rows use one background colour and odd rows another.  Treating the whole box as one colour would
    let every stripe pixel count as ink.  When *each row parity* has its own dominant colour covering
    most of its rows, the two colours are the background of their parity; otherwise the old
    whole-box most-frequent-colour rule applies.  The resulting mask is identical to the one a solid
    background produces for the same glyph, so templates enrolled in one box read in the other.
    """
    height = inner.shape[0]
    if height >= 4:
        even_bg, even_share = _most_frequent_colour(inner[0::2])
        odd_bg, odd_share = _most_frequent_colour(inner[1::2])
        if not np.array_equal(even_bg, odd_bg) and even_share >= 0.6 and odd_share >= 0.6:
            fg = np.empty(inner.shape[:2], dtype=bool)
            fg[0::2] = (inner[0::2] != even_bg).any(axis=2)
            fg[1::2] = (inner[1::2] != odd_bg).any(axis=2)
            return fg
    bg, _ = _most_frequent_colour(inner)
    return (inner != bg).any(axis=2)


def _normalised(inner: Image, fg: np.ndarray) -> Image:
    """A copy of ``inner`` with every background pixel repainted to :data:`_NORMALISED_BG`."""
    out = np.array(inner, copy=True)
    out[~fg] = _NORMALISED_BG
    return out


def _segments(box: Image) -> list[Image]:
    inner = _interior(box)
    fg = _foreground(inner)
    normalised = _normalised(inner, fg)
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
        out.append(normalised[rows[0]:rows[-1] + 1, x0:x].copy())
    return out


def _column_extent(fg: np.ndarray, col: int) -> int:
    """Rows spanned by the ink in one column (a caret bar spans more than the digit band)."""
    rows = np.flatnonzero(fg[:, col])
    return 0 if rows.size == 0 else int(rows[-1] - rows[0] + 1)


def _tall_edge_run(fg: np.ndarray, side: Literal["left", "right"], band: int) -> int:
    """Width of the contiguous over-tall run at one edge (0 when the edge column is not tall)."""
    width = fg.shape[1]
    run = 0
    if side == "left":
        i = 0
        while i < width and _column_extent(fg, i) > band:
            run += 1
            i += 1
    else:
        i = width - 1
        while i >= 0 and _column_extent(fg, i) > band:
            run += 1
            i -= 1
    return run


def _height_band(segment: Image, store: TemplateStore, font: Font) -> int:
    """Tallest a digit of this font may plausibly be, from the store's own glyph heights.

    ``max(height) + 2`` gives a little headroom below the caret.  Oversized templates (a polluted
    glyph taller than :data:`MAX_GLYPH_HEIGHT`) are ignored: otherwise a previously stored caret
    blob would raise the band and defeat the trim it is meant to enable.  With no usable template
    the segment's own height is used, capped at :data:`_TRIM_CAP` so clean digits stay untouched.
    """
    heights = [glyph.shape[0] for glyph in store.glyphs(font).values()
               if glyph.shape[0] <= MAX_GLYPH_HEIGHT]
    if heights:
        return max(heights) + 2
    return min(int(segment.shape[0]), _TRIM_CAP)


def trim_caret(segment: Image, store: TemplateStore, font: Font) -> Image:
    """Drop an over-tall caret bar glued to one edge of ``segment``, then re-crop it.

    Only a 1-2 px wide over-tall edge run is a caret, so a clean digit (whose body is as tall as
    itself) and a wide merged pair are left alone.  At most :data:`_TRIM_MAX_SIDE` px are removed
    per side, one side per pass, and never down to a width of :data:`_TRIM_MIN_WIDTH` or less, so
    a genuine ``1`` (its whole body a tall bar, only ~4 px wide) survives.  A clean crop is
    returned unchanged.
    """
    band = _height_band(segment, store, font)
    out = segment
    removed = {"left": 0, "right": 0}
    while out.shape[0] > band and out.shape[1] > _TRIM_MIN_WIDTH:
        fg = _foreground(out)
        width = out.shape[1]
        candidates: dict[str, tuple[int, int]] = {}
        for side in ("left", "right"):
            run = _tall_edge_run(fg, side, band)
            # Only a 1-2 px run is a caret bar; a wider tall run is the digit's own body or a
            # merged pair, which the size guard must still reject rather than trim.
            if not 1 <= run <= _TRIM_MAX_RUN:
                continue
            run = min(run, _TRIM_MAX_SIDE - removed[side])
            if run <= 0 or width - run <= _TRIM_MIN_WIDTH:
                continue
            edge = 0 if side == "left" else width - 1
            candidates[side] = (run, _column_extent(fg, edge))
        if not candidates:
            break
        # Prefer the taller edge column; ties keep the left side (dict insertion order).
        side = max(candidates, key=lambda s: candidates[s][1])
        run = candidates[side][0]
        new = out[:, run:] if side == "left" else out[:, :width - run]
        new_fg = _foreground(new)
        rows = np.flatnonzero(new_fg.any(axis=1))
        cols = np.flatnonzero(new_fg.any(axis=0))
        if rows.size == 0 or cols.size == 0:
            break
        out = new[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1].copy()
        removed[side] += run
    return out


def trim_carets(segments: list[Image], store: TemplateStore, font: Font) -> list[Image]:
    """Apply :func:`trim_caret` to every segment (enrolment and reading share this step)."""
    return [trim_caret(segment, store, font) for segment in segments]


def _is_caret_only(segment: Image) -> bool:
    """True for a free-standing caret bar: at most :data:`_CARET_MAX_WIDTH` px wide and tall.

    A digit is never that narrow (the genuine ``1`` is >= 4 px wide), so dropping such segments
    cannot turn a digit into blank.  A caret between digits is simply skipped, keeping the text.
    """
    height, width = segment.shape[:2]
    return width <= _CARET_MAX_WIDTH and height >= _CARET_MIN_HEIGHT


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
    normalised = _normalised(inner, fg)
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
        part = _crop_part(normalised, fg, span_start + start, span_start + end)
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


_MAX_SPLIT_DEPTH = 6


def _glyph_mask(glyph: Image) -> np.ndarray:
    """Boolean foreground mask of a glyph crop: every pixel except the box background colour.

    The background is chosen by the same most-frequent-colour rule used for the whole box
    (:func:`_foreground`), so the mask is independent of the *exact* background colour: the own
    silver box and the other side's silver box draw different backgrounds, but the boolean shape
    of a digit is the same in both.  Segments produced by :func:`_segments` / :func:`_valley_segments`
    already have their background repainted to :data:`_NORMALISED_BG`; a crop taken straight from the
    box still works through the row-parity rule in :func:`_foreground`.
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
    """Parse one connected ink span, splitting flush or at valleys, or None when absent/ambiguous.

    A span is accepted only when it is one known glyph, when a unique zero-drop flush split
    (adjacent glyphs with zero blank column between them, e.g. live "02" in 60200/70200) peels one
    exact glyph on the left and parses the rest unambiguously, or when a unique valley split
    (dropping one bridging column) yields two valid halves.  Two or more valid split positions are
    ambiguous and therefore unreadable; the parser never guesses.  ``depth`` limits nested splits.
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

    # 1) Clean zero-drop splits: peel one exact known glyph on the left without discarding any
    #    column (handles flush touching pairs like "02" where col 7 is the first column of '2').
    clean: list[str] = []
    for cut in range(MIN_GLYPH_WIDTH, min(width, MAX_GLYPH_WIDTH + 1)):
        left = _crop_part(seg, fg, 0, cut)
        if left is None:
            continue
        left_text = _match_glyph(left, known)
        if left_text is None:
            continue
        right = _crop_part(seg, fg, cut, width)
        if right is None:
            continue
        right_text = _parse_span(right, known, depth - 1, cache)
        if right_text is None:
            continue
        clean.append(left_text + right_text)
    if clean:
        result = clean[0] if len(clean) == 1 else None
        cache[key] = result
        return result

    # 2) Valley splits: two glyphs bridged by a 1-px separator column belonging to neither side.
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
    """Read the number in ``box``; a caret-only box (focused but empty) reads ``blank``."""
    segs = [seg for seg in trim_carets(_segments(box), store, font) if not _is_caret_only(seg)]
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
    segs = trim_carets(segments_for_enrollment(box, text, confirm), store, font)
    if len(segs) != len(text):
        raise ValueError(f"sample has {len(segs)} glyphs but text {text!r} has {len(text)}")
    for ch, seg in zip(text, segs):
        store.add_glyph(font, ch, seg)
