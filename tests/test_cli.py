"""The operator-facing command line: exit codes, Chinese messages, and check-table."""
import io
import json
from contextlib import redirect_stdout
from types import SimpleNamespace

import numpy as np
import pytest

from mhxy_trade import cli as cli_module
from mhxy_trade import winapi
from mhxy_trade.cli import GameUnavailable, format_outcome, main
from mhxy_trade.digits import enroll_sample, segment_glyphs
from mhxy_trade.imaging import save_png
from mhxy_trade.layout import park_point, qty_rect, silver_rect
from mhxy_trade.model import ItemSlot, SummonSlot, TradeReading
from mhxy_trade.runner import TradeOutcome
from mhxy_trade.storage import StorageOutcome
from mhxy_trade.templates import TemplateStore
from tests.fakes import (CursorWorld, DirectAimer, FakeClock, ScriptedGame,
                         ScriptedStorageWorld, three_item_base, tooltip_over, trade_frames)
from tests.helpers import crop_qty, crop_silver, crop_slot, paste_glyphs

GOOD = ("类别,名称,识别方式,变体,单价\n"
        "物品,材料甲,图标,,1000\n"
        "物品,魔兽要诀,悬停,技能甲,2000\n"
        "物品,魔兽要诀,悬停,技能乙,3000\n"
        "召唤兽,召唤兽甲,名称,,4000\n")


def _toml_path(path) -> str:
    return str(path).replace("\\", "/")


def write_config(tmp_path, data_dir, *, caps=True, name="config.toml"):
    lines = ['mode = "observe"']
    if caps:
        lines += ["max_total = 10000", "max_silver_digits = 6"]
    lines += [f'data_dir = "{_toml_path(data_dir)}"',
              f'log_dir = "{_toml_path(tmp_path / "logs")}"']
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_table(data_dir, text=GOOD):
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "price.csv"
    path.write_text(text, encoding="utf-8")
    return path


def cfg_with_table(tmp_path, text=GOOD):
    data_dir = tmp_path / "data"
    write_table(data_dir, text)
    return write_config(tmp_path, data_dir)


def _glyph(digit: int):
    img = np.zeros((3, 2, 3), np.uint8)
    img[0, 0, 0] = digit * 20 + 1
    img[1, 1, 1] = digit * 10 + 2
    return img


def complete_cfg(tmp_path, no_cap=False):
    """A config whose data directory has every template the reference price table needs."""
    data_dir = tmp_path / "data"
    write_table(data_dir)
    store = TemplateStore(data_dir)
    store.add_icon("材料甲", np.full((4, 4, 3), 1, np.uint8))
    store.add_icon("魔兽要诀", np.full((4, 4, 3), 2, np.uint8))
    store.add_variant("魔兽要诀", "技能甲", b"sig-a")
    store.add_variant("魔兽要诀", "技能乙", b"sig-b")
    store.add_summon("召唤兽甲", np.full((4, 4, 3), 3, np.uint8))
    for font in ("qty", "silver"):
        for digit in range(10):
            store.add_glyph(font, str(digit), _glyph(digit))
    return write_config(tmp_path, data_dir, caps=not no_cap)


def cli(argv, game=None, clock=None, input_fn=None):
    """Run main() with output captured and a game factory that never touches the live game."""
    out = io.StringIO()

    def factory():
        if game is None:
            raise AssertionError("the live game must not be opened in tests")
        return game

    with redirect_stdout(out):
        rc = main(argv, game_factory=factory, clock=clock or FakeClock(), input_fn=input_fn)
    return rc, out.getvalue()


def _has_chinese(text: str) -> bool:
    return any("一" <= ch <= "鿿" for ch in text)


def _no_english_boilerplate(text: str) -> bool:
    return not any(fragment in text for fragment in
                   ("invalid choice", "choose from", "required", "unrecognized arguments",
                    "show this help message and exit", "usage:", "positional arguments",
                    "options:"))


# ---- check-table ------------------------------------------------------------------------------------------
def test_check_table_lists_missing_templates(tmp_path):
    rc, out = cli(["check-table", "--config", str(cfg_with_table(tmp_path, GOOD))])
    assert rc == 1 and "材料甲" in out and "召唤兽甲" in out
    assert "魔兽要诀" in out and "qty" in out and "silver" in out
    assert "技能甲" not in out        # hover variants are read from the tooltip text, not enrolled


def test_check_table_passes_when_complete(tmp_path):
    assert cli(["check-table", "--config", str(complete_cfg(tmp_path))])[0] == 0


def test_check_table_names_a_missing_price_file(tmp_path):
    cfg = write_config(tmp_path, tmp_path / "data")
    rc, out = cli(["check-table", "--config", str(cfg)])
    assert rc == 2 and "price.csv" in out


def test_check_table_names_a_bad_price_row(tmp_path):
    rc, out = cli(["check-table", "--config", str(cfg_with_table(tmp_path, GOOD.replace("1000", "一千", 1)))])
    assert rc == 2 and "第 2 行" in out and "单价" in out


def test_check_table_names_a_missing_config(tmp_path):
    rc, out = cli(["check-table", "--config", str(tmp_path / "nope.toml")])
    assert rc == 2 and "配置文件" in out


