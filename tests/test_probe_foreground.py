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
