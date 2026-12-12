"""The GUI's logic layer: no tkinter in here, so it is tested without a screen.

Supports both the legacy single-window flow (``start`` / ``stop`` / ``store_now``) and concurrent
multi-window control (``scan_windows`` / ``start_window`` / ``start_all_windows`` / ``stop_window``)
with per-server goods catalogues (``ServerGoodsManager``) sharing one ``TemplateStore`` and one
refcounted global stop hotkey.
"""
from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from ..aiming import AimSetupError, build_aimer
from ..assets import load_assets
from ..cli import (_CliError, _SystemClock, _all_gaps, _game_window_pid, _parse_box, _pause,
                   _press_silver_box, _require_game, format_outcome, format_storage_outcome)
from ..config import Config, ConfigError
from ..enroll import (EnrollError, capture_tooltip, enroll_digits, enroll_item, enroll_summon,
                      validate_digits_text)
from ..glyphtext import enroll_line
from ..goods import DEFAULT_SHOUT_PREFIX, Good, GoodsStore, build_shout_text
from ..hotkey import StopHotkey
from ..layout import park_point, qty_rect, silver_rect, slot_rect, summon_row_rect
from ..logbook import Logbook
from ..model import Clock
from ..reader import TradeReader
from ..runner import TradeRunner
from ..server import SERVER_LABELS, SERVERS, Server, data_dir_for, set_server
from ..server_goods import ServerGoodsManager
from ..shout import ShoutScheduler
from ..storage import StorageRunner
from ..storage_log import StorageLog
from ..templates import TemplateStore
from ..textread import RapidTextReader
from ..tooltip import DEFAULT_LINES
from ..ui_state import trade_window_present
from ..winapi import (DEFAULT_SERVER, BackgroundGame, GameWindow, GameWindowNotReady, LiveGame,
                      check_input_elevation, find_game_windows, foreground_hint, parse_window_title,
                      wait_for_foreground)

SETTINGS_FILE = "settings.json"
_INVALID_PATH_CHARS = re.compile(r'[\\/:*?"<>|\s]+')
_MAX_MEMORY_LOGS = 2000
_KEY_LOG_TAGS = (
    "本笔结果", "存仓", "失败", "出错", "异常", "警告",
    "开始运行", "运行已停止", "正在停止", "已停止", "超限", "中止", "取消", "无法",
)


def is_key_log(text: str) -> bool:
    """Whether a runtime log line is a key event that should be persisted to local disk."""
    return any(tag in text for tag in _KEY_LOG_TAGS)


def _append_capped(buf: list[str], line: str, limit: int = _MAX_MEMORY_LOGS) -> None:
    buf.append(line)
    if len(buf) > limit:
        del buf[:len(buf) - limit]


def _client_mismatch_message(info: "WindowInfo", server: Server) -> str | None:
    """Catch obvious Time-server vs Changwan-server window mismatches before clicking wrong coordinates."""
    title = info.title or ""
    if "畅玩服" in title and server != "changwan":
        return f"窗口“{info.label}”是畅玩服客户端，但当前选择的是时间服；请先切换服务器再启动"
    if server == "changwan" and "- (" in title and "畅玩服" not in title:
        return f"窗口“{info.label}”看起来是时间服客户端，但当前选择的是畅玩服；请先切换服务器再启动"
    return None


class ControllerError(Exception):
    """A refusal the window shows to the operator (Chinese message)."""


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    title: str
    cls: str
    server: str
    role: str
    label: str
    win: GameWindow

    @property
    def stable_key(self) -> str:
        if self.role:
            return f"{self.server}|{self.role}"
        return f"hwnd:{self.hwnd:#x}"


class _LinkedStopEvent:
    """Stop event for one worker: trips on either its own ``local`` stop or the shared hotkey."""

    def __init__(self, local: threading.Event, shared: threading.Event) -> None:
        self._local = local
        self._shared = shared

    def is_set(self) -> bool:
        return self._local.is_set() or self._shared.is_set()

    def set(self) -> None:
        self._local.set()

    def clear(self) -> None:
        self._local.clear()


