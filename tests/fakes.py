"""Fakes for driving TradeReader / TradeRunner without a live game.

ScriptedGame is a fake of the game's *visible* behaviour, not of the components' internals: it owns
a current view and a mouse position, returns the current view's frame, replaces that frame with the
hover frame while a slot is hovered, switches views when a tab is pressed, paints typed digits
into the own silver box, ticks the own confirm box when it is pressed, and reacts to the
trade/cancel buttons.  Every call is recorded so tests can assert the actions taken.

Without a ``CursorWorld`` the OS pointer is the game's click point and no cursor sprite is drawn;
pair such a game with a ``DirectAimer`` to test the flow of a run without testing the aim.  With a
``CursorWorld`` the game draws its own sprite and clicks by its tip, and the real ``Aimer`` is used.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Literal, Sequence

import numpy as np

from mhxy_trade import storage_layout as SL
from mhxy_trade.aiming import OUTCOME_AIMED, OUTCOME_PRESSED, OUTCOME_REFUSED, AimResult
from mhxy_trade.assets import load_assets
from mhxy_trade.config import Config
from mhxy_trade.imaging import load_png, paste
from mhxy_trade.layout import (cancel_button_rect, checkbox_rect, dialog_rect, neutral_rect, park_point,
                               qty_rect, silver_rect, slot_rect, summon_row_rect, tab_rect,
                               trade_button_rect)
from mhxy_trade.model import Image, Rect, View
from mhxy_trade.storage_assets import load_storage_assets
from mhxy_trade.tooltip import find_tooltip
from tests.helpers import paint_cursor, paint_ibeam

# The simulated UI settles instantly, so tests can use a short (but non-zero) settle time and a
# one-second step timeout; neither is ever slept for real (FakeClock only accumulates).
CFG = Config(mode="observe", max_total=None, max_silver_digits=None,
             settle_s=0.05, step_timeout_s=1)

# A full-mode config for TradeRunner tests.  The short waits keep the simulated timeouts cheap; the
# safety caps are the values the controller fixed for auto mode.
AUTO_CFG = Config(mode="auto", max_total=10_000, max_silver_digits=6,
                  wait_confirm_s=1, step_timeout_s=1, settle_s=0.05, finalize_timeout_s=1)

# Own silver-box drawing geometry, measured on fixture 04 ("100" typed, no caret):
# digits.read_number trims 5 px left/right and 1 px top/bottom from the box; the first glyph starts
# 5 px into that interior and 5 px down; glyphs are laid out left to right with a small gap.
_SILVER_MARGIN_X, _SILVER_MARGIN_Y = 5, 1
_FIRST_GLYPH_X, _FIRST_GLYPH_Y, _GLYPH_GAP = 5, 5, 2


def _in_rect(rect: Rect, x: int, y: int) -> bool:
    return rect.x <= x < rect.x + rect.w and rect.y <= y < rect.y + rect.h


# Where the game's own cursor sits in the live reference screenshots (fixtures 01-09); see
# tests/test_aiming.py, which pins them with the sprite finder.
NATIVE_CURSOR_TIPS = {1: (668, 259), 2: (664, 357), 3: (405, 285), 4: (508, 255), 5: (410, 253),
                      6: (481, 303), 7: (136, 348), 8: (210, 346), 9: (269, 364)}

# Every control the aimed clicks target (the runner tests extend this as controls are aimed at).
AIM_CONTROL_RECTS: list[Rect] = [tab_rect("items"), tab_rect("summons"), checkbox_rect("own", "items"),
                                 silver_rect("own"), trade_button_rect(), cancel_button_rect(),
                                 neutral_rect()]


# How many closed-window captures pass before a queued second trade window appears.
_NEXT_TRADE_AFTER_GONE_CAPTURES = 12


class CursorWorld:
    """The game draws its own cursor sprite, and the sprite's tip -- not the OS pointer -- decides clicks.

    The tip sits ``offset`` away from the OS pointer.  ``offsets`` are used in order (the first one
    before any move).  ``reroll`` says when the next one takes over: ``"long"`` -- a single move of
    at least ``long_move_px`` (what the live game was observed to do: a jump from the park point
    gives a new offset, small corrections keep it); ``"every"`` -- every move (the worst case);
    ``"never"`` -- the first one forever.  ``hit="pointer"`` models a game that clicks at the OS
    pointer.  The sprite can be hidden from the start or after some presses (a skin change).  Over a
    text field (the own silver box) the live game draws a cyan I-beam instead of the arrow, whose
    picture sits ``IBEAM_HOTSPOT`` from the game's position; ``ibeam_over_text`` (default on, like
    the live game) models that, off keeps the arrow everywhere.
    """

    def __init__(self, offsets: Sequence[tuple[int, int]] = ((14, -6),),
                 reroll: Literal["long", "every", "never"] = "long", long_move_px: int = 30,
                 hit: Literal["tip", "pointer"] = "tip", sprite_visible: bool = True,
                 hide_after_presses: int | None = None, ibeam_over_text: bool = True,
                 park_lag_captures: int = 0) -> None:
        if reroll not in ("long", "every", "never") or hit not in ("tip", "pointer"):
            raise ValueError("bad CursorWorld options")
        self.offsets = list(offsets)
        self.reroll, self.long_move_px, self.hit = reroll, long_move_px, hit
        self.sprite_visible, self.hide_after_presses = sprite_visible, hide_after_presses
        self.ibeam_over_text = ibeam_over_text
        # After the pointer is parked the game's drawn cursor needs a moment to leave: the next this
        # many captures still show it where it was (live: a confirm tick read as "unknown" right after
        # the park, although the box was ticked).
        self.park_lag_captures = park_lag_captures
        self.presses = 0
        self._index = 0

    @property
    def offset(self) -> tuple[int, int]:
        return self.offsets[self._index % len(self.offsets)]

    def moved(self, old: tuple[int, int], new: tuple[int, int]) -> None:
        distance = max(abs(new[0] - old[0]), abs(new[1] - old[1]))
        if self.reroll == "every" or (self.reroll == "long" and distance >= self.long_move_px):
            self._index += 1

    def tip(self, pointer: tuple[int, int]) -> tuple[int, int]:
        return (pointer[0] + self.offset[0], pointer[1] + self.offset[1])

    @property
    def sprite_drawn(self) -> bool:
        return self.sprite_visible and (self.hide_after_presses is None
                                        or self.presses < self.hide_after_presses)


class FakeClock:
    """A clock whose time only advances when the code under test asks it to sleep."""

    def __init__(self) -> None:
        self._now = 0.0

    def now(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now += seconds


class DirectAimer:
    """An aimer for flow tests: no sprite is drawn or searched, the pointer is the tip.

    It has the call pattern of the real ``Aimer`` with one measurement -- one guarded capture, a
    guarded move only if the pointer is not yet on the control's centre, then the caller's guarded
    ``press`` -- so capture counts in flow tests stay close to a live run.  A guard that says no is a
    ``REFUSED`` aim, exactly as with the real ``Aimer``.  ``press_in_place`` presses unconditionally
    (nothing was measured, so nothing can have drifted).
    """

    def __init__(self) -> None:
        self.last: AimResult | None = None
        self.aimed: list[Rect] = []            # every rect an aim was asked for, in order
        self.hovered: list[Rect] = []          # every slot a hover aim was asked for, in order
        self._armed_button = "left"

    def aim_press(self, game, rect: Rect, *, capture, move, press,
                  text_field: bool = False, button: str = "left",
                  step_move=None) -> AimResult:
        target = rect.center()
        self.aimed.append(rect)
        self._armed_button = button
        adjust = step_move if step_move is not None else move
        pressed = (capture() is not None
                   and (game.pointer_client() == target or adjust(*target))
                   and press())
        outcome = OUTCOME_PRESSED if pressed else OUTCOME_REFUSED
        self.last = AimResult(outcome, target, target if pressed else None,
                              target if pressed else None, ((0, 0),) if pressed else ())
        return self.last

    def press_in_place(self, game, button: str | None = None) -> bool:
        button = self._armed_button if button is None else button
        if button == "right":
            game.right_press()
        else:
            game.press()
        return True

    def aim_hover(self, game, rect: Rect, *, capture, move, step_move=None) -> AimResult:
        """The hover twin of ``aim_press``: one guarded capture, a move only if needed, no press."""
        target = rect.center()
        self.hovered.append(rect)
        adjust = step_move if step_move is not None else move
        aimed = capture() is not None and (game.pointer_client() == target or adjust(*target))
        outcome = OUTCOME_AIMED if aimed else OUTCOME_REFUSED
        self.last = AimResult(outcome, target, target if aimed else None,
                              target if aimed else None, ((0, 0),) if aimed else ())
        return self.last

    def tip_inside_now(self, game, rect: Rect, *, capture, frame=None) -> bool:
        """The pointer is the tip: inside the rect, after one guarded capture (or reusing ``frame``)."""
        if frame is not None:
            return _in_rect(rect, *game.pointer_client())
        return capture() is not None and _in_rect(rect, *game.pointer_client())

    def log(self, control: str, hit: bool | None = None) -> None:
        pass


class ScriptedGame:
    def __init__(self, silver_glyphs: dict[str, Image] | None = None, *,
                 after_trade: str = "gone", corrupt_typing: bool = False,
                 checkbox_sticks: bool = True, vanish_after_type: bool = False,
                 popup_after_type: bool = False, window_ok_flag: bool = True,
                 lose_window_after_type: bool = False, unreadable_after_type: bool = False,
                 gone_frame: Image | None = None, popup_frame: Image | None = None,
                 pointer_segment_in_silver: bool = False,
                 trade_button_enable_after_captures: int = 0,
                 trade_button_never_enables: bool = False,
                 swallow_trade_clicks: int = 0,
                 swallow_own_confirm_clicks: int = 0,
                 require_defocus_for_checkbox: bool = False,
                 cursor_world: CursorWorld | None = None,
                 own_confirm_sticky: bool = False) -> None:
        if after_trade not in ("gone", "popup", "same", "disabled"):
            raise ValueError(f"bad after_trade: {after_trade!r}")
        self.actions: list[tuple] = []        # ("move",x,y) / ("press",) / ("type",text) / ("backspaces",n)
        self.calls: list[tuple] = []          # every Game call, including capture/window_ok
        self.stray_clicks: list[tuple[int, int]] = []
        self.ignore_move_away = False         # simulate a tooltip that stays after the mouse leaves
        self.silver_glyphs = dict(silver_glyphs or {})
        self.after_trade = after_trade        # what clicking 交易 does: close / popup / stay
        self.corrupt_typing = corrupt_typing  # type a different number than requested
        self.checkbox_sticks = checkbox_sticks  # clicking the own box toggles it like the real box
        self.vanish_after_type = vanish_after_type  # window disappears right after typing
        self.popup_after_type = popup_after_type    # an unknown popup appears right after typing
        self.window_ok_flag = window_ok_flag  # False: the game window is gone
        self.lose_window_after_type = lose_window_after_type  # game window lost mid-trade
        # Typing succeeds visibly but the box paints something no enrolled glyph matches, so the
        # runner's read-back is permanently "unreadable" (models the live SILVER_MISMATCH).
        self.unreadable_after_type = unreadable_after_type
        self.gone_frame = gone_frame          # the closed-window frame (else derived from the items frame)
        self.popup_frame = popup_frame        # the unknown-popup frame (else derived from the items frame)
        # A rect the mouse cursor obstructs while the cursor is inside it (models the real cursor
        # covering a checkbox and making checkbox_state read "unknown").
        self.cursor_obstructs: Rect | None = None
        # Draw the game's pointer as an extra segment in our silver box while the cursor rests
        # there (models the live SILVER_MISMATCH: read-back saw the pointer's bar and diamond).
        self.pointer_segment_in_silver = pointer_segment_in_silver
        # The 交易 button turns dark red once our own confirm is ticked (the real gate).  A test can
        # delay that by N captures or disable it forever; the next N trade/own-confirm clicks can be
        # swallowed (recorded but ignored) to exercise the runner's retries.
        self.trade_button_enable_after_captures = trade_button_enable_after_captures
        self.trade_button_never_enables = trade_button_never_enables
        self._swallow_trade_clicks = swallow_trade_clicks
        self._swallow_own_confirm_clicks = swallow_own_confirm_clicks
        # Model the live defocus problem: while the silver edit box has keyboard focus the next
        # click elsewhere only leaves the box.  A neutral click on the dialog clears that focus.
        self.require_defocus_for_checkbox = require_defocus_for_checkbox
        # The live game never unticks the own confirm box when it is clicked again, and once it is ticked
        # the offer is locked: the silver amount cannot be edited (nor items or summons changed).  Off by
        # default (the older tests toggle the box and edit freely).
        self.own_confirm_sticky = own_confirm_sticky
        self._edit_focused = False
        self._own_confirmed = False
        self._captures_since_own_confirm = 0
        self._popup_active = False
        self._trade_pending = False          # after_trade == "disabled": window waits, button greys out
        self._frames: dict[View, Image | None] = {"items": None, "summons": None}
        self._view: View = "items"
        self._hover: dict[int, Image] = {}
        self._hovered: int | None = None
        self._x, self._y = -1, -1
        self._lost_after: int | None = None
        self._window_lost = False
        self._gone = False                    # the trade window has closed
        self._gone_captures = 0
        self._next: tuple[Image, Image, View] | None = None
        self._own_silver_text = ""            # what the own silver edit box currently shows
        self._idle_captures = 0               # consecutive captures with no input in between
        self._close_after_idle: int | None = None  # one-shot: close after this many idle captures
        self._close_when: Callable[["ScriptedGame"], bool] | None = None
        self._swallow_tab_clicks = 0          # the next N view-tab clicks are ignored by the game
        self._unknown_view_captures: set[int] = set()  # these captures are unrecognizable but present
        self._absent_captures: set[int] = set()  # these captures transiently miss the trade window
        self.trades_presented = 1            # how many distinct trade windows have been shown
        # With a cursor world the game draws its own cursor sprite and clicks by its tip.  Without one
        # the pointer is the tip and nothing is drawn: the flow tests, which run with a DirectAimer.
        self.cursor_world = cursor_world
        self.press_points: list[tuple[int, int]] = []   # where every press really landed
        self._lag_tip: tuple[int, int] = (0, 0)
        self._lag_left = 0

    # ---- test setup -----------------------------------------------------------------------------------------
    def set_view_frames(self, items: Image | None = None, summons: Image | None = None,
                        hover: dict[int, Image] | None = None) -> None:
        if items is not None:
            self._frames["items"] = items
        if summons is not None:
            self._frames["summons"] = summons
        if hover is not None:
            self._hover = dict(hover)

    def start_in(self, view: View) -> None:
        if view not in ("items", "summons"):
            raise ValueError(f"bad view: {view!r}")
        self._view = view

    def window_lost_after(self, n: int) -> None:
        """window_ok() starts returning False once more than n Game calls have happened."""
        self._lost_after = n

    def swallow_tab_clicks(self, n: int) -> None:
        """The game ignores the next `n` clicks on a view tab (a swallowed synthetic click).

        The click is still recorded as an action: the program did send it, the game just did not
        react.  Modelled on the observed one-click loss when the window was just activated.
        """
        self._swallow_tab_clicks = n

    def make_view_unknown_on_captures(self, *indices: int) -> None:
        """Those capture numbers return an unrecognizable frame with the trade window still present.

        Models a transient verification capture in which no view can be detected (e.g. mid-switch);
        the title band still matches, so this is *not* a closed window.
        """
        self._unknown_view_captures = set(indices)

    def make_trade_window_absent_on_captures(self, *indices: int) -> None:
        """Those capture numbers return the closed-window frame although the window is still open.

        Models a single ``grab`` that transiently missed the trade window (tearing / redraw): the
        reader's double-confirm must not treat such a capture as proof that the window is gone.
        """
        self._absent_captures = set(indices)

    def lose_window(self) -> None:
        """The game window is gone from now on (window_ok() returns False)."""
        self._window_lost = True

    def close_trade_window(self) -> None:
        """The trade window itself closes while the game window stays healthy."""
        self._close_window()

    def close_trade_window_when(self, predicate: Callable[["ScriptedGame"], bool]) -> None:
        """Close the trade window at the start of the first capture for which `predicate` is true.

        `predicate` receives this fake, can inspect ``capture_count``/``actions``, and is only
        consulted while the trade window is still open.  It models the human closing the window
        while the reader is parked and reading.
        """
        self._close_when = predicate

    def close_trade_window_after_idle_captures(self, n: int) -> None:
        """Close the window once `n` consecutive captures have happened with no input in between.

        Models the human closing the window after the bot's pass: while the runner waits for the
        window to disappear it only captures, so the counter reaches `n`; during a pass every input
        resets it.  One-shot.
        """
        self._close_after_idle = n

    def place_mouse(self, x: int, y: int) -> None:
        """Put the cursor somewhere before the run (e.g. resting on a checkbox)."""
        self._set_mouse(x, y)

    @property
    def mouse(self) -> tuple[int, int]:
        return (self._x, self._y)

    @property
    def capture_count(self) -> int:
        return sum(1 for call in self.calls if call[0] == "capture")

    @property
    def own_silver_text(self) -> str:
        """Exactly what the own silver edit box shows (digits typed are appended)."""
        return self._own_silver_text

    @property
    def own_confirm_checked(self) -> bool:
        return self._own_checkbox_checked()

    def set_own_silver(self, text: str) -> None:
        """Paint text into the own silver edit box without recording a type action (setup only)."""
        self._render_own_silver(text)

    def corrupt_own_confirm(self) -> None:
        """Make the own confirm box match neither reference, i.e. checkbox_state reads 'unknown'."""
        frame = self._frames["items"]
        if frame is None:
            raise RuntimeError("no items frame")
        out = frame.copy()
        r = checkbox_rect("own", "items")
        out[r.y + r.h // 2, r.x + r.w // 2] ^= 1
        self._frames["items"] = out

    def queue_trade(self, items: Image, summons: Image, *, start_view: View = "items") -> None:
        """After the current trade window closes, present this second trade on the twelfth capture.

        The captures after closing are the closed-window frame, so both a finishing ``run_once`` and
        the following two-consecutive-captures "window is gone" confirmation see it gone; the next
        capture installs the second trade, optionally starting in the summons view.  A run_once that
        presses 交易 captures the closed frame up to six times (the guard's re-samples before the
        park, then the close poll), plus two for the confirmation, so the threshold keeps a margin
        and the confirmation can never be starved by an extra diagnostic capture.
        """
        if start_view not in ("items", "summons"):
            raise ValueError(f"bad view: {start_view!r}")
        self._next = (items, summons, start_view)

    # ---- Game protocol --------------------------------------------------------------------------------------
    def capture(self) -> Image:
        self._record(("capture",))
        if self._gone and self._next is not None:
            self._gone_captures += 1
            if self._gone_captures >= _NEXT_TRADE_AFTER_GONE_CAPTURES:
                items, summons, start_view = self._next
                self._next = None
                self._frames = {"items": items, "summons": summons}
                self._view = start_view
                self._hover = {}
                self._hovered = None
                self._gone = False
                self._gone_captures = 0
                self._own_silver_text = ""
                self._own_confirmed = False
                self._captures_since_own_confirm = 0
                self._popup_active = False
                self._trade_pending = False
                self.trades_presented += 1
        if not self._gone:
            if self._close_when is not None and self._close_when(self):
                self._close_window()
            elif (self._close_after_idle is not None
                  and self._idle_captures >= self._close_after_idle):
                self._close_window()
                self._close_after_idle = None
        if self._gone:
            out = self._gone_image().copy()
        elif self._view == "items" and self._hovered is not None and self._hovered in self._hover:
            out = self._hover[self._hovered].copy()
        else:
            frame = self._frames[self._view]
            if frame is None:
                raise RuntimeError(f"no frame set for the {self._view!r} view")
            out = frame.copy()
        if not self._gone:
            if self._own_confirmed:
                self._captures_since_own_confirm += 1
            self._paint_trade_button(out)
        self._maybe_draw_cursor(out)
        self._maybe_paint_sprite(out)
        if not self._gone:
            self._maybe_draw_pointer_segment(out)
        if not self._gone and self.capture_count in self._absent_captures:
            return closed_frame(out)
        if not self._gone and self.capture_count in self._unknown_view_captures:
            return popup_overlay(out)
        return out

    def move_to(self, x: int, y: int) -> None:
        self._record(("move", x, y))
        self._set_mouse(x, y)

    def move_path_to(self, x: int, y: int) -> None:
        self.move_to(x, y)

    def pointer_client(self) -> tuple[int, int]:
        return (self._x, self._y)

    def press(self) -> None:
        self._record(("press",))
        self._press_at_pointer()

    def _press_at_pointer(self) -> None:
        """A left press where the game is looking: the sprite's tip in a cursor world."""
        x, y = self._hit_point()
        if self.cursor_world is not None:
            self.cursor_world.presses += 1
        self.press_points.append((x, y))
        was_focused = self._edit_focused
        # Clicking into the silver edit box focuses it; clicking anywhere else leaves it.
        self._edit_focused = _in_rect(silver_rect("own"), x, y)
        tab = self._tab_at(x, y)
        if tab is not None:
            if self._swallow_tab_clicks > 0:
                self._swallow_tab_clicks -= 1
                return
            self._view = tab
        elif _in_rect(checkbox_rect("own", "items"), x, y):
            self._own_checkbox_clicked(x, y, was_focused)
        elif _in_rect(cancel_button_rect(), x, y):
            self._close_window()
        elif _in_rect(trade_button_rect(), x, y):
            self._trade_clicked()
        else:
            self.stray_clicks.append((x, y))

    def _tab_at(self, x: int, y: int) -> View | None:
        for view in ("items", "summons"):
            if _in_rect(tab_rect(view), x, y):
                return view
        return None

    def type_digits(self, text: str) -> None:
        self._record(("type", text))
        if self.own_confirm_sticky and self._own_checkbox_checked():
            return  # the offer is locked once our confirm is ticked
        self._edit_focused = True  # typing keeps the edit box focused until something else is clicked
        shown = self._corrupted(text) if self.corrupt_typing else text
        # The real edit box appends: typing again after a previous amount produces its
        # concatenation, which is exactly the dangerous behaviour tests must be able to catch.
        self._paint_own_silver(shown)
        if self.unreadable_after_type:
            self._make_own_silver_unreadable()
        if self.popup_after_type:
            self._frames["items"] = self._popup_image()
            self._popup_active = True
        if self.lose_window_after_type:
            self._window_lost = True
        if self.vanish_after_type:
            self._close_window()

    def press_backspaces(self, times: int) -> None:
        """Delete up to `times` characters from the own silver box, like the real edit box."""
        if times < 0:
            raise ValueError(f"退格次数不能为负数（收到 {times}）")
        self._record(("backspaces", times))
        if self.own_confirm_sticky and self._own_checkbox_checked():
            return  # the offer is locked once our confirm is ticked
        self._render_own_silver(self._own_silver_text[:max(0, len(self._own_silver_text) - times)])

    def window_ok(self) -> bool:
        self._record(("window_ok",))
        if not self.window_ok_flag or self._window_lost:
            return False
        return self._lost_after is None or len(self.calls) <= self._lost_after

    # ---- button behaviour -----------------------------------------------------------------------------------
    def _close_window(self) -> None:
        self._gone = True
        self._gone_captures = 0

    def _trade_clicked(self) -> None:
        if self._swallow_trade_clicks > 0:
            self._swallow_trade_clicks -= 1
            return
        if self.after_trade == "same":
            return
        if self.after_trade == "disabled":
            # Our 交易 registered: the button greys out and the window waits for the other side.
            self._trade_pending = True
            return
        if self.after_trade == "popup":
            self._frames["items"] = self._popup_image()
            self._popup_active = True
            return
        self._close_window()

    def _own_checkbox_clicked(self, x: int, y: int, was_edit_focused: bool = False) -> None:
        if not self.checkbox_sticks:
            return
        if self.require_defocus_for_checkbox and was_edit_focused:
            return  # this click only left the silver edit box; it did not reach the box
        if self._swallow_own_confirm_clicks > 0:
            self._swallow_own_confirm_clicks -= 1
            return
        if self.own_confirm_sticky and self._own_checkbox_checked():
            return  # the live game keeps a ticked confirm box ticked
        frame = self._frames["items"]
        if frame is None:
            raise RuntimeError("no items frame to tick the own checkbox in")
        # The real box toggles: the first click ticks it, the next unticks it.
        out = frame.copy()
        asset = (load_assets().checkbox_unchecked if self._own_checkbox_checked()
                 else load_assets().checkbox_checked)
        paste(out, checkbox_rect("own", "items"), asset)
        self._frames["items"] = out
        self._own_confirmed = self._own_checkbox_checked()
        self._captures_since_own_confirm = 0

    def _paint_trade_button(self, frame: Image) -> None:
        """Paint the real 交易 button state: grey until our confirm is ticked (and any fake delay elapsed)."""
        if self._popup_active:
            return
        enabled = (self._own_confirmed and not self._trade_pending
                   and not self.trade_button_never_enables
                   and self._captures_since_own_confirm >= self.trade_button_enable_after_captures)
        assets = load_assets()
        paste(frame, trade_button_rect(),
              assets.trade_button_enabled if enabled else assets.trade_button_disabled)

    def _own_checkbox_checked(self) -> bool:
        frame = self._frames["items"]
        if frame is None:
            return False
        box = checkbox_rect("own", "items").crop(frame)
        return np.array_equal(box, load_assets().checkbox_checked)

    def _corrupted(self, text: str) -> str:
        """A different number rendered with the same glyphs, to simulate an edit box that misreads."""
        alternatives = sorted(ch for ch in self.silver_glyphs if ch.isdigit())
        if not text or not alternatives:
            return text
        for ch in alternatives:
            if ch != text[-1]:
                return text[:-1] + ch
        return text

    def _gone_image(self) -> Image:
        if self.gone_frame is not None:
            return self.gone_frame
        frame = self._frames["items"]
        if frame is None:
            raise RuntimeError("no items frame to derive the closed-window frame from")
        return closed_frame(frame)

    def _popup_image(self) -> Image:
        if self.popup_frame is not None:
            return self.popup_frame
        frame = self._frames["items"]
        if frame is None:
            raise RuntimeError("no items frame to derive the popup frame from")
        return popup_overlay(frame)

    # ---- internals ------------------------------------------------------------------------------------------
    def _record(self, call: tuple) -> None:
        self.calls.append(call)
        if call[0] in ("move", "type", "backspaces", "press"):
            self.actions.append(call)
            self._idle_captures = 0
        elif call[0] == "capture":
            self._idle_captures += 1

    def _maybe_draw_cursor(self, frame: Image) -> None:
        """Cover the pixels under the cursor, but only inside `cursor_obstructs`."""
        r = self.cursor_obstructs
        if r is None or not (r.x <= self._x < r.x + r.w and r.y <= self._y < r.y + r.h):
            return
        x0 = max(0, min(frame.shape[1] - 1, self._x - 2))
        y0 = max(0, min(frame.shape[0] - 1, self._y - 2))
        frame[y0:y0 + 5, x0:x0 + 5] = 0

    def _maybe_draw_pointer_segment(self, frame: Image) -> None:
        """Draw the game's pointer as an extra segment inside our silver box while it rests there.

        Models the live SILVER_MISMATCH dump: the pointer (a grey vertical bar with a cyan diamond)
        was drawn over the box because the program left it there after clicking to type.  It is a
        separate foreground segment that matches no digit, so ``read_number`` reads ``unreadable``
        until the cursor is moved off the box (the runner parks it on open ground).
        """
        if not self.pointer_segment_in_silver:
            return
        box = silver_rect("own")
        if not (box.x <= self._x < box.x + box.w and box.y <= self._y < box.y + box.h):
            return
        x = box.x + box.w // 2
        y0 = box.y + 4
        frame[y0:y0 + 13, x:x + 2] = (150, 150, 150)          # grey vertical bar
        frame[y0 + 4:y0 + 9, x - 3:x + 5] = (0, 255, 255)     # cyan diamond around it

    def _hit_point(self) -> tuple[int, int]:
        world = self.cursor_world
        if world is not None and world.hit == "tip":
            return world.tip((self._x, self._y))
        return (self._x, self._y)

    def _maybe_paint_sprite(self, frame: Image) -> None:
        world = self.cursor_world
        if world is not None and world.sprite_drawn:
            tip = world.tip((self._x, self._y))
            if self._lag_left > 0:
                tip, self._lag_left = self._lag_tip, self._lag_left - 1
            if world.ibeam_over_text and _in_rect(silver_rect("own"), *tip):
                paint_ibeam(frame, tip)
            else:
                paint_cursor(frame, tip)

    def _set_mouse(self, x: int, y: int) -> None:
        if self.cursor_world is not None:
            world = self.cursor_world
            if world.park_lag_captures and (x, y) == park_point() and (self._x, self._y) != (x, y):
                self._lag_tip, self._lag_left = world.tip((self._x, self._y)), world.park_lag_captures
            world.moved((self._x, self._y), (x, y))
        self._x, self._y = x, y
        hit = self._slot_at(*self._hit_point())      # the game hovers by its tip, like it clicks
        if hit is not None:
            self._hovered = hit
        elif not self.ignore_move_away:
            self._hovered = None

    def _slot_at(self, x: int, y: int) -> int | None:
        for i in range(3):
            r = slot_rect("other", i)
            if r.x <= x < r.x + r.w and r.y <= y < r.y + r.h:
                return i
        return None

    def _paint_own_silver(self, text: str) -> None:
        """Append typed digits to what the box already shows (the real edit box may append)."""
        self._render_own_silver(self._own_silver_text + text)

    def _make_own_silver_unreadable(self) -> None:
        """Overwrite the box interior with a solid block no enrolled glyph can match."""
        frame = self._frames["items"].copy()
        box = silver_rect("own")
        x = box.x + _SILVER_MARGIN_X + _FIRST_GLYPH_X
        y = box.y + _SILVER_MARGIN_Y + _FIRST_GLYPH_Y
        frame[y:y + 10, x:x + 30] = (255, 255, 255)
        self._frames["items"] = frame

    def _render_own_silver(self, text: str) -> None:
        if self._frames["items"] is None:
            raise RuntimeError("no items frame set")
        missing = sorted({ch for ch in text if ch not in self.silver_glyphs})
        if missing:
            raise ValueError(f"no silver glyph for {missing!r}")
        frame = self._frames["items"].copy()  # never mutate a frame handed in by a test
        box = silver_rect("own")
        inner = frame[box.y + _SILVER_MARGIN_Y:box.y + box.h - _SILVER_MARGIN_Y,
                      box.x + _SILVER_MARGIN_X:box.x + box.w - _SILVER_MARGIN_X]
        colours, counts = np.unique(inner.reshape(-1, 3), axis=0, return_counts=True)
        inner[:] = colours[np.argmax(counts)]  # clear whatever was there, as the game's edit box would
        x = box.x + _SILVER_MARGIN_X + _FIRST_GLYPH_X
        for ch in text:
            glyph = self.silver_glyphs[ch]
            gh, gw = glyph.shape[:2]
            paste(frame, Rect(x, box.y + _SILVER_MARGIN_Y + _FIRST_GLYPH_Y, gw, gh), glyph)
            x += gw + _GLYPH_GAP
        self._own_silver_text = text
        self._frames["items"] = frame


