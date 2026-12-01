from mhxy_trade.clicking import (CHECKBOX_CLICK_ATTEMPTS, CLICK_SPIRAL_STEP, CLICK_SPACING_S,
                                 FINE_SPIRAL_STEP, METHOD_SENDINPUT, METHOD_SETCURSOR,
                                 PARK_WAIT_S, RETRY_SETTLE_S, SEARCH_RADIUS, TRADE_CLICK_ATTEMPTS,
                                 TRAVEL_S, VERIFY_POLLS, VIEW_CLICK_ATTEMPTS, click_verified,
                                 describe_attempts, ordered_offsets, spiral_offsets, within_radius)
from mhxy_trade.layout import park_point
from tests.fakes import FakeClock

PARK = park_point()


class _ClickGame:
    """A click target whose capture returns the point under the cursor (the last click)."""

    def __init__(self, hits) -> None:
        self.hits = set(hits)
        self.clicks: list[tuple[int, int]] = []
        self.moves: list[tuple[int, int]] = []

    def move_to(self, x: int, y: int) -> None:
        self.moves.append((x, y))

    def click(self, x: int, y: int) -> None:
        self.clicks.append((x, y))

    def capture(self):
        return self.clicks[-1]


def test_first_click_misses_then_the_first_offset_hits():
    game = _ClickGame({(104, 100)})
    clock = FakeClock()
    assert click_verified(game, 100, 100, verify=lambda p: p in game.hits, settle=0, clock=clock)
    assert game.clicks == [(100, 100), (104, 100)]  # exactly two clicks
    # Every click is preceded by a real pointer travel: park, then the target.
    assert game.moves[:2] == [PARK, (100, 100)]
    assert game.moves[2] == PARK  # ...and parked again before the verification capture


def test_all_offsets_miss_returns_false_after_the_bound():
    game = _ClickGame(set())
    clock = FakeClock()
    assert not click_verified(game, 100, 100, verify=lambda p: False, settle=0,
                              clock=clock, radius=5, tries=5)
    assert game.clicks == [(100, 100), (104, 100), (100, 104), (96, 100), (100, 96)]
    assert all(within_radius(p, (100, 100), 5) for p in game.clicks)


def test_a_forbidden_zone_is_never_clicked_and_offsets_stay_within_radius():
    game = _ClickGame({(96, 100)})
    clock = FakeClock()
    forbidden = (104, 100)
    assert click_verified(game, 100, 100, verify=lambda p: p in game.hits, settle=0,
                          clock=clock, radius=5, tries=5,
                          avoid=lambda px, py: within_radius((px, py), forbidden, 1))
    assert forbidden not in game.clicks
    assert game.clicks == [(100, 100), (100, 104), (96, 100)]  # (104, 100) skipped
    assert all(within_radius(p, (100, 100), 5) for p in game.clicks)


def test_spiral_offsets_are_deterministic_and_bounded():
    offsets = spiral_offsets(12)
    assert offsets[:5] == [(0, 0), (4, 0), (0, 4), (-4, 0), (0, -4)]
    assert CLICK_SPIRAL_STEP == 4
    assert all(abs(dx) <= 12 and abs(dy) <= 12 for dx, dy in offsets)
    assert len(set(offsets)) == len(offsets)


def test_a_refused_guard_stops_without_further_clicks():
    game = _ClickGame(set())
    clock = FakeClock()
    refused = {"n": 0}

    def click(px: int, py: int) -> bool:
        refused["n"] += 1
        return False  # the caller's guard refused the very first click

    assert not click_verified(game, 100, 100, verify=lambda p: True, settle=0, clock=clock,
                              tries=5, click=click)
    assert refused["n"] == 1 and game.clicks == []


