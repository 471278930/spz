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


def _blank_box(fixture_frame, font: str):
    if font == "qty":
        return crop_qty(fixture_frame(1), "other", 0)
    return crop_silver(fixture_frame(1), "own")


def _touching_box(base, glyphs, *, x: int = 7, y: int = 4):
    """Paste real glyphs left to right with a single foreground pixel joining each pair."""
    box = base.copy()
    for i, glyph in enumerate(glyphs):
        if i:
            # One dark pixel in the one-column gap: no column between the glyphs is all background.
            box[y + glyph.shape[0] // 2, x] = (1, 1, 1)
            x += 1
        box[y:y + glyph.shape[0], x:x + glyph.shape[1]] = glyph
        x += glyph.shape[1]
    return box


def test_enroll_sample_splits_two_touching_glyphs(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    zero = segment_glyphs(crop_silver(fixture_frame(2), "other"))[0]
    box = _touching_box(_blank_box(fixture_frame, "qty"), [one, zero])

    enroll_sample(store, "qty", "10", box)

    glyphs = store.glyphs("qty")
    assert set(glyphs) == {"1", "0"}
    assert np.array_equal(glyphs["1"], one)
    assert np.array_equal(glyphs["0"], zero)


def test_read_number_splits_two_touching_glyphs(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(store, "silver", "100", crop_silver(fixture_frame(4), "own"))
    glyphs = store.glyphs("silver")
    box = _touching_box(_blank_box(fixture_frame, "silver"), [glyphs["1"], glyphs["0"]])

    assert read_number(box, "silver", store) == NumberRead("number", 10)


def test_read_number_rejects_a_segment_with_two_valid_splits(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(store, "silver", "100", crop_silver(fixture_frame(4), "own"))
    glyphs = store.glyphs("silver")
    # "010" touching has a valid cut at either join; choosing one would be a guess.
    box = _touching_box(_blank_box(fixture_frame, "silver"),
                        [glyphs["0"], glyphs["1"], glyphs["0"]])

    assert read_number(box, "silver", store) == NumberRead("unreadable", None)


def test_read_number_rejects_a_touching_span_needing_more_than_three_levels(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(store, "silver", "100", crop_silver(fixture_frame(4), "own"))
    glyphs = store.glyphs("silver")
    box = _touching_box(_blank_box(fixture_frame, "silver"),
                        [glyphs["1"], glyphs["0"]] * 4 + [glyphs["1"]])

    assert read_number(box, "silver", store) == NumberRead("unreadable", None)
