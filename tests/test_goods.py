"""goods.json: the operator-edited catalogue, its price-table export and the cumulative quota."""
import json

import pytest

from mhxy_trade.config import Config
from mhxy_trade.decision import Reason, decide
from mhxy_trade.goods import (DEFAULT_GROUP, Good, GoodsError, GoodsStore, build_shout_text,
                              format_price_w, parse_wan_to_silver, silver_to_wan_number,
                              silver_to_wan_str)
from mhxy_trade.model import ItemSlot, SummonSlot, TradeReading
from mhxy_trade.pricebook import PriceBook

EMPTY3 = tuple(ItemSlot(i, "empty") for i in range(3))
NO_SUMMONS = tuple(SummonSlot(i, "empty") for i in range(3))
CFG = Config(mode="observe", max_total=None, max_silver_digits=None)


def reading(items=(), summons=()):
    its = list(items) + [ItemSlot(i, "empty") for i in range(len(items), 3)]
    sms = list(summons) + [SummonSlot(i, "empty") for i in range(len(summons), 3)]
    return TradeReading(tuple(its), tuple(sms), 0)


def store(tmp_path, *goods):
    s = GoodsStore(tmp_path / "goods.json")
    for g in goods:
        s.upsert(g)
    return s


BUN = Good("物品", "包子", "图标", "", 100, target=10)
BOOK = Good("物品", "魔兽要诀", "悬停", "否定信仰", 10000, match="ocr", target=0)
TURTLE = Good("召唤兽", "大海龟", "名称", "", 200, target=2)


def test_goods_round_trip_through_the_file(tmp_path):
    s = store(tmp_path, BUN, BOOK, TURTLE)
    s.save()
    again = GoodsStore(tmp_path / "goods.json")
    assert [g.key for g in again.goods()] == [g.key for g in s.goods()]
    assert again.get("物品", "魔兽要诀", "否定信仰").match == "ocr"
    assert json.loads((tmp_path / "goods.json").read_text(encoding="utf-8"))["version"] == 1


def test_exported_price_csv_loads_as_a_price_book(tmp_path):
    s = store(tmp_path, BUN, BOOK, TURTLE)
    csv_path = s.export_price_csv(tmp_path / "price.csv")
    book = PriceBook.load(csv_path)
    assert book.item_price("包子") == 100 and book.item_price("魔兽要诀", "否定信仰") == 10000
    assert book.summon_price("大海龟") == 200 and book.variants("魔兽要诀") == ["否定信仰"]


def test_the_catalogue_can_be_built_from_an_existing_price_csv(tmp_path):
    (tmp_path / "price.csv").write_text(
        "类别,名称,识别方式,变体,单价\n物品,包子,图标,,100\n物品,魔兽要诀,悬停,否定信仰,10000\n"
        "召唤兽,大海龟,名称,,200\n", encoding="utf-8")
    s = GoodsStore.from_price_csv(tmp_path / "goods.json", tmp_path / "price.csv")
    assert s.get("物品", "魔兽要诀", "否定信仰").mode == "悬停" and s.get("物品", "魔兽要诀", "否定信仰").match == "ocr"
    assert s.get("物品", "包子", "").target == 0


@pytest.mark.parametrize("bad", [
    Good("物品", "", "图标", "", 100),
    Good("物品", "包子", "图标", "变体", 100),
    Good("物品", "魔兽要诀", "悬停", "", 100),
    Good("召唤兽", "大海龟", "图标", "", 100),
    Good("物品", "包子", "图标", "", 0),
    Good("物品", "包子", "图标", "", 100, target=-1),
    Good("物品", "魔兽要诀", "悬停", "甲", 100, match="x"),
    Good("物品", "包子", "名称", "", 100),
])
def test_invalid_goods_are_refused(tmp_path, bad):
    with pytest.raises(GoodsError):
        store(tmp_path).upsert(bad)


def test_one_name_cannot_be_both_icon_and_hover(tmp_path):
    s = store(tmp_path, Good("物品", "魔兽要诀", "悬停", "甲", 1, match="ocr"))
    with pytest.raises(GoodsError):
        s.upsert(Good("物品", "魔兽要诀", "图标", "", 1))


