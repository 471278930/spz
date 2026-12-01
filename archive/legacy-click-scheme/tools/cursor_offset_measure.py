"""Measure how far the game's drawn cursor sits from the OS cursor.

Run from your own (administrator) terminal with the trade window open:

    python tools/cursor_offset_measure.py

It waits up to 60 seconds for the game window to be in front. Then it repeatedly:

  * moves the pointer to a STATIC text label in the trade window ("对方支付银两"),
  * captures the frame,
  * diffs that label area against the reference screenshot (same pixels except the
    game's cursor sprite),
  * reports the sprite's bounding box and the offset from the requested point.

It only moves the mouse; it never clicks. Results go to
docs/superpowers/cursor-offset.md and probe_out/cursor-offset-*.png.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import imaging, layout, winapi  # noqa: E402

WAIT_S = 60
REPORT = ROOT / "docs" / "superpowers" / "cursor-offset.md"
OUT = ROOT / "probe_out"
REF_PATH = ROOT / "docs" / "reference" / "screenshots" / "01-window-just-opened-empty.png"

# A static label inside the dialog: "对方支付银两" (client coordinates, from the layout notes).
LABEL = layout.Rect(118, 297, 120, 24)
POINT = (160, 310)          # inside the label


def bbox_of(mask: np.ndarray):
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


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
    ref = np.asarray(imaging.load_png(REF_PATH))
    lines = ["# 光标偏差测量", "", f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- 参照点（客户区）：({POINT[0]},{POINT[1]})，参照区域：x{LABEL.x}..{LABEL.x + LABEL.w} y{LABEL.y}..{LABEL.y + LABEL.h}"]

    samples = []
    for i in range(6):
        game.move_to(*POINT)
        time.sleep(0.35)
        frame = game.capture()
        imaging.save_png(frame, OUT / f"cursor-offset-{i}.png")
        got = frame[LABEL.y:LABEL.y + LABEL.h, LABEL.x:LABEL.x + LABEL.w]
        want = ref[LABEL.y:LABEL.y + LABEL.h, LABEL.x:LABEL.x + LABEL.w]
        mask = np.any(got != want, axis=2)
        box = bbox_of(mask)
        if box is None:
            lines.append(f"- 第 {i + 1} 次：参照区无差异（未看到光标？）")
            samples.append(None)
            continue
        bx0, by0, bx1, by1 = box
        ox = LABEL.x + bx0 - POINT[0]
        oy = LABEL.y + by0 - POINT[1]
        samples.append((ox, oy))
        lines.append(f"- 第 {i + 1} 次：光标包围盒 x{bx0}..{bx1} y{by0}..{by1}（相对参照区），"
                     f"偏差（客户区）({ox},{oy})")
        time.sleep(0.6)

    # Move around and re-measure, to see whether the offset drifts.
    for j, p in enumerate(((300, 310), (160, 360), (400, 250))):
        game.move_to(*p)
        time.sleep(0.35)
        frame = game.capture()
        got = frame[LABEL.y:LABEL.y + LABEL.h, LABEL.x:LABEL.x + LABEL.w]
        want = ref[LABEL.y:LABEL.y + LABEL.h, LABEL.x:LABEL.x + LABEL.w]
        # Only meaningful when the pointer is back over the label; use the park-style check instead.
        game.move_to(*POINT)
        time.sleep(0.35)
        frame = game.capture()
        got = frame[LABEL.y:LABEL.y + LABEL.h, LABEL.x:LABEL.x + LABEL.w]
        mask = np.any(got != want, axis=2)
        box = bbox_of(mask)
        if box is None:
            lines.append(f"- 移动经过 ({p[0]},{p[1]}) 后：无差异")
            continue
        bx0, by0, bx1, by1 = box
        ox = LABEL.x + bx0 - POINT[0]
        oy = LABEL.y + by0 - POINT[1]
        lines.append(f"- 移动经过 ({p[0]},{p[1]}) 后回到参照点：偏差 ({ox},{oy})")

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if REPORT.exists():
        text = REPORT.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# 光标偏差测量\n\n" + text
    REPORT.write_text(text, encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