def test_bad_config_toml_is_reported_in_chinese(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("mode = observe\n", encoding="utf-8")
    rc, out = cli(["run", "--config", str(path)])
    assert rc == 2 and "配置文件" in out


# ---- argument errors and help are Chinese too --------------------------------------------------------------
def test_bad_mode_is_reported_in_chinese():
    rc, out = cli(["run", "--mode", "全自动"])
    assert rc == 2 and _has_chinese(out) and _no_english_boilerplate(out)


def test_missing_required_option_is_reported_in_chinese():
    rc, out = cli(["enroll", "digits", "--text", "1", "--box", "silver"])
    assert rc == 2 and _has_chinese(out) and _no_english_boilerplate(out)


def test_unknown_flag_is_reported_in_chinese():
    rc, out = cli(["check-table", "--nope"])
    assert rc == 2 and _has_chinese(out) and _no_english_boilerplate(out)


def test_help_is_chinese():
    out = io.StringIO()
    with redirect_stdout(out), pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    text = out.getvalue()
    assert excinfo.value.code == 0
    assert _has_chinese(text) and _no_english_boilerplate(text)
    assert "用法：" in text and "选项：" in text


# ---- run --------------------------------------------------------------------------------------------------
def test_run_auto_refuses_when_templates_missing(tmp_path):
    rc, out = cli(["run", "--config", str(cfg_with_table(tmp_path, GOOD)), "--mode", "auto"], game=None)
    assert rc == 2 and "check-table" in out


def test_run_auto_refuses_without_cap(tmp_path):
    rc, out = cli(["run", "--config", str(complete_cfg(tmp_path, no_cap=True)), "--mode", "auto"])
    assert rc == 2 and "max_total" in out


def test_run_refuses_when_no_game_window(tmp_path):
    def factory():
        raise GameUnavailable("没有找到梦幻西游游戏窗口")
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main(["run", "--config", str(complete_cfg(tmp_path))],
                  game_factory=factory, clock=FakeClock())
    assert rc == 2 and "游戏窗口" in out.getvalue()


def test_run_refuses_without_capture_or_input_on_elevation_mismatch(tmp_path, monkeypatch):
    game = ScriptedGame()
    game.win = SimpleNamespace(pid=4242)
    seen = []

    def refuse(pid):
        seen.append(pid)
        raise winapi.ElevationMismatch(winapi.ELEVATION_MISMATCH_MESSAGE)

    monkeypatch.setattr(cli_module, "check_input_elevation", refuse)
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main(["run", "--config", str(complete_cfg(tmp_path))],
                  game_factory=lambda: game, hotkey_factory=_ImmediateStop, clock=FakeClock())
    text = out.getvalue()
    assert rc == 2
    assert seen == [4242]
    assert text.strip() == winapi.ELEVATION_MISMATCH_MESSAGE  # exact text, no added prefix
    assert game.calls == []      # no capture, no window_ok, no input
    assert game.actions == []


class _ImmediateStop:
    """A stop hotkey stand-in that stops the run before it starts (tests never spin)."""

    def __init__(self, text, stop):
        self.text = text
        self.stop = stop

    def start(self):
        self.stop.set()

    def close(self):
        pass


def test_run_starts_and_stops_cleanly(tmp_path):
    game = ScriptedGame()
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main(["run", "--config", str(complete_cfg(tmp_path))],
                  game_factory=lambda: game, hotkey_factory=_ImmediateStop, clock=FakeClock())
    assert rc == 0 and "开始运行" in out.getvalue() and "停止" in out.getvalue()


class _NoopHotkey:
    """A stop hotkey that never fires, so the foreground wait can run to its timeout."""

    def __init__(self, text, stop):
        self.text = text
        self.stop = stop

    def start(self):
        pass

    def close(self):
        pass


class _ForegroundAfter:
    """Wraps a game: window_ok() turns True only after `ready_after` polls (None: never).

    When it first turns True it also sets `stop_event` (if attached), so the subsequent
    `run_forever` exits immediately instead of needing a real trade window.
    """

    def __init__(self, game, ready_after):
        self._game = game
        self._ready_after = ready_after
        self.polls = 0
        self.stop_event = None

    def window_ok(self):
        self.polls += 1
        ready = self._ready_after is not None and self.polls > self._ready_after
        if ready and self.stop_event is not None:
            self.stop_event.set()
        return ready

    def __getattr__(self, name):
        return getattr(self._game, name)


def _attach_stop(game):
    """Hotkey factory: a no-op hotkey that hands the run's stop event to the fake game."""
    def make(text, stop):
        game.stop_event = stop
        return _NoopHotkey(text, stop)
    return make


def test_run_waits_for_the_foreground_window_then_starts(tmp_path, fixture_frame):
    base = ScriptedGame(cursor_world=CursorWorld(offsets=[(14, -6)]))
    base.set_view_frames(items=fixture_frame(1))
    game = _ForegroundAfter(base, ready_after=2)
    clock = FakeClock()
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main(["run", "--config", str(complete_cfg(tmp_path))],
                  game_factory=lambda: game, hotkey_factory=_attach_stop(game), clock=clock)
    text = out.getvalue()
    assert rc == 0
    assert game.polls == 3               # waited through two not-ready polls, then ran
    assert text.count("请在 10 秒内点击游戏窗口，让游戏位于最前；程序会在游戏窗口位于最前时继续。") == 1
    # No input while the game was not in front: the only move is the aim self-check's park, after it.
    assert base.actions == [("move", *park_point())]
    assert base.press_points == []
    assert "等待交易窗口出现" in text    # the run says what it is waiting for once it is ready


def test_run_aborts_without_input_when_foreground_never_arrives(tmp_path):
    base = ScriptedGame()
    game = _ForegroundAfter(base, ready_after=None)
    clock = FakeClock()
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main(["run", "--config", str(complete_cfg(tmp_path))],
                  game_factory=lambda: game, hotkey_factory=_NoopHotkey, clock=clock)
    text = out.getvalue()
    assert rc == 2 and "没有来到最前" in text
    assert text.count("请在") == 1
    assert clock.now() >= 10             # the configured timeout was honoured
    assert base.actions == []


# ---- the aimed run: the startup self-check ---------------------------------------------------------------------
def _aim_game(fixture_frame, world):
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=fixture_frame(1), summons=fixture_frame(6))
    return _ForegroundAfter(game, ready_after=0), game


def _run_aimed(tmp_path, wrapper, extra=""):
    path = complete_cfg(tmp_path)
    if extra:
        path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main(["run", "--config", str(path)],
                  game_factory=lambda: wrapper, hotkey_factory=_attach_stop(wrapper), clock=FakeClock())
    return rc, out.getvalue()


