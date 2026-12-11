import json
import threading

import pytest

from mhxy_trade.config import Config
from mhxy_trade.storage import StorageRunner
from tests.fakes import DirectAimer, ScriptedStorageWorld


def make_runner(world, *, threshold=17, stop=None):
    cfg = Config(mode="observe", settle_s=0.01, step_timeout_s=1,
                 data_dir=world.tmp_path / "data", log_dir=world.tmp_path / "logs")
    return StorageRunner(world, DirectAimer(), cfg, world.clock,
                         stop or threading.Event(), threshold=threshold)


def test_sixteen_occupied_is_not_needed_and_the_bag_is_closed_again(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=16)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "not_needed"
    assert outcome.occupied == 16
    assert world.bag_open is False
    assert world.right_clicked_slots == []
    assert world.keys == [("alt", "e"), ("alt", "e")]


def test_a_swallowed_alt_e_is_retried_once_to_open_the_bag(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=16, swallow_bag_keys=1)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "not_needed"
    assert outcome.occupied == 16
    assert world.keys == [("alt", "e"), ("alt", "e"), ("alt", "e")]


def test_two_swallowed_alt_e_presses_fail_with_bag_not_opened(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=16, swallow_bag_keys=2)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "failed"
    assert "BAG_NOT_OPENED" in outcome.reasons
    assert world.keys == [("alt", "e"), ("alt", "e")]