# ---- alternate input methods ------------------------------------------------------------------------------------
class _SendInputRejected:
    """Rejects every SendInput click but accepts the alternate channel at one offset."""

    def __init__(self, alt_hits: tuple[int, int]) -> None:
        self.alt_hits = alt_hits
        self.calls: list[tuple] = []
        self.checked = False
        self.click_bias = (0, 0)

    def move_to(self, x: int, y: int) -> None:
        self.calls.append(("move", x, y))

    def click(self, x: int, y: int) -> None:
        self.calls.append(("click", x, y))  # SendInput is never accepted by this fake

    def click_alt(self, x: int, y: int) -> None:
        self.calls.append(("click_alt", x, y))
        if (x - 100, y - 100) == self.alt_hits:
            self.checked = True

    def capture(self) -> bool:
        self.calls.append(("capture",))
        return self.checked


def test_input_methods_alternate_and_click_alt_rescues_a_rejected_sendinput():
    # Attempt 0 (SendInput at the centre) is rejected; attempt 1 uses SetCursorPos at the first
    # spiral offset and hits.  The recorded actions must show the alternation, and the recorded
    # attempt diagnostics must name each method.
    game = _SendInputRejected((4, 0))
    recorded: list[tuple[tuple[int, int], bool, str]] = []
    assert click_verified(game, 100, 100, verify=lambda checked: checked, settle=0, clock=FakeClock(),
                          radius=12, tries=4,
                          record=lambda offset, hit, method: recorded.append((offset, hit, method)))
    assert game.checked
    assert [call for call in game.calls if call[0] in ("click", "click_alt")] == [
        ("click", 100, 100), ("click_alt", 104, 100)]
    assert recorded == [((0, 0), False, METHOD_SENDINPUT), ((4, 0), True, METHOD_SETCURSOR)]


# ---- fresh pointer travel per attempt ---------------------------------------------------------------------------
class _SwallowFirstClicks:
    """Swallows the first ``swallow`` clicks, then accepts the next one (state flips to checked)."""

    def __init__(self, swallow: int = 2) -> None:
        self.calls: list[tuple] = []
        self.swallowed = swallow
        self.checked = False

    def move_to(self, x: int, y: int) -> None:
        self.calls.append(("move", x, y))

    def click(self, x: int, y: int) -> None:
        self.calls.append(("click", x, y))
        if self.swallowed > 0:
            self.swallowed -= 1
            return
        self.checked = True

    def capture(self) -> bool:
        self.calls.append(("capture",))
        return self.checked

    @property
    def clicks(self) -> list[tuple[int, int]]:
        return [call[1:] for call in self.calls if call[0] == "click"]


def test_swallowed_clicks_are_retried_after_a_park_travel_sequence():
    # The game swallows the first two clicks; only the third, after a fresh park -> target travel,
    # registers.  Every attempt must be: move(park) -> move(target) -> click -> move(park) -> capture.
    game = _SwallowFirstClicks(swallow=2)
    clock = FakeClock()
    assert click_verified(game, 100, 100, verify=lambda checked: checked, settle=0, clock=clock)
    assert len(game.clicks) == 3
    offsets = [(0, 0), (4, 0), (0, 4)]
    expected: list[tuple] = []
    for dx, dy in offsets:
        expected += [("move", *PARK), ("move", 100 + dx, 100 + dy),
                     ("click", 100 + dx, 100 + dy), ("move", *PARK), ("capture",)]
    assert game.calls == expected


class _NeedsTravel:
    """Accepts a click only when the immediately preceding move came from the park point."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.checked = False
        self._parked = False
        self._came_from_park = False

    def move_to(self, x: int, y: int) -> None:
        self.calls.append(("move", x, y))
        if (x, y) == PARK:
            self._parked = True
        else:
            self._came_from_park = self._parked
            self._parked = False

    def click(self, x: int, y: int) -> None:
        self.calls.append(("click", x, y))
        if self._came_from_park:
            self.checked = True

    def capture(self) -> bool:
        self.calls.append(("capture",))
        return self.checked

    @property
    def clicks(self) -> list[tuple[int, int]]:
        return [call[1:] for call in self.calls if call[0] == "click"]


def test_a_click_that_requires_travel_succeeds_on_the_first_attempt():
    game = _NeedsTravel()
    clock = FakeClock()
    assert click_verified(game, 100, 100, verify=lambda checked: checked, settle=0, clock=clock)
    assert game.clicks == [(100, 100)]  # one click, because the travel made it land
    assert game.calls[:3] == [("move", *PARK), ("move", 100, 100), ("click", 100, 100)]


class _PathAwareGame:
    """A game that exposes move_path_to: parking stays direct, the park->target travel is a path."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def move_to(self, x: int, y: int) -> None:
        self.calls.append(("move", x, y))

    def move_path_to(self, x: int, y: int) -> None:
        self.calls.append(("path", x, y))

    def click(self, x: int, y: int) -> None:
        self.calls.append(("click", x, y))

    def capture(self) -> bool:
        return True


