"""Changwan-server number and tooltip reading, on docs/reference/screenshots/changwan/02, 03 and 05."""
from __future__ import annotations

from pathlib import Path

import pytest

from mhxy_trade.digits import NumberRead, enroll_sample, read_number
from mhxy_trade.imaging import load_png
from mhxy_trade.layout import silver_rect
from mhxy_trade.model import Rect
from mhxy_trade.server import use_server
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import find_tooltip, text_mask

SHOTS = Path(__file__).resolve().parent.parent / "docs" / "reference" / "screenshots" / "changwan"


def shot(name: str):
    return load_png(SHOTS / name)


@pytest.fixture
def changwan():
    with use_server("changwan"):
        yield


def test_numbers_read_across_the_solid_and_striped_silver_boxes(changwan, tmp_path):
    """The own box is solid (177,184,200); the other box alternates two dark colours by row parity."""
    own = silver_rect("own").crop(shot("03-trade-both-confirmed.png"))
    other = silver_rect("other").crop(shot("02-trade-other-confirmed.png"))
    store = TemplateStore(tmp_path)
    enroll_sample(own, store, "silver", "50")
    assert set(store.glyphs("silver")) == {"5", "0"}
    assert read_number(own, "silver", store) == NumberRead("number", 50)
    # 0 was enrolled from the solid box's second glyph and must match the striped box's glyph mask.
    assert read_number(other, "silver", store) == NumberRead("number", 0)


def test_the_striped_box_glyph_is_identical_to_the_solid_one(changwan, tmp_path):
    from mhxy_trade.digits import glyph_matches, segment_glyphs

    own = silver_rect("own").crop(shot("03-trade-both-confirmed.png"))
    other = silver_rect("other").crop(shot("02-trade-other-confirmed.png"))
    zero_own = segment_glyphs(own)[1]
    zero_other = segment_glyphs(other)[0]
    assert glyph_matches(zero_other, zero_own)


def test_tooltip_is_found_below_the_slot(changwan):
    """05's tooltip is drawn below the other side's slot, with a flat RGB(187,187,187) frame."""
    frame = shot("05-trade-tooltip.png")
    assert find_tooltip(frame, 0) == Rect(115, 599, 341, 210)
    assert find_tooltip(frame, 1) is None
    assert find_tooltip(frame, 2) is None
    mask = text_mask(frame, Rect(115, 599, 341, 210))
    assert mask.any()
    assert not mask[:, :120].any()          # the icon column stays out


def test_aim_control_names_follow_the_current_server(changwan):
    from mhxy_trade.layout import cancel_button_rect, slot_rect
    from mhxy_trade.model import Rect
    from mhxy_trade.runner import _aim_control_name

    assert _aim_control_name(silver_rect("own")) == "己方银两框"
    assert _aim_control_name(cancel_button_rect()) == "取消按钮"
    assert _aim_control_name(Rect(0, 0, 10, 10)) == "控件"
    with use_server("time"):
        assert _aim_control_name(silver_rect("own")) == "己方银两框"
        assert _aim_control_name(Rect(369, 301, 108, 22)) == "控件"
