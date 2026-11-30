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
    # The guard tests click (5, 5) with a (0, 0) client origin; report the cursor already there so
    # the warp compensation is a no-op unless a test overrides this.
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: (5, 5))
    return LiveGame(GameWindow(1, "t", "c", 2, Rect(0, 0, *CLIENT_SIZE)), "grab")


@pytest.mark.parametrize("action", [
    lambda g: g.move_to(5, 5),
    lambda g: g.click(5, 5),
    lambda g: g.click_alt(5, 5),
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


def test_click_aborts_between_move_and_mouse_down(monkeypatch, sent, game):
    # The window leaves the foreground after the travel, before the button-down: the interpolated
    # path may have been sent, but never a down/up pair.
    answers = iter([True, False])
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: next(answers))
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    with pytest.raises(GameWindowNotReady):
        game.click(5, 5)
    assert len(sent) >= 6  # the interpolated pointer path only
    assert all(not (i.mi.dwFlags & (winapi._MOUSEEVENTF_LEFTDOWN | winapi._MOUSEEVENTF_LEFTUP))
               for (i,) in sent)


def test_click_releases_button_when_window_lost_between_down_and_up(monkeypatch, sent, game):
    # The button was pressed, then the window left the foreground: it must be released (fail closed)
    # and the click reported as refused.
    answers = iter([True, True, False])
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: next(answers))
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    with pytest.raises(GameWindowNotReady) as excinfo:
        game.click(5, 5)
    assert "离开了最前" in str(excinfo.value) and "未再发送任何输入" in str(excinfo.value)
    downs = [i for (i,) in sent if i.mi.dwFlags & winapi._MOUSEEVENTF_LEFTDOWN]
    ups = [i for (i,) in sent if i.mi.dwFlags & winapi._MOUSEEVENTF_LEFTUP]
    assert len(downs) == len(ups) == 1
    assert sent[-1][0].mi.dwFlags & winapi._MOUSEEVENTF_LEFTUP  # released first, then failed closed


def test_click_alt_moves_with_a_tuple_then_presses_and_releases(monkeypatch, game):
    # SetCursorPos (pywin32 takes one tuple) walks the path, then mouse_event down/up.
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: True)
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    calls = []
    monkeypatch.setattr(winapi.win32api, "SetCursorPos", lambda pos: calls.append(("set", pos)) or 1)
    monkeypatch.setattr(winapi.win32api, "mouse_event",
                        lambda flag, dx, dy, data, extra: calls.append(("mouse", flag)))
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: (5, 5))
    game.click_alt(5, 5)
    sets = [call[1] for call in calls if call[0] == "set"]
    assert len(sets) >= 6            # an interpolated path, not a single jump
    assert all(isinstance(point, tuple) and len(point) == 2 for point in sets)
    assert sets[-1] == (5, 5)        # the final point is exactly the target
    assert [call[1] for call in calls if call[0] == "mouse"] == [
        winapi.win32con.MOUSEEVENTF_LEFTDOWN, winapi.win32con.MOUSEEVENTF_LEFTUP]
    assert game.last_click_offset == (0, 0)


def test_click_alt_releases_the_button_when_the_window_leaves_between_down_and_up(monkeypatch, game):
    answers = iter([True, True, False])  # ready, ready again before the down, then lost
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: next(answers))
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    calls = []
    monkeypatch.setattr(winapi.win32api, "SetCursorPos", lambda pos: calls.append(("set", pos)) or 1)
    monkeypatch.setattr(winapi.win32api, "mouse_event",
                        lambda flag, dx, dy, data, extra: calls.append(("mouse", flag)))
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: (5, 5))
    with pytest.raises(GameWindowNotReady) as excinfo:
        game.click_alt(5, 5)
    assert "左键已松开" in str(excinfo.value)
    assert [call[1] for call in calls if call[0] == "mouse"] == [
        winapi.win32con.MOUSEEVENTF_LEFTDOWN, winapi.win32con.MOUSEEVENTF_LEFTUP]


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


def test_click_compensates_for_an_additive_cursor_warp(monkeypatch, sent, game):
    # The game warps every commanded point by +(3, 2).  The paced path's final point is the target,
    # so the read-back is off by the warp; a pre-compensated move then lands on the target and the
    # button goes down there.
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: True)
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    state = {"cursor": (0, 0), "commands": []}

    def fake_abs_move_screen(self, sx, sy):
        state["commands"].append((sx, sy))
        state["cursor"] = (sx + 3, sy + 2)  # additive warp
        return winapi._mouse(0)

    monkeypatch.setattr(LiveGame, "_abs_move_screen", fake_abs_move_screen)
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: state["cursor"])
    game.click(5, 5)

    assert state["commands"][-2:] == [(5, 5), (2, 3)]  # final path point, then p + (p - actual)
    assert game.last_click_offset == (0, 0)
    assert state["cursor"] == (5, 5)                   # the down happened on the target
    downs = [i for (i,) in sent if i.mi.dwFlags & winapi._MOUSEEVENTF_LEFTDOWN]
    ups = [i for (i,) in sent if i.mi.dwFlags & winapi._MOUSEEVENTF_LEFTUP]
    assert len(downs) == len(ups) == 1