def test_the_fresh_travel_uses_the_interpolated_path_when_available():
    # Park may stay a direct move_to, but the park -> target move must end with the paced path, not
    # a teleport (LiveGame.move_path_to); a fake without it keeps using move_to as before.
    game = _PathAwareGame()
    assert click_verified(game, 100, 100, verify=lambda frame: True, settle=0, clock=FakeClock())
    assert game.calls[:3] == [("move", *PARK), ("path", 100, 100), ("click", 100, 100)]
    assert ("move", 100, 100) not in game.calls  # the target travel never teleports


def test_click_downs_are_spaced_on_the_injected_clock():
    times: list[float] = []
    clock = FakeClock()

    class _Recorder(_SwallowFirstClicks):
        def click(self, x: int, y: int) -> None:
            times.append(clock.now())
            super().click(x, y)

    game = _Recorder(swallow=2)
    assert click_verified(game, 100, 100, verify=lambda checked: checked, settle=0.01, clock=clock)
    assert len(times) == 3
    assert all(b - a >= CLICK_SPACING_S - 1e-9 for a, b in zip(times, times[1:]))
    assert CLICK_SPACING_S == 0.15 and TRAVEL_S == 0.15


def test_shared_retry_budgets_and_diagnosis_format():
    # The live game drops individual synthetic clicks, so the tab and confirm searches share these
    # exact budgets; the diagnosis names the attempt count and every method+offset pair, in Chinese.
    assert (VIEW_CLICK_ATTEMPTS, CHECKBOX_CLICK_ATTEMPTS, TRADE_CLICK_ATTEMPTS) == (12, 30, 6)
    assert (SEARCH_RADIUS, FINE_SPIRAL_STEP, RETRY_SETTLE_S) == (12, 2, 0.12)
    detail = describe_attempts([((0, 0), False, METHOD_SENDINPUT),
                                ((2, 0), False, METHOD_SETCURSOR),
                                ((4, 0), True, METHOD_SENDINPUT)])
    assert detail == ("尝试 3 次，偏移：(+0,+0)SendInput未命中、(+2,+0)SetCursorPos未命中、"
                      "(+4,+0)SendInput命中")
    assert describe_attempts([]) == "尝试 0 次，偏移：无"


# ---- confirm tick box: parking, learned bias and drift ----------------------------------------------------------
CX, CY = 100, 100


class _CheckboxGame:
    """A tick box that toggles only when clicked at ``(CX, CY) + hot``.

    ``capture`` returns the box's state after the most recent click, so a test can tell a hit (the
    state flips to "checked") from a miss.  Every call is recorded in ``calls`` so the action order
    (park before capture, bias before spiral) can be asserted.
    """

    def __init__(self, hot: tuple[int, int], checked: bool = False) -> None:
        self.hot = hot
        self.checked = checked
        self.calls: list[tuple] = []
        self.click_bias = (0, 0)

    def move_to(self, x: int, y: int) -> None:
        self.calls.append(("move", x, y))

    def click(self, x: int, y: int) -> None:
        self.calls.append(("click", x, y))
        if (x - CX, y - CY) == self.hot:
            self.checked = not self.checked

    def capture(self) -> str:
        self.calls.append(("capture",))
        return "checked" if self.checked else "unchecked"

    @property
    def clicks(self) -> list[tuple[int, int]]:
        return [call[1:] for call in self.calls if call[0] == "click"]

    def reset(self, hot: tuple[int, int] | None = None) -> None:
        """Begin a new action: the box is unticked again and the recorded calls are cleared."""
        self.checked = False
        if hot is not None:
            self.hot = hot
        self.calls.clear()


