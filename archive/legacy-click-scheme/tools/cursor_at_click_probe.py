"""Where does the game think the cursor is at the moment of a click?

Run from your own (administrator) terminal with the trade window open:

    python tools/cursor_at_click_probe.py

For each of a few click points near the own-side confirm box it:
  * fills the own silver box with 1 (the confirm box needs an amount) and clicks a
    neutral spot to leave the edit box;
  * clicks the point with SendInput;
  * captures immediately, without moving the pointer;
  * finds the game's own cursor sprite (docs/reference/cursor-wand.png) by template
    matching and reports where it sat relative to the requested point;
  * parks, then reads the confirm box state.

The sprite's art offset was measured once at the "召唤兽" tab: with the desktop pointer
at client (512,117) the wand's top-left was at (492,111), i.e. art offset (-20,-6).

Results go to docs/superpowers/cursor-at-click.md.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import imaging, layout, ui_state, winapi  # noqa: E402

WAIT_S = 60
REPORT = ROOT / "docs" / "superpowers" / "cursor-at-click.md"
TEMPLATE = ROOT / "docs" / "reference" / "cursor-wand.png"
ART_OFFSET = (-22, -8)      # template top-left relative to the desktop pointer (measured on the tab screenshot)
OUT = ROOT / "probe_out"


def locate(frame: np.ndarray, template: np.ndarray) -> tuple[tuple[int, int], float] | None:
    res = cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    if score < 0.55:
        return None
    return loc, float(score)


def main() -> int:
    wins = [w for w in winapi.find_game_windows() if w.client.w > 500]
    if not wins:
        print("没有找到游戏窗口。")
        return 2
    win = wins[0]
    game = winapi.LiveGame(win)
    winapi.check_input_elevation(win.pid)
    print(f"窗口 {hex(win.hwnd)} 客户区屏幕原点=({win.client.x},{win.client.y})")
    print(f"请在 {WAIT_S} 秒内点击游戏窗口，让它到最前……")
    sys.stdout.flush()
    if not winapi.wait_for_foreground(game, WAIT_S):
        print("游戏窗口没有到最前，退出。")
        return 2

    OUT.mkdir(exist_ok=True)
    template = np.asarray(imaging.load_png(TEMPLATE))
    lines = ["# 点击瞬间的光标位置", "", f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- 客户区屏幕原点：({win.client.x},{win.client.y})",
             f"- 模板：{TEMPLATE.name}，物体偏移（相对桌面指针）：{ART_OFFSET}"]

    r = layout.silver_rect("own")
    game.click(r.x + r.w - 6, r.y + r.h // 2)
    time.sleep(0.2)
    game.press_backspaces(8)
    time.sleep(0.1)
    game.type_digits("1")
    game.click(*layout.neutral_point())
    time.sleep(0.3)
    lines.append(f"- 已填入 1 并点中性位置；当前确认状态：{ui_state.checkbox_state(game.capture(), 'own', 'items')}")

    box = layout.checkbox_rect("own", "items")
    cx, cy = box.center()
    points = [(cx, cy), (cx - 4, cy), (cx + 4, cy), (cx, cy - 4), (cx, cy + 4), (cx, cy + 12)]
    for (x, y) in points:
        game.move_to(x, y)
        time.sleep(0.15)
        # A fresh move to the same point right before the click, as production does.
        game.click(x, y)
        frame = game.capture()              # no parking: we want the sprite where it was
        imaging.save_png(frame, OUT / f"cursor-at-click-{x}-{y}.png")
        hit = locate(np.ascontiguousarray(frame), template)
        expected = (x + ART_OFFSET[0], y + ART_OFFSET[1])
        if hit is None:
            lines.append(f"- 点击 ({x},{y})：未找到游戏光标（预期左上角 {expected}）")
        else:
            (lx, ly), score = hit
            dx, dy = lx - expected[0], ly - expected[1]
            lines.append(f"- 点击 ({x},{y})：光标左上角 ({lx},{ly}) 置信度 {score:.2f}，"
                         f"相对预期偏移 ({dx:+d},{dy:+d})")
        game.move_to(*layout.park_point())
        time.sleep(0.25)
        state = ui_state.checkbox_state(game.capture(), "own", "items")
        lines.append(f"  - 移开后确认状态：{state}")
        time.sleep(0.2)

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if REPORT.exists():
        text = REPORT.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# 点击瞬间的光标位置\n\n" + text
    REPORT.write_text(text, encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
