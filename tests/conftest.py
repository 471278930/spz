from pathlib import Path

import pytest

from mhxy_trade.imaging import load_png
from mhxy_trade.layout import CLIENT_SIZE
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
        w, h = CLIENT_SIZE
        return _raw(n)[y:y + h, x:x + w].copy()
    return get


@pytest.fixture(autouse=True)
def _scratch_working_directory(tmp_path_factory, monkeypatch):
    """Run every test in an empty directory: a config left at its relative defaults (``logs``, ``data``)
    must never write into -- or read from -- the operator's real folders."""
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))


@pytest.fixture(autouse=True)
def _time_server_by_default():
    """No test may inherit another test's game client; every test starts and ends on the time server."""
    from mhxy_trade.layout import reset_trade_origin
    from mhxy_trade.server import set_server

    set_server("time")
    reset_trade_origin()
    yield
    set_server("time")
    reset_trade_origin()