def _is_checked(frame: str) -> bool:
    return frame == "checked"


def _checkbox_precheck(frame: str) -> str:
    if frame == "checked":
        return "done"
    if frame == "unchecked":
        return "proceed"
    return "blocked"


def _search(game: _CheckboxGame, tries: int = 10) -> bool:
    return click_verified(game, CX, CY, verify=_is_checked, settle=0, clock=FakeClock(),
                          radius=12, tries=tries, precheck=_checkbox_precheck)


def test_checkbox_hot_offset_is_found_after_bias_and_spiral_and_is_parked_before_capture():
    # The box reacts only at (8, -8); the search must try the (0, 0) bias and then the spiral until
    # that ring, and park the pointer before *every* state capture (precheck and verification).
    game = _CheckboxGame((8, -8))
    all_offsets = list(ordered_offsets(12, CLICK_SPIRAL_STEP, (0, 0)))
    expected = all_offsets[:all_offsets.index((8, -8)) + 1]
    assert _search(game, tries=len(all_offsets))  # enough budget to reach the far offset
    assert game.clicks == [(CX + dx, CY + dy) for dx, dy in expected]
    for index, call in enumerate(game.calls):
        if call[0] == "capture":
            assert index > 0 and game.calls[index - 1] == ("move", *PARK)


def test_an_already_checked_checkbox_is_never_clicked():
    game = _CheckboxGame((0, 0), checked=True)
    assert _search(game)
    assert game.clicks == []  # the precheck saw "checked" and stopped before any click
    assert game.calls == [("move", *PARK), ("capture",)]


def test_learned_click_bias_is_tried_first_on_the_next_action():
    game = _CheckboxGame((4, 0))
    assert _search(game)
    assert game.clicks == [(CX, CY), (CX + 4, CY)]  # bias (0, 0) first, then the spiral hits
    assert game.click_bias == (4, 0)
    game.reset()
    assert _search(game)
    assert game.clicks == [(CX + 4, CY)]  # the learned offset is the very first click now


def test_click_offset_drift_between_two_actions_is_absorbed_by_the_search():
    game = _CheckboxGame((4, 0))
    assert _search(game)
    assert game.click_bias == (4, 0)
    game.reset(hot=(0, 4))  # the working offset drifted between the two actions
    assert _search(game)
    # Learned bias (4, 0) misses, then the spiral's (0, 0) misses and (0, 4) lands.
    assert game.clicks == [(CX + 4, CY), (CX, CY), (CX, CY + 4)]
    assert game.click_bias == (0, 4)


def test_the_search_is_bounded_and_never_leaves_the_radius():
    game = _CheckboxGame((12, 12))  # reachable in the spiral, but far beyond the click bound
    assert not _search(game, tries=8)
    assert len(game.clicks) == 8
    assert all(max(abs(x - CX), abs(y - CY)) <= 12 for x, y in game.clicks)
    assert all((x - CX) % CLICK_SPIRAL_STEP == 0 and (y - CY) % CLICK_SPIRAL_STEP == 0
               for x, y in game.clicks)


# ---- per-call initial offset (down-right compensation for the own confirm box) ----------------------
def test_initial_offset_is_clicked_first_and_the_shifted_point_needs_only_one_click():
    # Live evidence: attempts on the own confirm box land 1 px up-left, so the caller compensates
    # (1, 1) down-right.  The first click must be exactly target + initial_offset, and that shifted
    # point is learnt like any other successful offset.
    game = _CheckboxGame((1, 1))
    assert click_verified(game, CX, CY, verify=_is_checked, settle=0, clock=FakeClock(),
                          radius=12, tries=10, precheck=_checkbox_precheck,
                          step=FINE_SPIRAL_STEP, initial_offset=(1, 1))
    assert game.clicks == [(CX + 1, CY + 1)]  # exactly one click, at the shifted point
    assert game.click_bias == (1, 1)


