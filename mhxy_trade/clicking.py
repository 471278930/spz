"""Verified clicking for critical controls.

A synthetic click can be swallowed by the window manager when the game window was just activated,
and the game itself keeps its effective pointer slightly offset from the desktop cursor.  Either way
one click at one point is not proof that the control was hit.  ``click_verified`` gives every attempt
a *real pointer travel*: it parks the pointer on open ground, dwells briefly, moves onto the target,
settles, clicks, settles, parks again and only then captures the frame the caller verifies.  The
travel and the dwell make the game register a fresh hover instead of silently swallowing a burst of
clicks delivered at (nearly) the same position.

On a miss it retries at deterministic spiral offsets around the original point (callers choose a
4 px or fine 2 px step, radius 12 px), so a small position error is absorbed without ever clicking
blindly.  The game's click offset drifts
over a session (it was observed to move up-right after a few actions and to differ between runs), so
the search is deliberately wide and remembers the last offset that worked in ``game.click_bias``:
that offset is tried first on every new action and replaced whenever a different one succeeds.
Parking after each click matters for controls the game draws its own pointer on -- the confirm tick
box otherwise reads ``unknown`` because the pointer covers it.

Two safety details keep the burst from turning into a double action: consecutive click-downs are
spaced at least ``CLICK_SPACING_S`` apart, and a caller's ``precheck`` runs after the initial park so
a tick box that is already checked succeeds without ever being clicked again.
"""
from __future__ import annotations

from typing import Callable, Literal

from .aiming import OUTCOME_PRESSED, OUTCOME_REFUSED
from .layout import park_point
from .model import Clock, Image

ClickFn = Callable[[int, int], bool]
MoveFn = Callable[[int, int], bool]
CaptureFn = Callable[[], Image | None]
AvoidFn = Callable[[int, int], bool]
ParkFn = Callable[[], bool]
# ``record`` receives the spiral offset, whether the verified capture matched, and the input method
# used for that attempt ("SendInput" or "SetCursorPos").
RecordFn = Callable[[tuple[int, int], bool, str], None]
# Before each click an optional precheck reads the control's state after parking:
#   "done"    -> the target is already in its expected state; succeed without clicking
#   "proceed" -> safe to click (the control is in its not-yet-done state)
#   "blocked" -> unreadable/unsafe; stop without clicking (fail closed)
Precheck = Callable[[Image], Literal["done", "proceed", "blocked"]]

# The two input channels alternate attempt by attempt: attempt 0 uses SendInput, attempt 1
# SetCursorPos + mouse_event, attempt 2 SendInput, ...  The game swallows/ignores them differently,
# so alternating raises the chance that at least one method reaches the control.
METHOD_SENDINPUT = "SendInput"
METHOD_SETCURSOR = "SetCursorPos"

# The spiral the verified click searches (and the 交易 retries reuse): 4 px steps, radius 12 px.
CLICK_SPIRAL_STEP = 4
# The fine 2 px spiral used for the view tabs and the own-confirm box, where a miss is most likely.
FINE_SPIRAL_STEP = 2
SEARCH_RADIUS = 12
# Per-control retry budgets shared by production and the probe tools, so a probe mirrors the bot.
VIEW_CLICK_ATTEMPTS = 12
CHECKBOX_CLICK_ATTEMPTS = 30
TRADE_CLICK_ATTEMPTS = 6
# The live game randomly drops synthetic clicks and applies a random small offset, so the tab and
# confirm searches settle briefly between attempts and still get a full park -> target travel.
RETRY_SETTLE_S = 0.12
# A real pointer travel from the park point before each click, with a hover dwell...
TRAVEL_S = 0.15
# Aimed mode: after the press the pointer is parked and the control is read.  The game's drawn cursor
# needs a moment to leave (live: a confirm box ticked by the press still read "unknown" in the frame
# taken right after the park), so wait before the first capture and look again before calling a press
# a miss.  A miss costs the polls once; a hit usually takes the first.
PARK_WAIT_S = 0.25
VERIFY_POLLS = 3
VERIFY_POLL_GAP_S = 0.25
# ...and at least this long between two click-downs (the per-attempt settles are on top).
CLICK_SPACING_S = 0.15


