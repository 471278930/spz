"""Unit tests for periodic idle-gap shouting (mhxy_trade.shout) and TradeRunner.on_idle."""
from __future__ import annotations

import threading

import numpy as np
import pytest

from mhxy_trade.config import Config
from mhxy_trade.layout import CLIENT_SIZE, chat_input_rect, park_point
from mhxy_trade.model import Image, Rect
from mhxy_trade.runner import TradeRunner
from mhxy_trade.shout import ShoutScheduler, has_chat_text, normalize_shout_text
from tests.fakes import DirectAimer, FakeClock


def _blank_frame() -> Image:
    # Dark non-trade frame with an empty dark chat box interior
    return np.full((CLIENT_SIZE[1], CLIENT_SIZE[0], 3), 20, dtype=np.uint8)


def _paint_chat_pixels(frame: Image, count_cols: int, rows: int = 12) -> Image:
    out = frame.copy()
    r = chat_input_rect()
    # Inside interior (offset +6 from left, +4 from top)
    out[r.y + 4:r.y + 4 + rows, r.x + 6:r.x + 6 + count_cols] = (240, 240, 240)
    return out


class _FakeChatGame:
    def __init__(self, *, chat_needs_click: bool = False, initial_frame: Image | None = None,
                 frames: list[Image] | None = None) -> None:
        self.chat_needs_click = chat_needs_click
        self._frame = _blank_frame() if initial_frame is None else initial_frame.copy()
        self._frames = list(frames) if frames is not None else None
        self.ok = True
        self.pointer = (900, 540)
        self.actions: list[tuple] = []
        self.sent_texts: list[str] = []

    def window_ok(self) -> bool:
        return self.ok

    def capture(self) -> Image:
        if self._frames:
            return self._frames.pop(0)
        return self._frame.copy()

    def move_to(self, x: int, y: int) -> None:
        self.pointer = (x, y)
        self.actions.append(("move_to", x, y))

    def move_path_to(self, x: int, y: int) -> None:
        self.pointer = (x, y)
        self.actions.append(("move_path_to", x, y))

    def pointer_client(self) -> tuple[int, int]:
        return self.pointer

    def press(self) -> None:
        self.actions.append(("press", self.pointer[0], self.pointer[1]))

    def clear_chat_text(self, times: int = 20) -> None:
        self.actions.append(("clear", times))
        self._frame = _blank_frame()

    def input_chat_text(self, text: str) -> None:
        self.actions.append(("input", text))
        self.sent_texts.append(text)
        self._frame = _paint_chat_pixels(self._frame, count_cols=15)

    def submit_chat(self) -> None:
        self.actions.append(("submit",))
        self._frame = _blank_frame()


def test_normalize_shout_text_collapses_multiline_and_strips():
    assert normalize_shout_text("  #Y天台收\n兽决=====3W \r\n 珍珠=====5W  ") == "#Y天台收 兽决=====3W 珍珠=====5W"
    assert normalize_shout_text("   \n\t  ") == ""


def test_has_chat_text_ignores_blinking_caret_but_detects_real_text():
    blank = _blank_frame()
    assert has_chat_text(blank, chat_input_rect()) is False

    # A 1x16 blinking caret has only 16 bright pixels -> must NOT count as leftover text
    caret = _paint_chat_pixels(blank, count_cols=1, rows=16)
    assert has_chat_text(caret, chat_input_rect()) is False

    # Actual typed characters have > 30 bright pixels
    with_text = _paint_chat_pixels(blank, count_cols=10, rows=12)
    assert has_chat_text(with_text, chat_input_rect()) is True


def test_background_scheduler_shouts_immediately_then_waits_interval_plus_jitter():
    game = _FakeChatGame(chat_needs_click=False)
    clock = FakeClock()
    stop = threading.Event()
    cfg = Config(mode="observe", settle_s=0.05, auto_shout=True, shout_interval_s=30.0,
                 shout_jitter_min_s=3.0, shout_jitter_max_s=5.0)
    current = {"text": "#Y天台收第一版"}
    jitters = iter([3.5, 4.8])
    logs: list[str] = []

    sched = ShoutScheduler(
        game, DirectAimer(), cfg, clock, stop,
        text_provider=lambda: current["text"],
        status=logs.append,
        jitter_rng=lambda lo, hi: next(jitters),
    )

    # First idle tick fires immediately without clicking or moving mouse
    assert sched.maybe_shout() is True
    assert game.actions == [("input", "#Y天台收第一版"), ("submit",)]
    assert any("已自动喊话" in line for line in logs)

    # Next due is after 30 + 3.5 = 33.5s from post-shout clock.now() (= 0.10) => 33.60
    current["text"] = "#Y天台收第二版"
    clock.sleep(33.0)
    assert sched.maybe_shout() is False
    assert len(game.sent_texts) == 1

    # Once past interval + jitter, fires with the LATEST edited text
    clock.sleep(1.0)
    assert sched.maybe_shout() is True
    assert game.sent_texts == ["#Y天台收第一版", "#Y天台收第二版"]


