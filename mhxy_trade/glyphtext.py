"""Read a tooltip's last text line character by character against an enrolled glyph library.

The game's font is fixed-pitch: every character, punctuation included, takes a 14 px cell, and the
text always starts at the left edge of the text column.  So the last line is cut into 14 px cells --
not by gaps in the ink, because a CJK character has gaps of its own -- and each cell is compared with
the library's glyphs.  A character is enrolled once and is then known in every tooltip, on any slot:
the same text on different backgrounds differed by 0 pixels in the reference screenshots, different
characters by at least 55.  A cell that matches no glyph closely, or two about equally, reads "?"; a
"?" never matches a variant name, so an unreadable character refuses the trade.
"""
from __future__ import annotations

import numpy as np

from .model import Image
from .templates import TemplateStore
from .textread import normalize

FONT = "text"                    # the library's font name (templates.TemplateStore.glyphs)
PITCH = 14                       # width of one character cell
ROW_HEIGHT = 15                  # rows of the last text line, ending at the lowest ink pixel
_TEXT_X = 120                    # matches tooltip.TEXT_COLUMN_X (left of this is the icon column)
# Same-character live variance is 0..1 px for CJK glyphs (and up to ~5 px for small punctuation
# like '：' when semi-transparent background shifts by 1 px).  Keeping non-punctuation strict at 3 px
# prevents unenrolled look-alike characters (e.g. 大/太, 土/士, 力/刀) from matching an enrolled glyph.
_MAX_DIST = 3
_PUNCT_MAX_DIST = 6
_PUNCT_CHARS = frozenset({"：", "，", "、", "。"})
# Live 2026-12-06 (如意丹): '：' (~11 ink px) and '，' (~16 ink px) differ by 17 px, while the same
# character across frames differs by 0..1 px and distinct CJK glyphs by >= 38 px.
_MARGIN = 10                     # ... and the runner-up must be this much worse


def _ink(tooltip: Image) -> np.ndarray:
    r, g, b = (tooltip[:, :, i].astype(int) for i in range(3))
    white = (r >= 200) & (g >= 200) & (b >= 200)
    yellow = (r >= 200) & (g >= 200) & (b <= 120)
    mask = np.zeros(white.shape, bool)
    text = white | yellow
    mask[1:-1, _TEXT_X:-1] = text[1:-1, _TEXT_X:-1]       # not the frame, not the icon column
    return mask


def cells_of(tooltip: Image) -> list[np.ndarray]:
    """The last text line as ``ROW_HEIGHT`` x ``PITCH`` boolean cells, left to right ([] without text)."""
    mask = _ink(tooltip)
    rows = np.flatnonzero(mask.any(axis=1))
    if rows.size == 0:
        return []
    bottom = int(rows[-1]) + 1
    band = mask[max(0, bottom - ROW_HEIGHT):bottom]
    if band.shape[0] < ROW_HEIGHT:
        band = np.vstack([np.zeros((ROW_HEIGHT - band.shape[0], band.shape[1]), bool), band])
    band_cols = np.flatnonzero(band.any(axis=0))
    if band_cols.size == 0:
        return []
    origin = int(band_cols[0])
    width = int(band_cols[-1]) + 1 - origin
    count = max(1, round(width / PITCH))
    padded = np.zeros((ROW_HEIGHT, origin + count * PITCH), bool)
    padded[:, :band.shape[1]] = band[:, :padded.shape[1]]
    return [padded[:, origin + i * PITCH: origin + (i + 1) * PITCH] for i in range(count)]


def _as_image(cell: np.ndarray) -> Image:
    return np.repeat((cell.astype(np.uint8) * 255)[:, :, None], 3, axis=2)


def _distance(cell: np.ndarray, glyph: Image) -> int:
    return int(np.count_nonzero(cell != (glyph[:, :, 0] > 0)))


def _max_dist_for(ch: str) -> int:
    return _PUNCT_MAX_DIST if ch in _PUNCT_CHARS else _MAX_DIST


def _lookup(cell: np.ndarray, glyphs: dict[str, Image]) -> str | None:
    """The one library character within its max distance of ``cell`` and clearly closer than the rest."""
    scored = sorted((_distance(cell, g), ch) for ch, g in glyphs.items())
    if not scored or scored[0][0] > _max_dist_for(scored[0][1]):
        return None
    if len(scored) > 1 and scored[1][0] < scored[0][0] + _MARGIN:
        return None
    return scored[0][1]


def read_line(tooltip: Image, store: TemplateStore) -> str:
    glyphs = store.glyphs(FONT)
    return "".join(_lookup(cell, glyphs) or "?" for cell in cells_of(tooltip))


def enroll_line(tooltip: Image, store: TemplateStore, text: str) -> int:
    """Store the glyph of every character of ``text`` (the tooltip's last line as typed); returns the new ones.

    The number of cells must equal the number of characters (spaces ignored).  A character that is
    already enrolled must look like its cell; nothing is written when anything is wrong.
    """
    chars = normalize(text)
    cells = cells_of(tooltip)
    if len(cells) != len(chars):
        raise ValueError(f"字数不一致：提示框最后一行切出 {len(cells)} 个字，输入的文字“{chars}”是 {len(chars)} 个字")
    known = store.glyphs(FONT)
    wanted: dict[str, np.ndarray] = {}
    for ch, cell in zip(chars, cells):
        if not cell.any():
            raise ValueError(f"第 {len(wanted) + 1} 个字是空的，不能录入“{ch}”")
        if ch in known and _distance(cell, known[ch]) > _max_dist_for(ch):
            raise ValueError(f"已录入的字“{ch}”与这次提示框里对应位置的字形不一致，可能输入的文字有误；没有录入任何字")
        if ch in wanted and _distance(cell, _as_image(wanted[ch])) > _max_dist_for(ch):
            raise ValueError(f"文字里的“{ch}”出现了多次，但对应的字形不一致；没有录入任何字")
        wanted.setdefault(ch, cell)
    for ch, cell in wanted.items():
        other = _lookup(cell, {c: g for c, g in known.items() if c != ch})
        if other is not None:
            raise ValueError(f"字“{ch}”的字形与已录入的“{other}”几乎相同，无法区分；没有录入任何字")
    added = 0
    for ch, cell in wanted.items():
        if ch not in known:
            store.add_glyph(FONT, ch, _as_image(cell))
            added += 1
    return added


class GlyphTextReader:
    """Same shape as ``textread.RapidTextReader``: ``read(tooltip)`` returns the readings (one is deterministic)."""

    def __init__(self, store: TemplateStore) -> None:
        self.store = store

    def read(self, tooltip: Image) -> list[str]:
        line = read_line(tooltip, self.store)
        return [line] if line else []
