"""Strict loader for the user-maintained CSV price table.

Every trade amount is computed from this table, so anything ambiguous is a
fatal error instead of a silent default: a misread price means paying the
wrong amount.  The file is edited in Excel, so UTF-8 BOM, CRLF line endings,
blank lines and space-padded cells are accepted; everything else must match
exactly.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

HEADER = ["类别", "名称", "识别方式", "变体", "单价"]
CATEGORIES = {"物品", "召唤兽"}
MODES = {"图标", "悬停", "名称"}
_PRICE = re.compile(r"[0-9]+")


class PriceBookError(Exception):
    def __init__(self, row: int, message: str) -> None:
        super().__init__(f"price table row {row}: {message}")
        self.row = row
        self.message = message


@dataclass(frozen=True)
class PriceRow:
    category: Literal["物品", "召唤兽"]
    name: str
    mode: Literal["图标", "悬停", "名称"]
    variant: str
    price: int


class PriceBook:
    def __init__(self, rows: list[PriceRow]) -> None:
        self._rows = list(rows)
        self._item_modes: dict[str, str] = {}
        self._item_prices: dict[tuple[str, str], int] = {}
        self._summon_prices: dict[str, int] = {}
        self._variants: dict[str, list[str]] = {}
        for row in self._rows:
            if row.category == "召唤兽":
                self._summon_prices[row.name] = row.price
                continue
            self._item_modes[row.name] = row.mode
            self._item_prices[(row.name, row.variant)] = row.price
            if row.mode == "悬停":
                self._variants.setdefault(row.name, []).append(row.variant)

    @classmethod
    def load(cls, path: Path) -> PriceBook:
        raw = Path(path).read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            # Excel's plain "CSV" save is GBK on a Chinese Windows; read it as is, never ask to convert.
            text = raw.decode("gb18030")
        records = list(enumerate(csv.reader(io.StringIO(text, newline="")), start=1))

        if not records:
            raise PriceBookError(1, "missing header")
        header_row, header_cells = records[0]
        if [cell.strip() for cell in header_cells] != HEADER:
            raise PriceBookError(header_row, f"header must be exactly {','.join(HEADER)}")

        rows: list[PriceRow] = []
        seen: set[tuple[str, str, str]] = set()
        item_modes: dict[str, str] = {}
        for row_number, cells in records[1:]:
            fields = [cell.strip() for cell in cells]
            if all(field == "" for field in fields):  # fully blank line (so strip)
                continue
            if len(fields) != len(HEADER):
                raise PriceBookError(
                    row_number, f"expected {len(HEADER)} columns, got {len(fields)}"
                )
            category, name, mode, variant, price_text = fields

            if category not in CATEGORIES:
                raise PriceBookError(row_number, f"unknown 类别 {category!r}")
            if mode not in MODES:
                raise PriceBookError(row_number, f"unknown 识别方式 {mode!r}")
            if not name:
                raise PriceBookError(row_number, "empty 名称")
            if not _PRICE.fullmatch(price_text) or int(price_text) <= 0:
                raise PriceBookError(
                    row_number, f"单价 {price_text!r} is not a positive integer"
                )
            price = int(price_text)

            if category == "召唤兽":
                if mode != "名称":
                    raise PriceBookError(
                        row_number, f"召唤兽 must use 识别方式 名称, got {mode!r}"
                    )
                if variant:
                    raise PriceBookError(row_number, "召唤兽 must not have a 变体")
            else:  # 物品
                if mode == "名称":
                    raise PriceBookError(row_number, "物品 识别方式 must be 图标 or 悬停")
                if mode == "图标" and variant:
                    raise PriceBookError(row_number, "图标 item must not have a 变体")
                if mode == "悬停" and not variant:
                    raise PriceBookError(row_number, "悬停 item must have a 变体")

            key = (category, name, variant)
            if key in seen:
                raise PriceBookError(
                    row_number, f"duplicate row for {category}/{name}/{variant}"
                )
            if category == "物品":
                previous = item_modes.get(name)
                if previous is not None and previous != mode:
                    raise PriceBookError(
                        row_number, f"item {name!r} used as both {previous} and {mode}"
                    )
                item_modes[name] = mode

            seen.add(key)
            rows.append(PriceRow(category, name, mode, variant, price))  # type: ignore[arg-type]

        return cls(rows)

    def rows(self) -> list[PriceRow]:
        return list(self._rows)

    def item_mode(self, name: str) -> str | None:
        return self._item_modes.get(name)

    def item_price(self, name: str, variant: str = "") -> int | None:
        return self._item_prices.get((name, variant))

    def summon_price(self, name: str) -> int | None:
        return self._summon_prices.get(name)

    def variants(self, name: str) -> list[str]:
        return list(self._variants.get(name, []))
