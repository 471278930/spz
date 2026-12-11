"""The GUI's logic layer (no tkinter): catalogue, collecting from the game, starting and stopping a run."""
import time

import pytest

from mhxy_trade.digits import segment_glyphs
from mhxy_trade.gui.controller import Controller, ControllerError
from mhxy_trade.goods import Good
from mhxy_trade.layout import park_point
from mhxy_trade.storage import StorageOutcome
from tests.fakes import CursorWorld, FakeClock, ScriptedGame, three_item_base, tooltip_over
from tests.helpers import crop_row, crop_silver, crop_slot


class NoopHotkey:
    def __init__(self, text, stop):
        self.stop = stop

    def start(self): ...
    def close(self): ...


def make(tmp_path, game=None):
    return Controller(tmp_path, game_factory=(lambda: game) if game is not None else None,
                      hotkey_factory=NoopHotkey, clock=FakeClock(), text_reader_factory=lambda: None)


def drain(c):
    out = []
    while not c.events.empty():
        out.append(c.events.get_nowait())
    return out


def wait_idle(c, timeout=20):
    deadline = time.time() + timeout
    while c.busy and time.time() < deadline:
        time.sleep(0.02)
    assert not c.busy, "the worker did not finish"


def test_an_existing_price_csv_becomes_the_catalogue(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "price.csv").write_text(
        "类别,名称,识别方式,变体,单价\n物品,包子,图标,,100\n", encoding="utf-8")
    c = make(tmp_path)
    assert [g.name for g in c.goods.goods()] == ["包子"] and (tmp_path / "data" / "goods.json").exists()


def test_saving_writes_goods_json_and_the_price_csv(tmp_path):
    c = make(tmp_path)
    c.goods.upsert(Good("物品", "包子", "图标", "", 100, target=5))
    c.save()
    assert (tmp_path / "data" / "goods.json").exists()
    assert "包子" in (tmp_path / "data" / "price.csv").read_text(encoding="utf-8-sig")


def test_collecting_an_icon_stores_it_from_the_chosen_slot(tmp_path, fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld())
    game.set_view_frames(items=fixture_frame(2))
    c = make(tmp_path, game)
    c.collect_icon("精魄灵石", 0)
    wait_idle(c)
    assert c.store.has_icon("精魄灵石")
    assert any("已采集" in str(e) for e in drain(c))


def test_collecting_from_an_empty_slot_reports_an_error_and_stores_nothing(tmp_path, fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld())
    game.set_view_frames(items=fixture_frame(1))
    c = make(tmp_path, game)
    c.collect_icon("精魄灵石", 0)
    wait_idle(c)
    assert not c.store.has_icon("精魄灵石") and any("空" in str(e) for e in drain(c))


def test_collecting_text_glyphs_enrols_the_characters_of_the_line(tmp_path, fixture_frame):
    idle = three_item_base(fixture_frame)
    game = ScriptedGame(cursor_world=CursorWorld(offsets=[(20, 8)]))
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, fixture_frame(7), 0)})
    c = make(tmp_path, game)
    c.store.add_icon("魔兽要诀", crop_slot(idle, 0))
    c.collect_text("魔兽要诀", "所带技能：神佑复生", 0)
    wait_idle(c)
    assert set(c.store.glyphs("text")) == set("所带技能：神佑复生")


def test_collecting_digits_from_the_quantity_box_enrols_the_shown_number(tmp_path, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(2))
    c = make(tmp_path, game)
    c.collect_digits("qty", "qty:0", "1")
    wait_idle(c)
    assert set(c.store.glyphs("qty")) == {"1"}
    assert game.actions == [("move", *park_point())]   # qty: only read, no click or typing
    assert any("已录入 qty 数字字模" in str(e) for e in drain(c))


def test_collecting_digits_from_the_silver_box_clears_types_and_enrols(tmp_path, fixture_frame):
    frame = fixture_frame(4)
    one, zero = segment_glyphs(crop_silver(frame, "own"))[:2]
    game = ScriptedGame(silver_glyphs={"1": one, "0": zero},
                        cursor_world=CursorWorld(offsets=[(14, -6)], ibeam_over_text=True))
    game.set_view_frames(items=frame)
    game.set_own_silver("11")             # a value the operator left in the box before enrolling
    c = make(tmp_path, game)
    c.collect_digits("silver", "silver", "10")
    wait_idle(c)
    assert set(c.store.glyphs("silver")) == {"1", "0"}
    assert game.own_silver_text == "10"    # the old value was cleared, not appended to
    assert game.actions[-3:] == [("backspaces", 16), ("type", "10"), ("move", *park_point())]


