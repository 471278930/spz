"""只截屏、不发任何输入的畅玩服无损截图采集工具。

用法：
    python tools/capture_changwan.py                   # 交互式逐张引导采集全部 8 张
    python tools/capture_changwan.py --list            # 列出全部 8 张截图及采集状态
    python tools/capture_changwan.py 01-trade-empty    # 单独补采指定的一张或多张
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mhxy_trade import winapi  # noqa: E402
from mhxy_trade.imaging import save_png  # noqa: E402
from mhxy_trade.layout import CLIENT_SIZE  # noqa: E402
from mhxy_trade.model import Clock, Image, Rect  # noqa: E402

DEFAULT_OUT = ROOT / "docs" / "reference" / "screenshots" / "changwan"

SHOTS: tuple[tuple[str, str, str], ...] = (
    (
        "01-trade-empty",
        "空交易窗（双方未勾确认）",
        "打开畅玩服交易窗口，保持在“物品”页，双方不放东西、都不勾选确认；把鼠标移到交易窗外的空地上。",
    ),
    (
        "02-trade-other-confirmed",
        "交易窗（对方放物品并确认）",
        "在“物品”页让对方放至少 1 件物品并勾选确认，己方不勾选；把鼠标移到交易窗外的空地上。",
    ),
    (
        "03-trade-both-confirmed",
        "交易窗（双方确认，“交易”按钮亮起）",
        "在“物品”页己方随便输入一个银两（如 1 或 100）并勾选确认，此时双方都已确认、“交易”按钮应亮起可用；把鼠标移到交易窗外的空地上。（截完后手动点取消即可，不用成交）",
    ),
    (
        "04-trade-summons",
        "交易窗（召唤兽页）",
        "把交易窗口切到“召唤兽”页，让对方放至少 1 只召唤兽并勾选确认，己方空着不勾选；把鼠标移到交易窗外的空地上。",
    ),
    (
        "05-trade-tooltip",
        "交易窗（物品悬停提示框）",
        "在“物品”页让对方第 1 格放一件物品，切到游戏窗口后把鼠标停在对方第 1 格物品上，让悬停提示框稳定显示出来。",
    ),
    (
        "06-bag-open",
        "单独打开背包",
        "关闭交易窗，按 Alt+E 单独打开背包，第 1、2 格放好两面存仓导标旗，其余格子尽量留几个空格；把鼠标移到背包外的空地上。",
    ),
    (
        "07-warehouse-open",
        "打开仓库（停在仓库1）",
        "打开仓库，停在“仓库1”，确保右侧背包第 1、2 格仍是两面导标旗，底部仓库页签面板保持展开（能看到多行仓库和绿字满仓更好）；把鼠标移到仓库外的空地上。",
    ),
    (
        "08-warehouse-empty-page",
        "仓库全空页",
        "在仓库里切到一页全空的仓库（例如仓库2或任意全空页），底部仓库页签面板保持展开；把鼠标移到仓库外的空地上。",
    ),
)

SHOT_BY_NAME: dict[str, tuple[str, str]] = {
    name: (title, instruction) for name, title, instruction in SHOTS
}


class CaptureError(RuntimeError):
    """本次截图未成功完成（游戏窗口未前置或中途离开最前）。"""


def _select_window(hwnd: int | None) -> winapi.GameWindow | None:
    wins = winapi.find_game_windows()
    if not wins:
        print("未找到游戏窗口（进程 mhtab.exe / mhmain.exe 的可见顶层窗口）。请先打开畅玩服游戏窗口。")
        return None
    if hwnd is not None:
        wins = [w for w in wins if w.hwnd == hwnd]
        if not wins:
            print(f"候选窗口中没有句柄 {hwnd:#x}。")
            return None
    if len(wins) > 1:
        print("发现多个游戏窗口，请用 --hwnd 指定畅玩服窗口：")
        for w in wins:
            print(f"  {w.hwnd:#x}  {w.title}  ({w.client.w}x{w.client.h})")
        return None
    return wins[0]


def _detect_cursor(frame: Image) -> tuple[int, int, float] | None:
    try:
        from mhxy_trade.aiming import SpriteFinder

        finder = SpriteFinder.from_assets()
        return finder.find(frame, Rect(0, 0, frame.shape[1], frame.shape[0]))
    except Exception:  # noqa: BLE001 - cursor check is diagnostic only
        return None


def capture_one(
    game: winapi.LiveGame,
    out_dir: Path,
    name: str,
    *,
    wait_s: float,
    settle_s: float,
    clock: Clock | None = None,
    check_cursor: bool = True,
) -> Path:
    ready = winapi.wait_for_foreground(
        game,
        wait_s,
        clock,
        on_wait=lambda: print(winapi.foreground_hint(wait_s)),
    )
    if not ready:
        raise CaptureError(f"游戏窗口在 {wait_s:g} 秒内没有来到最前，未采集 {name}。")
    if settle_s > 0:
        (clock.sleep if clock is not None else time.sleep)(settle_s)
    if not game.window_ok():
        raise CaptureError(f"采集 {name} 前游戏窗口离开了最前，未保存。")

    try:
        frame = game.capture()
    except (winapi.GameWindowNotReady, OSError) as exc:
        raise CaptureError(f"采集 {name} 时无法读取游戏画面：{exc}") from exc
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.png"
    save_png(frame, path)

    h, w = frame.shape[:2]
    print(f"已保存：{path}（尺寸 {w}x{h}）")
    if (w, h) != CLIENT_SIZE:
        print(f"注意：当前客户区尺寸为 {w}x{h}，与参考尺寸 {CLIENT_SIZE[0]}x{CLIENT_SIZE[1]} 不同。")

    if check_cursor:
        hit = _detect_cursor(frame)
        if hit is not None:
            cx, cy, score = hit
            print(f"光标检查：已识别到与时间服一致的游戏光标于 ({cx}, {cy})（匹配分 {score:.4f}）")
        else:
            print("光标检查：未在当前画面中匹配到时间服箭头光标（如鼠标在窗外或停在输入框上属正常）")
    return path


def _print_list(out_dir: Path) -> None:
    print(f"畅玩服无损截图清单（输出目录：{out_dir}）：")
    for idx, (name, title, _inst) in enumerate(SHOTS, 1):
        status = "[已存在]" if (out_dir / f"{name}.png").exists() else "[未采集]"
        print(f"  {idx}. {status} {name} — {title}")


def _print_summary(out_dir: Path) -> None:
    done = sum(1 for name, _, _ in SHOTS if (out_dir / f"{name}.png").exists())
    print(f"采集汇总：已完成 {done}/{len(SHOTS)} 张（目录：{out_dir}）")


def main(
    argv=None,
    *,
    clock: Clock | None = None,
    input_fn: Callable[[str], str] = input,
) -> int:
    ap = argparse.ArgumentParser(
        description="畅玩服无损截图采集工具（只截屏，不发送任何鼠标键盘输入）。"
    )
    ap.add_argument("shots", nargs="*", help="指定要采集的截图名称（留空则进入逐张引导模式）")
    ap.add_argument("--list", action="store_true", help="列出全部 8 张截图及当前状态")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="截图保存目录")
    ap.add_argument("--hwnd", type=lambda s: int(s, 0), help="多个游戏窗口时指定句柄")
    ap.add_argument("--wait", type=float, default=30.0, help="等待游戏切到最前的超时秒数（默认 30）")
    ap.add_argument("--settle", type=float, default=0.8, help="窗口到最前后等待截图的秒数（默认 0.8）")
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    for name in args.shots:
        if name not in SHOT_BY_NAME:
            print(f"未知的截图名称：{name}。可用 --list 查看全部名称。")
            return 2

    if args.list:
        _print_list(out_dir)
        return 0

    win = _select_window(args.hwnd)
    if win is None:
        return 2

    try:
        winapi.check_input_elevation(win.pid)
    except winapi.ElevationMismatch:
        print("提示：游戏以管理员身份运行、本工具未以管理员运行；仅截屏不受影响，可继续采集。")

    scale = winapi.dpi_scale_percent(win.hwnd)
    print(
        f"已选中游戏窗口：hwnd={win.hwnd:#x} pid={win.pid} title={win.title!r} "
        f"客户区={win.client.w}x{win.client.h} DPI={scale}%"
    )
    if scale != 100:
        print(f"警告：当前 DPI 缩放为 {scale}%，建议使用 100% 缩放。")

    game = winapi.LiveGame(win, "grab", clock=clock)

    if args.shots:
        for name in args.shots:
            title, instruction = SHOT_BY_NAME[name]
            print(f"\n[{name}] {title}")
            print(f"操作提示：{instruction}")
            try:
                capture_one(
                    game,
                    out_dir,
                    name,
                    wait_s=args.wait,
                    settle_s=args.settle,
                    clock=clock,
                )
            except CaptureError as exc:
                print(f"采集失败：{exc}")
                return 2
        _print_summary(out_dir)
        return 0

    for idx, (name, title, instruction) in enumerate(SHOTS, 1):
        status = "[已存在]" if (out_dir / f"{name}.png").exists() else "[未采集]"
        print(f"\n[{idx}/{len(SHOTS)}] {status} {name} — {title}")
        print(f"操作提示：{instruction}")
        while True:
            try:
                ans = input_fn("准备好后按回车开始等待切到游戏窗口（输入 s 跳过，q 退出）：").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print("\n已退出采集。")
                _print_summary(out_dir)
                return 0
            if ans == "q":
                _print_summary(out_dir)
                return 0
            if ans == "s":
                print(f"已跳过 {name}")
                break
            try:
                capture_one(
                    game,
                    out_dir,
                    name,
                    wait_s=args.wait,
                    settle_s=args.settle,
                    clock=clock,
                )
                break
            except CaptureError as exc:
                print(f"采集失败：{exc}，请重试或输入 s 跳过。")

    _print_summary(out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
