from pathlib import Path

import pytest

from mhxy_trade.imaging import load_png
from mhxy_trade.layout import SCREENSHOT_CLIENT_ORIGIN as FIXTURE_CLIENT_ORIGIN  # single source of truth

FIXTURES = Path(__file__).resolve().parent.parent / "docs" / "reference" / "screenshots"


def _raw(n: int):
    matches = sorted(FIXTURES.glob(f"{n:02d}-*.png"))
    assert matches, f"no fixture screenshot for {n:02d}"
    return load_png(matches[0])


@pytest.fixture
def fixture_raw():
    return _raw


@pytest.fixture
def fixture_frame():
    def get(n: int):
        x, y = FIXTURE_CLIENT_ORIGIN
        return _raw(n)[y:y + 768, x:x + 1024].copy()
    return get
