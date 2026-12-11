"""Background chat-input capability probe for 梦幻西游 (covered / non-foreground window).

Run from an administrator terminal while the game window is NOT minimized and is covered by
another window (e.g. this terminal or another game window):

    python tools/bg_chat_probe.py
    python tools/bg_chat_probe.py --send-enter --text "测试"

Never moves the physical OS cursor, never calls SetForegroundWindow / SendInput, and never clicks
trade / bag / confirm controls. Saves crops and a report under probe_out/bg_chat/.
"""
from __future__ import annotations

import argparse
import ctypes
import sys
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mhxy_trade import server as server_mod  # noqa: E402
from mhxy_trade import winapi  # noqa: E402
from mhxy_trade.aiming import AIM_TOL, LOCATE_WAIT_S, SpriteFinder, aim  # noqa: E402
from mhxy_trade.imaging import save_png  # noqa: E402
from mhxy_trade.layout import park_point  # noqa: E402
from mhxy_trade.model import Image, Rect  # noqa: E402

_user32 = ctypes.windll.user32
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Explicit 64-bit safe Win32 signatures
_user32.IsWindowUnicode.restype = wintypes.BOOL
_user32.IsWindowUnicode.argtypes = [wintypes.HWND]
_user32.WindowFromPoint.restype = wintypes.HWND
_user32.WindowFromPoint.argtypes = [wintypes.POINT]
_user32.GetAncestor.restype = wintypes.HWND
_user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_GA_ROOT = 2
_user32.PostMessageA.restype = wintypes.BOOL
_user32.PostMessageA.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
_user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.argtypes = []
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.argtypes = []
_user32.GetClipboardData.restype = wintypes.HANDLE
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
_user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]

_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_IME_CHAR = 0x0286
WM_PASTE = 0x0302
SMTO_ABORTIFHUNG = 0x0002

VK_BACK = 0x08
VK_RETURN = 0x0D
VK_CONTROL = 0x11
VK_END = 0x23
VK_A = 0x41
VK_V = 0x56

# Measured on reference 1036x831 screenshots:
CHAT_INPUT_RECTS: dict[str, Rect] = {
    "time": Rect(100, 802, 502, 21),
    "changwan": Rect(89, 801, 371, 23),
}
CHAT_STRIP_RECT = Rect(0, 785, 620, 46)


def _get_clipboard_text() -> str | None:
    if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not _user32.OpenClipboard(0):
        return None
    try:
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def _set_clipboard_text(text: str) -> bool:
    raw = (text + "\x00").encode("utf-16-le")
    for _ in range(5):
        if _user32.OpenClipboard(0):
            break
        time.sleep(0.03)
    else:
        return False
    hmem = 0
    try:
        _user32.EmptyClipboard()
        hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
        if not hmem:
            return False
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            _kernel32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, raw, len(raw))
        finally:
            _kernel32.GlobalUnlock(hmem)
        if not _user32.SetClipboardData(CF_UNICODETEXT, hmem):
            _kernel32.GlobalFree(hmem)
            return False
        hmem = 0  # owned by system after SetClipboardData succeeds
        return True
    finally:
        if hmem:
            _kernel32.GlobalFree(hmem)
        _user32.CloseClipboard()


def _key_lparam(vk: int, *, up: bool = False) -> int:
    sc = winapi._scan_code(vk)
    return winapi._key_lparam(sc, up=up)


def _tap_vk(child: int, vk: int, hold_s: float = 0.03) -> None:
    winapi.BackgroundGame._ensure_bg_active(child)
    _user32.PostMessageW(child, WM_KEYDOWN, vk, _key_lparam(vk))
    time.sleep(hold_s)
    _user32.PostMessageW(child, WM_KEYUP, vk, _key_lparam(vk, up=True))
    time.sleep(0.02)


