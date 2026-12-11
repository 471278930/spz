"""Variant names read from tooltip text: exact, ordered, agreeing, unambiguous -- or unknown."""
from mhxy_trade.textread import (RapidTextReader, explain_readings, normalize, tooltip_row_image,
                                 variant_from_readings)

SKILLS = ["否定信仰", "神佑复生", "高级必杀", "必杀"]
RUYI = ["火·魔力", "水·魔力", "火·体质"]


def test_normalize_drops_spaces_and_unifies_punctuation():
    assert normalize(" 所带技能: 神佑 复生 ") == "所带技能：神佑复生"
    assert normalize("五行:火,属性:魔力") == "五行：火，属性：魔力"


def test_two_agreeing_readings_match_the_variant():
    assert variant_from_readings(SKILLS, ["所带技能：神佑复生", "所带技能：神佑复生"]) == "神佑复生"


def test_a_single_reading_is_not_enough():
    assert variant_from_readings(SKILLS, ["所带技能：神佑复生"]) is None


def test_a_dropped_or_wrong_character_is_unknown():
    assert variant_from_readings(SKILLS, ["所带技能：申佑复生", "所带技能：申佑复生"]) is None
    assert variant_from_readings(SKILLS, ["所带技能：定信仰", "所带技能：定信仰"]) is None


def test_readings_that_disagree_are_unknown():
    assert variant_from_readings(SKILLS, ["所带技能：神佑复生", "所带技能：否定信仰"]) is None
    assert variant_from_readings(SKILLS, ["所带技能：神佑复生"] * 2 + ["所带技能：否定信仰"]) is None


def test_a_garbled_reading_is_ignored_when_two_others_agree():
    ok = "所带技能：神佑复生"
    assert variant_from_readings(SKILLS, [ok, ok, "所带技能：神1申佑复生复生"]) == "神佑复生"
    assert variant_from_readings(SKILLS, [ok, "所带技能：申佑复生", "所带技能：申佑复生"]) is None


def test_the_longer_of_two_nested_names_wins():
    assert variant_from_readings(SKILLS, ["所带技能：高级必杀"] * 2) == "高级必杀"
    assert variant_from_readings(SKILLS, ["所带技能：必杀"] * 2) == "必杀"


def test_segments_must_all_appear_in_order():
    line = "五行：火，属性：魔力"
    assert variant_from_readings(RUYI, [line, line]) == "火·魔力"
    assert variant_from_readings(RUYI, ["五行：火，属性：体质"] * 2) == "火·体质"
    assert variant_from_readings(RUYI, ["五行：属性：魔力"] * 2) is None      # the 火 was dropped
    assert variant_from_readings(RUYI, ["魔力火"] * 2) is None                # wrong order


def test_a_reading_matching_two_unrelated_variants_is_unknown():
    assert variant_from_readings(["甲", "乙"], ["甲乙", "甲乙"]) is None


def test_empty_inputs_are_unknown():
    assert variant_from_readings([], ["a", "a"]) is None
    assert variant_from_readings(SKILLS, []) is None


class FakeEngine:
    def __init__(self, texts):
        self.texts, self.calls = list(texts), []

    def __call__(self, image):
        self.calls.append(image.shape)
        return self.texts.pop(0)


def test_the_reader_reads_once_per_scale_and_joins_the_boxes(fixture_frame):
    from mhxy_trade.tooltip import find_tooltip
    frame = fixture_frame(7)
    rect = find_tooltip(frame, 0)
    crop = rect.crop(frame).copy()
    engine = FakeEngine(["所带技能：", "神佑", "复生"] and ["所带技能：神佑复生"] * 3)
    reader = RapidTextReader(engine=engine, scales=(3, 4, 5))
    assert reader.read(crop) == ["所带技能：神佑复生"] * 3
    assert len(engine.calls) == 3
    h, w = tooltip_row_image(crop).shape[:2]
    assert [c[0] for c in engine.calls] == [(h * s) + 40 for s in (3, 4, 5)]


def test_a_tooltip_without_text_reads_nothing():
    import numpy as np
    assert RapidTextReader(engine=FakeEngine([])).read(np.zeros((170, 314, 3), np.uint8)) == []


def test_rapid_reader_reads_changwan_craft_book_tooltip():
    # Real-machine 2026-12-09: Changwan 制造指南书's last line ("种类 爪刺，等级 90") has spaces
    # between tokens; text detection dropped the Chinese words and angle cls flipped "90" -> "06".
    from pathlib import Path
    from mhxy_trade.imaging import load_png
    from mhxy_trade.server import use_server
    from mhxy_trade.tooltip import find_tooltip

    shot = Path(__file__).resolve().parent.parent / "docs" / "reference" / "screenshots" / "changwan" / "05-trade-tooltip.png"
    with use_server("changwan"):
        frame = load_png(shot)
        crop = find_tooltip(frame, 0).crop(frame).copy()
    readings = RapidTextReader().read(crop)
    assert variant_from_readings(["种类 爪刺，等级 90", "种类 刀，等级 90"], readings) == "种类 爪刺，等级 90"


def test_period_misread_for_comma_matches_variant_while_keeping_decimals():
    # Real-machine 2026-12-09 (22:30:41 & 22:31:24): OCR read the tiny 5-px comma in
    # "种类 爪刺，等级 90" as a period ("种类 爪刺.等级 90").
    readings = ["种类 爪刺.等级 90", "种类 Ⅱ刺.等级 90", "种类爪刺.等级90"]
    assert variant_from_readings(["种类 爪刺，等级 90", "种类 刀，等级 90"], readings) == "种类 爪刺，等级 90"
    assert variant_from_readings(["种类 爪刺·等级 90"], readings) == "种类 爪刺·等级 90"
    assert normalize("1.5") == "1.5"


def test_explain_readings_reports_reason_and_raw_ocr_texts():
    assert explain_readings(SKILLS, ["所带技能：神佑复生"] * 2) == ("神佑复生", "")

    variant, why = explain_readings(SKILLS, ["所带技能：申佑复生"] * 3)
    assert variant is None
    assert "未命中变体" in why and "「所带技能：申佑复生」" in why

    variant, why = explain_readings(SKILLS, ["所带技能：神佑复生", "所带技能：申佑复生", ""])
    assert variant is None
    assert "票数不足(神佑复生 1/2票)" in why
    assert "所带技能：神佑复生 / 所带技能：申佑复生 / <空>" in why

    variant, why = explain_readings(SKILLS, ["所带技能：神佑复生", "所带技能：否定信仰", "所带技能：否定信仰"])
    assert variant is None
    assert "分歧(神佑复生×1、否定信仰×2)" in why

    variant, why = explain_readings(["甲", "乙"], ["甲，乙", "甲，乙"])
    assert variant is None
    assert "歧义(甲/乙)" in why and "「甲，乙」" in why

    variant, why = explain_readings([], ["种类 爪刺，等级 90"] * 3)
    assert variant is None
    assert "价格表无已启用变体" in why and "「种类 爪刺，等级 90」" in why

    assert explain_readings(SKILLS, []) == (None, "未读到文字")
