import pytest

from mhxy_trade.digits import NumberRead, enroll_sample, read_number
from mhxy_trade.layout import slot_rect, tab_rect
from mhxy_trade.pricebook import PriceBook
from mhxy_trade.reader import ReadError, TradeReader
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import find_tooltip, text_mask, variant_signature
from tests.fakes import CFG, FakeClock, ScriptedGame, three_item_base
from tests.helpers import center, crop_qty, crop_row, crop_silver, crop_slot


@pytest.fixture
def enrolled(tmp_path, fixture_frame):
    """A store enrolled from the reference screenshots, plus the matching price table.

    The store lives in a sub-directory so a test can build its own (empty) TemplateStore at tmp_path.
    """
    store = TemplateStore(tmp_path / "enrolled")
    # Icons: cut from slots that are NOT hovered in their source screenshot (the hovered slot's pixels are
    # changed by the highlight and the mouse pointer). Fixture 07 hovers slot 0, 08 slot 1, 09 slot 2.
    store.add_icon("魔兽要诀", crop_slot(fixture_frame(8), 0))
    store.add_icon("九眼天珠", crop_slot(fixture_frame(9), 1))
    store.add_icon("精魄灵石", crop_slot(fixture_frame(8), 2))
    f7 = fixture_frame(7)
    store.add_variant("魔兽要诀", "神佑复生",
                      variant_signature(text_mask(f7, find_tooltip(f7, 0))))
    enroll_sample(store, "qty", "1", crop_qty(fixture_frame(2), "other", 0))
    enroll_sample(store, "silver", "0", crop_silver(fixture_frame(2), "other"))
    for i, name in enumerate(["大海龟", "树怪", "赌徒"]):
        store.add_summon(name, crop_row(fixture_frame(6), i))

    csv_path = tmp_path / "prices.csv"
    csv_path.write_text(
        "类别,名称,识别方式,变体,单价\n"
        "物品,魔兽要诀,悬停,神佑复生,2000\n"
        "物品,材料甲,图标,,1000\n",
        encoding="utf-8",
    )
    return store, PriceBook.load(csv_path)


@pytest.fixture
def base3(fixture_frame):
    """Fixture 01 (empty trade window) with three un-hovered other-side item cells, their "1" quantity
    boxes and the other side's ticked box pasted in. Only 魔兽要诀 is listed as 悬停."""
    return three_item_base(fixture_frame)


def test_three_items_only_hovers_the_hover_item(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6),
                         hover={0: fixture_frame(7)})
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert r.items[0].variant == "神佑复生" and r.items[1].variant is None
    assert [s.qty for s in r.items] == [1, 1, 1] and r.other_silver == 0
    moves = [a for a in game.actions if a[0] == "move"]
    assert (("move", *center(slot_rect("other", 0))) in game.actions) and not any(
        a for a in moves if a[1:] == center(slot_rect("other", 1)))
    assert [a for a in game.actions if a[0] == "click"] == [
        ("click", *center(tab_rect("summons"))), ("click", *center(tab_rect("items")))]
    assert game.stray_clicks == []


def test_summons_only_trade(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert all(s.state == "empty" for s in r.items)
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]


def test_starts_in_summons_view(enrolled, fixture_frame):
    game = ScriptedGame()
    game.start_in("summons")
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert game.actions[0] == ("click", *center(tab_rect("items")))


def test_tooltip_that_never_disappears_aborts(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.ignore_move_away = True
    game.set_view_frames(items=base3, summons=fixture_frame(6),
                         hover={0: fixture_frame(7)})
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, FakeClock()).read()


def test_cursor_over_slot_marks_unknown_not_wrong(enrolled, fixture_frame):
    # Fixture 07 has the cursor and hover highlight on the first other-side slot.
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(7), summons=fixture_frame(6))
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert r.items[0].state == "unknown" and "item0" in r.unknown_crops


def test_unreadable_quantity_makes_slot_unknown(tmp_path, enrolled, fixture_frame):
    _, book = enrolled
    store = TemplateStore(tmp_path)  # icon only: no digit templates at all
    store.add_icon("精魄灵石", crop_slot(fixture_frame(2), 0))
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(2), summons=fixture_frame(6))
    r = TradeReader(game, store, book, CFG, FakeClock()).read()
    assert r.items[0].state == "unknown" and r.items[0].qty is None  # never 1


def test_tooltip_that_never_appears_marks_slot_unknown(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={})
    clock = FakeClock()
    r = TradeReader(game, *enrolled, CFG, clock).read()
    assert r.items[0].state == "unknown" and clock.now() >= CFG.step_timeout_s


def test_window_lost_aborts(enrolled, fixture_frame):
    game = ScriptedGame()
    game.window_lost_after(2)
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    with pytest.raises(ReadError):
        TradeReader(game, *enrolled, CFG, FakeClock()).read()


def test_scripted_game_renders_typed_silver(tmp_path, fixture_frame):
    # Locks in the fake's type_digits behaviour that Task 10 will rely on.
    store = TemplateStore(tmp_path)
    enroll_sample(store, "silver", "100", crop_silver(fixture_frame(4), "own"))
    game = ScriptedGame(silver_glyphs=store.glyphs("silver"))
    game.set_view_frames(items=fixture_frame(1), summons=fixture_frame(6))
    game.type_digits("100")
    assert read_number(crop_silver(game.capture(), "own"), "silver", store) == NumberRead("number", 100)
    assert game.actions[-1] == ("type", "100")
