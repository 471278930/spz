import json

import numpy as np
import pytest

from mhxy_trade.templates import DuplicateIcon, TemplateStore
from tests.helpers import crop_row, crop_slot


def test_enrolled_icon_matches_other_frames(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("精魄灵石", crop_slot(fixture_frame(2), 0))
    assert store.match_icon(crop_slot(fixture_frame(3), 0)) == ["精魄灵石"]
    assert store.match_icon(crop_slot(fixture_frame(4), 0)) == ["精魄灵石"]


def test_duplicate_icon_under_other_name_rejected(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("甲", crop_slot(fixture_frame(2), 0))
    with pytest.raises(DuplicateIcon) as e:
        store.add_icon("乙", crop_slot(fixture_frame(3), 0))
    assert e.value.existing == "甲"
    assert not store.has_icon("乙")


def test_same_name_overwrites(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("甲", crop_slot(fixture_frame(2), 0))
    store.add_icon("甲", crop_slot(fixture_frame(8), 0))
    assert store.match_icon(crop_slot(fixture_frame(2), 0)) == []
    assert store.match_icon(crop_slot(fixture_frame(8), 0)) == ["甲"]
    assert TemplateStore(tmp_path).match_icon(crop_slot(fixture_frame(8), 0)) == ["甲"]


def test_store_persists(tmp_path, fixture_frame):
    TemplateStore(tmp_path).add_icon("甲", crop_slot(fixture_frame(2), 0))
    reopened = TemplateStore(tmp_path)
    assert reopened.has_icon("甲")
    assert reopened.match_icon(crop_slot(fixture_frame(3), 0)) == ["甲"]


def test_creates_missing_root(tmp_path):
    root = tmp_path / "a" / "b"
    TemplateStore(root).add_summon("x", np.zeros((4, 5, 3), np.uint8))
    assert TemplateStore(root).has_summon("x")


def test_filenames_do_not_use_names(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_icon('a/b:c*?"', np.zeros((4, 5, 3), np.uint8))
    store.add_summon("树怪", np.ones((4, 5, 3), np.uint8))
    files = [p.name for p in tmp_path.rglob("*") if p.is_file()]
    assert all("树怪" not in f and "a/b" not in f for f in files)
    index = next(p for p in tmp_path.rglob("*.json"))
    assert "树怪" in index.read_text(encoding="utf-8")  # ensure_ascii=False
    assert json.loads(index.read_text(encoding="utf-8"))
    assert TemplateStore(tmp_path).has_icon('a/b:c*?"')


def test_equal_bytes_different_shape_do_not_collide(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_icon("a", np.zeros((2, 6, 3), np.uint8))
    assert store.match_icon(np.zeros((3, 4, 3), np.uint8)) == []
    assert store.match_icon(np.zeros((2, 6, 3), np.uint8)) == ["a"]


def test_icons_and_summons_are_separate_kinds(tmp_path):
    store = TemplateStore(tmp_path)
    img = np.zeros((4, 5, 3), np.uint8)
    store.add_icon("i", img)
    assert store.match_summon(img) == []
    store.add_summon("s", img)  # same pixels as an icon is fine across kinds
    assert store.match_summon(img) == ["s"]


def test_summon_duplicate_pixels_return_all_names(tmp_path):
    store = TemplateStore(tmp_path)
    img = np.zeros((4, 5, 3), np.uint8)
    store.add_summon("s1", img)
    store.add_summon("s2", img)
    assert sorted(store.match_summon(img)) == ["s1", "s2"]


def _with_stack_badge(icon):
    """Draw a synthetic stack-count badge in the top-left 24x24 corner (real bbox x7-13, y4-15)."""
    out = icon.copy()
    out[4:16, 7:14] = (255, 0, 0)
    return out


def test_icon_enrolled_with_stack_badge_matches_without_it(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("甲", _with_stack_badge(crop_slot(fixture_frame(2), 0)))
    assert store.match_icon(crop_slot(fixture_frame(3), 0)) == ["甲"]

    # ... and the other way round: enrolled without the badge, matched with it.
    other = TemplateStore(tmp_path / "reverse")
    other.add_icon("甲", crop_slot(fixture_frame(2), 0))
    assert other.match_icon(_with_stack_badge(crop_slot(fixture_frame(3), 0))) == ["甲"]


def test_icon_badge_masking_still_rejects_a_different_icon(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("甲", _with_stack_badge(crop_slot(fixture_frame(2), 0)))
    assert store.match_icon(crop_slot(fixture_frame(8), 0)) == []


def test_changwan_icon_match_tolerates_tiny_subpixel_border_drift(tmp_path):
    # Real-machine 2026-12-09 (22:43:32 on 12007422): 1 pixel at (3, 53) of Changwan's 56x56 slot
    # differed by 1 RGB unit ([142,151,187] vs [143,152,188]), causing a false UNKNOWN_ITEM.
    from mhxy_trade.server import use_server

    icon = np.full((56, 56, 3), 150, dtype=np.uint8)
    icon[10:46, 10:46] = (40, 120, 200)
    drifted = icon.copy()
    drifted[53, 3] = (149, 149, 149)
    different = icon.copy()
    different[20:40, 20:40] = (220, 40, 40)

    store = TemplateStore(tmp_path)
    store.add_icon("制造指南书", icon)
    with use_server("changwan"):
        assert store.match_icon(drifted) == ["制造指南书"]
        assert store.match_icon(different) == []
    with use_server("time"):
        assert store.match_icon(drifted) == []   # time server stays exact
