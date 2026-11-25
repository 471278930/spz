"""Tests for the per-trade logbook (Task 11)."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime

from mhxy_trade.logbook import Logbook
from mhxy_trade.model import ItemSlot, SummonSlot, TradeReading
from mhxy_trade.runner import TradeOutcome
from tests.helpers import crop_slot

FIXED_TIME = datetime(2026, 11, 25, 20, 30, 1)


def fixed_clock() -> datetime:
    return FIXED_TIME


READING = TradeReading(
    items=(
        ItemSlot(0, "known", "精魄灵石", None, 1),
        ItemSlot(1, "empty"),
        ItemSlot(2, "unknown", note="unreadable"),
    ),
    summons=(
        SummonSlot(0, "known", "超级神狗"),
        SummonSlot(1, "empty"),
        SummonSlot(2, "empty"),
    ),
    other_silver=12345,
)

OUT = TradeOutcome("rejected", ("UNKNOWN_ITEM",), None)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_record_writes_json_and_png(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=fixed_clock)
    p = lb.record(TradeOutcome("rejected", ("UNKNOWN_ITEM",), None), READING, fixture_frame(2))
    data = read_json(p)

    assert p.parent.name == "20261125"
    assert p.name.startswith("203001-") and p.suffix == ".json"
    assert data["time"] == "2026-11-25T20:30:01"
    assert data["kind"] == "rejected"
    assert data["reasons"] == ["UNKNOWN_ITEM"]
    assert data["total"] is None
    assert data["other_silver"] == 12345
    assert data["screenshot"] == p.stem + ".png"
    assert (p.parent / data["screenshot"]).exists()


def test_items_and_summons_fields(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=fixed_clock)
    data = read_json(lb.record(OUT, READING, fixture_frame(2)))

    assert data["items"] == [
        {"state": "known", "name": "精魄灵石", "variant": None, "qty": 1, "note": ""},
        {"state": "empty", "name": None, "variant": None, "qty": None, "note": ""},
        {"state": "unknown", "name": None, "variant": None, "qty": None, "note": "unreadable"},
    ]
    assert data["summons"] == [
        {"state": "known", "name": "超级神狗", "note": ""},
        {"state": "empty", "name": None, "note": ""},
        {"state": "empty", "name": None, "note": ""},
    ]


def test_same_second_does_not_overwrite(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=fixed_clock)
    first = lb.record(OUT, None, fixture_frame(2))
    second = lb.record(OUT, None, fixture_frame(2))

    assert first != second
    assert first.exists() and second.exists()
    assert first.stem != second.stem
    assert first.parent == second.parent


def test_unknown_crops_are_saved(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=fixed_clock)
    reading = replace(READING, unknown_crops={"item0": crop_slot(fixture_frame(2), 0)})
    p = lb.record(OUT, reading, fixture_frame(2))
    data = read_json(p)

    assert data["unknown_crops"] == [f"{p.stem}-item0.png"]
    assert all((p.parent / name).exists() for name in data["unknown_crops"])


def test_reading_none_still_writes_png(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=fixed_clock)
    p = lb.record(OUT, None, fixture_frame(2))
    data = read_json(p)

    assert data["items"] == [] and data["summons"] == []
    assert data["other_silver"] is None
    assert data["unknown_crops"] == []
    assert (p.parent / data["screenshot"]).exists()


def test_creates_missing_directories(tmp_path, fixture_frame):
    log_dir = tmp_path / "does" / "not" / "exist"
    lb = Logbook(log_dir, clock=fixed_clock)
    p = lb.record(OUT, None, fixture_frame(2))

    assert p.exists()
    assert p.parent == log_dir / "20261125"


def test_written_json_is_utf8_not_escaped(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=fixed_clock)
    p = lb.record(OUT, READING, fixture_frame(2))

    assert "精魄灵石" in p.read_text(encoding="utf-8")


def test_atomic_write_leaves_no_temp_files(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=fixed_clock)
    p = lb.record(OUT, READING, fixture_frame(2))

    leftovers = [f for f in p.parent.iterdir() if f.suffix == ".tmp"]
    assert leftovers == []


def test_different_days_use_different_folders(tmp_path, fixture_frame):
    early = Logbook(tmp_path, clock=lambda: datetime(2026, 11, 25, 23, 59, 59))
    late = Logbook(tmp_path, clock=lambda: datetime(2026, 11, 26, 0, 0, 1))

    first = early.record(OUT, None, fixture_frame(2))
    second = late.record(OUT, None, fixture_frame(2))

    assert first.parent.name == "20261125"
    assert second.parent.name == "20261126"
