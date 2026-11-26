from mhxy_trade.assets import load_assets
from mhxy_trade.imaging import paste
from mhxy_trade.layout import summon_row_rect
from mhxy_trade.recognize import read_item_icons, read_summon_rows
from mhxy_trade.templates import TemplateStore
from tests.helpers import crop_row, crop_slot


def test_read_icons_empty_known_unknown(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("魔兽要诀", crop_slot(fixture_frame(8), 0))
    slots = read_item_icons(fixture_frame(9), store)
    assert [s.state for s in slots] == ["known", "unknown", "unknown"]
    assert slots[0].name == "魔兽要诀"
    assert slots[1].note and slots[2].note
    assert all(s.qty is None and s.variant is None for s in slots)
    assert [s.index for s in slots] == [0, 1, 2]
    assert read_item_icons(fixture_frame(1), store)[0].state == "empty"
    assert [s.state for s in read_item_icons(fixture_frame(1), store)] == ["empty"] * 3


def test_hovered_slot_is_unknown_not_wrong_match(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("魔兽要诀", crop_slot(fixture_frame(8), 0))
    assert read_item_icons(fixture_frame(7), store)[0].state == "unknown"


def test_read_icons_ignores_a_stack_badge(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("魔兽要诀", crop_slot(fixture_frame(8), 0))
    frame = fixture_frame(9)
    # other slot 0 is at (124, 331); draw a badge at the same local spot the game uses.
    frame[335:347, 131:138] = (255, 0, 0)
    slots = read_item_icons(frame, store)
    assert slots[0].state == "known" and slots[0].name == "魔兽要诀"


def test_ambiguous_match_is_unknown(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    # icons reject duplicate pixels, so ambiguity is exercised with summon rows
    for n in ("甲", "乙"):
        store.add_summon(n, crop_row(fixture_frame(6), 0))
    rows = read_summon_rows(fixture_frame(6), store)
    assert rows[0].state == "unknown" and "甲" in rows[0].note and "乙" in rows[0].note


def test_summon_rows(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    for i, name in enumerate(["大海龟", "树怪", "赌徒"]):
        store.add_summon(name, crop_row(fixture_frame(6), i))
    rows = read_summon_rows(fixture_frame(6), store)
    assert [s.name for s in rows] == ["大海龟", "树怪", "赌徒"]
    assert [s.state for s in rows] == ["known"] * 3
    store2 = TemplateStore(tmp_path / "other")
    assert [s.state for s in read_summon_rows(fixture_frame(6), store2)] == ["unknown"] * 3


def test_empty_summon_row_is_empty(tmp_path, fixture_frame):
    # no fixture shows an empty other-side row in the summons view, so paint the reference empty row into one
    frame = fixture_frame(6)
    paste(frame, summon_row_rect("other", 1), load_assets().empty_summon_row)
    rows = read_summon_rows(frame, TemplateStore(tmp_path))
    assert [s.state for s in rows] == ["unknown", "empty", "unknown"]