@pytest.mark.parametrize("font,box,text,needle", [
    ("gold", "silver", "1", "或银两框"),
    ("qty", "qty:3", "1", "qty:0"),
    ("qty", "qty:0", "1a", "0-9"),
    ("qty", "qty:0", "", "0-9"),
    ("silver", "silver", "0123", "开头的 0"),
])
def test_collecting_digits_rejects_bad_input_before_opening_the_game(tmp_path, fixture_frame,
                                                                     font, box, text, needle):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(2))
    c = make(tmp_path, game)
    with pytest.raises(ControllerError) as excinfo:
        c.collect_digits(font, box, text)
    assert needle in str(excinfo.value)
    assert game.calls == []


def test_a_silver_press_that_cannot_aim_fails_the_collection_cleanly(tmp_path, fixture_frame, monkeypatch):
    from mhxy_trade.cli import _CliError

    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(1))
    c = make(tmp_path, game)

    def fail(*_args, **_kwargs):
        raise _CliError("没能把游戏光标对准己方银两框（CURSOR_NOT_FOUND）")

    monkeypatch.setattr("mhxy_trade.gui.controller._press_silver_box", fail)
    c.collect_digits("silver", "silver", "1")
    wait_idle(c)
    assert c.store.glyphs("silver") == {}
    assert any("没能把游戏光标" in str(e) for e in drain(c))


def test_start_refuses_while_templates_are_missing(tmp_path):
    c = make(tmp_path)
    c.goods.upsert(Good("物品", "包子", "图标", "", 100))
    with pytest.raises(ControllerError, match="包子"):
        c.start("observe")


def test_start_checks_only_enabled_goods_and_refuses_when_all_disabled(tmp_path, monkeypatch):
    c = make(tmp_path)
    c.goods.upsert(Good("物品", "包子", "图标", "", 100, enabled=False))
    with pytest.raises(ControllerError, match="勾选至少一项"):
        c.start("observe")

    # Add an enabled item with templates ready (digits + icon) while unchecked item has no icon.
    np = __import__("numpy")
    for font in ("qty", "silver"):
        for d in "0123456789":
            c.store.add_glyph(font, d, np.full((3, 2, 3), int(d) + 1, "uint8"))
    c.store.add_icon("飞行符", np.full((24, 24, 3), 5, "uint8"))
    c.goods.upsert(Good("物品", "飞行符", "图标", "", 500, enabled=True))
    launched = []
    monkeypatch.setattr(c, "_launch", lambda kind, body: launched.append(kind))
    c.start("observe")
    assert launched == ["run"]
    assert [r.name for r in c.goods.active_price_book().rows()] == ["飞行符"]


def test_controller_excel_import_export_and_shout_text(tmp_path):
    c = make(tmp_path)
    c.goods.upsert(Good("物品", "包子", "图标", "", 30000, group="药品", alias="大包子"))
    c.goods.upsert(Good("物品", "金创药", "图标", "", 40000, group="药品", alias="金创"))
    assert c.shout_text() == "#Y天台收大包子=====3W 金创=====4W"

    xlsx = c.export_excel(tmp_path / "out.xlsx")
    c2 = make(tmp_path / "other")
    assert c2.import_excel(xlsx) == 2
    assert c2.goods.get("物品", "包子", "").alias == "大包子"
    assert "大包子" in (tmp_path / "other" / "data" / "goods.json").read_text(encoding="utf-8")

    c2._thread = _AliveThread()
    with pytest.raises(ControllerError, match="停止"):
        c2.import_excel(xlsx)


def test_auto_needs_the_caps(tmp_path):
    c = make(tmp_path)
    with pytest.raises(ControllerError, match="max_total"):
        c.start("auto")


def test_trade_kind_defaults_to_both_and_reaches_the_config(tmp_path):
    c = make(tmp_path)
    assert c.config("observe").trade_kind == "both"
    c.save_settings(trade_kind="summons")
    assert c.config("observe").trade_kind == "summons"