def test_run_prints_the_cursor_offset_and_starts(tmp_path, fixture_frame):
    wrapper, game = _aim_game(fixture_frame, CursorWorld(offsets=[(14, -6)]))
    rc, text = _run_aimed(tmp_path, wrapper)
    assert rc == 0
    assert "光标尖端相对系统指针偏移 (14,-6)；瞄准点击已就绪。" in text
    assert "运行已停止。" in text


def test_run_exits_2_without_pressing_when_the_cursor_is_not_found(tmp_path, fixture_frame):
    wrapper, game = _aim_game(fixture_frame, CursorWorld(sprite_visible=False))
    rc, text = _run_aimed(tmp_path, wrapper)
    assert rc == 2 and "找不到游戏光标" in text
    assert game.press_points == [] and not any(a[0] == "press" for a in game.actions)


def test_a_leftover_aim_clicks_true_in_the_config_is_accepted(tmp_path, fixture_frame):
    wrapper, game = _aim_game(fixture_frame, CursorWorld(offsets=[(14, -6)]))
    rc, text = _run_aimed(tmp_path, wrapper, extra="aim_clicks = true\n")
    assert rc == 0 and "瞄准点击已就绪" in text


def test_aim_clicks_false_in_the_config_is_refused_before_the_game_is_touched(tmp_path, fixture_frame):
    wrapper, game = _aim_game(fixture_frame, CursorWorld(offsets=[(14, -6)]))
    rc, text = _run_aimed(tmp_path, wrapper, extra="aim_clicks = false\n")
    assert rc == 2 and "aim_clicks" in text and "删除" in text
    assert game.calls == []


# ---- per-trade console summary -----------------------------------------------------------------------------
def test_format_outcome_lists_items_summons_total_and_silver():
    reading = TradeReading(
        items=(ItemSlot(0, "known", "飞行符", None, 1), ItemSlot(1, "empty")),
        summons=(SummonSlot(0, "known", "超级神狗"), SummonSlot(1, "empty")),
        other_silver=0,
    )
    line = format_outcome(TradeOutcome("observed", (), 500), reading)

    assert line == "本笔结果：观察｜总价 500｜飞行符×1｜超级神狗｜对方银两 0"


def test_format_outcome_translates_known_reasons():
    line = format_outcome(
        TradeOutcome("rejected", ("UNKNOWN_ITEM", "QTY_UNREADABLE"), None),
        TradeReading(items=(ItemSlot(0, "unknown"),), summons=(), other_silver=None),
    )

    assert "本笔结果：拒绝" in line
    assert "原因：未知物品、数量无法识别" in line
    assert "总价 无" in line


def test_format_outcome_keeps_unknown_reasons_verbatim():
    line = format_outcome(TradeOutcome("rejected", ("CUSTOM_CODE",), None), None)
    assert "原因：CUSTOM_CODE" in line


def test_format_outcome_without_reading_says_none_and_unknown():
    line = format_outcome(TradeOutcome("aborted", ("STOPPED",), None), None)
    assert line == "本笔结果：中止｜总价 无｜原因：已停止｜对方银两 未知"


def test_format_outcome_names_unknown_slots():
    line = format_outcome(
        TradeOutcome("rejected", ("UNKNOWN_ITEM", "UNKNOWN_SUMMON"), 300),
        TradeReading(items=(ItemSlot(0, "unknown"),), summons=(SummonSlot(0, "unknown"),),
                     other_silver=None),
    )
    assert "未知物品" in line and "未知召唤兽" in line
    assert "对方银两 未知" in line


def test_format_outcome_translates_completed():
    line = format_outcome(
        TradeOutcome("completed", (), 500),
        TradeReading(items=(ItemSlot(0, "known", "飞行符", None, 1),), summons=(),
                     other_silver=0),
    )
    assert line.startswith("本笔结果：成交｜总价 500")


def test_format_outcome_includes_ocr_mismatch_detail_and_log_path(tmp_path):
    note = "制造指南书: OCR未匹配：未命中变体，读出「种类 Ⅱ刺，等级 90」"
    reading = TradeReading(
        items=(ItemSlot(0, "unknown", note=note),),
        summons=(),
        other_silver=0,
        unknown_crops={"tooltip0": np.zeros((10, 10, 3), np.uint8)},
    )
    log_path = tmp_path / "20261210" / "115800-a.json"
    line = format_outcome(TradeOutcome("rejected", ("UNKNOWN_ITEM",), None), reading, log_path=log_path)
    assert f"未知物品({note})" in line
    assert "日志 20261210/115800-a.json" in line


def test_format_outcome_hides_generic_unmatched_icon_english_note():
    reading = TradeReading(
        items=(ItemSlot(0, "unknown", note="no enrolled template matches these pixels"),),
        summons=(),
        other_silver=0,
    )
    line = format_outcome(TradeOutcome("rejected", ("UNKNOWN_ITEM",), None), reading)
    assert "｜未知物品｜" in line
    assert "no enrolled template" not in line


