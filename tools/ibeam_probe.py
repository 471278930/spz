"""SPIKE (throwaway diagnostic, MOVE-ONLY): where is the I-beam cursor's hot spot?

Run from your own (administrator) terminal with the trade window open on the 物品 view:

    python tools/ibeam_probe.py

Over the own silver box the game swaps its arrow cursor for an I-beam (tools/aim_hover_probe.py), so the
arrow template finds nothing there.  The game decides where the mouse is from the *arrow's* tip (the click
hot spot, proven by tools/cursor_hotspot_probe.py).  What is the I-beam's hot spot relative to the I-beam
picture?  This tool never clicks and never types.  Each trial:

  1. parks, then closed-loop aims the ARROW's tip onto a staging point just left of the silver box
     (outside it, so the cursor is still an arrow; the production aim, +-1 px);
  2. moves the OS pointer a short way to the right, so that the game's position (the tip plus the same
     move; the offset only re-randomizes on long moves) ends up well inside the box, where the cursor
     becomes an I-beam;
  3. finds the I-beam in a fresh frame (masked template match) and records where the game's position
     was relative to the I-beam's top-left corner.

If the hot spot is a fixed point of the I-beam picture the recorded values agree from trial to trial
(and the two move lengths agree too, which also shows the offset really survives a move of that length).
Results go to docs/superpowers/ibeam-probe.md.
"""
from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import layout, ui_state, winapi  # noqa: E402
from mhxy_trade.aiming import OUTCOME_AIMED, SpriteFinder, aim, aim_roi  # noqa: E402
from mhxy_trade.assets import load_assets  # noqa: E402
from mhxy_trade.model import Rect  # noqa: E402

WAIT_S = 60
REPORT = ROOT / "docs" / "superpowers" / "ibeam-probe.md"
DWELL_S = 0.5
# (how far left of the box the arrow tip is staged, how far the pointer is then moved right)
TRIAL_KINDS = ((8, 24), (24, 40))
TRIALS_PER_KIND = 6
ROI_PAD = 90
# The I-beam's cyan pixels are opaque, so a real one matches them exactly: score = mean squared colour
# difference over those 30 pixels (0 for the real thing; the best false match in the reference screenshots is >3000).
IBEAM_MAX = 300.0


class _RealClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def find_ibeam(frame: np.ndarray, around: tuple[int, int]) -> tuple[float, tuple[int, int]] | None:
    """Best masked match of the I-beam near ``around``: (score, top-left), or None if nothing is close."""
    assets = load_assets()
    template = np.ascontiguousarray(assets.cursor_ibeam)
    mask = (assets.cursor_ibeam_mask > 0).astype(np.float32)
    x0, y0 = max(0, around[0] - ROI_PAD), max(0, around[1] - ROI_PAD)
    x1, y1 = min(frame.shape[1], around[0] + ROI_PAD), min(frame.shape[0], around[1] + ROI_PAD)
    scores = cv2.matchTemplate(np.ascontiguousarray(frame[y0:y1, x0:x1]), template,
                               cv2.TM_SQDIFF, mask=mask) / float(mask[:, :, 0].sum())
    scores = np.nan_to_num(scores, nan=1e9, posinf=1e9, neginf=1e9)
    best, _, (bx, by), _ = cv2.minMaxLoc(scores)
    return (float(best), (x0 + bx, y0 + by)) if best <= IBEAM_MAX else None


