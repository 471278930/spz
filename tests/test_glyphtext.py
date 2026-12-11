"""Per-character tooltip text: one glyph enrolled once is found in every tooltip, on any slot."""
from pathlib import Path

import numpy as np
import pytest

from mhxy_trade.glyphtext import GlyphTextReader, cells_of, enroll_line, read_line
from mhxy_trade.imaging import load_png
from mhxy_trade.templates import TemplateStore
from mhxy_trade.textread import variant_from_readings
from mhxy_trade.tooltip import find_tooltip

SLOT1 = Path(__file__).parent / "data" / "tooltip-demon-book-slot1.png"
LINE = "所带技能：神佑复生"


def tooltip(fixture_frame, n, slot):
    frame = fixture_frame(n)
    return find_tooltip(frame, slot).crop(frame).copy()


def test_the_row_is_cut_into_fixed_width_cells(fixture_frame):
    cells = cells_of(tooltip(fixture_frame, 7, 0))
    assert len(cells) == len(LINE) and all(c.shape == (15, 14) for c in cells)


def test_a_tooltip_without_text_has_no_cells():
    assert cells_of(np.zeros((170, 314, 3), np.uint8)) == []


def test_enrolling_a_line_stores_each_distinct_character_once(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    added = enroll_line(tooltip(fixture_frame, 7, 0), store, LINE)
    assert added == len(set(LINE)) and set(store.glyphs("text")) == set(LINE)


def test_a_line_enrolled_on_one_slot_is_read_on_another(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_line(tooltip(fixture_frame, 7, 0), store, LINE)
    assert read_line(tooltip(fixture_frame, 7, 0), store) == LINE
    assert read_line(load_png(SLOT1), store) == LINE                   # another slot, another background


def test_an_unknown_character_reads_as_a_question_mark(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_line(tooltip(fixture_frame, 7, 0), store, LINE)
    store._glyphs["text"].files.pop("佑")
    store._glyphs["text"].images.pop("佑")
    assert read_line(tooltip(fixture_frame, 7, 0), store) == "所带技能：神?复生"


def test_enrolling_refuses_a_wrong_length_and_writes_nothing(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    with pytest.raises(ValueError, match="字数"):
        enroll_line(tooltip(fixture_frame, 7, 0), store, "所带技能：神佑")
    assert store.glyphs("text") == {}


def test_enrolling_refuses_a_known_character_that_looks_different(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_line(tooltip(fixture_frame, 7, 0), store, LINE)
    with pytest.raises(ValueError, match="不一致"):
        enroll_line(tooltip(fixture_frame, 7, 0), store, "所带技能：神佑复神")   # 生 typed as 神
    assert set(store.glyphs("text")) == set(LINE)


def test_the_glyph_reader_names_a_variant_from_a_single_reading(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_line(tooltip(fixture_frame, 7, 0), store, LINE)
    reader = GlyphTextReader(store)
    readings = reader.read(load_png(SLOT1))
    assert readings == [LINE]
    assert variant_from_readings(["否定信仰", "神佑复生"], readings, min_votes=1) == "神佑复生"
    assert variant_from_readings(["否定信仰", "神佑复生"], readings) is None     # OCR's two-vote rule unchanged


def test_punctuation_colon_and_comma_remain_distinguishable(tmp_path, fixture_frame):
    """Live 2026-12-06: 如意丹 has both '：' (~11 ink px) and '，' (~16 ink px), only 17 px apart.
    With _MARGIN=20 both read as '?' even on a 0-px exact match.
    """
    from mhxy_trade.glyphtext import _as_image, _lookup

    store = TemplateStore(tmp_path)
    enroll_line(tooltip(fixture_frame, 7, 0), store, LINE)
    # Synthesize a '，' glyph 17 px away from the enrolled '：' (exact live distance on 如意丹).
    colon = store.glyphs("text")["："][:, :, 0] > 0
    comma = np.zeros_like(colon)
    comma[10:14, 1:6] = True
    # Adjust exact XOR distance to 17 px to match the live 如意丹 measurement.
    diff = int(np.count_nonzero(colon != comma))
    if diff > 17:
        ys, xs = np.nonzero(comma & ~colon)
        for y, x in zip(ys[:diff - 17], xs[:diff - 17]):
            comma[y, x] = False
    assert int(np.count_nonzero(colon != comma)) == 17
    store.add_glyph("text", "，", _as_image(comma))
    glyphs = store.glyphs("text")
    assert _lookup(colon, glyphs) == "："
    assert _lookup(comma, glyphs) == "，"
