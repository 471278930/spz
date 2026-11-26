"""The probe must measure exactly the regions the program itself uses at run time."""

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
