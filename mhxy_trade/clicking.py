"""Verified clicking for critical controls.

A synthetic click can be swallowed by the window manager when the game window was just activated,
and the game itself keeps its effective pointer slightly offset from the desktop cursor.  Either way
one click at one point is not proof that the control was hit.  ``click_verified`` clicks, lets the UI
settle, captures, and accepts the click only when the caller's ``verify`` predicate says the target
reached its expected state.  On a miss it retries at deterministic 2 px spiral offsets around the
original point, so a small position error is absorbed without ever clicking blindly.
"""
from __future__ import annotations

from typing import Callable

from .model import Clock, Image

ClickFn = Callable[[int, int], bool]
CaptureFn = Callable[[], Image | None]
AvoidFn = Callable[[int, int], bool]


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


def click_verified(game, x: int, y: int, verify: Callable[[Image], bool], settle: float,
                   clock: Clock, radius: int = 5, tries: int = 5, *,
                   click: ClickFn | None = None, capture: CaptureFn | None = None,
                   avoid: AvoidFn | None = None) -> bool:
    """Click at ``(x, y)`` (and nearby offsets) until ``verify`` accepts a captured frame.

    ``click`` performs one click through the game's guarded input and returns False when a guard
    refused it (the whole helper then gives up without further input).  ``capture`` returns the
    frame to verify, or None when the caller could not capture safely.  ``avoid`` rejects candidate
    points (e.g. a neighbouring destructive button).  At most ``tries`` clicks are sent, and every
    offset stays within ``radius``; False means the caller must fail closed.
    """
    if click is None:
        def click(px: int, py: int) -> bool:
            game.click(px, py)
            return True
    if capture is None:
        capture = game.capture

    sent = 0
    for dx, dy in spiral_offsets(radius):
        if sent >= tries:
            break
        px, py = x + dx, y + dy
        if avoid is not None and avoid(px, py):
            continue
        if not click(px, py):
            return False
        sent += 1
        clock.sleep(settle)
        frame = capture()
        if frame is None:
            return False
        if verify(frame):
            return True
    return False