def _one_item_cfg(tmp_path, fixture_frame):
    """A config/data dir with one readable trade (精魄灵石 × 1 worth 100) and all glyphs."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "price.csv").write_text(
        "类别,名称,识别方式,变体,单价\n物品,精魄灵石,图标,,100\n", encoding="utf-8")
    store = TemplateStore(data_dir)
    store.add_icon("精魄灵石", crop_slot(fixture_frame(2), 0))
    enroll_sample(crop_qty(fixture_frame(2), "other", 0), store, "qty", "1")
    # Fixture 04's own box shows a clean "100" (fixture 03's last glyph has the caret merged in).
    enroll_sample(crop_silver(fixture_frame(4), "own"), store, "silver", "100")
    for font in ("qty", "silver"):
        for digit in range(10):
            if str(digit) not in store.glyphs(font):
                store.add_glyph(font, str(digit), _glyph(digit))
    return write_config(tmp_path, data_dir)


def test_run_prints_one_summary_line_and_still_writes_the_log(
        tmp_path, fixture_frame, monkeypatch):
    cfg = _one_item_cfg(tmp_path, fixture_frame)
    items, summons = trade_frames(fixture_frame)
    game = ScriptedGame(cursor_world=CursorWorld(offsets=[(14, -6)]))
    game.set_view_frames(items=items, summons=summons)
    # Stop after the single trade's pass so the test does not spin waiting for another window.
    monkeypatch.setattr(cli_module.TradeRunner, "run_forever", lambda self, on_completed=None: self.run_once())

    out = io.StringIO()
    with redirect_stdout(out):
        rc = main(["run", "--config", str(cfg)], game_factory=lambda: game,
                  hotkey_factory=_NoopHotkey, clock=FakeClock())
    text = out.getvalue()

    summaries = [line for line in text.splitlines() if line.startswith("本笔结果：")]
    assert rc == 0
    assert len(summaries) == 1
    assert "观察" in summaries[0] and "总价 100" in summaries[0]

    logs = list((tmp_path / "logs").rglob("*.json"))
    assert len(logs) == 1
    assert json.loads(logs[0].read_text(encoding="utf-8"))["kind"] == "observed"


# ---- enroll -----------------------------------------------------------------------------------------------
def test_cli_enroll_item_from_png(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    png = tmp_path / "icon.png"
    save_png(crop_slot(fixture_frame(2), 0), png)
    rc, out = cli(["enroll", "item", "材料甲", "--config", str(cfg), "--from-png", str(png)])
    assert rc == 0 and "材料甲" in out
    assert TemplateStore(tmp_path / "data").has_icon("材料甲")


def test_cli_enroll_item_refuses_empty_crop(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    png = tmp_path / "empty.png"
    save_png(crop_slot(fixture_frame(1), 0), png)
    rc, out = cli(["enroll", "item", "材料甲", "--config", str(cfg), "--from-png", str(png)])
    assert rc == 2 and "空" in out


def test_cli_enroll_digits_parks_and_reads_the_qty_box(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(2))
    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "qty",
                   "--text", "1", "--box", "qty:0"], game=game)
    assert rc == 0 and "qty" in out
    assert set(TemplateStore(tmp_path / "data").glyphs("qty")) == {"1"}
    assert game.actions == [("move", *park_point())]   # qty: no click, no backspaces, no typing


def test_cli_enroll_digits_silver_clears_and_types_the_value(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    frame = fixture_frame(4)
    one, zero = segment_glyphs(crop_silver(frame, "own"))[:2]
    game = ScriptedGame(silver_glyphs={"1": one, "0": zero},
                        cursor_world=CursorWorld(offsets=[(14, -6)], ibeam_over_text=True))
    game.set_view_frames(items=frame)
    game.set_own_silver("11")            # a value the operator left in the box before enrolling

    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "silver",
                   "--text", "100", "--box", "silver"], game=game)

    assert rc == 0 and "已自动清空并输入" in out
    rect = silver_rect("own")
    # One aimed press into the right half of the box (where the caret lands behind the old text), and
    # only then the clearing, the typing and the park.
    assert len(game.press_points) == 1
    px, py = game.press_points[0]
    assert rect.x + rect.w // 2 <= px < rect.x + rect.w and rect.y <= py < rect.y + rect.h
    assert game.actions[-3:] == [("backspaces", 16), ("type", "100"), ("move", *park_point())]
    assert game.actions.index(("press",)) < game.actions.index(("backspaces", 16))
    assert game.own_silver_text == "100"      # the old value was cleared, not appended to
    glyphs = TemplateStore(tmp_path / "data").glyphs("silver")
    assert set(glyphs) == {"1", "0"}
    assert np.array_equal(glyphs["1"], one) and np.array_equal(glyphs["0"], zero)


def test_cli_enroll_digits_silver_help_says_it_types_for_you():
    out = io.StringIO()
    with redirect_stdout(out), pytest.raises(SystemExit) as excinfo:
        main(["enroll", "digits", "--help"])
    assert excinfo.value.code == 0
    assert "由程序自动点击、清空并输入" in out.getvalue()


@pytest.mark.parametrize("text", ["", "1a", "１２"])
def test_cli_enroll_digits_rejects_bad_text_before_any_input(tmp_path, fixture_frame, text):
    cfg = cfg_with_table(tmp_path)
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(2))
    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "silver",
                   "--text", text, "--box", "silver"], game=game)
    assert rc == 2 and "0-9" in out and _has_chinese(out)
    assert game.actions == []                 # no click / backspace / type
    assert game.calls == []                   # the game is not even opened
    assert TemplateStore(tmp_path / "data").glyphs("silver") == {}


def test_cli_enroll_digits_silver_failure_saves_a_diagnostic(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    oversized = np.full((13, 16, 3), 255, np.uint8)   # taller and wider than one digit
    game = ScriptedGame(silver_glyphs={"5": oversized},
                        cursor_world=CursorWorld(offsets=[(14, -6)], ibeam_over_text=True))
    game.set_view_frames(items=fixture_frame(1))

    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "silver",
                   "--text", "5", "--box", "silver"], game=game)

    assert rc == 2 and "第 1 个" in out
    assert "字形尺寸（高×宽）：13×16" in out
    assert "宽<2" in out and "高<5" in out and "宽>14" in out and "高>12" in out
    files = list((tmp_path / "logs" / "diag").glob("enroll-*-silver-5.png"))
    assert len(files) == 1 and str(files[0]) in out
    assert TemplateStore(tmp_path / "data").glyphs("silver") == {}


def _touching_qty_frame(fixture_frame):
    frame = fixture_frame(1).copy()
    rect = qty_rect("other", 0)
    one = segment_glyphs(crop_qty(fixture_frame(2), "other", 0))[0]
    zero = segment_glyphs(crop_silver(fixture_frame(2), "other"))[0]
    box = paste_glyphs(crop_qty(fixture_frame(1), "other", 0), [one, zero])
    frame[rect.y:rect.y + rect.h, rect.x:rect.x + rect.w] = box
    return frame


def test_cli_enroll_digits_confirms_a_touching_split(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    args = ["enroll", "digits", "--config", str(cfg), "--font", "qty",
            "--text", "10", "--box", "qty:0"]

    declined = ScriptedGame()
    declined.set_view_frames(items=_touching_qty_frame(fixture_frame))
    prompts = []
    rc, out = cli(args, game=declined,
                  input_fn=lambda prompt: prompts.append(prompt) or "n")
    assert rc == 2 and "未确认" in out
    assert prompts and "检测到 1 段" in prompts[0] and "切分列" in prompts[0]
    assert TemplateStore(tmp_path / "data").glyphs("qty") == {}

    accepted = ScriptedGame()
    accepted.set_view_frames(items=_touching_qty_frame(fixture_frame))
    rc, out = cli(args, game=accepted, input_fn=lambda _prompt: "是")
    assert rc == 0
    assert set(TemplateStore(tmp_path / "data").glyphs("qty")) == {"1", "0"}


def test_cli_enroll_digits_stops_when_window_leaves_during_poll(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)

    class LosingWindowGame(ScriptedGame):
        """window_ok() turns false on the second check after the first captured frame."""

        def __init__(self):
            super().__init__()
            self._captured = 0
            self._checks_after_capture = 0

        def capture(self):
            image = super().capture()
            self._captured += 1
            return image

        def window_ok(self):
            if self._captured:
                self._checks_after_capture += 1
                if self._checks_after_capture >= 2:
                    return False
            return super().window_ok()

    game = LosingWindowGame()
    game.set_view_frames(items=_touching_qty_frame(fixture_frame))
    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "qty",
                   "--text", "10", "--box", "qty:0"], game=game,
                  input_fn=lambda _prompt: "y")
    assert rc == 2 and "操作失败" in out
    assert TemplateStore(tmp_path / "data").glyphs("qty") == {}


def _variant_game(tmp_path, fixture_frame, world=None) -> ScriptedGame:
    """Slot 0 holds an enrolled 魔兽要诀 and shows fixture 07's tooltip when hovered by the cursor tip."""
    idle = three_item_base(fixture_frame)
    TemplateStore(tmp_path / "data").add_icon("魔兽要诀", crop_slot(idle, 0))
    game = ScriptedGame(cursor_world=world if world is not None else CursorWorld())
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, fixture_frame(7), 0)})
    return game


