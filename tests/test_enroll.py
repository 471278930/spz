"""Enrolment helpers: turn crops from the game into templates, refusing anything ambiguous."""
import numpy as np
import pytest

from mhxy_trade.assets import load_assets
from mhxy_trade.digits import segment_glyphs
from mhxy_trade.enroll import (EnrollError, enroll_digits, enroll_item, enroll_summon,
                               enroll_variant)
from mhxy_trade.pricebook import PriceBook, PriceRow
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import find_tooltip, text_mask, variant_signature
from tests.fakes import FakeClock, ScriptedGame
from tests.helpers import crop_qty, crop_row, crop_silver, crop_slot, paste_glyphs

# The Task 7 reference price table.
BOOK = PriceBook([
    PriceRow("物品", "材料甲", "图标", "", 1000),
    PriceRow("物品", "魔兽要诀", "悬停", "技能甲", 2000),
    PriceRow("物品", "魔兽要诀", "悬停", "技能乙", 3000),
    PriceRow("召唤兽", "召唤兽甲", "名称", "", 4000),
])


def hovering(frame, slot: int) -> ScriptedGame:
    """A ScriptedGame whose capture() always returns `frame` (the tooltip is already drawn)."""
    game = ScriptedGame()
    game.set_view_frames(items=frame)
    return game


def flip_one_text_pixel(frame):
    """Copy of `frame` with one tooltip text pixel changed to the dark background colour."""
    out = frame.copy()
    rect = find_tooltip(out, 0)
    assert rect is not None
    mask = text_mask(out, rect)
    ys, xs = np.nonzero(mask)
    assert len(ys) > 0
    out[rect.y + int(ys[-1]), rect.x + int(xs[-1])] = (0, 0, 0)
    return out


# ---- items ------------------------------------------------------------------------------------------------
def test_enroll_item_rejects_empty_slot(tmp_path, fixture_frame):
    with pytest.raises(EnrollError):
        enroll_item(crop_slot(fixture_frame(1), 0), TemplateStore(tmp_path), BOOK, "材料甲")