def test_a_run_starts_waits_for_a_window_and_stops_on_request(tmp_path, fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld())
    game.set_view_frames(items=fixture_frame(1))
    c = make(tmp_path, game)
    for font in ("qty", "silver"):
        for d in "0123456789":
            c.store.add_glyph(font, d, __import__("numpy").full((3, 2, 3), int(d) + 1, "uint8"))
    c.start("observe")
    deadline = time.time() + 20
    seen = []
    while time.time() < deadline and not any("等待交易窗口" in str(e) for e in seen):
        seen += drain(c)
        time.sleep(0.02)
    assert any("等待交易窗口" in str(e) for e in seen)
    c.stop()
    wait_idle(c)
    assert any("运行已停止" in str(e) for e in drain(c))
    with pytest.raises(ControllerError, match="没有在运行"):
        c.stop()


def test_store_now_runs_a_runner_that_checks_and_reports_the_outcome(tmp_path, monkeypatch):
    from mhxy_trade.storage import StorageOutcome

    seen = {}

    class FakeRunner:
        def __init__(self, game, aimer, cfg, clock, stop, *, threshold=17, status=None, log=None):
            seen["threshold"] = threshold
            seen["log"] = log

        def check_and_run(self):
            return StorageOutcome(kind="stored", stored=16, occupied=18)

    monkeypatch.setattr("mhxy_trade.gui.controller.StorageRunner", FakeRunner)
    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda game, cfg, clock: (object(), (0, 0)))
    game = ScriptedGame(cursor_world=CursorWorld())
    c = make(tmp_path, game)
    c.store_now()
    wait_idle(c)
    events = drain(c)
    text = [str(e) for e in events]
    assert any("存仓完成" in e and "16" in e for e in text)
    assert seen["threshold"] == 17 and seen["log"] is not None
    assert ("state", "storing") in events


def test_store_now_refuses_while_a_job_is_running(tmp_path):
    c = make(tmp_path)
    c._thread = _AliveThread()
    with pytest.raises(ControllerError, match="已经有任务"):
        c.store_now()


class _AliveThread:
    kind = "run"

    def is_alive(self):
        return True


# ---- no slot to pick: the program finds the one to collect ----------------------------------------------------------
def three_items_game(fixture_frame, **world):
    idle = three_item_base(fixture_frame)
    game = ScriptedGame(cursor_world=CursorWorld(**world))
    game.set_view_frames(items=idle, summons=fixture_frame(6),
                         hover={0: tooltip_over(idle, fixture_frame(7), 0)})
    return game, idle


def test_the_only_unknown_item_is_found_without_naming_a_slot(tmp_path, fixture_frame):
    game, idle = three_items_game(fixture_frame)
    c = make(tmp_path, game)
    c.store.add_icon("魔兽要诀", crop_slot(idle, 0))
    c.store.add_icon("九眼天珠", crop_slot(idle, 1))
    c.collect_icon("精魄灵石")                              # slot 2 is the one nobody has collected yet
    wait_idle(c)
    assert c.store.match_icon(crop_slot(idle, 2)) == ["精魄灵石"]


def test_a_single_item_in_the_window_needs_no_slot(tmp_path, fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld())
    game.set_view_frames(items=fixture_frame(2))
    c = make(tmp_path, game)
    c.collect_icon("精魄灵石")
    wait_idle(c)
    assert c.store.has_icon("精魄灵石")


def test_two_unknown_items_are_refused_instead_of_guessing(tmp_path, fixture_frame):
    game, idle = three_items_game(fixture_frame)
    c = make(tmp_path, game)
    c.collect_icon("魔兽要诀")
    wait_idle(c)
    assert not c.store.has_icon("魔兽要诀")
    assert any("多个" in str(e) for e in drain(c))


def test_an_empty_window_is_refused(tmp_path, fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld())
    game.set_view_frames(items=fixture_frame(1))
    c = make(tmp_path, game)
    c.collect_icon("精魄灵石")
    wait_idle(c)
    assert not c.store.has_icon("精魄灵石") and any("没有" in str(e) for e in drain(c))


def test_a_summon_row_is_found_without_naming_a_row(tmp_path, fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld())
    game.set_view_frames(items=fixture_frame(6))           # shows the summon rows
    c = make(tmp_path, game)
    c.store.add_summon("大海龟", crop_row(fixture_frame(6), 0))
    c.store.add_summon("树怪", crop_row(fixture_frame(6), 1))
    c.collect_summon("赌徒")
    wait_idle(c)
    assert c.store.match_summon(crop_row(fixture_frame(6), 2)) == ["赌徒"]


