"""Operator-facing command line: ``python -m mhxy_trade <command>``.

Exit codes: 0 = success / all templates present, 1 = check-table found gaps,
2 = cannot start or bad input.  Everything the operator reads is Chinese.
"""
from __future__ import annotations

import argparse
import re
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable, Sequence

from .aiming import OUTCOME_PRESSED, AimSetupError, build_aimer
from .config import Config, ConfigError
from .enroll import (EnrollError, enroll_digits, enroll_item, enroll_summon, enroll_variant,
                     validate_digits_text)
from .hotkey import StopHotkey
from .imaging import load_png
from .layout import park_point, qty_rect, silver_rect, slot_rect, summon_row_rect
from .logbook import Logbook
from .model import Clock, Game, Image, Rect
from .pricebook import PriceBook, PriceBookError
from .reader import TradeReader
from .runner import TradeRunner
from .templates import TemplateStore
from .ui_state import trade_window_present
from .winapi import (ElevationMismatch, GameWindowNotReady, LiveGame, check_input_elevation,
                     find_game_windows, foreground_hint, wait_for_foreground)

PRICE_FILE = "price.csv"
MODES = ("observe", "fill", "auto")

# Operator-facing Chinese for the outcome kinds and machine reason names.  The reason map covers
# every name the decision and the runner currently emit; anything else is shown verbatim.
_KIND_ZH = {
    "completed": "成交",
    "observed": "观察",
    "filled": "已填价",
    "rejected": "拒绝",
    "cancelled": "已取消",
    "aborted": "中止",
}
_REASON_ZH = {
    # decision.Reason
    "UNKNOWN_ITEM": "未知物品",
    "UNKNOWN_SUMMON": "未知召唤兽",
    "NOT_IN_TABLE": "不在价格表",
    "VARIANT_NOT_LISTED": "变体未列价",
    "QTY_UNREADABLE": "数量无法识别",
    "OTHER_SILVER_UNREADABLE": "对方银两无法识别",
    "OTHER_PAYS": "对方付银两",
    "EMPTY_TRADE": "空交易",
    "ZERO_TOTAL": "总价为零",
    "OVER_CAP": "超过上限",
    "DIGITS_OVERFLOW": "位数超限",
    # runner.TradeRunner
    "STOPPED": "已停止",
    "WINDOW_LOST": "游戏窗口丢失",
    "NO_WINDOW": "交易窗口不存在",
    "NO_TOTAL": "没有总价",
    "UNKNOWN_VIEW": "未知视图",
    "CONFIRM_TIMEOUT": "等待确认超时",
    "READ_ERROR": "读取失败",
    "SILVER_MISMATCH": "银两校验不一致",
    "CHECKBOX_NOT_CHECKED": "确认框未勾选",
    "INPUT_BLOCKED": "输入被阻止",
    "AIM_FAILED": "瞄准失败",
    "AIM_CURSOR_LOST": "找不到游戏光标，已停止",
    "UNKNOWN_SCREEN": "未知画面",
    "FINALIZE_TIMEOUT": "成交确认超时",
    "OWN_SILVER_NOT_BLANK": "己方银两框非空",
    "OWN_SILVER_UNREADABLE": "己方银两无法识别",
    "OWN_CONFIRM_CHECKED": "己方确认框已勾选",
    "OWN_CONFIRM_UNKNOWN": "己方确认框无法识别",
}


def format_outcome(outcome, reading) -> str:
    """One Chinese summary line for the console: kind, total, items, summons, reasons, silver.

    ``reading`` may be None (a trade that never got read); missing fields never raise.
    """
    parts = [f"本笔结果：{_KIND_ZH.get(outcome.kind, outcome.kind)}"]
    total = getattr(outcome, "total", None)
    parts.append(f"总价 {total if total is not None else '无'}")
    if reading is not None:
        for slot in reading.items:
            if slot.state == "empty":
                continue
            name = slot.name or "未知物品"
            if slot.qty is None:
                parts.append(name)
            else:
                parts.append(f"{name}×{slot.qty}")
        for slot in reading.summons:
            if slot.state == "empty":
                continue
            parts.append(slot.name or "未知召唤兽")
    reasons = getattr(outcome, "reasons", ()) or ()
    if reasons:
        translated = "、".join(_REASON_ZH.get(reason, reason) for reason in reasons)
        parts.append(f"原因：{translated}")
    other_silver = getattr(reading, "other_silver", None) if reading is not None else None
    parts.append(f"对方银两 {other_silver if other_silver is not None else '未知'}")
    return "｜".join(parts)


