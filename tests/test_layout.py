import importlib.util
from pathlib import Path

import numpy as np
import pytest

from conftest import FIXTURE_CLIENT_ORIGIN
from mhxy_trade import layout
from mhxy_trade.assets import ASSET_NAMES, load_assets
from mhxy_trade.imaging import load_png
from mhxy_trade.layout import (CLIENT_SIZE, cancel_button_rect, checkbox_rect, dialog_rect, park_point, qty_rect,
                               silver_rect, slot_rect, summon_row_rect, tab_rect, title_band_rect,
                               tooltip_search_rect, trade_button_rect, view_probe_rect, warmup_point)
from mhxy_trade.model import Rect
from mhxy_trade.ui_state import trade_window_present

from helpers import center, close_to, crop_row, crop_slot, to_client

CLIENT_W, CLIENT_H = CLIENT_SIZE
# tooltip rectangles measured on screenshots 07, 08, 09 (screenshot coordinates, 1px border colour 248,252,248)
OBSERVED_TOOLTIPS = [Rect(6, 128, 314, 170), Rect(53, 126, 314, 170), Rect(129, 149, 314, 170)]


def _every_rect():
    for side in ("own", "other"):
        for i in range(3):
            yield f"slot {side} {i}", slot_rect(side, i)
            yield f"qty {side} {i}", qty_rect(side, i)
            yield f"row {side} {i}", summon_row_rect(side, i)
        yield f"silver {side}", silver_rect(side)
        for view in ("items", "summons"):
            yield f"checkbox {side} {view}", checkbox_rect(side, view)
    for view in ("items", "summons"):
        yield f"tab {view}", tab_rect(view)
        yield f"probe {view}", view_probe_rect(view)
    yield "trade", trade_button_rect()
    yield "cancel", cancel_button_rect()
    yield "title", title_band_rect()
    yield "dialog", dialog_rect()
    for i in range(3):
        yield f"tooltip search {i}", tooltip_search_rect(i)


def test_origin_has_a_single_source():
    assert FIXTURE_CLIENT_ORIGIN is layout.SCREENSHOT_CLIENT_ORIGIN


def test_verified_client_geometry():
    # The live probe proved the client area equals the reference screenshots exactly.
    assert layout.CLIENT_SIZE == (1036, 831)
    assert layout.SCREENSHOT_CLIENT_ORIGIN == (0, 0)


def test_to_client_subtracts_the_origin():
    ox, oy = layout.SCREENSHOT_CLIENT_ORIGIN
    assert to_client(Rect(124, 135, 52, 52)) == Rect(124 - ox, 135 - oy, 52, 52) == slot_rect("own", 0)


@pytest.mark.parametrize("name,rect", list(_every_rect()))
def test_every_rect_lies_inside_the_client_area(name, rect):
    assert rect.x >= 0 and rect.y >= 0 and rect.w > 0 and rect.h > 0, name
    assert rect.x + rect.w <= CLIENT_W and rect.y + rect.h <= CLIENT_H, name


def test_slot_geometry_matches_the_measured_grid():
    for side, top in (("own", 135), ("other", 331)):
        assert [slot_rect(side, i) for i in range(3)] == [
            to_client(Rect(x, top, 52, 52)) for x in (124, 180, 236)]
    assert qty_rect("other", 1) == to_client(Rect(180, 389, 52, 22))
    assert silver_rect("own") == to_client(Rect(220, 106, 102, 22))
    assert checkbox_rect("other", "summons") == to_client(Rect(329, 303, 22, 22))
    assert center(trade_button_rect()) == to_client(Rect(383, 390, 70, 23)).center()


def test_invalid_arguments_are_rejected():
    for bad in (lambda: slot_rect("own", 3), lambda: slot_rect("own", -1), lambda: slot_rect("both", 0),
                lambda: summon_row_rect("other", 3), lambda: checkbox_rect("own", "bag"), lambda: tab_rect("bag"),
                lambda: tooltip_search_rect(3), lambda: silver_rect("x"), lambda: view_probe_rect("bag")):
        with pytest.raises(ValueError):
            bad()


def test_empty_slot_asset_matches_every_empty_slot(fixture_frame):
    empty = load_assets().empty_slot
    f1 = fixture_frame(1)
    for side in ("own", "other"):
        for i in range(3):
            assert np.array_equal(crop_slot(f1, i, side), empty), (side, i)
    f2 = fixture_frame(2)
    assert not np.array_equal(crop_slot(f2, 0), empty)          # holds an item
    assert np.array_equal(crop_slot(f2, 1), empty) and np.array_equal(crop_slot(f2, 2), empty)


def test_empty_summon_row_matches_empty_rows_whatever_their_pixel_parity(fixture_frame):
    # row tops alternate odd/even; the game's striped dialog background must not leak into the crop
    empty = load_assets().empty_summon_row
    f6 = fixture_frame(6)
    assert len({summon_row_rect("own", i).y % 2 for i in range(3)}) == 2
    for i in range(3):
        assert np.array_equal(crop_row(f6, i, "own"), empty), i
        assert not np.array_equal(crop_row(f6, i, "other"), empty), i