def test_enroll_item_success(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_item(crop_slot(fixture_frame(2), 0), store, BOOK, "材料甲")
    assert store.has_icon("材料甲")


def test_enroll_item_duplicate_hints_hover(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_item(crop_slot(fixture_frame(2), 0), store, BOOK, "材料甲")
    with pytest.raises(EnrollError) as e:
        enroll_item(crop_slot(fixture_frame(3), 0), store, BOOK, "材料乙")
    assert "同图标不同名" in str(e.value) and "悬停" in str(e.value)


# ---- summons ----------------------------------------------------------------------------------------------
def test_enroll_summon_rejects_empty_row(tmp_path):
    empty = load_assets().empty_summon_row.copy()
    with pytest.raises(EnrollError):
        enroll_summon(empty, TemplateStore(tmp_path), BOOK, "召唤兽甲")


def test_enroll_summon_success(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_summon(crop_row(fixture_frame(6), 0), store, BOOK, "召唤兽甲")
    assert store.has_summon("召唤兽甲")


# ---- digits -----------------------------------------------------------------------------------------------
def test_enroll_digits_length_mismatch(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    with pytest.raises(EnrollError):
        enroll_digits(crop_silver(fixture_frame(3), "own"), store, "silver", "10")
    assert store.glyphs("silver") == {}          # a mismatch must write nothing


def test_enroll_digits_blank_box_is_refused(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    with pytest.raises(EnrollError):
        enroll_digits(crop_silver(fixture_frame(1), "own"), store, "silver", "1")
    assert store.glyphs("silver") == {}


def test_enroll_digits_rejects_non_digits(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    with pytest.raises(EnrollError):
        enroll_digits(crop_qty(fixture_frame(2), "other", 0), store, "qty", "1a")
    assert store.glyphs("qty") == {}


def test_enroll_digits_success(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_digits(crop_qty(fixture_frame(2), "other", 0), store, "qty", "1")
    assert set(store.glyphs("qty")) == {"1"}


def _touching_box(base, glyphs):
    return paste_glyphs(base, glyphs, gap=1, join=True)


def test_enroll_digits_splits_touching_10_after_confirmation(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    zero = segment_glyphs(crop_silver(fixture_frame(2), "other"))[0]
    box = _touching_box(crop_qty(fixture_frame(1), "other", 0), [one, zero])
    prompts = []

    enroll_digits(box, store, "qty", "10", input_fn=lambda prompt: prompts.append(prompt) or "y")

    assert len(prompts) == 1
    assert "检测到 1 段" in prompts[0] and "「10」" in prompts[0] and "切分列" in prompts[0]
    glyphs = store.glyphs("qty")
    assert set(glyphs) == {"1", "0"}
    assert np.array_equal(glyphs["1"], one)
    assert np.array_equal(glyphs["0"], zero)


def test_enroll_digits_refuses_a_short_box_split_when_declined(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    box = paste_glyphs(crop_qty(fixture_frame(1), "other", 0), [one])
    with pytest.raises(EnrollError) as exc:
        enroll_digits(box, store, "qty", "10", input_fn=lambda _prompt: "n")
    assert "未确认" in str(exc.value)
    assert store.glyphs("qty") == {}


def test_enroll_digits_writes_a_confirmed_short_box_split(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    box = paste_glyphs(crop_qty(fixture_frame(1), "other", 0), [one])
    prompts = []
    enroll_digits(box, store, "qty", "10",
                  input_fn=lambda prompt: prompts.append(prompt) or "y")
    assert "检测到 1 段" in prompts[0]
    assert set(store.glyphs("qty")) == {"1", "0"}


def test_enroll_digits_clean_10_does_not_prompt(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    zero = segment_glyphs(crop_silver(fixture_frame(2), "other"))[0]
    box = paste_glyphs(crop_qty(fixture_frame(1), "other", 0), [one, zero],
                       gap=2, join=False)
    prompts = []
    enroll_digits(box, store, "qty", "10",
                  input_fn=lambda prompt: prompts.append(prompt) or "n")
    assert prompts == []
    assert set(store.glyphs("qty")) == {"1", "0"}


def test_enroll_digits_clean_100_does_not_prompt(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    prompts = []
    enroll_digits(crop_silver(fixture_frame(4), "own"), store, "silver", "100",
                  input_fn=lambda prompt: prompts.append(prompt) or "n")
    assert prompts == []
    assert set(store.glyphs("silver")) == {"1", "0"}


def _glyph(width: int):
    return np.full((3, width, 3), 255, np.uint8)


def _number_box(*widths: int):
    """A synthetic quantity box holding one white glyph per width, left to right."""
    box = np.zeros((22, 52, 3), np.uint8)
    x = 7
    for width in widths:
        box[8:11, x:x + width] = 255
        x += width + 2
    return box


def test_enroll_digits_refuses_repeated_character_with_different_segments(tmp_path):
    store = TemplateStore(tmp_path)
    with pytest.raises(EnrollError):
        enroll_digits(_number_box(2, 2, 3), store, "qty", "122")   # box actually shows 123
    assert store.glyphs("qty") == {}


def test_enroll_digits_repeated_identical_glyphs_are_allowed(tmp_path):
    store = TemplateStore(tmp_path)
    enroll_digits(_number_box(2, 2), store, "qty", "11")
    assert set(store.glyphs("qty")) == {"1"}


def test_enroll_digits_100_sample_on_the_fixture_succeeds(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_digits(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    assert set(store.glyphs("silver")) == {"1", "0"}


def test_enroll_digits_same_character_must_use_identical_segments(tmp_path):
    store = TemplateStore(tmp_path)
    with pytest.raises(EnrollError) as e:
        enroll_digits(_number_box(2, 3), store, "qty", "11")
    assert "“1”" in str(e.value) and store.glyphs("qty") == {}


def test_enroll_digits_refuses_identical_segments_for_different_chars(tmp_path):
    store = TemplateStore(tmp_path)
    with pytest.raises(EnrollError):
        enroll_digits(_number_box(2, 2), store, "qty", "12")
    assert store.glyphs("qty") == {}


# ---- hover variants ---------------------------------------------------------------------------------------
def test_enroll_variant_requires_hover_row_in_table(tmp_path, fixture_frame):
    game, store = hovering(fixture_frame(7), slot=0), TemplateStore(tmp_path)
    with pytest.raises(EnrollError):
        enroll_variant(game, store, BOOK, "材料甲", "x", 0, tmp_path)          # not a 悬停 item
    with pytest.raises(EnrollError):
        enroll_variant(game, store, BOOK, "魔兽要诀", "技能丙", 0, tmp_path)   # variant not in the table


def test_enroll_variant_detects_unstable_tooltip(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    frame = fixture_frame(7)
    store.add_icon("魔兽要诀", crop_slot(frame, 0))
    enroll_variant(hovering(frame, slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path)
    flipped = flip_one_text_pixel(frame)
    with pytest.raises(EnrollError):
        enroll_variant(hovering(flipped, slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path)


def test_enroll_variant_rejects_a_wrong_slot_icon(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("魔兽要诀", crop_slot(fixture_frame(8), 0))     # not what fixture 7 slot 0 shows
    with pytest.raises(EnrollError):
        enroll_variant(hovering(fixture_frame(7), slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path)
    assert store.variants("魔兽要诀") == []


def test_enroll_variant_requires_an_enrolled_icon(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    with pytest.raises(EnrollError) as e:
        enroll_variant(hovering(fixture_frame(7), slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path)
    assert "enroll item" in str(e.value)
    assert store.variants("魔兽要诀") == []


def test_enroll_variant_rejects_signature_of_another_variant(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    frame = fixture_frame(7)
    store.add_icon("魔兽要诀", crop_slot(frame, 0))
    store.add_variant("魔兽要诀", "技能甲",
                      variant_signature(text_mask(frame, find_tooltip(frame, 0))))
    with pytest.raises(EnrollError) as e:
        enroll_variant(hovering(frame, slot=0), store, BOOK, "魔兽要诀", "技能乙", 0, tmp_path)
    # The dedicated guard names the conflicting variant; add_variant's generic ValueError
    # would not be enough to prove this check ran.
    assert "技能甲" in str(e.value) and "不能再录成" in str(e.value)
    assert store.variants("魔兽要诀") == ["技能甲"]
    assert not (tmp_path / "魔兽要诀-技能乙.png").exists()


def test_enroll_variant_stores_signature_and_screenshot(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    frame = fixture_frame(7)
    store.add_icon("魔兽要诀", crop_slot(frame, 0))
    image_path = enroll_variant(hovering(frame, slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path)
    assert store.variants("魔兽要诀") == ["技能甲"]
    expected = variant_signature(text_mask(frame, find_tooltip(frame, 0)))
    assert store.match_variant("魔兽要诀", expected) == "技能甲"
    assert image_path == tmp_path / "魔兽要诀-技能甲.png" and image_path.exists()


def test_enroll_variant_requires_a_visible_tooltip(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    frame = fixture_frame(2)
    store.add_icon("魔兽要诀", crop_slot(frame, 0))       # icon gate passes; the tooltip is absent
    game = ScriptedGame()
    game.set_view_frames(items=frame)
    with pytest.raises(EnrollError):
        enroll_variant(game, store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path,
                       clock=FakeClock(), step_timeout_s=1)
