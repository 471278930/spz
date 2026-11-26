"""Read the other side's item icons and summon rows by exact pixel comparison against enrolled templates."""
from __future__ import annotations

import numpy as np

from .assets import load_assets
from .layout import slot_rect, summon_row_rect
from .model import Image, ItemSlot, SummonSlot
from .templates import TemplateStore, mask_icon


def _classify(img: Image, empty: Image, match) -> tuple[str, str | None, str]:
    if img.shape == empty.shape and np.array_equal(img, empty):
        return "empty", None, ""
    names = match(img)
    if len(names) == 1:
        return "known", names[0], ""
    if not names:
        return "unknown", None, "no enrolled template matches these pixels"
    return "unknown", None, "ambiguous: pixels equal several templates: " + ", ".join(sorted(names))


def read_item_icons(frame: Image, store: TemplateStore) -> tuple[ItemSlot, ...]:
    # Blank both dynamic-overlay corners before anything is compared, including the empty-slot
    # comparison: an empty slot has no badge/lock, so hiding those corners changes neither side.
    empty = mask_icon(load_assets().empty_slot)
    out = []
    for i in range(3):
        crop = mask_icon(slot_rect("other", i).crop(frame))
        state, name, note = _classify(crop, empty, store.match_icon)
        out.append(ItemSlot(index=i, state=state, name=name, note=note))
    return tuple(out)


def read_summon_rows(frame: Image, store: TemplateStore) -> tuple[SummonSlot, ...]:
    empty = load_assets().empty_summon_row
    out = []
    for i in range(3):
        state, name, note = _classify(summon_row_rect("other", i).crop(frame), empty, store.match_summon)
        out.append(SummonSlot(index=i, state=state, name=name, note=note))
    return tuple(out)