def _intersects(a: Rect, b: Rect) -> bool:
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


def test_park_point_lies_inside_the_client_area():
    x, y = park_point()
    assert 0 <= x < CLIENT_W and 0 <= y < CLIENT_H


def test_park_point_neighbourhood_misses_every_detection_rect():
    # A 30x20 cursor neighbourhood around the parking point: the game draws its pointer there, so
    # none of it may overlap anything detection compares pixel for pixel.
    x, y = park_point()
    park = Rect(x - 15, y - 10, 30, 20)
    rects: list[tuple[str, Rect]] = [
        ("title band", title_band_rect()),
        ("trade button", trade_button_rect()),
        ("cancel button", cancel_button_rect()),
    ]
    for view in ("items", "summons"):
        rects.append((f"tab {view}", tab_rect(view)))
        for side in ("own", "other"):
            rects.append((f"checkbox {side} {view}", checkbox_rect(side, view)))
            for i in range(3):
                rects.append((f"slot {side} {i} {view}", slot_rect(side, i)))
                rects.append((f"qty {side} {i} {view}", qty_rect(side, i)))
                rects.append((f"row {side} {i} {view}", summon_row_rect(side, i)))
    for i in range(3):
        rects.append((f"tooltip search {i}", tooltip_search_rect(i)))
    for name, rect in rects:
        assert not _intersects(park, rect), name


def test_cursor_parked_at_park_point_cannot_break_window_detection(fixture_frame):
    base = fixture_frame(1)
    x, y = park_point()
    frame = base.copy()
    # The game's pointer is a small pixel patch (27x14 in the live diagnostic).  Paste one at the
    # parked point: the window must still be detected.  Parking on the title band used to put that
    # patch inside the title-band template.
    cursor = np.full((14, 27, 3), (255, 0, 255), dtype=np.uint8)
    frame[y - 7:y + 7, x - 13:x + 14] = cursor
    assert not np.array_equal(frame, base)
    assert trade_window_present(frame)


def test_warmup_point_is_away_from_every_ui_panel():
    # Panel bounds measured on fixture 01 (client coordinates).  The point must hit none of them:
    # the trade dialog, the left-side panels, the right icon column + quest tracker, the round
    # bottom-right button, the bottom chat panel and the bottom hotbar.
    x, y = warmup_point()
    panels = [
        dialog_rect(),
        Rect(0, 40, 107, 230),        # left-side (bag/activity) panels
        Rect(850, 40, 186, 280),      # right icon column and quest tracker
        Rect(960, 690, 76, 70),       # round bottom-right button
        Rect(0, 648, CLIENT_W, 107),  # bottom chat panel
        Rect(0, 755, CLIENT_W, 76),   # bottom hotbar
    ]
    for panel in panels:
        assert not (panel.x <= x < panel.x + panel.w and panel.y <= y < panel.y + panel.h), panel


def test_warmup_point_lies_on_scene_pixels_in_fixture_01(fixture_frame):
    # Fixture 01 is the client area exactly; (900, 580) is grass: its 11x11 neighbourhood has many
    # distinct colours (scene texture), unlike a flat UI panel.
    f1 = fixture_frame(1)
    x, y = warmup_point()
    patch = f1[y - 5:y + 6, x - 5:x + 6].reshape(-1, 3)
    assert len(np.unique(patch, axis=0)) >= 16
    assert tuple(int(c) for c in f1[y, x]) == (102, 147, 50)


def test_neutral_rect_is_static_clear_and_big_enough(fixture_frame):
    # The aimed defocus click needs a target the tip can sit well inside (a 1x1 point cannot take the
    # 3 px margin): a flat strip of the dialog that no control, tooltip or probe touches.
    rect = layout.neutral_rect()
    assert rect.w >= 12 and rect.h >= 12
    first = rect.crop(fixture_frame(1))
    for n in range(2, 7):
        assert np.array_equal(rect.crop(fixture_frame(n)), first), n
    dialog = dialog_rect()
    assert dialog.x <= rect.x and rect.x + rect.w <= dialog.x + dialog.w
    assert dialog.y <= rect.y and rect.y + rect.h <= dialog.y + dialog.h
    for name, other in _every_rect():
        if name != "dialog":
            assert not _intersects(rect, other), name


