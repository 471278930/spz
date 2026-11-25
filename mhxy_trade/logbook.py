"""Per-trade logbook: one JSON record plus a screenshot and any unreadable crops.

The runner calls :meth:`Logbook.record` once per trade.  A record lives in
``log_dir/YYYYMMDD/HHMMSS-<seq>.json`` next to a same-named ``.png`` screenshot.  ``<seq>`` is a
lowercase letter that increments within the same second, so two records made in one second never
overwrite each other.  Unreadable slot crops are saved as ``<stem>-<key>.png`` so the user can later
name and price them with ``enroll ... --from-png``.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .imaging import save_png

if TYPE_CHECKING:  # avoids importing the runner (and its heavy imports) at runtime
    from .model import Image, ItemSlot, SummonSlot, TradeReading
    from .runner import TradeOutcome


def _seq_label(index: int) -> str:
    """0 -> 'a', 25 -> 'z', 26 -> 'aa' (enough for any realistic same-second burst)."""
    label = ""
    while True:
        label = chr(ord("a") + index % 26) + label
        index = index // 26 - 1
        if index < 0:
            return label


class Logbook:
    """Write one JSON + PNG record per trade attempt."""

    def __init__(self, log_dir: Path, clock: Callable[[], datetime] = datetime.now) -> None:
        self.log_dir = Path(log_dir)
        self.clock = clock

    def record(self, outcome: "TradeOutcome", reading: "TradeReading | None",
               frame: "Image | None") -> Path:
        now = self.clock()
        day_dir = self.log_dir / now.strftime("%Y%m%d")
        day_dir.mkdir(parents=True, exist_ok=True)

        base = now.strftime("%H%M%S")
        seq = 0
        while (day_dir / f"{base}-{_seq_label(seq)}.json").exists():
            seq += 1
        stem = f"{base}-{_seq_label(seq)}"

        screenshot: str | None = None
        if frame is not None:
            screenshot = f"{stem}.png"
            save_png(frame, day_dir / screenshot)

        unknown_files: list[str] = []
        if reading is not None:
            for key, crop in reading.unknown_crops.items():
                name = f"{stem}-{key}.png"
                save_png(crop, day_dir / name)
                unknown_files.append(name)

        data: dict[str, Any] = {
            "time": now.isoformat(),
            "kind": outcome.kind,
            "reasons": list(outcome.reasons),
            "total": outcome.total,
            "items": [_item_dict(slot) for slot in reading.items] if reading is not None else [],
            "summons": ([_summon_dict(slot) for slot in reading.summons]
                        if reading is not None else []),
            "other_silver": reading.other_silver if reading is not None else None,
            "screenshot": screenshot,
            "unknown_crops": unknown_files,
        }

        target = day_dir / f"{stem}.json"
        self._write_json(target, data)
        return target

    @staticmethod
    def _write_json(target: Path, data: dict[str, Any]) -> None:
        """Write via a temp file in the same directory, then atomically replace the target."""
        fd, tmp_name = tempfile.mkstemp(prefix=f"{target.stem}-", suffix=".tmp",
                                        dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def _item_dict(slot: "ItemSlot") -> dict[str, Any]:
    return {
        "state": slot.state,
        "name": slot.name,
        "variant": slot.variant,
        "qty": slot.qty,
        "note": slot.note,
    }


def _summon_dict(slot: "SummonSlot") -> dict[str, Any]:
    return {
        "state": slot.state,
        "name": slot.name,
        "note": slot.note,
    }