def test_background_scheduler_clears_leftover_text_without_clicking():
    dirty = _paint_chat_pixels(_blank_frame(), count_cols=20, rows=12)
    game = _FakeChatGame(chat_needs_click=False, initial_frame=dirty)
    clock = FakeClock()
    stop = threading.Event()
    cfg = Config(mode="observe", settle_s=0.05, auto_shout=True, shout_interval_s=20.0)
    sched = ShoutScheduler(
        game, DirectAimer(), cfg, clock, stop,
        text_provider=lambda: "#Y收货",
        jitter_rng=lambda lo, hi: 3.0,
    )

    assert sched.maybe_shout() is True
    assert [a[0] for a in game.actions] == ["clear", "input", "submit"]
    assert all(a[0] not in ("press", "move_to", "move_path_to") for a in game.actions)


def test_foreground_scheduler_aims_clicks_chat_box_and_parks_after_submit():
    game = _FakeChatGame(chat_needs_click=True)
    aimer = DirectAimer()
    clock = FakeClock()
    stop = threading.Event()
    cfg = Config(mode="observe", settle_s=0.05, auto_shout=True, shout_interval_s=20.0)
    sched = ShoutScheduler(
        game, aimer, cfg, clock, stop,
        text_provider=lambda: "#Y前台收货",
        jitter_rng=lambda lo, hi: 4.0,
    )

    assert sched.maybe_shout() is True
    assert chat_input_rect() in aimer.aimed
    names = [a[0] for a in game.actions]
    assert "press" in names
    assert "clear" in names
    assert ("input", "#Y前台收货") in game.actions
    assert ("submit",) in game.actions
    assert game.actions[-1] == ("move_to", *park_point())


def test_scheduler_aborts_without_submitting_if_trade_window_appears(fixture_frame):
    trade_frame = fixture_frame(1)
    blank = _blank_frame()
    # First capture sees trade window -> skips and does NOT consume immediate due slot
    game = _FakeChatGame(chat_needs_click=False, frames=[trade_frame, blank, blank, blank])
    clock = FakeClock()
    stop = threading.Event()
    cfg = Config(mode="observe", settle_s=0.05, auto_shout=True, shout_interval_s=30.0)
    sched = ShoutScheduler(
        game, DirectAimer(), cfg, clock, stop,
        text_provider=lambda: "#Y收货",
        jitter_rng=lambda lo, hi: 3.0,
    )

    assert sched.maybe_shout() is False
    assert game.actions == []
    # Right after trade closes, still immediately due!
    assert sched.maybe_shout() is True
    assert game.sent_texts == ["#Y收货"]

    # If a trade window pops up AFTER typing and BEFORE submit, never press Enter!
    game2 = _FakeChatGame(chat_needs_click=False, frames=[blank, blank, trade_frame])
    sched2 = ShoutScheduler(
        game2, DirectAimer(), cfg, clock, stop,
        text_provider=lambda: "#Y收货",
        jitter_rng=lambda lo, hi: 3.0,
    )
    assert sched2.maybe_shout() is False
    assert ("input", "#Y收货") in game2.actions
    assert ("submit",) not in game2.actions


def test_scheduler_skips_when_disabled_or_text_empty():
    game = _FakeChatGame(chat_needs_click=False)
    clock = FakeClock()
    stop = threading.Event()
    off_cfg = Config(mode="observe", settle_s=0.05, auto_shout=False)
    sched_off = ShoutScheduler(game, DirectAimer(), off_cfg, clock, stop, text_provider=lambda: "#Y收货")
    assert sched_off.maybe_shout() is False
    assert game.actions == []

    on_cfg = Config(mode="observe", settle_s=0.05, auto_shout=True, shout_interval_s=15.0)
    logs: list[str] = []
    sched_empty = ShoutScheduler(
        game, DirectAimer(), on_cfg, clock, stop,
        text_provider=lambda: "   ",
        status=logs.append,
        jitter_rng=lambda lo, hi: 3.0,
    )
    assert sched_empty.maybe_shout() is False
    assert len(logs) == 1
    # Backed off so repeated idle polls don't spam the log
    assert sched_empty.maybe_shout() is False
    assert len(logs) == 1


def test_runner_run_forever_invokes_on_idle_while_waiting_for_trade():
    game = _FakeChatGame(chat_needs_click=False)
    clock = FakeClock()
    stop = threading.Event()
    cfg = Config(mode="observe", settle_s=0.05)
    calls = []

    def on_idle():
        calls.append(clock.now())
        if len(calls) >= 2:
            stop.set()

    class _Dummy:
        pass

    runner = TradeRunner(game, _Dummy(), _Dummy(), _Dummy(), cfg, _Dummy(), stop, clock, aimer=DirectAimer())
    runner.run_forever(on_idle=on_idle)
    assert len(calls) == 2
