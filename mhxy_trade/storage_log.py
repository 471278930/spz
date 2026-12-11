"""One JSON line per storage step, written under ``<log_dir>/<YYYYMMDD>/storage.jsonl``."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Callable

from .model import Clock  # noqa: F401 - re-exported for callers that type the runner's clock


class StorageLog:
    def __init__(self, log_dir: Path, now: Callable[[], datetime] = datetime.now) -> None:
        self.log_dir = Path(log_dir)
        self._now = now

    def record(self, step: str, result: str, **fields) -> None:
        moment = self._now()
        row = {"time": moment.strftime("%H:%M:%S"), "step": step, "result": result, **fields}
        try:
            day_dir = self.log_dir / moment.strftime("%Y%m%d")
            day_dir.mkdir(parents=True, exist_ok=True)
            with open(day_dir / "storage.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass  # diagnostics must never break the storage flow