def test_quota_full_rejects_the_whole_trade(tmp_path):
    s = store(tmp_path, BUN)
    s.get("物品", "包子", "").collected = 10
    r = reading([ItemSlot(0, "known", "包子", None, 3)])
    d = decide(r, PriceBook(s.price_rows()), CFG, goods=s)
    assert not d.accept and "QUOTA_FULL" in d.reasons


def test_a_trade_that_overshoots_the_target_is_still_accepted_once(tmp_path):
    s = store(tmp_path, BUN)
    s.get("物品", "包子", "").collected = 8
    r = reading([ItemSlot(0, "known", "包子", None, 5)])          # 13 > 10 but 8 < 10
    d = decide(r, PriceBook(s.price_rows()), CFG, goods=s)
    assert d.accept and d.total == 500
    s.record(r)
    assert s.get("物品", "包子", "").collected == 13
    assert "QUOTA_FULL" in decide(r, PriceBook(s.price_rows()), CFG, goods=s).reasons


def test_target_zero_means_unlimited(tmp_path):
    s = store(tmp_path, BOOK)
    s.get("物品", "魔兽要诀", "否定信仰").collected = 10 ** 6
    r = reading([ItemSlot(0, "known", "魔兽要诀", "否定信仰", 1)])
    assert decide(r, PriceBook(s.price_rows()), CFG, goods=s).accept


def test_summons_count_one_each_and_every_listed_line_is_checked(tmp_path):
    s = store(tmp_path, BUN, TURTLE)
    r = reading([ItemSlot(0, "known", "包子", None, 1)], [SummonSlot(0, "known", "大海龟"), SummonSlot(1, "known", "大海龟")])
    assert decide(r, PriceBook(s.price_rows()), CFG, goods=s).accept
    s.record(r)
    assert s.get("召唤兽", "大海龟", "").collected == 2 and s.get("物品", "包子", "").collected == 1
    r2 = reading([ItemSlot(0, "known", "包子", None, 1)], [SummonSlot(0, "known", "大海龟")])
    assert decide(r2, PriceBook(s.price_rows()), CFG, goods=s).reasons == ("QUOTA_FULL",)


def test_recording_is_saved_atomically_to_disk(tmp_path):
    s = store(tmp_path, BUN)
    s.save()
    s.record(reading([ItemSlot(0, "known", "包子", None, 4)]))
    assert GoodsStore(tmp_path / "goods.json").get("物品", "包子", "").collected == 4
    assert not list(tmp_path.glob("*.tmp"))


def test_new_fields_round_trip_and_old_goods_json_stays_compatible(tmp_path):
    legacy = {
        "version": 1,
        "goods": [{
            "category": "物品",
            "name": "包子",
            "mode": "图标",
            "variant": "",
            "price": 100,
            "target": 0,
            "collected": 2,
            "match": "",
        }],
    }
    path = tmp_path / "goods.json"
    path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    s = GoodsStore(path)
    bun = s.get("物品", "包子", "")
    assert bun.group == "" and bun.display_group == DEFAULT_GROUP
    assert bun.alias == "" and bun.display_alias == "包子"
    assert bun.use_group_text is False and bun.enabled is True

    s.upsert(Good("物品", "超级金柳露", "图标", "", 30000, group="消耗品", alias="C66",
                  use_group_text=True, enabled=False))
    s.save()
    again = GoodsStore(path)
    c66 = again.get("物品", "超级金柳露", "")
    assert c66.group == "消耗品" and c66.alias == "C66"
    assert c66.use_group_text is True and c66.enabled is False


def test_use_group_text_requires_a_non_empty_group(tmp_path):
    with pytest.raises(GoodsError, match="货物分类"):
        store(tmp_path).upsert(Good("物品", "包子", "图标", "", 100, group="  ", use_group_text=True))


def test_enabled_toggles_filter_active_book_and_decide_rejects_disabled(tmp_path):
    s = store(
        tmp_path,
        Good("物品", "包子", "图标", "", 100, group="药品"),
        Good("物品", "飞行符", "图标", "", 500, group="药品"),
        Good("召唤兽", "大海龟", "名称", "", 200, group="宝宝"),
    )
    s.set_group_enabled("药品", False)
    assert [g.name for g in s.active_goods()] == ["大海龟"]
    assert s.active_price_book().item_price("包子") is None

    # Even if a caller checks against the full price book, decide(..., goods=s) rejects disabled goods.
    d_item = decide(reading([ItemSlot(0, "known", "包子", None, 1)]), s.price_book(), CFG, goods=s)
    assert not d_item.accept and Reason.DISABLED in d_item.reasons

    s.set_enabled("召唤兽", "大海龟", "", False)
    d_summon = decide(reading(summons=[SummonSlot(0, "known", "大海龟")]), s.price_book(), CFG, goods=s)
    assert not d_summon.accept and Reason.DISABLED in d_summon.reasons

    s.set_all_enabled(True)
    assert len(s.active_goods()) == 3