class _SummaryLogbook:
    """Proxy around the real Logbook: save the record, then print the operator summary line."""

    def __init__(self, inner: Logbook) -> None:
        self._inner = inner

    def record(self, outcome, reading, frame):
        result = self._inner.record(outcome, reading, frame)
        print(format_outcome(outcome, reading))
        return result


class GameUnavailable(Exception):
    """No single game window to attach to (none open, or more than one)."""


class _CliError(Exception):
    """A user-facing failure; the message is printed and the exit code is 2."""


class _UsageError(Exception):
    pass


# argparse's own message bodies are English; translate the ones the operator can trigger and
# fall back to a generic Chinese sentence rather than ever forwarding English text.
_CHOICE_ERROR = re.compile(r"^argument (\S+): invalid choice: (.*?) \(choose from (.*?)\)$")
_REQUIRED_ERROR = re.compile(r"^the following arguments are required: (.+)$")
_UNRECOGNIZED_ERROR = re.compile(r"^unrecognized arguments: (.+)$")
_EXPECTED_ONE_ERROR = re.compile(r"^argument (\S+): expected one argument$")
_INT_ERROR = re.compile(r"^argument (\S+): invalid int value: (.*?)$")
_MUTEX_ERROR = re.compile(r"^argument (\S+): not allowed with argument (\S+)$")


def _translate_usage_error(message: str) -> str:
    match = _CHOICE_ERROR.match(message)
    if match:
        return f"参数 {match.group(1)} 的取值 {match.group(2)} 无效（可选：{match.group(3)}）"
    match = _REQUIRED_ERROR.match(message)
    if match:
        return f"缺少必填参数：{match.group(1)}"
    match = _UNRECOGNIZED_ERROR.match(message)
    if match:
        return f"无法识别的参数：{match.group(1)}"
    match = _EXPECTED_ONE_ERROR.match(message)
    if match:
        return f"参数 {match.group(1)} 需要一个值"
    match = _INT_ERROR.match(message)
    if match:
        return f"参数 {match.group(1)} 需要整数（收到 {match.group(2)}）"
    match = _MUTEX_ERROR.match(message)
    if match:
        return f"参数 {match.group(1)} 不能和 {match.group(2)} 一起使用"
    return "参数不正确，请用 --help 查看用法"


class _Parser(argparse.ArgumentParser):
    """A parser whose usage, help headings and error bodies are all Chinese."""

    def __init__(self, *args, **kwargs):
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self.add_argument("-h", "--help", action="help", help="显示此帮助并退出")

    def error(self, message: str) -> None:  # argparse would print English usage and exit
        raise _UsageError(_translate_usage_error(message))

    def format_usage(self) -> str:
        return super().format_usage().replace("usage: ", "用法：", 1)

    def format_help(self) -> str:
        text = super().format_help().replace("usage: ", "用法：", 1)
        for english, chinese in (
            ("positional arguments:", "位置参数："),
            ("optional arguments:", "选项："),
            ("options:", "选项："),
        ):
            text = text.replace(english, chinese)
        return text


class _SystemClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


# ---- loading ------------------------------------------------------------------------------------------------
def _load_config(path: Path) -> Config:
    try:
        return Config.load(path)
    except FileNotFoundError as exc:
        raise _CliError(f"找不到配置文件：{path}") from exc
    except UnicodeDecodeError as exc:
        raise _CliError(f"配置文件不是 UTF-8 编码：{path}") from exc
    except ConfigError as exc:
        raise _CliError(f"配置文件有误：{exc}") from exc
    except OSError as exc:
        raise _CliError(f"读取配置文件失败：{path}（{exc}）") from exc


def _load_book(cfg: Config) -> PriceBook:
    path = cfg.data_dir / PRICE_FILE
    try:
        return PriceBook.load(path)
    except FileNotFoundError as exc:
        raise _CliError(f"找不到价格表：{path}（请在数据目录里创建 {PRICE_FILE}）") from exc
    except UnicodeDecodeError as exc:
        raise _CliError(f"价格表不是 UTF-8 编码：{path}（请用 Excel 另存为 UTF-8）") from exc
    except PriceBookError as exc:
        raise _CliError(f"价格表 {path} 第 {exc.row} 行有问题：{exc.message}") from exc
    except OSError as exc:
        raise _CliError(f"读取价格表失败：{path}（{exc}）") from exc


