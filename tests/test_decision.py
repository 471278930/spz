from dataclasses import replace

import pytest

from mhxy_trade.config import Config
from mhxy_trade.decision import Reason, decide
from mhxy_trade.model import Decision, ItemSlot, SummonSlot, TradeReading
from mhxy_trade.pricebook import PriceBook

# Same illustrative table as tests/test_pricebook.py.
GOOD = (
    "类别,名称,识别方式,变体,单价\n"
    "物品,材料甲,图标,,1000\n"
    "物品,魔兽要诀,悬停,技能甲,2000\n"
    "物品,魔兽要诀,悬停,技能乙,3000\n"
    "召唤兽,召唤兽甲,名称,,4000\n"
)


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "pricebook.csv"
    path.write_text(GOOD, encoding="utf-8")
    return PriceBook.load(path)


def item(i, name, qty, variant=None, state="known"):
    return ItemSlot(i, state, name, variant, qty)


EMPTY3 = tuple(ItemSlot(i, "empty") for i in range(3))
SEMPTY3 = tuple(SummonSlot(i, "empty") for i in range(3))
CFG = Config(mode="observe", max_total=None, max_silver_digits=None)


def reading(items=EMPTY3, summons=SEMPTY3, other_silver=0):
    return TradeReading(items, summons, other_silver)


def test_total_items_and_summons(book):
    r = reading(
        (item(0, "材料甲", 3), item(1, "魔兽要诀", 1, "技能甲"), EMPTY3[2]),
        (SummonSlot(0, "known", "召唤兽甲"), SummonSlot(1, "known", "召唤兽甲"), SEMPTY3[2]),
    )
    assert decide(r, book, CFG) == Decision(True, 3 * 1000 + 2000 + 2 * 4000, ())


def test_same_item_in_two_slots_is_summed(book):
    r = reading((item(0, "材料甲", 2), item(1, "材料甲", 5), EMPTY3[2]))
    assert decide(r, book, CFG).total == 7000


def test_hover_item_uses_variant_price(book):
    r = reading((item(0, "魔兽要诀", 2, "技能乙"), EMPTY3[1], EMPTY3[2]))
    assert decide(r, book, CFG) == Decision(True, 6000, ())


@pytest.mark.parametrize("slot,reason", [
    (ItemSlot(0, "unknown", note="x"), Reason.UNKNOWN_ITEM),
    (ItemSlot(0, "known"), Reason.UNKNOWN_ITEM),          # known state but no name
    (item(0, "没录价", 1), Reason.NOT_IN_TABLE),
    (item(0, "魔兽要诀", 1, None), Reason.VARIANT_NOT_LISTED),
    (item(0, "魔兽要诀", 1, "技能丙"), Reason.VARIANT_NOT_LISTED),
    (item(0, "材料甲", None), Reason.QTY_UNREADABLE),
    (item(0, "材料甲", 0), Reason.QTY_UNREADABLE),
    (item(0, "材料甲", -2), Reason.QTY_UNREADABLE),
    (item(0, "材料甲", 3, "不该有的变体"), Reason.UNKNOWN_ITEM),  # icon item must have no variant
])
def test_item_rejections(book, slot, reason):
    d = decide(reading((slot, EMPTY3[1], EMPTY3[2])), book, CFG)
    assert not d.accept and reason in d.reasons and d.total is None


def test_unknown_summon_rejected(book):
    r = reading(summons=(SummonSlot(0, "unknown"), SEMPTY3[1], SEMPTY3[2]))
    assert Reason.UNKNOWN_SUMMON in decide(r, book, CFG).reasons


def test_summon_not_in_table_rejected(book):
    r = reading(summons=(SummonSlot(0, "known", "没录价的兽"), SEMPTY3[1], SEMPTY3[2]))
    assert Reason.NOT_IN_TABLE in decide(r, book, CFG).reasons


def test_known_summon_without_name_rejected(book):
    r = reading(summons=(SummonSlot(0, "known"), SEMPTY3[1], SEMPTY3[2]))
    assert Reason.UNKNOWN_SUMMON in decide(r, book, CFG).reasons


def test_other_silver_must_be_zero_and_readable(book):
    ok = (item(0, "材料甲", 1), EMPTY3[1], EMPTY3[2])
    assert Reason.OTHER_PAYS in decide(reading(ok, other_silver=50), book, CFG).reasons
    assert Reason.OTHER_PAYS in decide(reading(ok, other_silver=-1), book, CFG).reasons
    assert Reason.OTHER_SILVER_UNREADABLE in decide(reading(ok, other_silver=None), book, CFG).reasons


def test_empty_trade_rejected(book):
    reasons = decide(reading(), book, CFG).reasons
    assert Reason.EMPTY_TRADE in reasons
    assert Reason.ZERO_TOTAL in reasons


def test_cap_and_digit_limits(book):
    r = reading((item(0, "材料甲", 10), EMPTY3[1], EMPTY3[2]))  # 总价 10000
    assert decide(r, book, replace(CFG, max_total=10000)).accept
    assert Reason.OVER_CAP in decide(r, book, replace(CFG, max_total=9999)).reasons
    assert decide(r, book, replace(CFG, max_silver_digits=5)).accept
    assert Reason.DIGITS_OVERFLOW in decide(r, book, replace(CFG, max_silver_digits=4)).reasons


def test_cap_and_digit_limits_are_collected_together(book):
    r = reading((item(0, "材料甲", 10), EMPTY3[1], EMPTY3[2]))
    reasons = decide(r, book, replace(CFG, max_total=1, max_silver_digits=1)).reasons
    assert Reason.OVER_CAP in reasons and Reason.DIGITS_OVERFLOW in reasons


def test_none_caps_skip_checks(book):
    r = reading((item(0, "材料甲", 999999), EMPTY3[1], EMPTY3[2]))
    assert decide(r, book, CFG).accept


def test_all_reasons_are_collected_not_just_the_first(book):
    r = TradeReading(
        (ItemSlot(0, "unknown"), item(1, "没录价", 1), EMPTY3[2]),
        (SummonSlot(0, "unknown"), SummonSlot(1, "known", "没录价的兽"), SEMPTY3[2]),
        None,
    )
    reasons = decide(r, book, CFG).reasons
    assert {
        Reason.UNKNOWN_ITEM,
        Reason.NOT_IN_TABLE,
        Reason.UNKNOWN_SUMMON,
        Reason.OTHER_SILVER_UNREADABLE,
    } <= set(reasons)


def test_reason_values_equal_their_names():
    assert all(reason.value == reason.name for reason in Reason)
    assert Reason.UNKNOWN_ITEM == "UNKNOWN_ITEM"
    assert str(Reason.UNKNOWN_ITEM) == "UNKNOWN_ITEM"


def test_rejection_total_is_none_accept_total_is_sum(book):
    good = decide(reading((item(0, "材料甲", 2), EMPTY3[1], EMPTY3[2])), book, CFG)
    assert good.accept and good.total == 2000 and good.reasons == ()
    bad = decide(reading((item(0, "材料甲", 2), EMPTY3[1], EMPTY3[2]), other_silver=1), book, CFG)
    assert not bad.accept and bad.total is None
    assert all(type(reason) is str for reason in bad.reasons)  # serialisable as plain strings