def test_text_is_collected_from_the_slot_that_holds_the_item(tmp_path, fixture_frame):
    game, idle = three_items_game(fixture_frame, offsets=[(20, 8)])
    c = make(tmp_path, game)
    c.store.add_icon("魔兽要诀", crop_slot(idle, 0))
    c.collect_text("魔兽要诀", "所带技能：神佑复生")          # no slot: slot 0 is the one showing 魔兽要诀
    wait_idle(c)
    assert set(c.store.glyphs("text")) == set("所带技能：神佑复生")


def test_an_explicit_slot_still_works(tmp_path, fixture_frame):
    game, idle = three_items_game(fixture_frame)
    c = make(tmp_path, game)
    c.collect_icon("精魄灵石", 2)
    wait_idle(c)
    assert c.store.match_icon(crop_slot(idle, 2)) == ["精魄灵石"]


# ---- the automatic storage hook --------------------------------------------------------------------------
def fake_storage(outcomes):
    """A StorageRunner stand-in: records threshold and calls, and sets stop on a failed outcome."""
    made = []

    class FakeStorage:
        def __init__(self, game, aimer, cfg, clock, stop, *, threshold=17, status=None, log=None):
            made.append({"threshold": threshold, "stop": stop, "calls": 0})

        def check_and_run(self, *, skip_if_trade_window=False):
            made[-1]["calls"] += 1
            made[-1]["skip_if_trade_window"] = skip_if_trade_window
            outcome = outcomes.pop(0) if outcomes else StorageOutcome(kind="not_needed", occupied=0)
            if outcome.kind == "failed":
                made[-1]["stop"].set()
            return outcome

    return made, FakeStorage


def fake_trade_runner(*, invoke=True):
    """A TradeRunner stand-in whose run_forever records the hook and can fire it once."""
    made = {}

    class FakeRunner:
        def __init__(self, *args, **kwargs):
            made["runner"] = self

        def run_forever(self, on_completed=None):
            made["ran"] = True
            made["on_completed"] = on_completed
            if on_completed is not None and invoke:
                on_completed()

    return made, FakeRunner


def patch_run(monkeypatch, FakeStorage, FakeRunner):
    monkeypatch.setattr("mhxy_trade.gui.controller.StorageRunner", FakeStorage)
    monkeypatch.setattr("mhxy_trade.gui.controller.TradeRunner", FakeRunner)
    monkeypatch.setattr("mhxy_trade.gui.controller.build_aimer", lambda *a: (object(), (0, 0)))


def auto_controller(tmp_path, monkeypatch, outcomes, *, invoke=True, **settings):
    made, FakeStorage = fake_storage(outcomes)
    trade, FakeRunner = fake_trade_runner(invoke=invoke)
    patch_run(monkeypatch, FakeStorage, FakeRunner)
    c = make(tmp_path, ScriptedGame(cursor_world=CursorWorld()))
    np = __import__("numpy")
    for font in ("qty", "silver"):
        for digit in "0123456789":
            c.store.add_glyph(font, digit, np.full((3, 2, 3), int(digit) + 1, "uint8"))
    c.save_settings(max_total=100000, max_silver_digits=6, **settings)
    return c, made, trade


def test_an_auto_run_checks_storage_at_start_and_after_a_completed_trade(tmp_path, monkeypatch):
    c, made, trade = auto_controller(
        tmp_path, monkeypatch,
        [StorageOutcome(kind="not_needed", occupied=3),
         StorageOutcome(kind="stored", stored=16, occupied=18)])
    c.start("auto")
    wait_idle(c)
    assert len(made) == 1 and made[0]["threshold"] == 17
    assert made[0]["calls"] == 2 and made[0]["skip_if_trade_window"] is True
    assert trade["on_completed"] is not None
    assert any("存仓完成：存入 16 件" in str(e) for e in drain(c))


def test_a_threshold_of_zero_and_non_auto_modes_disable_the_hook(tmp_path, monkeypatch):
    c, made, trade = auto_controller(tmp_path, monkeypatch, [], storage_threshold=0)
    c.start("auto")
    wait_idle(c)
    assert made == [] and trade["on_completed"] is None
    c, made, trade = auto_controller(tmp_path / "observe", monkeypatch, [])
    c.start("observe")
    wait_idle(c)
    assert made == [] and trade["on_completed"] is None


