"""The window builds, shows the catalogue and opens the dialog (skipped where there is no display)."""
import json

import pytest

ctk = pytest.importorskip("customtkinter")

from mhxy_trade.goods import Good
from mhxy_trade.gui.app import App, GoodDialog
from mhxy_trade.gui.controller import Controller
from tests.fakes import FakeClock


@pytest.fixture
def app(tmp_path):
    c = Controller(tmp_path, hotkey_factory=lambda *a: None, clock=FakeClock(), text_reader_factory=lambda: None)
    c.goods.upsert(Good("物品", "魔兽要诀", "悬停", "火·魔力", 100, match="glyph", target=3))
    c.goods.upsert(Good("召唤兽", "大海龟", "名称", "", 200))
    try:
        window = App(c)
    except Exception as exc:                      # no display (a TclError on a headless machine)
        pytest.skip(f"no display: {exc}")
    yield window
    window.destroy()


def test_the_table_lists_every_good_with_its_template_status(app):
    app.update()
    groups = app.tree.get_children()
    assert len(groups) == 1
    assert "未分类 (2/2)" == app.tree.item(groups[0], "text")
    children = app.tree.get_children(groups[0])
    names = {app.tree.item(i, "text") for i in children}
    assert names == {"魔兽要诀", "大海龟"}
    hover_iid = next(i for i in children if app.tree.item(i, "text") == "魔兽要诀")
    hover = app.tree.item(hover_iid, "values")
    assert hover[0] == "☑" and hover[6] == "0.01万" and "0 / 3" in hover[7] and "还没采集图标" in hover[8]


def test_two_level_groups_checkboxes_and_shout_text_update(tmp_path):
    c = Controller(tmp_path, hotkey_factory=lambda *a: None, clock=FakeClock(), text_reader_factory=lambda: None)
    c.goods.upsert(Good("物品", "货物1", "图标", "", 30000, group="杂货", alias="货物1别名"))
    c.goods.upsert(Good("物品", "货物2", "图标", "", 40000, group="杂货", alias="货物别名2"))
    c.goods.upsert(Good("物品", "兽诀1", "悬停", "必杀", 50000, group="兽诀", alias="必杀", use_group_text=True))
    c.goods.upsert(Good("物品", "兽诀2", "悬停", "偷袭", 50000, group="兽诀", alias="偷袭", use_group_text=True))
    try:
        window = App(c)
    except Exception as exc:
        pytest.skip(f"no display: {exc}")
    try:
        window.update()
        assert window.shout_box.get("1.0", "end-1c") == "#Y天台收兽诀=====5W 货物1别名=====3W 货物别名2=====4W"

        # Toggle one child item off -> group becomes partial "⊟", shout text omits it.
        item_iid = "物品|货物1|"
        window._toggle_row_check(item_iid)
        window.update()
        assert window.tree.item("__group__|杂货", "values")[0] == "⊟"
        assert window.shout_box.get("1.0", "end-1c") == "#Y天台收兽诀=====5W 货物别名2=====4W"

        # Toggle group "__group__|杂货" -> turns partial group ON ("☑"), then OFF ("☐").
        window._toggle_row_check("__group__|杂货")
        window.update()
        assert window.tree.item("__group__|杂货", "values")[0] == "☑"
        window._toggle_row_check("__group__|杂货")
        window.update()
        assert window.tree.item("__group__|杂货", "values")[0] == "☐"
        assert window.shout_box.get("1.0", "end-1c") == "#Y天台收兽诀=====5W"
    finally:
        window.destroy()


def test_dialog_saves_group_alias_and_use_group_text(app):
    app.update()
    dialog = GoodDialog(app, None)
    app.update()
    dialog.group_entry.set("消耗品")
    dialog.name_entry.insert(0, "超级金柳露")
    dialog.alias_entry.insert(0, "C66")
    dialog.use_group_text.select()
    dialog.price.insert(0, "3")
    dialog._save()
    app.update()
    saved = app.c.goods.get("物品", "超级金柳露", "")
    assert saved is not None
    assert saved.price == 30000
    assert saved.group == "消耗品" and saved.alias == "C66" and saved.use_group_text is True
    assert "消耗品=====3W" in app.shout_box.get("1.0", "end-1c")


