"""Gate probe: does a real capture of the game match the reference screenshot pixel-for-pixel?

Run with the bot account's tab in front and a trade window open:  python tools/probe.py
It only captures and compares; it never sends any input.
Appends results to docs/superpowers/probe-report.md and saves captures to probe_out/.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade import layout  # noqa: E402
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
SEARCH_RADIUS = 12
METHODS = ("grab", "printwindow")
FOREGROUND_WAIT_S = 10
CAPTURE_NOT_FOREGROUND_MSG = "游戏窗口在采集前不在最前，未采集；请先点一下游戏窗口再重试。"


class ForegroundGateError(RuntimeError):
    """The game window is not in front, so a capture would grab whatever window covers it."""


def ensure_foreground(game, timeout_s: float = FOREGROUND_WAIT_S, clock=None) -> None:
    """Wait for ``game.window_ok()`` to be true, or raise ForegroundGateError.

    This is the probe's own wait (``winapi.wait_for_foreground``), so the Chinese instruction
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
    ap = argparse.ArgumentParser(description="探测真实窗口截图是否与参考截图逐像素一致（只截图，不发送任何输入）。")
    ap.add_argument("--hwnd", type=lambda s: int(s, 0), help="候选窗口多于一个时，指定窗口句柄")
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
    # The game runs elevated: a non-elevated helper would be refused the same way the real run is, so
    # fail the same way here instead of reporting a result the real run could not reproduce.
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
    # capture is garbage.  Gate the run on the window actually being in front.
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

    lines += [f"- (d) 截图方式 {best_method} 通过闸门；本工具不发送任何输入", ""]
    _write_report(lines)
    print("完成，详见 docs/superpowers/probe-report.md")
    return 0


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