def test_a_failed_start_check_stops_before_the_trade_loop(tmp_path, monkeypatch):
    c, made, trade = auto_controller(
        tmp_path, monkeypatch,
        [StorageOutcome(kind="failed", reasons=("FLAG_MISSING",), detail="第一格不是导标旗")])
    c.start("auto")
    wait_idle(c)
    assert made[0]["calls"] == 1
    assert c._stop.is_set() and "ran" not in trade
    assert any("存仓失败：第一格不是导标旗" in str(e) for e in drain(c))


def test_a_trade_window_that_arrives_first_is_not_an_error(tmp_path, monkeypatch):
    c, made, trade = auto_controller(
        tmp_path, monkeypatch, [StorageOutcome(kind="busy"), StorageOutcome(kind="busy")])
    c.start("auto")
    wait_idle(c)
    assert trade["ran"] is True and not c._stop.is_set()
    assert any("先处理交易" in str(e) for e in drain(c))


def test_switching_client_changes_the_data_dir_and_catalogue(tmp_path):
    from mhxy_trade.server import get_server

    c = make(tmp_path)
    assert c.server == "time" and c.data_dir == tmp_path / "data"
    c.goods.upsert(Good("物品", "包子", "图标", "", 100))
    c.save()

    c.switch_server("changwan")
    assert c.server == "changwan" and get_server() == "changwan"
    assert c.data_dir == tmp_path / "data_changwan"
    assert c.goods.goods() == []                       # a separate catalogue
    assert not (tmp_path / "data_changwan" / "goods.json").exists()
    c.goods.upsert(Good("物品", "如意丹", "图标", "", 300))
    c.save()

    c.switch_server("time")
    assert [g.name for g in c.goods.goods()] == ["包子"]
    assert (tmp_path / "data_changwan" / "goods.json").exists()
    assert c.settings["server"] == "time"


def test_the_client_choice_persists_across_restarts(tmp_path):
    from mhxy_trade.server import get_server

    c = make(tmp_path)
    c.switch_server("changwan")
    again = make(tmp_path)
    assert again.server == "changwan" and get_server() == "changwan"
    assert again.data_dir == tmp_path / "data_changwan"


def test_switching_client_is_refused_while_busy(tmp_path):
    c = make(tmp_path)

    class Alive:
        kind = "run"

        def is_alive(self):
            return True

    c._thread = Alive()
    with pytest.raises(ControllerError, match="停止"):
        c.switch_server("changwan")
    assert c.server == "time"


def test_an_unknown_client_is_refused(tmp_path):
    with pytest.raises(ControllerError, match="时间服"):
        make(tmp_path).switch_server("free")


def _drag_dialog(frame, dx: int, dy: int):
    from mhxy_trade.layout import dialog_rect, reset_trade_origin
    reset_trade_origin()
    r = dialog_rect()
    out = frame.copy()
    patch = frame[r.y:r.y + r.h, r.x:r.x + r.w].copy()
    out[r.y:r.y + r.h, r.x:r.x + r.w] = 0
    out[r.y + dy:r.y + dy + r.h, r.x + dx:r.x + dx + r.w] = patch
    return out


def test_collecting_digits_works_on_a_dragged_trade_window(tmp_path, fixture_frame):
    from mhxy_trade.layout import reset_trade_origin, set_trade_origin

    dx, dy = -40, -30
    qty_game = ScriptedGame()
    qty_game.set_view_frames(items=_drag_dialog(fixture_frame(2), dx, dy))
    c = make(tmp_path, qty_game)
    c.collect_digits("qty", "qty:0", "1")
    wait_idle(c)
    assert set(c.store.glyphs("qty")) == {"1"}, drain(c)

    frame = fixture_frame(4)
    one, zero = segment_glyphs(crop_silver(frame, "own"))[:2]
    silver_game = ScriptedGame(silver_glyphs={"1": one, "0": zero},
                               cursor_world=CursorWorld(offsets=[(14, -6)], ibeam_over_text=True))
    silver_game.set_view_frames(items=_drag_dialog(frame, dx, dy))
    set_trade_origin((dx, dy))
    silver_game.set_own_silver("11")
    reset_trade_origin()
    c2 = make(tmp_path, silver_game)
    c2.collect_digits("silver", "silver", "10")
    wait_idle(c2)
    assert set(c2.store.glyphs("silver")) == {"1", "0"}, drain(c2)


