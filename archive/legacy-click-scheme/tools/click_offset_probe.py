"""Find how far the game warps synthetic clicks, using a safe target.

Run from your own (administrator) terminal with the trade window open:

    python tools/click_offset_probe.py

It waits up to 60 seconds for the game window to be in front. Then, on the "召唤兽"
view tab only (never 交易/取消), it clicks at the tab centre plus an offset from a
2-px spiral (starting up-right, out to 16 px), checking after each attempt whether the
view actually switched. The first offset that works is reported and saved to
docs/superpowers/click-offset.md. After a success it clicks "物品" with the same
offset to switch back.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import imaging, layout, ui_state, winapi  # noqa: E402

WAIT_S = 60
REPORT = ROOT / "docs" / "superpowers" / "click-offset.md"
OUT = ROOT / "probe_out"


def view(frame) -> str:
    try:
        return ui_state.detect_view(frame)
    except Exception:  # noqa: BLE001
        return "unknown"


def spiral(radius: int, step: int = 4):
    """Grid steps of `step` px out to `radius`, ordered by distance (origin first)."""
    pts = []
    for dx in range(-radius, radius + 1, step):
        for dy in range(-radius, radius + 1, step):
            pts.append((dx, dy))
    pts.sort(key=lambda d: (d[0] ** 2 + d[1] ** 2, -d[0], d[1]))
    return pts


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
    base = game.capture()
    imaging.save_png(base, OUT / "offset-base.png")
    if view(base) != "items":
        print(f"当前不是物品视图（{view(base)}），请先切到物品视图再试。")
        return 2

    cx, cy = layout.tab_rect("summons").center()
    found = None
    lines = ["# 点击偏移探测", "", f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- 客户区屏幕原点：({win.client.x},{win.client.y})",
             f"- 召唤兽标签中心：客户区 ({cx},{cy}) → 屏幕 ({win.client.x + cx},{win.client.y + cy})"]
    for (dx, dy) in spiral(24, 4):
        try:
            game.click(cx + dx, cy + dy)
        except Exception as exc:  # noqa: BLE001
            lines.append(f"- 点击偏移 ({dx},{dy})：失败 {type(exc).__name__}: {exc}")
            break
        time.sleep(0.3)
        frame = game.capture()
        v = view(frame)
        lines.append(f"- 点击偏移 ({dx},{dy})：视图 {v}")
        if v == "summons":
            found = (dx, dy)
            break
    if found is None:
        lines.append("- 未找到生效的偏移（16px 内）。")
    else:
        lines.append(f"- 生效偏移（客户区）：{found}；屏幕补偿：客户区点击点加 {found}")
        time.sleep(0.2)
        game.click(layout.tab_rect("items").center()[0] + found[0],
                   layout.tab_rect("items").center()[1] + found[1])
        time.sleep(0.6)
        lines.append(f"- 用同一偏移点回物品：视图 {view(game.capture())}")
    imaging.save_png(game.capture(), OUT / "offset-end.png")

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if REPORT.exists():
        text = REPORT.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# 点击偏移探测\n\n" + text
    REPORT.write_text(text, encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