def spiral_offsets(radius: int, step: int = CLICK_SPIRAL_STEP) -> list[tuple[int, int]]:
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


def ordered_offsets(radius: int, step: int, bias: tuple[int, int],
                    initial_offset: tuple[int, int] | None = None):
    """``initial_offset`` first when given, then the learned ``bias``, then the spiral.

    Each offset appears at most once, so a per-call compensation that equals a spiral point (or the
    learned bias) is not clicked again.  Without ``initial_offset`` the order is exactly the learned
    ``bias`` followed by the deterministic spiral, as before.
    """
    seen: set[tuple[int, int]] = set()
    if initial_offset is not None:
        seen.add(initial_offset)
        yield initial_offset
    if bias not in seen:
        seen.add(bias)
        yield bias
    for offset in spiral_offsets(radius, step):
        if offset not in seen:
            seen.add(offset)
            yield offset


def describe_attempts(attempts) -> str:
    """Chinese, compact diagnosis of every ``(offset, hit, method)`` attempt.

    ``hit`` is False on a miss, True on a hit and None for a click that was sent but cannot be
    verified directly (the 交易 button).  The count makes an exhausted budget explicit, and the list
    names the input channel and offset of every try so the operator can see what was searched.
    """
    def outcome(hit: bool | None) -> str:
        return "发送" if hit is None else ("命中" if hit else "未命中")

    tried = "、".join(f"({dx:+d},{dy:+d}){method}{outcome(hit)}"
                      for (dx, dy), hit, method in attempts)
    return f"尝试 {len(attempts)} 次，偏移：{tried or '无'}"


