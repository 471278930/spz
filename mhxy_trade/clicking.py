"""Verified aimed clicking for critical controls.

The game draws its own cursor sprite, and its tip -- not the OS pointer -- decides where a click
lands; the tip sits a random 10-20 px away from the pointer (``mhxy_trade.aiming``).  One press at
one point is therefore never proof that a control was hit, and ``click_verified`` never trusts one:
every attempt reads the control afterwards and the caller's ``verify`` decides whether it worked.

An attempt has a fixed shape, so each click sees a real pointer travel and a fresh hover::

    guarded park -> TRAVEL_S -> [precheck capture] -> guarded move onto the control -> settle
    -> (CLICK_SPACING_S since the last press) -> aim (measure the tip, steer it onto the control,
    press in place) -> settle -> guarded park -> PARK_WAIT_S -> capture and ``verify``, up to
    ``VERIFY_POLLS`` times

Parking before the capture matters for controls the game paints its cursor on -- the confirm tick
box reads ``unknown`` while the cursor covers it -- and the cursor needs a moment to leave, hence the
wait and the repeated captures before a press is called a miss.  A caller's ``precheck`` runs after
the park and the dwell, so a tick box that is already ticked succeeds without ever being clicked.
"""
from __future__ import annotations

from typing import Callable, Literal

from .aiming import OUTCOME_PRESSED, OUTCOME_REFUSED
from .model import Clock, Image

MoveFn = Callable[[int, int], bool]
CaptureFn = Callable[[], Image | None]
ParkFn = Callable[[], bool]
# Before each attempt an optional precheck reads the control's state after parking:
#   "done"    -> the target is already in its expected state; succeed without clicking
#   "proceed" -> safe to click (the control is in its not-yet-done state)
#   "blocked" -> unreadable/unsafe; stop without clicking (fail closed)
Precheck = Callable[[Image], Literal["done", "proceed", "blocked"]]

# The settle the callers pass after a press.
RETRY_SETTLE_S = 0.06
# A real pointer travel from the park point before each click, with a hover dwell...
TRAVEL_S = 0.07
# ...and at least this long between two presses (the per-attempt settles are on top).
CLICK_SPACING_S = 0.12
# After the press the pointer is parked and the control is read.  The game's drawn cursor needs a
# moment to leave (live: a confirm box ticked by the press still read "unknown" in the frame taken
# right after the park), so wait before the first capture and look again before calling a press a
# miss.  A miss costs the polls once; a hit usually takes the first.
PARK_WAIT_S = 0.10
VERIFY_POLLS = 3
VERIFY_POLL_GAP_S = 0.08


def click_verified(x: int, y: int, verify: Callable[[Image], bool], settle: float, clock: Clock,
                   tries: int, *, aim: Callable[[], str], capture: CaptureFn, park: ParkFn,
                   move: MoveFn, precheck: Precheck | None = None,
                   record_aim: Callable[[str, bool | None], None] | None = None,
                   already_parked: bool = False) -> bool:
    """Aim at ``(x, y)`` and press until ``verify`` accepts a captured frame; False means fail closed.

    ``aim`` steers the game's cursor tip onto the control and presses once, returning one of the
    ``aiming.OUTCOME_*`` strings; ``park``/``move`` are the guarded moves to open ground and onto the
    control, ``capture`` returns the frame to verify (None when the caller could not capture safely).
    Each of them returns False/None when its guard refused, and the helper then gives up at once.
    ``tries`` counts every attempt, an aim failure included.  ``record_aim(outcome, hit)`` is told
    how each attempt ended (``hit`` is the verification of a press, None for an aim failure).

    ``precheck`` (used for the confirm tick box) runs after parking and the travel dwell, before the
    move and the press: "done" succeeds without a press, so a ticked box is never pressed (the live
    game never unticks it, so a press there could only be wasted); "blocked" stops without one.
    When ``already_parked`` is True, the first attempt skips the redundant opening park/travel dwell
    because the caller just parked and settled on open ground.
    """
    last_press_at: float | None = None
    for attempt in range(tries):
        if not (already_parked and attempt == 0):
            if not park():
                return False
            clock.sleep(TRAVEL_S)
        if precheck is not None:
            frame = capture()
            if frame is None:
                return False
            state = precheck(frame)
            if state == "done":
                return True
            if state == "blocked":
                return False
        if not move(x, y):
            return False
        if last_press_at is not None:
            deficit = CLICK_SPACING_S - (clock.now() - last_press_at)
            if deficit > 0:
                clock.sleep(deficit)
        outcome = aim()
        if outcome == OUTCOME_REFUSED:
            return False
        if outcome != OUTCOME_PRESSED:
            if record_aim is not None:
                record_aim(outcome, None)
            continue
        last_press_at = clock.now()
        clock.sleep(settle)
        if not park():
            return False
        clock.sleep(PARK_WAIT_S)
        hit = False
        for poll in range(VERIFY_POLLS):
            frame = capture()
            if frame is None:
                return False
            hit = verify(frame)
            if hit:
                break
            if poll + 1 < VERIFY_POLLS:
                clock.sleep(VERIFY_POLL_GAP_S)
        if record_aim is not None:
            record_aim(outcome, hit)
        if hit:
            return True
    return False