def test_neutral_point_is_static_and_clear_of_every_control(fixture_frame):
    # The defocus click must land on a static, non-interactive spot inside the trade dialog, clear
    # of every control (including the tooltip search rectangles) so it can never hit anything.
    x, y = layout.neutral_point()
    dialog = dialog_rect()
    assert dialog.x <= x < dialog.x + dialog.w and dialog.y <= y < dialog.y + dialog.h
    rects: list[tuple[str, Rect]] = [("trade", trade_button_rect()),
                                     ("cancel", cancel_button_rect())]
    for view in ("items", "summons"):
        rects.append((f"tab {view}", tab_rect(view)))
        rects.append((f"probe {view}", view_probe_rect(view)))
        for side in ("own", "other"):
            rects.append((f"silver {side}", silver_rect(side)))
            rects.append((f"checkbox {side} {view}", checkbox_rect(side, view)))
            for i in range(3):
                rects.append((f"slot {side} {i}", slot_rect(side, i)))
                rects.append((f"qty {side} {i}", qty_rect(side, i)))
    for i in range(3):
        rects.append((f"tooltip search {i}", tooltip_search_rect(i)))
    for name, rect in rects:
        assert not (rect.x <= x < rect.x + rect.w and rect.y <= y < rect.y + rect.h), name
    # Fixture 01 and the other items-view fixtures show the same plain dialog background there.
    base = fixture_frame(1)
    for n in (2, 3, 4, 5):
        assert np.array_equal(base[y - 2:y + 3, x - 2:x + 3],
                              fixture_frame(n)[y - 2:y + 3, x - 2:x + 3]), n
    patch = base[y - 2:y + 3, x - 2:x + 3].reshape(-1, 3)
    assert len(np.unique(patch, axis=0)) <= 4  # a flat, unchanging dialog surface, not a control


def test_tooltip_search_rect_covers_every_observed_tooltip():
    for slot, observed in enumerate(OBSERVED_TOOLTIPS):
        search = tooltip_search_rect(slot)
        o = to_client(observed)
        assert search.x <= o.x and search.y <= o.y, slot
        assert o.x + o.w <= search.x + search.w and o.y + o.h <= search.y + search.h, slot


def test_tooltip_search_rect_is_generous_but_sensible():
    for slot in range(3):
        search = tooltip_search_rect(slot)
        top_of_slot = slot_rect("other", slot).y
        assert search.y + search.h <= top_of_slot                    # tooltips sit above the hovered slot
        assert search.y >= title_band_rect().y + title_band_rect().h  # never swallows the title band
        assert search.w <= 400 and search.h <= 260                   # not "the whole screen"


def test_close_to_compares_each_component():
    assert close_to(Rect(10, 10, 100, 50), Rect(13, 8, 98, 52), tol=3)
    assert not close_to(Rect(10, 10, 100, 50), Rect(10, 10, 104, 50), tol=3)


def _load_make_assets():
    path = Path(__file__).resolve().parent.parent / "tools" / "make_assets.py"
    spec = importlib.util.spec_from_file_location("make_assets", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_make_assets_regenerates_the_committed_assets_exactly(tmp_path):
    module = _load_make_assets()
    module.write_assets(tmp_path)
    assert sorted(p.name for p in tmp_path.glob("*.png")) == sorted(f"{n}.png" for n in ASSET_NAMES)
    committed = Path(module.ASSET_DIR)
    for name in ASSET_NAMES:
        assert np.array_equal(load_png(tmp_path / f"{name}.png"), load_png(committed / f"{name}.png")), name


def test_assets_have_the_layout_sizes():
    a = load_assets()
    assert a.title_band.shape[:2] == (title_band_rect().h, title_band_rect().w)
    assert a.empty_slot.shape[:2] == (52, 52)
    assert a.empty_summon_row.shape[:2] == (summon_row_rect("own", 0).h, summon_row_rect("own", 0).w)
    assert a.items_layout.shape[:2] == (view_probe_rect("items").h, view_probe_rect("items").w)
    assert a.summons_layout.shape[:2] == (view_probe_rect("summons").h, view_probe_rect("summons").w)
    for box in (a.checkbox_checked, a.checkbox_unchecked, a.checkbox_unchecked_other):
        assert box.shape[:2] == (22, 22)
    assert not np.array_equal(a.checkbox_unchecked, a.checkbox_unchecked_other)   # the two sides draw "off" differently
    assert a.trade_button_enabled.shape[:2] == (trade_button_rect().h, trade_button_rect().w)
    assert a.trade_button_disabled.shape[:2] == (trade_button_rect().h, trade_button_rect().w)
    assert not np.array_equal(a.trade_button_enabled, a.trade_button_disabled)   # enabled vs grey are different states
    # the game's own cursor sprite (the top-left corner of the template is the click hot spot)
    assert a.cursor_sprite.shape == (27, 27, 3)
    assert a.cursor_sprite_mask.shape == (27, 27, 3)
    assert set(np.unique(a.cursor_sprite_mask).tolist()) == {0, 255}
    assert int((a.cursor_sprite_mask[:, :, 0] == 255).sum()) == 375
    # over a text field the game swaps the arrow for an I-beam: 5x22, only its opaque cyan pixels are used
    assert a.cursor_ibeam.shape == (22, 5, 3)
    assert a.cursor_ibeam_mask.shape == (22, 5, 3)
    assert set(np.unique(a.cursor_ibeam_mask).tolist()) == {0, 255}
    assert int((a.cursor_ibeam_mask[:, :, 0] == 255).sum()) == 30
