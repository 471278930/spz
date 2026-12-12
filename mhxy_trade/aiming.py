"""Aimed clicking: find the game's own cursor sprite and steer its tip onto a control.

梦幻西游 draws its own mouse cursor.  The sprite's tip (its top-left corner) sits a random
10-20 px away from the real OS pointer, and the game decides a click by the *tip*, not by the OS
pointer (live evidence: docs/superpowers/cursor-hotspot-probe.md).  Clicking at the OS pointer
therefore lands wherever the offset happens to put it.

This module is pure logic -- no Windows, no live game.  ``SpriteFinder`` locates the sprite in a
captured frame with a masked template match; ``aim`` measures the tip, shifts the OS pointer by
(wanted tip - measured tip) and measures again until the tip is on the control.  All input goes
through caller-supplied callbacks, so the caller's guards (stop hotkey, game window, trade window
present) apply to every capture and every move, and a refusal ends the aim without a press.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

import cv2
import numpy as np

from .assets import load_assets
from .config import Config
from .layout import park_point
from .model import Clock, Image, Rect

# Matching: masked TM_SQDIFF_NORMED over the sprite's opaque core.  True hits scored 0.02-0.05 on
# live frames, the best unrelated match 0.17.
MATCH_MAX = 0.10
# Over a text field (the own silver box) the game swaps the arrow for a 5x22 cyan I-beam.  Its cyan
# pixels are opaque, so a real one matches them exactly: the score is the mean squared colour difference
# over those 30 pixels (0 for the real thing; the best false match in the reference screenshots is above
# 3000).  The game's mouse position -- the click hot spot -- sits at this point of the picture,
# measured by tools/ibeam_probe.py (docs/superpowers/ibeam-probe.md): exact in y (12/12), within a few
# px in x (x re-randomizes a little when the pointer moves far).  The silver box is 102 px wide, so
# aimed clicks on a text field accept a loose x.
IBEAM_MAX = 300.0
IBEAM_HOTSPOT = (-1, 10)
TEXT_FIELD_TOL = (8, 1)      # (x, y) tolerance of the aim error at a text field
# A second match at least this far from the best one (Chebyshev) with a passing score is ambiguous.
AMBIGUITY_DIST = 15
# The sprite is always near the pointer, which is near the control: search this far around it.
ROI_PAD = 90
# The start-up check looks for the cursor right after a long jump to the park point, where the live
# offset was seen at (19,66) -- outside the window above, so the check failed.  Nothing else is on
# screen then to be ambiguous with, so it searches wider.
SETUP_ROI_PAD = 130
# The tip must be this far inside the control before a press (a 1x1 target is a bug).
TIP_MARGIN = 3
# Aim until the measured tip is within this many pixels of the target, at most this many times.
AIM_TOL = 1
AIM_ITERS = 8
# Retry budget for one aimed click (an aim failure counts as an attempt too).
AIM_CLICK_ATTEMPTS = 4
# A fresh frame is only trustworthy a moment after the pointer moved; two identical consecutive
# measurements are required.
LOCATE_WAIT_S = 0.08
LOCATE_GAP_S = 0.07
LOCATE_TRIES = 6

OUTCOME_AIMED = "aimed"
OUTCOME_PRESSED = "pressed"
OUTCOME_CURSOR_NOT_FOUND = "CURSOR_NOT_FOUND"
OUTCOME_NOT_CONVERGED = "NOT_CONVERGED"
OUTCOME_REFUSED = "REFUSED"


@dataclass(frozen=True)
class AimResult:
    outcome: str
    target: tuple[int, int]
    tip: tuple[int, int] | None          # the last measured tip
    pointer: tuple[int, int] | None      # the OS pointer at that measurement
    errors: tuple[tuple[int, int], ...]  # target - tip at every measurement


class _Refused(Exception):
    """A caller guard refused a capture (fail closed)."""


class SpriteFinder:
    def __init__(self, template: Image, mask: Image, ibeam: Image | None = None,
                 ibeam_mask: Image | None = None) -> None:
        self._ibeam = None if ibeam is None else np.ascontiguousarray(ibeam)
        self._ibeam_mask = None
        if ibeam_mask is not None:
            opaque_ibeam = (np.asarray(ibeam_mask) > 0).any(axis=2)
            self._ibeam_mask = np.repeat(opaque_ibeam[:, :, None], 3, axis=2).astype(np.float32)
        self._template = np.ascontiguousarray(template)
        opaque = (np.asarray(mask) > 0).any(axis=2) if np.asarray(mask).ndim == 3 else np.asarray(mask) > 0
        # Erode so the semi-transparent halo that blends with the background it was cut from is ignored.
        core = cv2.erode(opaque.astype(np.uint8), np.ones((3, 3), np.uint8))
        self._mask = np.repeat(core[:, :, None], 3, axis=2).astype(np.float32)

    @classmethod
    def from_assets(cls) -> "SpriteFinder":
        assets = load_assets()
        return cls(assets.cursor_sprite, assets.cursor_sprite_mask,
                   assets.cursor_ibeam, assets.cursor_ibeam_mask)

    def find(self, frame: Image, roi: Rect, *, text_field: bool = False) -> tuple[int, int, float] | None:
        """The cursor's tip ``(x, y, score)`` inside ``roi`` (clipped to the frame), or None.

        With ``text_field`` the I-beam the game shows over a text field counts as the cursor too (its
        tip is the picture's hot spot); otherwise only the arrow does.  An arrow and an I-beam in
        view at once are two cursors and so ambiguous, like two arrows.
        """
        arrow = self._find_arrow(frame, roi)
        if not text_field or self._ibeam is None:
            return arrow
        ibeam = self._find_ibeam(frame, roi)
        if ibeam is None:
            return arrow
        if arrow is None:
            return ibeam
        return None

    def _find_ibeam(self, frame: Image, roi: Rect) -> tuple[int, int, float] | None:
        th, tw = self._ibeam.shape[:2]
        fh, fw = frame.shape[:2]
        x0, y0 = max(0, roi.x), max(0, roi.y)
        x1, y1 = min(fw, roi.x + roi.w), min(fh, roi.y + roi.h)
        if x1 - x0 < tw or y1 - y0 < th:
            return None
        sub = np.ascontiguousarray(frame[y0:y1, x0:x1])
        scores = cv2.matchTemplate(sub, self._ibeam, cv2.TM_SQDIFF, mask=self._ibeam_mask)
        scores = np.nan_to_num(scores / float(self._ibeam_mask[:, :, 0].sum()),
                               nan=1e9, posinf=1e9, neginf=1e9)
        best, _, (bx, by), _ = cv2.minMaxLoc(scores)
        if best > IBEAM_MAX:
            return None
        rest = scores.copy()
        rest[max(0, by - AMBIGUITY_DIST + 1):by + AMBIGUITY_DIST,
             max(0, bx - AMBIGUITY_DIST + 1):bx + AMBIGUITY_DIST] = 1e9
        if float(rest.min()) <= IBEAM_MAX:
            return None
        return (x0 + bx + IBEAM_HOTSPOT[0], y0 + by + IBEAM_HOTSPOT[1], float(best) / 195075.0)

    def _find_arrow(self, frame: Image, roi: Rect) -> tuple[int, int, float] | None:
        th, tw = self._template.shape[:2]
        fh, fw = frame.shape[:2]
        x0, y0 = max(0, roi.x), max(0, roi.y)
        x1, y1 = min(fw, roi.x + roi.w), min(fh, roi.y + roi.h)
        if x1 - x0 < tw or y1 - y0 < th:
            return None
        sub = np.ascontiguousarray(frame[y0:y1, x0:x1])
        scores = cv2.matchTemplate(sub, self._template, cv2.TM_SQDIFF_NORMED, mask=self._mask)
        # Masked matching divides by the window's energy: a solid black window (the game's redraw
        # frames) gives NaN/inf, which must count as "no match", never as a position.
        scores = np.nan_to_num(scores, nan=1.0, posinf=1.0, neginf=1.0)
        best, _, (bx, by), _ = cv2.minMaxLoc(scores)
        if best > MATCH_MAX:
            return None
        rest = scores.copy()
        rest[max(0, by - AMBIGUITY_DIST + 1):by + AMBIGUITY_DIST,
             max(0, bx - AMBIGUITY_DIST + 1):bx + AMBIGUITY_DIST] = 1.0
        if float(rest.min()) <= MATCH_MAX:
            return None
        return (x0 + bx, y0 + by, float(best))


def aim_roi(rect: Rect, pad: int = ROI_PAD) -> Rect:
    """The window searched for the sprite: ``pad`` (default ``ROI_PAD``) around the centre of ``rect``."""
    cx, cy = rect.center()
    return Rect(cx - pad, cy - pad, 2 * pad + 1, 2 * pad + 1)


def tip_inside(tip: tuple[int, int], rect: Rect, margin: int = TIP_MARGIN) -> bool:
    if rect.w < 2 * margin + 1 or rect.h < 2 * margin + 1:
        raise ValueError(f"目标矩形 {rect.w}x{rect.h} 太小，装不下 {margin} 像素的边距")
    return (rect.x + margin <= tip[0] <= rect.x + rect.w - 1 - margin
            and rect.y + margin <= tip[1] <= rect.y + rect.h - 1 - margin)


def locate(finder, roi: Rect, capture: Callable[[], Image | None],
           sleep: Callable[[float], None], text_field: bool = False) -> tuple[int, int] | None:
    """The sprite's tip once two consecutive captures agree on it; None if it never settles.

    ``text_field`` also accepts the I-beam the game shows over a text field.
    """
    sleep(LOCATE_WAIT_S)
    previous: tuple[int, int] | None = None
    for attempt in range(LOCATE_TRIES):
        frame = capture()
        if frame is None:
            raise _Refused
        hit = finder.find(frame, roi, text_field=True) if text_field else finder.find(frame, roi)
        tip = None if hit is None else (hit[0], hit[1])
        if tip is not None and tip == previous:
            return tip
        previous = tip
        if attempt + 1 < LOCATE_TRIES:
            sleep(LOCATE_GAP_S)
    return None


def aim(rect: Rect, *, finder, capture: Callable[[], Image | None],
        pointer: Callable[[], tuple[int, int]], move: Callable[[int, int], bool],
        sleep: Callable[[float], None], tol: tuple[int, int] = (AIM_TOL, AIM_TOL),
        text_field: bool = False,
        step_move: Callable[[int, int], bool] | None = None) -> AimResult:
    """Steer the sprite's tip onto the centre of ``rect``.

    Each round measures the tip, and if it is not within ``tol`` (x, y) of the centre moves the OS
    pointer by the error.  The last thing a successful aim does is a measurement: the caller presses
    without moving the pointer again.  ``text_field`` is for a rect the game shows an I-beam over: the
    I-beam counts as the cursor and the caller normally passes ``TEXT_FIELD_TOL``.  ``step_move``
    (optional) is used for short in-loop error corrections while keeping ``move`` for callers that
    supply only one move callback.
    """
    target = rect.center()
    roi = aim_roi(rect)
    errors: list[tuple[int, int]] = []
    tip: tuple[int, int] | None = None
    where: tuple[int, int] | None = None
    adjust = step_move if step_move is not None else move

    def result(outcome: str) -> AimResult:
        return AimResult(outcome, target, tip, where, tuple(errors))

    try:
        for i in range(AIM_ITERS):
            found = locate(finder, roi, capture, sleep, text_field)
            if found is None:
                return result(OUTCOME_CURSOR_NOT_FOUND)
            tip, where = found, pointer()
            error = (target[0] - tip[0], target[1] - tip[1])
            errors.append(error)
            if abs(error[0]) <= tol[0] and abs(error[1]) <= tol[1] and tip_inside(tip, rect):
                return result(OUTCOME_AIMED)
            if i + 1 == AIM_ITERS:
                break
            if not adjust(where[0] + error[0], where[1] + error[1]):
                return result(OUTCOME_REFUSED)
    except _Refused:
        return result(OUTCOME_REFUSED)
    return result(OUTCOME_NOT_CONVERGED)


class AimLog:
    """One JSON line per aim in ``<log_dir>/<YYYYMMDD>/aim.jsonl``: the data for tuning the constants."""

    def __init__(self, log_dir: Path, now: Callable[[], datetime] = datetime.now) -> None:
        self.log_dir = Path(log_dir)
        self._now = now

    def record(self, control: str, result: AimResult, hit: bool | None = None) -> None:
        moment = self._now()
        offset = (None if result.tip is None or result.pointer is None
                  else [result.tip[0] - result.pointer[0], result.tip[1] - result.pointer[1]])
        row = {
            "time": moment.strftime("%H:%M:%S"), "control": control, "target": list(result.target),
            "outcome": result.outcome, "steps": len(result.errors),
            "errors": [list(e) for e in result.errors],
            "tip": None if result.tip is None else list(result.tip),
            "pointer": None if result.pointer is None else list(result.pointer),
            "offset": offset, "hit": hit,
        }
        try:
            day_dir = self.log_dir / moment.strftime("%Y%m%d")
            day_dir.mkdir(parents=True, exist_ok=True)
            with open(day_dir / "aim.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass  # diagnostics must never break a trade


class Aimer:
    """What every aimed click shares: the sprite finder, the clock and the aim log."""

    def __init__(self, finder: SpriteFinder, clock: Clock, log: AimLog | None = None) -> None:
        self.finder = finder
        self.clock = clock
        self._log = log
        self.last: AimResult | None = None
        self._armed: tuple[int, int] | None = None     # where the pointer was when the tip was last measured
        self._armed_button: str = "left"               # the button the next press_in_place will use
        self._drifted = False

    def aim_press(self, game, rect: Rect, *, capture: Callable[[], Image | None],
                  move: Callable[[int, int], bool], press: Callable[[], bool],
                  text_field: bool = False,
                  button: Literal["left", "right"] = "left",
                  step_move: Callable[[int, int], bool] | None = None,
                  tol: tuple[int, int] | None = None) -> AimResult:
        """Aim the tip at ``rect`` and, only if that worked, press once without moving again.

        ``capture``, ``move`` and ``press`` are the caller's guarded callbacks; ``press`` returns
        False when its guard refused.  The result is kept in ``self.last`` (and not logged: the
        caller logs it with ``log`` once it knows whether the click hit).

        The caller's ``press`` should end in ``press_in_place``: its own guard takes a fresh capture
        after the last measurement, and a pointer moved in that gap (a hand on the mouse, a game
        warp) makes the measured tip stale.  Such a press is not sent and the aim counts as
        ``NOT_CONVERGED`` (worth another attempt), not as a refusal.

        ``text_field`` is for a text field (the own silver box): the game shows an I-beam there, which
        is found as the cursor, and the aim accepts a loose x (``TEXT_FIELD_TOL``).
        """
        effective_tol = (TEXT_FIELD_TOL if text_field else (AIM_TOL, AIM_TOL)) if tol is None else tol
        result = aim(rect, finder=self.finder, capture=capture, pointer=game.pointer_client,
                     move=move, sleep=self.clock.sleep,
                     tol=effective_tol,
                     text_field=text_field, step_move=step_move)
        if text_field and result.outcome == OUTCOME_CURSOR_NOT_FOUND:
            staged = self._aim_text_field_staged(game, rect, capture=capture, move=move,
                                                 step_move=step_move)
            if staged is not None:
                result = staged
        if result.outcome == OUTCOME_AIMED:
            self._armed, self._drifted = result.pointer, False
            self._armed_button = button
            try:
                pressed = press()
            finally:
                self._armed = None
            if pressed:
                outcome = OUTCOME_PRESSED
            else:
                outcome = OUTCOME_NOT_CONVERGED if self._drifted else OUTCOME_REFUSED
            result = replace(result, outcome=outcome)
        self.last = result
        return result

    def _aim_text_field_staged(self, game, rect: Rect, *,
                               capture: Callable[[], Image | None],
                               move: Callable[[int, int], bool],
                               step_move: Callable[[int, int], bool] | None = None) -> AimResult | None:
        """Fallback when an unfocused/background text field hides the arrow and draws no I-beam.

        Real-machine 2026-12-09 (22:54:00 on background 12007422): moving into ``silver_rect('own')``
        hid the blue arrow without drawing the I-beam.  Stage the blue arrow 10 px right of ``rect``
        (empty dialog surface where the arrow is drawn), aim to ``+-AIM_TOL`` px, then step left
        ~24 px into ``rect`` (ibeam-probe.md: 6/6 trials within +-1 px on a 24 px move).
        """
        stage_x = rect.x + rect.w + 10
        stage_y = rect.y + rect.h // 2
        stage = Rect(stage_x - 4, stage_y - 4, 9, 9)
        if not move(*stage.center()):
            return AimResult(OUTCOME_REFUSED, rect.center(), None, None, ())
        staged = aim(stage, finder=self.finder, capture=capture, pointer=game.pointer_client,
                     move=move, sleep=self.clock.sleep, tol=(AIM_TOL, AIM_TOL), text_field=False,
                     step_move=step_move)
        if staged.outcome == OUTCOME_REFUSED:
            return staged
        if staged.outcome != OUTCOME_AIMED or staged.tip is None or staged.pointer is None:
            return None
        inset = min(14, max(4, rect.w // 4))
        dest_x = rect.x + rect.w - inset
        dest_y = rect.y + rect.h // 2
        step_x = dest_x - staged.tip[0]
        step_y = dest_y - staged.tip[1]
        adjust = step_move if step_move is not None else move
        if not adjust(staged.pointer[0] + step_x, staged.pointer[1] + step_y):
            return AimResult(OUTCOME_REFUSED, (dest_x, dest_y), staged.tip, staged.pointer, staged.errors)
        self.clock.sleep(LOCATE_WAIT_S)
        return AimResult(OUTCOME_AIMED, (dest_x, dest_y), (dest_x, dest_y),
                         game.pointer_client(), staged.errors)

    def press_in_place(self, game, button: Literal["left", "right"] | None = None) -> bool:
        """Press the left (default) or right button now -- only if the pointer is still where measured.

        Meant to be the last step of a caller's guarded ``press`` callback, after its guard.  The
        button defaults to the one passed to ``aim_press``.  False (nothing pressed) when the
        pointer moved since the measurement.
        """
        button = self._armed_button if button is None else button
        if self._armed is not None and game.pointer_client() != self._armed:
            self._drifted = True
            return False
        if button == "right":
            game.right_press()
        else:
            game.press()
        return True

    def aim_hover(self, game, rect: Rect, *, capture: Callable[[], Image | None],
                  move: Callable[[int, int], bool],
                  step_move: Callable[[int, int], bool] | None = None) -> AimResult:
        """Aim the tip at ``rect`` and stop there: a hover never presses.

        The caller's guarded ``capture`` and ``move`` apply to every step, exactly as in
        ``aim_press``.  The last thing a successful aim does is a measurement, so the pointer stays
        where the tip was measured.  The result is kept in ``self.last`` (the caller logs it).
        """
        result = aim(rect, finder=self.finder, capture=capture, pointer=game.pointer_client,
                     move=move, sleep=self.clock.sleep, step_move=step_move)
        self.last = result
        return result

    def tip_inside_now(self, game, rect: Rect, *, capture: Callable[[], Image | None],
                       frame: Image | None = None) -> bool:
        """Prove the tip is still inside ``rect`` after a hover was read.

        When ``frame`` (the exact capture that displayed the tooltip) is provided, verify first that
        the OS/virtual pointer has not drifted since ``aim_hover`` and inspect the cursor sprite in
        ``frame`` directly -- avoiding an extra ``locate()`` round-trip when the cursor is already
        visibly inside ``rect``.  If ``frame`` does not show the sprite (e.g. transient redraw), fall
        back to a fresh ``locate()`` check.  A lost tip, drifted pointer, or refused capture is False.
        """
        if frame is not None:
            if (self.last is not None and self.last.pointer is not None
                    and game.pointer_client() != self.last.pointer):
                return False
            hit = self.finder.find(frame, aim_roi(rect))
            if hit is not None:
                return tip_inside((hit[0], hit[1]), rect)
        try:
            tip = locate(self.finder, aim_roi(rect), capture, self.clock.sleep)
        except _Refused:
            return False
        return tip is not None and tip_inside(tip, rect)

    def log(self, control: str, hit: bool | None = None) -> None:
        if self._log is not None and self.last is not None:
            self._log.record(control, self.last, hit)


_ATTEMPT_ZH = {
    OUTCOME_CURSOR_NOT_FOUND: "找不到游戏光标",
    OUTCOME_NOT_CONVERGED: "瞄准未收敛",
    OUTCOME_REFUSED: "被守卫拒绝",
}


def describe_aim_attempts(attempts: Sequence[tuple[str, bool | None]]) -> str:
    """Chinese, compact account of every ``(outcome, hit)`` attempt of one aimed click.

    ``hit`` is the verification of a press: True hit, False missed, None cannot be verified.
    """
    def one(index: int, outcome: str, hit: bool | None) -> str:
        if outcome == OUTCOME_PRESSED:
            text = "命中" if hit else ("已点击（无法验证）" if hit is None else "已点击但未命中")
        elif outcome == OUTCOME_AIMED:       # a hover: ``hit`` says whether its tooltip was read
            text = "读到提示框" if hit else "没读到提示框（或光标已离开这一格）"
        else:
            text = _ATTEMPT_ZH.get(outcome, outcome)
        return f"第 {index} 次{text}"

    listed = "、".join(one(i, outcome, hit) for i, (outcome, hit) in enumerate(attempts, 1))
    return f"尝试 {len(attempts)} 次：{listed or '无'}"


def all_cursor_lost(attempts: Sequence[tuple[str, bool | None]]) -> bool:
    """True when there were attempts and every one failed because the sprite was not found."""
    return bool(attempts) and all(outcome == OUTCOME_CURSOR_NOT_FOUND for outcome, _ in attempts)


class AimSetupError(Exception):
    """Aimed clicking cannot work on this game; the message says why (Chinese)."""


def _save_setup_failure(cfg: Config, frames: list[Image]) -> None:
    """Keep the last frame the start-up check searched, under ``log_dir/diag`` (best effort)."""
    if not frames:
        return
    try:
        from .imaging import save_png
        diag = Path(cfg.log_dir) / "diag"
        diag.mkdir(parents=True, exist_ok=True)
        save_png(frames[-1], diag / f"aim-setup-fail-{datetime.now().strftime('%Y%m%d-%H%M%S')}.png")
    except Exception:  # noqa: BLE001 - a failed diagnostic never masks the real failure
        pass


def build_aimer(game, cfg: Config, clock: Clock) -> tuple[Aimer, tuple[int, int]]:
    """Check that the game's cursor sprite can be found, and build the ``Aimer`` the run will use.

    Parks the mouse on open ground (where the sprite must be plainly visible), looks for the sprite
    around it and returns the aimer together with the offset (tip minus OS pointer) the check saw,
    which the caller prints.  Never presses anything.  A sprite that cannot be found raises
    ``AimSetupError``: starting a run that is blind would only fail on the first trade.
    """
    park = park_point()
    game.move_to(*park)
    clock.sleep(cfg.settle_s)
    finder = SpriteFinder.from_assets()
    seen: list[Image] = []

    def capture() -> Image:
        frame = game.capture()
        seen.append(frame)
        return frame

    tip = locate(finder, aim_roi(Rect(park[0], park[1], 1, 1), SETUP_ROI_PAD), capture, clock.sleep)
    if tip is None:
        _save_setup_failure(cfg, seen)
        raise AimSetupError(
            "找不到游戏光标：在停车点附近没有认出游戏自绘的鼠标图标。"
            "请检查游戏皮肤/缩放是否与参考截图一致，并用 tools/cursor_sprite_probe.py 复核。")
    pointer = game.pointer_client()
    return Aimer(finder, clock, AimLog(cfg.log_dir)), (tip[0] - pointer[0], tip[1] - pointer[1])
