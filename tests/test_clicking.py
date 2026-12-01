"""``click_verified``: aim, press, then prove with a fresh capture that the control reacted."""
from mhxy_trade.clicking import (CLICK_SPACING_S, PARK_WAIT_S, TRAVEL_S, VERIFY_POLLS, click_verified)
from tests.fakes import FakeClock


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


def run_aimed(run: _AimRun, *, tries: int = 4, clock=None, precheck=None, record=None, **kwargs) -> bool:
    return click_verified(100, 100, verify=run.verify, settle=0,
                          clock=clock or FakeClock(), tries=tries, aim=run.aim, park=run.park,
                          move=run.move, capture=run.capture, precheck=precheck, record_aim=record,
                          **kwargs)


def test_an_attempt_runs_park_travel_aim_park_capture():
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


def test_every_attempt_moves_onto_the_control_before_it_aims():
    run = _AimRun(["NOT_CONVERGED", "NOT_CONVERGED", "pressed"])
    assert run_aimed(run)
    assert [e for e in run.events if isinstance(e, tuple)] == [("move", 100, 100)] * 3


def test_every_attempt_dwells_at_the_park_point_before_it_moves():
    clock = FakeClock()
    run = _AimRun(["pressed"], clock=clock)
    assert run_aimed(run, clock=clock)
    assert run.aim_times[0] >= TRAVEL_S


def test_a_guard_that_refuses_the_park_move_or_capture_gives_up_at_once():
    class Refusing(_AimRun):
        def park(self):
            super().park()
            return False

    refused = Refusing(["pressed"])
    assert not run_aimed(refused)
    assert refused.events == ["park"]                    # no move, no aim, no press

    class NoFrame(_AimRun):
        def capture(self):
            super().capture()
            return None

    blind = NoFrame(["pressed"])
    assert not run_aimed(blind)
    assert blind.events.count("aim") == 1 and blind.events.count("capture") == 1


def test_aimed_presses_keep_the_minimum_spacing():
    clock = FakeClock()
    run = _AimRun(["pressed", "pressed"], verdicts=[False] * VERIFY_POLLS + [True], clock=clock)
    assert run_aimed(run, clock=clock)
    assert run.aim_times[1] - run.aim_times[0] >= CLICK_SPACING_S
