"""The probe must never capture while another window covers the game.

``grab`` captures the screen rather than the window surface, so a covered game yields a uniform
garbage frame and huge diffs.  These tests inject a fake clock and a fake winapi; no real window,
capture or input is touched.
"""

import numpy as np
import pytest

from mhxy_trade import winapi
from mhxy_trade.layout import CLIENT_SIZE
from mhxy_trade.model import Rect
from mhxy_trade.winapi import GameWindow
from tests.fakes import FakeClock
from tools import probe


def _record(log: list, entry, value):
    """Append an action to the shared log, then return the value the stub should return."""
    log.append(entry)
    return value


class _ForegroundAfter:
    """A game whose window_ok() turns True only after `ready_after` polls (None: never)."""

    def __init__(self, ready_after: int | None) -> None:
        self.ready_after = ready_after
        self.polls = 0

    def window_ok(self) -> bool:
        self.polls += 1
        return self.ready_after is not None and self.polls > self.ready_after


def test_ensure_foreground_raises_when_window_never_comes_to_front(capsys):
    game = _ForegroundAfter(ready_after=None)
    clock = FakeClock()
    with pytest.raises(probe.ForegroundGateError) as excinfo:
        probe.ensure_foreground(game, 0.5, clock)
    assert clock.now() == pytest.approx(0.6)
    assert "未采集" in str(excinfo.value)
    out = capsys.readouterr().out
    assert "请在 0.5 秒内点击游戏窗口" in out
    assert out.count("请在 0.5 秒内点击游戏窗口") == 1  # the instruction is shown once


def test_ensure_foreground_returns_once_the_window_is_in_front():
    game = _ForegroundAfter(ready_after=2)
    clock = FakeClock()
    probe.ensure_foreground(game, 10, clock)
    assert game.polls == 3
    assert clock.now() == pytest.approx(0.4)


def test_require_foreground_rejects_a_covered_window():
    with pytest.raises(probe.ForegroundGateError):
        probe.require_foreground(_ForegroundAfter(ready_after=None))


class _TabGame:
    """A fake game for probe.switch_view: capture() returns the current view string."""

    def __init__(self, swallow: int, switched_to: str = "summons") -> None:
        self.swallow = swallow
        self.switched_to = switched_to
        self.view = "items"
        self.clicks: list[tuple[int, int]] = []
        self.captures = 0

    def click(self, x: int, y: int) -> None:
        self.clicks.append((x, y))
        if self.swallow > 0:
            self.swallow -= 1
            return
        self.view = self.switched_to

    def capture(self) -> str:
        self.captures += 1
        return self.view


def _no_sleep(_seconds: float) -> None:
    return None


def test_switch_view_double_clicks_each_attempt():
    game = _TabGame(swallow=1)
    switched, frame = probe.switch_view(
        game, (7, 9), "summons", view_of=lambda f: f, sleep=_no_sleep, warm_up=(1, 2))
    assert switched is True
    assert frame == "summons"
    # The first click is swallowed, the second click of the same attempt succeeds: no warm-up.
    assert game.clicks == [(7, 9), (7, 9)]
    assert (1, 2) not in game.clicks
    assert game.captures == 1


def test_switch_view_warms_up_after_the_first_failed_attempt():
    game = _TabGame(swallow=2)
    switched, _ = probe.switch_view(
        game, (7, 9), "summons", view_of=lambda f: f, sleep=_no_sleep, warm_up=(1, 2))
    assert switched is True
    # Both clicks of attempt 1 swallowed, one warm-up click, then attempt 2's double click.
    assert game.clicks == [(7, 9), (7, 9), (1, 2), (7, 9), (7, 9)]
    assert game.clicks.count((1, 2)) == 1
    assert game.captures == 2


def test_switch_view_gives_up_after_four_swallowed_attempts():
    game = _TabGame(swallow=20)
    switched, frame = probe.switch_view(
        game, (7, 9), "summons", view_of=lambda f: f, sleep=_no_sleep, warm_up=(1, 2))
    assert switched is False
    assert frame == "items"
    # Four double-clicked attempts plus exactly one warm-up; never a ninth tab click.
    assert game.clicks == [(7, 9), (7, 9), (1, 2)] + [(7, 9)] * 6
    assert game.clicks.count((1, 2)) == 1
    assert game.captures == 4


