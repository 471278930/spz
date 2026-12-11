"""SPIKE (throwaway diagnostic, MOVE-ONLY): what does the game's cursor look like over each control?

Run from your own (administrator) terminal with the trade window open on the 物品 view:

    python tools/aim_hover_probe.py

tools/aim_check.py found the cursor sprite everywhere except over the own silver box.  This tool
never clicks and never types: it only moves the pointer onto each control (the way an aim does),
waits, captures, and reports for every hover

  * the best raw template score inside the aim window (the finder accepts <= 0.10) and where,
  * what really changed on screen around the pointer compared with a parked reference (the bounding
    box of the changed pixels is the sprite, whatever shape it has),

and saves a 4x zoom of the area next to the parked reference to probe_out/aimhover-*.png.  The
controls: the 召唤兽 tab (a place the finder works, for comparison), the neutral strip, the own silver
box (twice), the own confirm box, and the 交易 / 取消 buttons (hovered only, never pressed).

Results go to docs/superpowers/aim-hover-probe.md.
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
from mhxy_trade.aiming import MATCH_MAX, SpriteFinder, aim_roi  # noqa: E402
from mhxy_trade.model import Rect  # noqa: E402

WAIT_S = 60
REPORT = ROOT / "docs" / "superpowers" / "aim-hover-probe.md"
OUT = ROOT / "probe_out"
DWELL_S = 0.5
HOVERS_PER_CONTROL = 2
CROP = 64          # half-size of the saved zoom around the pointer
DIFF_PAD = 70      # changed pixels are collected this far around the pointer
DIFF_MIN = 12      # per-channel difference that counts as changed


def controls() -> list[tuple[str, tuple[int, int]]]:
    silver = layout.silver_rect("own")
    return [
        ("召唤兽标签", layout.tab_rect("summons").center()),
        ("中性点", layout.neutral_rect().center()),
        ("己方银两框(中)", silver.center()),
        ("己方银两框(左)", (silver.x + 12, silver.y + silver.h // 2)),
        ("己方确认框", layout.checkbox_rect("own", "items").center()),
        ("交易按钮", layout.trade_button_rect().center()),
        ("取消按钮", layout.cancel_button_rect().center()),
    ]


def raw_best(finder: SpriteFinder, frame: np.ndarray, roi: Rect) -> tuple[float, tuple[int, int]]:
    """Best masked score in ``roi`` ignoring the finder's threshold (a throwaway peek at its internals)."""
    template, mask = finder._template, finder._mask
    th, tw = template.shape[:2]
    x0, y0 = max(0, roi.x), max(0, roi.y)
    x1, y1 = min(frame.shape[1], roi.x + roi.w), min(frame.shape[0], roi.y + roi.h)
    scores = cv2.matchTemplate(np.ascontiguousarray(frame[y0:y1, x0:x1]), template,
                               cv2.TM_SQDIFF_NORMED, mask=mask)
    scores = np.nan_to_num(scores, nan=1.0, posinf=1.0, neginf=1.0)
    best, _, (bx, by), _ = cv2.minMaxLoc(scores)
    return float(best), (x0 + bx, y0 + by)


def changed_box(frame: np.ndarray, ref: np.ndarray, around: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """Bounding box (x, y, w, h) of the pixels that differ from ``ref`` near ``around``."""
    h, w = frame.shape[:2]
    x0, y0 = max(0, around[0] - DIFF_PAD), max(0, around[1] - DIFF_PAD)
    x1, y1 = min(w, around[0] + DIFF_PAD), min(h, around[1] + DIFF_PAD)
    diff = np.abs(frame[y0:y1, x0:x1].astype(int) - ref[y0:y1, x0:x1].astype(int)).max(axis=2) >= DIFF_MIN
    ys, xs = np.nonzero(diff)
    if len(xs) == 0:
        return None
    return (x0 + int(xs.min()), y0 + int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))


def zoom_pair(frame: np.ndarray, ref: np.ndarray, centre: tuple[int, int]) -> np.ndarray:
    h, w = frame.shape[:2]
    x0, y0 = max(0, min(w - 2 * CROP, centre[0] - CROP)), max(0, min(h - 2 * CROP, centre[1] - CROP))
    tiles = [np.kron(img[y0:y0 + 2 * CROP, x0:x0 + 2 * CROP], np.ones((4, 4, 1), np.uint8))
             for img in (ref, frame)]
    return np.concatenate([tiles[0], np.full((tiles[0].shape[0], 8, 3), 255, np.uint8), tiles[1]], axis=1)


def main() -> int:
    wins = [w for w in winapi.find_game_windows() if w.client.w > 500]
    if not wins:
        print("没有找到游戏窗口。")
        return 2
    win = wins[0]
    game = winapi.LiveGame(win)
    try:
        winapi.check_input_elevation(win.pid)
    except winapi.ElevationMismatch as exc:
        print(str(exc))
        return 2
    print(f"请打开交易窗口（物品视图），并在 {WAIT_S} 秒内点击游戏窗口，让它到最前……")
    sys.stdout.flush()
    if not winapi.wait_for_foreground(game, WAIT_S):
        print("游戏窗口没有到最前，退出。")
        return 2

    OUT.mkdir(exist_ok=True)
    finder = SpriteFinder.from_assets()
    lines = ["## " + time.strftime("%Y-%m-%d %H:%M:%S"), f"- 匹配阈值 MATCH_MAX = {MATCH_MAX}"]

    def park_and_capture() -> np.ndarray | None:
        if not game.window_ok():
            return None
        game.move_to(*layout.park_point())
        time.sleep(DWELL_S)
        frame = game.capture()
        return frame if ui_state.trade_window_present(frame) else None

    ref = park_and_capture()
    if ref is None:
        print("看不到交易窗口。请先打开交易窗口再运行。")
        return 2
    for name, (cx, cy) in controls():
        for n in range(1, HOVERS_PER_CONTROL + 1):
            ref = park_and_capture()
            if ref is None:
                lines.append(f"- {name} #{n}：交易窗口不在了，跳过")
                continue
            game.move_path_to(cx, cy)
            time.sleep(DWELL_S)
            frame = game.capture()
            pointer = game.pointer_client()
            score, where = raw_best(finder, frame, aim_roi(Rect(cx, cy, 1, 1)))
            found = finder.find(frame, aim_roi(Rect(cx, cy, 1, 1)))
            box = changed_box(frame, ref, pointer)
            verdict = f"认出，尖端 ({found[0]},{found[1]})" if found else "**没认出**"
            lines.append(
                f"- {name} #{n}：系统指针 {pointer}；{verdict}；最佳得分 {score:.3f} 在 {where}"
                f"（尖端-指针 ({where[0] - pointer[0]:+d},{where[1] - pointer[1]:+d})）；"
                f"屏幕上变化的区域 {box}")
            imaging.save_png(zoom_pair(frame, ref, pointer), OUT / f"aimhover-{name}-{n}.png")
    game.move_to(*layout.park_point())

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if REPORT.exists():
        text = REPORT.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# 光标图标悬停探测（只移动、不点击）\n\n" + text
    REPORT.write_text(text, encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
