import numpy as np
import pytest

from mhxy_trade.model import Rect
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import (TooltipRead, find_tooltip, read_tooltip, text_mask, tooltip_visible,
                                variant_signature)
from tests.helpers import close_to, to_client


@pytest.mark.parametrize("n,slot,expected", [(7, 0, (7, 128, 313, 169)),
                                             (8, 1, (53, 126, 314, 170)),
                                             (9, 2, (128, 150, 315, 168))])
def test_find_tooltip_near_known_position(fixture_frame, n, slot, expected):
    r = find_tooltip(fixture_frame(n), slot)
    assert r is not None and close_to(r, to_client(Rect(*expected)), tol=6)


@pytest.mark.parametrize("n", range(1, 7))
def test_no_tooltip_when_not_hovering(fixture_frame, n):
    frame = fixture_frame(n)
    assert all(find_tooltip(frame, i) is None for i in range(3))
    assert not tooltip_visible(frame)


def test_tooltip_visible_when_hovering(fixture_frame):
    assert tooltip_visible(fixture_frame(7))
    assert tooltip_visible(fixture_frame(8))
    assert tooltip_visible(fixture_frame(9))


def test_text_mask_restricted_to_text_column(fixture_frame):
    frame = fixture_frame(9)
    r = find_tooltip(frame, 2)
    mask = text_mask(frame, r)
    assert mask.dtype == bool and mask.shape == (r.h, r.w)
    assert not mask[:, :120].any()        # the big icon's yellow pixels stay out
    assert not mask[0].any() and not mask[-1].any()   # frame borders are not text
    assert mask.any()