def _chord_ctrl(child: int, vk: int) -> None:
    winapi.BackgroundGame._ensure_bg_active(child)
    _user32.PostMessageW(child, WM_KEYDOWN, VK_CONTROL, _key_lparam(VK_CONTROL))
    time.sleep(0.03)
    _user32.PostMessageW(child, WM_KEYDOWN, vk, _key_lparam(vk))
    time.sleep(0.05)
    _user32.PostMessageW(child, WM_KEYUP, vk, _key_lparam(vk, up=True))
    time.sleep(0.03)
    _user32.PostMessageW(child, WM_KEYUP, VK_CONTROL, _key_lparam(VK_CONTROL, up=True))
    time.sleep(0.03)


def _interior(rect: Rect) -> Rect:
    # Trim 3 px border to compare only the dark interior of the chat box
    return Rect(rect.x + 3, rect.y + 3, max(1, rect.w - 6), max(1, rect.h - 6))


def _diff_pixels(a: Image, b: Image, rect: Rect, threshold: int = 20) -> int:
    ca = rect.crop(a).astype(np.int16)
    cb = rect.crop(b).astype(np.int16)
    return int((np.abs(ca - cb).max(axis=2) > threshold).sum())


def _aim_and_click_chat(game: winapi.BackgroundGame, finder: SpriteFinder, chat_rect: Rect,
                        out_dir: Path, log_lines: list[str]) -> bool:
    cx, cy = chat_rect.center()
    # First probe what cursor is visible directly over the chat box
    game.move_to(*park_point())
    time.sleep(0.25)
    game.move_path_to(cx, cy)
    time.sleep(0.25)
    direct_frame = game.capture()
    save_png(CHAT_STRIP_RECT.crop(direct_frame), out_dir / "cursor_direct.png")
    roi = Rect(cx - 90, max(0, cy - 90), 181, min(direct_frame.shape[0] - max(0, cy - 90), 181))
    arrow_hit = finder._find_arrow(direct_frame, roi)
    ibeam_hit = finder._find_ibeam(direct_frame, roi) if finder._ibeam is not None else None
    log_lines.append(f"直接移到聊天框中心 {(cx, cy)}：arrow={arrow_hit}, ibeam={ibeam_hit}")

    # Stage arrow ABOVE the chat box (y=755) so the 27x27 sprite is never clipped by y=831
    stage = Rect(cx - 4, 755, 9, 9)
    game.move_to(*park_point())
    time.sleep(0.2)
    game.move_path_to(*stage.center())
    time.sleep(0.2)

    def _cap():
        return game.capture()

    def _mv(px: int, py: int) -> bool:
        game.move_path_to(px, py)
        return True

    staged = aim(stage, finder=finder, capture=_cap, pointer=game.pointer_client,
                 move=_mv, sleep=time.sleep, tol=(AIM_TOL, AIM_TOL), text_field=False)
    log_lines.append(f"上方中转瞄准 stage={stage.center()} -> outcome={staged.outcome}, "
                     f"tip={staged.tip}, pointer={staged.pointer}, errors={staged.errors}")
    if staged.outcome == "aimed" and staged.tip is not None and staged.pointer is not None:
        dx = cx - staged.tip[0]
        dy = cy - staged.tip[1]
        game.move_path_to(staged.pointer[0] + dx, staged.pointer[1] + dy)
        time.sleep(LOCATE_WAIT_S)
        stepped_frame = game.capture()
        save_png(CHAT_STRIP_RECT.crop(stepped_frame), out_dir / "cursor_after_step.png")
        game.press()
        time.sleep(0.25)
        game.move_to(*park_point())
        time.sleep(0.25)
        return True

    # Fallback: press directly at center if staging failed
    log_lines.append("上方中转瞄准未收敛，改用中心直接点击兜底")
    game.move_to(cx, cy)
    time.sleep(0.2)
    game.press()
    time.sleep(0.25)
    game.move_to(*park_point())
    time.sleep(0.25)
    return False


