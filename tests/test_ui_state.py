import numpy as np
import pytest

from mhxy_trade.assets import load_assets
from mhxy_trade.layout import checkbox_rect, title_band_rect, trade_button_rect, view_probe_rect
from mhxy_trade.ui_state import (checkbox_state, detect_view, trade_button_state,
                                 trade_window_present)

from helpers import blank


@pytest.mark.parametrize("n", range(1, 10))
def test_window_present_on_all_fixtures(fixture_frame, n):
    assert trade_window_present(fixture_frame(n))


def test_window_absent_when_blanked(fixture_frame):
    assert not trade_window_present(blank(fixture_frame(1)))


def test_window_absent_when_one_title_pixel_differs(fixture_frame):
    f = fixture_frame(1).copy()
    r = title_band_rect()
    f[r.y + 5, r.x + 7] ^= 1
    assert not trade_window_present(f)


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 7, 8, 9])
def test_item_view(fixture_frame, n):
    assert detect_view(fixture_frame(n)) == "items"


def test_summon_view(fixture_frame):
    assert detect_view(fixture_frame(6)) == "summons"


def test_view_unknown_when_window_blanked(fixture_frame):
    with pytest.raises(ValueError, match="unknown view"):
        detect_view(blank(fixture_frame(1)))


@pytest.mark.parametrize("view_of,probe", [(1, "items"), (6, "summons")])
def test_view_unknown_when_probe_pixel_differs(fixture_frame, view_of, probe):
    f = fixture_frame(view_of).copy()
    r = view_probe_rect(probe)
    f[r.y + r.h // 2, r.x + r.w // 2] ^= 1
    with pytest.raises(ValueError, match="unknown view"):
        detect_view(f)


@pytest.mark.parametrize("n,own,other,view", [
    (1, "unchecked", "unchecked", "items"), (2, "unchecked", "checked", "items"),
    (3, "unchecked", "checked", "items"),   (4, "checked", "checked", "items"),
    (5, "unchecked", "checked", "items"),   (6, "unchecked", "checked", "summons")])
def test_checkbox_states(fixture_frame, n, own, other, view):
    f = fixture_frame(n)
    assert checkbox_state(f, "own", view) == own and checkbox_state(f, "other", view) == other


def test_checkbox_unknown_when_covered(fixture_frame):
    assert checkbox_state(fixture_frame(7), "own", "items") == "unknown"   # 07 的提示框盖住了己方确认框


@pytest.mark.parametrize("n", [7, 8, 9])
def test_tooltip_frames_other_checkbox_still_readable_own_unknown(fixture_frame, n):
    f = fixture_frame(n)
    assert checkbox_state(f, "other", "items") == "checked"
    assert checkbox_state(f, "own", "items") == "unknown"


def test_checkbox_unknown_when_blanked_or_one_pixel_off(fixture_frame):
    assert checkbox_state(blank(fixture_frame(4)), "own", "items") == "unknown"
    f = fixture_frame(4).copy()
    r = checkbox_rect("other", "items")
    f[r.y + 11, r.x + 11] ^= 1
    assert checkbox_state(f, "other", "items") == "unknown"
    assert checkbox_state(fixture_frame(4), "other", "items") == "checked"


def test_checkbox_state_depends_on_view_position(fixture_frame):
    # the summons-view box is not where the items-view box is: reading the wrong view gives "unknown", not a guess
    assert checkbox_state(fixture_frame(6), "other", "items") == "unknown"
    assert checkbox_state(fixture_frame(2), "other", "summons") == "unknown"


@pytest.mark.parametrize("n,expected", [
    (1, "disabled"),   # empty window: grey 交易
    (2, "disabled"),   # other confirmed, our side not yet
    (3, "disabled"),   # our silver typed, not confirmed
    (4, "enabled"),    # both sides confirmed: dark red 交易
])
def test_trade_button_states(fixture_frame, n, expected):
    assert trade_button_state(fixture_frame(n)) == expected


def test_trade_button_assets_are_exact_reference_crops(fixture_frame):
    assets = load_assets()
    assert np.array_equal(assets.trade_button_enabled, trade_button_rect().crop(fixture_frame(4)))
    assert np.array_equal(assets.trade_button_disabled, trade_button_rect().crop(fixture_frame(1)))


def test_trade_button_unknown_when_covered_or_blanked(fixture_frame):
    assert trade_button_state(blank(fixture_frame(4))) == "unknown"
    f = fixture_frame(4).copy()
    r = trade_button_rect()
    f[r.y + r.h // 2, r.x + r.w // 2] ^= 1
    assert trade_button_state(f) == "unknown"


def test_the_game_cursor_drawn_over_the_title_band_does_not_make_the_window_look_closed(fixture_frame):
    from tests.helpers import paint_cursor
    frame = fixture_frame(1)
    assert trade_window_present(frame)
    paint_cursor(frame, (428, 84))
    assert trade_window_present(frame)


def test_a_title_band_covered_by_something_else_is_still_absent(fixture_frame):
    from mhxy_trade.layout import title_band_rect
    frame = fixture_frame(1)
    r = title_band_rect()
    frame[r.y:r.y + 10, r.x + 100:r.x + 140] = 0           # a 40x10 block: not the 27x27 cursor
    assert not trade_window_present(frame)