class _LockedTextReader:
    """Serialize ONNX OCR calls when multiple window workers share one RapidTextReader."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self._lock = threading.Lock()

    def read(self, *args, **kwargs):
        with self._lock:
            return self._inner.read(*args, **kwargs)


class _WindowWorker:
    """Isolated runtime state, thread, and log buffer for one controlled game window."""

    def __init__(self, info: WindowInfo) -> None:
        self.info = info
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.stop_event: _LinkedStopEvent | None = None
        self.kind: str = ""
        self.state: str = "idle"
        self.logs: list[str] = []
        self.results: list[str] = []

    @property
    def alive(self) -> bool:
        return self.state != "idle" and self.thread is not None and self.thread.is_alive()

    @property
    def running(self) -> bool:
        return self.alive and self.kind == "run"


def _safe_window_log_dir(info: WindowInfo) -> str:
    base = info.role or f"hwnd_{info.hwnd:x}"
    slug = _INVALID_PATH_CHARS.sub("_", base).strip("._") or f"hwnd_{info.hwnd:x}"
    digest = hashlib.sha1(f"{info.hwnd}:{info.server}:{info.role}".encode("utf-8")).hexdigest()[:6]
    return f"{slug}_{digest}"


def _silver_enroll_plan(text: str, known: dict[str, object]) -> list[str]:
    """Steps for typing into our own silver box without adjacent digits touching or truncating.

    Single digits (``"5"``) and two-digit values ending in ``0`` (``"10"``) run in one pass.
    Longer runs such as ``"12345"`` or ``"1234567890"`` are split into one isolated non-zero digit
    at a time (so pairs like Changwan's ``23`` never sit flush and lose an anti-aliased edge
    column, and the box's max-digit limit is never hit), followed by ``"<lead>0"`` when ``0`` is
    requested (preferring ``"1"`` as the narrowest prefix with the widest gap).
    """
    if len(text) == 1 or (len(text) == 2 and text[1] == "0"):
        return [text]
    nonzeros = [ch for ch in dict.fromkeys(text) if ch != "0"]
    plan = list(nonzeros)
    if "0" in text:
        lead = "1" if ("1" in nonzeros or "1" in known) else nonzeros[0]
        plan.append(lead + "0")
    return plan


class Controller:
    def __init__(self, base_dir: Path | str, *, game_factory: Callable[[], object] | None = None,
                 hotkey_factory=None, clock: Clock | None = None,
                 text_reader_factory: Callable[[], object] = RapidTextReader,
                 window_scanner: Callable[[], list[GameWindow]] | None = None,
                 window_game_factory: Callable[[GameWindow, bool], object] | None = None) -> None:
        self.base = Path(base_dir)
        self.log_dir = self.base / "logs"
        self._game_factory = game_factory
        self._hotkey_factory = hotkey_factory or StopHotkey
        self._clock = clock or _SystemClock()
        self._text_reader_factory = text_reader_factory
        self._window_scanner = window_scanner or find_game_windows
        self._window_game_factory = window_game_factory
        self.events: queue.Queue = queue.Queue()
        self.settings = self._load_settings()
        # Which game client this controller works against.  It selects the window rectangles, the
        # reference assets and the data directory (data/ or data_changwan/).
        self.server: Server = self._normalize_client(self.settings.get("server"))
        set_server(self.server)
        self.data_dir = data_dir_for(self.base, self.server)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store = TemplateStore(self.data_dir)
        self.servers = ServerGoodsManager(self.data_dir)
        self._current_server: str = self._normalize_server(self.settings.get("current_server"))
        self.servers.get(self._current_server)  # ensures legacy price.csv -> goods.json migration on startup
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._storage: StorageRunner | None = None

        self._windows: dict[int, WindowInfo] = {}
        self._workers: dict[int, _WindowWorker] = {}
        self._all_logs: list[str] = []
        self._logs_lock = threading.Lock()
        self._file_log_lock = threading.Lock()
        self._settings_lock = threading.RLock()
        self._hotkey_lock = threading.Lock()
        self._hotkey_refcount = 0
        self._hotkey = None
        self._global_stop = threading.Event()
        self._shared_text_reader = None
        self._text_reader_lock = threading.Lock()

    # ---- settings and servers ---------------------------------------------------------------------------------
    @staticmethod
    def _normalize_client(server: str | None) -> Server:
        return server if server in SERVERS else "time"

    @staticmethod
    def _normalize_server(server: str | None) -> str:
        text = (server or "").strip()
        return text or DEFAULT_SERVER

    def switch_server(self, server: str) -> None:
        """Switch between the time and Changwan clients; each owns its templates and goods catalogue."""
        if server not in SERVERS:
            raise ControllerError(f"服务器必须是 {' / '.join(SERVER_LABELS[s] for s in SERVERS)} 之一")
        if self.busy:
            raise ControllerError("有任务正在运行，请先停止后再切换服务器")
        if server == self.server:
            set_server(server)
            return
        # Persist the catalogue of the client being left before its manager is replaced, so edits
        # made through the controller (not only through the window's save button) are not lost.
        try:
            self.servers.save(self._current_server)
        except OSError as exc:
            raise ControllerError(f"切换前保存当前货物清单失败：{exc}") from exc
        self.server = server
        set_server(server)
        self.save_settings(server=server)
        self.data_dir = data_dir_for(self.base, server)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store = TemplateStore(self.data_dir)
        self.servers = ServerGoodsManager(self.data_dir)
        self.servers.get(self._current_server)
        self.events.put(("goods", None))

    @property
    def current_server(self) -> str:
        return self._current_server

    @property
    def goods(self) -> GoodsStore:
        """Current selected server's goods catalogue (defaults to ``DEFAULT_SERVER``)."""
        return self.servers.get(self._current_server)

    def list_servers(self) -> list[str]:
        extra = [info.server for info in self._windows.values()]
        extra.append(self._current_server)
        return self.servers.list_servers(extra)

    def select_server(self, server: str) -> GoodsStore:
        norm = self._normalize_server(server)
        store = self.servers.get(norm)
        self._current_server = norm
        self.save_settings(current_server=norm)
        return store

    def ensure_server(self, server: str) -> GoodsStore:
        norm = self._normalize_server(server)
        store = self.servers.get(norm)
        self.servers.save(norm)
        return store

    def copy_goods_from_server(self, source: str, target: str | None = None) -> int:
        dst = self._normalize_server(target or self._current_server)
        if self.server_busy(dst):
            raise ControllerError(f"区服“{dst}”有窗口正在运行，请先停止后再复制清单")
        try:
            count = self.servers.copy_server(source, dst)
        except ValueError as exc:
            raise ControllerError(str(exc)) from exc
        self.events.put(("goods", None))
        return count

    def _load_settings(self) -> dict:
        path = self.base / SETTINGS_FILE
        defaults: dict = {
            "max_total": None,
            "max_silver_digits": 6,
            "mode": "observe",
            "trade_kind": "both",
            "storage_threshold": 17,
            "shout_prefix": DEFAULT_SHOUT_PREFIX,
            "server": "time",
            "current_server": DEFAULT_SERVER,
            "shout_prefixes": {},
            "shout_custom_texts": {},
            "window_shout_texts": {},
            "auto_shout": False,
            "shout_interval_s": 30,
            "window_configs": {},
        }
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    defaults.update(loaded)
            except (OSError, ValueError):
                pass
        if not isinstance(defaults.get("shout_prefixes"), dict):
            defaults["shout_prefixes"] = {}
        if not isinstance(defaults.get("shout_custom_texts"), dict):
            defaults["shout_custom_texts"] = {}
        if not isinstance(defaults.get("window_shout_texts"), dict):
            defaults["window_shout_texts"] = {}
        if not isinstance(defaults.get("window_configs"), dict):
            defaults["window_configs"] = {}
        return defaults

    def save_settings(self, **changes) -> None:
        with self._settings_lock:
            self.settings.update(changes)
            tmp = (self.base / SETTINGS_FILE).with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.base / SETTINGS_FILE)

    def shout_prefix_for(self, server: str | None = None) -> str:
        norm = self._normalize_server(server or self._current_server)
        prefixes = self.settings.get("shout_prefixes", {})
        if norm in prefixes:
            return str(prefixes[norm])
        return str(self.settings.get("shout_prefix", DEFAULT_SHOUT_PREFIX))

    def save_shout_prefix(self, prefix: str, server: str | None = None) -> None:
        norm = self._normalize_server(server or self._current_server)
        prefixes = dict(self.settings.get("shout_prefixes", {}))
        prefixes[norm] = prefix
        updates: dict = {"shout_prefixes": prefixes}
        if norm == DEFAULT_SERVER:
            updates["shout_prefix"] = prefix
        self.save_settings(**updates)

    def save(self, server: str | None = None) -> None:
        """Write goods.json and the strict price.csv for ``server`` (default: current server)."""
        self.servers.save(self._normalize_server(server or self._current_server))

    def export_excel(self, path: Path | str, server: str | None = None) -> Path:
        norm = self._normalize_server(server or self._current_server)
        return self.servers.get(norm).export_excel(path)

    def import_excel(self, path: Path | str, server: str | None = None) -> int:
        norm = self._normalize_server(server or self._current_server)
        if self._legacy_busy() or self.server_busy(norm):
            raise ControllerError("有任务正在运行，请先停止后再导入 Excel")
        count = self.servers.get(norm).import_excel(path)
        self.save(norm)
        return count

    def shout_text(self, prefix: str | None = None, server: str | None = None) -> str:
        norm = self._normalize_server(server or self._current_server)
        text_prefix = self.shout_prefix_for(norm) if prefix is None else prefix
        return build_shout_text(self.servers.get(norm).sorted_goods(), prefix=text_prefix)

    def _window_shout_info(self, hwnd: int | None) -> WindowInfo | None:
        if hwnd is None:
            return None
        return self._windows.get(hwnd)

    def has_custom_shout_text(self, server: str | None = None, *, hwnd: int | None = None) -> bool:
        info = self._window_shout_info(hwnd)
        with self._settings_lock:
            if info is not None:
                return info.stable_key in self.settings.get("window_shout_texts", {})
            norm = self._normalize_server(server or self._current_server)
            return norm in self.settings.get("shout_custom_texts", {})

    def save_custom_shout_text(self, text: str, server: str | None = None, *, hwnd: int | None = None) -> None:
        info = self._window_shout_info(hwnd)
        with self._settings_lock:
            if info is not None:
                win_customs = dict(self.settings.get("window_shout_texts", {}))
                if win_customs.get(info.stable_key) == text:
                    return
                win_customs[info.stable_key] = text
                self.save_settings(window_shout_texts=win_customs)
                return
            norm = self._normalize_server(server or self._current_server)
            customs = dict(self.settings.get("shout_custom_texts", {}))
            if customs.get(norm) == text:
                return
            customs[norm] = text
            self.save_settings(shout_custom_texts=customs)

    def clear_custom_shout_text(self, server: str | None = None, *, hwnd: int | None = None) -> None:
        info = self._window_shout_info(hwnd)
        with self._settings_lock:
            if info is not None:
                win_customs = dict(self.settings.get("window_shout_texts", {}))
                if info.stable_key not in win_customs:
                    return
                win_customs.pop(info.stable_key, None)
                self.save_settings(window_shout_texts=win_customs)
                return
            norm = self._normalize_server(server or self._current_server)
            customs = dict(self.settings.get("shout_custom_texts", {}))
            if norm not in customs:
                return
            customs.pop(norm, None)
            self.save_settings(shout_custom_texts=customs)

    def effective_shout_text_for_key(self, stable_key: str, server: str) -> str:
        """Latest shout text for one account (``stable_key``), falling back to server default/auto."""
        norm = self._normalize_server(server)
        with self._settings_lock:
            win_customs = self.settings.get("window_shout_texts", {})
            if stable_key in win_customs:
                return str(win_customs[stable_key])
            customs = self.settings.get("shout_custom_texts", {})
            if norm in customs:
                return str(customs[norm])
        return self.shout_text(server=norm)

    def effective_shout_text(self, server: str | None = None, *, hwnd: int | None = None) -> str:
        """Latest shout text: per-account manual edit takes precedence, then server custom/auto."""
        info = self._window_shout_info(hwnd)
        if info is not None:
            return self.effective_shout_text_for_key(info.stable_key, info.server)
        norm = self._normalize_server(server or self._current_server)
        with self._settings_lock:
            customs = self.settings.get("shout_custom_texts", {})
            if norm in customs:
                return str(customs[norm])
        return self.shout_text(server=norm)

    def config(self, mode: str) -> Config:
        try:
            return Config(mode=mode, server=self.server,
                          max_total=self.settings.get("max_total"),
                          max_silver_digits=self.settings.get("max_silver_digits"),
                          trade_kind=self.settings.get("trade_kind", "both"),
                          storage_threshold=self.settings.get("storage_threshold", 17),
                          auto_shout=bool(self.settings.get("auto_shout", False)),
                          shout_interval_s=float(self.settings.get("shout_interval_s", 30)),
                          foreground_wait_s=15, data_dir=self.data_dir, log_dir=self.log_dir)
        except ConfigError as exc:
            raise ControllerError(str(exc)) from exc

    # ---- window discovery & per-window config -----------------------------------------------------------------
    def scan_windows(self) -> list[WindowInfo]:
        raw_windows = self._window_scanner()
        infos: list[WindowInfo] = []
        new_map: dict[int, WindowInfo] = {}
        for win in raw_windows:
            server, role = parse_window_title(win.title)
            label = f"{role} · {server}" if role else f"{server} ({win.hwnd:#x})"
            info = WindowInfo(
                hwnd=win.hwnd,
                pid=win.pid,
                title=win.title,
                cls=win.cls,
                server=server,
                role=role,
                label=label,
                win=win,
            )
            infos.append(info)
            new_map[win.hwnd] = info
            self.servers.get(server)
            if win.hwnd not in self._workers:
                self._workers[win.hwnd] = _WindowWorker(info)
            else:
                self._workers[win.hwnd].info = info
        self._windows = new_map
        return infos

    def windows(self) -> list[WindowInfo]:
        return list(self._windows.values())

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return self._windows.get(hwnd)

    def _require_window(self, hwnd: int) -> WindowInfo:
        info = self._windows.get(hwnd)
        if info is None:
            self.scan_windows()
            info = self._windows.get(hwnd)
        if info is None:
            raise ControllerError(f"找不到游戏窗口（句柄 {hwnd:#x}），请先刷新窗口列表")
        return info

    def _window_defaults(self) -> dict:
        return {
            "mode": self.settings.get("mode", "observe"),
            "max_total": self.settings.get("max_total"),
            "max_silver_digits": self.settings.get("max_silver_digits", 6),
            "trade_kind": self.settings.get("trade_kind", "both"),
            "storage_threshold": self.settings.get("storage_threshold", 17),
            "background": True,
            "auto_shout": bool(self.settings.get("auto_shout", False)),
            "shout_interval_s": self.settings.get("shout_interval_s", 30),
        }

    def window_config(self, hwnd: int) -> dict:
        info = self._windows.get(hwnd)
        cfg = self._window_defaults()
        if info is None:
            return cfg
        stored = self.settings.get("window_configs", {}).get(info.stable_key)
        if isinstance(stored, dict):
            cfg.update(stored)
        return cfg

    def save_window_config(self, hwnd: int, **changes) -> None:
        info = self._require_window(hwnd)
        all_cfgs = dict(self.settings.get("window_configs", {}))
        cur = self.window_config(hwnd)
        cur.update(changes)
        all_cfgs[info.stable_key] = cur
        self.save_settings(window_configs=all_cfgs)

    def _build_window_config(self, info: WindowInfo, *, mode_override: str | None = None) -> tuple[Config, bool]:
        wcfg = self.window_config(info.hwnd)
        mode = mode_override or str(wcfg.get("mode", "observe"))
        background = bool(wcfg.get("background", True))
        win_log_dir = self.log_dir / "windows" / _safe_window_log_dir(info)
        try:
            cfg = Config(
                mode=mode,
                server=self.server,
                max_total=wcfg.get("max_total"),
                max_silver_digits=wcfg.get("max_silver_digits", 6),
                trade_kind=wcfg.get("trade_kind", "both"),
                storage_threshold=wcfg.get("storage_threshold", 17),
                auto_shout=bool(wcfg.get("auto_shout", False)),
                shout_interval_s=float(wcfg.get("shout_interval_s", 30)),
                foreground_wait_s=15,
                data_dir=self.data_dir,
                log_dir=win_log_dir,
            )
        except ConfigError as exc:
            raise ControllerError(f"[{info.label}] {exc}") from exc
        return cfg, background

    # ---- status & logs ----------------------------------------------------------------------------------------
    def _legacy_busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def busy(self) -> bool:
        return self._legacy_busy() or any(w.alive for w in self._workers.values())

    @property
    def running(self) -> bool:
        legacy_running = self._legacy_busy() and getattr(self._thread, "kind", "") == "run"
        return legacy_running or self.any_running()

    def any_running(self) -> bool:
        return any(w.alive for w in self._workers.values())

    def running_count(self) -> int:
        return sum(1 for w in self._workers.values() if w.alive)

    def window_busy(self, hwnd: int) -> bool:
        worker = self._workers.get(hwnd)
        return worker is not None and worker.alive

    def window_running(self, hwnd: int) -> bool:
        worker = self._workers.get(hwnd)
        return worker is not None and worker.running

    def window_state(self, hwnd: int) -> str:
        worker = self._workers.get(hwnd)
        if worker is None or not worker.alive:
            return "idle"
        return worker.state

    def server_busy(self, server: str) -> bool:
        norm = self._normalize_server(server)
        return any(w.alive and w.info.server == norm for w in self._workers.values())

    def window_logs(self, hwnd: int) -> list[str]:
        worker = self._workers.get(hwnd)
        if worker is None:
            return []
        with worker.lock:
            return list(worker.logs)

    def window_results(self, hwnd: int) -> list[str]:
        worker = self._workers.get(hwnd)
        if worker is None:
            return []
        with worker.lock:
            return list(worker.results)

    def all_logs(self) -> list[str]:
        with self._logs_lock:
            return list(self._all_logs)

    def _persist_key_log(self, text: str, *, worker: _WindowWorker | None = None) -> None:
        """Append key runtime logs to daily local files (global + per-window when applicable)."""
        if not is_key_log(text):
            return
        now = datetime.now()
        day = now.strftime("%Y%m%d")
        ts = now.strftime("%Y-%m-%d %H:%M:%S")
        global_line = f"{ts} [{worker.info.label}] {text}\n" if worker is not None else f"{ts} {text}\n"
        targets: list[tuple[Path, str]] = [
            (self.log_dir / "events" / f"{day}.log", global_line),
        ]
        if worker is not None:
            win_dir = self.log_dir / "windows" / _safe_window_log_dir(worker.info) / "events"
            targets.append((win_dir / f"{day}.log", f"{ts} {text}\n"))
        with self._file_log_lock:
            for path, line in targets:
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with open(path, "a", encoding="utf-8") as fh:
                        fh.write(line)
                except OSError:
                    pass  # disk logging failure must never disrupt live trading

    def log(self, text: str) -> None:
        with self._logs_lock:
            _append_capped(self._all_logs, text)
        self._persist_key_log(text)
        self.events.put(("log", text))

    def _win_log(self, worker: _WindowWorker, text: str) -> None:
        line = f"[{worker.info.label}] {text}"
        with worker.lock:
            _append_capped(worker.logs, text)
            if (is_key_log(text) or "喊话" in text or "开始" in text or "停止" in text):
                _append_capped(worker.results, text)
        with self._logs_lock:
            _append_capped(self._all_logs, line)
        self._persist_key_log(text, worker=worker)
        self.events.put(("win_log", (worker.info.hwnd, text)))

    # ---- shared hotkey & OCR reader ---------------------------------------------------------------------------
    def _acquire_hotkey(self, hotkey_text: str) -> _LinkedStopEvent:
        with self._hotkey_lock:
            hk_thread = getattr(self._hotkey, "_thread", None) if self._hotkey is not None else None
            hk_dead = (
                self._hotkey is None
                or self._global_stop.is_set()
                or (hk_thread is not None and not hk_thread.is_alive())
            )
            if self._hotkey_refcount == 0 or hk_dead:
                if self._hotkey is not None:
                    try:
                        self._hotkey.close()
                    except Exception:  # noqa: BLE001
                        pass
                    self._hotkey = None
                self._global_stop = threading.Event()
                hk = self._hotkey_factory(hotkey_text, self._global_stop)
                hk.start()
                self._hotkey = hk
            self._hotkey_refcount += 1
            return _LinkedStopEvent(threading.Event(), self._global_stop)

    def wait_stopped(self, timeout: float = 1.5) -> None:
        """Wait briefly for stopping worker threads to run their finally blocks (release keys/hotkey)."""
        import time
        deadline = time.monotonic() + max(0.0, timeout)
        threads: list[threading.Thread] = []
        if self._thread is not None:
            threads.append(self._thread)
        for worker in list(self._workers.values()):
            if worker.thread is not None:
                threads.append(worker.thread)
        for thread in threads:
            if not thread.is_alive():
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(timeout=remaining)

    def _release_hotkey(self) -> None:
        with self._hotkey_lock:
            if self._hotkey_refcount <= 0:
                return
            self._hotkey_refcount -= 1
            if self._hotkey_refcount == 0 and self._hotkey is not None:
                try:
                    self._hotkey.close()
                finally:
                    self._hotkey = None

    def _get_text_reader(self):
        if self._text_reader_factory is not RapidTextReader:
            return self._text_reader_factory()
        with self._text_reader_lock:
            if self._shared_text_reader is None:
                self._shared_text_reader = _LockedTextReader(RapidTextReader())
            return self._shared_text_reader

    # ---- legacy single-window jobs ----------------------------------------------------------------------------
    def _launch(self, kind: str, body: Callable[[], None]) -> None:
        if self.busy:
            raise ControllerError("已经有任务在运行，请先停止或等它结束")
        self._stop = threading.Event()

        def work() -> None:
            set_server(self.server)
            self.events.put(("state", {"run": "running", "store": "storing"}.get(kind, "working")))
            try:
                body()
            except (EnrollError, ControllerError, ValueError, OSError, RuntimeError, AimSetupError) as exc:
                self.log(f"失败：{exc}")
            except Exception as exc:  # noqa: BLE001 - the window must never die with the worker
                self.log(f"出错了：{type(exc).__name__}: {exc}")
            finally:
                self._thread = None
                self.events.put(("state", "idle"))

        thread = threading.Thread(target=work, daemon=True, name=f"job-{kind}")
        thread.kind = kind  # type: ignore[attr-defined]
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        if not self.busy:
            raise ControllerError("现在没有在运行的任务（没有在运行）")
        if self._legacy_busy():
            self._stop.set()
        if self.any_running():
            self.stop_all_windows()

    def _open_game(self, cfg: Config):
        game = _require_game(self._game_factory)
        pid = _game_window_pid(game)
        if pid is not None:
            check_input_elevation(pid)
        ready = wait_for_foreground(game, cfg.foreground_wait_s, self._clock,
                                    on_wait=lambda: self.log(foreground_hint(cfg.foreground_wait_s)),
                                    is_stopped=self._stop.is_set)
        if not ready:
            raise ControllerError(f"游戏窗口在 {cfg.foreground_wait_s:g} 秒内没有来到最前，请点击游戏窗口后重试")
        return game

    def start(self, mode: str) -> None:
        cfg = self.config(mode)
        if self.goods.goods() and not self.goods.active_goods():
            raise ControllerError("请先在货物清单中勾选至少一项要收购的货物")
        gaps = _all_gaps(self.goods.active_price_book(), self.store)
        if gaps:
            raise ControllerError("还不能开始：\n" + "\n".join(gaps))
        self._launch("run", lambda: self._run(cfg))

    def _run(self, cfg: Config) -> None:
        self._storage = None
        self.log(f"开始运行（模式：{cfg.mode}）")
        game = self._open_game(cfg)
        hotkey = self._hotkey_factory(cfg.stop_hotkey, self._stop)
        hotkey.start()
        try:
            aimer, (dx, dy) = build_aimer(game, cfg, self._clock)
            self.log(f"光标尖端相对系统指针偏移 ({dx},{dy})；瞄准点击已就绪。")
            book = self.goods.active_price_book()
            reader = TradeReader(game, self.store, book, cfg, self._clock, self._stop, aimer=aimer,
                                 text_reader=self._get_text_reader(), goods=self.goods)
            runner = TradeRunner(game, reader, book, self.store, cfg, _EventLogbook(Logbook(cfg.log_dir), self),
                                 self._stop, self._clock, aimer=aimer, status=self.log, goods=self.goods)
            storage = None
            if cfg.mode == "auto" and cfg.storage_threshold > 0:
                storage = StorageRunner(game, aimer, cfg, self._clock, self._stop,
                                        threshold=cfg.storage_threshold, status=self.log,
                                        log=StorageLog(cfg.log_dir))
                self._storage = storage
                outcome = storage.check_and_run(skip_if_trade_window=True)
                self.log(format_storage_outcome(outcome))
                if outcome.kind in ("failed", "aborted"):
                    return
            shout = None
            if cfg.auto_shout:
                server_name = self._current_server
                shout = ShoutScheduler(
                    game, aimer, cfg, self._clock, self._stop,
                    text_provider=lambda s=server_name: self.effective_shout_text(s),
                    status=self.log,
                )
            self.log("等待交易窗口出现……")
            run_kwargs: dict = {"on_completed": self._storage_after_trade if storage is not None else None}
            if shout is not None:
                run_kwargs["on_idle"] = shout.maybe_shout
            runner.run_forever(**run_kwargs)
        finally:
            hotkey.close()
            self.log("运行已停止。")

    def _storage_after_trade(self) -> None:
        if self._storage is None:
            return
        self.log("背包检查：交易完成后查看背包。")
        outcome = self._storage.check_and_run(skip_if_trade_window=True)
        self.log(format_storage_outcome(outcome))

    def store_now(self) -> None:
        cfg = self.config("observe")
        self._launch("store", lambda: self._store(cfg))

    def _store(self, cfg: Config) -> None:
        self.log("检查背包……")
        game = self._open_game(cfg)
        hotkey = self._hotkey_factory(cfg.stop_hotkey, self._stop)
        hotkey.start()
        try:
            aimer, (dx, dy) = build_aimer(game, cfg, self._clock)
            self.log(f"光标尖端相对系统指针偏移 ({dx},{dy})；瞄准点击已就绪。")
            threshold = cfg.storage_threshold if cfg.storage_threshold > 0 else 17
            runner = StorageRunner(game, aimer, cfg, self._clock, self._stop, threshold=threshold,
                                   status=self.log, log=StorageLog(cfg.log_dir))
            self.log(format_storage_outcome(runner.check_and_run()))
        finally:
            hotkey.close()

    # ---- multi-window concurrent jobs -------------------------------------------------------------------------
    def _create_window_game(self, info: WindowInfo, background: bool):
        if self._window_game_factory is not None:
            return self._window_game_factory(info.win, background)
        if background:
            return BackgroundGame(info.win)
        return LiveGame(info.win)

    def _open_window_game(self, info: WindowInfo, cfg: Config, background: bool,
                          stop_event, log_fn: Callable[[str], None]):
        check_input_elevation(info.pid)
        game = self._create_window_game(info, background)
        if background:
            if not game.window_ok():
                raise ControllerError("游戏窗口不可用或已最小化；请保持窗口还原（可以放在后台被其他窗口挡住）后重试")
            return game
        ready = wait_for_foreground(
            game, cfg.foreground_wait_s, self._clock,
            on_wait=lambda: log_fn(foreground_hint(cfg.foreground_wait_s)),
            is_stopped=stop_event.is_set,
        )
        if not ready:
            raise ControllerError(f"游戏窗口在 {cfg.foreground_wait_s:g} 秒内没有来到最前，请点击游戏窗口后重试")
        return game

    def _launch_window(self, worker: _WindowWorker, kind: str, stop_event: _LinkedStopEvent,
                       body: Callable[[], None]) -> None:
        worker.kind = kind
        worker.stop_event = stop_event
        worker.state = "running" if kind == "run" else "storing"
        hwnd = worker.info.hwnd

        def work() -> None:
            set_server(self.server)
            self.events.put(("win_state", (hwnd, worker.state)))
            try:
                body()
            except (EnrollError, ControllerError, ValueError, OSError, RuntimeError, AimSetupError) as exc:
                self._win_log(worker, f"失败：{exc}")
            except Exception as exc:  # noqa: BLE001 - one window's failure must never affect other windows
                self._win_log(worker, f"出错了：{type(exc).__name__}: {exc}")
            finally:
                self._release_hotkey()
                worker.state = "idle"
                worker.thread = None
                self.events.put(("win_state", (hwnd, "idle")))

        thread = threading.Thread(target=work, daemon=True, name=f"win-{hwnd:x}-{kind}")
        worker.thread = thread
        thread.start()

    def start_window(self, hwnd: int, mode: str | None = None) -> None:
        if self._legacy_busy():
            raise ControllerError("已有任务在运行，请先停止后再启动窗口")
        info = self._require_window(hwnd)
        worker = self._workers.setdefault(hwnd, _WindowWorker(info))
        worker.info = info
        if worker.alive:
            raise ControllerError(f"窗口“{info.label}”已经在运行中")
        mismatch = _client_mismatch_message(info, self.server)
        if mismatch is not None:
            raise ControllerError(mismatch)

        goods_store = self.servers.get(info.server)
        if goods_store.goods() and not goods_store.active_goods():
            raise ControllerError(f"区服“{info.server}”还没有勾选任何要收购的货物")
        gaps = _all_gaps(goods_store.active_price_book(), self.store)
        if gaps:
            raise ControllerError(f"区服“{info.server}”还不能开始：\n" + "\n".join(gaps))

        cfg, background = self._build_window_config(info, mode_override=mode)
        try:
            stop_event = self._acquire_hotkey(cfg.stop_hotkey)
        except Exception as exc:
            raise ControllerError(f"启动停止热键失败：{exc}") from exc

        self._launch_window(
            worker,
            "run",
            stop_event,
            lambda: self._run_window(worker, info, goods_store, cfg, background, stop_event),
        )

    def _run_window(self, worker: _WindowWorker, info: WindowInfo, goods_store: GoodsStore,
                    cfg: Config, background: bool, stop_event: _LinkedStopEvent) -> None:
        log = lambda text: self._win_log(worker, text)
        mode_tag = "后台" if background else "前台"
        log(f"开始运行（区服：{info.server}，模式：{cfg.mode}，{mode_tag}）")
        game = self._open_window_game(info, cfg, background, stop_event, log)
        aimer, (dx, dy) = build_aimer(game, cfg, self._clock)
        log(f"光标尖端相对系统指针偏移 ({dx},{dy})；瞄准点击已就绪。")
        book = goods_store.active_price_book()
        reader = TradeReader(
            game, self.store, book, cfg, self._clock, stop_event,
            aimer=aimer, text_reader=self._get_text_reader(), goods=goods_store,
        )
        logbook = _WindowEventLogbook(Logbook(cfg.log_dir), worker, self)
        runner = TradeRunner(
            game, reader, book, self.store, cfg, logbook, stop_event, self._clock,
            aimer=aimer, status=log, goods=goods_store,
        )
        storage = None
        if cfg.mode == "auto" and cfg.storage_threshold > 0:
            storage = StorageRunner(
                game, aimer, cfg, self._clock, stop_event,
                threshold=cfg.storage_threshold, status=log, log=StorageLog(cfg.log_dir),
            )
            outcome = storage.check_and_run(skip_if_trade_window=True)
            log(format_storage_outcome(outcome))
            if outcome.kind in ("failed", "aborted"):
                log("运行已停止。")
                return

        def storage_after_trade() -> None:
            if storage is None:
                return
            log("背包检查：交易完成后查看背包。")
            out = storage.check_and_run(skip_if_trade_window=True)
            log(format_storage_outcome(out))

        shout = None
        if cfg.auto_shout:
            account_key = info.stable_key
            account_server = info.server
            shout = ShoutScheduler(
                game, aimer, cfg, self._clock, stop_event,
                text_provider=lambda k=account_key, s=account_server: self.effective_shout_text_for_key(k, s),
                status=log,
            )

        log("等待交易窗口出现……")
        run_kwargs: dict = {"on_completed": storage_after_trade if storage is not None else None}
        if shout is not None:
            run_kwargs["on_idle"] = shout.maybe_shout
        runner.run_forever(**run_kwargs)
        log("运行已停止。")

    def store_window_now(self, hwnd: int) -> None:
        if self._legacy_busy():
            raise ControllerError("已有任务在运行，请先停止后再存仓")
        info = self._require_window(hwnd)
        worker = self._workers.setdefault(hwnd, _WindowWorker(info))
        worker.info = info
        if worker.alive:
            raise ControllerError(f"窗口“{info.label}”正在运行中")
        mismatch = _client_mismatch_message(info, self.server)
        if mismatch is not None:
            raise ControllerError(mismatch)

        wcfg = self.window_config(hwnd)
        background = bool(wcfg.get("background", True))
        try:
            cfg = Config(
                mode="observe",
                server=self.server,
                max_total=wcfg.get("max_total"),
                max_silver_digits=wcfg.get("max_silver_digits", 6),
                trade_kind=wcfg.get("trade_kind", "both"),
                storage_threshold=wcfg.get("storage_threshold", 17),
                foreground_wait_s=15,
                data_dir=self.data_dir,
                log_dir=self.log_dir / "windows" / _safe_window_log_dir(info),
            )
        except ConfigError as exc:
            raise ControllerError(f"[{info.label}] {exc}") from exc
        try:
            stop_event = self._acquire_hotkey(cfg.stop_hotkey)
        except Exception as exc:
            raise ControllerError(f"启动停止热键失败：{exc}") from exc

        self._launch_window(
            worker,
            "store",
            stop_event,
            lambda: self._store_window(worker, info, cfg, background, stop_event),
        )

    def _store_window(self, worker: _WindowWorker, info: WindowInfo, cfg: Config,
                      background: bool, stop_event: _LinkedStopEvent) -> None:
        log = lambda text: self._win_log(worker, text)
        log("检查背包……")
        game = self._open_window_game(info, cfg, background, stop_event, log)
        aimer, (dx, dy) = build_aimer(game, cfg, self._clock)
        log(f"光标尖端相对系统指针偏移 ({dx},{dy})；瞄准点击已就绪。")
        threshold = cfg.storage_threshold if cfg.storage_threshold > 0 else 17
        runner = StorageRunner(
            game, aimer, cfg, self._clock, stop_event,
            threshold=threshold, status=log, log=StorageLog(cfg.log_dir),
        )
        log(format_storage_outcome(runner.check_and_run()))

    def stop_window(self, hwnd: int) -> None:
        worker = self._workers.get(hwnd)
        if worker is None or not worker.alive or worker.stop_event is None:
            raise ControllerError(f"窗口 {hwnd:#x} 当前没有在运行")
        worker.stop_event.set()
        self._win_log(worker, "正在停止……")

    def start_all_windows(self) -> tuple[list[int], dict[int, str]]:
        infos = self.windows() or self.scan_windows()
        started: list[int] = []
        errors: dict[int, str] = {}
        for info in infos:
            if self.window_busy(info.hwnd):
                continue
            try:
                self.start_window(info.hwnd)
                started.append(info.hwnd)
            except ControllerError as exc:
                errors[info.hwnd] = str(exc)
        return started, errors

    def stop_all_windows(self) -> int:
        count = 0
        if self._legacy_busy():
            self._stop.set()
            count += 1
        for worker in list(self._workers.values()):
            if worker.alive and worker.stop_event is not None:
                worker.stop_event.set()
                self._win_log(worker, "正在停止……")
                count += 1
        return count

    # ---- collecting from the game -----------------------------------------------------------------------------
    def _collect(self, label: str, action: Callable[[object, Config, GoodsStore], str],
                 *, hwnd: int | None = None) -> None:
        cfg = self.config("observe")

        def body() -> None:
            if hwnd is not None:
                info = self._require_window(hwnd)
                if self.window_busy(hwnd):
                    raise ControllerError(f"窗口“{info.label}”正在运行中，请先停止后再采集")
                game = self._open_window_game(info, cfg, True, self._stop, self.log)
                goods_store = self.servers.get(info.server)
            else:
                game = self._open_game(cfg)
                goods_store = self.goods
            self.log(action(game, cfg, goods_store))

        self._launch("collect", body)

    @staticmethod
    def _pick(candidates: list[int], what: str, unit: str) -> int:
        """The one candidate index, or an ``EnrollError`` that says what to do (never a guess)."""
        if not candidates:
            raise EnrollError(f"没有找到可以采集的{what}：请让对方先把它放进交易窗口（已经采集过的不会重复选中，"
                              f"要重新采集请指定第几{unit}）")
        if len(candidates) > 1:
            raise EnrollError(f"有多个{what}还没采集（第 " + "、".join(str(i + 1) for i in candidates)
                              + f" {unit}）：请只放这一个，或者指定第几{unit}")
        return candidates[0]

    def collect_icon(self, name: str, slot: int | None = None, *, hwnd: int | None = None) -> None:
        """Collect ``name``'s icon.  Without ``slot`` it is the one filled slot nobody has collected yet."""
        def action(game, cfg, goods_store: GoodsStore) -> str:
            game.move_to(*park_point())
            self._clock.sleep(cfg.settle_s)
            frame = game.capture()
            if not trade_window_present(frame):
                raise EnrollError("没有在画面里找到交易窗口，请先打开交易窗口再采集")
            index = slot
            if index is None:
                empty = load_assets().empty_slot
                crops = [slot_rect("other", i).crop(frame) for i in range(3)]
                index = self._pick([i for i, c in enumerate(crops)
                                    if not np.array_equal(c, empty) and self.store.match_icon(c) in ([], [name])],
                                   "物品", "格")
            enroll_item(slot_rect("other", index).crop(frame).copy(), self.store, goods_store.price_book(), name)
            return f"已采集物品图标：{name}（第 {index + 1} 格）"
        self._collect("图标", action, hwnd=hwnd)

    def collect_summon(self, name: str, row: int | None = None, *, hwnd: int | None = None) -> None:
        """Collect ``name``'s name row (the summons view must be showing).  Without ``row``: the one new row."""
        def action(game, cfg, goods_store: GoodsStore) -> str:
            game.move_to(*park_point())
            self._clock.sleep(cfg.settle_s)
            frame = game.capture()
            if not trade_window_present(frame):
                raise EnrollError("没有在画面里找到交易窗口，请先打开交易窗口再采集")
            index = row
            if index is None:
                empty = load_assets().empty_summon_row
                crops = [summon_row_rect("other", i).crop(frame) for i in range(3)]
                index = self._pick([i for i, c in enumerate(crops)
                                    if not np.array_equal(c, empty) and self.store.match_summon(c) in ([], [name])],
                                   "召唤兽", "行")
            enroll_summon(summon_row_rect("other", index).crop(frame).copy(), self.store,
                          goods_store.price_book(), name)
            return f"已采集召唤兽名称：{name}（第 {index + 1} 行）"
        self._collect("召唤兽", action, hwnd=hwnd)

    def collect_text(self, item: str, line: str, slot: int | None = None, *, hwnd: int | None = None) -> None:
        """Read the tooltip of ``item`` and enrol the characters of ``line``.

        Without ``slot`` it is the slot that shows ``item``'s collected icon; two such slots must be told apart.
        """
        def action(game, cfg, _goods_store: GoodsStore) -> str:
            game.move_to(*park_point())
            self._clock.sleep(cfg.settle_s)
            frame = game.capture()
            if not trade_window_present(frame):
                raise EnrollError("没有在画面里找到交易窗口，请先打开交易窗口再采集")
            index = slot
            if index is None:
                crops = [slot_rect("other", i).crop(frame) for i in range(3)]
                holding = [i for i, c in enumerate(crops) if self.store.match_icon(c) == [item]]
                if not holding:
                    raise EnrollError(f"对方的格子里没有“{item}”的已采集图标：请让对方放上它，并先采集图标")
                index = self._pick(holding, f"“{item}”", "格") if len(holding) == 1 else None
                if index is None:
                    raise EnrollError(f"有多个“{item}”（第 " + "、".join(str(i + 1) for i in holding)
                                      + " 格）：请只放一个，或者指定第几格")
            elif self.store.match_icon(slot_rect("other", index).crop(frame)) != [item]:
                raise EnrollError(f"第 {index + 1} 格显示的不是“{item}”的已采集图标，请确认对方放对了物品，并先采集图标")
            aimer, _ = build_aimer(game, cfg, self._clock)
            box = capture_tooltip(game, aimer, self.store, index, item, DEFAULT_LINES, self._clock,
                                  cfg.settle_s, cfg.step_timeout_s)
            added = enroll_line(box, self.store, line)
            return f"已采集字模：新增 {added} 个字（“{line}”）"
        self._collect("字模", action, hwnd=hwnd)

    def collect_digits(self, font: str, box: str, text: str, *, hwnd: int | None = None) -> None:
        """Enrol the digit glyphs of one quantity/silver box, reusing ``enroll digits``.

        ``box`` is ``"qty:0"``/``"qty:1"``/``"qty:2"`` (read the other player's quantity box; the
        partner must have put that item there) or ``"silver"`` (our silver box is cleared and
        ``text`` typed into it, so the glyphs are certain).  The box must show exactly ``text``;
        a touching split is refused (the window has no interactive confirmation).
        """
        if font not in ("qty", "silver"):
            raise ControllerError("字体必须是数量框（qty）或银两框（silver）")
        try:
            kind, index = _parse_box(box)
            validate_digits_text(text)
            if kind == "silver" and text.startswith("0"):
                raise EnrollError("银两框会隐藏开头的 0（输入 0123 只显示 123）；请用不以 0 开头的数字录入")
        except (_CliError, EnrollError, ValueError) as exc:
            raise ControllerError(str(exc)) from exc

        def action(game, cfg, _goods_store: GoodsStore) -> str:
            def capture_box():
                if not game.window_ok():
                    raise GameWindowNotReady("录入过程中游戏窗口离开了最前或已关闭；已停止，没有录入任何字模")
                frame = game.capture()
                if not trade_window_present(frame):
                    raise GameWindowNotReady("录入过程中交易窗口关闭或离开了画面；已停止，没有录入任何字模")
                return (qty_rect("other", index) if kind == "qty" else silver_rect("own")).crop(frame).copy()

            if kind == "silver":
                try:
                    _press_silver_box(game, cfg, self._clock)
                except _CliError as exc:
                    raise ControllerError(str(exc)) from exc
                _pause(self._clock, cfg.settle_s)
                steps = _silver_enroll_plan(text, self.store.glyphs(font))
                for step_idx, step_text in enumerate(steps):
                    if self._stop.is_set():
                        raise ControllerError("采集已停止")
                    if len(steps) > 1:
                        self.log(f"正在采集银两数字“{step_text[-1]}”（{step_idx + 1}/{len(steps)}）……")
                    game.press_backspaces(16 if step_idx == 0 else max(4, len(steps[step_idx - 1]) + 2))
                    game.type_digits(step_text)
                    if step_idx == 0:
                        game.move_to(*park_point())
                    _pause(self._clock, cfg.settle_s)
                    try:
                        enroll_digits(capture_box, self.store, font, step_text,
                                      confirm=lambda _prompt: False, clock=self._clock,
                                      settle_s=cfg.settle_s, step_timeout_s=cfg.step_timeout_s,
                                      diag_dir=Path(cfg.log_dir) / "diag")
                    except EnrollError as exc:
                        raise ControllerError(str(exc)) from exc
                return f"已录入 {font} 数字字模：{text}"

            game.move_to(*park_point())
            _pause(self._clock, cfg.settle_s)
            try:
                enroll_digits(capture_box, self.store, font, text,
                              confirm=lambda _prompt: False, clock=self._clock,
                              settle_s=cfg.settle_s, step_timeout_s=cfg.step_timeout_s,
                              diag_dir=Path(cfg.log_dir) / "diag")
            except EnrollError as exc:
                raise ControllerError(str(exc)) from exc
            return f"已录入 {font} 数字字模：{text}"

        self._collect("数字字模", action, hwnd=hwnd)


class _EventLogbook:
    """The real logbook plus what the window needs: the summary line, and a refresh once counts changed."""

    def __init__(self, inner: Logbook, controller: Controller) -> None:
        self._inner, self._c = inner, controller

    def record(self, outcome, reading, frame):
        result = self._inner.record(outcome, reading, frame)
        self._c.log(format_outcome(outcome, reading, log_path=result))
        if outcome.kind == "completed":
            self._c.events.put(("goods", None))
        return result


class _WindowEventLogbook:
    """Per-window logbook wrapper: writes summary to that window's log and refreshes goods on completion."""

    def __init__(self, inner: Logbook, worker: _WindowWorker, controller: Controller) -> None:
        self._inner, self._worker, self._c = inner, worker, controller

    def record(self, outcome, reading, frame):
        result = self._inner.record(outcome, reading, frame)
        self._c._win_log(self._worker, format_outcome(outcome, reading, log_path=result))
        if outcome.kind == "completed":
            self._c.events.put(("goods", None))
        return result
