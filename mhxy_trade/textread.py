"""Name a hover item's variant from the text of its tooltip, so the operator only maintains the price table.

The price table's 变体 column holds the text the tooltip shows after its label: ``否定信仰`` for
"所带技能：否定信仰"; segments joined with ``·`` must all appear in order, ``火·魔力`` for
"五行：火，属性：魔力".  The tooltip's last text row is read by OCR at several scales; a variant is
accepted only when at least two readings each match exactly one listed variant, at word boundaries,
and no reading matches a different one (a garbled reading that matches nothing is ignored).  A dropped
or wrong character, two different answers, or a single matching reading is "unknown", and an unknown variant refuses the whole trade: a misread must never price another variant.
"""
from __future__ import annotations

import re
from typing import Callable, Sequence

import cv2
import numpy as np

from .model import Image, Rect
from .tooltip import text_mask

ROW_HEIGHT = 15                  # the tooltip's last text row, in pixels
SCALES = (3, 4, 5)
_PAD = 20
_TABLE = str.maketrans({":": "：", ",": "，", ";": "；"})
_NON_DECIMAL_DOT = re.compile(r"。|(?<!\d)\.|(?<=\d)\.(?!\d)")
_START = {"：", "，", "、", "。"}
_END = {"，", "。"}
_MAX_READING_CHARS = 40


def normalize(text: str) -> str:
    # Unify non-decimal '.'/'。' with '，' because OCR often reads a tiny 5-px tooltip comma as a
    # period (real-machine 2026-12-09: "种类 爪刺.等级 90" vs "种类 爪刺，等级 90").
    collapsed = "".join(text.split()).translate(_TABLE)
    return _NON_DECIMAL_DOT.sub("，", collapsed)


def _matches(variant: str, reading: str) -> bool:
    """Every ``·``-separated segment of ``variant`` appears in ``reading``, in order, as whole words."""
    pos = 0
    for segment in (normalize(s) for s in variant.split("·")):
        if not segment:
            return False
        found = False
        start = pos
        while (i := reading.find(segment, start)) != -1:
            end = i + len(segment)
            if (i == 0 or reading[i - 1] in _START) and (end == len(reading) or reading[end] in _END):
                pos, found = end, True
                break
            start = i + 1
        if not found:
            return False
    return True


def _format_readings(readings: Sequence[str]) -> str:
    cleaned = []
    for raw in readings:
        text = raw.strip()
        if not text:
            cleaned.append("<空>")
        elif len(text) > _MAX_READING_CHARS:
            cleaned.append(text[:_MAX_READING_CHARS] + "…")
        else:
            cleaned.append(text)
    if not cleaned:
        return ""
    if len(set(cleaned)) == 1:
        return f"「{cleaned[0]}」"
    return "「" + " / ".join(cleaned) + "」"


def explain_readings(variants: Sequence[str], readings: Sequence[str],
                     min_votes: int = 2) -> tuple[str | None, str]:
    """Match ``readings`` against ``variants`` and return ``(variant, "")`` or ``(None, reason)``.

    The failure reason is concise Chinese naming both why matching failed and the raw text(s) that
    were read, so logs reveal which items repeatedly fail OCR and what OCR actually saw.
    """
    shown = _format_readings(readings)
    if not variants:
        return None, (f"价格表无已启用变体，读出{shown}" if shown else "价格表无已启用变体")
    if not readings:
        return None, "未读到文字"
    votes: dict[str, int] = {}
    for reading in readings:
        text = normalize(reading)
        hits = [v for v in variants if _matches(v, text)]
        if len(hits) > 1:
            return None, f"歧义({'/'.join(hits)})，读出{shown}"
        if hits:
            votes[hits[0]] = votes.get(hits[0], 0) + 1     # a reading matching none is just garbled
    if not votes:
        return None, f"未命中变体，读出{shown}"
    if len(votes) > 1:
        summary = "、".join(f"{v}×{c}" for v, c in votes.items())
        return None, f"分歧({summary})，读出{shown}"
    variant, count = next(iter(votes.items()))
    if count < min_votes:
        return None, f"票数不足({variant} {count}/{min_votes}票)，读出{shown}"
    return variant, ""


def variant_from_readings(variants: Sequence[str], readings: Sequence[str], min_votes: int = 2) -> str | None:
    """The one listed variant the readings agree on (at least ``min_votes`` of them), or None (fail closed).

    OCR readings are noisy, so two must agree; the glyph reader is deterministic and passes ``min_votes=1``.
    """
    return explain_readings(variants, readings, min_votes)[0]


def tooltip_row_image(tooltip: Image) -> Image:
    """Dark text on white: the last ``ROW_HEIGHT`` pixel rows of the tooltip's text, cropped to the ink."""
    mask = text_mask(tooltip, Rect(0, 0, tooltip.shape[1], tooltip.shape[0]))
    rows = np.flatnonzero(mask.any(axis=1))
    if rows.size == 0:
        return np.zeros((0, 0), np.uint8)
    y1 = int(rows[-1]) + 1
    band = mask[max(0, y1 - ROW_HEIGHT):y1]
    cols = np.flatnonzero(band.any(axis=0))
    return np.where(band[:, cols[0]:cols[-1] + 1], 0, 255).astype(np.uint8)


def _rapid_engine() -> Callable[[Image], str]:
    from rapidocr_onnxruntime import RapidOCR      # imported late: only a live run needs it
    # tooltip_row_image() already crops a single upright text line; skipping text detection and
    # 180-degree angle classification avoids dropping spaced tokens (e.g. "种类 爪刺，等级 90")
    # and flipping "90" upside down into "06".
    ocr = RapidOCR(use_text_det=False, use_angle_cls=False)

    def engine(image: Image) -> str:
        result, _ = ocr(image)
        if not result:
            return ""
        if isinstance(result[0][0], str):
            return "".join(t[0] for t in result)
        return "".join(t[1] for t in sorted(result, key=lambda t: min(p[0] for p in t[0])))

    return engine


class RapidTextReader:
    """Reads a tooltip's last text row once per scale; ``engine`` takes a prepared image, returns its text."""

    def __init__(self, engine: Callable[[Image], str] | None = None,
                 scales: Sequence[int] = SCALES) -> None:
        self._engine = engine
        self.scales = tuple(scales)

    def read(self, tooltip: Image) -> list[str]:
        row = tooltip_row_image(tooltip)
        if row.size == 0:
            return []
        if self._engine is None:
            self._engine = _rapid_engine()
        out = []
        for scale in self.scales:
            big = cv2.resize(row, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            big = cv2.copyMakeBorder(big, _PAD, _PAD, _PAD, _PAD, cv2.BORDER_CONSTANT, value=255)
            out.append(self._engine(big))
        return out