def test_probe_tools_use_the_production_click_budgets():
    # The probes must mirror the bot, or their pass/fail tells the operator nothing about production.
    from mhxy_trade import clicking, reader, runner
    from tools import checkbox_probe, click_calibration

    assert (checkbox_probe.ATTEMPTS, checkbox_probe.RADIUS, checkbox_probe.STEP,
            checkbox_probe.SETTLE_S, checkbox_probe.INITIAL_OFFSET) == (
        runner.CHECKBOX_CLICK_ATTEMPTS, runner.CHECKBOX_SEARCH_RADIUS,
        runner.CHECKBOX_SEARCH_STEP, runner.CHECKBOX_CLICK_SETTLE_S,
        runner.CHECKBOX_CLICK_INITIAL_OFFSET)
    assert runner.CHECKBOX_CLICK_INITIAL_OFFSET == (1, 1)
    assert reader.SUMMONS_CLICK_INITIAL_OFFSET == (1, 1)
    assert click_calibration.SUMMONS_INITIAL_OFFSET == reader.SUMMONS_CLICK_INITIAL_OFFSET
    assert click_calibration.CHECKBOX_INITIAL_OFFSET == runner.CHECKBOX_CLICK_INITIAL_OFFSET
    assert (click_calibration.VIEW_TRIES, click_calibration.VIEW_RADIUS,
            click_calibration.VIEW_STEP) == (
        clicking.VIEW_CLICK_ATTEMPTS, clicking.SEARCH_RADIUS, clicking.FINE_SPIRAL_STEP)
    assert (click_calibration.CHECKBOX_TRIES, click_calibration.CHECKBOX_RADIUS,
            click_calibration.CHECKBOX_STEP, click_calibration.CHECKBOX_SETTLE_S) == (
        runner.CHECKBOX_CLICK_ATTEMPTS, runner.CHECKBOX_SEARCH_RADIUS,
        runner.CHECKBOX_SEARCH_STEP, runner.CHECKBOX_CLICK_SETTLE_S)


@pytest.mark.parametrize("extra", [[], ["--no-click"]])
def test_main_does_not_capture_or_report_diffs_when_window_never_comes_to_front(
        monkeypatch, tmp_path, extra):
    fake_win = GameWindow(1, "t", "c", 2, Rect(0, 0, *CLIENT_SIZE))
    log = []
    monkeypatch.setattr(winapi, "find_game_windows", lambda: [fake_win])
    monkeypatch.setattr(winapi, "check_input_elevation", lambda pid: None)
    monkeypatch.setattr(winapi, "dpi_scale_percent", lambda hwnd=None: 100)
    monkeypatch.setattr(winapi, "wait_for_foreground",
                        lambda *a, **k: _record(log, "wait", False))
    monkeypatch.setattr(winapi.LiveGame, "window_ok",
                        lambda self: _record(log, "window_ok", False))
    monkeypatch.setattr(winapi, "capture_client",
                        lambda win, method: _record(log, ("capture", method), None))
    monkeypatch.setattr(winapi.LiveGame, "click",
                        lambda self, x, y: _record(log, ("click", x, y), None))
    reports = []
    monkeypatch.setattr(probe, "_write_report", reports.append)

    rc = probe.main([*extra, "--out", str(tmp_path)])

    assert rc == 2                     # the same exit code as a foreground timeout elsewhere
    assert log == ["wait"]             # exactly one initial gate wait, before any capture/input
    assert len(reports) == 1           # one attempt record, with the reason only
    text = "\n".join(reports[0])
    assert "未采集" in text
    assert "静态区域差异" not in text