def test_format_price_w():
    assert format_price_w(30000) == "3W"
    assert format_price_w(35000) == "3.5W"
    assert format_price_w(12500) == "1.25W"
    assert format_price_w(500) == "500"


def test_wan_price_conversions_and_validation():
    assert silver_to_wan_str(30000) == "3"
    assert silver_to_wan_str(35000) == "3.5"
    assert silver_to_wan_str(12500) == "1.25"
    assert silver_to_wan_str(500) == "0.05"
    assert silver_to_wan_str(1) == "0.0001"
    assert silver_to_wan_number(30000) == 3 and type(silver_to_wan_number(30000)) is int
    assert silver_to_wan_number(35000) == 3.5

    assert parse_wan_to_silver(3) == 30000
    assert parse_wan_to_silver(3.5) == 35000
    assert parse_wan_to_silver("0.05") == 500
    assert parse_wan_to_silver("0.025") == 250
    assert parse_wan_to_silver("0.0001") == 1
    assert parse_wan_to_silver("3.5万") == 35000
    assert parse_wan_to_silver("2.5W") == 25000
    # IEEE-754 formula artifact from Excel (e.g. =0.1+0.2) resolves cleanly to exact silver
    assert parse_wan_to_silver(0.1 + 0.2) == 3000

    for bad in (None, "", "  ", True, False, 0, -1, "-2", "abc", "0.00005", 0.00005, float("nan"), float("inf")):
        with pytest.raises(GoodsError):
            parse_wan_to_silver(bad)


def test_build_shout_text_handles_aliases_and_group_dedup():
    goods = [
        Good("物品", "货物1", "图标", "", 30000, group="杂货", alias="货物1别名"),
        Good("物品", "货物2", "图标", "", 40000, group="杂货", alias="货物别名2"),
        Good("物品", "未勾选", "图标", "", 90000, group="杂货", alias="不应出现", enabled=False),
    ]
    assert build_shout_text(goods) == "#Y天台收货物1别名=====3W 货物别名2=====4W"

    # When use_group_text is enabled, same category outputs once (same price -> single, diff -> range).
    same_price_group = [
        Good("物品", "魔兽要诀", "悬停", "否定信仰", 30000, group="兽诀", alias="否定", use_group_text=True),
        Good("物品", "魔兽要诀", "悬停", "神佑复生", 30000, group="兽诀", alias="神佑", use_group_text=True),
        Good("物品", "超级金柳露", "图标", "", 40000, group="消耗品", alias="C66", use_group_text=False),
    ]
    assert build_shout_text(same_price_group) == "#Y天台收兽诀=====3W C66=====4W"

    diff_price_group = [
        Good("物品", "魔兽要诀", "悬停", "否定信仰", 30000, group="兽诀", alias="否定", use_group_text=True),
        Good("物品", "魔兽要诀", "悬停", "神佑复生", 50000, group="兽诀", alias="神佑", use_group_text=True),
        Good("物品", "魔兽要诀", "悬停", "必杀", 70000, group="兽诀", alias="必杀", use_group_text=False),
    ]
    assert build_shout_text(diff_price_group) == "#Y天台收兽诀=====3W-5W 必杀=====7W"

    # Empty alias falls back to variant or name; all disabled returns "".
    fallback = [
        Good("物品", "如意丹", "悬停", "火·魔力", 30000, group="丹药"),
        Good("召唤兽", "大海龟", "名称", "", 500),
    ]
    assert build_shout_text(fallback, prefix="#R收") == "#R收火·魔力=====3W 大海龟=====500"
    assert build_shout_text([Good("物品", "包子", "图标", "", 100, enabled=False)]) == ""