def test_collecting_icon_summon_and_text_work_on_a_dragged_trade_window(tmp_path, fixture_frame):
    from mhxy_trade.model import Rect
    from mhxy_trade.tooltip import find_tooltip
    from tests.fakes import paste

    dx, dy = 35, 20
    icon_game = ScriptedGame(cursor_world=CursorWorld())
    icon_game.set_view_frames(items=_drag_dialog(fixture_frame(2), dx, dy))
    c = make(tmp_path, icon_game)
    c.collect_icon("精魄灵石")
    wait_idle(c)
    assert c.store.match_icon(crop_slot(fixture_frame(2), 0)) == ["精魄灵石"], drain(c)

    summon_game = ScriptedGame(cursor_world=CursorWorld())
    summon_game.set_view_frames(items=_drag_dialog(fixture_frame(6), dx, dy))
    c2 = make(tmp_path, summon_game)
    c2.store.add_summon("大海龟", crop_row(fixture_frame(6), 0))
    c2.store.add_summon("树怪", crop_row(fixture_frame(6), 1))
    c2.collect_summon("赌徒")
    wait_idle(c2)
    assert c2.store.match_summon(crop_row(fixture_frame(6), 2)) == ["赌徒"], drain(c2)

    idle = three_item_base(fixture_frame)
    moved_idle = _drag_dialog(idle, dx, dy)
    f7 = fixture_frame(7)
    box = find_tooltip(f7, 0)
    moved_hover = moved_idle.copy()
    paste(moved_hover, Rect(box.x + dx, box.y + dy, box.w, box.h), box.crop(f7).copy())
    text_game = ScriptedGame(cursor_world=CursorWorld(offsets=[(20, 8)]))
    text_game.set_view_frames(items=moved_idle, hover={0: moved_hover})
    c3 = make(tmp_path, text_game)
    c3.store.add_icon("魔兽要诀", crop_slot(idle, 0))
    c3.collect_text("魔兽要诀", "所带技能：神佑复生")
    wait_idle(c3)
    assert set(c3.store.glyphs("text")) == set("所带技能：神佑复生"), drain(c3)


def test_collecting_multi_digit_silver_enrols_one_by_one_so_adjacent_digits_cannot_touch(
        tmp_path, fixture_frame):
    # Real-machine 2026-12-09 (logs/diag/enroll-20261209-165707-silver-12345.png): on Changwan,
    # '2' and '3' sit flush with 0 blank columns between them, so typing "12345" all at once
    # merged '23' into 11x15 and failed (and valley-splitting would drop '3's edge column).
    # Enrolling multi-digit silver one digit at a time avoids both touching and length caps.
    import numpy as np
    from tests.fakes import paste
    from mhxy_trade.layout import silver_rect
    from mhxy_trade.model import Rect

    frame = fixture_frame(4)
    one, zero = segment_glyphs(crop_silver(frame, "own"))[:2]
    glyphs = {"0": zero, "1": one}
    for idx, ch in enumerate("2345", start=1):
        g = np.zeros((11, 7, 3), dtype=np.uint8)
        g[:, 0] = (255, 255, 255)
        g[idx, :] = (255, 255, 255)
        g[-1, :] = (255, 255, 255)
        glyphs[ch] = g

    class TouchingPairGame(ScriptedGame):
        """Mimics Changwan: '23' typed together has 0 blank column, while single digits and '10' have gaps."""

        def _render_own_silver(self, text: str) -> None:
            if "23" not in text:
                super()._render_own_silver(text)
                return
            out = self._frames["items"].copy()
            box = silver_rect("own")
            inner = out[box.y + 1:box.y + box.h - 1, box.x + 5:box.x + box.w - 5]
            colours, counts = np.unique(inner.reshape(-1, 3), axis=0, return_counts=True)
            inner[:] = colours[np.argmax(counts)]
            x = box.x + 7
            for prev, ch in zip(" " + text[:-1], text):
                g = self.silver_glyphs[ch]
                gh, gw = g.shape[:2]
                paste(out, Rect(x, box.y + 5, gw, gh), g)
                x += gw + (0 if (prev, ch) == ("2", "3") else 2)
            self._own_silver_text = text
            self._frames["items"] = out

    game = TouchingPairGame(silver_glyphs=glyphs,
                            cursor_world=CursorWorld(offsets=[(14, -6)], ibeam_over_text=True))
    game.set_view_frames(items=frame)
    game.set_own_silver("11")
    c = make(tmp_path, game)
    c.collect_digits("silver", "silver", "123450")
    wait_idle(c)
    assert set(c.store.glyphs("silver")) == set("012345"), drain(c)
    typed = [a[1] for a in game.actions if a[0] == "type"]
    assert typed == ["1", "2", "3", "4", "5", "10"]
