"""The probe must measure exactly the regions the program itself uses at run time."""

import numpy as np

from mhxy_trade import layout
from tools import probe


def test_probe_regions_are_the_layout_regions():
    assert probe.REGIONS == {
        "title_band": layout.title_band_rect(),
        "btn_items": layout.tab_rect("items"),
        "btn_summons": layout.tab_rect("summons"),
        "btn_trade": layout.trade_button_rect(),
        "btn_cancel": layout.cancel_button_rect(),
    }


def test_probe_keeps_the_four_non_trade_regions_strict():
    assert probe.STRICT_REGIONS == {
        "title_band": layout.title_band_rect(),
        "btn_items": layout.tab_rect("items"),
        "btn_summons": layout.tab_rect("summons"),
        "btn_cancel": layout.cancel_button_rect(),
    }
    assert probe.TRADE_BUTTON_REGION == layout.trade_button_rect()
    assert set(probe.REGIONS) == set(probe.STRICT_REGIONS) | {"btn_trade"}


def test_probe_trade_button_accepts_either_variant(fixture_frame):
    r = layout.trade_button_rect()
    state, hit, diffs = probe.observe_trade_button(fixture_frame(1), (0, 0))
    assert state == "disabled" and hit == (r.x, r.y) and diffs["disabled"] == 0

    state, hit, diffs = probe.observe_trade_button(fixture_frame(4), (0, 0))
    assert state == "enabled" and hit == (r.x, r.y) and diffs["enabled"] == 0

    blank = np.zeros_like(fixture_frame(1))
    state, hit, _ = probe.observe_trade_button(blank, (0, 0))
    assert state == "unknown" and hit is None