def test_cli_enroll_variant_saves_template_and_screenshot(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    game = _variant_game(tmp_path, fixture_frame)
    rc, out = cli(["enroll", "variant", "魔兽要诀", "技能甲", "--slot", "0",
                   "--config", str(cfg)], game=game)
    assert rc == 0 and "技能甲" in out and game.press_points == []
    image_path = tmp_path / "data" / "魔兽要诀-技能甲.png"
    assert str(image_path) in out and "确认" in out
    store = TemplateStore(tmp_path / "data")
    assert store.variants("魔兽要诀") == ["技能甲"]
    assert image_path.exists()


def test_cli_enroll_variant_refuses_when_the_cursor_cannot_be_found(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    game = _variant_game(tmp_path, fixture_frame, CursorWorld(sprite_visible=False))
    rc, out = cli(["enroll", "variant", "魔兽要诀", "技能甲", "--slot", "0",
                   "--config", str(cfg)], game=game)
    assert rc == 2 and "找不到游戏光标" in out and _has_chinese(out)
    assert ("press",) not in game.actions
    assert TemplateStore(tmp_path / "data").variants("魔兽要诀") == []


@pytest.mark.parametrize("args", [
    ["enroll", "item", "材料甲", "--slot", "0"],
    ["enroll", "summon", "召唤兽甲", "--row", "0"],
    ["enroll", "variant", "魔兽要诀", "技能甲", "--slot", "0"],
    ["enroll", "digits", "--font", "qty", "--text", "1", "--box", "qty:0"],
])
def test_enroll_live_path_refuses_without_input_on_elevation_mismatch(
        tmp_path, monkeypatch, args):
    game = ScriptedGame()
    game.win = SimpleNamespace(pid=4242)
    seen = []

    def refuse(pid):
        seen.append(pid)
        raise winapi.ElevationMismatch(winapi.ELEVATION_MISMATCH_MESSAGE)

    monkeypatch.setattr(cli_module, "check_input_elevation", refuse)
    rc, out = cli([*args, "--config", str(cfg_with_table(tmp_path))], game=game)

    assert rc == 2
    assert seen == [4242]
    assert out.strip() == winapi.ELEVATION_MISMATCH_MESSAGE
    assert game.calls == []      # no move/capture/window_ok
    assert game.actions == []    # no input


@pytest.mark.parametrize("kind,args", [
    pytest.param("item", ["enroll", "item", "材料甲", "--slot", "0"], id="item"),
    pytest.param("summon", ["enroll", "summon", "召唤兽甲", "--row", "0"], id="summon"),
    pytest.param("variant", ["enroll", "variant", "魔兽要诀", "技能甲", "--slot", "0"], id="variant"),
    pytest.param("digits", ["enroll", "digits", "--font", "qty", "--text", "1",
                            "--box", "qty:0"], id="digits"),
])
def test_live_enroll_waits_for_foreground_then_proceeds(kind, args, tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    base = ScriptedGame()
    if kind == "item":
        base.set_view_frames(items=fixture_frame(2))
    elif kind == "summon":
        base.set_view_frames(items=fixture_frame(6))
    elif kind == "variant":
        base = _variant_game(tmp_path, fixture_frame)
    else:  # digits
        base.set_view_frames(items=fixture_frame(2))
    game = _ForegroundAfter(base, ready_after=2)
    clock = FakeClock()
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main([*args, "--config", str(cfg)], game_factory=lambda: game, clock=clock)

    text = out.getvalue()
    assert rc == 0
    # Two not-ready polls, then ready; the digits command checks the window once more right
    # before its first captured frame (the polling guard).
    if kind == "variant":
        assert game.polls > 3                # the aimed hover's guards ask window_ok() as well
    else:
        assert game.polls == (4 if kind == "digits" else 3)
    assert clock.now() >= 0.4              # the wait advanced the fake clock by two polls
    assert text.count(winapi.foreground_hint(10)) == 1
    assert base.actions                    # the enroll proceeded after the wait


@pytest.mark.parametrize("kind,args", [
    pytest.param("item", ["enroll", "item", "材料甲", "--slot", "0"], id="item"),
    pytest.param("summon", ["enroll", "summon", "召唤兽甲", "--row", "0"], id="summon"),
    pytest.param("variant", ["enroll", "variant", "魔兽要诀", "技能甲", "--slot", "0"], id="variant"),
    pytest.param("digits", ["enroll", "digits", "--font", "qty", "--text", "1",
                            "--box", "qty:0"], id="digits"),
])
def test_live_enroll_times_out_without_input(kind, args, tmp_path):
    cfg = cfg_with_table(tmp_path)
    base = ScriptedGame()
    game = _ForegroundAfter(base, ready_after=None)
    clock = FakeClock()
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main([*args, "--config", str(cfg)], game_factory=lambda: game, clock=clock)

    text = out.getvalue()
    assert rc == 2
    assert "未执行录入" in text
    assert _has_chinese(text)
    assert text.count(winapi.foreground_hint(10)) == 1
    assert clock.now() >= 10               # the configured timeout was honoured
    assert base.actions == []              # no input
    assert base.calls == []                # no capture, no move


def test_enroll_from_png_needs_no_game_and_no_elevation_check(
        tmp_path, monkeypatch, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    png = tmp_path / "icon.png"
    save_png(crop_slot(fixture_frame(2), 0), png)
    checked = []
    waits = []
    monkeypatch.setattr(cli_module, "check_input_elevation", lambda pid: checked.append(pid))
    monkeypatch.setattr(cli_module, "wait_for_foreground", lambda *a, **k: waits.append(1))

    # game=None makes the factory raise: this path must never open the game.
    rc, out = cli(["enroll", "item", "材料甲", "--config", str(cfg),
                   "--from-png", str(png)])

    assert rc == 0 and "材料甲" in out
    assert checked == []
    assert waits == []                     # never waits for the game foreground


def test_reason_translations_cover_the_aim_reasons():
    from mhxy_trade.cli import _REASON_ZH
    assert _REASON_ZH["AIM_FAILED"] == "瞄准失败"
    assert _REASON_ZH["AIM_CURSOR_LOST"] == "找不到游戏光标，已停止"


def test_enroll_silver_types_nothing_when_the_cursor_cannot_be_found(tmp_path, fixture_frame):
    cfg = cfg_with_table(tmp_path)
    game = ScriptedGame(silver_glyphs={"5": np.full((8, 4, 3), 255, np.uint8)},
                        cursor_world=CursorWorld(sprite_visible=False))
    game.set_view_frames(items=fixture_frame(1))

    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "silver",
                   "--text", "5", "--box", "silver"], game=game)

    assert rc == 2 and "找不到游戏光标" in out
    assert not any(a[0] in ("press", "type", "backspaces") for a in game.actions)
    assert TemplateStore(tmp_path / "data").glyphs("silver") == {}


def test_enroll_silver_types_nothing_when_the_box_cannot_be_aimed(tmp_path, fixture_frame):
    # The trade window is not on screen: the guarded aim refuses before any press, clear or typing.
    cfg = cfg_with_table(tmp_path)
    game = ScriptedGame(silver_glyphs={"5": np.full((8, 4, 3), 255, np.uint8)},
                        cursor_world=CursorWorld(offsets=[(14, -6)]))
    game.set_view_frames(items=fixture_frame(1))
    game.close_trade_window_when(lambda g: any(c[0] == "move" and c[1:] != park_point() for c in g.calls))

    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "silver",
                   "--text", "5", "--box", "silver"], game=game)

    assert rc == 2 and "没有输入任何内容" in out
    assert not any(a[0] in ("press", "type", "backspaces") for a in game.actions)