def test_click_refuses_without_pressing_when_the_cursor_stays_seven_pixels_off(monkeypatch, sent, game):
    # The cursor never follows the commands (always 7 px right of the target): three corrections are
    # not enough, so the click fails closed without a button-down.
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: True)
    monkeypatch.setattr(winapi.time, "sleep", lambda s: None)
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: (12, 5))
    with pytest.raises(winapi.CursorWarpError) as excinfo:
        game.click(5, 5)
    assert game.last_click_offset == (7, 0)
    assert "未点击" in str(excinfo.value)
    assert len(sent) >= 6 + 3  # the interpolated path, then three corrections; no down/up
    assert all(not (i.mi.dwFlags & (winapi._MOUSEEVENTF_LEFTDOWN | winapi._MOUSEEVENTF_LEFTUP))
               for (i,) in sent)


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


def test_click_walks_an_interpolated_path_ending_at_the_target_before_the_down(monkeypatch):
    game, clock, moves, sent = _pathed_game(monkeypatch, start=(0, 0))
    game.click(300, 200)

    assert 6 <= len(moves) <= 10
    assert moves[-1] == (300, 200)  # the last move is exactly the target, not near it
    assert all(0 <= x < CLIENT_SIZE[0] and 0 <= y < CLIENT_SIZE[1] for x, y in moves)
    flags = [i.mi.dwFlags for (i,) in sent]
    first_button = next(index for index, flag in enumerate(flags)
                        if flag & (winapi._MOUSEEVENTF_LEFTDOWN | winapi._MOUSEEVENTF_LEFTUP))
    assert first_button >= len(moves)  # no button event before the whole path arrived
    assert sum(1 for flag in flags if flag & winapi._MOUSEEVENTF_MOVE) == len(moves)
    assert sum(1 for flag in flags if flag & winapi._MOUSEEVENTF_LEFTDOWN) == 1
    assert sum(1 for flag in flags if flag & winapi._MOUSEEVENTF_LEFTUP) == 1


def test_click_path_sleeps_lie_in_their_allowed_ranges(monkeypatch):
    game, clock, moves, _ = _pathed_game(monkeypatch)
    game.click(300, 200)

    steps = clock.sleeps[:len(moves)]
    assert all(winapi._PATH_STEP_SLEEP_MIN_S <= s <= winapi._PATH_STEP_SLEEP_MAX_S for s in steps)
    assert winapi._PATH_DWELL_MIN_S <= clock.sleeps[len(moves)] <= winapi._PATH_DWELL_MAX_S
    assert clock.sleeps[len(moves) + 1] == 0.05  # the down-to-up settle is unchanged


def test_click_stops_before_the_down_when_the_window_is_lost_after_the_path(monkeypatch):
    game, clock, moves, sent = _pathed_game(monkeypatch)
    answers = iter([True, False])  # ready before the path, lost before the button-down
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: next(answers))

    with pytest.raises(GameWindowNotReady):
        game.click(300, 200)

    assert len(moves) >= 6
    assert all(not (i.mi.dwFlags & (winapi._MOUSEEVENTF_LEFTDOWN | winapi._MOUSEEVENTF_LEFTUP))
               for (i,) in sent)


def test_interpolated_points_stay_inside_the_client_area_even_from_outside(monkeypatch):
    game, clock, moves, _ = _pathed_game(monkeypatch, start=(-50, -40), client_origin=(100, 200))
    game.click(30, 40)  # screen target (130, 240)

    assert moves[-1] == (130, 240)
    assert all(100 <= x < 100 + CLIENT_SIZE[0] and 200 <= y < 200 + CLIENT_SIZE[1]
               for x, y in moves)


def test_click_alt_walks_with_setcursorpos_and_presses_with_mouse_event(monkeypatch, game):
    monkeypatch.setattr(LiveGame, "window_ok", lambda self: True)
    clock = _RecordingClock()
    game._clock = clock
    points: list[tuple[int, int]] = []
    mouse: list[int] = []
    state = {"cursor": (0, 0)}

    def fake_set_cursor_pos(point):
        points.append(point)
        state["cursor"] = point
        return 1

    monkeypatch.setattr(winapi.win32api, "SetCursorPos", fake_set_cursor_pos)
    monkeypatch.setattr(winapi.win32api, "mouse_event",
                        lambda flag, dx, dy, data, extra: mouse.append(flag))
    monkeypatch.setattr(winapi, "_get_cursor_pos", lambda: state["cursor"])

    game.click_alt(300, 200)

    assert 6 <= len(points) <= 10
    assert points[-1] == (300, 200)  # SetCursorPos places the final point exactly on the target
    assert all(isinstance(point, tuple) and len(point) == 2 for point in points)
    assert mouse == [winapi.win32con.MOUSEEVENTF_LEFTDOWN, winapi.win32con.MOUSEEVENTF_LEFTUP]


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