def test_variant_roundtrip_and_other_items_dont_match(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    f7 = fixture_frame(7); sig = variant_signature(text_mask(f7, find_tooltip(f7, 0)))
    store.add_variant("魔兽要诀", "神佑复生", sig)
    assert read_tooltip(f7, 0, "魔兽要诀", store) == TooltipRead("matched", "神佑复生")
    assert read_tooltip(fixture_frame(8), 1, "魔兽要诀", store).state == "unknown"   # 九眼天珠的提示
    assert read_tooltip(fixture_frame(2), 0, "魔兽要诀", store).state == "absent"


def test_read_tooltip_present_but_unreadable_is_unknown(tmp_path, fixture_frame):
    frame = fixture_frame(7).copy()
    r = find_tooltip(frame, 0)
    frame[r.y + 1:r.y + r.h - 1, r.x + 1:r.x + r.w - 1] = 0   # keep the frame, erase every text pixel
    assert find_tooltip(frame, 0) == r
    assert read_tooltip(frame, 0, "魔兽要诀", TemplateStore(tmp_path)) == TooltipRead("unknown", None)


def test_read_tooltip_line_out_of_range_is_unknown(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    f7 = fixture_frame(7)
    store.add_variant("魔兽要诀", "神佑复生", variant_signature(text_mask(f7, find_tooltip(f7, 0))))
    assert read_tooltip(f7, 0, "魔兽要诀", store, lines=(0, 5)) == TooltipRead("unknown", None)


def test_signature_ignores_translucent_background(fixture_frame):
    f = fixture_frame(7).copy(); r = find_tooltip(f, 0); mask = text_mask(f, r)
    sig = variant_signature(mask)
    rng = np.random.default_rng(0); region = f[r.y:r.y + r.h, r.x:r.x + r.w]
    region[~mask] = rng.integers(0, 90, region[~mask].shape, dtype=np.uint8)     # 非文字像素换成暗色噪声（各通道 < 90，不含文字颜色）
    assert variant_signature(text_mask(f, r)) == sig


def test_signature_independent_of_position(fixture_frame):
    f = fixture_frame(7); r = find_tooltip(f, 0); mask = text_mask(f, r)
    shifted = np.zeros((r.h, r.w + 40), bool); shifted[:, 40:] = mask            # 文字整体右移 40 像素
    assert variant_signature(shifted) == variant_signature(mask)


def test_signature_lines_selection():
    mask = np.zeros((9, 5), bool)
    mask[0, 1:4] = True
    mask[4, 0:2] = True
    mask[8, 2:5] = True
    assert variant_signature(mask, lines=(-1,)) == variant_signature(mask, lines=(2,))
    assert variant_signature(mask) == variant_signature(mask, lines=(-1,))
    assert variant_signature(mask, lines=(0, 2)) == variant_signature(mask, lines=(0, -1))
    with pytest.raises(ValueError):
        variant_signature(mask, lines=(3,))
    with pytest.raises(ValueError):
        variant_signature(mask, lines=(-4,))


def test_signature_includes_line_shapes():
    # both crops hold eight set pixels, so only the recorded shapes keep the signatures apart
    a = np.zeros((5, 8), bool); a[1, :] = True
    b = np.zeros((5, 8), bool); b[1:3, :4] = True
    assert variant_signature(a) != variant_signature(b)


def test_store_variants_roundtrip_and_scope(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_variant("魔兽要诀", "神佑复生", b"sig-a")
    store.add_variant("魔兽要诀", "必杀", b"sig-b")
    store.add_variant("九眼天珠", "任意", b"sig-a")          # same signature under another item is fine
    assert store.match_variant("魔兽要诀", b"sig-a") == "神佑复生"
    assert store.match_variant("魔兽要诀", b"sig-c") is None
    assert store.match_variant("九眼天珠", b"sig-a") == "任意"
    assert store.match_variant("未知物品", b"sig-a") is None
    assert store.variants("魔兽要诀") == ["神佑复生", "必杀"]
    reopened = TemplateStore(tmp_path)
    assert reopened.match_variant("魔兽要诀", b"sig-b") == "必杀"
    assert reopened.variants("魔兽要诀") == ["神佑复生", "必杀"]


def test_store_variant_rejects_duplicate_signature_within_item(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_variant("魔兽要诀", "甲", b"x")
    with pytest.raises(ValueError):
        store.add_variant("魔兽要诀", "乙", b"x")
    assert store.variants("魔兽要诀") == ["甲"]


def test_store_variant_readd_overwrites(tmp_path):
    store = TemplateStore(tmp_path)
    store.add_variant("魔兽要诀", "甲", b"old")
    store.add_variant("魔兽要诀", "甲", b"new")
    assert store.match_variant("魔兽要诀", b"new") == "甲"
    assert store.match_variant("魔兽要诀", b"old") is None
    assert store.variants("魔兽要诀") == ["甲"]


def test_default_signature_ignores_the_title_whose_edge_pixels_follow_the_background(fixture_frame):
    # Live: the same 魔兽要诀 tooltip over another slot differed from the enrolled one only in 5 title
    # pixels (the title is drawn over whatever the semi-transparent box covers), so nothing matched.
    frame = fixture_frame(7)
    rect = find_tooltip(frame, 0)
    mask = text_mask(frame, rect)
    changed = mask.copy()
    ys, xs = np.nonzero(changed[:27])                     # the title band
    changed[ys[0], xs[0]] = False
    assert variant_signature(mask) == variant_signature(changed)
    assert variant_signature(mask, (0, -1)) != variant_signature(changed, (0, -1))


def _grey_bordered_frame(shade: int):
    frame = np.zeros((831, 1036, 3), np.uint8)
    r = Rect(20, 100, 220, 120)
    frame[r.y, r.x:r.x + r.w] = shade
    frame[r.y + r.h - 1, r.x:r.x + r.w] = shade
    frame[r.y:r.y + r.h, r.x] = shade
    frame[r.y:r.y + r.h, r.x + r.w - 1] = shade
    return frame, r


def test_find_tooltip_accepts_the_changwan_grey_frame():
    """The Changwan tooltip border is RGB(187,187,187), not the time server's near-white 248/252."""
    frame, rect = _grey_bordered_frame(187)
    assert find_tooltip(frame, 0) == rect


def test_find_tooltip_rejects_a_border_below_the_threshold():
    frame, _ = _grey_bordered_frame(179)
    assert find_tooltip(frame, 0) is None
