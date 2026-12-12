"""The bag-to-warehouse storage flow: count the bag, fly to the warehouse, deposit, fly back.

This is deliberately separate from :class:`mhxy_trade.runner.TradeRunner`: the trade runner's guards
require a trade window in every capture, while every step here happens in the bag / warehouse / NPC
screens.  ``StorageRunner`` has its own guard (``_screen_is``) and its own state machine.  Every
click is an aimed, verified click; every wait has a timeout; any unrecognisable screen stops the
flow after a guarded park and a diagnostic screenshot -- it never clicks on a guess.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal

from .aiming import AIM_TOL, Aimer
from .clicking import RETRY_SETTLE_S, click_verified
from .config import Config
from .imaging import save_png
from .model import Clock, Game, Image, Rect
from .server import set_server
from .storage_layout import (
    FLAG_OPTION_RECT, POPUP_BODY_RECT, POPUP_CLOSE_RECT, STORAGE_PARK_POINT, bag_slot_rect,
    npc_option_rect, page_button_rect, warehouse_bag_slot_rect, warehouse_close_rect)
from .storage_log import StorageLog
from .storage_ui import (
    SlotState, bag_overlay_present, bag_slots, bag_window_layout, bag_window_pos,
    bag_window_present, find_npc, flag_dialog_option_rect, flag_dialog_present, flag_present,
    locate_popup_text, npc_dialog_option_rect, npc_dialog_present, page_buttons, popup_present,
    warehouse_page_slots, warehouse_window_pos, warehouse_window_present)
from .ui_state import trade_window_present

StorageKind = Literal["stored", "not_needed", "busy", "failed", "aborted"]
Status = Callable[[str], None]

TELEPORT_TIMEOUT_S = 20.0
BAG_TIMEOUT_S = 5.0
BAG_OVERLAY_TIMEOUT_S = 10.0
POLL_S = 0.2
_NPC_F9_DELAY_S = 3.0
_DARK_PIXEL_MAX = 10
_DARK_FRAME_SHARE = 0.95


def _option_click_rect(text_rect: Rect) -> Rect:
    """Pad a located dialog text rect slightly so it meets TIP_MARGIN while staying on its row."""
    return Rect(text_rect.x - 3, text_rect.y - 3, text_rect.w + 6, text_rect.h + 6)


def _click_tol(rect: Rect) -> tuple[int, int]:
    """Safe interior aim tolerance for storage controls.

    Large targets (56x56 bag slots, 114x26 page buttons) accept a wider tolerance while keeping
    >=10 px from every border and still requiring ``tip_inside``, avoiding a wasted second aim
    iteration for 2-5 px errors.  Small targets (20x20 NPC, 18x17 close X) stay at +-1 px.
    """
    return (
        max(AIM_TOL, min(14, rect.w // 2 - 10)),
        max(AIM_TOL, min(14, rect.h // 2 - 10)),
    )


def _is_dark_loading_frame(frame: Image) -> bool:
    """True when >=95% of pixels are near-black (a teleport/scene loading screen)."""
    if frame.size == 0:
        return True
    dark = frame.max(axis=-1) <= _DARK_PIXEL_MAX
    return float(dark.mean()) >= _DARK_FRAME_SHARE


@dataclass(frozen=True)
class StorageOutcome:
    kind: StorageKind
    stored: int = 0
    occupied: int | None = None
    reasons: tuple[str, ...] = ()
    detail: str = ""


class StorageRunner:
    def __init__(self, game: Game, aimer: Aimer, cfg: Config, clock: Clock, stop,
                 *, threshold: int = 17, status: Status | None = None,
                 log: StorageLog | None = None) -> None:
        if threshold < 0:
            raise ValueError(f"存仓阈值必须是非负整数（收到 {threshold}）")
        set_server(cfg.server)
        self.game = game
        self.aimer = aimer
        self.cfg = cfg
        self.clock = clock
        self.stop = stop
        self._threshold = threshold
        self.status = status
        self._log = log if log is not None else StorageLog(cfg.log_dir)
        self._stored = 0
        self._occupied: int | None = None
        self._last_frame: Image | None = None
        self._guard_reason: str | None = None
        self._guard_detail = ""
        self._f9_tapped_at_warehouse = False
        # Avoid infinite 0-deposit trips when >=threshold un-storable items sit in the bag.
        self._skip_until_occupied: int | None = None

    # ---- public entry -------------------------------------------------------------------------------------
    def check_and_run(self, *, skip_if_trade_window: bool = False) -> StorageOutcome:
        """Count the bag; if it has ``threshold`` or more occupied slots, run the whole flow.

        ``skip_if_trade_window`` is for the automatic trigger: a trade window that opens first is
        not an error, it just means "do the trade first" (``busy``).  The manual button / command
        passes False and refuses with a Chinese message instead.
        """
        self._stored, self._occupied, self._last_frame = 0, None, None
        if self.stop.is_set():
            return self._abort("STOPPED")
        if not self.game.window_ok():
            return self._fail("WINDOW_LOST")
        frame = self.game.capture()
        self._last_frame = frame
        if trade_window_present(frame):
            if skip_if_trade_window:
                return StorageOutcome("busy", 0, None, ("TRADE_WINDOW",), "交易窗口开着，先处理交易")
            return self._fail("TRADE_WINDOW", "请先处理当前交易窗口")
        if not self._screen_is("trade_spot", frame):
            return self._fail("UNEXPECTED_SCREEN", "画面上还有仓库/对话框/弹框，拒绝开始")

        failed = self._ensure_bag(True)
        if failed is not None:
            return failed
        states, failed = self._read_bag_slots(skip_if_trade_window=skip_if_trade_window)
        if failed is not None:
            return failed
        assert states is not None
        self._occupied = sum(1 for state in states if state == "occupied")
        self._log.record("背包计数", "ok", occupied=self._occupied)

        if self._occupied < self._threshold:
            failed = self._ensure_bag(False)
            if failed is not None:
                return failed
            self._skip_until_occupied = None
            self._log.record("检查", "not_needed", occupied=self._occupied)
            return StorageOutcome("not_needed", 0, self._occupied, (),
                                  f"背包占用 {self._occupied} 格，少于 {self._threshold} 格")
        if (skip_if_trade_window and self._skip_until_occupied is not None
                and self._occupied <= self._skip_until_occupied):
            failed = self._ensure_bag(False)
            if failed is not None:
                return failed
            self._log.record("检查", "not_needed", occupied=self._occupied, detail="unchanged_after_zero_store")
            return StorageOutcome("not_needed", 0, self._occupied, (),
                                  f"背包占用 {self._occupied} 格（上次存仓无可存物品，占用未增加，跳过）")
        if skip_if_trade_window:
            frame = self._capture_raw()
            if frame is not None and trade_window_present(frame):
                return StorageOutcome("busy", 0, self._occupied, ("TRADE_WINDOW",),
                                      "交易窗口开着，先处理交易")
        return self._run_flow(bag_ready=True)

    # ---- the flow -----------------------------------------------------------------------------------------
    def _run_flow(self, *, bag_ready: bool = False) -> StorageOutcome:
        if not bag_ready:
            failed = self._ensure_bag(True)
            if failed is not None:
                return failed
            states, failed = self._read_bag_slots()
            if failed is not None:
                return failed
            assert states is not None
            self._occupied = sum(1 for state in states if state == "occupied")
        frame = self._last_frame
        assert frame is not None
        if not flag_present(frame, 0) or not flag_present(frame, 1):
            return self._fail("FLAG_MISSING", "第 1、2 格不是两面导标旗，拒绝存仓（没有发送任何物品右键）")

        self._log.record("去仓库", "start")
        self._f9_tapped_at_warehouse = False
        failed = self._use_flag(0, "bag", "去程导标旗")
        if failed is not None:
            return failed
        failed = self._arrive_at_warehouse()
        if failed is not None:
            return failed
        if not self._f9_tapped_at_warehouse:
            if not self._tap(("f9",)):
                return self._fail(self._guard_reason or "KEY_FAILED", self._guard_detail)
        self._log.record("传送", "warehouse")
        failed = self._open_warehouse()
        if failed is not None:
            return failed
        failed = self._select_page()
        if failed is not None:
            return failed
        failed = self._store_items()
        if failed is not None:
            return failed
        # Live 2026-12-06: right-clicking a flag while the warehouse window is open deposits the
        # flag into the warehouse instead of using it.  Close the warehouse first, open the
        # standalone bag, and use the return flag from there.
        failed = self._close_warehouse()
        if failed is not None:
            return failed
        failed = self._ensure_bag(True)
        if failed is not None:
            return failed
        frame = self._last_frame
        if frame is None or not flag_present(frame, 1):
            return self._fail("FLAG_1_MISSING", "回程导标旗不在第 2 格，拒绝继续")
        failed = self._use_flag(1, "bag", "回程导标旗")
        if failed is not None:
            return failed
        failed = self._return_to_trade_spot()
        if failed is not None:
            return failed
        self._skip_until_occupied = self._occupied if self._stored == 0 else None
        self._log.record("完成", "ok", stored=self._stored)
        return StorageOutcome("stored", self._stored, self._occupied, (),
                              f"存入 {self._stored} 件")

    # ---- steps --------------------------------------------------------------------------------------------
    def _window_pos(self, *, in_warehouse: bool) -> tuple[int, int] | None:
        """The live title position of the bag / warehouse window in the last captured frame.

        Both windows are draggable, so every slot and page-button rect is computed from the title
        the frame actually shows instead of the reference screenshot's absolute coordinates.
        """
        frame = self._last_frame
        if frame is None:
            return None
        return warehouse_window_pos(frame) if in_warehouse else bag_window_pos(frame)

    def _use_flag(self, slot: int, expected: str, control: str, *,
                  in_warehouse: bool = False) -> StorageOutcome | None:
        if in_warehouse:
            pos = self._window_pos(in_warehouse=True)
            if pos is None:
                return self._fail("WAREHOUSE_NOT_OPENED", "窗口标题不在画面上，读不到旗子所在格")
            rect = warehouse_bag_slot_rect(slot, pos)
        else:
            frame = self._last_frame
            layout = bag_window_layout(frame) if frame is not None else None
            if layout is None:
                return self._fail("BAG_NOT_OPENED", "窗口标题不在画面上，读不到旗子所在格")
            pos, compact = layout
            rect = bag_slot_rect(slot, pos, compact=compact)
        if not self._click(rect, expected, button="right", verify=flag_dialog_present,
                           tries=3, control=control):
            return self._fail("FLAG_DIALOG_TIMEOUT",
                              f"右键{control}后没有出现对话框（{self._guard_reason or '未命中'}）")
        live_opt = (flag_dialog_option_rect(self._last_frame)
                    if self._last_frame is not None else None)
        opt_rect = _option_click_rect(live_opt) if live_opt is not None else FLAG_OPTION_RECT
        if not self._click(opt_rect, "flag_dialog",
                           verify=lambda f: not flag_dialog_present(f), tries=3,
                           control="送我去那里"):
            return self._fail("FLAG_OPTION_FAILED",
                              f"点“送我去那里”后对话框没有消失（{self._guard_reason or '未命中'}）")
        return None

    def _arrive_at_warehouse(self) -> StorageOutcome | None:
        """Wait for the teleport; the bag can stay open across it and hide the warehouse manager.

        Live 2026-12-06: right-clicking the flag and clicking "送我去那里" did not close the bag,
        and the open bag covered the manager, so the old wait-for-the-manager timed out.  Alt+E is
        sent as soon as the bag is on screen; a tap that lands while the game is still loading is
        dropped, so it is retried (the bag's disappearance is watched in between) until the
        manager template shows or the teleport budget runs out.
        """
        started_at = self.clock.now()
        deadline = started_at + TELEPORT_TIMEOUT_S
        retry_tap_at = 0.0
        while True:
            if self.stop.is_set():
                return self._abort("STOPPED")
            if not self.game.window_ok():
                return self._fail("WINDOW_LOST")
            frame = self.game.capture()
            self._last_frame = frame
            if find_npc(frame) is not None:
                return None
            if bag_window_present(frame) and self.clock.now() >= retry_tap_at:
                if not self._tap(("alt", "e")):
                    return self._fail(self._guard_reason or "KEY_FAILED", self._guard_detail)
                retry_tap_at = self.clock.now() + BAG_TIMEOUT_S
            elif (not bag_window_present(frame) and not self._f9_tapped_at_warehouse
                  and not _is_dark_loading_frame(frame)
                  and self.clock.now() - started_at >= _NPC_F9_DELAY_S):
                # Crowd of players may be hiding the warehouse manager; tap F9 once to reveal the NPC.
                if not self._tap(("f9",)):
                    return self._fail(self._guard_reason or "KEY_FAILED", self._guard_detail)
                self._f9_tapped_at_warehouse = True
            if self.clock.now() >= deadline:
                return self._fail("TELEPORT_TIMEOUT")
            self.clock.sleep(max(self.cfg.settle_s, POLL_S))

    def _open_warehouse(self) -> StorageOutcome | None:
        frame = self._last_frame
        npc = find_npc(frame) if frame is not None else None
        if npc is None:
            return self._fail("NPC_NOT_FOUND", "传送后没有找到仓库管理员")
        npc_rect = Rect(npc[0] - 10, npc[1] - 10, 20, 20)
        if not self._click(npc_rect, "warehouse_scene", verify=npc_dialog_present,
                           tries=2, control="仓库管理员"):
            return self._fail("NPC_NOT_FOUND",
                              f"点仓库管理员后没有出现对话框（{self._guard_reason or '未命中'}）")
        live_opt = (npc_dialog_option_rect(self._last_frame)
                    if self._last_frame is not None else None)
        opt_rect = _option_click_rect(live_opt) if live_opt is not None else npc_option_rect()
        if not self._click(opt_rect, "npc_dialog", verify=warehouse_window_present,
                           tries=3, control="我要进行仓库操作"):
            return self._fail("WAREHOUSE_NOT_OPENED",
                              f"点“我要进行仓库操作”后仓库窗口没有出现（{self._guard_reason or '未命中'}）")
        self._log.record("仓库", "open")
        return None

    def _select_page(self) -> StorageOutcome | None:
        frame = self._capture_raw()
        if frame is None:
            return self._fail(self._guard_reason or "WINDOW_LOST")
        state = self._page_state(frame)
        if state is None:
            return self._fail("PAGE_UNKNOWN", "页号按钮的选中状态认不出")
        current, buttons, slots = state
        if slots.count("occupied") < 20:
            self._log.record("选页", "ok", page=current)
            return None
        return self._go_to_next_page(current, buttons)

    def _next_page(self) -> StorageOutcome | None:
        frame = self._capture_raw()
        if frame is None:
            return self._fail(self._guard_reason or "WINDOW_LOST")
        state = self._page_state(frame)
        if state is None:
            return self._fail("PAGE_UNKNOWN", "页号按钮的选中状态认不出")
        current, buttons, _ = state
        return self._go_to_next_page(current, buttons)

    def _go_to_next_page(self, current: int, buttons) -> StorageOutcome | None:
        # Try higher-numbered pages first, then wrap around to earlier pages (e.g. if opened on page 2
        # while page 1 has free slots).
        later = sorted(b.page for b in buttons if b.page > current and b.selected is not None)
        earlier = sorted(b.page for b in buttons if b.page < current and b.selected is not None)
        for page in (*later, *earlier):
            button = next(b for b in buttons if b.page == page)
            if not button.verified:
                return self._fail("PAGE_UNVERIFIED",
                                  f"第 {page} 页的按钮在第 2 行，行距未验证，拒绝点击")
            if not self._click_page(page):
                return self._fail("PAGE_CLICK_FAILED",
                                  f"点第 {page} 页失败（{self._guard_reason or '未命中'}）")
            frame = self._last_frame
            if frame is None:
                return self._fail(self._guard_reason or "WINDOW_LOST")
            if warehouse_page_slots(frame).count("occupied") < 20:
                self._log.record("翻页", "ok", page=page)
                return None
        return self._fail("WAREHOUSE_FULL", "仓库所有已存在的页都满了")

    def _click_page(self, page: int) -> bool:
        pos = self._window_pos(in_warehouse=True)
        if pos is None:
            self._guard_reason = "UNEXPECTED_SCREEN"
            self._guard_detail = "仓库窗口标题不在画面上，读不到页号按钮"
            return False

        def verify(frame: Image) -> bool:
            button = next((b for b in page_buttons(frame) if b.page == page), None)
            return button is not None and button.selected is True
        return self._click(page_button_rect(page, pos), "warehouse", verify=verify, tries=3,
                           control=f"第 {page} 页")

    def _store_items(self) -> StorageOutcome | None:
        # Verify slots 0/1 in the warehouse's right bag panel really hold the two flags before right-clicking
        # items (guards against an unexpected knapsack/secondary tab being active).
        first_frame = self._last_frame if self._last_frame is not None else self._capture_raw()
        if first_frame is None:
            return self._fail(self._guard_reason or "WINDOW_LOST")
        if not flag_present(first_frame, 0, in_warehouse=True) or not flag_present(first_frame, 1, in_warehouse=True):
            return self._fail("FLAG_MISSING", "仓库右侧背包第 1、2 格不是两面导标旗，拒绝存物")
        frame: Image | None = first_frame
        for slot in range(2, 20):
            if frame is None:
                frame = self._capture_raw()
                if frame is None:
                    return self._fail(self._guard_reason or "WINDOW_LOST")
            states = bag_slots(frame, in_warehouse=True)
            if "unknown" in states:
                return self._fail("UNKNOWN_SLOT", "仓库右侧背包有格子判不准")
            if states[slot] != "occupied":
                continue
            failed = self._store_one(slot)
            if failed is not None:
                return failed
            frame = self._last_frame
            if not any(s == "occupied" for s in states[slot + 1:]):
                continue
            if frame is None:
                frame = self._capture_raw()
                if frame is None:
                    return self._fail(self._guard_reason or "WINDOW_LOST")
            page_slots = warehouse_page_slots(frame)
            if "unknown" in page_slots:
                return self._fail("UNKNOWN_SLOT", "仓库页有格子判不准")
            if page_slots.count("occupied") >= 20:
                failed = self._next_page()
                if failed is not None:
                    return failed
                frame = self._last_frame
        if self._stored == 0:
            self._log.record("存物", "warning", detail="整趟没有存入任何物品")
        return None

    def _store_one(self, slot: int) -> StorageOutcome | None:
        def verify(frame: Image) -> bool:
            return bag_slots(frame, in_warehouse=True)[slot] == "empty" or popup_present(frame)

        pos = self._window_pos(in_warehouse=True)
        if pos is None:
            return self._fail("WAREHOUSE_NOT_OPENED", "仓库窗口标题不在画面上，读不到背包格")
        if not self._click(warehouse_bag_slot_rect(slot, pos), "warehouse", button="right",
                           verify=verify, tries=2, control=f"存第 {slot + 1} 格"):
            return self._fail("RIGHT_CLICK_LOST", f"第 {slot + 1} 格右键两次都没有反应")
        frame = self._last_frame
        if frame is not None and popup_present(frame):
            failed = self._close_popup()
            if failed is not None:
                return failed
            self._log.record("存物", "skipped", slot=slot + 1)
            return None
        self._stored += 1
        self._log.record("存物", "ok", slot=slot + 1, stored=self._stored)
        return None

    def _close_popup(self) -> StorageOutcome | None:
        live_popup = (locate_popup_text(self._last_frame)
                      if self._last_frame is not None else None)
        body_rect = _option_click_rect(live_popup) if live_popup is not None else POPUP_BODY_RECT
        if self._click(body_rect, "popup", verify=lambda f: not popup_present(f),
                       tries=1, control="弹框正文"):
            return None
        if self._click(POPUP_CLOSE_RECT, "popup", verify=lambda f: not popup_present(f),
                       tries=2, control="弹框右上角 X"):
            return None
        return self._fail("POPUP_STUCK", "弹框点不掉")

    def _close_warehouse(self) -> StorageOutcome | None:
        pos = self._window_pos(in_warehouse=True)
        if pos is None:
            return self._fail("WAREHOUSE_NOT_OPENED", "仓库窗口标题不在画面上，找不到关闭按钮")
        if not self._click(warehouse_close_rect(pos), "warehouse",
                           verify=lambda f: not warehouse_window_present(f),
                           tries=3, control="关闭仓库"):
            return self._fail("WAREHOUSE_NOT_CLOSED",
                              f"关闭仓库窗口失败（{self._guard_reason or '未命中'}）")
        self._log.record("仓库", "close")
        return None

    def _return_to_trade_spot(self) -> StorageOutcome | None:
        """Wait for the return teleport; like the outbound trip, the bag can stay open across it.

        Closing the bag during the wait avoids two traps: an open bag at the warehouse covers the
        manager (which would make ``find_npc`` falsely None before teleport completes), and once
        back at the trade spot the bag must be closed before trading resumes.
        """
        deadline = self.clock.now() + TELEPORT_TIMEOUT_S
        retry_tap_at = 0.0
        arrived_streak = 0
        while True:
            if self.stop.is_set():
                return self._abort("STOPPED")
            if not self.game.window_ok():
                return self._fail("WINDOW_LOST")
            frame = self.game.capture()
            self._last_frame = frame
            if bag_window_present(frame):
                arrived_streak = 0
                if self.clock.now() >= retry_tap_at:
                    if not self._tap(("alt", "e")):
                        return self._fail(self._guard_reason or "KEY_FAILED", self._guard_detail)
                    retry_tap_at = self.clock.now() + BAG_TIMEOUT_S / 2
            elif (not _is_dark_loading_frame(frame)
                  and find_npc(frame) is None and not warehouse_window_present(frame)
                  and not flag_dialog_present(frame) and not npc_dialog_present(frame)
                  and not popup_present(frame)):
                arrived_streak += 1
                if arrived_streak >= 2:
                    break
            else:
                arrived_streak = 0
            if self.clock.now() >= deadline:
                return self._fail("TELEPORT_TIMEOUT")
            self.clock.sleep(max(self.cfg.settle_s, POLL_S))
        if not self._tap(("f9",)):
            return self._fail(self._guard_reason or "KEY_FAILED", self._guard_detail)
        frame = self._capture_raw()
        if frame is None:
            return self._fail(self._guard_reason or "WINDOW_LOST")
        if bag_window_present(frame) or warehouse_window_present(frame):
            return self._fail("WINDOWS_STILL_OPEN", "回到收货点后背包/仓库窗口还开着")
        self._log.record("回程", "ok")
        return None

    # ---- guards and primitives ----------------------------------------------------------------------------
    def _screen_is(self, expected: str, frame: Image) -> bool:
        if expected == "trade_spot":
            return (not trade_window_present(frame) and not warehouse_window_present(frame)
                    and not flag_dialog_present(frame) and not npc_dialog_present(frame)
                    and not popup_present(frame))
        if expected == "bag":
            return bag_window_present(frame)
        if expected == "flag_dialog":
            return flag_dialog_present(frame)
        if expected == "npc_dialog":
            return npc_dialog_present(frame)
        if expected == "popup":
            return popup_present(frame)
        if expected == "warehouse":
            return warehouse_window_present(frame)
        if expected == "warehouse_scene":
            return (not warehouse_window_present(frame) and not flag_dialog_present(frame)
                    and not npc_dialog_present(frame) and not popup_present(frame)
                    and find_npc(frame) is not None)
        raise ValueError(f"未知的存仓画面：{expected!r}")

    def _capture_raw(self) -> Image | None:
        if self.stop.is_set():
            self._guard_reason = "STOPPED"
            return None
        if not self.game.window_ok():
            self._guard_reason = "WINDOW_LOST"
            return None
        frame = self.game.capture()
        self._last_frame = frame
        return frame

    def _capture_guarded(self, expected: str) -> Image | None:
        frame = self._capture_raw()
        if frame is None:
            return None
        if not self._screen_is(expected, frame):
            self._guard_reason = "UNEXPECTED_SCREEN"
            return None
        return frame

    def _aim_move(self, expected: str, x: int, y: int) -> bool:
        if self._capture_guarded(expected) is None:
            return False
        self.game.move_path_to(x, y)
        return True

    def _aim_step_move(self, x: int, y: int) -> bool:
        """Short in-aim correction right after ``locate()`` confirmed the expected screen."""
        if self.stop.is_set():
            self._guard_reason = "STOPPED"
            return False
        if not self.game.window_ok():
            self._guard_reason = "WINDOW_LOST"
            return False
        self.game.move_to(x, y)
        return True

    def _aim_press(self, expected: str) -> bool:
        if self._capture_guarded(expected) is None:
            return False
        return self.aimer.press_in_place(self.game)

    def _aim_press_after_aim(self) -> bool:
        """Press right after ``locate()`` confirmed both the expected screen and cursor tip."""
        if self.stop.is_set():
            self._guard_reason = "STOPPED"
            return False
        if not self.game.window_ok():
            self._guard_reason = "WINDOW_LOST"
            return False
        return self.aimer.press_in_place(self.game)

    def _is_at_park(self) -> bool:
        try:
            return self.game.pointer_client() == STORAGE_PARK_POINT
        except Exception:  # noqa: BLE001 - uninitialized virtual pointer simply isn't parked
            return False

    def _park(self, *, settle: bool = True) -> bool:
        if self.stop.is_set() or not self.game.window_ok():
            return False
        self.game.move_to(*STORAGE_PARK_POINT)
        if settle:
            self.clock.sleep(self.cfg.settle_s)
        return True

    def _click(self, rect: Rect, expected: str, *, button: str = "left",
               verify: Callable[[Image], bool] | None = None, tries: int = 3,
               control: str = "") -> bool:
        def aim() -> str:
            kw = ({"step_move": self._aim_step_move, "tol": _click_tol(rect)}
                  if isinstance(self.aimer, Aimer) else {})
            press_cb = (self._aim_press_after_aim if isinstance(self.aimer, Aimer)
                        else lambda: self._aim_press(expected))
            result = self.aimer.aim_press(
                self.game, rect,
                capture=lambda: self._capture_guarded(expected),
                move=lambda x, y: self._aim_move(expected, x, y),
                press=press_cb,
                button=button,
                **kw)
            self.aimer.log(control)
            return result.outcome

        return click_verified(
            rect.center()[0], rect.center()[1],
            (lambda f: True) if verify is None else verify,
            min(self.cfg.settle_s, RETRY_SETTLE_S), self.clock, tries,
            aim=aim,
            capture=self._capture_raw,
            park=lambda: self._park(settle=False),
            move=lambda x, y: self._aim_move(expected, x, y),
            already_parked=self._is_at_park())

    def _tap(self, keys: tuple[str, ...]) -> bool:
        if self.stop.is_set():
            self._guard_reason = "STOPPED"
            return False
        if not self.game.window_ok():
            self._guard_reason = "WINDOW_LOST"
            return False
        try:
            self.game.tap_keys(keys)
        except (RuntimeError, ValueError) as exc:
            self._guard_reason = "KEY_FAILED"
            self._guard_detail = str(exc)
            return False
        self.clock.sleep(self.cfg.settle_s)
        return True

    def _read_bag_slots(self, *, skip_if_trade_window: bool = False,
                        ) -> tuple[tuple[SlotState, ...] | None, StorageOutcome | None]:
        """Read the standalone bag, waiting out transient trade-completion banners over the grid."""
        deadline = self.clock.now() + BAG_OVERLAY_TIMEOUT_S
        waited = False
        frame = self._last_frame
        while True:
            if self.stop.is_set():
                return None, self._abort("STOPPED")
            if not self.game.window_ok():
                return None, self._fail("WINDOW_LOST")
            if frame is None:
                frame = self.game.capture()
                self._last_frame = frame
            if skip_if_trade_window and trade_window_present(frame):
                return None, StorageOutcome("busy", 0, None, ("TRADE_WINDOW",),
                                            "交易窗口开着，先处理交易")
            obscured = bag_overlay_present(frame)
            states = bag_slots(frame)
            if not obscured and "unknown" not in states:
                return states, None
            if self.clock.now() >= deadline:
                if obscured:
                    return None, self._fail("BAG_OBSCURED", "背包上有提示遮挡，等待超时")
                return None, self._fail("UNKNOWN_SLOT", "背包里有格子判不准是空还是占用")
            if not waited:
                waited = True
                if self.status is not None:
                    self.status("背包上有提示遮挡，等待消失……")
                if not self._park():
                    if self.stop.is_set():
                        return None, self._abort("STOPPED")
                    return None, self._fail("WINDOW_LOST")
            self.clock.sleep(max(self.cfg.settle_s, POLL_S))
            frame = None

    def _ensure_bag(self, want_open: bool) -> StorageOutcome | None:
        frame = self._capture_raw()
        if frame is None:
            return self._fail(self._guard_reason or "WINDOW_LOST")
        if bag_window_present(frame) == want_open:
            return None
        target = bag_window_present if want_open else (lambda f: not bag_window_present(f))
        reason = "BAG_NOT_OPENED" if want_open else "BAG_NOT_CLOSED"
        for _ in range(2):
            if not self._tap(("alt", "e")):
                return self._fail(self._guard_reason or "KEY_FAILED", self._guard_detail)
            result = self._poll_until(target, BAG_TIMEOUT_S / 2)
            if result != "timeout":
                return result
        return self._fail(reason)

    def _poll_until(self, predicate: Callable[[Image], bool],
                    timeout_s: float) -> StorageOutcome | Literal["timeout"] | None:
        deadline = self.clock.now() + timeout_s
        while True:
            if self.stop.is_set():
                return self._abort("STOPPED")
            if not self.game.window_ok():
                return self._fail("WINDOW_LOST")
            frame = self.game.capture()
            self._last_frame = frame
            if predicate(frame):
                return None
            if self.clock.now() >= deadline:
                return "timeout"
            self.clock.sleep(max(self.cfg.settle_s, POLL_S))

    def _wait_for(self, predicate: Callable[[Image], bool], timeout_s: float,
                  reason: str) -> StorageOutcome | None:
        result = self._poll_until(predicate, timeout_s)
        return self._fail(reason) if result == "timeout" else result

    def _page_state(self, frame: Image):
        buttons = page_buttons(frame)
        selected = [b.page for b in buttons if b.selected is True]
        if len(selected) != 1:
            return None
        return selected[0], buttons, warehouse_page_slots(frame)

    # ---- outcomes -----------------------------------------------------------------------------------------
    def _save_diag(self) -> Path | None:
        if self._last_frame is None:
            return None
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        diag = Path(self.cfg.log_dir) / "diag"
        path = diag / f"storage-{stamp}.png"
        try:
            diag.mkdir(parents=True, exist_ok=True)
            save_png(self._last_frame, path)
            return path
        except Exception:  # noqa: BLE001 - a failed diagnostic never masks the real failure
            return None

    def _fail(self, reason: str, detail: str = "") -> StorageOutcome:
        path = self._save_diag()
        if path is not None:
            detail = (detail + "；" if detail else "") + f"截图 {path}"
        self._log.record("失败", reason, detail=detail)
        self.stop.set()
        return StorageOutcome("failed", self._stored, self._occupied, (reason,), detail)

    def _abort(self, reason: str) -> StorageOutcome:
        self._log.record("中止", reason)
        return StorageOutcome("aborted", self._stored, self._occupied, (reason,), "已停止")
