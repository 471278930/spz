"""Input-method probe: which way of clicking does the game actually accept?

The trade window's "召唤兽" tab is a safe, observable target: clicking it switches the
left panel to three text rows, and clicking "物品" switches back. This tool tries several
input methods in turn on that tab and records which one changes the view.

Run from your own terminal (the game must be visible):

    python tools/input_probe.py

It waits up to 90 seconds for the game window to be in front; click the game once to
let it continue. Only the two view tabs are ever clicked.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import win32api
import win32con
import win32gui

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import layout, ui_state, winapi  # noqa: E402
from tools.probe import switch_view  # noqa: E402

FOREGROUND_WAIT_S = 90
REPORT = ROOT / "docs" / "superpowers" / "input-probe-report.md"


def _view(frame) -> str:
    try:
        return ui_state.detect_view(frame)
    except Exception as exc:  # noqa: BLE001 - any failure is "unknown"
        return f"unknown({exc})"


def _require_foreground(game: winapi.LiveGame) -> None:
    """Refuse to touch the cursor or post messages once the game window left the foreground."""
    if not game.window_ok():
        raise winapi.GameWindowNotReady("游戏窗口已不在最前或已关闭，未发送输入")


def _click_sendinput(game: winapi.LiveGame, x: int, y: int) -> str:
    game.click(x, y)
    return "ok"


def _click_setcursor(game: winapi.LiveGame, client: winapi.Rect, x: int, y: int) -> str:
    _require_foreground(game)
    win32api.SetCursorPos((client.x + x, client.y + y))
    time.sleep(0.1)
    _require_foreground(game)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.05)
    if not game.window_ok():
        # Never leave the left button held; release it first, then fail closed.
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        raise winapi.GameWindowNotReady("游戏窗口已不在最前或已关闭，未发送输入")
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    return "ok"


def _click_postmessage(game: winapi.LiveGame, hwnd: int, client: winapi.Rect,
                       x: int, y: int) -> str:
    _require_foreground(game)
    lp = win32api.MAKELONG(x, y)
    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp)
    time.sleep(0.05)
    _require_foreground(game)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp)
    time.sleep(0.05)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp)
    return "ok"


def main() -> int:
    wins = [w for w in winapi.find_game_windows() if w.client.w > 500]
    if not wins:
        print("没有找到游戏窗口。")
        return 2
    win = wins[0]
    # UIPI silently drops our input when the elevated game meets this non-elevated process.
    try:
        winapi.check_input_elevation(win.pid)
    except winapi.ElevationMismatch as exc:
        print(str(exc))
        return 2
    game = winapi.LiveGame(win)
    print(f"窗口 {hex(win.hwnd)} 客户区 {win.client.w}x{win.client.h}")
    print(f"请在 {FOREGROUND_WAIT_S} 秒内点击游戏窗口，让它到最前……")
    sys.stdout.flush()
    if not winapi.wait_for_foreground(game, FOREGROUND_WAIT_S):
        print("游戏窗口没有到最前，退出。")
        return 2

    client = win.client
    items = layout.tab_rect("items").center()
    summons = layout.tab_rect("summons").center()

    base = game.capture()
    view0 = _view(base)
    lines = ["# 输入方式探测报告", "", f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- 初始视图：{view0}"]

    # First: can this process move the cursor at all? (Tells blocked input apart from a
    # game that ignores the events.)
    sx, sy = client.x + summons[0], client.y + summons[1]
    try:
        r = win32api.SetCursorPos((sx, sy))
        time.sleep(0.2)
        pos = win32api.GetCursorPos()
        lines.append(f"- 光标测试：SetCursorPos 返回 {r}，期望 ({sx}, {sy})，实际 {pos}")
    except Exception as exc:  # noqa: BLE001 - diagnostic
        lines.append(f"- 光标测试：失败 {type(exc).__name__}: {exc}")

    if not view0.startswith("items"):
        lines.append("- 交易窗口当前不在“物品”视图或不存在，未继续。")
        _write(lines)
        print("交易窗口不在物品视图，退出。")
        return 2

    methods = [
        ("SendInput（当前实现）", lambda x, y: _click_sendinput(game, x, y)),
        ("SetCursorPos+mouse_event", lambda x, y: _click_setcursor(game, client, x, y)),
        ("PostMessage", lambda x, y: _click_postmessage(game, win.hwnd, client, x, y)),
    ]
    accepted = []
    for name, click in methods:
        try:
            # The game sometimes swallows synthetic clicks; the tab click is idempotent, so each
            # attempt double-clicks it and verifies up to 4 times, with one warm-up click on open
            # ground after the first failure (all inside switch_view).
            _, mid = switch_view(game, summons, "summons", settle_s=0.8, view_of=_view, click=click)
            v1 = _view(mid)
            changed = v1.startswith("summons")
            lines.append(f"- {name}：点“召唤兽”后视图 = {v1}（{'切换成功' if changed else '没有切换'}）")
            if changed:
                accepted.append(name)
                _, back = switch_view(game, items, "items", settle_s=0.8, view_of=_view, click=click)
                v2 = _view(back)
                lines.append(f"  - 同方式点回“物品”后视图 = {v2}")
                if not v2.startswith("items"):
                    lines.append("  - 未能切回“物品”，请手动点回。")
                    break
        except Exception as exc:  # noqa: BLE001 - report which method failed
            lines.append(f"- {name}：失败 {type(exc).__name__}: {exc}")
            if not game.window_ok():
                lines.append("  - 游戏窗口已不在最前或已关闭，停止。")
                break
    lines += ["", "## 结论", f"- 游戏接受的输入方式：{', '.join(accepted) if accepted else '无'}", ""]
    _write(lines)
    print("\n".join(lines))
    return 0 if accepted else 5


def _write(lines: list[str]) -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if REPORT.exists():
        text = REPORT.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# 输入方式探测报告\n\n" + text
    REPORT.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    try:
        code = main()
    except BaseException:  # noqa: BLE001 - keep the failure on disk, not only in a closing console
        import traceback

        text = "## 运行出错\n\n```\n" + traceback.format_exc() + "\n```\n"
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        with REPORT.open("a", encoding="utf-8") as fh:
            fh.write("\n" + text)
        print(text)
        code = 3
    sys.exit(code)
