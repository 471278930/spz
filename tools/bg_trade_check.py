"""Background capture & cursor diagnostic for covered game windows.

Run from an Administrator terminal:

    python tools/bg_trade_check.py
    python tools/bg_trade_check.py --cursor-test --role 12007422
    python tools/bg_trade_check.py --server time
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mhxy_trade.aiming import SpriteFinder, aim_roi, locate  # noqa: E402
from mhxy_trade.assets import load_assets  # noqa: E402
from mhxy_trade.imaging import save_png  # noqa: E402
from mhxy_trade.layout import (  # noqa: E402
    Rect,
    cancel_button_rect,
    park_point,
    reset_trade_origin,
    silver_rect,
    slot_rect,
    trade_origin,
)
from mhxy_trade.server import set_server  # noqa: E402
from mhxy_trade.ui_state import checkbox_state, detect_view, trade_window_present  # noqa: E402
from mhxy_trade.winapi import (  # noqa: E402
    BackgroundGame,
    WM_MOUSEMOVE,
    _client_rect_screen,
    _make_lparam,
    _post_message,
    find_game_windows,
    parse_window_title,
)

WM_ACTIVATE = 0x0006
WA_ACTIVE = 1
WM_SETFOCUS = 0x0007
WM_ACTIVATEAPP = 0x001C
WM_SETCURSOR = 0x0020
WM_NCACTIVATE = 0x0086
HTCLIENT = 1
SMTO_ABORTIFHUNG = 0x0002


def _win32_helpers():
    u = ctypes.windll.user32
    u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    u.GetCursorPos.restype = wintypes.BOOL
    u.WindowFromPoint.argtypes = [wintypes.POINT]
    u.WindowFromPoint.restype = wintypes.HWND
    u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    u.GetAncestor.restype = wintypes.HWND
    u.GetForegroundWindow.argtypes = []
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowTextW.restype = ctypes.c_int
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetClassNameW.restype = ctypes.c_int
    u.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    u.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    return u


def _hwnd_desc(u, hwnd: int) -> str:
    if not hwnd:
        return "None"
    buf_t = ctypes.create_unicode_buffer(256)
    buf_c = ctypes.create_unicode_buffer(128)
    u.GetWindowTextW(hwnd, buf_t, len(buf_t))
    u.GetClassNameW(hwnd, buf_c, len(buf_c))
    return f"{hwnd:#x}({buf_c.value}:{buf_t.value!r})"


def _cursor_screen(u) -> tuple[int, int]:
    pt = wintypes.POINT()
    u.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def _cover_info(u, sx: int, sy: int, own_top: int) -> str:
    h = int(u.WindowFromPoint(wintypes.POINT(sx, sy)) or 0)
    top = int(u.GetAncestor(h, 2) or 0) if h else 0  # GA_ROOT = 2
    if top == own_top:
        return f"未遮挡({h:#x})"
    return f"被遮挡->top={_hwnd_desc(u, top)} child={_hwnd_desc(u, h)}"


def _best_arrow_raw(finder: SpriteFinder, frame: np.ndarray) -> tuple[float, int, int]:
    scores = cv2.matchTemplate(frame, finder._template, cv2.TM_SQDIFF_NORMED, mask=finder._mask)
    scores = np.nan_to_num(scores, nan=1.0, posinf=1.0, neginf=1.0)
    best, _, (bx, by), _ = cv2.minMaxLoc(scores)
    return float(best), int(bx), int(by)


def _run_cursor_test(bg: BackgroundGame, frame: np.ndarray, present: bool,
                     out_dir: Path, stamp: str, log_lines: list[str]) -> None:
    u = _win32_helpers()
    finder = SpriteFinder.from_assets()
    top_c = _client_rect_screen(bg.win.hwnd)
    child = bg._resolve_input_hwnd()
    child_c = _client_rect_screen(child)
    fg = int(u.GetForegroundWindow() or 0)
    px, py = _cursor_screen(u)

    def emit(line: str) -> None:
        print(line)
        log_lines.append(line)

    emit(f"  [cursor-test] top_client={top_c} child={child:#x} child_client={child_c}")
    emit(f"  [cursor-test] foreground={_hwnd_desc(u, fg)}")
    emit(f"  [cursor-test] 物理鼠标 screen=({px},{py}) -> 本窗口client=({px - top_c.x},{py - top_c.y})")

    points: list[tuple[str, tuple[int, int], bool]] = [
        ("park", park_point(), False),
        ("top_left", (200, 150), False),
    ]
    if present:
        sr = silver_rect("own")
        points = [
            ("park", park_point(), False),
            ("item0", slot_rect("other", 0).center(), False),
            ("cancel", cancel_button_rect().center(), False),
            ("silver_stage", (sr.x + sr.w + 10, sr.center()[1]), False),
            ("silver_center", sr.center(), True),
            ("top_left", (200, 150), False),
        ]

    # Baseline at park
    bg.move_to(*park_point())
    time.sleep(0.2)
    base_frame = bg.capture()
    fh, fw = base_frame.shape[:2]
    full_rect = Rect(0, 0, fw, fh)

    for name, (tx, ty), is_tf in points:
        sx, sy = top_c.x + tx, top_c.y + ty
        cover = _cover_info(u, sx, sy, bg.win.hwnd)
        emit(f"\n  >> 点位 {name} client=({tx},{ty}) screen=({sx},{sy}) [{cover}]")
        roi = aim_roi(Rect(tx, ty, 1, 1))
        for mode in ("move_to", "act_setcur_move", "move_path"):
            if mode == "move_to":
                bg.move_to(tx, ty)
            elif mode == "act_setcur_move":
                _, cx, cy = bg._to_input_coords(tx, ty)
                _post_message(child, WM_ACTIVATE, WA_ACTIVE, 0)
                _post_message(child, WM_SETCURSOR, child, HTCLIENT | (WM_MOUSEMOVE << 16))
                _post_message(child, WM_MOUSEMOVE, 0, _make_lparam(cx, cy))
                bg._pointer = (tx, ty)
            else:
                bg.move_to(*park_point())
                time.sleep(0.1)
                bg.move_path_to(tx, ty)
            time.sleep(0.18)
            f = bg.capture()
            roi_hit = finder.find(f, roi, text_field=is_tf)
            full_hit = finder.find(f, full_rect, text_field=False)
            raw_score, rx, ry = _best_arrow_raw(finder, f)
            # Pixel diff vs baseline inside roi (excluding park point itself)
            x0, y0 = max(0, roi.x), max(0, roi.y)
            x1, y1 = min(fw, roi.x + roi.w), min(fh, roi.y + roi.h)
            diff = np.abs(f[y0:y1, x0:x1].astype(np.int16) - base_frame[y0:y1, x0:x1].astype(np.int16)).max(axis=-1)
            dy, dx = np.where(diff > 25)
            bbox = f"({dx.min()+x0}..{dx.max()+x0},{dy.min()+y0}..{dy.max()+y0})" if len(dx) else "-"
            cpx, cpy = _cursor_screen(u)
            emit(
                f"     [{mode:15s}] roi_hit={roi_hit} full_hit={full_hit} "
                f"raw_best={raw_score:.4f}@({rx},{ry}) roi_diff>25={len(dx)}{bbox} "
                f"phys_client=({cpx - top_c.x},{cpy - top_c.y})"
            )
            if name in ("silver_stage", "silver_center") and mode in ("move_to", "act_setcur_move"):
                save_png(f, out_dir / f"bg-cur-{stamp}-{bg.win.hwnd:x}-{name}-{mode}.png")


def _probe_sequence(bg: BackgroundGame, finder: SpriteFinder, u, top_c: Rect,
                    label: str, pt: tuple[int, int], is_tf: bool,
                    out_dir: Path, stamp: str, emit, *,
                    send_activate: bool = False) -> None:
    fg_before = int(u.GetForegroundWindow() or 0)
    px, py = _cursor_screen(u)
    sx, sy = top_c.x + pt[0], top_c.y + pt[1]
    cover_before = _cover_info(u, sx, sy, bg.win.hwnd)
    emit(f"\n  [{label}] target={pt} activate={send_activate} [{cover_before}] "
         f"fg={_hwnd_desc(u, fg_before)} phys_client=({px - top_c.x},{py - top_c.y})")
    child = bg._resolve_input_hwnd()
    if send_activate:
        _post_message(child, WM_ACTIVATE, WA_ACTIVE, 0)
        time.sleep(0.05)
    bg.move_to(*park_point())
    time.sleep(0.25)
    bg.move_path_to(*pt)
    roi = aim_roi(Rect(pt[0], pt[1], 1, 1))
    t0 = time.monotonic()
    last_frame = None
    for target_t in (0.10, 0.30, 0.50):
        wait = target_t - (time.monotonic() - t0)
        if wait > 0:
            time.sleep(wait)
        f = bg.capture()
        last_frame = f
        roi_hit = finder.find(f, roi, text_field=is_tf)
        emit(f"     t={time.monotonic() - t0:.2f}s roi_hit={roi_hit}")
    # Also run exact aiming.locate() after a fresh park + move_path_to + 0.30s settle
    if send_activate:
        _post_message(child, WM_ACTIVATE, WA_ACTIVE, 0)
    bg.move_to(*park_point())
    time.sleep(0.25)
    bg.move_path_to(*pt)
    time.sleep(0.30)
    loc = locate(finder, roi, bg.capture, time.sleep, text_field=is_tf)
    fg_after = int(u.GetForegroundWindow() or 0)
    cover_after = _cover_info(u, sx, sy, bg.win.hwnd)
    top_rgb = tuple(round(float(v), 1) for v in last_frame[0:50].mean(axis=(0, 1))) if last_frame is not None else ()
    emit(f"     exact_locate(settle=0.30s, text_field={is_tf}) -> {loc} | "
         f"边框RGB={top_rgb} 抢焦点={fg_after != fg_before} 遮挡保持={cover_after == cover_before}")
    if loc is None and last_frame is not None:
        save_png(last_frame, out_dir / f"bg-watch-{stamp}-{label}.png")


def _run_watch_silver(bg: BackgroundGame, present: bool, out_dir: Path, stamp: str,
                      log_lines: list[str]) -> None:
    def emit(line: str) -> None:
        print(line)
        log_lines.append(line)

    if not present:
        emit("  [watch-silver] 未检测到交易窗口，跳过。")
        return
    u = _win32_helpers()
    finder = SpriteFinder.from_assets()
    top_c = _client_rect_screen(bg.win.hwnd)
    sr = silver_rect("own").center()

    emit("  === 阶段 1：终端在前，对比 银两框 无/有 WM_ACTIVATE ===")
    _probe_sequence(bg, finder, u, top_c, "p1_silver_no_act", sr, True, out_dir, stamp, emit, send_activate=False)
    _probe_sequence(bg, finder, u, top_c, "p1_silver_with_act", sr, True, out_dir, stamp, emit, send_activate=True)

    print("\n>>> 请立刻用鼠标点击上方的 12690565 窗口（把 12690565 切到最前），4 秒后自动复测 12007422 银两框 ...")
    for sec in (4, 3, 2, 1):
        print(f"    倒计时 {sec} 秒...", flush=True)
        time.sleep(1.0)

    emit("\n  === 阶段 2：12690565 在最前，对比 银两框 无/有 WM_ACTIVATE ===")
    _probe_sequence(bg, finder, u, top_c, "p2_silver_no_act", sr, True, out_dir, stamp, emit, send_activate=False)
    _probe_sequence(bg, finder, u, top_c, "p2_silver_with_act", sr, True, out_dir, stamp, emit, send_activate=True)


def _send_timeout(u, hwnd: int, msg: int, wparam: int, lparam: int) -> None:
    res = ctypes.c_size_t()
    u.SendMessageTimeoutW(hwnd, msg, wparam, lparam, SMTO_ABORTIFHUNG, 500, ctypes.byref(res))


def _run_msg_probe(bg: BackgroundGame, present: bool, log_lines: list[str]) -> None:
    def emit(line: str) -> None:
        print(line)
        log_lines.append(line)

    if not present:
        emit("  [msg-probe] 未检测到交易窗口，跳过。")
        return
    u = _win32_helpers()
    finder = SpriteFinder.from_assets()
    top_c = _client_rect_screen(bg.win.hwnd)
    child = bg._resolve_input_hwnd()
    sr = silver_rect("own").center()
    tl = (200, 150)
    pk = park_point()

    print("\n>>> 请立刻用鼠标点击上方的 12690565 窗口（把 12690565 切到最前），4 秒后自动探测 7 种消息（不点击、不按键）...")
    for sec in (4, 3, 2, 1):
        print(f"    倒计时 {sec} 秒...", flush=True)
        time.sleep(1.0)

    fg0 = int(u.GetForegroundWindow() or 0)
    sx, sy = top_c.x + sr[0], top_c.y + sr[1]
    cov0 = _cover_info(u, sx, sy, bg.win.hwnd)
    emit(f"\n  [msg-probe] 初始 fg={_hwnd_desc(u, fg0)} silver遮挡=[{cov0}]")

    def send_mode(mode: str, pt: tuple[int, int]) -> None:
        _, cx, cy = bg._to_input_coords(*pt)
        lp = _make_lparam(cx, cy)
        if mode == "M0_plain":
            _post_message(child, WM_MOUSEMOVE, 0, lp)
        elif mode == "M1_setcursor":
            _post_message(child, WM_SETCURSOR, child, HTCLIENT | (WM_MOUSEMOVE << 16))
            _post_message(child, WM_MOUSEMOVE, 0, lp)
        elif mode == "M2_sendmsg":
            _send_timeout(u, child, WM_MOUSEMOVE, 0, lp)
        elif mode == "M3_top_and_child":
            _post_message(bg.win.hwnd, WM_MOUSEMOVE, 0, _make_lparam(pt[0], pt[1]))
            _post_message(child, WM_MOUSEMOVE, 0, lp)
        elif mode == "M4_ncactivate":
            _post_message(child, WM_NCACTIVATE, 1, 0)
            _post_message(child, WM_MOUSEMOVE, 0, lp)
        elif mode == "M5_activateapp":
            _post_message(child, WM_ACTIVATEAPP, 1, 0)
            _post_message(child, WM_MOUSEMOVE, 0, lp)
        elif mode == "M6_setfocus":
            _post_message(child, WM_SETFOCUS, 0, 0)
            _post_message(child, WM_MOUSEMOVE, 0, lp)
        bg._pointer = pt

    pk_roi = aim_roi(Rect(pk[0], pk[1], 1, 1))
    tl_roi = aim_roi(Rect(tl[0], tl[1], 1, 1))
    sr_roi = aim_roi(Rect(sr[0], sr[1], 1, 1))

    for mode in ("M0_plain", "M1_setcursor", "M2_sendmsg", "M3_top_and_child",
                 "M4_ncactivate", "M5_activateapp", "M6_setfocus"):
        # Reset to uncovered park first
        bg.move_to(*pk)
        time.sleep(0.18)
        f_pk = bg.capture()
        pk_hit = finder.find(f_pk, pk_roi, text_field=False)

        # Test covered top_left (expects arrow)
        send_mode(mode, tl)
        time.sleep(0.18)
        f_tl = bg.capture()
        tl_hit = finder.find(f_tl, tl_roi, text_field=False)

        # Reset to park again, then test covered silver_center (expects I-beam)
        bg.move_to(*pk)
        time.sleep(0.18)
        send_mode(mode, sr)
        time.sleep(0.18)
        f_sr = bg.capture()
        sr_hit = finder.find(f_sr, sr_roi, text_field=True)

        fg_now = int(u.GetForegroundWindow() or 0)
        cov_now = _cover_info(u, sx, sy, bg.win.hwnd)
        stole = fg_now != fg0
        kept = cov_now == cov0
        emit(
            f"  [{mode:16s}] park={pk_hit is not None!s:5s} top_left={tl_hit} silver={sr_hit} "
            f"| 抢焦点={stole} 遮挡保持={kept}"
        )
        if stole or not kept:
            emit(f"  -> {mode} 抢了焦点或改变了遮挡，后续消息不再继续测试。")
            break


def main() -> int:
    parser = argparse.ArgumentParser(description="排查后台窗口 PrintWindow 截图、交易识别与鼠标消息")
    parser.add_argument("--server", choices=("changwan", "time"), default="changwan")
    parser.add_argument("--cursor-test", action="store_true",
                        help="仅发送后台鼠标移动消息（不点击、不按键），探测各点位是否显示游戏光标")
    parser.add_argument("--watch-silver", action="store_true",
                        help="按 runner 时序对比“终端在前”与“上方游戏窗口在前”时银两框与物品格的光标位置")
    parser.add_argument("--msg-probe", action="store_true",
                        help="上方窗口在前时，逐一测试 7 种非激活消息能否移动被遮挡区域的光标且不抢焦点")
    parser.add_argument("--role", default="", help="只测试窗口标题包含该关键字的窗口（如 12007422）")
    args = parser.parse_args()
    set_server(args.server)
    assets = load_assets()

    wins = find_game_windows()
    if not wins:
        print("没有找到任何梦幻西游窗口（请确认以管理员身份运行终端且游戏已打开）。")
        return 2

    if args.role:
        wins = [w for w in wins if args.role in w.title]
        if not wins:
            print(f"没有找到标题包含 {args.role!r} 的游戏窗口。")
            return 2

    out_dir = ROOT / "logs" / "diag"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_lines: list[str] = []

    def emit(line: str) -> None:
        print(line)
        log_lines.append(line)

    emit(f"找到 {len(wins)} 个游戏窗口（客户端：{args.server}）：")
    for w in wins:
        reset_trade_origin()
        srv, role = parse_window_title(w.title)
        bg = BackgroundGame(w)
        ok = bg.window_ok()
        emit(f"\n- {role or w.title}（{srv}，hwnd={w.hwnd:#x}，client={w.client}，window_ok={ok}）")
        if not ok:
            continue
        frame = bg.capture()
        out_path = out_dir / f"bg-check-{stamp}-{w.hwnd:x}.png"
        save_png(frame, out_path)
        present = trade_window_present(frame)
        scores = cv2.matchTemplate(np.ascontiguousarray(frame), np.ascontiguousarray(assets.title_band),
                                   cv2.TM_SQDIFF_NORMED)
        score, _, (x, y), _ = cv2.minMaxLoc(scores)
        band = frame[y:y + assets.title_band.shape[0], x:x + assets.title_band.shape[1]]
        delta = np.abs(band.astype(np.int16) - assets.title_band.astype(np.int16)).max(axis=-1)
        diff_px = int(np.count_nonzero(delta))
        max_d = int(delta.max()) if delta.size else 0
        emit(f"  截图已保存：{out_path}（尺寸 {frame.shape[1]}x{frame.shape[0]}）")
        emit(f"  trade_window_present={present}，origin={trade_origin()}，"
             f"标题栏最佳得分={score:.5f}@({x},{y})，差异像素={diff_px}，最大色差={max_d}")
        if present:
            try:
                view = detect_view(frame)
            except ValueError:
                view = "无法识别"
            emit(f"  视图={view}，己方确认={checkbox_state(frame, 'own', 'items')}，"
                 f"对方确认={checkbox_state(frame, 'other', 'items')}")
        if args.cursor_test:
            _run_cursor_test(bg, frame, present, out_dir, stamp, log_lines)
        if args.watch_silver:
            _run_watch_silver(bg, present, out_dir, stamp, log_lines)
        if args.msg_probe:
            _run_msg_probe(bg, present, log_lines)

    if args.cursor_test or args.watch_silver or args.msg_probe:
        prefix = "bg-msg" if args.msg_probe else ("bg-watch" if args.watch_silver else "bg-cursor")
        report_path = out_dir / f"{prefix}-{stamp}.txt"
        report_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
        print(f"\n诊断日志已保存：{report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
