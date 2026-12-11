"""Per-server goods catalogues (``GoodsStore`` instances) over one shared ``data/`` template library.

``DEFAULT_SERVER`` ("默认区服") maps to the legacy ``data/goods.json`` + ``data/price.csv`` files so
existing single-server setups and tests continue working untouched. Named servers live under
``data/servers/<dir>/goods.json`` + ``price.csv``, tracked by ``data/servers/index.json``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from .goods import GoodsStore
from .winapi import DEFAULT_SERVER

_SERVERS_DIR = "servers"
_INDEX_FILE = "index.json"
_INVALID_CHARS = re.compile(r'[\\/:*?"<>|\s]+')


def _safe_dir_name(server: str, existing: set[str]) -> str:
    slug = _INVALID_CHARS.sub("_", server.strip()).strip("._") or "server"
    digest = hashlib.sha1(server.encode("utf-8")).hexdigest()[:8]
    candidate = f"{slug}_{digest}"
    while candidate in existing:
        digest = hashlib.sha1((server + candidate).encode("utf-8")).hexdigest()[:8]
        candidate = f"{slug}_{digest}"
    return candidate


class ServerGoodsManager:
    """Thread-safe registry mapping each game server name to its shared ``GoodsStore``."""

    def __init__(self, data_dir: Path | str) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._stores: dict[str, GoodsStore] = {}
        self._server_dirs: dict[str, str] = {}
        self._load_index()

    @property
    def _servers_root(self) -> Path:
        return self.data_dir / _SERVERS_DIR

    @property
    def _index_path(self) -> Path:
        return self._servers_root / _INDEX_FILE

    def _load_index(self) -> None:
        if not self._index_path.exists():
            return
        try:
            raw = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(raw, dict):
            mapping = raw.get("servers", raw)
            if isinstance(mapping, dict):
                for name, folder in mapping.items():
                    if isinstance(name, str) and name and name != DEFAULT_SERVER and isinstance(folder, str) and folder:
                        self._server_dirs[name] = folder

    def _save_index(self) -> None:
        self._servers_root.mkdir(parents=True, exist_ok=True)
        tmp = self._index_path.with_suffix(".json.tmp")
        payload = {"version": 1, "servers": self._server_dirs}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._index_path)

    @staticmethod
    def _normalize_server(server: str | None) -> str:
        text = (server or "").strip()
        return text or DEFAULT_SERVER

    def _paths_for(self, server: str) -> tuple[Path, Path]:
        if server == DEFAULT_SERVER:
            return self.data_dir / "goods.json", self.data_dir / "price.csv"
        folder = self._server_dirs.get(server)
        if folder is None:
            folder = _safe_dir_name(server, set(self._server_dirs.values()))
            self._server_dirs[server] = folder
            self._save_index()
        root = self._servers_root / folder
        root.mkdir(parents=True, exist_ok=True)
        return root / "goods.json", root / "price.csv"

    def list_servers(self, extra: Sequence[str] = ()) -> list[str]:
        with self._lock:
            seen: set[str] = set()
            out: list[str] = []

            def add(name: str) -> None:
                norm = self._normalize_server(name)
                if norm not in seen:
                    seen.add(norm)
                    out.append(norm)

            add(DEFAULT_SERVER)
            for name in self._server_dirs:
                add(name)
            for name in self._stores:
                add(name)
            for name in extra:
                add(name)
            return out

    def get(self, server: str | None = None) -> GoodsStore:
        norm = self._normalize_server(server)
        with self._lock:
            cached = self._stores.get(norm)
            if cached is not None:
                return cached
            goods_path, csv_path = self._paths_for(norm)
            if norm == DEFAULT_SERVER and not goods_path.exists() and csv_path.exists():
                store = GoodsStore.from_price_csv(goods_path, csv_path)
                store.save()
            else:
                store = GoodsStore(goods_path)
            self._stores[norm] = store
            return store

    def save(self, server: str | None = None) -> None:
        norm = self._normalize_server(server)
        with self._lock:
            store = self.get(norm)
            _, csv_path = self._paths_for(norm)
            store.save()
            store.export_price_csv(csv_path)

    def copy_server(self, source: str | None, target: str | None) -> int:
        src = self._normalize_server(source)
        dst = self._normalize_server(target)
        if src == dst:
            raise ValueError("源区服和目标区服不能相同")
        with self._lock:
            src_goods = [replace(g, collected=0) for g in self.get(src).goods()]
            dst_store = self.get(dst)
            dst_store.replace_all(src_goods)
            self.save(dst)
            return len(src_goods)