def test_the_dialog_opens_for_a_row_and_saves_edits(app):
    app.update()
    good = app.c.goods.get("物品", "魔兽要诀", "火·魔力")
    dialog = GoodDialog(app, good)
    app.update()
    assert dialog.price.get() == "0.01"
    dialog.price.delete(0, "end")
    dialog.price.insert(0, "2.5")
    dialog._save()
    app.update()
    assert app.c.goods.get("物品", "魔兽要诀", "火·魔力").price == 25000
    hover = app.tree.item("物品|魔兽要诀|火·魔力", "values")
    assert hover[6] == "2.5万"


def test_a_bad_price_is_refused_in_the_dialog(app):
    dialog = GoodDialog(app, None)
    app.update()
    dialog.name_entry.insert(0, "包子")
    dialog.price.insert(0, "abc")
    dialog._save()
    assert app.c.goods.get("物品", "包子", "") is None
    dialog.destroy()


def test_the_slot_choice_defaults_to_automatic_and_a_collect_needs_no_slot(app):
    dialog = GoodDialog(app, None)
    app.update()
    assert dialog.slot.get() == "自动" and dialog._slot_index() is None
    dialog.slot.set("第 3 格")
    assert dialog._slot_index() == 2
    dialog.category.set("召唤兽")
    dialog._layout()
    assert dialog.slot.get() == "自动" and "召唤兽" in dialog.slot_label.cget("text")
    dialog.destroy()


def test_the_digits_dialog_collects_into_the_current_client(app, monkeypatch):
    from mhxy_trade.gui.app import DigitsDialog

    app.update()
    assert app.digits_btn.cget("text") == "采集数字字模"
    dialog = DigitsDialog(app)
    app.update()
    seen = []
    monkeypatch.setattr(app.c, "collect_digits",
                        lambda font, box, text, hwnd=None: seen.append((font, box, text)))
    assert dialog.text.get() == "1234567890"
    dialog._start()
    app.update()
    assert seen == [("silver", "silver", "1234567890")]
    dialog.font.set("数量框（对方物品）")
    dialog._layout()
    dialog.slot.set("第 3 格")
    app.update()
    dialog._start()
    assert seen[-1] == ("qty", "qty:2", "1234567890")
    dialog.destroy()
    app.update()


def test_the_digits_dialog_shows_validation_errors(app):
    from mhxy_trade.gui.app import DigitsDialog

    app.update()
    dialog = DigitsDialog(app)
    dialog.text.delete(0, "end")
    dialog.text.insert(0, "1a")
    dialog._start()
    assert "0-9" in dialog.note.cget("text")
    app.update()
    dialog.destroy()


def test_the_run_page_offers_a_store_now_button(tmp_path, monkeypatch):
    c = Controller(tmp_path, hotkey_factory=lambda *a: None, clock=FakeClock(), text_reader_factory=lambda: None)
    try:
        window = App(c)
    except Exception as exc:                      # no display (a TclError on a headless machine)
        pytest.skip(f"no display: {exc}")
    window.update()
    seen = []
    monkeypatch.setattr(c, "store_now", lambda: seen.append(True))
    window.store_btn.invoke()
    assert seen == [True]
    window._set_state("storing")
    assert str(window.store_btn.cget("state")) == "disabled"
    window._set_state("idle")
    assert str(window.store_btn.cget("state")) == "normal"
    window.destroy()


def test_the_run_page_saves_the_trade_kind(tmp_path, monkeypatch):
    c = Controller(tmp_path, hotkey_factory=lambda *a: None, clock=FakeClock(), text_reader_factory=lambda: None)
    try:
        window = App(c)
    except Exception as exc:                      # no display (a TclError on a headless machine)
        pytest.skip(f"no display: {exc}")
    window.update()
    window.trade_kind.set("只交易召唤兽")
    window.storage_auto.deselect()
    seen = []
    monkeypatch.setattr(c, "start", lambda mode: seen.append(mode))
    window._toggle()
    window.update()
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["trade_kind"] == "summons"
    assert saved["storage_threshold"] == 0
    assert seen == ["observe"]
    window.destroy()


