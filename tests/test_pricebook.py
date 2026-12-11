import pytest

from mhxy_trade.pricebook import PriceBook, PriceBookError

GOOD = "类别,名称,识别方式,变体,单价\n物品,材料甲,图标,,1000\n物品,魔兽要诀,悬停,技能甲,2000\n物品,魔兽要诀,悬停,技能乙,3000\n召唤兽,召唤兽甲,名称,,4000\n"


def write(tmp_path, text):
    p = tmp_path / "pricebook.csv"
    p.write_text(text, encoding="utf-8")
    return p


def test_lookups(tmp_path):
    b = PriceBook.load(write(tmp_path, GOOD))
    assert b.item_mode("材料甲") == "图标" and b.item_mode("魔兽要诀") == "悬停" and b.item_mode("没有") is None
    assert b.item_price("材料甲") == 1000 and b.item_price("魔兽要诀", "技能乙") == 3000
    assert b.item_price("魔兽要诀", "技能丙") is None and b.item_price("魔兽要诀") is None
    assert b.summon_price("召唤兽甲") == 4000 and b.variants("魔兽要诀") == ["技能甲", "技能乙"]


def test_excel_bom_blank_lines_and_spaces(tmp_path):
    p = tmp_path / "p.csv"; p.write_bytes(b"\xef\xbb\xbf" + (GOOD.replace("\n", "\r\n") + "\r\n\r\n").encode("utf-8"))
    assert len(PriceBook.load(p).rows()) == 4
    assert PriceBook.load(write(tmp_path, GOOD.replace("材料甲", " 材料甲 "))).item_price("材料甲") == 1000


@pytest.mark.parametrize("bad_price", ["1,000", "1000.5", "", "0", "-5", "一千"])
def test_bad_price_names_the_row(tmp_path, bad_price):
    with pytest.raises(PriceBookError) as e: PriceBook.load(write(tmp_path, GOOD.replace("1000", bad_price, 1)))
    assert e.value.row == 2


def test_duplicate_row_rejected(tmp_path):
    with pytest.raises(PriceBookError) as e: PriceBook.load(write(tmp_path, GOOD + "物品,材料甲,图标,,999\n"))
    assert e.value.row == 6


@pytest.mark.parametrize("line", ["物品,甲,悬停,,100", "物品,甲,图标,变体,100", "召唤兽,乙,图标,,100", "怪物,丙,图标,,100", "物品,魔兽要诀,图标,,100"])
def test_inconsistent_rows_rejected(tmp_path, line):
    with pytest.raises(PriceBookError): PriceBook.load(write(tmp_path, GOOD + line + "\n"))


def test_wrong_header_rejected(tmp_path):
    with pytest.raises(PriceBookError) as e: PriceBook.load(write(tmp_path, GOOD.replace("单价", "价格")))
    assert e.value.row == 1


def test_icon_item_has_no_variants(tmp_path):
    b = PriceBook.load(write(tmp_path, GOOD))
    assert b.variants("材料甲") == [] and b.variants("没有") == []
    assert b.item_price("魔兽要诀", "技能甲") == 2000


def test_item_and_summon_lookups_do_not_leak(tmp_path):
    b = PriceBook.load(write(tmp_path, GOOD))
    assert b.item_mode("召唤兽甲") is None and b.summon_price("材料甲") is None
    assert b.summon_price("没有") is None and b.item_mode("没有") is None


def test_rows_keep_file_order(tmp_path):
    rows = PriceBook.load(write(tmp_path, GOOD)).rows()
    assert [(r.category, r.name, r.mode, r.variant, r.price) for r in rows] == [
        ("物品", "材料甲", "图标", "", 1000),
        ("物品", "魔兽要诀", "悬停", "技能甲", 2000),
        ("物品", "魔兽要诀", "悬停", "技能乙", 3000),
        ("召唤兽", "召唤兽甲", "名称", "", 4000),
    ]


@pytest.mark.parametrize("line", ["召唤兽,乙,名称,变体,100", "物品,甲,名称,,100", "物品,,图标,,100"])
def test_more_inconsistent_rows_rejected(tmp_path, line):
    with pytest.raises(PriceBookError) as e: PriceBook.load(write(tmp_path, GOOD + line + "\n"))
    assert e.value.row == 6


def test_duplicate_summon_row_rejected(tmp_path):
    with pytest.raises(PriceBookError) as e: PriceBook.load(write(tmp_path, GOOD + "召唤兽,召唤兽甲,名称,,1\n"))
    assert e.value.row == 6


def test_empty_file_rejected(tmp_path):
    with pytest.raises(PriceBookError) as e: PriceBook.load(write(tmp_path, ""))
    assert e.value.row == 1


def test_a_gbk_file_saved_by_excel_is_read_without_converting_it(tmp_path):
    path = tmp_path / "price.csv"
    path.write_bytes("类别,名称,识别方式,变体,单价\n物品,魔兽要诀,悬停,否定信仰,10000\n".encode("gbk"))
    book = PriceBook.load(path)
    assert book.variants("魔兽要诀") == ["否定信仰"] and book.item_price("魔兽要诀", "否定信仰") == 10000
