"""Click calibration: do synthetic clicks land where we intend?

Run from your own (administrator) terminal with the trade window open:

    python tools/click_calibration.py

It waits up to 60 seconds for the game window to be in front, then clicks, in order:

  1. the "召唤兽" view tab, and checks the view switched;
  2. the "物品" view tab, and checks it switched back;
  3. the own-side confirm box, and checks it became ticked;
  4. the own-side confirm box again, and checks it became unticked.

The "召唤兽" tab and the own confirm box carry the production (1, 1) down-right first-click
compensation; the "物品" tab passes no initial offset of its own.  It never clicks 交易 or 取消.
Frames are saved under probe_out/clickcal-*.png and the result is appended to
docs/superpowers/click-calibration.md.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import clicking, imaging, layout, ui_state, winapi  # noqa: E402
from mhxy_trade import runner as runner_module  # noqa: E402
from mhxy_trade.reader import SUMMONS_CLICK_INITIAL_OFFSET  # noqa: E402

WAIT_S = 60
# Mirrors the production retry budget for the live helper: view tabs and the confirm box are searched
# on the same fine spiral with the same attempt counts, so calibration exercises the bot's path.
SETTLE_S = clicking.RETRY_SETTLE_S
# Production view-tab budget: 12 verified attempts on the fine 2 px spiral out to 12 px.
VIEW_TRIES = clicking.VIEW_CLICK_ATTEMPTS
VIEW_RADIUS = clicking.SEARCH_RADIUS
VIEW_STEP = clicking.FINE_SPIRAL_STEP
# Production own-confirm budget: 30 attempts on the same fine spiral, most failure-prone control.
CHECKBOX_TRIES = runner_module.CHECKBOX_CLICK_ATTEMPTS
CHECKBOX_RADIUS = runner_module.CHECKBOX_SEARCH_RADIUS
CHECKBOX_STEP = runner_module.CHECKBOX_SEARCH_STEP
CHECKBOX_SETTLE_S = runner_module.CHECKBOX_CLICK_SETTLE_S
# Production first-click compensations, imported so calibration can never drift from the bot.
SUMMONS_INITIAL_OFFSET = SUMMONS_CLICK_INITIAL_OFFSET
CHECKBOX_INITIAL_OFFSET = runner_module.CHECKBOX_CLICK_INITIAL_OFFSET
REPORT = ROOT / "docs" / "superpowers" / "click-calibration.md"
OUT = ROOT / "probe_out"


class _RealClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)



def view(frame) -> str:
    try:
        return ui_state.detect_view(frame)
    except Exception:  # noqa: BLE001
        return "unknown"


def main() -> int:
    wins = [w for w in winapi.find_game_windows() if w.client.w > 500]
    if not wins:
        print("没有找到游戏窗口。")
        return 2
    win = wins[0]
    game = winapi.LiveGame(win)
    winapi.check_input_elevation(win.pid)
    print(f"窗口 {hex(win.hwnd)} 客户区 屏幕原点=({win.client.x},{win.client.y}) 尺寸={win.client.w}x{win.client.h}")
    print(f"请在 {WAIT_S} 秒内点击游戏窗口，让它到最前……")
    sys.stdout.flush()
    if not winapi.wait_for_foreground(game, WAIT_S):
        print("游戏窗口没有到最前，退出。")
        return 2

    lines = ["# 点击校准", "", f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- 客户区屏幕原点：({win.client.x},{win.client.y})，尺寸 {win.client.w}x{win.client.h}"]
    OUT.mkdir(exist_ok=True)

    def shot(tag: str):
        frame = game.capture()
        imaging.save_png(frame, OUT / f"clickcal-{tag}.png")
        return frame

    base = shot("0-start")
    lines.append(f"- 初始视图：{view(base)}")

    clock = _RealClock()

    def do(tag: str, rect, describe: str, verify, precheck=None, *,
           radius: int = VIEW_RADIUS, step: int = VIEW_STEP, tries: int = VIEW_TRIES,
           settle: float = SETTLE_S,
           initial_offset: tuple[int, int] | None = None) -> tuple[bool, object]:
        """Click with the production verified-click helper; report the resolved offset and method."""
        x, y = rect.center()
        sx, sy = win.client.x + x, win.client.y + y
        attempts: list[tuple[tuple[int, int], bool, str]] = []

        def click(px: int, py: int) -> bool:
            if not game.window_ok():
                return False
            game.click(px, py)
            return True

        def click_alt(px: int, py: int) -> bool:
            if not game.window_ok():
                return False
            game.click_alt(px, py)
            return True

        def move(px: int, py: int) -> bool:
            if not game.window_ok():
                return False
            game.move_to(px, py)
            return True

        def park() -> bool:
            if not game.window_ok():
                return False
            game.move_to(*layout.park_point())
            return True

        def capture():
            if not game.window_ok():
                return None
            return game.capture()

        ok = clicking.click_verified(game, x, y, verify=verify, settle=settle, clock=clock,
                                    radius=radius, tries=tries, step=step,
                                    initial_offset=initial_offset,
                                    click=click, click_alt=click_alt, capture=capture,
                                    park=park, move=move, precheck=precheck,
                                    record=lambda offset, hit, method: attempts.append(
                                        (offset, hit, method)))
        resolved = next((attempt for attempt in attempts if attempt[1]), None)
        if resolved is None and precheck is not None and ok:
            resolved_text = "无需点击（已是目标状态）"
        elif resolved is None:
            resolved_text = "无（全部偏移未命中）"
        else:
            resolved_text = f"({resolved[0][0]:+d},{resolved[0][1]:+d})（{resolved[2]}）"
        lines.append(f"- 点击 {describe}：客户区 ({x},{y}) → 屏幕 ({sx},{sy})；"
                     f"解析偏移：{resolved_text}；结果：{'成功' if ok else '失败'}")
        return ok, shot(tag)

    def view_is(target: str):
        return lambda frame: view(frame) == target

    def checkbox_is(expected: str):
        return lambda frame: ui_state.checkbox_state(frame, "own", "items") == expected

    def checkbox_precheck(expected: str):
        def precheck(frame):
            state = ui_state.checkbox_state(frame, "own", "items")
            if state == expected:
                return "done"
            if state in ("checked", "unchecked"):
                return "proceed"
            return "blocked"
        return precheck

    _, f = do("1-summons", layout.tab_rect("summons"), "召唤兽", view_is("summons"),
              initial_offset=SUMMONS_INITIAL_OFFSET)
    lines.append(f"  - 结果视图：{view(f)}（期望 summons）")
    _, f = do("2-items", layout.tab_rect("items"), "物品", view_is("items"))
    lines.append(f"  - 结果视图：{view(f)}（期望 items）")

    def fill_own_silver(text: str) -> None:
        """The own confirm box is disabled until our side pays something: type a small amount."""
        r = layout.silver_rect("own")
        game.click(r.x + r.w - 6, r.y + r.h // 2)
        time.sleep(0.2)
        game.press_backspaces(8)
        time.sleep(0.1)
        game.type_digits(text)
        game.move_to(*layout.park_point())
        time.sleep(0.3)
        lines.append(f"- 已在己方银两框填入 {text}（为让确认框可用）")

    def clear_own_silver() -> None:
        r = layout.silver_rect("own")
        game.click(r.x + r.w - 6, r.y + r.h // 2)
        time.sleep(0.2)
        game.press_backspaces(8)
        game.move_to(*layout.park_point())
        time.sleep(0.3)
        lines.append("- 已清空己方银两框")

    fill_own_silver("1")

    # Leave the silver edit box before the confirm phase: while it has keyboard focus the game can
    # consume the first click elsewhere as "leave the box" instead of toggling the checkbox.
    if game.window_ok():
        game.click(*layout.neutral_point())
        time.sleep(0.15)
        game.move_to(*layout.park_point())
        time.sleep(0.15)
        lines.append("- 已在交易框内的中性位置点击一次，让银两输入框失去焦点")

    _, f = do("3-confirm", layout.checkbox_rect("own", "items"), "己方确认框",
              checkbox_is("checked"), checkbox_precheck("checked"),
              radius=CHECKBOX_RADIUS, step=CHECKBOX_STEP, tries=CHECKBOX_TRIES,
              settle=CHECKBOX_SETTLE_S, initial_offset=CHECKBOX_INITIAL_OFFSET)
    lines.append(f"  - 勾选状态：{ui_state.checkbox_state(f, 'own', 'items')}（期望 checked）")
    _, f = do("4-unconfirm", layout.checkbox_rect("own", "items"), "己方确认框（再点一次）",
              checkbox_is("unchecked"), checkbox_precheck("unchecked"),
              radius=CHECKBOX_RADIUS, step=CHECKBOX_STEP, tries=CHECKBOX_TRIES,
              settle=CHECKBOX_SETTLE_S, initial_offset=CHECKBOX_INITIAL_OFFSET)
    lines.append(f"  - 勾选状态：{ui_state.checkbox_state(f, 'own', 'items')}（期望 unchecked）")

    clear_own_silver()

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if REPORT.exists():
        text = REPORT.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# 点击校准\n\n" + text
    REPORT.write_text(text, encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
