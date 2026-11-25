import numpy as np
import pytest

from mhxy_trade.digits import NumberRead, enroll_sample, read_number, segment_glyphs
from mhxy_trade.templates import TemplateStore
from tests.helpers import crop_qty, crop_silver


def test_qty_blank_vs_number(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path); f = fixture_frame(2)
    enroll_sample(store, "qty", "1", crop_qty(f, "other", 0))
    assert read_number(crop_qty(f, "other", 0), "qty", store) == NumberRead("number", 1)
    assert read_number(crop_qty(f, "other", 1), "qty", store) == NumberRead("blank", None)


def test_qty_unreadable_when_glyph_unknown(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    assert read_number(crop_qty(fixture_frame(2), "other", 0), "qty", store).kind == "unreadable"


def test_silver_100_roundtrip(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(store, "silver", "100", crop_silver(fixture_frame(4), "own"))
    assert read_number(crop_silver(fixture_frame(4), "own"), "silver", store) == NumberRead("number", 100)
    assert read_number(crop_silver(fixture_frame(1), "own"), "silver", store).kind == "blank"
    # the blinking caret is an unknown glyph: unreadable, never a number
    assert read_number(crop_silver(fixture_frame(3), "own"), "silver", store).kind == "unreadable"
    assert read_number(crop_silver(fixture_frame(9), "own"), "silver", store).kind == "unreadable"


def test_enroll_sample_length_mismatch(tmp_path, fixture_frame):
    with pytest.raises(ValueError):
        enroll_sample(TemplateStore(tmp_path), "silver", "10", crop_silver(fixture_frame(4), "own"))


def test_glyphs_persist_and_ambiguous_rejected(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(store, "silver", "100", crop_silver(fixture_frame(4), "own"))
    again = TemplateStore(tmp_path)
    assert set(again.glyphs("silver")) == {"1", "0"}
    assert again.glyphs("qty") == {}
    with pytest.raises(ValueError):
        again.add_glyph("silver", "7", again.glyphs("silver")["1"])
    again.add_glyph("silver", "1", again.glyphs("silver")["1"])  # same char overwrites


def test_segment_glyphs_blank_box():
    assert segment_glyphs(np.zeros((10, 20, 3), np.uint8)) == []