def test_server_switching_updates_goods_tree_and_shout_text(tmp_path):
    from mhxy_trade.layout import CLIENT_SIZE
    from mhxy_trade.model import Rect
    from mhxy_trade.winapi import GameWindow

    s1, s2 = "山东5区[威海卫]", "北京1区[太和殿]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({s1} - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    c = Controller(tmp_path, hotkey_factory=lambda *a: None, clock=FakeClock(),
                   text_reader_factory=lambda: None, window_scanner=lambda: [w1])
    c.servers.get(s1).upsert(Good("物品", "包子", "图标", "", 30000, alias="威海包子"))
    c.servers.save(s1)
    c.servers.get(s2).upsert(Good("物品", "飞行符", "图标", "", 500, alias="太和飞行"))
    c.servers.save(s2)

    try:
        window = App(c)
    except Exception as exc:
        pytest.skip(f"no display: {exc}")
    try:
        window.update()
        window._on_server_change(s1)
        window.update()
        assert "威海包子=====3W" in window.shout_box.get("1.0", "end-1c")

        window._on_server_change(s2)
        window.update()
        shout2 = window.shout_box.get("1.0", "end-1c")
        assert "太和飞行=====500" in shout2 and "威海包子" not in shout2
    finally:
        window.destroy()


def test_multi_window_list_selection_loads_independent_configs(tmp_path):
    from mhxy_trade.layout import CLIENT_SIZE
    from mhxy_trade.model import Rect
    from mhxy_trade.winapi import GameWindow

    w1 = GameWindow(0x101, "梦幻西游 ONLINE - (山东5区[威海卫] - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, "梦幻西游 ONLINE - (北京1区[太和殿] - 乙[2])", "MHXYMainFrame", 20, Rect(0, 0, *CLIENT_SIZE))
    c = Controller(tmp_path, hotkey_factory=lambda *a: None, clock=FakeClock(),
                   text_reader_factory=lambda: None, window_scanner=lambda: [w1, w2])
    c.scan_windows()
    c.save_window_config(0x101, mode="fill", max_total=50000, background=True)
    c.save_window_config(0x202, mode="observe", max_total=10000, background=False)

    try:
        window = App(c)
    except Exception as exc:
        pytest.skip(f"no display: {exc}")
    try:
        window.refresh_windows()
        window.update()
        assert set(window._win_cards) == {0x101, 0x202}

        window._select_window(0x101)
        window.update()
        assert window.max_total.get() == "50000"
        assert bool(window.bg_mode.get()) is True
        assert "填价" in window.mode.get()

        window._select_window(0x202)
        window.update()
        assert window.max_total.get() == "10000"
        assert bool(window.bg_mode.get()) is False
        assert "观察" in window.mode.get()
    finally:
        window.destroy()


def test_switch_client_updates_data_dir_note_and_goods(app):
    from mhxy_trade.server import get_server

    app.update()
    assert app.server_switch.get() == "时间服"
    assert "时间服" in app.server_note.cget("text")

    app.server_switch.set("畅玩服")
    app._switch_client("畅玩服")
    app.update()

    assert app.c.server == "changwan" and get_server() == "changwan"
    assert app.c.data_dir.name == "data_changwan"
    assert app.server_switch.get() == "畅玩服"
    assert "畅玩服" in app.server_note.cget("text")
    # The Changwan catalogue is separate: none of the time-server rows are shown.
    assert app.tree.get_children() == ()

    app.server_switch.set("时间服")
    app._switch_client("时间服")
    app.update()
    assert app.c.server == "time" and len(app.tree.get_children()) == 1


def test_manual_shout_edit_survives_goods_refresh_until_regenerated(app):
    app.update()
    auto_text = app.shout_box.get("1.0", "end-1c")
    assert auto_text

    app.shout_box.delete("1.0", "end")
    app.shout_box.insert("1.0", "#Y手工定制喊话内容")
    app._on_shout_box_edited()
    app.update()

    assert app.c.effective_shout_text() == "#Y手工定制喊话内容"
    assert "已手改" in app.shout_title.cget("text")

    # Simulating a trade-completion refresh must NOT clobber the manual edit
    app.refresh_goods()
    app.update()
    assert app.shout_box.get("1.0", "end-1c") == "#Y手工定制喊话内容"

    # Clicking "重生成" restores auto-generated shout text
    app._regenerate_shout_text()
    app.update()
    assert app.shout_box.get("1.0", "end-1c") == auto_text
    assert app.c.has_custom_shout_text() is False


def test_run_page_saves_per_window_auto_shout_and_interval(tmp_path):
    from mhxy_trade.layout import CLIENT_SIZE
    from mhxy_trade.model import Rect
    from mhxy_trade.winapi import GameWindow

    w1 = GameWindow(0x101, "梦幻西游 ONLINE - (山东5区[威海卫] - 甲[1])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, "梦幻西游 ONLINE - (北京1区[太和殿] - 乙[2])", "MHXYMainFrame", 20, Rect(0, 0, *CLIENT_SIZE))
    c = Controller(tmp_path, hotkey_factory=lambda *a: None, clock=FakeClock(),
                   text_reader_factory=lambda: None, window_scanner=lambda: [w1, w2])
    try:
        window = App(c)
    except Exception as exc:
        pytest.skip(f"no display: {exc}")
    try:
        window.refresh_windows()
        window.update()
        window._select_window(0x101)
        window.auto_shout.select()
        window._set_entry(window.shout_interval, "45")
        window._select_window(0x202)
        window.update()

        assert bool(window.auto_shout.get()) is False
        assert window.shout_interval.get() == "30"
        assert c.window_config(0x101)["auto_shout"] is True
        assert c.window_config(0x101)["shout_interval_s"] == 45

        window._select_window(0x101)
        window.update()
        assert bool(window.auto_shout.get()) is True
        assert window.shout_interval.get() == "45"
    finally:
        window.destroy()


def test_switching_accounts_switches_sidebar_shout_text_independently(tmp_path):
    from mhxy_trade.layout import CLIENT_SIZE
    from mhxy_trade.model import Rect
    from mhxy_trade.winapi import GameWindow

    srv = "山东5区[威海卫]"
    w1 = GameWindow(0x101, f"梦幻西游 ONLINE - ({srv} - 账号甲[1001])", "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))
    w2 = GameWindow(0x202, f"梦幻西游 ONLINE - ({srv} - 账号乙[1002])", "MHXYMainFrame", 20, Rect(0, 0, *CLIENT_SIZE))
    c = Controller(tmp_path, hotkey_factory=lambda *a: None, clock=FakeClock(),
                   text_reader_factory=lambda: None, window_scanner=lambda: [w1, w2])
    c.servers.get(srv).upsert(Good("物品", "包子", "图标", "", 30000))
    c.servers.save(srv)
    try:
        window = App(c)
    except Exception as exc:
        pytest.skip(f"no display: {exc}")
    try:
        window.refresh_windows()
        window.update()

        # Select account 1 and edit its shout text
        window._select_window(0x101)
        window.update()
        assert "账号甲" in window.shout_target_label.cget("text")
        window.shout_box.delete("1.0", "end")
        window.shout_box.insert("1.0", "#Y账号甲专属喊话")
        window._on_shout_box_edited()

        # Switch to account 2 -> sees default auto text (NOT account 1's custom text)
        window._select_window(0x202)
        window.update()
        assert "账号乙" in window.shout_target_label.cget("text")
        assert window.shout_box.get("1.0", "end-1c") != "#Y账号甲专属喊话"
        assert "3W" in window.shout_box.get("1.0", "end-1c")

        # Edit account 2's shout text directly without calling _on_shout_box_edited,
        # then switch back to account 1 -> switch must flush account 2's edit first!
        window.shout_box.delete("1.0", "end")
        window.shout_box.insert("1.0", "#Y账号乙专属喊话")
        window._select_window(0x101)
        window.update()
        assert window.shout_box.get("1.0", "end-1c") == "#Y账号甲专属喊话"

        window._select_window(0x202)
        window.update()
        assert window.shout_box.get("1.0", "end-1c") == "#Y账号乙专属喊话"

        # Regenerating account 2 resets ONLY account 2
        window._regenerate_shout_text()
        window.update()
        assert "3W" in window.shout_box.get("1.0", "end-1c")
        assert c.effective_shout_text(hwnd=0x101) == "#Y账号甲专属喊话"
    finally:
        window.destroy()


def test_log_box_and_results_are_capped_to_max_lines(app):
    app.update()
    for i in range(15):
        app._append(app.log_box, f"line-{i}", max_lines=5)
    app.update()
    lines = [ln for ln in app.log_box.get("1.0", "end-1c").splitlines() if ln]
    assert lines == ["line-10", "line-11", "line-12", "line-13", "line-14"]

    big = "\n".join(f"res-{i}" for i in range(20))
    app._set_text(app.results, big, max_lines=4)
    app.update()
    rlines = [ln for ln in app.results.get("1.0", "end-1c").splitlines() if ln]
    assert rlines == ["res-16", "res-17", "res-18", "res-19"]
