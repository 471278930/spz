"""The process-wide game-client context: time server vs Changwan server."""
from __future__ import annotations

from pathlib import Path

import pytest


def test_default_is_the_time_server():
    from mhxy_trade.server import SERVER_LABELS, SERVERS, get_server

    assert get_server() == "time"
    assert SERVERS == ("time", "changwan")
    assert SERVER_LABELS == {"time": "时间服", "changwan": "畅玩服"}


def test_set_and_get_round_trip():
    from mhxy_trade.server import get_server, set_server

    set_server("changwan")
    assert get_server() == "changwan"
    set_server("time")
    assert get_server() == "time"


@pytest.mark.parametrize("bad", ["", "free", "TIME", None, 1])
def test_invalid_server_is_rejected(bad):
    from mhxy_trade.server import set_server

    with pytest.raises(ValueError):
        set_server(bad)


def test_use_server_restores_the_previous_value():
    from mhxy_trade.server import get_server, set_server, use_server

    set_server("time")
    with use_server("changwan"):
        assert get_server() == "changwan"
        with use_server("time"):
            assert get_server() == "time"
        assert get_server() == "changwan"
    assert get_server() == "time"


def test_use_server_restores_after_an_exception():
    from mhxy_trade.server import get_server, set_server, use_server

    set_server("time")
    with pytest.raises(RuntimeError):
        with use_server("changwan"):
            raise RuntimeError("boom")
    assert get_server() == "time"


def test_resolve_server_uses_the_current_value_when_none():
    from mhxy_trade.server import resolve_server, set_server

    set_server("time")
    assert resolve_server() == "time"
    assert resolve_server(None) == "time"
    assert resolve_server("changwan") == "changwan"
    set_server("changwan")
    assert resolve_server() == "changwan"
    assert resolve_server("time") == "time"


def test_invalid_resolve_is_rejected():
    from mhxy_trade.server import resolve_server

    with pytest.raises(ValueError):
        resolve_server("free")


def test_data_dir_for_maps_the_two_clients_to_separate_directories():
    from mhxy_trade.server import data_dir_for, set_server

    base = Path("C:/game")
    assert data_dir_for(base, "time") == base / "data"
    assert data_dir_for(base, "changwan") == base / "data_changwan"
    set_server("changwan")
    assert data_dir_for(base) == base / "data_changwan"
    set_server("time")
    assert data_dir_for(base) == base / "data"
    assert data_dir_for(str(base), "changwan") == base / "data_changwan"
