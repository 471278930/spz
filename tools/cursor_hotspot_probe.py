"""SPIKE (throwaway diagnostic): which point of the game's cursor decides a click?

Run from your own (administrator) terminal with the trade window open and the sprite template saved
by tools/cursor_sprite_probe.py (probe_out/sprite-template.png + sprite-mask.png):

    python tools/cursor_hotspot_probe.py

The game draws its own cursor sprite, and it sits away from the OS pointer by a random +-12 px.  Is
a click decided by the sprite's tip (its top-left corner), or by the OS pointer?  This tool clicks
ONLY the two view tabs ("物品" / "召唤兽"; a tab click is idempotent and verifiable by the view it
switches to) and sorts every click by where the two points were relative to the tab:

    BOTH      tip and OS pointer both inside the tab          (control)
    TIP_ONLY  tip inside, OS pointer outside                  (decides if the tip is the hot spot)
    PTR_ONLY  OS pointer inside, tip outside                  (decides if the pointer is the hot spot)

To build those cases it does the closed loop the real feature would need: locate the sprite in the
frame (masked template match), then shift the OS pointer by (wanted tip - measured tip) and measure
again.  The convergence of that loop is recorded too.  The pointer is never moved between the last
measurement and the button press, and a click is only sent when both points lie within 14 px of the
tab (clear of every other control).

Results go to docs/superpowers/cursor-hotspot-probe.md; per-click crops go to probe_out/.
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
from mhxy_trade.model import Rect  # noqa: E402

WAIT_S = 60
REPORT = ROOT / "docs" / "superpowers" / "cursor-hotspot-probe.md"
OUT = ROOT / "probe_out"
TEMPLATE = OUT / "sprite-template.png"
MASK = OUT / "sprite-mask.png"

MATCH_MAX = 0.10        # masked SQDIFF_NORMED; true hits scored 0.02-0.05, the runner-up 0.17
MARGIN = 3              # a point counts as in/out only when this far from the tab edge
PLACE = 4               # where the tip is aimed relative to the edge (> MARGIN)
MIN_OFFSET = 2 * PLACE  # smallest |tip - pointer| along an axis that can build TIP_ONLY / PTR_ONLY
ROI_PAD = 90            # sprite search window around the tab (full frame is the fallback)
SAFE_PAD = 14           # both points must stay within this many px of the tab to click
AIM_TOL = 1
AIM_ITERS = 8
MAX_REROLL = 8
TRIALS_PER_GOAL = 8
GOALS = ("BOTH", "TIP_ONLY", "PTR_ONLY")
GOAL_ZH = {"BOTH": "尖端和系统指针都在标签内", "TIP_ONLY": "只有尖端在标签内",
           "PTR_ONLY": "只有系统指针在标签内"}
VIEW_ZH = {"items": "物品", "summons": "召唤兽"}


class Abort(RuntimeError):
    pass


# --- geometry (pure) -------------------------------------------------------------------------
def point_state(p: tuple[int, int], r: Rect, margin: int = MARGIN) -> str:
    x, y = p
    if r.x + margin <= x <= r.x + r.w - 1 - margin and r.y + margin <= y <= r.y + r.h - 1 - margin:
        return "in"
    if x < r.x - margin or x > r.x + r.w - 1 + margin or y < r.y - margin or y > r.y + r.h - 1 + margin:
        return "out"
    return "edge"


def condition(tip: tuple[int, int], ptr: tuple[int, int], r: Rect) -> str:
    t, p = point_state(tip, r), point_state(ptr, r)
    if t == "in" and p == "in":
        return "BOTH"
    if t == "in" and p == "out":
        return "TIP_ONLY"
    if t == "out" and p == "in":
        return "PTR_ONLY"
    if t == "out" and p == "out":
        return "NEITHER"
    return "EDGE"


def in_safe(p: tuple[int, int], r: Rect) -> bool:
    return (r.x - SAFE_PAD <= p[0] <= r.x + r.w - 1 + SAFE_PAD
            and r.y - SAFE_PAD <= p[1] <= r.y + r.h - 1 + SAFE_PAD)


def choose_target(goal: str, r: Rect, off: tuple[int, int]) -> tuple[int, int] | None:
    """Where to aim the sprite tip so the (still unknown) pointer = tip - off lands as ``goal`` wants.

    None when the current offset is too small to separate the two points by a margin on either axis.
    """
    ox, oy = off
    cx, cy = r.center()
    x0, x1, y0, y1 = r.x, r.x + r.w - 1, r.y, r.y + r.h - 1
    if goal == "BOTH":
        return (cx + round(ox / 2), cy + round(oy / 2))   # tip and pointer straddle the centre
    if max(abs(ox), abs(oy)) < MIN_OFFSET:
        return None
    tip_inside = goal == "TIP_ONLY"
    if abs(ox) >= abs(oy):
        # pointer = tip - off: it sits left of the tip when ox > 0, so keep the tip at the left edge
        # (inside) / past the right edge (outside) and the pointer lands on the other side.
        if tip_inside:
            tx = x0 + PLACE if ox > 0 else x1 - PLACE
        else:
            tx = x1 + PLACE if ox > 0 else x0 - PLACE
        return (tx, cy)
    if tip_inside:
        ty = y0 + PLACE if oy > 0 else y1 - PLACE
    else:
        ty = y1 + PLACE if oy > 0 else y0 - PLACE
    return (cx, ty)


# --- sprite finder -----------------------------------------------------------------------------
class Sprite:
    def __init__(self, template: Path = TEMPLATE, mask: Path = MASK):
        self.tpl = np.ascontiguousarray(imaging.load_png(template))
        m = np.asarray(imaging.load_png(mask))[:, :, 0] > 0
        core = cv2.erode(m.astype(np.uint8), np.ones((3, 3), np.uint8))   # drop the blended halo
        self.mask = np.repeat(core[:, :, None], 3, axis=2).astype(np.float32)

    def find(self, frame: np.ndarray, roi: Rect | None = None) -> tuple[int, int, float] | None:
        """Best masked match in ``frame`` (restricted to ``roi`` first; the whole frame if that fails)."""
        if roi is not None:
            x0, y0 = max(0, roi.x), max(0, roi.y)
            sub = np.ascontiguousarray(frame[y0:roi.y + roi.h, x0:roi.x + roi.w])
            if sub.shape[0] >= self.tpl.shape[0] and sub.shape[1] >= self.tpl.shape[1]:
                hit = self._best(sub)
                if hit is not None:
                    return (hit[0] + x0, hit[1] + y0, hit[2])
        return self._best(frame)

    def _best(self, img: np.ndarray) -> tuple[int, int, float] | None:
        res = cv2.matchTemplate(img, self.tpl, cv2.TM_SQDIFF_NORMED, mask=self.mask)
        score, _, loc, _ = cv2.minMaxLoc(res)
        return (loc[0], loc[1], float(score)) if score <= MATCH_MAX else None


# --- the probe -----------------------------------------------------------------------------------
class Probe:
    def __init__(self, game, sprite: Sprite, sleep=time.sleep):
        self.game = game
        self.sprite = sprite
        self.sleep = sleep
        self.view: str | None = None
        self.lines: list[str] = []
        self.clicks: list[dict] = []
        self.aims: list[dict] = []
        self.roi: Rect | None = None

    def log(self, text: str) -> None:
        self.lines.append(text)
        print(text)
        sys.stdout.flush()

    # I/O the harness can replace --------------------------------------------------------------
    def pointer(self) -> tuple[int, int]:
        pos = winapi._get_cursor_pos()
        if pos is None:
            raise Abort("读不到系统指针位置")
        c = self.game._client()
        return (pos[0] - c.x, pos[1] - c.y)

    def press(self) -> None:
        """Left button down/up WITHOUT moving (LiveGame.click would re-walk the pointer)."""
        g = self.game
        g._require_ready()
        winapi._send(winapi._mouse(winapi._MOUSEEVENTF_LEFTDOWN))
        self.sleep(0.05)
        if not g.window_ok():
            winapi._send(winapi._mouse(winapi._MOUSEEVENTF_LEFTUP))   # never leave the button held
            raise winapi.GameWindowNotReady("游戏窗口在按下与松开之间离开了最前；左键已松开")
        winapi._send(winapi._mouse(winapi._MOUSEEVENTF_LEFTUP))

    def save_crop(self, frame: np.ndarray, name: str) -> None:
        OUT.mkdir(exist_ok=True)
        imaging.save_png(np.ascontiguousarray(frame[70:175, 330:620]), OUT / name)

    # building blocks ------------------------------------------------------------------------------
    def park(self) -> None:
        self.game.move_to(*layout.park_point())
        self.sleep(0.35)

    def read_view(self) -> str | None:
        self.park()
        self.sleep(0.25)
        frame = self.game.capture()
        if not ui_state.trade_window_present(frame):
            raise Abort("交易窗口不见了")
        try:
            return ui_state.detect_view(frame)
        except ValueError:
            return None

    def locate(self, tries: int = 4):
        """Sprite tip (match top-left) once two captures 0.15 s apart agree: (tip, score, frame) or None."""
        self.game._require_ready()
        self.sleep(0.2)
        prev = None
        for _ in range(tries):
            frame = np.ascontiguousarray(self.game.capture())
            hit = self.sprite.find(frame, self.roi)
            if hit is not None:
                loc = (hit[0], hit[1])
                if loc == prev:
                    return loc, hit[2], frame
                prev = loc
            else:
                prev = None
            self.sleep(0.15)
        return None

    def aim(self, target: tuple[int, int]) -> dict:
        """Shift the OS pointer by (target - measured tip) until the tip is on target."""
        errs: list[tuple[int, int]] = []
        for _ in range(AIM_ITERS):
            loc = self.locate()
            if loc is None:
                return {"ok": False, "errs": errs, "lost": True}
            tip = loc[0]
            err = (target[0] - tip[0], target[1] - tip[1])
            errs.append(err)
            if max(abs(err[0]), abs(err[1])) <= AIM_TOL:
                return {"ok": True, "errs": errs}
            ptr = self.pointer()
            self.game.move_path_to(ptr[0] + err[0], ptr[1] + err[1])
        return {"ok": False, "errs": errs}

    def attempt(self, n: int, goal: str, tab: str, tag: str = "") -> dict | None:
        """Build the wanted tip/pointer relation on ``tab`` and click once.  None if it could not."""
        rect = layout.tab_rect(tab)
        self.roi = Rect(rect.x - ROI_PAD, rect.y - ROI_PAD, rect.w + 2 * ROI_PAD, rect.h + 2 * ROI_PAD)
        for roll in range(1, MAX_REROLL + 1):
            self.park()
            self.game.move_path_to(*rect.center())
            loc = self.locate()
            if loc is None:
                self.log(f"  - 第 {roll} 次接近：没找到精灵")
                continue
            tip, _, frame = loc
            ptr = self.pointer()
            off0 = (tip[0] - ptr[0], tip[1] - ptr[1])
            cond = condition(tip, ptr, rect)
            aim = None
            if cond != goal:
                target = choose_target(goal, rect, off0)
                if target is None:
                    continue
                aim = self.aim(target)
                self.aims.append({"goal": goal, "off0": off0, **aim})
                loc = self.locate()
                if loc is None:
                    self.log(f"  - 第 {roll} 次接近：瞄准后丢了精灵")
                    continue
                tip, _, frame = loc
                ptr = self.pointer()
                cond = condition(tip, ptr, rect)
            if cond != goal:
                continue
            if not (in_safe(tip, rect) and in_safe(ptr, rect)):
                self.log(f"  - 第 {roll} 次接近：两点离标签太远，不点击（尖端 {tip}，指针 {ptr}）")
                continue
            off = (tip[0] - ptr[0], tip[1] - ptr[1])
            self.save_crop(frame, f"hotspot-{n:02d}-{goal}-{tab}.png")
            self.press()
            after = self.locate(tries=2)
            warp = (after[0][0] - tip[0], after[0][1] - tip[1]) if after else None
            self.sleep(0.3)
            view = self.read_view()
            self.view = view
            rec = {"n": n, "goal": goal, "tab": tab, "tag": tag, "tip": tip, "ptr": ptr, "off": off,
                   "off0": off0, "aimed": aim is not None, "aim_ok": aim["ok"] if aim else None,
                   "errs": aim["errs"] if aim else [], "rolls": roll, "warp": warp,
                   "view": view, "success": view == tab}
            self.clicks.append(rec)
            self.log(f"- #{n}{tag} {goal} → 点“{VIEW_ZH[tab]}”：尖端 {tip}，系统指针 {ptr}，"
                     f"尖端-指针 ({off[0]:+d},{off[1]:+d})，"
                     f"{'瞄准 ' + str(len(aim['errs'])) + ' 步' + ('收敛' if aim['ok'] else '未收敛') if aim else '未瞄准'}，"
                     f"按下后精灵位移 {warp}，结果视图 {view} → {'成功' if rec['success'] else '没切换'}")
            return rec
        self.log(f"- #{n}{tag} {goal}：{MAX_REROLL} 次接近都没能构造出该情形，跳过")
        return None

    def ensure_view(self, want: str) -> None:
        """Get the window onto ``want`` (control clicks, tip and pointer both inside the tab)."""
        tries = 0
        while self.view != want:
            tries += 1
            if tries > 5:
                raise Abort(f"连两点都在标签内的对照点击也 5 次切不到“{VIEW_ZH[want]}”，停止（可能被限流）")
            self.attempt(0, "BOTH", want, tag="（复位）")
            if self.view is None:
                self.view = self.read_view()

    def run(self) -> None:
        self.view = self.read_view()
        if self.view is None:
            raise Abort("认不出交易窗口当前的视图")
        for i in range(TRIALS_PER_GOAL * len(GOALS)):
            goal = GOALS[(i // 2) % 3]
            tab = "summons" if i % 2 == 0 else "items"
            self.ensure_view("items" if tab == "summons" else "summons")
            self.attempt(i + 1, goal, tab)
        self.park()

    # reporting --------------------------------------------------------------------------------------
    def summary(self) -> list[str]:
        out = ["", "## 汇总"]
        for goal in GOALS:
            rows = [c for c in self.clicks if c["goal"] == goal]
            main = [c for c in rows if not c["tag"]]
            ok = sum(c["success"] for c in rows)
            ok_main = sum(c["success"] for c in main)
            extra = f"（不含复位 {ok_main}/{len(main)}）" if goal == "BOTH" else ""
            out.append(f"- {goal}（{GOAL_ZH[goal]}）：{ok}/{len(rows)} 次切换成功{extra}")
        warps = [c["warp"] for c in self.clicks if c["warp"] is not None]
        moved = sum(1 for w in warps if w != (0, 0))
        out.append(f"- 按下后精灵位置变化：{moved}/{len(warps)} 次有位移")
        done = [a for a in self.aims if a["ok"]]
        out.append(f"- 闭环瞄准：{len(done)}/{len(self.aims)} 次在 {AIM_ITERS} 步内收敛到 ±{AIM_TOL}px；"
                   f"收敛平均 {np.mean([len(a['errs']) for a in done]):.1f} 步" if done else
                   f"- 闭环瞄准：{len(self.aims)} 次，没有一次收敛")
        first = [max(abs(a["errs"][0][0]), abs(a["errs"][0][1])) for a in self.aims if a["errs"]]
        second = [max(abs(a["errs"][1][0]), abs(a["errs"][1][1])) for a in self.aims if len(a["errs"]) > 1]
        if first and second:
            out.append(f"- 第 1 次误差中位数 {np.median(first):.0f}px → 修正一步后 {np.median(second):.0f}px")
        out.append(f"- 解读：{self.verdict()}")
        return out

    def verdict(self) -> str:
        def rate(goal: str):
            rows = [c for c in self.clicks if c["goal"] == goal]
            return (sum(c["success"] for c in rows) / len(rows), len(rows)) if rows else (None, 0)

        (b, nb), (t, nt), (p, npp) = rate("BOTH"), rate("TIP_ONLY"), rate("PTR_ONLY")
        if min(nb, nt, npp) < 4:
            return f"样本不足（BOTH {nb}、TIP_ONLY {nt}、PTR_ONLY {npp} 次），不下结论"
        if b < 0.7:
            return f"对照组（BOTH）只成功 {b:.0%}，说明点击本身在被吞，本次结果无效"
        if t >= 0.7 and p <= 0.3:
            return f"热点是精灵尖端（TIP_ONLY {t:.0%}，PTR_ONLY {p:.0%}）"
        if p >= 0.7 and t <= 0.3:
            return f"热点是系统指针（PTR_ONLY {p:.0%}，TIP_ONLY {t:.0%}）"
        if t >= 0.7 and p >= 0.7:
            return "两种情形都能点中，热点可能更宽（比如整个精灵），需要更细的实验"
        return f"不明确（BOTH {b:.0%}，TIP_ONLY {t:.0%}，PTR_ONLY {p:.0%}）"


def main() -> int:
    if not TEMPLATE.exists() or not MASK.exists():
        print("缺少精灵模板，请先运行 python tools/cursor_sprite_probe.py")
        return 2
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
    print(f"请在 {WAIT_S} 秒内点击游戏窗口，让它到最前……（本工具只会点“物品/召唤兽”两个标签）")
    sys.stdout.flush()
    if not winapi.wait_for_foreground(game, WAIT_S):
        print("游戏窗口没有到最前，退出。")
        return 2
    if not ui_state.trade_window_present(game.capture()):
        print("没有看到交易窗口，请先打开交易窗口再运行。")
        return 2

    probe = Probe(game, Sprite())
    probe.log("# 点击热点探测（只点“物品/召唤兽”标签）")
    probe.log(f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}；客户区屏幕原点 ({win.client.x},{win.client.y})")
    code = 0
    try:
        probe.run()
    except (Abort, winapi.GameWindowNotReady) as exc:
        probe.log(f"- 中断：{exc}")
        code = 2
    finally:
        probe.lines += probe.summary()
        print("\n".join(probe.lines[-8:]))
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        text = "\n".join(probe.lines) + "\n"
        if REPORT.exists():
            text = REPORT.read_text(encoding="utf-8") + "\n" + text
        REPORT.write_text(text, encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
