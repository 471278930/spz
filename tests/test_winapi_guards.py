import pytest

from mhxy_trade import winapi
from mhxy_trade.winapi import GameWindow, GameWindowNotReady, LiveGame
from mhxy_trade.model import Rect


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(winapi, "_send", lambda *a: calls.append(a))
    return calls


@pytest.fixture
def game(monkeypatch):
    monkeypatch.setattr(winapi, "_client_rect_screen", lambda hwnd: Rect(0, 0, 1024, 768))
    return LiveGame(GameWindow(1, "t", "c", 2, Rect(0, 0, 1024, 768)), "grab")


@pytest.mark.parametrize("action", [
    lambda g: g.move_to(5, 5),
    lambda g: g.click(5, 5),
    lambda g: g.type_digits("123"),
])
def test_input_refused_when_window_not_ok(monkeypatch, sent, game, action):
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: False)
    with pytest.raises(GameWindowNotReady):
        action(game)
    assert sent == []


def test_input_sent_when_window_ok(monkeypatch, sent, game):
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: True)
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    game.move_to(5, 5)
    assert len(sent) == 1


def test_type_digits_value_error_precedes_readiness_check(monkeypatch, sent, game):
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: False)
    with pytest.raises(ValueError):
        game.type_digits("12a")
    assert sent == []


def test_client_rect_zero_raises(monkeypatch):
    class FakeUser32:
        def GetClientRect(self, hwnd, ref):
            return 1  # rect stays 0,0,0,0

        def ClientToScreen(self, hwnd, ref):
            return 1

    monkeypatch.setattr(winapi, "_user32", FakeUser32())
    with pytest.raises(GameWindowNotReady):
        winapi._client_rect_screen(123)


def test_client_rect_api_failure_raises(monkeypatch):
    class FakeUser32:
        def GetClientRect(self, hwnd, ref):
            return 0

        def ClientToScreen(self, hwnd, ref):
            return 0

    monkeypatch.setattr(winapi, "_user32", FakeUser32())
    with pytest.raises(GameWindowNotReady):
        winapi._client_rect_screen(123)
