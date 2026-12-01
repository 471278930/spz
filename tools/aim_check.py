"""Live check of the aimed clicks: does steering the game's cursor tip really hit its controls first time?

Run from your own (administrator) terminal with a trade window open on the 物品 view, whose own confirm box
is NOT ticked yet:

    python tools/aim_check.py                # the full check
    python tools/aim_check.py --confirm-only # just the confirm box (for a second, third ... trade)

It waits up to 60 seconds for the game window to be in front, then runs the production startup
self-check (the sprite must be found at the park point) and measures, one aimed click at a time,
with the production click sequence (park -> dwell -> walk onto the control -> closed-loop aim ->
press in place -> park -> verify), a single attempt per click:

  1. the two view tabs: 20 clicks, 物品 <-> 召唤兽 (verified by the view that shows afterwards);
  2. the neutral strip the defocus click uses: 10 clicks (nothing to verify: counted when the tip
     was found and converged);
  3. your own silver box: 10 fills, alternating the amount 1 and 2 (over a text field the game draws an
     I-beam, which is what the aim looks for); a fill counts only when the box really changed after the
     digits were typed;
  4. your own confirm box: ONE click per trade (verified by the box state).

The confirm box is last, and it is a one-way door: once it is ticked the game keeps it ticked and locks
the offer (silver, items and summons can no longer be changed), so a trade window can measure it only
once, and this tool cannot put the window back.  Afterwards cancel the trade yourself; to measure the
confirm box again open a new trade and run with --confirm-only.

It only ever clicks the tabs, the own silver box, the neutral strip and the own confirm box: never
the trade button and never the cancel button.  Ctrl+C stops it.  Every click is also logged by the
production aim log (logs/<date>/aim.jsonl).  The result is appended to docs/superpowers/aim-check.md;
"通过" means every tab click, every silver fill and the confirm click hit on the first attempt.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import layout, ui_state, winapi  # noqa: E402
from mhxy_trade.aiming import (OUTCOME_CURSOR_NOT_FOUND, OUTCOME_NOT_CONVERGED,  # noqa: E402
                               OUTCOME_PRESSED, OUTCOME_REFUSED, AimSetupError, build_aimer)
from mhxy_trade.clicking import click_verified  # noqa: E402
from mhxy_trade.config import Config  # noqa: E402
from mhxy_trade.model import Rect  # noqa: E402
from mhxy_trade.runner import CHECKBOX_CLICK_SETTLE_S  # noqa: E402

WAIT_S = 60
REPORT = ROOT / "docs" / "superpowers" / "aim-check.md"
TAB_CLICKS = 20
NEUTRAL_CLICKS = 10
SILVER_TRIALS = 10
CONFIRM_TRIALS = 1
MAX_REFUSED_IN_A_ROW = 3
SILVER_CLEAR_BACKSPACES = 8
OUTCOME_ZH = {
    OUTCOME_PRESSED: "已点击但未命中",
    OUTCOME_CURSOR_NOT_FOUND: "找不到游戏光标",
    OUTCOME_NOT_CONVERGED: "瞄准未收敛",
    OUTCOME_REFUSED: "被守卫拒绝",
    "none": "没有开始瞄准（停车被拒绝）",
}


class Abort(RuntimeError):
    pass


class _RealClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


# --- the verdict (pure) ----------------------------------------------------------------------
def _ratio(hits: int, total: int) -> str:
    percent = "0%" if total == 0 else f"{100 * hits / total:.0f}%"
    return f"{hits}/{total}（{percent}）"


def verdict(tab_hits: int, tab_total: int, box_hits: int, box_total: int, *,
            silver_hits: int | None = None, silver_total: int | None = None) -> str:
    """"通过" only when every tab click, the confirm click(s) and (when measured) every silver fill hit first time."""
    detail = f"标签 {_ratio(tab_hits, tab_total)}，确认框 {_ratio(box_hits, box_total)}"
    ok = tab_total > 0 and box_total > 0 and tab_hits == tab_total and box_hits == box_total
    if silver_total is not None:
        detail += f"，银两框 {_ratio(silver_hits or 0, silver_total)}"
        ok = ok and silver_total > 0 and silver_hits == silver_total
    return f"{'通过' if ok else '未通过'}：{detail}"


def confirm_verdict(hits: int, total: int) -> str:
    """The verdict of a --confirm-only run: just the confirm box."""
    return f"{'通过' if total > 0 and hits == total else '未通过'}：确认框 {_ratio(hits, total)}"


# --- measurements ------------------------------------------------------------------------------
@dataclass(frozen=True)
class Click:
    hit: bool
    outcome: str        # what the aim ended with ("pressed", "CURSOR_NOT_FOUND", ...; "none": never started)
    steps: int          # measurements the aim took
    seconds: float


def summarize(name: str, clicks: list[Click]) -> str:
    hits = sum(c.hit for c in clicks)
    measured = [c.steps for c in clicks if c.steps]
    steps = f"平均测量 {sum(measured) / len(measured):.1f} 次" if measured else "没有测量"
    seconds = f"平均耗时 {sum(c.seconds for c in clicks) / len(clicks):.1f} 秒" if clicks else "无耗时"
    line = f"- {name}：首次命中 {_ratio(hits, len(clicks))}，{steps}，{seconds}"
    misses: dict[str, int] = {}
    for click in clicks:
        if not click.hit:
            label = OUTCOME_ZH.get(click.outcome, click.outcome)
            misses[label] = misses.get(label, 0) + 1
    if misses:
        line += "；未命中原因：" + "、".join(f"{label} ×{n}" for label, n in misses.items())
    return line


class Session:
    """The live game, the production aimer and the guards every aimed step goes through."""

    def __init__(self, game, aimer, clock, cfg: Config) -> None:
        self.game, self.aimer, self.clock, self.cfg = game, aimer, clock, cfg
        self._refused_in_a_row = 0

    # -- guards: window healthy, trade window up, a recognisable view (the production input guard) --
    def frame(self):
        if not self.game.window_ok():
            return None
        frame = self.game.capture()
        if not ui_state.trade_window_present(frame):
            return None
        try:
            ui_state.detect_view(frame)
        except ValueError:
            return None
        return frame

    def guard(self) -> bool:
        return self.frame() is not None

    def move(self, x: int, y: int) -> bool:
        if not self.guard():
            return False
        self.game.move_path_to(x, y)
        return True

    def press(self) -> bool:
        if not self.guard():
            return False
        self.game.press()
        return True

    def park(self) -> bool:
        if not self.guard():
            return False
        self.game.move_to(*layout.park_point())
        return True

    # -- one aimed click with the production sequence, a single attempt ---------------------------
    def click(self, rect: Rect, control: str, verify, settle: float | None = None,
              text_field: bool = False) -> Click:
        seen: list[str] = []
        steps = [0]

        def aim() -> str:
            outcome = self.aimer.aim_press(self.game, rect, capture=self.frame, move=self.move,
                                           press=self.press, text_field=text_field).outcome
            seen.append(outcome)
            steps[0] = len(self.aimer.last.errors) if self.aimer.last else 0
            return outcome

        def record(outcome: str, hit: bool | None) -> None:
            self.aimer.log(control, hit)

        started = time.monotonic()
        hit = click_verified(*rect.center(), verify=verify,
                             settle=self.cfg.settle_s if settle is None else settle, clock=self.clock,
                             tries=1, capture=self.frame, park=self.park, move=self.move,
                             aim=aim, record_aim=record)
        click = Click(bool(hit), seen[-1] if seen else "none", steps[0], time.monotonic() - started)
        refused = click.outcome in (OUTCOME_REFUSED, "none")
        self._refused_in_a_row = self._refused_in_a_row + 1 if refused else 0
        if self._refused_in_a_row >= MAX_REFUSED_IN_A_ROW:
            raise Abort(f"连续 {MAX_REFUSED_IN_A_ROW} 次被守卫拒绝：交易窗口可能已关闭，或被游戏光标图标遮住了识别区域。")
        return click

    def view(self) -> str | None:
        frame = self.frame()
        if frame is None:
            return None
        self.park()
        self.clock.sleep(self.cfg.settle_s)
        frame = self.frame()
        return None if frame is None else ui_state.detect_view(frame)

    def box_state(self) -> str:
        if not self.park():
            raise Abort("无法停车读取确认框状态（交易窗口不在了？）。")
        self.clock.sleep(CHECKBOX_CLICK_SETTLE_S)
        frame = self.frame()
        if frame is None:
            raise Abort("读取确认框状态时交易窗口不在了。")
        return ui_state.checkbox_state(frame, "own", "items")


def _why(click: Click) -> str:
    return f"{click.steps} 次测量" if click.hit else OUTCOME_ZH.get(click.outcome, click.outcome)


def _tab_stage(session: Session, out: list[Click] | None = None) -> list[Click]:
    """20 clicks, each onto the tab of the view that is NOT showing (so a miss can never pass).

    ``out`` (when given) receives every click as it is made, so an Abort keeps the partial stage.
    """
    clicks: list[Click] = [] if out is None else out
    for i in range(TAB_CLICKS):
        current = session.view()
        if current is None:
            raise Abort("读不出当前视图（交易窗口不在了？）。")
        target = "summons" if current == "items" else "items"

        def shows(frame, target=target) -> bool:
            try:
                return ui_state.detect_view(frame) == target
            except ValueError:
                return False

        click = session.click(layout.tab_rect(target), f"标签:{target}", shows)
        clicks.append(click)
        print(f"  标签 {i + 1:2d}/{TAB_CLICKS} → {target:7s} {'命中' if click.hit else '未命中'}（{_why(click)}）")
    return clicks


def _neutral_stage(session: Session, out: list[Click] | None = None) -> list[Click]:
    clicks: list[Click] = [] if out is None else out
    for i in range(NEUTRAL_CLICKS):
        click = session.click(layout.neutral_rect(), "中性点失焦", lambda frame: True,
                              settle=0.15)
        clicks.append(click)
        print(f"  中性点 {i + 1:2d}/{NEUTRAL_CLICKS} {'已点击' if click.hit else '失败'}（{_why(click)}）")
    return clicks


def _silver_crop(session: Session):
    """The own silver box as it looks with the cursor parked away (None when the guard refuses)."""
    if not session.park():
        return None
    session.clock.sleep(session.cfg.settle_s)
    frame = session.frame()
    return None if frame is None else layout.silver_rect("own").crop(frame).copy()


def _fill_silver(session: Session, text: str, record: list[Click] | None = None) -> bool:
    """Aim into the own silver box, replace its content with ``text`` (empty: clear), then leave it.

    Over the box the game draws an I-beam, so the aim looks for that (``text_field``).  Nothing is typed
    unless that aim ended in a press, and typing digits is only counted as success when the box really
    changed afterwards (so a press that did not reach the box is noticed, not trusted).
    """
    before = _silver_crop(session)
    box = session.click(layout.silver_rect("own"), "己方银两框", lambda frame: True, text_field=True)
    if record is not None:
        record.append(box)
    if not box.hit:
        return False
    if not session.guard():
        raise Abort("输入前交易窗口已不在，没有键入。")
    session.game.press_backspaces(SILVER_CLEAR_BACKSPACES)
    time.sleep(0.1)
    if text:
        session.game.type_digits(text)
    after = _silver_crop(session)
    typed_ok = not text or (before is not None and after is not None and not np.array_equal(before, after))
    if record is not None and not typed_ok:
        record[-1] = replace(record[-1], hit=False)    # pressed, but the digits did not land in the box
    neutral = session.click(layout.neutral_rect(), "中性点失焦", lambda frame: True, settle=0.15)
    return typed_ok and neutral.hit


def _silver_stage(session: Session, out: list[Click] | None = None) -> bool:
    """``SILVER_TRIALS`` fills of the own silver box, alternating the amount 1 and 2.

    Returns False as soon as one fill fails (the confirm box needs a filled silver box).
    """
    clicks: list[Click] = [] if out is None else out
    ok = True
    for i in range(SILVER_TRIALS):
        text = "1" if i % 2 == 0 else "2"
        ok = _fill_silver(session, text, clicks)
        click = clicks[-1]
        print(f"  银两框 {i + 1:2d}/{SILVER_TRIALS} 填 {text} {'成功' if click.hit else '失败'}（{_why(click)}）")
        if not ok:
            return False
    return ok


def _box_stage(session: Session, out: list[Click] | None = None) -> list[Click]:
    """ONE first-attempt tick of the own confirm box (it cannot be undone, see the module docstring)."""
    clicks: list[Click] = [] if out is None else out
    state = session.box_state()
    if state == "checked":
        raise Abort("己方确认框已经是勾选状态：勾上之后点不掉、也不能改金额，这个窗口里没法再测了。"
                    "请取消这笔交易，重新开一笔，确认框未勾选时再运行（可以加 --confirm-only）。")
    if state == "unknown":
        raise Abort("读不出己方确认框的状态（被遮住了？）。")
    for i in range(CONFIRM_TRIALS):
        def ticked(frame) -> bool:
            return ui_state.checkbox_state(frame, "own", "items") == "checked"

        click = session.click(layout.checkbox_rect("own", "items"), "己方确认框", ticked,
                              settle=CHECKBOX_CLICK_SETTLE_S)
        clicks.append(click)
        print(f"  确认框 {i + 1}/{CONFIRM_TRIALS} 勾选 {'命中' if click.hit else '未命中'}（{_why(click)}）")
    return clicks


def _restore(session: Session, lines: list[str]) -> None:
    """Best effort: empty the silver box -- unless our confirm is ticked, which locks the offer for good."""
    try:
        if session.box_state() == "checked":
            lines.append("- 收尾：己方确认框已勾上，银两和物品都被锁定，本工具无法恢复；"
                         "请你自己点取消按钮结束这笔交易（本工具从不点交易和取消）")
            return
        cleared = _fill_silver(session, "")
        lines.append(f"- 收尾：银两框 {'已清空' if cleared else '请手动清空'}；确认框未勾选")
    except Abort as exc:
        lines.append(f"- 收尾没有完成：{exc}请手动清空银两框")


def _write_report(lines: list[str]) -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if REPORT.exists():
        text = REPORT.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# 瞄准点击真机检查\n\n" + text
    REPORT.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    confirm_only = "--confirm-only" in (sys.argv[1:] if argv is None else argv)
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
    print(f"窗口 {hex(win.hwnd)} 客户区 屏幕原点=({win.client.x},{win.client.y})")
    print(f"请打开交易窗口（物品视图），并在 {WAIT_S} 秒内点击游戏窗口，让它到最前……")
    sys.stdout.flush()
    if not winapi.wait_for_foreground(game, WAIT_S):
        print("游戏窗口没有到最前，退出。")
        return 2

    clock = _RealClock()
    cfg = Config(mode="observe", log_dir=ROOT / "logs")
    try:
        aimer, offset = build_aimer(game, cfg, clock)
    except AimSetupError as exc:
        print(f"自检失败：{exc}")
        return 2
    print(f"光标尖端相对系统指针偏移 ({offset[0]},{offset[1]})；开始检查。")

    session = Session(game, aimer, clock, cfg)
    lines = ["## " + time.strftime("%Y-%m-%d %H:%M:%S"),
             f"- 自检：光标尖端相对系统指针偏移 ({offset[0]},{offset[1]})"]
    tabs: list[Click] = []
    neutral: list[Click] = []
    boxes: list[Click] = []
    silver: list[Click] = []
    try:
        if session.view() is None:
            print("看不到交易窗口，或认不出当前视图。请先打开交易窗口再运行。")
            return 2
        if session.box_state() == "checked":
            raise Abort("己方确认框已经是勾选状态：这个窗口里没法再测了。请取消这笔交易，重新开一笔再运行。")
        if not confirm_only:
            print("1/4 标签往返")
            _tab_stage(session, tabs)
            if session.view() != "items":
                session.click(layout.tab_rect("items"), "标签:items",
                              lambda frame: ui_state.detect_view(frame) == "items")
            if session.view() != "items":
                raise Abort("标签检查结束后回不到物品视图，后面的检查无法进行。")
            print("2/4 中性点")
            _neutral_stage(session, neutral)
            print("3/4 己方银两框（I 形光标）")
            if not _silver_stage(session, silver):
                raise Abort("己方银两框的填写没有成功，确认框检查无法进行。")
            print("4/4 己方确认框（只能测一次，勾上后点不掉）")
        else:
            print("只测己方确认框（先在己方银两框填入 1）")
            if not _fill_silver(session, "1", silver):
                raise Abort("无法瞄准并点中己方银两框（或点了之后银两框没有变化），确认框检查无法进行。")
        _box_stage(session, boxes)
    except Abort as exc:
        lines.append(f"- 中止：{exc}")
        print(f"中止：{exc}")
    except KeyboardInterrupt:
        lines.append("- 被 Ctrl+C 中止")
        print("收到 Ctrl+C，已停止。")
    finally:
        if boxes or neutral or silver:
            _restore(session, lines)
        if game.window_ok():
            game.move_to(*layout.park_point())

    lines.insert(1, "- 模式：只测确认框" if confirm_only else "- 模式：完整检查")
    for name, clicks in (("标签往返", tabs), ("中性点失焦", neutral), ("己方银两框（I 形光标）", silver),
                         ("己方确认框", boxes)):
        if clicks:
            lines.append(summarize(name, clicks))
    if confirm_only:
        result = confirm_verdict(sum(c.hit for c in boxes), len(boxes))
    else:
        result = verdict(sum(c.hit for c in tabs), len(tabs), sum(c.hit for c in boxes), len(boxes),
                         silver_hits=sum(c.hit for c in silver), silver_total=len(silver))
    lines.append(f"- 结论：**{result}**")
    _write_report(lines)
    print("\n".join(lines))
    return 0 if result.startswith("通过") else 1


if __name__ == "__main__":
    sys.exit(main())