def test_enroll_silver_guard_failure_keeps_the_rejected_frame(tmp_path, fixture_frame):
    # The trade window is already gone when the pre-aim guard samples the screen.  The message alone
    # cannot tell whether the window closed, the capture went stale or the band was covered, so the
    # guard must also keep the very frame it rejected, plus a short reason, under logs/diag.
    cfg = cfg_with_table(tmp_path)
    game = ScriptedGame(silver_glyphs={"5": np.full((8, 4, 3), 255, np.uint8)},
                        cursor_world=CursorWorld(offsets=[(14, -6)]))
    game.set_view_frames(items=fixture_frame(1))
    game.close_trade_window()

    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "silver",
                   "--text", "5", "--box", "silver"], game=game)

    assert rc == 2 and "没有输入任何内容" in out
    files = sorted((tmp_path / "logs" / "diag").glob("silver-guard-*.png"))
    assert len(files) == 1
    assert str(files[0]).replace("\\", "/") in out.replace("\\", "/")
    assert "标题栏" in out
    assert not any(a[0] in ("press", "type", "backspaces") for a in game.actions)
    assert TemplateStore(tmp_path / "data").glyphs("silver") == {}


def test_enroll_silver_guard_reports_an_unusable_window(tmp_path, fixture_frame, monkeypatch):
    # The window vanished between the foreground wait and the guard: the message must say that, and
    # a best-effort capture is still kept so the refusal can be checked against the real screen.
    cfg = cfg_with_table(tmp_path)
    game = ScriptedGame(silver_glyphs={"5": np.full((8, 4, 3), 255, np.uint8)},
                        cursor_world=CursorWorld(offsets=[(14, -6)]), window_ok_flag=False)
    game.set_view_frames(items=fixture_frame(1))
    monkeypatch.setattr(cli_module, "wait_for_foreground", lambda *a, **k: True)

    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "silver",
                   "--text", "5", "--box", "silver"], game=game)

    assert rc == 2 and "游戏窗口当前不可用" in out
    assert len(list((tmp_path / "logs" / "diag").glob("silver-guard-*.png"))) == 1
    assert not any(a[0] in ("press", "type", "backspaces") for a in game.actions)


