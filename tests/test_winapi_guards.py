import pytest

from mhxy_trade import winapi
from mhxy_trade.layout import CLIENT_SIZE
from mhxy_trade.winapi import GameWindow, GameWindowNotReady, LiveGame
from mhxy_trade.model import Rect
from tests.fakes import FakeClock


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(winapi, "_send", lambda *a: calls.append(a))
    return calls


@pytest.fixture
def game(monkeypatch):
    monkeypatch.setattr(winapi, "_client_rect_screen", lambda hwnd: Rect(0, 0, *CLIENT_SIZE))
    # The guard tests act at (5, 5) with a (0, 0) client origin; report the cursor already there.
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: (5, 5))
    return LiveGame(GameWindow(1, "t", "c", 2, Rect(0, 0, *CLIENT_SIZE)), "grab")


@pytest.mark.parametrize("action", [
    lambda g: g.move_to(5, 5),
    lambda g: g.move_path_to(5, 5),
    lambda g: g.press(),
    lambda g: g.type_digits("123"),
    lambda g: g.press_backspaces(3),
])
def test_input_refused_when_window_not_ok(monkeypatch, sent, game, action):
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: False)
    with pytest.raises(GameWindowNotReady) as excinfo:
        action(game)
    assert str(excinfo.value) == "游戏窗口不可见或不在最前，未发送任何输入"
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


def test_press_backspaces_sends_vk_back_times(monkeypatch, sent, game):
    monkeypatch.setattr(LiveGame, "_require_ready", lambda self: None)
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    game.press_backspaces(5)
    keys = [call[0] for call in sent]
    assert len(keys) == 10                    # one down + one up per press
    assert all(key.ki.wVk == winapi._VK_BACK for key in keys)
    ups = [key for key in keys if key.ki.dwFlags & winapi._KEYEVENTF_KEYUP]
    downs = [key for key in keys if not key.ki.dwFlags & winapi._KEYEVENTF_KEYUP]
    assert len(ups) == len(downs) == 5


def test_press_backspaces_refuses_a_negative_count(monkeypatch, sent, game):
    monkeypatch.setattr(LiveGame, "_require_ready", lambda self: None)
    with pytest.raises(ValueError):
        game.press_backspaces(-1)
    assert sent == []


def test_pointer_client_subtracts_the_client_origin(monkeypatch, game):
    monkeypatch.setattr(winapi, "_client_rect_screen", lambda hwnd: Rect(10, 8, *CLIENT_SIZE))
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: (110, 58))
    assert game.pointer_client() == (100, 50)
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: None)
    with pytest.raises(GameWindowNotReady) as excinfo:
        game.pointer_client()
    assert "读不到系统指针位置" in str(excinfo.value)


def test_press_sends_down_then_up_and_never_moves(monkeypatch, sent, game):
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: True)
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    game.press()
    flags = [i.mi.dwFlags for (i,) in sent]
    assert len(flags) == 2
    assert flags[0] & winapi._MOUSEEVENTF_LEFTDOWN and flags[1] & winapi._MOUSEEVENTF_LEFTUP
    assert all(not (f & winapi._MOUSEEVENTF_MOVE) for f in flags)


def test_press_releases_the_button_when_the_window_leaves_between_down_and_up(monkeypatch, sent, game):
    answers = iter([True, False])  # ready before the down, then lost before the up
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: next(answers))
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    with pytest.raises(GameWindowNotReady) as excinfo:
        game.press()
    assert "左键已松开" in str(excinfo.value)
    flags = [i.mi.dwFlags for (i,) in sent]
    assert flags[0] & winapi._MOUSEEVENTF_LEFTDOWN
    assert flags[-1] & winapi._MOUSEEVENTF_LEFTUP     # released first, then failed closed