def three_item_base(frame) -> Image:
    """Fixture 01 (empty trade window) plus three un-hovered other-side item cells, their quantity
    boxes and the other side's ticked confirm box.

    Each cell is cut from a screenshot in which that slot is NOT hovered (fixture 07 hovers slot 0,
    08 slot 1, 09 slot 2): slot 0 from 08, slot 1 from 09, slot 2 from 08.  Those are the exact pixels
    the `enrolled` fixture enrols as icons and as the "1" quantity glyph.
    """
    base = frame(1).copy()
    f8, f9 = frame(8), frame(9)
    sources = {0: f8, 1: f9, 2: f8}
    for i, src in sources.items():
        paste(base, slot_rect("other", i), slot_rect("other", i).crop(src))
        paste(base, qty_rect("other", i), qty_rect("other", i).crop(src))
    checked = checkbox_rect("other", "items")
    paste(base, checked, checked.crop(f8))
    return base


def tooltip_over(base: Image, frame: Image, slot: int) -> Image:
    """``base`` with the hover tooltip that ``frame`` (fixture 07/08/09 for slot 0/1/2) shows over ``slot``.

    Only the tooltip box is taken from ``frame``: no orange highlight, and none of the cursor the
    screenshot was taken with, so a cursor world can paint its own sprite without a second one.
    """
    rect = find_tooltip(frame, slot)
    assert rect is not None, f"fixture has no tooltip over slot {slot}"
    out = base.copy()
    paste(out, rect, rect.crop(frame))
    return out