def _drag_dialog(frame, dx: int, dy: int):
    from mhxy_trade.layout import dialog_rect, reset_trade_origin
    reset_trade_origin()
    r = dialog_rect()
    out = frame.copy()
    patch = frame[r.y:r.y + r.h, r.x:r.x + r.w].copy()
    out[r.y:r.y + r.h, r.x:r.x + r.w] = 0
    out[r.y + dy:r.y + dy + r.h, r.x + dx:r.x + dx + r.w] = patch
    return out


def test_enroll_digits_reads_a_dragged_trade_window(tmp_path, fixture_frame):
    # Real-machine 2026-12-09: the player had dragged the trade dialog (-27, -8); the fixed-coordinate
    # crop would have read the wrong pixels.  The capture box is now resolved after the window was
    # located in the frame, so the quantity box is read where it actually is.
    cfg = cfg_with_table(tmp_path)
    moved = _drag_dialog(fixture_frame(2), -30, 18)   # other side's first quantity box shows "1"
    game = ScriptedGame()
    game.set_view_frames(items=moved)

    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "qty",
                   "--text", "1", "--box", "qty:0"], game=game)

    assert rc == 0, out
    assert set(TemplateStore(tmp_path / "data").glyphs("qty")) == {"1"}


def test_enroll_digits_silver_aims_at_a_dragged_trade_window(tmp_path, fixture_frame):
    # _press_silver_box must locate the dragged trade window before computing silver_rect("own"),
    # otherwise the aimed click targets the old reference coordinates and misses the edit box.
    from mhxy_trade.layout import reset_trade_origin, set_trade_origin

    cfg = cfg_with_table(tmp_path)
    frame = fixture_frame(4)
    one, zero = segment_glyphs(crop_silver(frame, "own"))[:2]
    dx, dy = -40, -30
    moved = _drag_dialog(frame, dx, dy)
    game = ScriptedGame(silver_glyphs={"1": one, "0": zero},
                        cursor_world=CursorWorld(offsets=[(14, -6)], ibeam_over_text=True))
    game.set_view_frames(items=moved)
    set_trade_origin((dx, dy))
    game.set_own_silver("11")
    reset_trade_origin()

    rc, out = cli(["enroll", "digits", "--config", str(cfg), "--font", "silver",
                   "--text", "10", "--box", "silver"], game=game)

    assert rc == 0, out
    set_trade_origin((dx, dy))
    rect = silver_rect("own")
    px, py = game.press_points[-1]
    assert rect.x + rect.w // 2 <= px < rect.x + rect.w and rect.y <= py < rect.y + rect.h
    assert set(TemplateStore(tmp_path / "data").glyphs("silver")) == {"1", "0"}


def test_enroll_item_and_summon_read_a_dragged_trade_window(tmp_path, fixture_frame):
    from mhxy_trade.layout import reset_trade_origin
    from tests.helpers import crop_row

    cfg = cfg_with_table(tmp_path)
    dx, dy = -30, 18
    expected_icon = crop_slot(fixture_frame(2), 0)
    expected_row = crop_row(fixture_frame(6), 0)

    item_game = ScriptedGame()
    item_game.set_view_frames(items=_drag_dialog(fixture_frame(2), dx, dy))
    rc, out = cli(["enroll", "item", "材料甲", "--config", str(cfg), "--slot", "0"], game=item_game)
    assert rc == 0, out
    assert TemplateStore(tmp_path / "data").match_icon(expected_icon) == ["材料甲"]

    reset_trade_origin()
    summon_game = ScriptedGame()
    summon_game.set_view_frames(items=_drag_dialog(fixture_frame(6), dx, dy))
    rc, out = cli(["enroll", "summon", "召唤兽甲", "--config", str(cfg), "--row", "0"], game=summon_game)
    assert rc == 0, out
    assert TemplateStore(tmp_path / "data").match_summon(expected_row) == ["召唤兽甲"]


# ---- store --------------------------------------------------------------------------------------------------
def _store_cfg(tmp_path):
    return write_config(tmp_path, tmp_path / "data")


def test_store_subcommand_reports_not_needed(tmp_path, monkeypatch, capsys):
    world = ScriptedStorageWorld(tmp_path, occupied=16)
    monkeypatch.setattr(cli_module, "build_aimer",
                        lambda game, cfg, clock: (DirectAimer(), (0, 0)))
    rc = main(["store", "--config", str(_store_cfg(tmp_path))],
              game_factory=lambda: world, hotkey_factory=_NoopHotkey, clock=FakeClock())
    out = capsys.readouterr().out
    assert rc == 0
    assert "不需要存仓" in out
    assert world.keys == [("alt", "e"), ("alt", "e")]


def test_store_subcommand_reports_a_stored_run(tmp_path, monkeypatch, capsys):
    world = ScriptedStorageWorld(tmp_path, occupied=18)
    monkeypatch.setattr(cli_module, "build_aimer",
                        lambda game, cfg, clock: (DirectAimer(), (0, 0)))
    rc = main(["store", "--config", str(_store_cfg(tmp_path))],
              game_factory=lambda: world, hotkey_factory=_NoopHotkey, clock=FakeClock())
    out = capsys.readouterr().out
    assert rc == 0
    assert "存仓完成" in out and "16 件" in out


def test_store_subcommand_returns_1_on_a_failed_run(tmp_path, monkeypatch, capsys):
    world = ScriptedStorageWorld(tmp_path, occupied=18, teleport_captures=None)
    monkeypatch.setattr(cli_module, "build_aimer",
                        lambda game, cfg, clock: (DirectAimer(), (0, 0)))
    rc = main(["store", "--config", str(_store_cfg(tmp_path))],
              game_factory=lambda: world, hotkey_factory=_NoopHotkey, clock=FakeClock())
    out = capsys.readouterr().out
    assert rc == 1
    assert "存仓失败" in out and "传送超时" in out


def test_format_storage_outcome_keeps_reason_when_detail_is_only_screenshot():
    outcome = StorageOutcome("failed", 0, None, ("BAG_NOT_OPENED",), "截图 logs/diag/x.png")
    line = cli_module.format_storage_outcome(outcome)
    assert line == "存仓失败：背包没有打开；截图 logs/diag/x.png"


