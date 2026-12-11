"""Unit tests for per-server goods management and thread-safe TemplateStore."""
from __future__ import annotations

import threading

import numpy as np

from mhxy_trade.goods import Good
from mhxy_trade.model import ItemSlot, TradeReading
from mhxy_trade.templates import TemplateStore


def test_default_server_migrates_legacy_price_csv_and_saves(tmp_path):
    from mhxy_trade.server_goods import DEFAULT_SERVER, ServerGoodsManager

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "price.csv").write_text("类别,名称,识别方式,变体,单价\n物品,包子,图标,,100\n", encoding="utf-8")

    mgr = ServerGoodsManager(data_dir)
    assert mgr.list_servers() == [DEFAULT_SERVER]
    store = mgr.get(DEFAULT_SERVER)
    assert [g.name for g in store.goods()] == ["包子"]
    assert (data_dir / "goods.json").exists()

    store.upsert(Good("物品", "飞行符", "图标", "", 500))
    mgr.save(DEFAULT_SERVER)
    assert "飞行符" in (data_dir / "price.csv").read_text(encoding="utf-8-sig")


def test_named_servers_are_isolated_and_persisted(tmp_path):
    from mhxy_trade.server_goods import DEFAULT_SERVER, ServerGoodsManager

    data_dir = tmp_path / "data"
    mgr = ServerGoodsManager(data_dir)

    s1 = "山东5区[威海卫]"
    s2 = "畅玩服[再续前缘]"
    g1 = mgr.get(s1)
    g2 = mgr.get(s2)
    assert g1 is not g2
    assert mgr.get(s1) is g1  # same server returns the same shared GoodsStore instance

    g1.upsert(Good("物品", "包子", "图标", "", 100, target=10))
    mgr.save(s1)
    g2.upsert(Good("物品", "超级金柳露", "图标", "", 30000, target=5))
    mgr.save(s2)

    mgr2 = ServerGoodsManager(data_dir)
    assert mgr2.list_servers() == [DEFAULT_SERVER, s1, s2]
    assert [g.name for g in mgr2.get(s1).goods()] == ["包子"]
    assert [g.name for g in mgr2.get(s2).goods()] == ["超级金柳露"]


def test_same_server_concurrent_record_accumulates_safely(tmp_path):
    from mhxy_trade.server_goods import ServerGoodsManager

    mgr = ServerGoodsManager(tmp_path / "data")
    srv = "山东5区[威海卫]"
    store = mgr.get(srv)
    store.upsert(Good("物品", "包子", "图标", "", 100, target=100))
    mgr.save(srv)

    errors: list[Exception] = []

    def worker():
        try:
            s = mgr.get(srv)
            reading = TradeReading(items=(ItemSlot(0, "known", "包子", None, 1),), summons=(), other_silver=0)
            for _ in range(15):
                s.record(reading)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert errors == []
    assert mgr.get(srv).get("物品", "包子", "").collected == 30


def test_copy_server_copies_with_zero_collected(tmp_path):
    from mhxy_trade.server_goods import ServerGoodsManager

    mgr = ServerGoodsManager(tmp_path / "data")
    src = "山东5区[威海卫]"
    dst = "北京1区[太和殿]"
    mgr.get(src).upsert(Good("物品", "包子", "图标", "", 100, target=10, collected=7, group="杂货"))
    mgr.save(src)

    count = mgr.copy_server(src, dst)
    assert count == 1
    assert mgr.get(src).get("物品", "包子", "").collected == 7
    copied = mgr.get(dst).get("物品", "包子", "")
    assert copied is not None
    assert copied.price == 100 and copied.target == 10 and copied.collected == 0 and copied.group == "杂货"


def test_template_store_thread_safety(tmp_path):
    store = TemplateStore(tmp_path / "tpl")
    errors: list[Exception] = []

    def add_icons(prefix: int):
        try:
            for i in range(10):
                img = np.full((30, 30, 3), prefix * 20 + i + 1, dtype=np.uint8)
                store.add_icon(f"item_{prefix}_{i}", img)
                assert store.has_icon(f"item_{prefix}_{i}")
                assert store.match_icon(img) == [f"item_{prefix}_{i}"]
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def add_glyphs(offset: int):
        try:
            for i in range(10):
                ch = chr(ord("A") + offset * 10 + i)
                img = np.full((15, 14, 3), offset * 30 + i + 1, dtype=np.uint8)
                store.add_glyph("text", ch, img)
                assert ch in store.glyphs("text")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [
        threading.Thread(target=add_icons, args=(0,)),
        threading.Thread(target=add_icons, args=(1,)),
        threading.Thread(target=add_glyphs, args=(0,)),
        threading.Thread(target=add_glyphs, args=(1,)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    reloaded = TemplateStore(tmp_path / "tpl")
    assert len(reloaded.glyphs("text")) == 20
    assert reloaded.has_icon("item_1_9")