def trade_frames(fixture_frame) -> tuple[Image, Image]:
    """The item/summons frames of the standard one-item trade.

    Items: fixture 02 (other slot 0 = 精魄灵石, quantity 1, other side confirmed).  Summons: fixture 06
    with the other side's three rows replaced by the empty-row asset, so the summons view is empty.
    """
    items = fixture_frame(2).copy()
    summons = fixture_frame(6).copy()
    empty = load_assets().empty_summon_row
    for i in range(3):
        paste(summons, summon_row_rect("other", i), empty)
    return items, summons


def closed_frame(frame: Image) -> Image:
    """`frame` with the whole trade dialog painted black: the trade window has closed."""
    out = frame.copy()
    r = dialog_rect()
    out[r.y:r.y + r.h, r.x:r.x + r.w] = 0
    return out


def popup_overlay(frame: Image) -> Image:
    """`frame` with a solid rectangle over the dialog's interior (the title band stays visible).

    This is an unknown screen: the trade window is still "there" (its title band matches) but no view
    can be detected, so the runner must stop without clicking.
    """
    out = frame.copy()
    r = dialog_rect()
    out[r.y + 30:r.y + r.h, r.x:r.x + r.w] = (255, 0, 255)
    return out


class StubLogbook:
    """Minimal stand-in for Task 11's Logbook: records `(outcome, reading)` per trade.

    `frames` keeps the frame passed to each `record` call (the runner's decision-time screenshot) for
    tests that pin it.  With `stop` and `stop_after`, it sets the stop event once that many trades
    have been recorded, so `run_forever` can be driven to completion without threads or real time.
    """

    def __init__(self, stop=None, stop_after: int | None = None) -> None:
        self.records: list[tuple] = []
        self.frames: list = []
        self._stop = stop
        self._stop_after = stop_after

    def record(self, outcome, reading, frame) -> None:
        self.records.append((outcome, reading))
        self.frames.append(frame)
        if self._stop is not None and self._stop_after is not None and len(self.records) >= self._stop_after:
            self._stop.set()


