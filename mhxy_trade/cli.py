"""Operator-facing command line: ``python -m mhxy_trade <command>``.

Exit codes: 0 = success / all templates present, 1 = check-table found gaps,
2 = cannot start or bad input.  Everything the operator reads is Chinese.
"""
from __future__ import annotations

import argparse
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable, Sequence

from .config import Config, ConfigError
from .enroll import EnrollError, enroll_digits, enroll_item, enroll_summon, enroll_variant
from .hotkey import StopHotkey
from .imaging import load_png
from .layout import park_point, qty_rect, silver_rect, slot_rect, summon_row_rect
from .logbook import Logbook
from .model import Clock, Game
from .pricebook import PriceBook, PriceBookError
from .reader import TradeReader
from .runner import TradeRunner
from .templates import TemplateStore
from .winapi import LiveGame, find_game_windows

PRICE_FILE = "price.csv"
MODES = ("observe", "fill", "auto")


class GameUnavailable(Exception):
    """No single game window to attach to (none open, or more than one)."""


class _CliError(Exception):
    """A user-facing failure; the message is printed and the exit code is 2."""


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # argparse would print English and exit
        raise _UsageError(message)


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


def _load_png(path: Path):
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


def _pause(clock: Clock, seconds: float) -> None:
    if seconds > 0:
        clock.sleep(seconds)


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

    game = _require_game(game_factory)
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
        reader = TradeReader(game, store, book, cfg, clock)
        runner = TradeRunner(game, reader, book, store, cfg, Logbook(cfg.log_dir), stop, clock)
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
        game = _require_game(game_factory)
        clock = clock or _SystemClock()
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
        game = _require_game(game_factory)
        clock = clock or _SystemClock()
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
    game = _require_game(game_factory)
    clock = clock or _SystemClock()
    out_dir = Path(args.out_dir) if args.out_dir is not None else cfg.data_dir
    lines = cfg.tooltip_lines.get(args.item, (0, -1))
    enroll_variant(game, store, book, args.item, args.variant, slot, out_dir,
                   clock=clock, step_timeout_s=cfg.step_timeout_s, lines=lines)
    print(f"已录入悬停变体：{args.item} / {args.variant}（提示截图已存到 {out_dir}）")
    return 0


def _parse_box(box: str) -> tuple[str, int | None]:
    if box == "silver":
        return ("silver", None)
    if box.startswith("qty:"):
        number = box[len("qty:"):]
        if number.isdigit() and int(number) in (0, 1, 2):
            return ("qty", int(number))
    raise _CliError("--box 只能是 qty:0、qty:1、qty:2 或 silver")


def _cmd_enroll_digits(args, *, game_factory, clock, **_kwargs) -> int:
    cfg = _load_config(args.config)
    store = _load_store(cfg)
    if args.font not in ("qty", "silver"):
        raise _CliError("--font 只能是 qty 或 silver")
    kind, index = _parse_box(args.box)
    game = _require_game(game_factory)
    clock = clock or _SystemClock()
    game.move_to(*park_point())
    _pause(clock, cfg.settle_s)
    frame = game.capture()
    if kind == "qty":
        box = qty_rect("other", index).crop(frame).copy()
    else:
        box = silver_rect("own").crop(frame).copy()
    enroll_digits(box, store, args.font, args.text)
    print(f"已录入 {args.font} 字模：{args.text}")
    return 0


# ---- parser -------------------------------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python -m mhxy_trade", description="梦幻西游面对面交易自动处理工具")
    sub = parser.add_subparsers(dest="command", required=True, metavar="命令")

    run = sub.add_parser("run", help="启动自动交易")
    run.add_argument("--config", type=Path, default=Path("config.toml"))
    run.add_argument("--mode", choices=MODES, default=None)
    run.set_defaults(handler=_cmd_run)

    check = sub.add_parser("check-table", help="检查模板库是否齐全")
    check.add_argument("--config", type=Path, default=Path("config.toml"))
    check.set_defaults(handler=_cmd_check_table)

    enroll = sub.add_parser("enroll", help="从游戏画面录入模板")
    kinds = enroll.add_subparsers(dest="kind", required=True, metavar="类别")

    item = kinds.add_parser("item", help="录入物品图标")
    item.add_argument("name")
    item.add_argument("--config", type=Path, default=Path("config.toml"))
    item.add_argument("--slot", type=int)
    item.add_argument("--from-png", dest="from_png")
    item.set_defaults(handler=_cmd_enroll_item)

    summon = kinds.add_parser("summon", help="录入召唤兽名称")
    summon.add_argument("name")
    summon.add_argument("--config", type=Path, default=Path("config.toml"))
    summon.add_argument("--row", type=int)
    summon.add_argument("--from-png", dest="from_png")
    summon.set_defaults(handler=_cmd_enroll_summon)

    variant = kinds.add_parser("variant", help="录入悬停变体")
    variant.add_argument("item")
    variant.add_argument("variant")
    variant.add_argument("--config", type=Path, default=Path("config.toml"))
    variant.add_argument("--slot", type=int)
    variant.add_argument("--out-dir", dest="out_dir")
    variant.set_defaults(handler=_cmd_enroll_variant)

    digits = kinds.add_parser("digits", help="录入数字字模")
    digits.add_argument("--config", type=Path, default=Path("config.toml"))
    digits.add_argument("--font", required=True)
    digits.add_argument("--text", required=True)
    digits.add_argument("--box", required=True)
    digits.set_defaults(handler=_cmd_enroll_digits)
    return parser


def main(argv: Sequence[str] | None = None, *, game_factory: Callable[[], Game] | None = None,
         hotkey_factory: Callable[[str, threading.Event], object] | None = None,
         clock: Clock | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        print(f"命令行参数错误：{exc}")
        return 2

    try:
        return int(args.handler(args, game_factory=game_factory, hotkey_factory=hotkey_factory,
                                clock=clock))
    except _CliError as exc:
        print(str(exc))
        return 2
    except EnrollError as exc:
        print(f"录入失败：{exc}")
        return 2
    except (OSError, RuntimeError) as exc:
        print(f"操作失败：{exc}")
        return 2
