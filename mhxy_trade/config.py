"""Runtime configuration, loaded from a strict TOML file.

The configuration decides how much silver the program may spend, so it is
parsed strictly: unknown keys and badly typed values are fatal, ``mode`` has
no default (an operator must choose it explicitly), and ``auto`` refuses to
start unless both safety caps are configured.  Direct construction of
``Config`` enforces the same rules as ``Config.load``.
"""
from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .server import SERVER_LABELS, SERVERS, Server

Mode = Literal["observe", "fill", "auto"]
MODES: tuple[str, ...] = ("observe", "fill", "auto")
# What this run collects: only items, only summons, or both.
TradeKind = Literal["items", "summons", "both"]
TRADE_KINDS: tuple[str, ...] = ("items", "summons", "both")

_KEYS = {
    "mode",
    "server",
    "trade_kind",
    "storage_threshold",
    "max_total",
    "max_silver_digits",
    "wait_confirm_s",
    "step_timeout_s",
    "settle_s",
    "finalize_timeout_s",
    "foreground_wait_s",
    "stop_hotkey",
    "data_dir",
    "log_dir",
    "tooltip_lines",
    "auto_shout",
    "shout_interval_s",
    "shout_jitter_min_s",
    "shout_jitter_max_s",
    "shout_text",
}
# Removed settings that older config files may still carry.  `aim_clicks = true` is harmless (aimed
# clicking is now the only way to click) and ignored; anything else is refused, because the scheme
# it would have selected no longer exists.
_REMOVED_KEYS = {"aim_clicks"}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    mode: Mode
    # Which game client's windows this run reads: the time server or the Changwan server.
    server: Server = "time"
    max_total: int | None = None
    max_silver_digits: int | None = None
    wait_confirm_s: float = 60
    step_timeout_s: float = 5
    settle_s: float = 0.3  # wait for the UI to settle after every action
    finalize_timeout_s: float = 30
    # How long `run` waits for the game window to become the foreground window before giving up.
    foreground_wait_s: float = 10
    stop_hotkey: str = "ctrl+alt+f12"
    data_dir: Path = Path("data")
    log_dir: Path = Path("logs")
    # Which side of the trade window to read (and therefore pay for): items, summons, or both.
    trade_kind: TradeKind = "both"
    # Occupied bag slots at which auto mode empties the bag into the warehouse after a trade; 0 = off.
    storage_threshold: int = 17
    # Per-item tooltip lines to compare; empty means the default (-1,).
    tooltip_lines: dict[str, tuple[int, ...]] = field(default_factory=dict)
    # Periodic idle-gap shouting: off by default; fires immediately on first idle tick then waits
    # shout_interval_s + random.uniform(shout_jitter_min_s, shout_jitter_max_s).
    auto_shout: bool = False
    shout_interval_s: float = 30.0
    shout_jitter_min_s: float = 3.0
    shout_jitter_max_s: float = 5.0
    shout_text: str = ""

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ConfigError(
                f"配置项 mode 必须是 {' / '.join(MODES)} 之一（当前 {self.mode!r}）"
            )
        if self.server not in SERVERS:
            labels = " / ".join(f"{name}（{SERVER_LABELS[name]}）" for name in SERVERS)
            raise ConfigError(
                f"配置项 server 必须是 {labels} 之一（当前 {self.server!r}）"
            )
        if self.trade_kind not in TRADE_KINDS:
            raise ConfigError(
                f"配置项 trade_kind 必须是 {' / '.join(TRADE_KINDS)} 之一（当前 {self.trade_kind!r}）"
            )
        missing = [
            name
            for name in ("max_total", "max_silver_digits")
            if getattr(self, name) is None
        ]
        if self.mode == "auto" and missing:
            raise ConfigError(
                f"运行模式 auto 必须配置 {', '.join(missing)}（交易金额上限不可省略）"
            )
        for name in ("max_total", "max_silver_digits"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 1):
                raise ConfigError(f"配置项 {name} 必须是正整数或留空（当前 {value!r}）")
        if type(self.storage_threshold) is not int or self.storage_threshold < 0:
            raise ConfigError(f"配置项 storage_threshold 必须是非负整数（当前 {self.storage_threshold!r}）")
        for name in ("wait_confirm_s", "step_timeout_s", "settle_s", "finalize_timeout_s",
                     "foreground_wait_s"):
            value = getattr(self, name)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0):
                raise ConfigError(f"配置项 {name} 必须是非负的有限数字（当前 {value!r}）")
        if not isinstance(self.stop_hotkey, str) or not self.stop_hotkey:
            raise ConfigError(f"配置项 stop_hotkey 必须是非空字符串（当前 {self.stop_hotkey!r}）")
        for name in ("data_dir", "log_dir"):
            value = getattr(self, name)
            if not isinstance(value, Path) or not str(value):
                raise ConfigError(f"配置项 {name} 必须是路径（当前 {value!r}）")
        if not isinstance(self.tooltip_lines, dict):
            raise ConfigError("配置项 tooltip_lines 必须是表（物品名 -> 行号列表）")
        for name, lines in self.tooltip_lines.items():
            if not isinstance(name, str) or not isinstance(lines, tuple) or not lines:
                raise ConfigError(f"配置项 tooltip_lines.{name} 必须是非空的整数元组")
            if any(type(index) is not int for index in lines):
                raise ConfigError(f"配置项 tooltip_lines.{name} 必须只包含整数")
        if type(self.auto_shout) is not bool:
            raise ConfigError(f"配置项 auto_shout 必须是布尔值（当前 {self.auto_shout!r}）")
        if (isinstance(self.shout_interval_s, bool)
                or not isinstance(self.shout_interval_s, (int, float))
                or not math.isfinite(self.shout_interval_s) or self.shout_interval_s <= 0):
            raise ConfigError(f"配置项 shout_interval_s 必须是正的有限数字（当前 {self.shout_interval_s!r}）")
        for name in ("shout_jitter_min_s", "shout_jitter_max_s"):
            value = getattr(self, name)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0):
                raise ConfigError(f"配置项 {name} 必须是非负的有限数字（当前 {value!r}）")
        if self.shout_jitter_min_s > self.shout_jitter_max_s:
            raise ConfigError(
                f"配置项 shout_jitter_min_s（{self.shout_jitter_min_s}）不能大于 "
                f"shout_jitter_max_s（{self.shout_jitter_max_s}）"
            )
        if not isinstance(self.shout_text, str):
            raise ConfigError(f"配置项 shout_text 必须是字符串（当前 {self.shout_text!r}）")

    @classmethod
    def load(cls, path: Path) -> Config:
        try:
            with open(path, "rb") as f:
                data = tomllib.load(f)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"配置文件 {path} 不是合法的 TOML：{exc}") from exc

        if "aim_clicks" in data and data["aim_clicks"] is not True:
            raise ConfigError(
                f"配置项 aim_clicks 已废弃：旧的盲点击方案已经移除，瞄准点击现在是唯一的点击方式，"
                f"不能再关闭（当前 {data['aim_clicks']!r}）；请删除这一行。")
        unknown = sorted(set(data) - _KEYS - _REMOVED_KEYS)
        if unknown:
            raise ConfigError(f"未知配置项：{', '.join(unknown)}")
        if "mode" not in data:
            raise ConfigError(
                f"缺少必填配置项 mode，请明确选择 {' / '.join(MODES)}"
            )

        raw_lines = data.get("tooltip_lines", {})
        if not isinstance(raw_lines, dict):
            raise ConfigError("配置项 tooltip_lines 必须是表（物品名 -> 行号列表）")
        tooltip_lines: dict[str, tuple[int, ...]] = {}
        for name, lines in raw_lines.items():
            if not isinstance(lines, list) or not lines or any(
                type(index) is not int for index in lines
            ):
                raise ConfigError(
                    f"配置项 tooltip_lines.{name} 必须是非空的整数列表"
                )
            tooltip_lines[name] = tuple(lines)

        return cls(
            mode=data["mode"],
            server=_str_or_default(data, "server", "time"),
            max_total=_int_or_none(data, "max_total"),
            max_silver_digits=_int_or_none(data, "max_silver_digits"),
            wait_confirm_s=_float_or_default(data, "wait_confirm_s", 60),
            step_timeout_s=_float_or_default(data, "step_timeout_s", 5),
            settle_s=_float_or_default(data, "settle_s", 0.3),
            finalize_timeout_s=_float_or_default(data, "finalize_timeout_s", 30),
            foreground_wait_s=_float_or_default(data, "foreground_wait_s", 10),
            stop_hotkey=_str_or_default(data, "stop_hotkey", "ctrl+alt+f12"),
            data_dir=Path(_str_or_default(data, "data_dir", "data")),
            log_dir=Path(_str_or_default(data, "log_dir", "logs")),
            trade_kind=_str_or_default(data, "trade_kind", "both"),
            storage_threshold=_int_or_default(data, "storage_threshold", 17),
            tooltip_lines=tooltip_lines,
            auto_shout=_bool_or_default(data, "auto_shout", False),
            shout_interval_s=_float_or_default(data, "shout_interval_s", 30.0),
            shout_jitter_min_s=_float_or_default(data, "shout_jitter_min_s", 3.0),
            shout_jitter_max_s=_float_or_default(data, "shout_jitter_max_s", 5.0),
            shout_text=_str_allow_empty(data, "shout_text", ""),
        )


def _int_or_none(data: dict, key: str) -> int | None:
    value = data.get(key)
    if value is None:
        return None
    if type(value) is not int:
        raise ConfigError(f"配置项 {key} 必须是整数（当前 {value!r}）")
    return value


def _int_or_default(data: dict, key: str, default: int) -> int:
    value = data.get(key, default)
    if type(value) is not int:
        raise ConfigError(f"配置项 {key} 必须是整数（当前 {value!r}）")
    return value


def _float_or_default(data: dict, key: str, default: float) -> float:
    value = data.get(key, default)
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value)):
        raise ConfigError(f"配置项 {key} 必须是有限的非负数字（当前 {value!r}）")
    return float(value)


def _str_or_default(data: dict, key: str, default: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"配置项 {key} 必须是非空字符串（当前 {value!r}）")
    return value


def _str_allow_empty(data: dict, key: str, default: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"配置项 {key} 必须是字符串（当前 {value!r}）")
    return value


def _bool_or_default(data: dict, key: str, default: bool) -> bool:
    value = data.get(key, default)
    if type(value) is not bool:
        raise ConfigError(f"配置项 {key} 必须是布尔值（当前 {value!r}）")
    return value
