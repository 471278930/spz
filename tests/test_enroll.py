"""Enrolment helpers: turn crops from the game into templates, refusing anything ambiguous."""
import numpy as np
import pytest

from mhxy_trade.aiming import Aimer, SpriteFinder
from mhxy_trade.assets import load_assets
from mhxy_trade.digits import segment_glyphs
from mhxy_trade.enroll import (EnrollError, enroll_digits, enroll_item, enroll_summon,
                               enroll_variant)
from mhxy_trade.pricebook import PriceBook, PriceRow
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import find_tooltip, text_mask, variant_signature
from tests.fakes import CursorWorld, DirectAimer, FakeClock, ScriptedGame, three_item_base, tooltip_over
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
    # One wide glyph that valley-splits into two plausible (>=2 px wide, >=5 px tall) parts.
    box = _number_box(8)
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
    return np.full((6, width, 3), 255, np.uint8)


def _number_box(*widths: int):
    """A synthetic quantity box holding one white glyph per width, left to right."""
    box = np.zeros((22, 52, 3), np.uint8)
    x = 7
    for width in widths:
        box[8:14, x:x + width] = 255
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


def _with_caret(box, *, x: int = 12, top: int = 7, bottom: int = 16):
    """Copy of `box` with a 1-px-tall caret column after the glyphs (a separate segment)."""
    out = box.copy()
    out[top:bottom, x:x + 1] = 255
    return out


def test_enroll_digits_uses_the_first_caret_free_capture(tmp_path):
    store = TemplateStore(tmp_path)
    clean = _number_box(4)
    caret = _with_caret(clean)
    frames = [caret, clean, clean]
    clock = FakeClock()
    prompts = []

    def capture():
        return frames.pop(0) if frames else clean

    enroll_digits(capture, store, "qty", "1",
                  input_fn=lambda prompt: prompts.append(prompt) or "n",
                  clock=clock, settle_s=0.1, step_timeout_s=1)

    assert prompts == []                      # the clean capture never prompts
    assert np.array_equal(store.glyphs("qty")["1"], segment_glyphs(clean)[0])
    assert clock.now() > 0                    # it really polled after a settle wait


def test_enroll_digits_only_caret_frames_never_store_the_caret(tmp_path):
    store = TemplateStore(tmp_path)
    caret = _with_caret(_number_box(4))
    prompts = []
    with pytest.raises(EnrollError):
        enroll_digits(lambda: caret, store, "qty", "1",
                      input_fn=lambda prompt: prompts.append(prompt) or "n",
                      clock=FakeClock(), settle_s=0.1, step_timeout_s=0.3)
    assert store.glyphs("qty") == {}


