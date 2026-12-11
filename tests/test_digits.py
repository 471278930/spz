import itertools

import numpy as np
import pytest
from PIL import Image as PILImage
from PIL import ImageDraw, ImageFont

from mhxy_trade.digits import (NumberRead, enroll_sample, oversized_glyph_index, read_number,
                               segment_glyphs, trim_caret)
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
    # The typed box shows a caret glued to the last 0: trimming the caret lets the typed amount be
    # read back, instead of merging the caret into an unknown glyph.
    assert read_number(crop_silver(fixture_frame(3), "own"), "silver", store) == NumberRead("number", 100)
    # The focused box is empty: its only ink is the caret bar, so it must read blank, not
    # unreadable (the runner's own-side clean check aborts on unreadable).
    assert read_number(crop_silver(fixture_frame(9), "own"), "silver", store) == NumberRead("blank", None)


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


def test_read_number_splits_flush_adjacent_glyphs_without_dropping_a_column(tmp_path, fixture_frame):
    """Live 2026-12-06 (60200 / 70200): '0' and '2' sit flush with 0 blank columns between them;
    dropping a valley column shaved off the first column of '2' and made both sums unreadable.
    """
    store = TemplateStore(tmp_path)
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    glyphs = store.glyphs("silver")
    box = _blank_box(fixture_frame, "silver")
    # Place "1" and "0" completely flush (0 gap, no bridging column) inside the trimmed interior.
    g1, g0 = glyphs["1"], glyphs["0"]
    y0, x0 = 5, 10
    box[y0:y0 + g1.shape[0], x0:x0 + g1.shape[1]] = g1
    box[y0:y0 + g0.shape[0], x0 + g1.shape[1]:x0 + g1.shape[1] + g0.shape[1]] = g0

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


def _recolour(box, old: tuple[int, int, int], new: tuple[int, int, int]):
    out = box.copy()
    out[(out == np.array(old, dtype=np.uint8)).all(axis=2)] = new
    return out


def _single_zero_box(fixture_frame):
    zero = segment_glyphs(crop_silver(fixture_frame(4), "own"))[2]
    return paste_glyphs(crop_silver(fixture_frame(1), "own"), [zero])


def test_glyph_reads_across_box_background_colours(tmp_path, fixture_frame):
    # Enrollment used the focused own box (background ~204,200,224); the other side's unfocused
    # box draws ~184,180,224.  Matching must be by foreground shape, not raw RGB.
    store = TemplateStore(tmp_path)
    box = _single_zero_box(fixture_frame)
    focused = _recolour(box, (184, 180, 224), (204, 200, 224))
    unfocused = _recolour(box, (184, 180, 224), (168, 164, 208))
    enroll_sample(focused, store, "silver", "0")

    assert read_number(focused, "silver", store) == NumberRead("number", 0)
    assert read_number(unfocused, "silver", store) == NumberRead("number", 0)


