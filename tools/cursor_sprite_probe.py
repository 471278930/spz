"""SPIKE (throwaway diagnostic, move-only): where does the game draw its own cursor sprite?

Run from your own (administrator) terminal with the trade window open:

    python tools/cursor_sprite_probe.py

It never clicks.  It moves the pointer, captures the frame, and finds the game's cursor sprite by
differencing the frame against a reference captured with the pointer parked on open ground (the
dialog is static, so whatever changed around the pointer is the sprite).  From that it reports the
offset between the sprite's tip (its top-left corner, an assumption to verify later) and the real
OS pointer, and checks four things:

  A. Is the offset constant across places, and does it depend on where the pointer came from?
  B. Does the game see SetCursorPos moves (the channel the removed `click_alt` used) as well as SendInput moves?
  C. Does an unseen SetCursorPos jump change the offset of later SendInput moves (a game that
     integrates relative deltas would drift)?
  D. Does the offset drift while the pointer sits still?

Results go to docs/superpowers/cursor-sprite-probe.md; the first clean sprite crop and its mask go
to probe_out/ so a later closed-loop click can use them as a template.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import imaging, layout, ui_state, winapi  # noqa: E402

WAIT_S = 60
REPORT = ROOT / "docs" / "superpowers" / "cursor-sprite-probe.md"
OUT = ROOT / "probe_out"
HALF = 70            # search window half-size around the commanded point
THRESH = 28          # per-channel difference that counts as "changed"
MIN_PIXELS = 12
DWELL_S = 0.4


@dataclass(frozen=True)
class Comp:
    bbox: tuple[int, int, int, int]   # x0, y0, x1, y1 inclusive, frame coordinates
    pixels: int

    @property
    def size(self) -> tuple[int, int]:
        return self.bbox[2] - self.bbox[0] + 1, self.bbox[3] - self.bbox[1] + 1


def plausible(c: Comp) -> bool:
    w, h = c.size
    return 16 <= w <= 30 and 16 <= h <= 30


def find_sprite(frame: np.ndarray, ref: np.ndarray, around: tuple[int, int],
                half: int = HALF) -> list[Comp]:
    """Changed-pixel components around ``around`` (frame vs reference): sprite-sized ones first, then by size."""
    h, w = frame.shape[:2]
    x0, y0 = max(0, around[0] - half), max(0, around[1] - half)
    x1, y1 = min(w, around[0] + half + 1), min(h, around[1] + half + 1)
    a = frame[y0:y1, x0:x1].astype(np.int16)
    b = ref[y0:y1, x0:x1].astype(np.int16)
    mask = (np.abs(a - b).max(axis=2) > THRESH).astype(np.uint8)
    if not mask.any():
        return []
    grown = cv2.dilate(mask, np.ones((3, 3), np.uint8))
    n, labels, _, _ = cv2.connectedComponentsWithStats(grown, connectivity=8)
    comps = []
    for k in range(1, n):
        sel = (labels == k) & (mask > 0)
        count = int(sel.sum())
        if count < MIN_PIXELS:
            continue
        ys, xs = np.nonzero(sel)
        comps.append(Comp((int(xs.min()) + x0, int(ys.min()) + y0, int(xs.max()) + x0, int(ys.max()) + y0), count))
    comps.sort(key=lambda c: (not plausible(c), -c.pixels))
    return comps


class Probe:
    def __init__(self, game: winapi.LiveGame):
        self.game = game
        self.ref: np.ndarray | None = None
        self.lines: list[str] = []
        self.saved_template = False

    def log(self, text: str) -> None:
        self.lines.append(text)
        print(text)
        sys.stdout.flush()

    # --- moves -------------------------------------------------------------------------------
    def park(self) -> None:
        self.game.move_to(*layout.park_point())
        time.sleep(0.5)

    def fresh_ref(self) -> None:
        self.park()
        self.ref = np.ascontiguousarray(self.game.capture())

    def send_to(self, p: tuple[int, int]) -> None:
        self.game.move_path_to(*p)

    def setcursor_to(self, p: tuple[int, int]) -> None:
        self.game._require_ready()
        c = self.game._client()
        self.game._travel_to((c.x + p[0], c.y + p[1]), c, setcursor=True)

    # --- measurement ---------------------------------------------------------------------------
    def measure(self, label: str, cmd: tuple[int, int]) -> tuple[int, int] | None:
        """Wait for the sprite to settle, then log tip - OS pointer.  Returns that offset."""
        assert self.ref is not None
        c = self.game._client()
        last, comps, frame = None, [], None
        stable = False
        for _ in range(4):
            time.sleep(DWELL_S if last is None else 0.2)
            frame = np.ascontiguousarray(self.game.capture())
            comps = find_sprite(frame, self.ref, cmd)
            box = comps[0].bbox if comps else None
            if box is not None and box == last:
                stable = True
                break
            last = box
        os_pos = winapi._get_cursor_pos()
        os_client = (os_pos[0] - c.x, os_pos[1] - c.y) if os_pos else None
        if not comps:
            self.log(f"- {label}：指令 {cmd}，系统指针 {os_client}，没有看到精灵")
            return None
        top = comps[0]
        w, h = top.size
        tip = (top.bbox[0], top.bbox[1])
        ref_pt = os_client or cmd
        off = (tip[0] - ref_pt[0], tip[1] - ref_pt[1])
        flags = ("" if stable else "；不稳定") + ("" if plausible(top) else "；尺寸不像精灵") \
            + (f"；另有 {len(comps) - 1} 块变化" if len(comps) > 1 else "")
        self.log(f"- {label}：指令 {cmd}，系统指针 {os_client}，精灵 {top.bbox}（{w}×{h}，{top.pixels}px），"
                 f"尖端−系统指针 ({off[0]:+d},{off[1]:+d}){flags}")
        if plausible(top) and stable and not self.saved_template and frame is not None:
            x0, y0, x1, y1 = top.bbox
            OUT.mkdir(exist_ok=True)
            imaging.save_png(np.ascontiguousarray(frame[y0:y1 + 1, x0:x1 + 1]), OUT / "sprite-template.png")
            m = (np.abs(frame[y0:y1 + 1, x0:x1 + 1].astype(np.int16)
                        - self.ref[y0:y1 + 1, x0:x1 + 1].astype(np.int16)).max(axis=2) > THRESH)
            imaging.save_png(np.repeat((m.astype(np.uint8) * 255)[:, :, None], 3, axis=2), OUT / "sprite-mask.png")
            self.saved_template = True
        return off

    # --- experiments -----------------------------------------------------------------------------
    def run(self) -> None:
        pts = [("确认框", layout.checkbox_rect("own", "items").center()),
               ("召唤兽标签", layout.tab_rect("summons").center()),
               ("对方银两标签", (160, 310)),
               ("中性点", layout.neutral_rect().center()),
               ("格子区", (420, 260)),
               ("左侧空白", (200, 200))]

        self.log("## A. SendInput 移动：每次都从停放点出发")
        a_off: dict[str, tuple[int, int] | None] = {}
        for name, p in pts:
            self.fresh_ref()
            self.send_to(p)
            a_off[name] = self.measure(name, p)

        self.log("## A2. SendInput 移动：不停放，从上一个点直接过去（倒序）")
        self.fresh_ref()
        for name, p in reversed(pts):
            self.send_to(p)
            off = self.measure(f"{name}（来自上一点）", p)
            prev = a_off.get(name)
            if off and prev:
                self.log(f"  - 与 A 的差：({off[0] - prev[0]:+d},{off[1] - prev[1]:+d})")

        self.log("## B. SetCursorPos 移动（已移除的 click_alt 用过的通道）：每次从停放点出发")
        for name, p in pts[:3]:
            self.fresh_ref()
            self.setcursor_to(p)
            off = self.measure(f"{name}（SetCursorPos）", p)
            prev = a_off.get(name)
            if off and prev:
                self.log(f"  - 与 A 的差：({off[0] - prev[0]:+d},{off[1] - prev[1]:+d})")

        self.log("## C. 历史依赖：SetCursorPos 跳一下以后，再用 SendInput 回到原点")
        p0, q = pts[0][1], (420, 260)
        for tag, hop in (("对照（全程 SendInput）", self.send_to), ("中间用 SetCursorPos", self.setcursor_to)):
            self.fresh_ref()
            self.send_to(p0)
            base = self.measure(f"{tag}：起点", p0)
            hop(q)
            self.measure(f"{tag}：跳到 {q}", q)
            self.send_to(p0)
            back = self.measure(f"{tag}：回到起点", p0)
            if base and back:
                self.log(f"  - 回到起点相对起点的变化：({back[0] - base[0]:+d},{back[1] - base[1]:+d})")

        self.log("## D. 静止漂移：指针不动，隔几秒再量")
        self.fresh_ref()
        self.send_to(p0)
        self.measure("t=0 秒", p0)
        time.sleep(3)
        self.measure("t≈3 秒", p0)
        time.sleep(5)
        self.measure("t≈8 秒", p0)

        # Was the background really static?  Park again and compare against the first reference.
        first_ref = self.ref
        self.fresh_ref()
        assert first_ref is not None and self.ref is not None
        changed = int((np.abs(first_ref.astype(np.int16) - self.ref.astype(np.int16)).max(axis=2) > THRESH).sum())
        self.log(f"- 背景稳定性：最后一次与上一次停放帧整帧变化 {changed} 个像素（越小越可信）")
        self.park()


def main() -> int:
    wins = [w for w in winapi.find_game_windows() if w.client.w > 500]
    if not wins:
        print("没有找到游戏窗口。")
        return 2
    win = wins[0]
    try:
        winapi.check_input_elevation(win.pid)
    except winapi.ElevationMismatch as exc:
        print(str(exc))
        return 2
    game = winapi.LiveGame(win)
    print(f"窗口 {hex(win.hwnd)} 客户区屏幕原点=({win.client.x},{win.client.y})")
    print(f"请在 {WAIT_S} 秒内点击游戏窗口，让它到最前……（本工具只移动鼠标，不点击）")
    sys.stdout.flush()
    if not winapi.wait_for_foreground(game, WAIT_S):
        print("游戏窗口没有到最前，退出。")
        return 2
    if not ui_state.trade_window_present(game.capture()):
        print("没有看到交易窗口，请先打开交易窗口再运行。")
        return 2

    probe = Probe(game)
    probe.log("# 游戏光标精灵探测（只移动，不点击）")
    probe.log(f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}；客户区屏幕原点 ({win.client.x},{win.client.y})")
    code = 0
    try:
        probe.run()
    except winapi.GameWindowNotReady as exc:
        probe.log(f"- 中断：{exc}")
        code = 2
    finally:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        text = "\n".join(probe.lines) + "\n"
        if REPORT.exists():
            text = REPORT.read_text(encoding="utf-8") + "\n" + text
        REPORT.write_text(text, encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
