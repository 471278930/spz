"""Which game client the layout, assets and data directories belong to.

The time server (时间服) and the Changwan server (畅玩服) draw the trade, bag and warehouse windows
differently.  Everything that depends on the client asks :func:`resolve_server` instead of holding a
module-level copy, and tests wrap a Changwan case in ``with use_server("changwan"):`` so the change is
always restored.  The two clients own separate data directories (templates and goods catalogues).
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

Server = Literal["time", "changwan"]
SERVERS: tuple[Server, ...] = ("time", "changwan")
SERVER_LABELS: dict[str, str] = {"time": "时间服", "changwan": "畅玩服"}

_DATA_DIR_NAMES = {"time": "data", "changwan": "data_changwan"}

_lock = threading.RLock()
_current: Server = "time"


def _check(server: object) -> Server:
    if server not in SERVERS:
        raise ValueError(f"服务器必须是 {' / '.join(SERVERS)} 之一（当前 {server!r}）")
    return server  # type: ignore[return-value]


def get_server() -> Server:
    """The client the current thread's callers are working with (default ``time``)."""
    with _lock:
        return _current


def set_server(server: Server) -> None:
    global _current
    valid = _check(server)
    with _lock:
        _current = valid


@contextmanager
def use_server(server: Server) -> Iterator[Server]:
    """Temporarily switch the client; the previous value is restored even on an exception."""
    global _current
    valid = _check(server)
    with _lock:
        previous = _current
        _current = valid
    try:
        yield valid
    finally:
        with _lock:
            _current = previous


def resolve_server(server: Server | None = None) -> Server:
    """``server`` when given, otherwise the current client."""
    return get_server() if server is None else _check(server)


def data_dir_for(base_dir: Path | str, server: Server | None = None) -> Path:
    """The data directory of one client: ``data`` for the time server, ``data_changwan`` for Changwan."""
    return Path(base_dir) / _DATA_DIR_NAMES[resolve_server(server)]
