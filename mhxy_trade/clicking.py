"""Verified clicking for critical controls.

A synthetic click can be swallowed by the window manager when the game window was just activated,
and the game itself keeps its effective pointer slightly offset from the desktop cursor.  Either way
one click at one point is not proof that the control was hit.  ``click_verified`` clicks, parks the
pointer, lets the UI settle, captures, and accepts the click only when the caller's ``verify``
predicate says the target reached its expected state.  On a miss it retries at deterministic 2 px
spiral offsets around the original point, so a small position error is absorbed without ever clicking
blindly.

The game's click offset drifts over a session (it was observed to move up-right after a few actions
and to differ between runs), so the search is deliberately wide (radius 12 px) and remembers the last
offset that worked in ``game.click_bias``: that offset is tried first on every new action and replaced
whenever a different one succeeds.  Parking after each click matters for controls the game draws its
own pointer on -- the confirm tick box otherwise reads ``unknown`` because the pointer covers it.
"""
from __future__ import annotations

from typing import Callable, Literal

from .layout import park_point
from .model import Clock, Image

ClickFn = Callable[[int, int], bool]
CaptureFn = Callable[[], Image | None]
AvoidFn = Callable[[int, int], bool]
ParkFn = Callable[[], bool]
# Before each click an optional precheck reads the control's state after parking:
#   "done"    -> the target is already in its expected state; succeed without clicking
#   "proceed" -> safe to click (the control is in its not-yet-done state)
#   "blocked" -> unreadable/unsafe; stop without clicking (fail closed)
Precheck = Callable[[Image], Literal["done", "proceed", "blocked"]]


def spiral_offsets(radius: int, step: int = 2) -> list[tuple[int, int]]:
    """Deterministic offsets around the origin, nearest ring first.

    ``(0, 0)`` first, then each ring of magnitude ``step, 2*step, ... <= radius``: the four axis
    points ``(+m,0), (0,+m), (-m,0), (0,-m)``, then the ring's corners, then its remaining edge
    points.  Every offset satisfies ``max(|dx|, |dy|) <= radius``.
    """
    if step <= 0:
        raise ValueError("step must be positive")
    limit = (radius // step) * step
    offsets: list[tuple[int, int]] = [(0, 0)]
    for m in range(step, limit + 1, step):
        ring: list[tuple[int, int]] = [
            (m, 0), (0, m), (-m, 0), (0, -m),
            (m, m), (m, -m), (-m, m), (-m, -m),
        ]
        for dx in range(-m + step, m, step):
            for dy in (-m, m):
                if (dx, dy) not in ring:
                    ring.append((dx, dy))
        for dy in range(-m + step, m, step):
            for dx in (-m, m):
                if (dx, dy) not in ring:
                    ring.append((dx, dy))
        offsets.extend(ring)
    return offsets


def within_radius(point: tuple[int, int], centre: tuple[int, int], radius: float) -> bool:
    """True when ``point`` lies within ``radius`` pixels (Euclidean) of ``centre``."""
    dx, dy = point[0] - centre[0], point[1] - centre[1]
    return dx * dx + dy * dy <= radius * radius


def learned_bias(game) -> tuple[int, int]:
    """The offset last observed to land on a control, or ``(0, 0)`` before the first success."""
    bias = getattr(game, "click_bias", (0, 0))
    return (int(bias[0]), int(bias[1]))


def remember_bias(game, offset: tuple[int, int]) -> None:
    """Store ``offset`` on the game object when it differs from the remembered one."""
    if offset != learned_bias(game):
        game.click_bias = offset


def ordered_offsets(radius: int, step: int, bias: tuple[int, int]):
    """The learned ``bias`` first, then the deterministic spiral without a duplicate bias."""
    yield bias
    for offset in spiral_offsets(radius, step):
        if offset != bias:
            yield offset


def click_verified(game, x: int, y: int, verify: Callable[[Image], bool], settle: float,
                   clock: Clock, radius: int = 12, tries: int = 10, *,
                   click: ClickFn | None = None, capture: CaptureFn | None = None,
                   avoid: AvoidFn | None = None, park: ParkFn | None = None,
                   precheck: Precheck | None = None) -> bool:
    """Click at ``(x, y)`` (and nearby offsets) until ``verify`` accepts a captured frame.

    ``click`` performs one click through the game's guarded input and returns False when a guard
    refused it (the whole helper then gives up without further input).  ``capture`` returns the
    frame to verify, or None when the caller could not capture safely.  ``avoid`` rejects candidate
    points (e.g. a neighbouring destructive button).  After every click the pointer is moved to
    ``park`` (the safe park point), ``settle`` elapses, and only then is the verification frame
    captured: the game draws its own pointer at the cursor, and a pointer resting on a tick box makes
    its state read ``unknown``.  ``park`` returns False when its guard refused the move (fail
    closed); without one, the helper moves ``game.move_to`` to ``layout.park_point()``.

    ``precheck`` (used for the confirm tick box) runs after parking, before each click.  "done"
    succeeds without a click, so a ticked box is never clicked (a click would untick it); "blocked"
    stops without a click.  At most ``tries`` clicks are sent, and every offset stays within
    ``radius``; False means the caller must fail closed.  The first offset tried is the game's
    remembered ``click_bias``; a successful different offset replaces it.
    """
    if click is None:
        def click(px: int, py: int) -> bool:
            game.click(px, py)
            return True
    if capture is None:
        capture = game.capture
    if park is None:
        def park() -> bool:
            game.move_to(*park_point())
            return True

    bias = learned_bias(game)
    sent = 0
    for dx, dy in ordered_offsets(radius, 2, bias):
        if sent >= tries:
            break
        px, py = x + dx, y + dy
        if avoid is not None and avoid(px, py):
            continue
        if precheck is not None:
            if not park():
                return False
            clock.sleep(settle)
            frame = capture()
            if frame is None:
                return False
            state = precheck(frame)
            if state == "done":
                return True
            if state == "blocked":
                return False
        if not click(px, py):
            return False
        sent += 1
        if not park():
            return False
        clock.sleep(settle)
        frame = capture()
        if frame is None:
            return False
        if verify(frame):
            remember_bias(game, (dx, dy))
            return True
    return False