def test_glyph_mask_must_match_exactly_without_tolerance(tmp_path, fixture_frame):
    # A mask that differs by one boolean is not a match: no nearest-match, no tolerance.
    store = TemplateStore(tmp_path)
    box = _single_zero_box(fixture_frame)
    enroll_sample(box, store, "silver", "0")

    zero = segment_glyphs(box)[0]
    colours, counts = np.unique(zero.reshape(-1, 3), axis=0, return_counts=True)
    bg = colours[np.argmax(counts)]
    fg = (zero != bg).any(axis=2)
    h, w = fg.shape
    interior = [(y, x) for y in range(1, h - 1) for x in range(1, w - 1) if fg[y, x]]
    assert interior
    y, x = interior[len(interior) // 2]
    changed = zero.copy()
    changed[y, x] = bg
    mutated = paste_glyphs(crop_silver(fixture_frame(1), "own"), [changed])

    assert read_number(mutated, "silver", store) == NumberRead("unreadable", None)


def test_all_ten_digit_masks_are_pairwise_distinct():
    from PIL import Image as PILImage
    from PIL import ImageDraw, ImageFont

    from mhxy_trade.digits import _foreground

    font = ImageFont.load_default(size=28)
    masks = []
    for ch in "0123456789":
        canvas = PILImage.new("RGB", (80, 60), (184, 180, 224))
        ImageDraw.Draw(canvas).text((15, 10), ch, fill=(1, 1, 1), font=font)
        segs = segment_glyphs(np.array(canvas))
        assert len(segs) == 1, ch
        masks.append(_foreground(segs[0]))
    keys = {(mask.shape, mask.tobytes()) for mask in masks}
    assert len(keys) == 10


# ---- caret bar trimming --------------------------------------------------------------------------
# The input caret is a 1-2 px wide bar taller than the digits.  When it touches a digit, zero-gap
# segmentation merges them into one over-tall segment; these tests build such frames from clean
# digit glyphs and prove the caret is trimmed without disturbing clean or touching digits.

def _box_background(box):
    colours, counts = np.unique(box.reshape(-1, 3), axis=0, return_counts=True)
    return tuple(int(v) for v in colours[np.argmax(counts)])


def _font_glyph(ch: str, background) -> np.ndarray:
    """One clean digit glyph drawn with PIL at the game font's ~11 px height, cropped tightly."""
    font = ImageFont.load_default(size=16)
    canvas = PILImage.new("RGB", (60, 40), background)
    ImageDraw.Draw(canvas).text((5, 2), ch, fill=(1, 1, 1), font=font)
    segs = segment_glyphs(np.array(canvas))
    assert len(segs) == 1, ch
    return segs[0]


def _silver_base(fixture_frame):
    base = _blank_box(fixture_frame, "silver")
    return base, _box_background(base)


def _caret_box(base, glyphs, *, caret: bool):
    """Paste ``glyphs`` with clean gaps; optionally glue a 2 px wide, 15-row caret to the last one."""
    box = paste_glyphs(base, glyphs, gap=2, join=False)
    if not caret:
        return box
    x = 7 + sum(glyph.shape[1] for glyph in glyphs) + 2 * (len(glyphs) - 1)
    box = box.copy()
    box[2:17, x:x + 2] = (1, 1, 1)
    return box


def test_caret_trimmed_from_silver_enrolment_and_stored_mask_is_the_clean_digit(tmp_path, fixture_frame):
    base, background = _silver_base(fixture_frame)
    five = _font_glyph("5", background)
    store = TemplateStore(tmp_path)

    enroll_sample(_caret_box(base, [five], caret=True), store, "silver", "5")

    stored = store.glyphs("silver")["5"]
    assert stored.shape == five.shape
    assert np.array_equal(stored, five)


def test_caret_trimmed_while_reading_500(tmp_path, fixture_frame):
    base, background = _silver_base(fixture_frame)
    five, zero = _font_glyph("5", background), _font_glyph("0", background)
    store = TemplateStore(tmp_path)
    enroll_sample(_caret_box(base, [five, zero, zero], caret=False), store, "silver", "500")

    with_caret = _caret_box(base, [five, zero, zero], caret=True)

    assert read_number(with_caret, "silver", store) == NumberRead("number", 500)


@pytest.mark.parametrize("ch", list("0123456789"))
def test_caret_trimming_never_changes_a_clean_digit(tmp_path, fixture_frame, ch):
    _base, background = _silver_base(fixture_frame)
    glyph = _font_glyph(ch, background)
    store = TemplateStore(tmp_path)
    # Known glyph heights give the widest band a clean digit could ever be measured against.
    for other in "0123456789":
        store.add_glyph("silver", other, _font_glyph(other, background))

    assert np.array_equal(trim_caret(glyph, store, "silver"), glyph)


def test_caret_trimming_leaves_a_touching_digit_pair_for_the_reader(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    glyphs = store.glyphs("silver")
    box = _touching_box(_blank_box(fixture_frame, "silver"), [glyphs["1"], glyphs["0"]])
    merged = segment_glyphs(box)
    assert len(merged) == 1                       # the pair really is one connected span

    assert np.array_equal(trim_caret(merged[0], store, "silver"), merged[0])
    assert read_number(box, "silver", store) == NumberRead("number", 10)


def test_caret_trimming_leaves_the_legacy_19x19_blob_for_the_size_guard(tmp_path):
    blob = np.full((19, 19, 3), 255, np.uint8)
    store = TemplateStore(tmp_path)

    trimmed = trim_caret(blob, store, "silver")

    assert trimmed.shape[:2] == (19, 19)          # a wide tall body is not a caret bar
    assert oversized_glyph_index([trimmed]) == 0


# ---- free-standing caret bars --------------------------------------------------------------------
# A focused, empty box shows only the caret as its own segment (nothing to glue to).  Such a
# segment is not a glyph: it must be dropped wherever it appears, and a box with nothing else is
# blank.  A real digit (the narrowest, ``1``, is 4 px wide) must never be dropped.

def _caret_bar_box(box, x, *, y: int = 2, height: int = 15, width: int = 2):
    out = box.copy()
    out[y:y + height, x:x + width] = (1, 1, 1)
    return out


@pytest.mark.parametrize("from_right", [False, True])
def test_empty_focused_box_with_only_a_caret_reads_blank(tmp_path, fixture_frame, from_right):
    base, _background = _silver_base(fixture_frame)
    x = base.shape[1] - 10 if from_right else 6

    box = _caret_bar_box(base, x)

    assert read_number(box, "silver", TemplateStore(tmp_path)) == NumberRead("blank", None)


def test_a_real_one_glyph_is_not_mistaken_for_a_caret(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    assert one.shape[1] == 4                       # a genuine ``1`` is well above the 2 px rule
    box = paste_glyphs(_blank_box(fixture_frame, "qty"), [one])
    enroll_sample(box, store, "qty", "1")

    assert read_number(box, "qty", store) == NumberRead("number", 1)


def test_trailing_free_caret_bar_after_500_is_ignored(tmp_path, fixture_frame):
    base, background = _silver_base(fixture_frame)
    five, zero = _font_glyph("5", background), _font_glyph("0", background)
    store = TemplateStore(tmp_path)
    digits = _caret_box(base, [five, zero, zero], caret=False)
    enroll_sample(digits, store, "silver", "500")
    # Leave a clean 2 px gap so the caret is a segment of its own, not glued to the last ``0``.
    x = 7 + five.shape[1] + zero.shape[1] * 2 + 2 * 2 + 2
    box = _caret_bar_box(digits, x)

    assert read_number(box, "silver", store) == NumberRead("number", 500)


def test_caret_between_digits_does_not_corrupt_the_number(tmp_path, fixture_frame):
    base, background = _silver_base(fixture_frame)
    five, zero = _font_glyph("5", background), _font_glyph("0", background)
    store = TemplateStore(tmp_path)
    enroll_sample(_caret_box(base, [five, zero], caret=False), store, "silver", "50")
    box = paste_glyphs(base, [five, zero], gap=6, join=False)
    gap_start = 7 + five.shape[1]
    box = _caret_bar_box(box, gap_start + 2)       # centred in the 6 px gap

    assert read_number(box, "silver", store) == NumberRead("number", 50)


def _digit_box(background) -> np.ndarray:
    """A 20x40 quantity box with one 7x11 vertical glyph, over the given background rows."""
    box = np.zeros((20, 40, 3), np.uint8)
    for y in range(20):
        box[y, :] = background[y % len(background)]
    box[4:15, 10:17] = (255, 255, 255)
    return box


def test_striped_rows_are_removed_like_a_solid_background(tmp_path):
    """The Changwan other-side silver box alternates two background colours by row parity."""
    solid = _digit_box([(177, 184, 200)])
    striped = _digit_box([(47, 55, 78), (51, 62, 87)])
    store = TemplateStore(tmp_path)
    enroll_sample(solid, store, "qty", "1")
    assert read_number(striped, "qty", store) == NumberRead("number", 1)
    assert read_number(solid, "qty", store) == NumberRead("number", 1)


def test_a_two_tone_but_not_striped_box_keeps_the_old_background_rule():
    """Only a clean row-parity split counts as a striped background; noise stays noise."""
    box = _digit_box([(177, 184, 200)])
    box[0::2, :20] = (47, 55, 78)       # half of every even row, not a full-row stripe
    from mhxy_trade.digits import _foreground
    mask = _foreground(box)
    assert mask.any()
    assert not mask[5:, :].all()        # the glyph-free lower area is not all foreground