def test_stores_every_item_except_the_two_flags_and_returns(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "stored", outcome
    assert outcome.stored == 16
    assert outcome.occupied == 18
    assert world.right_clicked_slots.count(0) == 1
    assert world.right_clicked_slots.count(1) == 1
    assert 0 not in world.warehouse_right_clicked_slots
    assert 1 not in world.warehouse_right_clicked_slots
    assert world.warehouse_closed == 1
    assert sorted(s for s in world.right_clicked_slots if s >= 2) == list(range(2, 18))
    assert world.keys.count(("f9",)) == 2
    assert world.bag_open is False
    assert world.phase == "trade_spot"


def test_last_item_filling_a_page_does_not_flip_to_next_page(tmp_path):
    """Live 2026-12-06: when the last storable item fills page 1 (13 empty + 13 stored = 20),
    there is nothing left to store, so do not flip to page 2 before closing the warehouse.
    """
    # Page 1 starts with 7 occupied (13 empty). With 17 occupied (2 flags + 2 cannot_store + 13 storable),
    # the 13th stored item fills page 1 to 20/20 and nothing remains in the bag.
    world = ScriptedStorageWorld(tmp_path, occupied=17, cannot_store={3, 8})
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "stored", outcome
    assert outcome.stored == 13
    assert world.page_clicks == []
    assert world.warehouse_closed == 1
    assert 1 not in world.warehouse_right_clicked_slots
    assert world.phase == "trade_spot"


def test_a_bag_that_stays_open_after_the_teleport_is_closed_and_the_flow_continues(tmp_path):
    """Live 2026-12-06: the bag survived the teleport and hid the warehouse manager."""
    world = ScriptedStorageWorld(tmp_path, occupied=18, bag_stays_open_after_teleport=True)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "stored", outcome
    assert outcome.stored == 16
    assert world.bag_open is False
    assert world.keys.count(("f9",)) == 2


def test_hovering_the_warehouse_manager_still_clicks_and_completes_storage(tmp_path):
    """Live 2026-12-06: moving onto the manager brightened him, turned his name red, and drew the cursor."""
    world = ScriptedStorageWorld(tmp_path, occupied=18, hover_highlights_npc=True)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "stored", outcome
    assert outcome.stored == 16
    assert world.phase == "trade_spot"


def test_popup_item_is_skipped_and_the_rest_are_stored(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18, cannot_store={7})
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "stored"
    assert outcome.stored == 15
    assert 7 in world.right_clicked_slots
    assert world.popup_closed >= 1


def test_a_swallowed_right_click_is_retried_once_then_stops(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18, swallow_right_clicks=2)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "failed"
    assert "RIGHT_CLICK_LOST" in outcome.reasons
    assert outcome.stored == 0


def test_a_full_page_is_left_and_the_next_page_is_used(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18, full_pages={1})
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "stored", outcome
    assert world.used_pages == [2]


def test_all_pages_full_stops(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18, full_pages={1, 2, 3})
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "failed"
    assert "WAREHOUSE_FULL" in outcome.reasons


def test_an_unverified_page_is_never_clicked(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18, pages_present=11,
                                 full_pages=set(range(1, 11)))
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "failed"
    assert "PAGE_UNVERIFIED" in outcome.reasons
    assert 11 not in world.page_clicks


def test_wrong_first_slot_stops_before_any_item_right_click(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18, slot_zero_item=True)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "failed"
    assert "FLAG_MISSING" in outcome.reasons
    assert all(s < 2 for s in world.right_clicked_slots)


def test_teleport_timeout_stops_without_clicking_the_manager(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18, teleport_captures=None)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "failed"
    assert "TELEPORT_TIMEOUT" in outcome.reasons
    assert world.page_clicks == []


def test_stop_hotkey_at_the_first_guard_sends_no_input(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18)
    stop = threading.Event()
    stop.set()
    outcome = make_runner(world, stop=stop).check_and_run()
    assert outcome.kind == "aborted"
    assert world.actions == []


def test_a_stored_run_writes_storage_jsonl(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "stored"
    paths = list((tmp_path / "logs").glob("*/storage.jsonl"))
    rows = [json.loads(line) for path in paths
            for line in path.read_text(encoding="utf-8").splitlines()]
    steps = [row["step"] for row in rows]
    assert "背包计数" in steps and "去仓库" in steps and "存物" in steps and "回程" in steps
    assert all("time" in row and "result" in row for row in rows)


def test_a_failure_saves_a_diagnostic_png_and_names_it(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=18, teleport_captures=None)
    outcome = make_runner(world).check_and_run()
    assert outcome.kind == "failed"
    pngs = list((tmp_path / "logs" / "diag").glob("storage-*.png"))
    assert len(pngs) == 1
    assert str(pngs[0]) in outcome.detail


def test_transient_trade_toast_over_bag_is_waited_out_before_counting(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=3, bag_toast_captures=3)
    stop = threading.Event()
    outcome = make_runner(world, stop=stop).check_and_run(skip_if_trade_window=True)
    assert outcome.kind == "not_needed"
    assert outcome.occupied == 3
    assert not stop.is_set()
    assert world.bag_open is False


def test_transient_toast_does_not_inflate_occupied_count_past_threshold(tmp_path):
    from mhxy_trade.storage_ui import bag_slots

    world = ScriptedStorageWorld(tmp_path, occupied=15, bag_toast_captures=3, bag_toast_y=507)
    # Confirm the toast alone makes bag_slots misread empty slots 15..18 as occupied (>=17).
    world.bag_open = True
    world.phase = "bag_open"
    sample = world.capture()
    assert sum(1 for s in bag_slots(sample) if s == "occupied") >= 17
    world.bag_open = False
    world.phase = "trade_spot"
    world._bag_toast_left = 3

    stop = threading.Event()
    outcome = make_runner(world, stop=stop).check_and_run(skip_if_trade_window=True)
    assert outcome.kind == "not_needed"
    assert outcome.occupied == 15
    assert not stop.is_set()
    assert world.right_clicked_slots == []


def test_persistent_toast_over_bag_fails_after_timeout(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=3, bag_toast_captures=999)
    stop = threading.Event()
    outcome = make_runner(world, stop=stop).check_and_run(skip_if_trade_window=True)
    assert outcome.kind == "failed"
    assert "BAG_OBSCURED" in outcome.reasons
    assert stop.is_set()
    pngs = list((tmp_path / "logs" / "diag").glob("storage-*.png"))
    assert len(pngs) == 1


def test_trade_window_arriving_while_waiting_for_bag_toast_returns_busy(tmp_path):
    world = ScriptedStorageWorld(tmp_path, occupied=3, bag_toast_captures=999,
                                 trade_window_on_bag_capture=3)
    stop = threading.Event()
    outcome = make_runner(world, stop=stop).check_and_run(skip_if_trade_window=True)
    assert outcome.kind == "busy"
    assert not stop.is_set()
