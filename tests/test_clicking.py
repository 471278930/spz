from mhxy_trade.clicking import click_verified, ordered_offsets, spiral_offsets, within_radius
from mhxy_trade.layout import park_point
from tests.fakes import FakeClock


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
    game = _ClickGame({(102, 100)})
    clock = FakeClock()
    assert click_verified(game, 100, 100, verify=lambda p: p in game.hits, settle=0, clock=clock)
    assert game.clicks == [(100, 100), (102, 100)]  # exactly two clicks


def test_all_offsets_miss_returns_false_after_the_bound():
    game = _ClickGame(set())
    clock = FakeClock()
    assert not click_verified(game, 100, 100, verify=lambda p: False, settle=0,
                              clock=clock, radius=5, tries=5)
    assert game.clicks == [(100, 100), (102, 100), (100, 102), (98, 100), (100, 98)]
    assert all(within_radius(p, (100, 100), 5) for p in game.clicks)


def test_a_forbidden_zone_is_never_clicked_and_offsets_stay_within_radius():
    game = _ClickGame({(98, 100)})
    clock = FakeClock()
    forbidden = (102, 100)
    assert click_verified(game, 100, 100, verify=lambda p: p in game.hits, settle=0,
                          clock=clock, radius=5, tries=5,
                          avoid=lambda px, py: within_radius((px, py), forbidden, 1))
    assert forbidden not in game.clicks
    assert game.clicks == [(100, 100), (100, 102), (98, 100)]  # (102, 100) skipped
    assert all(within_radius(p, (100, 100), 5) for p in game.clicks)


def test_spiral_offsets_are_deterministic_and_bounded():
    offsets = spiral_offsets(5)
    assert offsets[:5] == [(0, 0), (2, 0), (0, 2), (-2, 0), (0, -2)]
    assert all(abs(dx) <= 5 and abs(dy) <= 5 for dx, dy in offsets)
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


# ---- confirm tick box: parking, learned bias and drift --------------------------------------------------------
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
    # The box reacts only at (6, -4); the search must try the (0, 0) bias and then the spiral until
    # that ring, and park the pointer before *every* state capture (precheck and verification).
    game = _CheckboxGame((6, -4))
    all_offsets = list(ordered_offsets(12, 2, (0, 0)))
    expected = all_offsets[:all_offsets.index((6, -4)) + 1]
    assert _search(game, tries=len(all_offsets))  # enough budget to reach the far offset
    assert game.clicks == [(CX + dx, CY + dy) for dx, dy in expected]
    park = park_point()
    for index, call in enumerate(game.calls):
        if call[0] == "capture":
            assert index > 0 and game.calls[index - 1] == ("move", *park)


def test_an_already_checked_checkbox_is_never_clicked():
    game = _CheckboxGame((0, 0), checked=True)
    assert _search(game)
    assert game.clicks == []  # the precheck saw "checked" and stopped before any click
    assert game.calls == [("move", *park_point()), ("capture",)]


def test_learned_click_bias_is_tried_first_on_the_next_action():
    game = _CheckboxGame((2, 0))
    assert _search(game)
    assert game.clicks == [(CX, CY), (CX + 2, CY)]  # bias (0, 0) first, then the spiral hits
    assert game.click_bias == (2, 0)
    game.reset()
    assert _search(game)
    assert game.clicks == [(CX + 2, CY)]  # the learned offset is the very first click now


def test_click_offset_drift_between_two_actions_is_absorbed_by_the_search():
    game = _CheckboxGame((2, 0))
    assert _search(game)
    assert game.click_bias == (2, 0)
    game.reset(hot=(0, 2))  # the working offset drifted between the two actions
    assert _search(game)
    # Learned bias (2, 0) misses, then the spiral's (0, 0) misses and (0, 2) lands.
    assert game.clicks == [(CX + 2, CY), (CX, CY), (CX, CY + 2)]
    assert game.click_bias == (0, 2)


def test_the_search_is_bounded_and_never_leaves_the_radius():
    game = _CheckboxGame((12, 12))  # reachable in the spiral, but far beyond the click bound
    assert not _search(game, tries=10)
    assert len(game.clicks) == 10
    assert all(max(abs(x - CX), abs(y - CY)) <= 12 for x, y in game.clicks)
    assert all((x - CX) % 2 == 0 and (y - CY) % 2 == 0 for x, y in game.clicks)