def test_client_rect_zero_raises(monkeypatch):
    class FakeUser32:
        def GetClientRect(self, hwnd, ref):
            return 1  # rect stays 0,0,0,0

        def ClientToScreen(self, hwnd, ref):
            return 1

    monkeypatch.setattr(winapi, "_user32", FakeUser32())
    with pytest.raises(GameWindowNotReady) as excinfo:
        winapi._client_rect_screen(123)
    assert str(excinfo.value) == "游戏窗口的客户区为空（0x0）"


def test_client_rect_api_failure_raises(monkeypatch):
    class FakeUser32:
        def GetClientRect(self, hwnd, ref):
            return 0

        def ClientToScreen(self, hwnd, ref):
            return 0

    monkeypatch.setattr(winapi, "_user32", FakeUser32())
    with pytest.raises(GameWindowNotReady) as excinfo:
        winapi._client_rect_screen(123)
    assert str(excinfo.value) == "无法读取游戏窗口的客户区位置"


# ---- interpolated pointer path -------------------------------------------------------------------------------
class _RecordingClock:
    """A fake clock that records each sleep so the paced path can be inspected."""

    def __init__(self) -> None:
        self._now = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self._now += seconds


def _pathed_game(monkeypatch, *, start=(0, 0), client_origin=(0, 0),
                 sent: list | None = None):
    """A LiveGame whose absolute moves are recorded and whose cursor follows the last command."""
    sent = [] if sent is None else sent
    monkeypatch.setattr(winapi, "_send", lambda *a: sent.append(a))
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: True)
    monkeypatch.setattr(winapi, "_client_rect_screen",
                        lambda hwnd: Rect(*client_origin, *CLIENT_SIZE))
    state = {"cursor": start}
    moves: list[tuple[int, int]] = []

    def fake_abs_move_screen(self, sx, sy):
        moves.append((sx, sy))
        state["cursor"] = (sx, sy)
        return winapi._mouse(winapi._MOUSEEVENTF_MOVE | winapi._MOUSEEVENTF_ABSOLUTE
                             | winapi._MOUSEEVENTF_VIRTUALDESK)

    monkeypatch.setattr(LiveGame, "_abs_move_screen", fake_abs_move_screen)
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: state["cursor"])
    clock = _RecordingClock()
    game = LiveGame(GameWindow(1, "t", "c", 2, Rect(*client_origin, *CLIENT_SIZE)), "grab",
                    clock=clock)
    return game, clock, moves, sent


def test_move_path_to_walks_an_interpolated_path_ending_at_the_target(monkeypatch):
    game, clock, moves, sent = _pathed_game(monkeypatch, start=(0, 0))
    game.move_path_to(300, 200)

    assert 6 <= len(moves) <= 10
    assert moves[-1] == (300, 200)  # the last move is exactly the target, not near it
    assert all(0 <= x < CLIENT_SIZE[0] and 0 <= y < CLIENT_SIZE[1] for x, y in moves)
    flags = [i.mi.dwFlags for (i,) in sent]
    assert len(flags) == len(moves) and all(flag & winapi._MOUSEEVENTF_MOVE for flag in flags)
    assert not any(flag & (winapi._MOUSEEVENTF_LEFTDOWN | winapi._MOUSEEVENTF_LEFTUP) for flag in flags)


def test_move_path_sleeps_lie_in_their_allowed_range(monkeypatch):
    game, clock, moves, _ = _pathed_game(monkeypatch)
    game.move_path_to(300, 200)

    assert len(clock.sleeps) == len(moves)
    assert all(winapi._PATH_STEP_SLEEP_MIN_S <= s <= winapi._PATH_STEP_SLEEP_MAX_S for s in clock.sleeps)


def test_interpolated_points_stay_inside_the_client_area_even_from_outside(monkeypatch):
    game, clock, moves, _ = _pathed_game(monkeypatch, start=(-50, -40), client_origin=(100, 200))
    game.move_path_to(30, 40)  # screen target (130, 240)

    assert moves[-1] == (130, 240)
    assert all(100 <= x < 100 + CLIENT_SIZE[0] and 200 <= y < 200 + CLIENT_SIZE[1]
               for x, y in moves)


