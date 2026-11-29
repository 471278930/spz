"""Find where a click actually toggles the own-side confirm box.

Run from your own (administrator) terminal with the trade window open:

    python tools/checkbox_probe.py

It waits up to 60 seconds for the game window to be in front, fills the own silver box
with 1 (the confirm box may be disabled when our side pays nothing), clicks a neutral
point inside the dialog to leave the edit box, then searches the production way: the
shared verified-click helper alternates SendInput and SetCursorPos + mouse_event, at most
30 attempts per region on a 2 px spiral out to 12 px, always parking the pointer and
reading the checkbox after every click.  The first click is shifted (2, 2) down-right, exactly
like production, because live attempts land 1–2 px up-left of the requested point.  It tries
the confirm box first and, if that fails, the “确认” caption below it.

Results go to docs/superpowers/checkbox-probe.md.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import clicking, imaging, layout, ui_state, winapi  # noqa: E402
from mhxy_trade.runner import (CHECKBOX_CLICK_ATTEMPTS, CHECKBOX_CLICK_INITIAL_OFFSET,  # noqa: E402
                               CHECKBOX_CLICK_SETTLE_S, CHECKBOX_SEARCH_RADIUS,
                               CHECKBOX_SEARCH_STEP)

WAIT_S = 60
REPORT = ROOT / "docs" / "superpowers" / "checkbox-probe.md"
OUT = ROOT / "probe_out"
# The production checkbox budget (imported, so the probe can never drift): fine 2 px spiral out to
# 12 px, alternating input methods, at most 30 clicks per region with the fast retry settle.
ATTEMPTS = CHECKBOX_CLICK_ATTEMPTS
STEP = CHECKBOX_SEARCH_STEP
RADIUS = CHECKBOX_SEARCH_RADIUS
SETTLE_S = CHECKBOX_CLICK_SETTLE_S
# The same down-right first-click compensation production sends to this box.
INITIAL_OFFSET = CHECKBOX_CLICK_INITIAL_OFFSET


class _RealClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def main() -> int:
    wins = [w for w in winapi.find_game_windows() if w.client.w > 500]
    if not wins:
        print("没有找到游戏窗口。")
        return 2
    win = wins[0]
    game = winapi.LiveGame(win)
    winapi.check_input_elevation(win.pid)
    print(f"窗口 {hex(win.hwnd)} 客户区 屏幕原点=({win.client.x},{win.client.y})")
    print(f"请在 {WAIT_S} 秒内点击游戏窗口，让它到最前……")
    sys.stdout.flush()
    if not winapi.wait_for_foreground(game, WAIT_S):
        print("游戏窗口没有到最前，退出。")
        return 2

    OUT.mkdir(exist_ok=True)
    clock = _RealClock()
    lines = ["# 确认框点击探测", "", f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- 客户区屏幕原点：({win.client.x},{win.client.y})"]

    def state() -> str:
        """Park, then read the checkbox (the game paints its own pointer, so never read under it)."""
        game.move_to(*layout.park_point())
        time.sleep(SETTLE_S)
        return ui_state.checkbox_state(game.capture(), "own", "items")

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

    def checked(frame) -> bool:
        return ui_state.checkbox_state(frame, "own", "items") == "checked"

    def precheck(frame) -> str:
        current = ui_state.checkbox_state(frame, "own", "items")
        if current == "checked":
            return "done"
        if current == "unchecked":
            return "proceed"
        return "blocked"

    # Fill 1 so the confirm box is available, then leave the edit box: while it keeps keyboard
    # focus the game can consume the first click elsewhere as "leave the box".
    r = layout.silver_rect("own")
    game.click(r.x + r.w - 6, r.y + r.h // 2)
    time.sleep(0.2)
    game.press_backspaces(8)
    time.sleep(0.1)
    game.type_digits("1")
    if game.window_ok():
        game.click(*layout.neutral_point())
        time.sleep(SETTLE_S)
        game.move_to(*layout.park_point())
        time.sleep(SETTLE_S)
    lines.append(f"- 己方银两已填入 1 并点击中性位置；当前确认状态：{state()}")

    box = layout.checkbox_rect("own", "items")
    cx, cy = box.center()
    label_cx, label_cy = cx, box.y + box.h + 10

    found = None
    for name, (bx, by) in (("确认框", (cx, cy)), ("「确认」文字下方", (label_cx, label_cy))):
        attempts: list[tuple[tuple[int, int], bool, str]] = []
        ok = clicking.click_verified(game, bx, by, verify=checked, settle=SETTLE_S, clock=clock,
                                    radius=RADIUS, tries=ATTEMPTS, step=STEP,
                                    initial_offset=INITIAL_OFFSET,
                                    click=click, click_alt=click_alt, capture=capture,
                                    park=park, move=move, precheck=precheck,
                                    record=lambda offset, hit, method: attempts.append(
                                        (offset, hit, method)))
        if ok:
            hit = next((attempt for attempt in attempts if attempt[1]), None)
            if hit is None:
                found = (name, bx, by)
                lines.append(f"- {name}：无需点击（已是勾选状态）")
            else:
                offset, _, method = hit
                found = (name, bx + offset[0], by + offset[1])
                lines.append(f"- 在{name}偏移 ({offset[0]:+d},{offset[1]:+d}) 用 {method}"
                             f" 点击后：已勾选")
            break
        lines.append(f"- 围绕{name}的 {RADIUS}px 范围内（{len(attempts)} 次尝试）均未勾上")

    if found:
        name, x, y = found
        # Try to uncheck at the same place, again reading only after parking.
        if game.window_ok():
            game.click(x, y)
            time.sleep(SETTLE_S)
        lines.append(f"- 同位再点一次后状态：{state()}")
        imaging.save_png(game.capture(), OUT / "checkbox-probe-checked.png")
    else:
        imaging.save_png(game.capture(), OUT / "checkbox-probe-failed.png")

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if REPORT.exists():
        text = REPORT.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# 确认框点击探测\n\n" + text
    REPORT.write_text(text, encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