def test_main_aborts_when_the_window_leaves_after_the_initial_gate(monkeypatch, tmp_path):
    fake_win = GameWindow(1, "t", "c", 2, Rect(0, 0, *CLIENT_SIZE))
    log = []
    monkeypatch.setattr(winapi, "find_game_windows", lambda: [fake_win])
    monkeypatch.setattr(winapi, "check_input_elevation", lambda pid: None)
    monkeypatch.setattr(winapi, "dpi_scale_percent", lambda hwnd=None: 100)
    monkeypatch.setattr(winapi, "wait_for_foreground",
                        lambda *a, **k: _record(log, "wait", True))
    # The gate passed, but the per-capture re-check finds the window covered.
    monkeypatch.setattr(winapi.LiveGame, "window_ok",
                        lambda self: _record(log, "window_ok", False))
    monkeypatch.setattr(winapi, "capture_client",
                        lambda win, method: _record(log, ("capture", method), None))
    monkeypatch.setattr(winapi.LiveGame, "click",
                        lambda self, x, y: _record(log, ("click", x, y), None))
    reports = []
    monkeypatch.setattr(probe, "_write_report", reports.append)

    rc = probe.main(["--out", str(tmp_path)])

    assert rc == 2
    assert log == ["wait", "window_ok"]  # gate passed; the first comparison was then refused
    assert not any(isinstance(event, tuple) for event in log)  # no capture, no click
    text = "\n".join(reports[0])
    assert "未采集" in text
    assert "静态区域差异" not in text


def test_every_comparison_capture_is_preceded_by_a_foreground_check(monkeypatch, tmp_path):
    fake_win = GameWindow(1, "t", "c", 2, Rect(0, 0, *CLIENT_SIZE))
    log = []
    frame = np.zeros((CLIENT_SIZE[1], CLIENT_SIZE[0], 3), np.uint8)
    monkeypatch.setattr(winapi, "find_game_windows", lambda: [fake_win])
    monkeypatch.setattr(winapi, "check_input_elevation", lambda pid: None)
    monkeypatch.setattr(winapi, "dpi_scale_percent", lambda hwnd=None: 100)
    monkeypatch.setattr(winapi, "wait_for_foreground",
                        lambda *a, **k: _record(log, "wait", True))
    monkeypatch.setattr(winapi.LiveGame, "window_ok",
                        lambda self: _record(log, "window_ok", True))

    def fake_capture(win, method):
        log.append(("capture", method))
        return frame.copy()

    monkeypatch.setattr(winapi, "capture_client", fake_capture)
    monkeypatch.setattr(winapi.LiveGame, "click",
                        lambda self, x, y: log.append(("click", x, y)))
    monkeypatch.setattr(probe, "_write_report", lambda lines: None)

    rc = probe.main(["--no-click", "--out", str(tmp_path)])

    assert rc == 3  # the zero frame matches nothing; this test pins the gate order
    assert log == ["wait",
                   "window_ok", ("capture", "grab"),
                   "window_ok", ("capture", "printwindow")]


def test_main_refuses_before_capture_when_input_would_be_blocked(monkeypatch, tmp_path, capsys):
    fake_win = GameWindow(1, "t", "c", 2, Rect(0, 0, *CLIENT_SIZE))
    captures = []
    seen = []

    def refuse(pid):
        seen.append(pid)
        raise winapi.ElevationMismatch(winapi.ELEVATION_MISMATCH_MESSAGE)

    monkeypatch.setattr(winapi, "find_game_windows", lambda: [fake_win])
    monkeypatch.setattr(winapi, "check_input_elevation", refuse)
    monkeypatch.setattr(winapi, "dpi_scale_percent", lambda hwnd=None: 100)
    monkeypatch.setattr(winapi, "capture_client", lambda win, method: captures.append(method))
    reports = []
    monkeypatch.setattr(probe, "_write_report", reports.append)

    rc = probe.main(["--out", str(tmp_path)])

    assert rc == 2
    assert seen == [fake_win.pid]      # the check was given the selected window's pid
    assert captures == []              # no capture before the refusal
    assert reports == []               # nothing compared or reported
    out = capsys.readouterr().out
    assert "游戏以管理员身份运行" in out
    assert "请右键以管理员身份重新打开终端，再运行本程序" in out