# ---- storage fake -----------------------------------------------------------------------------------------

_STORAGE_SHOTS = Path(__file__).resolve().parent.parent / "docs" / "reference" / "screenshots"


def _storage_shot(name: str) -> Image:
    return load_png(_STORAGE_SHOTS / name)


class ScriptedStorageWorld:
    """A fake game for the storage flow, built from the storage reference screenshots.

    It owns the visible state (which screen is showing, the bag's 20 slots, the warehouse pages) and
    reacts to the same inputs a live game would: Alt+E toggles the bag, a right click on slot 0/1
    opens the flag dialog, the flag's 送我去那里 starts a teleport, a click on the manager opens the
    NPC dialog, 我要进行仓库操作 opens the warehouse, page buttons switch pages, and a right click
    on an item stores it (or shows the "cannot store" popup).

    Paired with ``DirectAimer`` the pointer *is* the click point (no cursor sprite is drawn), so the
    flow tests exercise the runner's state machine and guards without the sprite.
    """

    def __init__(self, tmp_path, *, occupied: int = 18, cannot_store: set[int] | None = None,
                 full_pages: set[int] | None = None, teleport_captures: int | None = 3,
                 swallow_right_clicks: int = 0, pages_present: int = 3,
                 slot_zero_item: bool = False, slot_one_item: bool = False,
                 bag_stays_open_after_teleport: bool = False,
                 hover_highlights_npc: bool = False,
                 swallow_bag_keys: int = 0,
                 bag_toast_captures: int = 0,
                 bag_toast_y: int = 440,
                 trade_window_on_bag_capture: int | None = None) -> None:
        self.tmp_path = Path(tmp_path)
        self.clock = FakeClock()
        self.actions: list[tuple] = []
        self.keys: list[tuple[str, ...]] = []
        self.right_clicked_slots: list[int] = []
        self.left_clicked_rects: list[tuple[int, int]] = []
        self.page_clicks: list[int] = []
        self.used_pages: list[int] = []
        self.popup_closed = 0
        self.warehouse_closed = 0
        self.warehouse_right_clicked_slots: list[int] = []
        self.phase = "trade_spot"
        self.bag_open = False
        self._x, self._y = -1, -1
        self._swallow_right_clicks = swallow_right_clicks
        self._teleport_captures = teleport_captures
        self._teleport_left = 0
        self._dialog_source: int | None = None
        self._pages_present = pages_present
        self._current_page = 1
        self._cannot_store = set(cannot_store or ())
        self._slot_zero_item = slot_zero_item
        self._slot_one_item = slot_one_item
        self._bag_stays_open = bag_stays_open_after_teleport
        self._hover_highlights_npc = hover_highlights_npc
        self._swallow_bag_keys = swallow_bag_keys
        self._bag_toast_left = bag_toast_captures
        self._bag_toast_y = bag_toast_y
        self._trade_window_on_bag_capture = trade_window_on_bag_capture
        self._bag_capture_count = 0
        self._bag = [True] * 20
        for i in range(occupied, 20):
            self._bag[i] = False
        self._assets = load_storage_assets()
        self._bag_full = _storage_shot("storage-01-bag-open.png")
        self._wh_base = _storage_shot("storage-08-warehouse-page2.png")
        self._frames = {
            "trade_spot": _storage_shot("storage-07-trade-spot-returned.png"),
            "flag_dialog": _storage_shot("storage-02-flag-dialog.png"),
            "warehouse_scene": _storage_shot("storage-04-warehouse-npc.png"),
            "npc_dialog": _storage_shot("storage-05-npc-dialog.png"),
            "popup": _storage_shot("storage-06-popup.png"),
        }
        self._page_occupied: dict[int, set[int]] = {
            1: {3, 4, 5, 10, 11, 15, 16}, 2: set(), 3: set()}
        for page in (full_pages or set()):
            self._page_occupied[page] = set(range(20))

    # ---- frames ------------------------------------------------------------------------------------------
    def _item(self, i: int) -> Image:
        return SL.bag_slot_rect(i).crop(self._bag_full).copy()

    def _bag_frame(self) -> Image:
        frame = self._bag_full.copy()
        for i in range(20):
            if not self._bag[i]:
                paste(frame, SL.bag_slot_rect(i), self._assets.empty_bag[i])
        if self._slot_zero_item:
            paste(frame, SL.bag_slot_rect(0), self._item(2))
        if self._slot_one_item:
            paste(frame, SL.bag_slot_rect(1), self._item(3))
        return frame

    def _paint_bag_toast(self, frame: Image) -> Image:
        y0 = self._bag_toast_y
        frame[y0, 362:674] = (255, 255, 255)
        frame[y0 + 1:y0 + 23, 362:674] = (40, 60, 75)
        frame[y0 + 23, 362:674] = (255, 255, 255)
        return frame

    def _page_frame(self, page: int) -> Image:
        frame = self._wh_base.copy()
        occupied = self._page_occupied.get(page, set())
        for i in range(20):
            rect = SL.warehouse_slot_rect(i)
            paste(frame, rect, self._item(i) if i in occupied else self._assets.empty_warehouse[i])
        for i in range(20):
            if not self._bag[i]:
                paste(frame, SL.warehouse_bag_slot_rect(i), self._assets.empty_bag_in_warehouse[i])
        for p in range(1, self._pages_present + 1):
            rect = SL.page_button_rect(p)
            strip = Rect(rect.x + 12, rect.y + 6, 4, 10)
            patch = self._assets.page_selected if p == page else self._assets.page_unselected
            paste(frame, strip, patch)
        return frame

    def _warehouse_with_bag(self) -> Image:
        """The warehouse scene with the still-open bag over it (live 2026-12-06 behaviour)."""
        frame = self._frames["warehouse_scene"].copy()
        bag = self._bag_frame()
        paste(frame, Rect(245, 277, 521, 334), bag[277:611, 245:766])
        return frame

    def _warehouse_scene_frame(self) -> Image:
        frame = self._frames["warehouse_scene"].copy()
        if self._hover_highlights_npc and _in_rect(SL.NPC_SPRITE_RECT, self._x, self._y):
            x, y = SL.NPC_SPRITE_RECT.x, SL.NPC_SPRITE_RECT.y
            body = frame[y + 13:y + 88, x + 18:x + 68]
            frame[y + 13:y + 88, x + 18:x + 68] = np.clip(body.astype(int) + 32, 0, 255).astype(np.uint8)
            frame[y + 90:y + 107, x + 10:x + 76] = (220, 25, 25)
            paint_cursor(frame, (self._x, self._y))
        return frame

    # ---- Game protocol -----------------------------------------------------------------------------------
    def capture(self) -> Image:
        if self.phase == "teleporting":
            if self._teleport_left > 0:
                self._teleport_left -= 1
            if self._teleport_left <= 0:
                self.phase = "warehouse_scene"
                if not self._bag_stays_open:
                    self.bag_open = False
                return (self._warehouse_with_bag() if self.bag_open
                        else self._warehouse_scene_frame())
            return self._frames["trade_spot"].copy()
        if self.phase == "teleporting_back":
            if self._teleport_left > 0:
                self._teleport_left -= 1
            if self._teleport_left <= 0:
                self.phase = "trade_spot"
                if not self._bag_stays_open:
                    self.bag_open = False
                return (self._bag_frame() if self.bag_open
                        else self._frames["trade_spot"].copy())
            return (self._warehouse_with_bag() if self.bag_open
                    else self._warehouse_scene_frame())
        if self.phase == "trade_spot":
            if not self.bag_open:
                return self._frames["trade_spot"].copy()
            return self._next_bag_capture()
        if self.phase == "bag_open":
            return self._next_bag_capture()
        if self.phase == "warehouse":
            return self._page_frame(self._current_page)
        if self.phase == "warehouse_scene":
            return (self._warehouse_with_bag() if self.bag_open
                    else self._warehouse_scene_frame())
        return self._frames[self.phase].copy()

    def window_ok(self) -> bool:
        return True

    def move_to(self, x: int, y: int) -> None:
        self._record(("move", x, y))
        self._x, self._y = x, y

    def move_path_to(self, x: int, y: int) -> None:
        self.move_to(x, y)

    def pointer_client(self) -> tuple[int, int]:
        return (self._x, self._y)

    def press(self) -> None:
        self._record(("press",))
        self.left_clicked_rects.append((self._x, self._y))
        if self.phase == "flag_dialog" and _in_rect(SL.FLAG_OPTION_RECT, self._x, self._y):
            self._start_teleport()
        elif self.phase == "warehouse_scene" and _in_rect(SL.NPC_SPRITE_RECT, self._x, self._y):
            self.phase = "npc_dialog"
        elif self.phase == "npc_dialog" and _in_rect(SL.NPC_OPTION_RECT, self._x, self._y):
            self.phase = "warehouse"
            self.bag_open = False
            self._current_page = 1
        elif self.phase == "warehouse":
            if _in_rect(SL.warehouse_close_rect(), self._x, self._y):
                self.phase = "warehouse_scene"
                self.bag_open = False
                self.warehouse_closed += 1
                return
            page = self._page_at(self._x, self._y)
            if page is not None:
                self.page_clicks.append(page)
                self._current_page = page
        elif self.phase == "popup" and (_in_rect(SL.POPUP_BODY_RECT, self._x, self._y)
                                        or _in_rect(SL.POPUP_CLOSE_RECT, self._x, self._y)):
            self.phase = "warehouse"
            self.popup_closed += 1

    def right_press(self) -> None:
        self._record(("right_press",))
        if self.phase == "bag_open" or (self.phase == "warehouse_scene" and self.bag_open):
            slot = self._slot_at(SL.bag_slot_rect, self._x, self._y)
            if slot is not None:
                self.right_clicked_slots.append(slot)
                if slot < 2 and not (self._slot_zero_item and slot == 0) \
                        and not (self._slot_one_item and slot == 1):
                    self._dialog_source = slot
                    self.phase = "flag_dialog"
        elif self.phase == "warehouse":
            slot = self._slot_at(SL.warehouse_bag_slot_rect, self._x, self._y)
            if slot is None:
                return
            self.right_clicked_slots.append(slot)
            self.warehouse_right_clicked_slots.append(slot)
            # Live 2026-12-06: right-clicking ANY slot inside the warehouse window (including a
            # flag in slots 0/1) deposits it into the warehouse instead of using it.
            if self._swallow_right_clicks > 0:
                self._swallow_right_clicks -= 1
                return
            if not self._bag[slot]:
                return
            if slot in self._cannot_store:
                self.phase = "popup"
                return
            occupied = self._page_occupied.setdefault(self._current_page, set())
            empty = [i for i in range(20) if i not in occupied]
            if not empty:
                return
            occupied.add(empty[0])
            self._bag[slot] = False
            if self._current_page not in self.used_pages:
                self.used_pages.append(self._current_page)

    def tap_keys(self, keys: Sequence[str]) -> None:
        self._record(("tap_keys", tuple(keys)))
        self.keys.append(tuple(keys))
        if tuple(keys) == ("alt", "e"):
            if self._swallow_bag_keys > 0:
                self._swallow_bag_keys -= 1
                return
            if self.phase in ("trade_spot", "bag_open"):
                self.bag_open = not self.bag_open
                self.phase = "bag_open" if self.bag_open else "trade_spot"
            elif self.phase == "warehouse_scene":
                self.bag_open = not self.bag_open

    def type_digits(self, text: str) -> None:
        self._record(("type", text))

    def press_backspaces(self, times: int) -> None:
        self._record(("backspaces", times))

    # ---- internals ---------------------------------------------------------------------------------------
    def _record(self, call: tuple) -> None:
        if call[0] in ("move", "press", "right_press", "tap_keys", "type", "backspaces"):
            self.actions.append(call)

    def _next_bag_capture(self) -> Image:
        self._bag_capture_count += 1
        if (self._trade_window_on_bag_capture is not None
                and self._bag_capture_count >= self._trade_window_on_bag_capture):
            return _storage_shot("01-window-just-opened-empty.png")
        frame = self._bag_frame()
        if self._bag_toast_left > 0:
            self._bag_toast_left -= 1
            self._paint_bag_toast(frame)
        return frame

    def _start_teleport(self) -> None:
        going_back = self._dialog_source == 1
        self.phase = "teleporting_back" if going_back else "teleporting"
        self._teleport_left = 10 ** 9 if self._teleport_captures is None else self._teleport_captures

    @staticmethod
    def _slot_at(rect_fn, x: int, y: int) -> int | None:
        for i in range(20):
            if _in_rect(rect_fn(i), x, y):
                return i
        return None

    def _page_at(self, x: int, y: int) -> int | None:
        for page in range(1, self._pages_present + 1):
            if _in_rect(SL.page_button_rect(page), x, y):
                return page
        return None