def test_excel_export_and_import_round_trip_and_overwrite_semantics(tmp_path):
    s = store(
        tmp_path,
        Good("物品", "包子", "图标", "", 100, target=10, collected=4, group="", alias="大包子", enabled=True),
        Good("物品", "魔兽要诀", "悬停", "神佑复生", 30000, target=0, collected=2, match="glyph",
             group="兽诀", alias="神佑", use_group_text=True, enabled=False),
        Good("召唤兽", "大海龟", "名称", "", 200, group="宝宝", alias="龟"),
    )
    xlsx = s.export_excel(tmp_path / "goods.xlsx")
    assert xlsx.exists()

    # Exported workbook writes prices in 万 under the "单价(万)" header.
    from openpyxl import load_workbook
    wb = load_workbook(xlsx, data_only=True)
    ws = wb.active
    headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    assert "单价(万)" in headers
    price_col = headers.index("单价(万)") + 1
    exported_prices = {ws.cell(r, 3).value: ws.cell(r, price_col).value for r in range(2, ws.max_row + 1)}
    wb.close()
    assert exported_prices == {"包子": 0.01, "魔兽要诀": 3, "大海龟": 0.02}

    # Overwrite into a fresh store preserves exact silver prices & empty group as "" (not "未分类").
    fresh = GoodsStore(tmp_path / "fresh.json")
    fresh.upsert(Good("物品", "旧货物", "图标", "", 50))
    count = fresh.import_excel(xlsx)
    assert count == 3
    assert fresh.get("物品", "旧货物", "") is None
    bun = fresh.get("物品", "包子", "")
    assert bun.price == 100 and bun.group == "" and bun.alias == "大包子" and bun.collected == 4 and bun.enabled is True
    book = fresh.get("物品", "魔兽要诀", "神佑复生")
    assert book.price == 30000 and book.match == "glyph" and book.group == "兽诀" and book.use_group_text is True and book.enabled is False
    turtle = fresh.get("召唤兽", "大海龟", "")
    assert turtle.price == 200


def test_excel_import_preserves_collected_when_blank_and_rolls_back_on_error(tmp_path):
    from openpyxl import Workbook

    s = store(tmp_path, Good("物品", "包子", "图标", "", 100, collected=7, group="药品"))
    xlsx = tmp_path / "edit.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["货物分类", "类别", "名称", "货物别名", "识别方式", "变体", "悬停识别方式", "单价(万)",
               "累计收购数量", "已收数量", "是否按分类名输出文本", "是否收购"])
    ws.append(["药品", "物品", "包子", "香包子", "图标", "", "", 1.5, 20, None, "否", "是"])
    ws.append(["宝宝", "召唤兽", "树怪", "树", "名称", "", "", 5, None, 3, "是", "否"])
    wb.save(xlsx)
    wb.close()

    assert s.import_excel(xlsx) == 2
    assert s.get("物品", "包子", "").collected == 7
    assert s.get("物品", "包子", "").price == 15000
    tree = s.get("召唤兽", "树怪", "")
    assert tree.price == 50000 and tree.collected == 3 and tree.use_group_text is True and tree.enabled is False

    # Legacy header "单价" is also accepted and parsed in 万; trading decision uses exact silver integer.
    legacy_xlsx = tmp_path / "legacy.xlsx"
    wb_legacy = Workbook()
    ws_legacy = wb_legacy.active
    ws_legacy.append(["类别", "名称", "识别方式", "单价", "是否收购"])
    ws_legacy.append(["物品", "飞行符", "图标", 3.5, "是"])
    wb_legacy.save(legacy_xlsx)
    wb_legacy.close()
    assert s.import_excel(legacy_xlsx) == 1
    assert s.get("物品", "飞行符", "").price == 35000
    d = decide(reading([ItemSlot(0, "known", "飞行符", None, 2)]), s.active_price_book(), CFG, goods=s)
    assert d.accept and d.total == 70000

    # Bad row rolls back atomically: existing store remains untouched.
    bad_xlsx = tmp_path / "bad.xlsx"
    wb2 = Workbook()
    ws2 = wb2.active
    ws2.append(["类别", "名称", "识别方式", "单价(万)", "是否收购"])
    ws2.append(["物品", "包子", "图标", 0.5, "是"])
    ws2.append(["物品", "坏单价", "图标", True, "是"])
    wb2.save(bad_xlsx)
    wb2.close()

    with pytest.raises(GoodsError, match="第 3 行"):
        s.import_excel(bad_xlsx)
    assert s.get("物品", "飞行符", "") is not None
    assert s.get("物品", "包子", "") is None
