"""Aimed hovering: put the game's cursor tip inside an item slot, read its tooltip, prove the tip stayed.

The game draws its own cursor and decides a click by the sprite's tip, not by the OS pointer (see
``mhxy_trade.aiming``); it is assumed to decide a hover the same way (an inference from the clicks that
the live acceptance run has to confirm).  A tip up to ~48 px from the pointer easily lands in the next
slot -- the slots are 52 px wide, 56 px apart -- and the neighbour's tooltip would then be taken for
this slot's, pricing the item as another variant.  So a hover is aimed like a click, minus the press,
and a reading only counts when the tip is measured inside the slot again *after* the tooltip was read.

One attempt has a fixed shape, like ``clicking.click_verified``::

    guarded park -> TRAVEL_S -> guarded move onto the slot -> settle -> aim (measure the tip, steer it
    onto the slot, never press) -> poll for the tooltip -> measure the tip once more

Everything goes through the caller's guarded callbacks (stop hotkey, game window, trade window), and
a guard that says no ends the hover at once.  The reader and ``enroll variant`` share this routine.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .aiming import AIM_CLICK_ATTEMPTS, OUTCOME_AIMED, OUTCOME_REFUSED, Aimer
from .clicking import TRAVEL_S
from .layout import slot_rect
from .model import Clock, Image
from .templates import TemplateStore
from .tooltip import TooltipRead, find_tooltip, read_tooltip

_ABSENT = TooltipRead("absent", None)


class _Refused(Exception):
    """A caller guard refused a capture (fail closed)."""


@dataclass(frozen=True)
class HoverResult:
    read: TooltipRead                       # state "absent" when no usable reading was made
    tooltip: Image | None                   # the tooltip box as read (a copy); None when none was read
    attempts: tuple[tuple[str, bool | None], ...]   # (outcome, hit) per attempt, for describe_aim_attempts
    frame: Image | None = None              # the last frame captured (diagnostics)
    refused: bool = False                   # a guard said no (capture None, park or move False)


def read_hover(game, aimer, store: TemplateStore, index: int, item: str, lines: tuple[int, ...], *,
               capture: Callable[[], Image | None], park: Callable[[], bool],
               move: Callable[[int, int], bool], clock: Clock, settle_s: float, poll_s: float,
               timeout_s: float, check_stop: Callable[[], None] | None = None,
               tries: int = AIM_CLICK_ATTEMPTS,
               step_move: Callable[[int, int], bool] | None = None,
               already_parked: bool = False) -> HoverResult:
    """Hover other-side slot ``index`` (holding ``item``) and read its tooltip, up to ``tries`` times.

    ``capture`` returns None when the caller's guard refuses; ``park``/``move`` return False then.
    ``check_stop`` (the reader's stop hotkey) is called on every poll and may raise.  Returns the
    first reading whose tip was still inside the slot afterwards: a matched variant, or ``unknown``
    (a tooltip that is not one of ``item``'s enrolled variants -- not retried).  Every attempt is
    logged through ``aimer.log`` as ``悬停：<item>``.  When no attempt produced a reading, ``read`` is
    ``absent`` and ``attempts`` says why (``all_cursor_lost`` tells a blind aimer from a quiet slot).
    """
    control = f"悬停：{item}"
    attempts: list[tuple[str, bool | None]] = []
    last: list[Image | None] = [None]

    def grab() -> Image | None:
        frame = capture()
        if frame is not None:
            last[0] = frame
        return frame

    def finish(refused: bool = False) -> HoverResult:
        return HoverResult(_ABSENT, None, tuple(attempts), last[0], refused)

    def record(outcome: str, hit: bool | None) -> None:
        attempts.append((outcome, hit))
        aimer.log(control, hit)

    for attempt in range(tries):
        if not (already_parked and attempt == 0):
            if not park():
                return finish(refused=True)
            clock.sleep(TRAVEL_S)
        # Resolve the slot after parking (the park guard locates a dragged trade window).
        rect = slot_rect("other", index)
        if not move(*rect.center()):
            return finish(refused=True)
        aim_kwargs = {"step_move": step_move} if (step_move is not None and isinstance(aimer, Aimer)) else {}
        aim = aimer.aim_hover(game, rect, capture=grab, move=move, **aim_kwargs)
        if aim.outcome == OUTCOME_REFUSED:
            return finish(refused=True)
        if aim.outcome != OUTCOME_AIMED:
            record(aim.outcome, None)
            continue
        try:
            read, box, tip_frame = _poll_tooltip(grab, store, index, item, lines, clock, poll_s,
                                                 timeout_s, check_stop)
        except _Refused:
            return finish(refused=True)
        if read.state == "absent" or not aimer.tip_inside_now(game, rect, capture=grab, frame=tip_frame):
            record(OUTCOME_AIMED, False)
            continue
        record(OUTCOME_AIMED, True)
        return HoverResult(read, box, tuple(attempts), last[0])
    return finish()


def _poll_tooltip(grab: Callable[[], Image | None], store: TemplateStore, index: int, item: str,
                  lines: tuple[int, ...], clock: Clock, poll_s: float, timeout_s: float,
                  check_stop: Callable[[], None] | None) -> tuple[TooltipRead, Image | None, Image | None]:
    """Capture until a tooltip shows over slot ``index`` (or ``timeout_s`` passes); read it and copy its box."""
    deadline = clock.now() + timeout_s
    while True:
        if check_stop is not None:
            check_stop()
        clock.sleep(poll_s)
        frame = grab()
        if frame is None:
            raise _Refused
        read = read_tooltip(frame, index, item, store, lines)
        if read.state != "absent":
            box = find_tooltip(frame, index)
            return read, (box.crop(frame).copy() if box is not None else None), frame
        if clock.now() >= deadline:
            return read, None, None