def test_enroll_digits_rejects_a_tiny_segment_and_writes_nothing(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_glyph("qty", "9", np.full((6, 3, 3), 255, np.uint8))
    box = _number_box(4)
    box[10, 14] = 255                          # a 1x1 noise/caret sliver, a separate segment
    with pytest.raises(EnrollError) as exc:
        enroll_digits(box, store, "qty", "11")
    assert "第 2 个" in str(exc.value)
    assert set(store.glyphs("qty")) == {"9"}   # the pre-existing glyph was not touched


def test_enroll_digits_rejects_a_merged_or_caret_glued_segment(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_glyph("silver", "9", np.full((6, 3, 3), 255, np.uint8))
    box = np.zeros((22, 52, 3), np.uint8)
    box[2:21, 7:26] = 255                      # one 19x19 segment: merged digits / glued caret
    with pytest.raises(EnrollError) as exc:
        enroll_digits(box, store, "silver", "1")
    assert "第 1 个" in str(exc.value) and "19×19" in str(exc.value)
    assert "粘连" in str(exc.value) and "光标" in str(exc.value)
    assert set(store.glyphs("silver")) == {"9"}   # nothing was written


def test_enroll_digits_leading_zero_split_hint(tmp_path):
    store = TemplateStore(tmp_path)
    prompts = []
    with pytest.raises(EnrollError):
        enroll_digits(_number_box(6), store, "qty", "01",
                      input_fn=lambda prompt: prompts.append(prompt) or "n")
    assert prompts and "隐藏" in prompts[0] and "0" in prompts[0]
    assert store.glyphs("qty") == {}


def test_enroll_digits_target_digit_overwrites_a_polluted_template(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_glyph("silver", "5", np.full((8, 16, 3), 255, np.uint8))   # polluted, oversized

    enroll_digits(_number_box(3), store, "silver", "5")

    assert store.glyphs("silver")["5"].shape == (6, 3, 3)


def test_enroll_digits_reads_back_the_non_target_digit(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_glyph("silver", "2", segment_glyphs(_number_box(4))[0])
    store.add_glyph("silver", "5", np.full((8, 16, 3), 255, np.uint8))   # polluted target

    enroll_digits(_number_box(4, 3), store, "silver", "25")

    glyphs = store.glyphs("silver")
    assert set(glyphs) == {"2", "5"}
    assert glyphs["5"].shape == (6, 3, 3)      # the target overwrote the polluted template


def test_enroll_digits_read_back_rejects_a_wrong_non_target_digit(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_glyph("silver", "2", segment_glyphs(_number_box(5))[0])   # frame's 2 is 4 wide
    with pytest.raises(EnrollError) as exc:
        enroll_digits(_number_box(4, 3), store, "silver", "25")
    assert "第 1 个" in str(exc.value) and "“2”" in str(exc.value)
    assert set(store.glyphs("silver")) == {"2"}   # nothing was written


# ---- hover variants ---------------------------------------------------------------------------------------
def test_enroll_variant_requires_hover_row_in_table(tmp_path, fixture_frame):
    game, store = hovering(fixture_frame(7), slot=0), TemplateStore(tmp_path)
    with pytest.raises(EnrollError):
        enroll_variant(game, store, BOOK, "材料甲", "x", 0, tmp_path, aimer=DirectAimer(), clock=FakeClock())          # not a 悬停 item
    with pytest.raises(EnrollError):
        enroll_variant(game, store, BOOK, "魔兽要诀", "技能丙", 0, tmp_path, aimer=DirectAimer(), clock=FakeClock())   # variant not in the table


def test_enroll_variant_detects_unstable_tooltip(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    frame = fixture_frame(7)
    store.add_icon("魔兽要诀", crop_slot(frame, 0))
    enroll_variant(hovering(frame, slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path, aimer=DirectAimer(), clock=FakeClock())
    flipped = flip_one_text_pixel(frame)
    with pytest.raises(EnrollError):
        enroll_variant(hovering(flipped, slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path, aimer=DirectAimer(), clock=FakeClock())


def test_enroll_variant_rejects_a_wrong_slot_icon(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("魔兽要诀", crop_slot(fixture_frame(8), 0))     # not what fixture 7 slot 0 shows
    with pytest.raises(EnrollError):
        enroll_variant(hovering(fixture_frame(7), slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path, aimer=DirectAimer(), clock=FakeClock())
    assert store.variants("魔兽要诀") == []


def test_enroll_variant_requires_an_enrolled_icon(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    with pytest.raises(EnrollError) as e:
        enroll_variant(hovering(fixture_frame(7), slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path, aimer=DirectAimer(), clock=FakeClock())
    assert "enroll item" in str(e.value)
    assert store.variants("魔兽要诀") == []


def test_enroll_variant_rejects_signature_of_another_variant(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    frame = fixture_frame(7)
    store.add_icon("魔兽要诀", crop_slot(frame, 0))
    store.add_variant("魔兽要诀", "技能甲",
                      variant_signature(text_mask(frame, find_tooltip(frame, 0))))
    with pytest.raises(EnrollError) as e:
        enroll_variant(hovering(frame, slot=0), store, BOOK, "魔兽要诀", "技能乙", 0, tmp_path, aimer=DirectAimer(), clock=FakeClock())
    # The dedicated guard names the conflicting variant; add_variant's generic ValueError
    # would not be enough to prove this check ran.
    assert "技能甲" in str(e.value) and "不能再录成" in str(e.value)
    assert store.variants("魔兽要诀") == ["技能甲"]
    assert not (tmp_path / "魔兽要诀-技能乙.png").exists()


def test_enroll_variant_stores_signature_and_screenshot(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    frame = fixture_frame(7)
    store.add_icon("魔兽要诀", crop_slot(frame, 0))
    image_path = enroll_variant(hovering(frame, slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path, aimer=DirectAimer(), clock=FakeClock())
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
                       aimer=DirectAimer(), clock=FakeClock(), step_timeout_s=1)


def aimed_variant_scene(fixture_frame, tmp_path, world):
    idle = three_item_base(fixture_frame)
    store = TemplateStore(tmp_path / "store")
    store.add_icon("魔兽要诀", crop_slot(idle, 0))
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, fixture_frame(7), 0),
                                            1: tooltip_over(idle, fixture_frame(8), 1)})
    return game, store


def test_enroll_variant_aims_the_tip_onto_the_slot_before_reading(tmp_path, fixture_frame):
    game, store = aimed_variant_scene(fixture_frame, tmp_path, CursorWorld(offsets=[(40, 10)]))
    clock = FakeClock()
    enroll_variant(game, store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path / "out",
                   aimer=Aimer(SpriteFinder.from_assets(), clock), clock=clock,
                   settle_s=0.05, step_timeout_s=1)
    f7 = fixture_frame(7)
    expected = variant_signature(text_mask(f7, find_tooltip(f7, 0)))
    assert store.match_variant("魔兽要诀", expected) == "技能甲"      # slot 0's text, not slot 1's
    assert game.press_points == []


def test_enroll_variant_stores_nothing_when_the_cursor_cannot_be_found(tmp_path, fixture_frame):
    # Review focus 5.
    game, store = aimed_variant_scene(fixture_frame, tmp_path, CursorWorld(sprite_visible=False))
    clock = FakeClock()
    with pytest.raises(EnrollError) as e:
        enroll_variant(game, store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path / "out",
                       aimer=Aimer(SpriteFinder.from_assets(), clock), clock=clock,
                       settle_s=0.05, step_timeout_s=1)
    assert "找不到游戏光标" in str(e.value) and "没有录入任何内容" in str(e.value)
    assert store.variants("魔兽要诀") == [] and not (tmp_path / "out").exists()


def test_enroll_variant_stops_when_the_game_window_is_gone(tmp_path, fixture_frame):
    game, store = aimed_variant_scene(fixture_frame, tmp_path, CursorWorld())
    game.window_ok_flag = False
    with pytest.raises(EnrollError) as e:
        enroll_variant(game, store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path / "out",
                       aimer=DirectAimer(), clock=FakeClock())
    assert "已关闭" in str(e.value) and store.variants("魔兽要诀") == []


def test_enroll_variant_replace_overwrites_a_stale_signature(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    frame = fixture_frame(7)
    store.add_icon("魔兽要诀", crop_slot(frame, 0))
    store.add_variant("魔兽要诀", "技能甲", b"old-signature-with-title")
    args = (hovering(frame, slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path)
    with pytest.raises(EnrollError):                       # without replace the old one is kept
        enroll_variant(*args, aimer=DirectAimer(), clock=FakeClock())
    enroll_variant(*args, aimer=DirectAimer(), clock=FakeClock(), replace=True)
    expected = variant_signature(text_mask(frame, find_tooltip(frame, 0)))
    assert store.match_variant("魔兽要诀", expected) == "技能甲"


def test_enroll_variant_replace_still_refuses_another_variants_signature(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    frame = fixture_frame(7)
    store.add_icon("魔兽要诀", crop_slot(frame, 0))
    store.add_variant("魔兽要诀", "技能甲", variant_signature(text_mask(frame, find_tooltip(frame, 0))))
    with pytest.raises(EnrollError):
        enroll_variant(hovering(frame, slot=0), store, BOOK, "魔兽要诀", "技能乙", 0, tmp_path,
                       aimer=DirectAimer(), clock=FakeClock(), replace=True)
    assert store.variants("魔兽要诀") == ["技能甲"]


def test_enroll_variant_works_on_a_dragged_trade_window(tmp_path, fixture_frame):
    from mhxy_trade.layout import dialog_rect
    from mhxy_trade.model import Rect
    from tests.fakes import paste

    dx, dy = 35, 20
    idle = three_item_base(fixture_frame)
    r = dialog_rect()
    moved_idle = idle.copy()
    patch = idle[r.y:r.y + r.h, r.x:r.x + r.w].copy()
    moved_idle[r.y:r.y + r.h, r.x:r.x + r.w] = 0
    moved_idle[r.y + dy:r.y + dy + r.h, r.x + dx:r.x + dx + r.w] = patch
    f7 = fixture_frame(7)
    box = find_tooltip(f7, 0)
    moved_hover = moved_idle.copy()
    paste(moved_hover, Rect(box.x + dx, box.y + dy, box.w, box.h), box.crop(f7).copy())

    store = TemplateStore(tmp_path / "store")
    store.add_icon("魔兽要诀", crop_slot(idle, 0))
    game = ScriptedGame(cursor_world=CursorWorld(offsets=[(20, 8)]))
    game.set_view_frames(items=moved_idle, hover={0: moved_hover})
    clock = FakeClock()
    enroll_variant(game, store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path / "out",
                   aimer=Aimer(SpriteFinder.from_assets(), clock), clock=clock,
                   settle_s=0.05, step_timeout_s=1)
    expected = variant_signature(text_mask(f7, box))
    assert store.match_variant("魔兽要诀", expected) == "技能甲"