def _load_store(cfg: Config) -> TemplateStore:
    try:
        return TemplateStore(cfg.data_dir)
    except (OSError, ValueError) as exc:
        raise _CliError(f"模板库读取失败：{cfg.data_dir}（{exc}）") from exc


def _load_png(path: Path) -> Image:
    try:
        return load_png(path)
    except OSError as exc:
        raise _CliError(f"无法读取图片：{path}（{exc}）") from exc


# ---- the table check shared by check-table and run ----------------------------------------------------------
def _all_gaps(book: PriceBook, store: TemplateStore) -> list[str]:
    gaps: list[str] = []
    seen: set[str] = set()

    def add(message: str) -> None:
        if message not in seen:
            seen.add(message)
            gaps.append(message)

    for row in book.rows():
        if row.category == "召唤兽":
            if not store.has_summon(row.name):
                add(f"缺少召唤兽名称模板：{row.name}")
            continue
        if not store.has_icon(row.name):
            add(f"缺少物品图标模板：{row.name}")
        if row.mode == "悬停" and row.variant not in store.variants(row.name):
            add(f"缺少悬停变体模板：{row.name} / {row.variant}")

    for font in ("qty", "silver"):
        known = store.glyphs(font)
        missing = [str(d) for d in range(10) if str(d) not in known]
        if missing:
            add(f"缺少 {font} 字模：{' '.join(missing)}（0-9 全部需要）")
    return gaps


def _print_gaps(gaps: list[str]) -> None:
    print(f"模板库检查未通过，共 {len(gaps)} 项缺失：")
    for gap in gaps:
        print(f"- {gap}")


def _open_live_game() -> Game:
    try:
        windows = find_game_windows()
    except OSError as exc:
        raise GameUnavailable(f"查找游戏窗口失败：{exc}") from exc
    if not windows:
        raise GameUnavailable("没有找到梦幻西游游戏窗口，请先打开游戏并登录")
    if len(windows) > 1:
        raise GameUnavailable(f"找到 {len(windows)} 个梦幻西游游戏窗口，请只保留一个")
    return LiveGame(windows[0])


def _require_game(game_factory: Callable[[], Game] | None) -> Game:
    try:
        game = (game_factory or _open_live_game)()
    except GameUnavailable as exc:
        raise _CliError(str(exc)) from exc
    if game is None:
        raise _CliError("没有找到可用的游戏窗口")
    return game


def _game_window_pid(game: Game) -> int | None:
    """The pid behind ``game``, or None for test doubles that carry no real window."""
    pid = getattr(getattr(game, "win", None), "pid", None)
    return pid if isinstance(pid, int) else None


def _require_input_game(game_factory: Callable[[], Game] | None,
                        cfg: Config | None = None, clock: Clock | None = None) -> Game:
    """Open the game and refuse when UIPI would drop this process's synthetic input.

    When ``cfg`` is given, also wait up to ``cfg.foreground_wait_s`` for the game window to come
    to the front (the operator started this from a terminal, so the terminal owns the foreground).
    The enroll commands use this; ``run`` waits separately so its stop hotkey can cancel the wait.
    """
    game = _require_game(game_factory)
    pid = _game_window_pid(game)
    if pid is not None:
        check_input_elevation(pid)
    if cfg is not None:
        ready = wait_for_foreground(
            game, cfg.foreground_wait_s, clock,
            on_wait=lambda: print(foreground_hint(cfg.foreground_wait_s)))
        if not ready:
            raise _CliError(
                f"游戏窗口在 {cfg.foreground_wait_s:g} 秒内没有来到最前，未执行录入。"
                "请点击游戏窗口使其位于最前后再试。")
    return game


def _pause(clock: Clock, seconds: float) -> None:
    if seconds > 0:
        clock.sleep(seconds)