def click_verified(game, x: int, y: int, verify: Callable[[Image], bool], settle: float,
                   clock: Clock, radius: int = 12, tries: int = 8, *,
                   click: ClickFn | None = None, click_alt: ClickFn | None = None,
                   capture: CaptureFn | None = None,
                   avoid: AvoidFn | None = None, park: ParkFn | None = None,
                   move: MoveFn | None = None, precheck: Precheck | None = None,
                   record: RecordFn | None = None,
                   step: int = CLICK_SPIRAL_STEP,
                   initial_offset: tuple[int, int] | None = None,
                   aim: Callable[[], str] | None = None,
                   record_aim: Callable[[str, bool | None], None] | None = None) -> bool:
    """Click at ``(x, y)`` (and nearby offsets) until ``verify`` accepts a captured frame.

    Every attempt has the same shape, so each click sees real pointer travel and a fresh hover::

        guarded move(park) -> TRAVEL_S -> [precheck capture] -> guarded move(target) -> settle
        -> click -> settle -> guarded move(park) -> capture -> verify

    ``click``/``click_alt`` perform one click through two different input channels and return False
    when a guard refused it (the whole helper then gives up without further input).  They alternate
    attempt by attempt: attempt 0 uses ``click`` (SendInput), attempt 1 ``click_alt``
    (SetCursorPos + mouse_event), attempt 2 ``click`` again, and so on.  ``move`` is the guarded
    move to an arbitrary point; ``park`` is the guarded move to ``layout.park_point()``.  Both
    return False when their guard refused (fail closed); without them, the helper calls
    ``game.move_to`` directly.  ``capture`` returns the frame to verify, or None when the caller
    could not capture safely.  ``avoid`` rejects candidate points (e.g. a neighbouring destructive
    button).

    ``precheck`` (used for the confirm tick box) runs after parking and the travel dwell, before the
    target move and click.  "done" succeeds without a click, so a ticked box is never clicked (the
    live game never unticks it, so a click there could only be wasted or misread); "blocked" stops
    without a click.  ``record`` receives
    ``(offset, hit, method)`` for every verified attempt (hit False on a miss, method the input
    channel that was used) so a caller can report the search in diagnosis.

    At most ``tries`` clicks are sent (default 8), and every offset stays within ``radius`` on a
    deterministic ``step``-pixel spiral; False means the caller must fail closed.  The first offset
    tried is the game's remembered ``click_bias``; a successful different offset replaces it.  A
    per-call ``initial_offset`` (live evidence that this control consistently lands up-left) is tried
    before the bias, and a hit there is remembered as the new ``click_bias`` like any other offset.
    Consecutive click-downs are kept at least ``CLICK_SPACING_S`` apart on the injected clock, on top
    of the per-attempt settles.

    With ``aim`` (the aimed mode) the click is not sent at the OS pointer at all: ``aim`` steers the
    game's own cursor tip onto the control and presses once, returning one of the ``aiming.OUTCOME_*``
    strings.  Every attempt is ``park -> dwell -> [precheck] -> move onto the control -> aim -> (if
    pressed) park -> capture -> verify``; ``tries`` counts every attempt, an aim failure included;
    the offset spiral, ``click_bias``, ``initial_offset``, ``avoid`` and the input-channel alternation
    do not exist in this mode.  ``record_aim(outcome, hit)`` is told how each attempt ended (``hit``
    is the verification of a press, None for an aim failure).  A refused aim (the caller's guard)
    gives up at once.
    """
    if click is None:
        def click(px: int, py: int) -> bool:
            game.click(px, py)
            return True
    if click_alt is None:
        alternate = getattr(game, "click_alt", None)
        if alternate is None:
            click_alt = click  # a fake without the alternate channel keeps the old behaviour
        else:
            def click_alt(px: int, py: int) -> bool:
                alternate(px, py)
                return True
    if move is None:
        def move(px: int, py: int) -> bool:
            # The fresh park -> target travel must not teleport: prefer a paced interpolated path
            # when the game exposes one (LiveGame.move_path_to); fakes without it keep move_to.
            path_move = getattr(game, "move_path_to", None)
            if path_move is not None:
                path_move(px, py)
            else:
                game.move_to(px, py)
            return True
    if capture is None:
        capture = game.capture
    if park is None:
        def park() -> bool:
            game.move_to(*park_point())
            return True

    if aim is not None:
        return _click_verified_aimed(x, y, verify, settle, clock, tries, aim=aim, capture=capture,
                                     park=park, move=move, precheck=precheck, record_aim=record_aim)

    bias = learned_bias(game)
    sent = 0
    last_click_at: float | None = None
    for dx, dy in ordered_offsets(radius, step, bias, initial_offset):
        if sent >= tries:
            break
        px, py = x + dx, y + dy
        if avoid is not None and avoid(px, py):
            continue
        # 1. Start every attempt from open ground, dwell briefly, then read the control if asked.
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
        # 2. Real pointer travel onto the target, a hover dwell, then the click.
        if not move(px, py):
            return False
        clock.sleep(settle)
        if last_click_at is not None:
            deficit = CLICK_SPACING_S - (clock.now() - last_click_at)
            if deficit > 0:
                clock.sleep(deficit)
        method = METHOD_SENDINPUT if sent % 2 == 0 else METHOD_SETCURSOR
        click_fn = click if method == METHOD_SENDINPUT else click_alt
        if not click_fn(px, py):
            return False
        last_click_at = clock.now()
        sent += 1
        clock.sleep(settle)
        # 3. Park off the control before capturing, so the game's drawn pointer cannot hide it.
        if not park():
            return False
        frame = capture()
        if frame is None:
            return False
        hit = verify(frame)
        if record is not None:
            record((dx, dy), hit, method)
        if hit:
            remember_bias(game, (dx, dy))
            return True
    return False


def _click_verified_aimed(x: int, y: int, verify: Callable[[Image], bool], settle: float, clock: Clock,
                          tries: int, *, aim: Callable[[], str], capture: CaptureFn, park: ParkFn,
                          move: MoveFn, precheck: Precheck | None,
                          record_aim: Callable[[str, bool | None], None] | None) -> bool:
    """The aimed mode of ``click_verified`` (see its docstring)."""
    last_press_at: float | None = None
    for _ in range(tries):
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
        clock.sleep(settle)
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
