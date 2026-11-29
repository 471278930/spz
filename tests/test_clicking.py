from mhxy_trade.clicking import click_verified, spiral_offsets, within_radius
from tests.fakes import FakeClock


class _ClickGame:
    """A click target whose capture returns the point under the cursor (the last click)."""

    def __init__(self, hits) -> None:
        self.hits = set(hits)
        self.clicks: list[tuple[int, int]] = []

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