def test_move_path_to_falls_back_to_one_move_without_a_readable_cursor(monkeypatch):
    game, clock, moves, _ = _pathed_game(monkeypatch)
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: None)
    game.move_path_to(300, 200)
    assert moves == [(300, 200)]


class _ForegroundAfter:
    """A game whose window_ok() turns True only after `ready_after` polls (None: never)."""

    def __init__(self, ready_after: int | None) -> None:
        self.ready_after = ready_after
        self.polls = 0

    def window_ok(self) -> bool:
        self.polls += 1
        return self.ready_after is not None and self.polls > self.ready_after


def test_wait_for_foreground_returns_at_once_when_already_ready():
    game = _ForegroundAfter(ready_after=0)
    clock = FakeClock()
    waits = []
    assert winapi.wait_for_foreground(game, 10, clock, on_wait=lambda: waits.append(1)) is True
    assert game.polls == 1 and clock.now() == 0
    assert waits == []  # no instruction when the game is already in front


def test_wait_for_foreground_polls_until_ready_and_instructs_once():
    game = _ForegroundAfter(ready_after=2)
    clock = FakeClock()
    waits = []
    assert winapi.wait_for_foreground(game, 10, clock,
                                      on_wait=lambda: waits.append(clock.now())) is True
    assert game.polls == 3
    assert clock.now() == pytest.approx(0.4)
    assert waits == [0.0]  # the instruction is shown once, before the first 0.2 s wait


def test_wait_for_foreground_times_out():
    game = _ForegroundAfter(ready_after=None)
    clock = FakeClock()
    waits = []
    assert winapi.wait_for_foreground(game, 0.5, clock, on_wait=lambda: waits.append(1)) is False
    assert clock.now() == pytest.approx(0.6)
    assert waits == [1]
    assert winapi.foreground_hint(10) == (
        "请在 10 秒内点击游戏窗口，让游戏位于最前；程序会在游戏窗口位于最前时继续。")


def test_wait_for_foreground_honours_the_stop_predicate():
    game = _ForegroundAfter(ready_after=None)
    clock = FakeClock()
    waits = []
    calls = 0

    def stopped():
        nonlocal calls
        calls += 1
        return calls > 1  # the stop hotkey fires after the first poll

    assert winapi.wait_for_foreground(game, 10, clock, on_wait=lambda: waits.append(1),
                                      is_stopped=stopped) is False
    assert clock.now() == pytest.approx(0.2)  # cancelled after one 0.2 s wait, not the full 10 s
    assert waits == [1]
    assert game.polls == 1                    # cancelled before a second window_ok poll


# ---- elevation --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("game_elevated, our_elevated, refused", [
    (True, False, True),    # the live finding: elevated game, non-elevated helper
    (False, False, False),  # both not elevated
    (True, True, False),    # both elevated
    (None, False, False),   # game unknown: do not block
    (False, None, False),   # our side unknown: do not block
    (True, None, False),    # our side unknown: do not block
])
def test_check_input_elevation(monkeypatch, game_elevated, our_elevated, refused):
    seen = []

    def fake_token_elevated(pid):
        seen.append(pid)
        return game_elevated

    monkeypatch.setattr(winapi, "token_elevated", fake_token_elevated)
    monkeypatch.setattr(winapi, "current_process_elevated", lambda: our_elevated)

    if refused:
        with pytest.raises(winapi.ElevationMismatch) as excinfo:
            winapi.check_input_elevation(4242)
        message = str(excinfo.value)
        assert "游戏以管理员身份运行" in message
        assert "请右键以管理员身份重新打开终端，再运行本程序" in message
        assert seen == [4242]
    else:
        winapi.check_input_elevation(4242)
        assert seen == [4242]