def _clear_chat(child: int, game: winapi.BackgroundGame, baseline: Image, interior: Rect,
                log_lines: list[str]) -> tuple[int, str]:
    # Try Ctrl+A + Backspace first
    _chord_ctrl(child, VK_A)
    time.sleep(0.05)
    _tap_vk(child, VK_BACK)
    time.sleep(0.2)
    d1 = _diff_pixels(game.capture(), baseline, interior)
    if d1 <= 15:
        return d1, "ctrl_a_back"
    # Fallback: End + 24 Backspaces
    _tap_vk(child, VK_END)
    for _ in range(24):
        _tap_vk(child, VK_BACK, hold_s=0.02)
    time.sleep(0.2)
    d2 = _diff_pixels(game.capture(), baseline, interior)
    log_lines.append(f"  清空回退：ctrl_a_back 后残留 {d1} px -> End+Back×24 后残留 {d2} px")
    return d2, "end_backspaces"


def _fill_wm_paste(child: int, text: str) -> None:
    _set_clipboard_text(text)
    time.sleep(0.05)
    winapi.BackgroundGame._ensure_bg_active(child)
    _user32.PostMessageW(child, WM_PASTE, 0, 0)


def _fill_send_wm_paste(child: int, text: str) -> None:
    _set_clipboard_text(text)
    time.sleep(0.05)
    winapi.BackgroundGame._ensure_bg_active(child)
    res = ctypes.c_size_t()
    _user32.SendMessageTimeoutW(child, WM_PASTE, 0, 0, SMTO_ABORTIFHUNG, 500, ctypes.byref(res))


def _fill_ctrl_v(child: int, text: str) -> None:
    _set_clipboard_text(text)
    time.sleep(0.05)
    _chord_ctrl(child, VK_V)


def _fill_wm_char_w(child: int, text: str) -> None:
    winapi.BackgroundGame._ensure_bg_active(child)
    for ch in text:
        _user32.PostMessageW(child, WM_CHAR, ord(ch), 1)
        time.sleep(0.015)


def _fill_wm_char_gbk_a(child: int, text: str) -> None:
    winapi.BackgroundGame._ensure_bg_active(child)
    for b in text.encode("gb18030", errors="replace"):
        _user32.PostMessageA(child, WM_CHAR, b, 1)
        time.sleep(0.015)


def _fill_wm_ime_char_w(child: int, text: str) -> None:
    winapi.BackgroundGame._ensure_bg_active(child)
    for ch in text:
        msg = WM_CHAR if ord(ch) < 128 else WM_IME_CHAR
        _user32.PostMessageW(child, msg, ord(ch), 1)
        time.sleep(0.02)


def _fill_wm_ime_char_gbk_a(child: int, text: str) -> None:
    winapi.BackgroundGame._ensure_bg_active(child)
    for ch in text:
        raw = ch.encode("gb18030", errors="replace")
        if len(raw) == 1:
            _user32.PostMessageA(child, WM_CHAR, raw[0], 1)
        elif len(raw) == 2:
            word = (raw[0] << 8) | raw[1]
            _user32.PostMessageA(child, WM_IME_CHAR, word, 1)
        else:
            for b in raw:
                _user32.PostMessageA(child, WM_CHAR, b, 1)
        time.sleep(0.02)


METHODS = (
    ("wm_paste_post", _fill_wm_paste),
    ("wm_paste_send", _fill_send_wm_paste),
    ("ctrl_v_post", _fill_ctrl_v),
    ("wm_char_w", _fill_wm_char_w),
    ("wm_char_gbk_a", _fill_wm_char_gbk_a),
    ("wm_ime_char_w", _fill_wm_ime_char_w),
    ("wm_ime_char_gbk_a", _fill_wm_ime_char_gbk_a),
)