def test_initial_offset_precedes_the_learned_bias_and_the_spiral():
    # The compensation is tried first, then the bias learnt by an earlier action, and only then the
    # spiral (whose duplicate points are skipped).
    game = _CheckboxGame((0, 0))
    game.click_bias = (0, 4)
    assert click_verified(game, CX, CY, verify=_is_checked, settle=0, clock=FakeClock(),
                          radius=12, tries=8, precheck=_checkbox_precheck,
                          initial_offset=(1, 1))
    assert game.clicks == [(CX + 1, CY + 1), (CX, CY + 4), (CX, CY)]
    assert game.click_bias == (0, 0)


def test_without_an_initial_offset_the_first_click_is_the_spiral_origin_as_before():
    # The view tabs and 交易 button pass no initial offset: their first click stays at the target
    # (or the learnt bias), exactly as before this change.
    game = _CheckboxGame((0, 0))
    assert click_verified(game, CX, CY, verify=_is_checked, settle=0, clock=FakeClock(),
                          radius=12, tries=10, precheck=_checkbox_precheck)
    assert game.clicks == [(CX, CY)]


def test_initial_offset_attempts_are_still_listed_in_the_failure_detail():
    game = _CheckboxGame((12, 12))
    recorded: list[tuple[tuple[int, int], bool, str]] = []
    assert not click_verified(game, CX, CY, verify=_is_checked, settle=0, clock=FakeClock(),
                              radius=12, tries=2, precheck=_checkbox_precheck,
                              step=FINE_SPIRAL_STEP, initial_offset=(1, 1),
                              record=lambda offset, hit, method: recorded.append(
                                  (offset, hit, method)))
    assert recorded == [((1, 1), False, METHOD_SENDINPUT), ((0, 0), False, METHOD_SETCURSOR)]
    detail = describe_attempts(recorded)
    assert "尝试 2 次" in detail and "(+1,+1)SendInput未命中" in detail


# ---- aimed mode: steer the game's cursor tip, never click at the OS pointer ----------------------------------------
class _AimRun:
    """Scripted ``aim`` / ``park`` / ``move`` / ``capture`` callbacks that log every call."""

    def __init__(self, outcomes, verdicts=(True,), clock=None) -> None:
        self.events: list = []
        self.outcomes = list(outcomes)
        self.verdicts = list(verdicts)
        self.clock = clock
        self.aim_times: list[float] = []

    def park(self) -> bool:
        self.events.append("park")
        return True

    def move(self, x: int, y: int) -> bool:
        self.events.append(("move", x, y))
        return True

    def aim(self) -> str:
        self.events.append("aim")
        if self.clock is not None:
            self.aim_times.append(self.clock.now())
        return self.outcomes.pop(0)

    def capture(self) -> str:
        self.events.append("capture")
        return "frame"

    def verify(self, frame) -> bool:
        return self.verdicts.pop(0)


class _NoClickGame:
    click_bias = (4, 4)

    def move_to(self, x: int, y: int) -> None:  # pragma: no cover - the aimed mode never uses it
        raise AssertionError("the aimed mode moves through its own callbacks")

    def click(self, x: int, y: int) -> None:
        raise AssertionError("the aimed mode must never click at the OS pointer")

    def click_alt(self, x: int, y: int) -> None:
        raise AssertionError("the aimed mode must never use the alternate channel")

    def capture(self):  # pragma: no cover
        raise AssertionError("the aimed mode captures through its own callback")


def run_aimed(run: _AimRun, *, tries: int = 4, clock=None, precheck=None, record=None, **kwargs) -> bool:
    return click_verified(_NoClickGame(), 100, 100, verify=run.verify, settle=0,
                          clock=clock or FakeClock(), tries=tries, aim=run.aim, park=run.park,
                          move=run.move, capture=run.capture, precheck=precheck, record_aim=record,
                          **kwargs)


