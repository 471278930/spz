"""The live aimed-click check (tools/aim_check.py): only its pure verdict runs without the game."""
from __future__ import annotations

import ast
import importlib.util
import py_compile
import sys
from pathlib import Path

import numpy as np
import pytest

from mhxy_trade.aiming import Aimer, SpriteFinder
from mhxy_trade.layout import cancel_button_rect, silver_rect, tab_rect, trade_button_rect
from tests.fakes import CFG, CursorWorld, FakeClock, ScriptedGame, trade_frames

TOOL = Path(__file__).resolve().parent.parent / "tools" / "aim_check.py"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("aim_check_under_test", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module       # dataclasses resolves string annotations through sys.modules
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


def test_verdict_passes_only_on_full_first_attempt_hits(tool):
    passed = tool.verdict(20, 20, 20, 20)
    assert passed.startswith("通过") and "20/20" in passed

    tabs_short = tool.verdict(19, 20, 20, 20)
    assert tabs_short.startswith("未通过")
    assert "19/20" in tabs_short and "95%" in tabs_short and "20/20" in tabs_short

    boxes_short = tool.verdict(20, 20, 19, 20)
    assert boxes_short.startswith("未通过")
    assert "19/20" in boxes_short and "95%" in boxes_short


def test_verdict_never_passes_without_measurements(tool):
    assert tool.verdict(0, 0, 0, 0).startswith("未通过")
    assert tool.verdict(20, 20, 0, 0).startswith("未通过")


def test_aim_check_compiles_and_never_references_the_trade_or_cancel_buttons(tmp_path):
    py_compile.compile(str(TOOL), cfile=str(tmp_path / "aim_check.pyc"), doraise=True)
    source = TOOL.read_text(encoding="utf-8")
    forbidden = {"trade_button_rect", "cancel_button_rect"}
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.alias):
            names.add(node.name)
    assert not (names & forbidden)
    assert not any(word in source for word in forbidden)


# ---- the check's own logic, driven against the scripted cursor world ---------------------------------------------
FAR = (14, -20)     # far enough that a click at the OS pointer cannot reach the control


def _session(tool, fixture_frame, world):
    items, summons = trade_frames(fixture_frame)
    game = ScriptedGame({"1": np.full((9, 6, 3), 255, np.uint8)}, cursor_world=world)
    game.set_view_frames(items=items, summons=summons)
    clock = FakeClock()
    return tool.Session(game, Aimer(SpriteFinder.from_assets(), clock), clock, CFG), game


def _in(rect, point):
    return rect.x <= point[0] < rect.x + rect.w and rect.y <= point[1] < rect.y + rect.h


def test_the_check_hits_every_control_first_time_in_a_clean_world(tool, fixture_frame):
    session, game = _session(tool, fixture_frame, CursorWorld(offsets=[FAR]))
    tabs = tool._tab_stage(session)
    neutral = tool._neutral_stage(session)
    assert tool._fill_silver(session, "1")
    boxes = tool._box_stage(session)
    assert [len(tabs), len(neutral), len(boxes)] == [20, 10, 20]
    assert all(c.hit for c in tabs + neutral + boxes)
    assert tool.verdict(sum(c.hit for c in tabs), len(tabs), sum(c.hit for c in boxes), len(boxes)).startswith("通过")
    assert not game.own_confirm_checked            # ticked and unticked ten times each
    # The check never touches the two buttons that would end or settle the trade.
    assert not any(_in(trade_button_rect(), p) or _in(cancel_button_rect(), p) for p in game.press_points)


def test_a_click_that_changes_nothing_cannot_pass_as_a_hit(tool, fixture_frame):
    # A game that clicks where the OS pointer is, not where its sprite's tip is: the closed loop puts
    # the tip on the tab, the press lands 20 px away, and the view does not change.  Targeting "the view
    # that is not showing" means a miss can never be mistaken for a hit.
    session, game = _session(tool, fixture_frame, CursorWorld(offsets=[FAR], hit="pointer"))
    tabs = tool._tab_stage(session)
    assert len(tabs) == 20 and not any(c.hit for c in tabs)
    assert {c.outcome for c in tabs} == {"pressed"}
    assert tool.verdict(0, 20, 20, 20).startswith("未通过")


def test_a_missed_tab_click_is_followed_by_the_same_target_not_a_free_pass(tool, fixture_frame):
    session, game = _session(tool, fixture_frame, CursorWorld(offsets=[FAR]))
    game._swallow_tab_clicks = 1                    # the game ignores the first tab click
    tabs = tool._tab_stage(session)
    assert [c.hit for c in tabs[:3]] == [False, True, True] and sum(c.hit for c in tabs) == 19
    first, second, third = game.press_points[:3]
    assert _in(tab_rect("summons"), first) and _in(tab_rect("summons"), second)   # tried again, same tab
    assert _in(tab_rect("items"), third)


def test_the_silver_box_is_aimed_with_the_ibeam_and_the_typing_is_checked(tool, fixture_frame):
    session, game = _session(tool, fixture_frame, CursorWorld(offsets=[FAR]))
    record = []
    assert tool._fill_silver(session, "1", record)
    assert len(record) == 1 and record[0].hit
    assert game.own_silver_text == "1"
    silver_presses = [p for p in game.press_points if _in(silver_rect("own"), p)]
    assert len(silver_presses) == 1


def test_a_partial_stage_survives_an_abort(tool, fixture_frame):
    session, game = _session(tool, fixture_frame, CursorWorld(offsets=[FAR]))
    done = []
    real_click = session.click
    count = [0]

    def click(*args, **kwargs):
        count[0] += 1
        if count[0] == 4:
            game.close_trade_window_when(lambda g: True)
        return real_click(*args, **kwargs)

    session.click = click
    with pytest.raises(tool.Abort):
        tool._tab_stage(session, done)
    assert 1 <= len(done) < 20


def test_the_check_stops_when_the_trade_window_is_gone(tool, fixture_frame):
    session, game = _session(tool, fixture_frame, CursorWorld(offsets=[FAR]))
    game.close_trade_window_when(lambda g: True)
    with pytest.raises(tool.Abort):
        tool._tab_stage(session)
    assert game.press_points == []


def test_summarize_reports_rates_steps_and_why_clicks_missed(tool):
    clicks = [tool.Click(True, "pressed", 2, 3.0), tool.Click(True, "pressed", 3, 5.0),
              tool.Click(False, "CURSOR_NOT_FOUND", 0, 4.0), tool.Click(False, "pressed", 2, 4.0)]
    line = tool.summarize("标签往返", clicks)
    assert "2/4（50%）" in line and "平均测量 2.3 次" in line and "平均耗时 4.0 秒" in line
    assert "找不到游戏光标 ×1" in line and "已点击但未命中 ×1" in line