def summarize(hotspots: list[tuple[int, int]]) -> list[str]:
    """Lines describing how consistent the recorded hot spots are (pure)."""
    if not hotspots:
        return ["- 没有任何有效试验"]
    counts = Counter(hotspots)
    (mode, n), = counts.most_common(1)
    xs, ys = [h[0] for h in hotspots], [h[1] for h in hotspots]
    spread = (max(xs) - min(xs), max(ys) - min(ys))
    lines = [f"- 共 {len(hotspots)} 次有效试验；最常见的热点（相对 I 形光标左上角）= {mode}，出现 {n} 次",
             f"- 各次取值的跨度 = ({spread[0]},{spread[1]}) 像素；分布：" +
             "、".join(f"{h}×{c}" for h, c in sorted(counts.items()))]
    if spread[0] <= 1 and spread[1] <= 1:
        lines.append(f"- 结论：热点固定，可取 {mode}（跨度 ≤ 1 像素）")
    else:
        lines.append("- 结论：**热点不固定**（跨度大于 1 像素）：要么平移后偏移变了，要么热点不是图片上的固定点，需要再查")
    return lines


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

    clock = _RealClock()
    arrow = SpriteFinder.from_assets()
    box = layout.silver_rect("own")
    cy = box.y + box.h // 2
    lines = ["## " + time.strftime("%Y-%m-%d %H:%M:%S"),
             f"- 己方银两框 {box}；每种试验 {TRIALS_PER_KIND} 次（箭头先瞄到框左侧 lead 像素处，再把指针右移 D 像素）"]

    def capture():
        if not game.window_ok():
            return None
        frame = game.capture()
        return frame if ui_state.trade_window_present(frame) else None

    def move(x: int, y: int) -> bool:
        if not game.window_ok():
            return False
        game.move_path_to(x, y)
        return True

    hotspots: list[tuple[int, int]] = []
    skipped = 0
    try:
        for lead, step in TRIAL_KINDS:
            kind: list[tuple[int, int]] = []
            for n in range(1, TRIALS_PER_KIND + 1):
                if capture() is None:
                    print("看不到交易窗口，停止。")
                    lines.append("- 交易窗口不在了，提前结束")
                    raise StopIteration
                game.move_to(*layout.park_point())
                time.sleep(DWELL_S)
                stage = (box.x - lead, cy)
                if not move(*stage):
                    raise StopIteration
                time.sleep(DWELL_S)
                result = aim(Rect(stage[0] - 4, stage[1] - 4, 9, 9), finder=arrow, capture=capture,
                             pointer=game.pointer_client, move=move, sleep=clock.sleep)
                if result.outcome != OUTCOME_AIMED:
                    skipped += 1
                    lines.append(f"- lead={lead} D={step} #{n}：箭头没有瞄准（{result.outcome}），跳过")
                    continue
                tip0, pointer0 = result.tip, result.pointer
                if not move(pointer0[0] + step, pointer0[1]):
                    raise StopIteration
                time.sleep(DWELL_S)
                frame = capture()
                if frame is None:
                    skipped += 1
                    continue
                pointer1 = game.pointer_client()
                game_pos = (tip0[0] + pointer1[0] - pointer0[0], tip0[1] + pointer1[1] - pointer0[1])
                hit = find_ibeam(frame, pointer1)
                arrow_hit = arrow.find(frame, aim_roi(Rect(pointer1[0], pointer1[1], 1, 1)))
                if hit is None:
                    skipped += 1
                    lines.append(f"- lead={lead} D={step} #{n}：移进框内后没认出 I 形光标"
                                 f"（箭头{'还在' if arrow_hit else '也不在'}），推算的游戏位置 {game_pos}，"
                                 f"是否在框内 {box.x <= game_pos[0] < box.x + box.w and box.y <= game_pos[1] < box.y + box.h}")
                    continue
                score, topleft = hit
                hotspot = (game_pos[0] - topleft[0], game_pos[1] - topleft[1])
                hotspots.append(hotspot)
                kind.append(hotspot)
                lines.append(f"- lead={lead} D={step} #{n}：箭头尖端 {tip0}，指针 {pointer0}→{pointer1}，推算游戏位置 {game_pos}；"
                             f"I 形光标左上角 {topleft}（得分 {score:.0f}）→ 热点 {hotspot}")
            if kind:
                lines.append(f"  - lead={lead} D={step} 小结：{sorted(set(kind))}")
    except StopIteration:
        pass
    finally:
        if game.window_ok():
            game.move_to(*layout.park_point())

    lines.append(f"- 跳过 {skipped} 次")
    lines += summarize(hotspots)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if REPORT.exists():
        text = REPORT.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# I 形光标热点探测（只移动、不点击）\n\n" + text
    REPORT.write_text(text, encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