def _pick_window(windows: list[winapi.GameWindow], hwnd_arg: str | None) -> winapi.GameWindow:
    if hwnd_arg:
        target = int(hwnd_arg, 0)
        for w in windows:
            if w.hwnd == target:
                return w
        raise SystemExit(f"找不到指定句柄的游戏窗口：{hwnd_arg}")
    fg = int(_user32.GetForegroundWindow())
    bg_wins = [w for w in windows if w.hwnd != fg]
    return bg_wins[0] if bg_wins else windows[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="后台聊天框输入/清空/回车探测工具")
    parser.add_argument("--hwnd", help="指定游戏窗口句柄（十进制或 0x 十六进制）")
    parser.add_argument("--server", choices=("time", "changwan"), help="显式指定时间服或畅玩服")
    parser.add_argument("--text", default="#Y测1", help="用于填充测试的文本（默认 #Y测1）")
    parser.add_argument("--send-enter", action="store_true",
                        help="额外测试一次真实回车发送（请先在游戏中把频道切到【当前】以免刷世界）")
    parser.add_argument("--enter-text", default="#Y天台收测试=====3W",
                        help="配合 --send-enter 发送的测试文字（默认 #Y天台收测试=====3W）")
    parser.add_argument("--enter-only", action="store_true",
                        help="跳过 7 种填字对比，直接用 wm_char_w 测试完整喊话文本填入 + 回车发送")
    parser.add_argument("--zorder-probe", action="store_true",
                        help="逐条二分排查究竟是哪条消息把被遮挡的游戏窗口弹到了最上层")
    args = parser.parse_args(argv)

    windows = winapi.find_game_windows()
    if not windows:
        print("未找到任何梦幻西游游戏窗口。")
        return 1

    win = _pick_window(windows, args.hwnd)
    try:
        winapi.check_input_elevation(win.pid)
    except winapi.ElevationMismatch as exc:
        print(str(exc))
        return 1

    srv = args.server or ("changwan" if "畅玩服" in (win.title or "") else "time")
    server_mod.set_server(srv)
    chat_rect = CHAT_INPUT_RECTS[srv]
    interior = _interior(chat_rect)

    child = winapi.find_input_child(win.hwnd)
    if child is None:
        print("找不到 WSGAME 子窗口。")
        return 1

    fg_before = int(_user32.GetForegroundWindow())
    cursor_before = winapi._get_cursor_pos()
    saved_clipboard = _get_clipboard_text()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = ROOT / "probe_out" / "bg_chat" / f"run-{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)

    log_lines: list[str] = [
        f"时间: {stamp}",
        f"窗口: hwnd={win.hwnd:#x} pid={win.pid} title={win.title!r} client={win.client}",
        f"子窗口: WSGAME={child:#x} IsWindowUnicode(top)={bool(_user32.IsWindowUnicode(win.hwnd))} "
        f"IsWindowUnicode(child)={bool(_user32.IsWindowUnicode(child))}",
        f"客户端: {srv}  聊天框: {chat_rect}  内区: {interior}",
        f"初始前台: {fg_before:#x} (目标窗口在后台={fg_before != win.hwnd})  初始系统指针: {cursor_before}",
        f"测试文本: {args.text!r}",
    ]

    game = winapi.BackgroundGame(win, input_hwnd=child)
    finder = SpriteFinder.from_assets()
    strips: list[tuple[str, Image]] = []
    working_methods: list[str] = []

    def _top_at(sx: int, sy: int) -> int:
        h = int(_user32.WindowFromPoint(wintypes.POINT(sx, sy)) or 0)
        if not h:
            return 0
        root = int(_user32.GetAncestor(h, _GA_ROOT) or h)
        return root

    def _cover_state() -> tuple[int, int, str]:
        c = winapi._client_rect_screen(win.hwnd)
        mid_top = _top_at(c.x + c.w // 2, c.y + c.h // 2)
        chat_top = _top_at(c.x + chat_rect.center()[0], c.y + chat_rect.center()[1])
        fg = int(_user32.GetForegroundWindow() or 0)
        return mid_top, chat_top, f"fg={fg:#x}(抢={fg == win.hwnd}) mid_top={mid_top:#x}(弹出={mid_top == win.hwnd}) chat_top={chat_top:#x}(弹出={chat_top == win.hwnd})"

    if args.zorder_probe:
        try:
            init_mid, init_chat, init_desc = _cover_state()
            log_lines.append(f"[Z-order 二分] 初始状态: {init_desc}")
            baseline = game.capture()
            save_png(CHAT_STRIP_RECT.crop(baseline), out_dir / "z00_baseline.png")
            strips.append(("z00_baseline", CHAT_STRIP_RECT.crop(baseline)))

            # Step 1: Pure WM_CHAR without WM_ACTIVATEAPP and without clicking
            for ch in args.enter_text:
                _user32.PostMessageW(child, WM_CHAR, ord(ch), 1)
                time.sleep(0.015)
            time.sleep(0.3)
            f1 = game.capture()
            d1 = _diff_pixels(f1, baseline, interior)
            _, _, s1 = _cover_state()
            strips.append((f"z01_pure_wm_char(diff={d1})", CHAT_STRIP_RECT.crop(f1)))
            log_lines.append(f"[Step 1 纯 WM_CHAR(无ACTIVATEAPP/无点击)] 文本变化={d1} px | {s1}")

            # Step 2: Pure VK_RETURN without WM_ACTIVATEAPP
            _user32.PostMessageW(child, WM_KEYDOWN, VK_RETURN, _key_lparam(VK_RETURN))
            time.sleep(0.05)
            _user32.PostMessageW(child, WM_KEYUP, VK_RETURN, _key_lparam(VK_RETURN, up=True))
            time.sleep(0.45)
            f2 = game.capture()
            d2 = _diff_pixels(f2, baseline, interior)
            _, _, s2 = _cover_state()
            strips.append((f"z02_pure_enter(diff={d2})", CHAT_STRIP_RECT.crop(f2)))
            log_lines.append(f"[Step 2 纯 VK_RETURN(无ACTIVATEAPP)] 回车后变化={d2} px | {s2}")

            # Step 3: WM_ACTIVATEAPP(1, 0) alone
            _user32.PostMessageW(child, winapi.WM_ACTIVATEAPP, 1, 0)
            time.sleep(0.3)
            _, _, s3 = _cover_state()
            log_lines.append(f"[Step 3 单独 WM_ACTIVATEAPP(1,0)] {s3}")

            # Step 4: WM_MOUSEMOVE only (no click)
            _, tx, ty = game._to_input_coords(*chat_rect.center())
            _user32.PostMessageW(child, winapi.WM_MOUSEMOVE, 0, winapi._make_lparam(tx, ty))
            time.sleep(0.3)
            _, _, s4 = _cover_state()
            log_lines.append(f"[Step 4 WM_MOUSEMOVE 到聊天框] {s4}")

            # Step 5: WM_LBUTTONDOWN + WM_LBUTTONUP on chat box
            lp = winapi._make_lparam(tx, ty)
            _user32.PostMessageW(child, winapi.WM_LBUTTONDOWN, winapi.MK_LBUTTON, lp)
            time.sleep(0.05)
            _user32.PostMessageW(child, winapi.WM_LBUTTONUP, 0, lp)
            time.sleep(0.3)
            _, _, s5 = _cover_state()
            log_lines.append(f"[Step 5 WM_LBUTTONDOWN/UP 点聊天框] {s5}")
        finally:
            if saved_clipboard is not None:
                _set_clipboard_text(saved_clipboard)

        rows: list[Image] = []
        for label, crop in strips:
            bar = np.zeros((22, crop.shape[1], 3), dtype=np.uint8)
            cv2.putText(bar, label, (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (230, 230, 120), 1, cv2.LINE_AA)
            rows.append(bar)
            rows.append(crop)
        if rows:
            save_png(np.vstack(rows), out_dir / "summary.png")
        report_text = "\n".join(log_lines) + "\n"
        (out_dir / "report.txt").write_text(report_text, encoding="utf-8")
        print(report_text)
        print(f"截图与汇总图已保存到：{out_dir}")
        return 0

    try:
        game.move_to(*park_point())
        time.sleep(0.25)
        baseline = game.capture()
        save_png(CHAT_STRIP_RECT.crop(baseline), out_dir / "00_baseline.png")
        strips.append(("00_baseline", CHAT_STRIP_RECT.crop(baseline)))

        _aim_and_click_chat(game, finder, chat_rect, out_dir, log_lines)
        after_click = game.capture()
        click_diff = _diff_pixels(after_click, baseline, interior)
        save_png(CHAT_STRIP_RECT.crop(after_click), out_dir / "01_after_click.png")
        strips.append((f"01_after_click(diff={click_diff})", CHAT_STRIP_RECT.crop(after_click)))
        log_lines.append(f"点击聊天框后内区像素变化: {click_diff} px")

        if not args.enter_only:
            for idx, (name, fn) in enumerate(METHODS, start=2):
                fn(child, args.text)
                time.sleep(0.28)
                frame = game.capture()
                diff = _diff_pixels(frame, baseline, interior)
                fg_now = int(_user32.GetForegroundWindow())
                cur_now = winapi._get_cursor_pos()
                crop = CHAT_STRIP_RECT.crop(frame)
                save_png(crop, out_dir / f"{idx:02d}_{name}.png")
                strips.append((f"{idx:02d}_{name}(diff={diff})", crop))

                cleared_diff = diff
                clear_how = "skip"
                if diff > 30:
                    working_methods.append(name)
                    cleared_diff, clear_how = _clear_chat(child, game, baseline, interior, log_lines)
                    after_clear = game.capture()
                    strips.append((f"{idx:02d}_clear_{clear_how}(diff={cleared_diff})",
                                   CHAT_STRIP_RECT.crop(after_clear)))
                log_lines.append(
                    f"方式 {name:18s}: 填充变化={diff:4d} px | 清空({clear_how})后={cleared_diff:4d} px | "
                    f"抢焦点={fg_now != fg_before} | 动系统鼠标={cur_now != cursor_before}"
                )

        if args.send_enter or args.enter_only:
            chosen = "wm_char_w" if args.enter_only else (
                "wm_char_w" if "wm_char_w" in working_methods else (working_methods[0] if working_methods else "")
            )
            if not chosen:
                log_lines.append("回车测试跳过：前面没有任何方式成功填入文字。")
            else:
                fn = dict(METHODS)[chosen]
                fn(child, args.enter_text)
                time.sleep(0.35)
                pre_enter = game.capture()
                pre_diff = _diff_pixels(pre_enter, baseline, interior)
                save_png(CHAT_STRIP_RECT.crop(pre_enter), out_dir / "90_pre_enter.png")
                strips.append((f"90_pre_enter({chosen},diff={pre_diff})", CHAT_STRIP_RECT.crop(pre_enter)))

                _tap_vk(child, VK_RETURN, hold_s=0.05)
                time.sleep(0.5)
                post_enter = game.capture()
                post_diff = _diff_pixels(post_enter, baseline, interior)
                save_png(CHAT_STRIP_RECT.crop(post_enter), out_dir / "91_post_enter.png")
                strips.append((f"91_post_enter(diff={post_diff})", CHAT_STRIP_RECT.crop(post_enter)))

                # Check whether focus stayed in chat box after Enter
                fn(child, "a")
                time.sleep(0.25)
                after_probe = game.capture()
                probe_diff = _diff_pixels(after_probe, baseline, interior)
                if probe_diff > 25:
                    _clear_chat(child, game, baseline, interior, log_lines)
                fg_now = int(_user32.GetForegroundWindow())
                cur_now = winapi._get_cursor_pos()
                log_lines.append(
                    f"回车发送测试(方式={chosen}, 文本={args.enter_text!r}): "
                    f"回车前={pre_diff} px -> 回车后={post_diff} px | "
                    f"回车后仍聚焦={probe_diff > 25} (试打 'a' 变化={probe_diff} px) | "
                    f"抢焦点={fg_now != fg_before} | 动系统鼠标={cur_now != cursor_before}"
                )
    finally:
        if saved_clipboard is not None:
            _set_clipboard_text(saved_clipboard)

    # Build a vertical contact sheet with labels so every method can be visually verified at once
    rows: list[Image] = []
    for label, crop in strips:
        bar = np.zeros((22, crop.shape[1], 3), dtype=np.uint8)
        cv2.putText(bar, label, (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (230, 230, 120), 1, cv2.LINE_AA)
        rows.append(bar)
        rows.append(crop)
    if rows:
        sheet = np.vstack(rows)
        save_png(sheet, out_dir / "summary.png")

    report_path = out_dir / "report.txt"
    report_text = "\n".join(log_lines) + "\n"
    report_path.write_text(report_text, encoding="utf-8")
    print(report_text)
    print(f"截图与汇总图已保存到：{out_dir}")
    print(f"汇总图：{out_dir / 'summary.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
