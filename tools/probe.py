"""Gate probe: does a real capture of the game match the reference screenshot pixel-for-pixel?

Run with the bot account's tab in front and a trade window open:  python tools/probe.py
Appends results to docs/superpowers/probe-report.md and saves captures to probe_out/.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import layout, ui_state  # noqa: E402
from mhxy_trade.assets import load_assets  # noqa: E402
from mhxy_trade.imaging import load_png, locate_exact, save_png  # noqa: E402
from mhxy_trade.layout import CLIENT_SIZE, SCREENSHOT_CLIENT_ORIGIN  # noqa: E402
from mhxy_trade.model import Image, Rect  # noqa: E402

# The five static regions are the product's own layout rects, so the probe cannot drift from what the program
# checks at run time.  layout returns client-area coordinates; the client area is exactly the reference screenshot
# (SCREENSHOT_CLIENT_ORIGIN is (0, 0)), so they are also screenshot coordinates.
REGIONS = {
    "title_band": layout.title_band_rect(),
    "btn_items": layout.tab_rect("items"),
    "btn_summons": layout.tab_rect("summons"),
    "btn_trade": layout.trade_button_rect(),
    "btn_cancel": layout.cancel_button_rect(),
}
# The 交易 button has two legitimate looks (grey while unavailable, dark red once enabled), so it is
# matched against either asset; the other four regions stay strict single-reference comparisons.
STRICT_REGIONS = {name: rect for name, rect in REGIONS.items() if name != "btn_trade"}
TRADE_BUTTON_REGION = REGIONS["btn_trade"]
TRADE_BUTTON_STATE_ZH = {"enabled": "可用（深红，已启用）", "disabled": "灰显（不可用）"}
LEFT_PANEL = Rect(107, 135, 270, 250)  # region expected to change when switching 物品 -> 召唤兽
SEARCH_RADIUS = 12
METHODS = ("grab", "printwindow")
FOREGROUND_WAIT_S = 10
CAPTURE_NOT_FOREGROUND_MSG = "游戏窗口在采集前不在最前，未采集；请先点一下游戏窗口再重试。"
VIEW_ATTEMPTS = 4
VIEW_CLICK_SETTLE_S = 0.5
TAB_CLICK_GAP_S = 0.15


class ForegroundGateError(RuntimeError):
    """The game window is not in front, so a capture would grab whatever window covers it."""


def ensure_foreground(game, timeout_s: float = FOREGROUND_WAIT_S, clock=None) -> None:
    """Wait for ``game.window_ok()`` to be true, or raise ForegroundGateError.

    This is the click phase's own wait (``winapi.wait_for_foreground``), so the Chinese instruction
    is printed once.  ``clock`` is injectable for tests, which must not wait in real time.
    """
    from mhxy_trade import winapi

    if not winapi.wait_for_foreground(
            game, timeout_s, clock,
            on_wait=lambda: print(winapi.foreground_hint(timeout_s))):
        raise ForegroundGateError(
            f"游戏窗口在 {timeout_s:g} 秒内没有来到最前，未采集；请先点一下游戏窗口再重试。")


def require_foreground(game) -> None:
    """Cheap one-call re-check immediately before a capture; raise the same error if it is covered."""
    if not game.window_ok():
        raise ForegroundGateError(CAPTURE_NOT_FOREGROUND_MSG)


def switch_view(game, point: tuple[int, int], target: str, *, attempts: int = VIEW_ATTEMPTS,
                settle_s: float = VIEW_CLICK_SETTLE_S, view_of=None, sleep=None,
                on_click=None, click=None,
                warm_up: tuple[int, int] | None = None) -> tuple[bool, Image | None]:
    """Click the view tab at ``point`` until a fresh capture shows ``target``.

    The game sometimes swallows synthetic clicks (the window was just activated, or the human moved
    the mouse at that moment); trusting a single click would make this diagnostic report a spurious
    failure.  Each attempt clicks the tab, clicks it again after ``TAB_CLICK_GAP_S`` (harmless when
    the first one worked), waits ``settle_s`` and verifies.  After the first failed attempt one
    click on open ground (``layout.warmup_point()`` unless ``warm_up`` is given) gives the window
    focus, so the following clicks land.  Up to ``attempts`` attempts in total.  Returns
    ``(switched, last_frame)``.  ``view_of``, ``sleep``, ``on_click`` and ``click`` are injectable
    so tests never touch a window.
    """
    view_of = ui_state.detect_view if view_of is None else view_of
    sleep = time.sleep if sleep is None else sleep
    click = game.click if click is None else click
    warm_up = layout.warmup_point() if warm_up is None else warm_up
    frame: Image | None = None
    warmed_up = False
    for attempt in range(attempts):
        click(*point)
        if on_click is not None:
            on_click()
        sleep(TAB_CLICK_GAP_S)
        click(*point)
        sleep(settle_s)
        frame = game.capture()
        try:
            if view_of(frame) == target:
                return True, frame
        except ValueError:
            pass
        if not warmed_up and attempt + 1 < attempts:
            click(*warm_up)
            sleep(settle_s)
            warmed_up = True
    return False, frame


def observe_trade_button(frame: Image, origin: tuple[int, int],
                         radius: int = SEARCH_RADIUS) -> tuple[str, tuple[int, int] | None, dict[str, int]]:
    """State of the 交易 button in ``frame``: ``(state, hit, diffs)``.

    ``state`` is "enabled", "disabled" or "unknown".  Either legitimate variant is accepted (the grey
    disabled button and the dark-red enabled one), each compared pixel-for-pixel exactly like the four
    strict regions.  ``diffs`` holds the per-variant difference count at the provisional origin, for
    the report.  ``hit`` is the top-left where the matched variant was found within ``radius``.
    """
    r = TRADE_BUTTON_REGION
    prov = Rect(r.x - origin[0], r.y - origin[1], r.w, r.h)
    assets = load_assets()
    variants = (("enabled", assets.trade_button_enabled),
                ("disabled", assets.trade_button_disabled))
    diffs: dict[str, int] = {}
    for state, patch in variants:
        if prov.y + prov.h <= frame.shape[0] and prov.x + prov.w <= frame.shape[1]:
            diffs[state] = int(np.count_nonzero(prov.crop(frame) != patch))
        else:
            diffs[state] = -1
    for state, patch in variants:
        hit = locate_exact(frame, patch, (prov.x, prov.y), radius)
        if hit is not None:
            return state, hit, diffs
    return "unknown", None, diffs


def _abort_not_foreground(lines: list[str], error: Exception) -> int:
    lines += [f"- (d) {error}", ""]
    _write_report(lines)
    print(f"未采集：{error}")
    return 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="探测真实窗口截图是否与参考截图逐像素一致，并测试点击。")
    ap.add_argument("--hwnd", type=lambda s: int(s, 0), help="候选窗口多于一个时，指定窗口句柄")
    ap.add_argument("--no-click", action="store_true", help="只截图比较，不点击")
    ap.add_argument("--out", default=str(ROOT / "probe_out"), help="截图输出目录")
    args = ap.parse_args(argv)

    from mhxy_trade import winapi

    wins = winapi.find_game_windows()
    if not wins:
        print("未找到游戏窗口（进程 mhtab.exe / mhmain.exe 的可见顶层窗口）。请先启动游戏并保持窗口可见。")
        return 1
    if args.hwnd is not None:
        wins = [w for w in wins if w.hwnd == args.hwnd]
        if not wins:
            print(f"候选窗口中没有句柄 {args.hwnd:#x}。")
            return 1
    lines = [f"## 探测 {datetime.now():%Y-%m-%d %H:%M:%S}", ""]
    lines.append(f"- (a) 候选窗口数: {len(wins)}")
    for w in wins:
        lines.append(f"  - hwnd={w.hwnd:#x} pid={w.pid} cls={w.cls} title={w.title!r} client(屏幕)={w.client}")
    if len(wins) > 1:
        print("发现多个候选窗口，请用 --hwnd 指定其中一个：")
        for w in wins:
            print(f"  {w.hwnd:#x}  {w.title}")
        _write_report(lines + ["- 多个候选窗口，未继续", ""])
        return 2
    win = wins[0]
    # Synthetic input is silently dropped by UIPI when the elevated game meets a non-elevated
    # helper, so refuse before any capture/click rather than reporting a misleading result.
    try:
        winapi.check_input_elevation(win.pid)
    except winapi.ElevationMismatch as e:
        print(str(e))
        return 2
    scale = winapi.dpi_scale_percent(win.hwnd)
    lines.append(f"- (b) 客户区尺寸: {win.client.w}x{win.client.h}"
                 + ("" if (win.client.w, win.client.h) == CLIENT_SIZE
                    else f"  **不是 {CLIENT_SIZE[0]}x{CLIENT_SIZE[1]}，需报告用户**"))
    lines.append(f"- (e) DPI 缩放: {scale}%" + ("" if scale == 100 else "  **必须为 100%**"))
    lines.append("- 静态区域正好是程序运行时使用的五个区域：交易框标题栏和四个按钮（物品/召唤兽/交易/取消）；"
                 "对方姓名、等级文字、游戏场景和交易框半透明边缘是动态的，已排除。")

    # grab captures the screen, not the window surface: if another window covers the game, every
    # capture is garbage.  Gate both click and --no-click runs on the window actually being in front.
    probe_game = winapi.LiveGame(win, "grab")  # only window_ok() is used for the gate
    try:
        ensure_foreground(probe_game)
    except ForegroundGateError as e:
        return _abort_not_foreground(lines, e)

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    ref = load_png(sorted((ROOT / "docs" / "reference" / "screenshots").glob("01-*.png"))[0])
    ox, oy = SCREENSHOT_CLIENT_ORIGIN

    gate_ok = False
    best_method = None
    for method in METHODS:
        try:
            require_foreground(probe_game)
        except ForegroundGateError as e:
            return _abort_not_foreground(lines, e)
        try:
            frame = winapi.capture_client(win, method)
        except Exception as e:  # noqa: BLE001 - report any capture failure
            lines.append(f"- 截图方式 {method}: 失败 {type(e).__name__}: {e}")
            continue
        save_png(frame, out / f"client_{method}.png")
        lines.append(f"- 截图方式 {method}: 形状 {frame.shape}")
        offsets = set()
        all_zero = True
        for name, r in STRICT_REGIONS.items():
            patch = r.crop(ref)
            prov = Rect(r.x - ox, r.y - oy, r.w, r.h)
            if prov.y + prov.h <= frame.shape[0] and prov.x + prov.w <= frame.shape[1]:
                diff = int(np.count_nonzero(prov.crop(frame) != patch))
            else:
                diff = -1
            hit = locate_exact(frame, patch, (prov.x, prov.y), SEARCH_RADIUS)
            if hit is None:
                all_zero = False
                lines.append(f"  - {name}: 临时原点处差异 {diff} 字节; ±{SEARCH_RADIUS}px 内未找到精确匹配")
            else:
                offsets.add((r.x - hit[0], r.y - hit[1]))
                lines.append(f"  - {name}: 临时原点处差异 {diff} 字节; 精确匹配于 {hit}, 推得原点 {(r.x - hit[0], r.y - hit[1])}")
        # 交易 has two legitimate variants; a live gate must pass on either one and report which it saw.
        state, hit, diffs = observe_trade_button(frame, (ox, oy))
        r = TRADE_BUTTON_REGION
        if hit is None:
            all_zero = False
            lines.append(f"  - btn_trade: 状态未知; 临时原点处差异 可用 {diffs['enabled']} / "
                         f"灰显 {diffs['disabled']} 字节; ±{SEARCH_RADIUS}px 内未找到任一变体的精确匹配")
        else:
            offsets.add((r.x - hit[0], r.y - hit[1]))
            lines.append(f"  - btn_trade: 状态{TRADE_BUTTON_STATE_ZH[state]}; 临时原点处差异 {diffs[state]} 字节; "
                         f"精确匹配于 {hit}, 推得原点 {(r.x - hit[0], r.y - hit[1])}")
        consistent = all_zero and len(offsets) == 1
        lines.append(f"  - (c) {method} 静态区域差异为 0: {'是' if consistent else '否'}"
                     + (f"; 截图原点 = {next(iter(offsets))}" if consistent else ""))
        if consistent and not gate_ok:
            gate_ok, best_method = True, method
    if not gate_ok:
        lines += ["- **闸门失败：没有任何截图方式的静态区域差异为 0。停止，向用户报告。**", ""]
        _write_report(lines)
        print("闸门失败，详见 docs/superpowers/probe-report.md")
        return 3

    if args.no_click:
        lines += ["- (d) 已跳过点击（--no-click）", ""]
        _write_report(lines)
        return 0

    game = winapi.LiveGame(win, best_method)
    if not winapi.wait_for_foreground(
            game, FOREGROUND_WAIT_S,
            on_wait=lambda: print(winapi.foreground_hint(FOREGROUND_WAIT_S))):
        lines += [f"- (d) 游戏窗口在 {FOREGROUND_WAIT_S:g} 秒内没有来到最前，已跳过点击。", ""]
        _write_report(lines)
        print("游戏窗口不在最前，无法点击。")
        return 4

    def client_pos(name: str):
        r = REGIONS[name]
        return Rect(r.x - ox, r.y - oy, r.w, r.h).center()

    panel = Rect(LEFT_PANEL.x - ox, LEFT_PANEL.y - oy, LEFT_PANEL.w, LEFT_PANEL.h)
    clicked_summons = False

    def _mark_summons_clicked() -> None:
        nonlocal clicked_summons
        clicked_summons = True

    try:
        before = panel.crop(game.capture()).copy()
        summons_switched, mid_frame = switch_view(
            game, client_pos("btn_summons"), "summons", on_click=_mark_summons_clicked)
        save_png(mid_frame, out / "after_click_summons.png")
        changed = not np.array_equal(panel.crop(mid_frame), before)
        items_switched, after_frame = switch_view(game, client_pos("btn_items"), "items")
    except winapi.GameWindowNotReady as e:
        note = "；“召唤兽”标签可能仍处于选中状态，请手动点回“物品”" if clicked_summons else ""
        lines += [f"- (d) 中止：游戏窗口不再可用（{e}），未再发送输入{note}", ""]
        _write_report(lines)
        print(f"游戏窗口不在最前或已关闭，探测中止{note}。")
        return 4
    save_png(after_frame, out / "after_click_items.png")
    restored = np.array_equal(panel.crop(after_frame), before)
    lines.append(f"- (d) 点“召唤兽”后左侧面板变化: {'是' if changed else '否'}"
                 f"（视图验证{'成功' if summons_switched else '失败'}）; "
                 f"点“物品”后恢复原样: {'是' if restored else '否'}"
                 f"（视图验证{'成功' if items_switched else '失败'}）")
    lines.append("  - 请人工查看 probe_out/after_click_summons.png 确认左侧为 3 行文字")
    lines.append("")
    _write_report(lines)
    print("完成，详见 docs/superpowers/probe-report.md")
    return 0 if (changed and restored) else 5


def _write_report(lines: list[str]) -> None:
    path = ROOT / "docs" / "superpowers" / "probe-report.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if path.exists():
        text = path.read_text(encoding="utf-8") + "\n" + text
    else:
        text = "# 探测报告\n\n" + text
    path.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    sys.exit(main())