def test_aim_mode_runs_park_travel_aim_park_capture_and_never_calls_click():
    run = _AimRun(["pressed"])
    recorded = []
    assert run_aimed(run, record=lambda outcome, hit: recorded.append((outcome, hit)))
    assert run.events == ["park", ("move", 100, 100), "aim", "park", "capture"]
    assert recorded == [("pressed", True)]


def test_an_aim_failure_counts_as_an_attempt_and_is_retried():
    run = _AimRun(["NOT_CONVERGED", "pressed"])
    recorded = []
    assert run_aimed(run, record=lambda outcome, hit: recorded.append((outcome, hit)))
    assert recorded == [("NOT_CONVERGED", None), ("pressed", True)]
    assert run.events.count("aim") == 2 and run.events.count("capture") == 1


def test_the_aim_budget_is_tries_including_failures():
    run = _AimRun(["NOT_CONVERGED"] * 4)
    assert not run_aimed(run, tries=4)
    assert run.events.count("aim") == 4 and run.events.count("capture") == 0


def test_a_missed_press_is_retried_with_a_fresh_aim():
    # A press only counts as a miss once the verification has failed on every poll.
    run = _AimRun(["pressed", "pressed"], verdicts=[False] * VERIFY_POLLS + [True])
    recorded = []
    assert run_aimed(run, record=lambda outcome, hit: recorded.append((outcome, hit)))
    assert recorded == [("pressed", False), ("pressed", True)]
    assert run.events.count("aim") == 2 and run.events.count("capture") == VERIFY_POLLS + 1


def test_the_verification_polls_before_calling_a_press_a_miss():
    # Live: the box was ticked by the aimed press, but the frame taken right after parking still showed
    # the old state (the game's drawn cursor needs a moment to leave the box).  One late frame must not
    # turn a good press into a "miss".
    run = _AimRun(["pressed"], verdicts=[False, False, True])
    recorded = []
    assert run_aimed(run, record=lambda outcome, hit: recorded.append((outcome, hit)))
    assert recorded == [("pressed", True)]
    assert run.events.count("aim") == 1 and run.events.count("capture") == 3


def test_the_verification_waits_for_the_pointer_to_leave_before_the_first_capture():
    clock = FakeClock()
    parked_at = []

    class Run(_AimRun):
        def park(self):
            parked_at.append(clock.now())
            return super().park()

        def capture(self):
            self.events.append(("capture_at", clock.now() - parked_at[-1]))
            return "frame"

    run = Run(["pressed"])
    assert run_aimed(run, clock=clock)
    first = [e for e in run.events if isinstance(e, tuple) and e[0] == "capture_at"][0]
    assert first[1] >= PARK_WAIT_S


def test_a_refused_aim_gives_up_at_once():
    run = _AimRun(["REFUSED", "pressed"])
    assert not run_aimed(run)
    assert run.events == ["park", ("move", 100, 100), "aim"]


def test_an_already_checked_box_is_never_aimed_at():
    done = _AimRun(["pressed"])
    assert run_aimed(done, precheck=lambda frame: "done")
    assert done.events == ["park", "capture"]            # read the box, never aimed or pressed
    blocked = _AimRun(["pressed"])
    assert not run_aimed(blocked, precheck=lambda frame: "blocked")
    assert "aim" not in blocked.events


def test_aim_mode_ignores_bias_initial_offset_and_the_spiral():
    run = _AimRun(["NOT_CONVERGED", "NOT_CONVERGED", "pressed"])
    assert run_aimed(run, initial_offset=(1, 1), step=2)     # the game also remembers click_bias (4, 4)
    assert [e for e in run.events if isinstance(e, tuple)] == [("move", 100, 100)] * 3


def test_aimed_presses_keep_the_minimum_spacing():
    clock = FakeClock()
    run = _AimRun(["pressed", "pressed"], verdicts=[False] * VERIFY_POLLS + [True], clock=clock)
    assert run_aimed(run, clock=clock)
    assert run.aim_times[1] - run.aim_times[0] >= CLICK_SPACING_S
