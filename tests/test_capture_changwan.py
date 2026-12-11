"""Tests for tools/capture_changwan.py: zero-input lossless Changwan screenshot capture."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from mhxy_trade import winapi
from mhxy_trade.imaging import load_png, save_png
from mhxy_trade.layout import CLIENT_SIZE
from mhxy_trade.model import Rect
from mhxy_trade.winapi import GameWindow
from tests.fakes import FakeClock


def _synthetic_frame(seed: int = 17) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, size=(CLIENT_SIZE[1], CLIENT_SIZE[0], 3), dtype=np.uint8)


def _setup_fake_game(monkeypatch, *, wait_ok: bool = True, window_ok: bool = True,
                     frame: np.ndarray | None = None):
    fake_win = GameWindow(0x1234, "梦幻西游 ONLINE - (畅玩服[再续前缘])", "MHXYMainFrame", 42,
                          Rect(10, 20, *CLIENT_SIZE))
    captured = frame if frame is not None else _synthetic_frame()
    monkeypatch.setattr(winapi, "find_game_windows", lambda: [fake_win])
    monkeypatch.setattr(winapi, "check_input_elevation", lambda pid: None)
    monkeypatch.setattr(winapi, "dpi_scale_percent", lambda hwnd=None: 100)
    monkeypatch.setattr(winapi, "wait_for_foreground", lambda *a, **k: wait_ok)
    monkeypatch.setattr(winapi.LiveGame, "window_ok", lambda self: window_ok)
    monkeypatch.setattr(winapi, "_client_rect_screen", lambda hwnd: fake_win.client)
    monkeypatch.setattr(winapi, "capture_client", lambda win, method: captured.copy())
    return fake_win, captured


def test_capture_changwan_has_no_input_calls():
    from tools import capture_changwan

    source = Path(capture_changwan.__file__).read_text(encoding="utf-8")
    for forbidden in (".click(", ".press(", ".right_press(", ".move_to(", ".move_path_to(",
                      "type_digits", "tap_keys", "press_backspaces"):
        assert forbidden not in source, forbidden


def test_list_shows_all_shots_and_existing_status(tmp_path, capsys):
    from tools import capture_changwan

    save_png(_synthetic_frame(), tmp_path / "01-trade-empty.png")
    rc = capture_changwan.main(["--list", "--out", str(tmp_path)])

    assert rc == 0
    out = capsys.readouterr().out
    for name, _title, _inst in capture_changwan.SHOTS:
        assert name in out
    assert "01-trade-empty" in out
    assert "[已存在]" in out
    assert "[未采集]" in out


def test_single_shot_captures_lossless_png_after_foreground_and_settle(monkeypatch, tmp_path):
    from tools import capture_changwan

    frame = _synthetic_frame(99)
    _setup_fake_game(monkeypatch, wait_ok=True, window_ok=True, frame=frame)
    monkeypatch.setattr(capture_changwan, "_detect_cursor", lambda img: (120, 240, 0.01))
    clock = FakeClock()

    rc = capture_changwan.main(
        ["01-trade-empty", "--out", str(tmp_path), "--settle", "0.5"],
        clock=clock,
    )

    assert rc == 0
    assert clock.now() == pytest.approx(0.5)
    saved = tmp_path / "01-trade-empty.png"
    assert saved.exists()
    assert np.array_equal(load_png(saved), frame)


def test_single_shot_aborts_on_foreground_timeout(monkeypatch, tmp_path):
    from tools import capture_changwan

    _setup_fake_game(monkeypatch, wait_ok=False, window_ok=False)
    clock = FakeClock()

    rc = capture_changwan.main(["01-trade-empty", "--out", str(tmp_path)], clock=clock)

    assert rc == 2
    assert not (tmp_path / "01-trade-empty.png").exists()


def test_single_shot_aborts_when_window_leaves_during_settle(monkeypatch, tmp_path):
    from tools import capture_changwan

    _setup_fake_game(monkeypatch, wait_ok=True, window_ok=False)
    clock = FakeClock()

    rc = capture_changwan.main(
        ["01-trade-empty", "--out", str(tmp_path), "--settle", "0.3"],
        clock=clock,
    )

    assert rc == 2
    assert not (tmp_path / "01-trade-empty.png").exists()


def test_unknown_shot_name_returns_2(tmp_path, capsys):
    from tools import capture_changwan

    rc = capture_changwan.main(["nonexistent", "--out", str(tmp_path)])

    assert rc == 2
    out = capsys.readouterr().out
    assert "nonexistent" in out


def test_guided_mode_skip_capture_and_quit(monkeypatch, tmp_path):
    from tools import capture_changwan

    frame = _synthetic_frame(7)
    _setup_fake_game(monkeypatch, wait_ok=True, window_ok=True, frame=frame)
    monkeypatch.setattr(capture_changwan, "_detect_cursor", lambda img: None)
    answers = iter(["s", "", "q"])
    clock = FakeClock()

    rc = capture_changwan.main(
        ["--out", str(tmp_path), "--settle", "0.2"],
        clock=clock,
        input_fn=lambda _prompt: next(answers),
    )

    assert rc == 0
    assert not (tmp_path / "01-trade-empty.png").exists()
    assert (tmp_path / "02-trade-other-confirmed.png").exists()
    assert np.array_equal(load_png(tmp_path / "02-trade-other-confirmed.png"), frame)
    assert not (tmp_path / "03-trade-both-confirmed.png").exists()