def _press_silver_box(game: Game, cfg: Config, clock: Clock) -> None:
    """Aim the game's cursor tip into the right half of our own silver box and press once.

    ``enroll digits --box silver`` needs the edit box focused with the caret behind any old text, so
    the aim targets the half of the box away from where the digits are drawn.  The box is a text
    field, so the aim looks for the I-beam the game draws over it.  Guarded like the run: the
    game window must be in front and the trade window on screen before every capture, move and
    press.  Raises ``_CliError`` (nothing typed) when the cursor cannot be found or aimed.
    """
    try:
        aimer, _offset = build_aimer(game, cfg, clock)
    except AimSetupError as exc:
        raise _CliError(str(exc)) from exc
    box = silver_rect("own")
    target = Rect(box.x + box.w // 2, box.y, box.w - box.w // 2, box.h)

    def capture() -> Image | None:
        if not game.window_ok():
            return None
        frame = game.capture()
        return frame if trade_window_present(frame) else None

    def move(x: int, y: int) -> bool:
        if capture() is None:
            return False
        game.move_path_to(x, y)
        return True

    def press() -> bool:
        if capture() is None:
            return False
        return aimer.press_in_place(game)

    if not move(*target.center()):
        raise _CliError("录入前交易窗口不在最前或已关闭；已停止，没有输入任何内容。")
    _pause(clock, cfg.settle_s)
    result = aimer.aim_press(game, target, capture=capture, move=move, press=press, text_field=True)
    if result.outcome != OUTCOME_PRESSED:
        raise _CliError(f"没能把游戏光标对准己方银两框（{result.outcome}）；已停止，没有输入任何内容。"
                        "请确认交易窗口开着、停在物品视图。")


# ---- commands -----------------------------------------------------------------------------------------------
def _cmd_check_table(args, **_kwargs) -> int:
    cfg = _load_config(args.config)
    book = _load_book(cfg)
    store = _load_store(cfg)
    gaps = _all_gaps(book, store)
    if not gaps:
        print("模板库检查通过：价格表需要的图标、悬停变体、召唤兽名称和 0-9 字模都已录入。")
        return 0
    _print_gaps(gaps)
    print("请先用 enroll 命令补齐以上模板，再运行。")
    return 1


def _cmd_run(args, *, game_factory, hotkey_factory, clock, **_kwargs) -> int:
    cfg = _load_config(args.config)
    if args.mode is not None:
        try:
            cfg = replace(cfg, mode=args.mode)
        except ConfigError as exc:
            raise _CliError(str(exc)) from exc
    book = _load_book(cfg)
    store = _load_store(cfg)

    gaps = _all_gaps(book, store)
    if gaps:
        _print_gaps(gaps)
        raise _CliError(
            f"不能开始运行：请先运行 check-table --config {args.config} 并补齐缺失的模板。"
        )

    game = _require_input_game(game_factory)  # elevated game + non-elevated helper: UIPI drops all input
    clock = clock or _SystemClock()
    stop = threading.Event()
    hotkey = None
    try:
        hotkey = (hotkey_factory or StopHotkey)(cfg.stop_hotkey, stop)
        hotkey.start()
    except (RuntimeError, ValueError) as exc:
        if hotkey is not None:
            hotkey.close()
        raise _CliError(f"启动停止热键失败：{exc}") from exc

    print(f"开始运行（模式：{cfg.mode}，停止热键：{cfg.stop_hotkey}）")
    try:
        ready = wait_for_foreground(
                game, cfg.foreground_wait_s, clock,
                on_wait=lambda: print(foreground_hint(cfg.foreground_wait_s)),
                is_stopped=stop.is_set)
        if not ready and not stop.is_set():
            raise _CliError(
                f"游戏窗口在 {cfg.foreground_wait_s:g} 秒内没有来到最前，已停止。"
                "请点击游戏窗口使其位于最前后再试。")
        if ready:
            try:
                aimer, (dx, dy) = build_aimer(game, cfg, clock)
            except AimSetupError as exc:
                raise _CliError(str(exc)) from exc
            print(f"光标尖端相对系统指针偏移 ({dx},{dy})；瞄准点击已就绪。")
            reader = TradeReader(game, store, book, cfg, clock, stop, aimer=aimer)
            runner = TradeRunner(game, reader, book, store, cfg,
                                 _SummaryLogbook(Logbook(cfg.log_dir)), stop, clock, aimer=aimer,
                                 status=print)
            print("等待交易窗口出现……")
            runner.run_forever()
    except KeyboardInterrupt:
        print("收到 Ctrl+C，已停止。")
        return 0
    finally:
        hotkey.close()
    print("运行已停止。")
    return 0


def _slot_index(value: int | None, label: str) -> int:
    if value is None:
        raise _CliError(f"请用 --{label} 指定{('物品格' if label == 'slot' else '召唤兽行')}编号（0、1、2）")
    if value not in (0, 1, 2):
        raise _CliError(f"{('物品格' if label == 'slot' else '召唤兽行')}编号必须是 0、1 或 2（收到 {value}）")
    return value


def _cmd_enroll_item(args, *, game_factory, clock, **_kwargs) -> int:
    cfg = _load_config(args.config)
    book = _load_book(cfg)
    store = _load_store(cfg)
    if args.from_png is not None:
        if args.slot is not None:
            raise _CliError("--slot 和 --from-png 只能选一个")
        icon = _load_png(Path(args.from_png))
    else:
        slot = _slot_index(args.slot, "slot")
        clock = clock or _SystemClock()
        game = _require_input_game(game_factory, cfg, clock)
        game.move_to(*park_point())
        _pause(clock, cfg.settle_s)
        icon = slot_rect("other", slot).crop(game.capture()).copy()
    enroll_item(icon, store, book, args.name)
    print(f"已录入物品图标：{args.name}")
    return 0


def _cmd_enroll_summon(args, *, game_factory, clock, **_kwargs) -> int:
    cfg = _load_config(args.config)
    book = _load_book(cfg)
    store = _load_store(cfg)
    if args.from_png is not None:
        if args.row is not None:
            raise _CliError("--row 和 --from-png 只能选一个")
        row = _load_png(Path(args.from_png))
    else:
        index = _slot_index(args.row, "row")
        clock = clock or _SystemClock()
        game = _require_input_game(game_factory, cfg, clock)
        game.move_to(*park_point())
        _pause(clock, cfg.settle_s)
        row = summon_row_rect("other", index).crop(game.capture()).copy()
    enroll_summon(row, store, book, args.name)
    print(f"已录入召唤兽名称：{args.name}")
    return 0


def _cmd_enroll_variant(args, *, game_factory, clock, **_kwargs) -> int:
    cfg = _load_config(args.config)
    book = _load_book(cfg)
    store = _load_store(cfg)
    slot = _slot_index(args.slot, "slot")
    clock = clock or _SystemClock()
    game = _require_input_game(game_factory, cfg, clock)
    out_dir = Path(args.out_dir) if args.out_dir is not None else cfg.data_dir
    lines = cfg.tooltip_lines.get(args.item, (0, -1))
    image_path = enroll_variant(game, store, book, args.item, args.variant, slot, out_dir,
                                clock=clock, settle_s=cfg.settle_s,
                                step_timeout_s=cfg.step_timeout_s, lines=lines)
    print(f"已录入悬停变体：{args.item} / {args.variant}")
    print(f"提示框截图已保存到：{image_path}")
    print(f"请打开这张图片，确认画面里显示的技能/数值确实是“{args.variant}”，"
          f"确认无误后再按这个价格收。")
    return 0


def _parse_box(box: str) -> tuple[str, int | None]:
    if box == "silver":
        return ("silver", None)
    if box.startswith("qty:"):
        number = box[len("qty:"):]
        if number.isdigit() and int(number) in (0, 1, 2):
            return ("qty", int(number))
    raise _CliError("--box 只能是 qty:0、qty:1、qty:2 或 silver")


def _cmd_enroll_digits(args, *, game_factory, clock, input_fn=None, **_kwargs) -> int:
    cfg = _load_config(args.config)
    store = _load_store(cfg)
    if args.font not in ("qty", "silver"):
        raise _CliError("--font 只能是 qty 或 silver")
    kind, index = _parse_box(args.box)
    # Refuse bad digits before opening the game or sending any click/backspace/type.
    validate_digits_text(args.text)
    clock = clock or _SystemClock()
    game = _require_input_game(game_factory, cfg, clock)
    rect = qty_rect("other", index) if kind == "qty" else silver_rect("own")
    if kind == "silver":
        # The silver box is a real edit box: an old value or a leftover caret would merge into
        # the glyphs.  Press on the right half so any caret jumps behind the old text, clear
        # generously, and type the requested value ourselves instead of trusting the operator.
        _press_silver_box(game, cfg, clock)
        _pause(clock, cfg.settle_s)
        game.press_backspaces(16)
        game.type_digits(args.text)
    game.move_to(*park_point())
    _pause(clock, cfg.settle_s)

    def capture_box():
        # The poll can run for step_timeout_s; the window may lose the foreground or vanish in
        # the meantime, and an occluded frame must never become a template.
        if not game.window_ok():
            raise GameWindowNotReady(
                "录入过程中游戏窗口离开了最前或已关闭；已停止，没有录入任何字模")
        return rect.crop(game.capture()).copy()

    enroll_digits(capture_box, store, args.font, args.text, input_fn=input_fn,
                  clock=clock, settle_s=cfg.settle_s, step_timeout_s=cfg.step_timeout_s,
                  diag_dir=Path(cfg.log_dir) / "diag")
    if kind == "silver":
        print(f"已自动清空并输入，已录入 {args.font} 字模：{args.text}")
    else:
        print(f"已录入 {args.font} 字模：{args.text}")
    return 0


# ---- parser -------------------------------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python -m mhxy_trade", description="梦幻西游面对面交易自动处理工具")
    sub = parser.add_subparsers(dest="command", required=True, metavar="命令")

    run = sub.add_parser("run", help="启动自动交易")
    run.add_argument("--config", type=Path, default=Path("config.toml"),
                     help="配置文件路径（默认 config.toml）")
    run.add_argument("--mode", choices=MODES, default=None,
                     help="覆盖配置里的运行模式：observe / fill / auto")
    run.set_defaults(handler=_cmd_run)

    check = sub.add_parser("check-table", help="检查模板库是否齐全")
    check.add_argument("--config", type=Path, default=Path("config.toml"),
                       help="配置文件路径（默认 config.toml）")
    check.set_defaults(handler=_cmd_check_table)

    enroll = sub.add_parser("enroll", help="从游戏画面录入模板")
    kinds = enroll.add_subparsers(dest="kind", required=True, metavar="类别")

    item = kinds.add_parser("item", help="录入物品图标")
    item.add_argument("name", help="价格表里的物品名称")
    item.add_argument("--config", type=Path, default=Path("config.toml"),
                      help="配置文件路径（默认 config.toml）")
    item.add_argument("--slot", type=int, help="对方物品格编号 0、1 或 2")
    item.add_argument("--from-png", dest="from_png",
                      help="改用日志里保存的未知图标 PNG")
    item.set_defaults(handler=_cmd_enroll_item)

    summon = kinds.add_parser("summon", help="录入召唤兽名称")
    summon.add_argument("name", help="价格表里的召唤兽名称")
    summon.add_argument("--config", type=Path, default=Path("config.toml"),
                        help="配置文件路径（默认 config.toml）")
    summon.add_argument("--row", type=int, help="对方召唤兽行编号 0、1 或 2")
    summon.add_argument("--from-png", dest="from_png",
                        help="改用日志里保存的未知召唤兽行 PNG")
    summon.set_defaults(handler=_cmd_enroll_summon)

    variant = kinds.add_parser("variant", help="录入悬停变体")
    variant.add_argument("item", help="价格表里的悬停物品名称")
    variant.add_argument("variant", help="价格表变体列里的变体名称")
    variant.add_argument("--config", type=Path, default=Path("config.toml"),
                         help="配置文件路径（默认 config.toml）")
    variant.add_argument("--slot", type=int, help="对方物品格编号 0、1 或 2")
    variant.add_argument("--out-dir", dest="out_dir",
                         help="提示框截图的保存目录（默认数据目录）")
    variant.set_defaults(handler=_cmd_enroll_variant)

    digits = kinds.add_parser("digits", help="录入数字字模")
    digits.add_argument("--config", type=Path, default=Path("config.toml"),
                        help="配置文件路径（默认 config.toml）")
    digits.add_argument("--font", required=True, help="字模字体：qty 或 silver")
    digits.add_argument("--text", required=True,
                        help="要录入的数字，例如 123（--box silver 时程序会自动清空银两框并输入）")
    digits.add_argument("--box", required=True,
                        help="要读取的框：qty:0 / qty:1 / qty:2 或 silver"
                             "（silver 由程序自动点击、清空并输入）")
    digits.set_defaults(handler=_cmd_enroll_digits)
    return parser


def main(argv: Sequence[str] | None = None, *, game_factory: Callable[[], Game] | None = None,
         hotkey_factory: Callable[[str, threading.Event], object] | None = None,
         clock: Clock | None = None,
         input_fn: Callable[[str], str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        print(f"命令行参数错误：{exc}")
        return 2

    try:
        return int(args.handler(args, game_factory=game_factory, hotkey_factory=hotkey_factory,
                                clock=clock, input_fn=input_fn))
    except _CliError as exc:
        print(str(exc))
        return 2
    except EnrollError as exc:
        print(f"录入失败：{exc}")
        return 2
    except ElevationMismatch as exc:
        print(str(exc))
        return 2
    except (OSError, RuntimeError) as exc:
        print(f"操作失败：{exc}")
        return 2