# ---- run: the automatic storage hook ------------------------------------------------------------------------
def _auto_cfg(tmp_path):
    path = complete_cfg(tmp_path)
    text = path.read_text(encoding="utf-8").replace('mode = "observe"', 'mode = "auto"')
    path.write_text(text + "storage_threshold = 17\n", encoding="utf-8")
    return path


def _fake_storage(outcomes):
    made = []

    class FakeStorage:
        def __init__(self, game, aimer, cfg, clock, stop, *, threshold=17, status=None, log=None):
            made.append({"threshold": threshold, "calls": 0})

        def check_and_run(self, *, skip_if_trade_window=False):
            made[-1]["calls"] += 1
            return outcomes.pop(0) if outcomes else StorageOutcome(kind="not_needed", occupied=0)

    return made, FakeStorage


def test_run_auto_checks_storage_at_start_and_after_a_completed_trade(tmp_path, monkeypatch, capsys):
    made, FakeStorage = _fake_storage([StorageOutcome(kind="not_needed", occupied=3),
                                       StorageOutcome(kind="stored", stored=16, occupied=18)])
    monkeypatch.setattr(cli_module, "StorageRunner", FakeStorage)
    monkeypatch.setattr(cli_module, "build_aimer", lambda *a: (DirectAimer(), (0, 0)))
    monkeypatch.setattr(cli_module.TradeRunner, "run_forever",
                        lambda self, on_completed=None: on_completed and on_completed())
    rc = main(["run", "--config", str(_auto_cfg(tmp_path))],
              game_factory=lambda: ScriptedGame(), hotkey_factory=_NoopHotkey, clock=FakeClock())
    out = capsys.readouterr().out
    assert rc == 0
    assert len(made) == 1 and made[0]["threshold"] == 17 and made[0]["calls"] == 2
    assert "存仓完成：存入 16 件" in out


def test_run_observe_never_checks_storage(tmp_path, monkeypatch, capsys):
    made, FakeStorage = _fake_storage([])
    monkeypatch.setattr(cli_module, "StorageRunner", FakeStorage)
    monkeypatch.setattr(cli_module, "build_aimer", lambda *a: (DirectAimer(), (0, 0)))
    monkeypatch.setattr(cli_module.TradeRunner, "run_forever",
                        lambda self, on_completed=None: None)
    rc = main(["run", "--config", str(complete_cfg(tmp_path))],
              game_factory=lambda: ScriptedGame(), hotkey_factory=_NoopHotkey, clock=FakeClock())
    assert rc == 0 and made == []


def test_loading_a_changwan_config_selects_the_client(tmp_path):
    from mhxy_trade.cli import _load_config
    from mhxy_trade.layout import slot_rect
    from mhxy_trade.model import Rect
    from mhxy_trade.server import get_server

    path = tmp_path / "config.toml"
    path.write_text('mode = "observe"\nserver = "changwan"\n', encoding="utf-8")
    cfg = _load_config(path)
    assert cfg.server == "changwan"
    assert get_server() == "changwan"
    assert slot_rect("own", 0) == Rect(264, 336, 56, 56)


# ---- background mode and --hwnd -----------------------------------------------------------------------------
def _game_window(hwnd: int, title: str):
    from mhxy_trade.layout import CLIENT_SIZE
    from mhxy_trade.model import Rect
    from mhxy_trade.winapi import GameWindow
    return GameWindow(hwnd, title, "MHXYMainFrame", 10, Rect(0, 0, *CLIENT_SIZE))


def test_run_and_store_accept_background_and_a_window_handle():
    parser = cli_module._build_parser()
    run = parser.parse_args(["run", "--background", "--hwnd", "0x1a2b"])
    assert run.background is True and run.hwnd == 0x1A2B
    store = parser.parse_args(["store", "--hwnd", "6683"])
    assert store.background is False and store.hwnd == 6683


def test_a_bad_window_handle_is_refused_before_the_game_is_touched(tmp_path):
    rc, out = cli(["run", "--config", str(complete_cfg(tmp_path)), "--hwnd", "窗口"], game=object())
    assert rc == 2 and "句柄" in out


def test_hwnd_picks_one_window_and_no_hwnd_refuses_ambiguity(monkeypatch):
    w1 = _game_window(0x201, "梦幻西游 ONLINE - (山东5区[威海卫] - 甲[1])")
    w2 = _game_window(0x202, "梦幻西游 ONLINE - (北京1区[太和殿] - 乙[2])")
    monkeypatch.setattr(cli_module, "find_game_windows", lambda: [w1, w2])
    assert cli_module._pick_game_window(0x202) is w2
    with pytest.raises(GameUnavailable) as raised:
        cli_module._pick_game_window(None)
    message = str(raised.value)
    assert "--hwnd" in message and "0x201" in message and "0x202" in message


def test_run_background_skips_the_foreground_wait(tmp_path, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("后台运行不应等待游戏窗口到最前")
    monkeypatch.setattr(cli_module, "wait_for_foreground", boom)
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main(["run", "--config", str(complete_cfg(tmp_path)), "--background"],
                  game_factory=lambda: ScriptedGame(), hotkey_factory=_ImmediateStop, clock=FakeClock())
    assert rc == 0 and "后台" in out.getvalue()


def test_store_background_skips_the_foreground_wait(tmp_path, monkeypatch, capsys):
    def boom(*_args, **_kwargs):
        raise AssertionError("后台存仓不应等待游戏窗口到最前")
    monkeypatch.setattr(cli_module, "wait_for_foreground", boom)
    monkeypatch.setattr(cli_module, "build_aimer", lambda game, cfg, clock: (DirectAimer(), (0, 0)))
    world = ScriptedStorageWorld(tmp_path, occupied=16)
    rc = main(["store", "--config", str(_store_cfg(tmp_path)), "--background"],
              game_factory=lambda: world, hotkey_factory=_NoopHotkey, clock=FakeClock())
    out = capsys.readouterr().out
    assert rc == 0 and "不需要存仓" in out and "后台" in out
