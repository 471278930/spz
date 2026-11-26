import itertools

import numpy as np
import pytest

from mhxy_trade.digits import NumberRead, enroll_sample, read_number, segment_glyphs
from mhxy_trade.templates import TemplateStore
from tests.helpers import crop_qty, crop_silver, paste_glyphs


def test_qty_blank_vs_number(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path); f = fixture_frame(2)
    enroll_sample(crop_qty(f, "other", 0), store, "qty", "1")
    assert read_number(crop_qty(f, "other", 0), "qty", store) == NumberRead("number", 1)
    assert read_number(crop_qty(f, "other", 1), "qty", store) == NumberRead("blank", None)


def test_qty_unreadable_when_glyph_unknown(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    assert read_number(crop_qty(fixture_frame(2), "other", 0), "qty", store).kind == "unreadable"


def test_silver_100_roundtrip(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    assert read_number(crop_silver(fixture_frame(4), "own"), "silver", store) == NumberRead("number", 100)
    assert read_number(crop_silver(fixture_frame(1), "own"), "silver", store).kind == "blank"
    # the blinking caret is an unknown glyph: unreadable, never a number
    assert read_number(crop_silver(fixture_frame(3), "own"), "silver", store).kind == "unreadable"
    assert read_number(crop_silver(fixture_frame(9), "own"), "silver", store).kind == "unreadable"


def test_enroll_sample_length_mismatch(tmp_path, fixture_frame):
    with pytest.raises(ValueError):
        enroll_sample(crop_silver(fixture_frame(4), "own"), TemplateStore(tmp_path),
                      "silver", "10")


def test_glyphs_persist_and_ambiguous_rejected(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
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


def _touching_box(base, glyphs):
    return paste_glyphs(base, glyphs, gap=1, join=True)


def test_enroll_sample_splits_two_touching_glyphs_after_confirmation(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    zero = segment_glyphs(crop_silver(fixture_frame(2), "other"))[0]
    box = _touching_box(_blank_box(fixture_frame, "qty"), [one, zero])
    prompts = []

    enroll_sample(box, store, "qty", "10", confirm=lambda prompt: prompts.append(prompt) or True)

    assert len(prompts) == 1
    assert "检测到 1 段" in prompts[0] and "「10」" in prompts[0] and "切分列" in prompts[0]
    glyphs = store.glyphs("qty")
    assert set(glyphs) == {"1", "0"}
    assert np.array_equal(glyphs["1"], one)
    assert np.array_equal(glyphs["0"], zero)


def test_enroll_sample_refuses_a_short_box_without_confirmation(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    # The box shows one glyph but the operator says "10": valley splitting would manufacture a
    # second part, so it must not write anything without an explicit confirmation.
    box = paste_glyphs(_blank_box(fixture_frame, "qty"), [one])
    with pytest.raises(ValueError) as exc:
        enroll_sample(box, store, "qty", "10")
    assert "无法自动确认" in str(exc.value)
    assert store.glyphs("qty") == {}


def test_enroll_sample_refuses_a_rejected_short_box_split(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    box = paste_glyphs(_blank_box(fixture_frame, "qty"), [one])
    with pytest.raises(ValueError) as exc:
        enroll_sample(box, store, "qty", "10", confirm=lambda _prompt: False)
    assert "未确认" in str(exc.value)
    assert store.glyphs("qty") == {}


def test_enroll_sample_confirmed_short_box_is_the_human_verified_path(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    box = paste_glyphs(_blank_box(fixture_frame, "qty"), [one])
    enroll_sample(box, store, "qty", "10", confirm=lambda _prompt: True)
    assert set(store.glyphs("qty")) == {"1", "0"}


def test_enroll_sample_clean_10_does_not_prompt(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    zero = segment_glyphs(crop_silver(fixture_frame(2), "other"))[0]
    box = paste_glyphs(_blank_box(fixture_frame, "qty"), [one, zero], gap=2, join=False)
    prompts = []
    enroll_sample(box, store, "qty", "10", confirm=lambda prompt: prompts.append(prompt) or True)
    assert prompts == []
    assert set(store.glyphs("qty")) == {"1", "0"}


def test_enroll_sample_clean_100_does_not_prompt(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    prompts = []
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100",
                  confirm=lambda prompt: prompts.append(prompt) or True)
    assert prompts == []
    assert set(store.glyphs("silver")) == {"1", "0"}


def test_read_number_splits_two_touching_glyphs(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    glyphs = store.glyphs("silver")
    box = _touching_box(_blank_box(fixture_frame, "silver"), [glyphs["1"], glyphs["0"]])

    assert read_number(box, "silver", store) == NumberRead("number", 10)


def test_read_number_rejects_a_segment_with_two_valid_splits(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    glyphs = store.glyphs("silver")
    # "010" touching has a valid cut at either join; choosing one would be a guess.
    box = _touching_box(_blank_box(fixture_frame, "silver"),
                        [glyphs["0"], glyphs["1"], glyphs["0"]])

    assert read_number(box, "silver", store) == NumberRead("unreadable", None)


def test_read_number_rejects_a_touching_span_needing_more_than_three_levels(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    glyphs = store.glyphs("silver")
    box = _touching_box(_blank_box(fixture_frame, "silver"),
                        [glyphs["1"], glyphs["0"]] * 4 + [glyphs["1"]])

    assert read_number(box, "silver", store) == NumberRead("unreadable", None)


def test_every_touching_01_sequence_is_unreadable_or_numerically_correct(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    glyphs = store.glyphs("silver")
    base = _blank_box(fixture_frame, "silver")
    checked = 0
    for length in range(1, 6):
        for sequence in itertools.product("01", repeat=length):
            text = "".join(sequence)
            box = _touching_box(base, [glyphs[ch] for ch in text])
            read = read_number(box, "silver", store)
            assert read.kind in ("unreadable", "number")
            if read.kind == "number":
                assert read.value == int(text)
            checked += 1
    assert checked == 62
