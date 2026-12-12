"""The operator's catalogue of goods to buy (``goods.json``) and the cumulative buying quota.

One row per ``(category, name, variant)``: the price, how the row is recognised, and how many to buy
in total.  ``target`` 0 means no limit.  The quota rule (the operator's decision): a row whose
``collected`` has reached its ``target`` is no longer bought -- any trade showing it is refused whole;
below the target a trade is accepted even if it overshoots (the other side's items cannot be
changed), so the last trade may exceed the target and then the row is full.  Only a completed trade is
counted.  The catalogue also exports the strict ``price.csv`` the command line uses.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .model import TradeReading
from .pricebook import PriceBook, PriceRow

VERSION = 1
WAN = 10_000
_WAN_TEXT_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
MATCHES = ("", "ocr", "glyph", "signature")     # how a 悬停 variant's tooltip text is recognised
DEFAULT_GROUP = "未分类"
DEFAULT_SHOUT_PREFIX = "#Y天台收"


class GoodsError(ValueError):
    """A row the catalogue refuses (Chinese message)."""


@dataclass
class Good:
    category: str            # 物品 / 召唤兽
    name: str
    mode: str                # 图标 / 悬停 / 名称
    variant: str             # 悬停 only
    price: int
    target: int = 0          # 0 = unlimited
    collected: int = 0
    match: str = ""          # 悬停 only: ocr / glyph / signature (blank = ocr)
    group: str = ""          # 货物分类 (blank displays under DEFAULT_GROUP)
    alias: str = ""          # 货物别名 (used in shout text)
    use_group_text: bool = False  # 是否按分类名输出文本
    enabled: bool = True     # 是否勾选收购

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.category, self.name, self.variant)

    @property
    def display_group(self) -> str:
        return self.group.strip() or DEFAULT_GROUP

    @property
    def display_alias(self) -> str:
        return self.alias.strip() or self.variant.strip() or self.name

    def check(self) -> None:
        if self.category not in ("物品", "召唤兽"):
            raise GoodsError(f"类别必须是物品或召唤兽（收到 {self.category!r}）")
        if not self.name.strip():
            raise GoodsError("名称不能为空")
        if self.category == "召唤兽":
            if self.mode != "名称" or self.variant:
                raise GoodsError("召唤兽只按名称识别，不能有变体")
        else:
            if self.mode not in ("图标", "悬停"):
                raise GoodsError("物品的识别方式必须是图标或悬停")
            if self.mode == "图标" and self.variant:
                raise GoodsError("按图标识别的物品不能有变体")
            if self.mode == "悬停" and not self.variant.strip():
                raise GoodsError("悬停物品必须填写变体（提示框里的文字）")
        if type(self.price) is not int or self.price <= 0:
            raise GoodsError("单价必须是正整数")
        if (type(self.target) is not int or self.target < 0
                or type(self.collected) is not int or self.collected < 0):
            raise GoodsError("收购数量必须是不小于 0 的整数")
        if self.match not in MATCHES or (self.match and self.mode != "悬停"):
            raise GoodsError(f"识别方式 {self.match!r} 不可用")
        if not isinstance(self.group, str) or not isinstance(self.alias, str):
            raise GoodsError("货物分类和货物别名必须是文本")
        if type(self.use_group_text) is not bool or type(self.enabled) is not bool:
            raise GoodsError("开关字段必须是布尔值")
        if self.use_group_text and not self.group.strip():
            raise GoodsError("勾选“按分类名输出文本”时必须填写货物分类")

    @property
    def full(self) -> bool:
        return self.target > 0 and self.collected >= self.target


def silver_to_wan_str(price: int) -> str:
    """Format an integer silver price in 万 (10,000) without trailing zeros (e.g. 30000 -> '3', 35000 -> '3.5', 500 -> '0.05')."""
    whole, rem = divmod(price, WAN)
    if rem == 0:
        return str(whole)
    return f"{whole}.{f'{rem:04d}'.rstrip('0')}"


def silver_to_wan_number(price: int) -> int | float:
    """Convert an integer silver price into an exact int/float value in 万 for Excel export."""
    if price % WAN == 0:
        return price // WAN
    return float(Decimal(price) / Decimal(WAN))


def parse_wan_to_silver(value: object, label: str = "单价") -> int:
    """Parse a price expressed in 万 (10,000 silver) into an exact positive integer silver amount."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise GoodsError(f"{label}不能为空")
    if isinstance(value, bool):
        raise GoodsError(f"{label}必须是数字（不能是布尔值）")
    from_float = False
    if isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise GoodsError(f"{label}必须是有效数字（收到 {value!r}）")
        dec = Decimal(str(value))
        from_float = True
    elif isinstance(value, Decimal):
        if not value.is_finite():
            raise GoodsError(f"{label}必须是有效数字（收到 {value!r}）")
        dec = value
    else:
        raw = str(value).strip()
        if raw.endswith(("万", "w", "W")):
            raw = raw[:-1].strip()
        if not _WAN_TEXT_RE.match(raw):
            raise GoodsError(f"{label}必须是数字（单位：万，收到 {value!r}）")
        try:
            dec = Decimal(raw)
        except InvalidOperation as exc:
            raise GoodsError(f"{label}必须是数字（单位：万，收到 {value!r}）") from exc

    scaled = dec * WAN
    nearest = scaled.to_integral_value()
    diff = abs(scaled - nearest)
    if diff != 0 and not (from_float and diff <= Decimal("1e-9")):
        raise GoodsError(f"{label}换算成银两后必须是整数（最多 4 位小数，收到 {value!r}）")
    silver = int(nearest)
    if silver <= 0:
        raise GoodsError(f"{label}必须大于 0")
    return silver


def format_price_w(price: int) -> str:
    """Format a silver price concisely for shout text (e.g. 30000 -> '3W', 35000 -> '3.5W', 500 -> '500')."""
    if price >= 10000:
        whole, rem = divmod(price, 10000)
        return f"{whole}W" if rem == 0 else f"{whole}.{f'{rem:04d}'.rstrip('0')}W"
    return str(price)


def build_shout_text(goods: Sequence[Good], prefix: str = DEFAULT_SHOUT_PREFIX) -> str:
    """Build shout text from enabled goods, grouping entries marked ``use_group_text`` once per category."""
    active = [g for g in goods if g.enabled]
    if not active:
        return ""
    entries: list[list[object]] = []
    group_entries: dict[str, list[int]] = {}
    for g in active:
        if g.use_group_text:
            label = g.display_group
            prices = group_entries.get(label)
            if prices is not None:
                prices.append(g.price)
            else:
                prices = [g.price]
                group_entries[label] = prices
                entries.append([label, prices])
        else:
            entries.append([g.display_alias, [g.price]])
    parts: list[str] = []
    for label, prices in entries:
        lo, hi = min(prices), max(prices)  # type: ignore[arg-type]
        price_text = format_price_w(lo) if lo == hi else f"{format_price_w(lo)}-{format_price_w(hi)}"
        parts.append(f"{label}====={price_text}")
    return f"{prefix}{' '.join(parts)}"


def _normalize_good(good: Good) -> Good:
    match = "ocr" if good.mode == "悬停" and not good.match else good.match
    return replace(good, match=match, group=good.group.strip(), alias=good.alias.strip())


class GoodsStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._goods: dict[tuple[str, str, str], Good] = {}
        self._reserved: dict[tuple[str, str, str], int] = {}
        self._lock = threading.RLock()
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for row in data.get("goods", []):
                good = _normalize_good(Good(**row))
                good.check()
                self._goods[good.key] = replace(good)      # a copy: the caller keeps no handle on our rows

    # ---- creation ---------------------------------------------------------------------------------------------
    @classmethod
    def from_price_csv(cls, path: Path | str, csv_path: Path | str) -> "GoodsStore":
        store = cls(path)
        for row in PriceBook.load(Path(csv_path)).rows():
            store.upsert(Good(row.category, row.name, row.mode, row.variant, row.price,
                              match="ocr" if row.mode == "悬停" else ""))
        return store

    # ---- edit -------------------------------------------------------------------------------------------------
    def goods(self) -> list[Good]:
        with self._lock:
            return list(self._goods.values())

    def sorted_goods(self) -> list[Good]:
        with self._lock:
            return sorted(self._goods.values(),
                          key=lambda g: (g.group == "", g.display_group, g.category, g.name, g.variant))

    def groups(self) -> list[str]:
        with self._lock:
            return sorted({g.group for g in self._goods.values() if g.group})

    def get(self, category: str, name: str, variant: str = "") -> Good | None:
        with self._lock:
            return self._goods.get((category, name, variant))

    def upsert(self, good: Good) -> None:
        good = _normalize_good(good)
        good.check()
        with self._lock:
            for other in self._goods.values():
                if (other.category, other.name) == (good.category, good.name) and other.mode != good.mode:
                    raise GoodsError(f"“{good.name}”已经按{other.mode}录入，不能同时按{good.mode}")
            old = self._goods.get(good.key)
            if old is not None and good.collected == 0:
                good = replace(good, collected=old.collected)
            self._goods[good.key] = replace(good)      # a copy: the caller keeps no handle on our rows

    def remove(self, category: str, name: str, variant: str = "") -> None:
        with self._lock:
            self._goods.pop((category, name, variant), None)

    def replace_item(self, old_key: tuple[str, str, str], good: Good) -> None:
        """Atomically validate and replace ``old_key`` with ``good``; on any error ``old_key`` stays intact."""
        good = _normalize_good(good)
        good.check()
        with self._lock:
            if good.key != old_key and good.key in self._goods:
                raise GoodsError(f"存在重复货物：{good.category} / {good.name} / {good.variant}")
            for key, other in self._goods.items():
                if key == old_key:
                    continue
                if (other.category, other.name) == (good.category, good.name) and other.mode != good.mode:
                    raise GoodsError(f"“{good.name}”已经按{other.mode}录入，不能同时按{good.mode}")
            old = self._goods.get(old_key)
            if old is not None and good.collected == 0 and good.key == old_key:
                good = replace(good, collected=old.collected)
            if old_key != good.key:
                self._goods.pop(old_key, None)
            self._goods[good.key] = replace(good)

    def reset_collected(self, category: str, name: str, variant: str = "") -> bool:
        """Thread-safely reset ``collected`` to 0 for one good."""
        with self._lock:
            good = self._goods.get((category, name, variant))
            if good is None:
                return False
            good.collected = 0
            return True

    def is_enabled(self, category: str, name: str, variant: str = "") -> bool:
        with self._lock:
            good = self._goods.get((category, name, variant))
            return good is not None and good.enabled

    def set_enabled(self, category: str, name: str, variant: str, enabled: bool) -> None:
        with self._lock:
            good = self._goods.get((category, name, variant))
            if good is not None:
                good.enabled = bool(enabled)

    def set_group_enabled(self, group: str, enabled: bool) -> None:
        with self._lock:
            flag = bool(enabled)
            for good in self._goods.values():
                if good.display_group == group:
                    good.enabled = flag

    def set_all_enabled(self, enabled: bool) -> None:
        with self._lock:
            flag = bool(enabled)
            for good in self._goods.values():
                good.enabled = flag

    def active_goods(self) -> list[Good]:
        with self._lock:
            return [g for g in self._goods.values() if g.enabled]

    def replace_all(self, goods: Sequence[Good]) -> None:
        """Validate every row first and replace the catalogue atomically."""
        normalized: dict[tuple[str, str, str], Good] = {}
        item_modes: dict[tuple[str, str], str] = {}
        for raw in goods:
            good = _normalize_good(raw)
            good.check()
            if good.key in normalized:
                raise GoodsError(f"存在重复货物：{good.category} / {good.name} / {good.variant}")
            name_key = (good.category, good.name)
            prev_mode = item_modes.get(name_key)
            if prev_mode is not None and prev_mode != good.mode:
                raise GoodsError(f"“{good.name}”同时存在{prev_mode}和{good.mode}两种识别方式")
            item_modes[name_key] = good.mode
            normalized[good.key] = replace(good)
        with self._lock:
            self._goods = normalized

    def match_of(self, name: str) -> str:
        """How the hover tooltip of item ``name`` is recognised ("ocr" unless the operator chose otherwise).

        Prefers enabled rows so an older disabled variant with a different method cannot override active ones.
        """
        with self._lock:
            fallback: str | None = None
            for g in self._goods.values():
                if g.category == "物品" and g.name == name:
                    if g.enabled:
                        return g.match or "ocr"
                    if fallback is None:
                        fallback = g.match or "ocr"
            return fallback or "ocr"

    # ---- quota ------------------------------------------------------------------------------------------------
    def is_full(self, category: str, name: str, variant: str = "") -> bool:
        with self._lock:
            good = self._goods.get((category, name, variant))
            if good is None or good.target <= 0:
                return False
            return (good.collected + self._reserved.get(good.key, 0)) >= good.target

    def reserve(self, reading: TradeReading) -> dict[tuple[str, str, str], int] | None:
        """Atomically reserve quota for an in-flight trade so concurrent windows cannot overshoot together.

        Returns the reserved counts dict on success (caller MUST pass it to :meth:`release` in a
        ``finally`` block), or None if any line in ``reading`` is already at or above its target.
        """
        with self._lock:
            counts: dict[tuple[str, str, str], int] = {}
            for slot in reading.items:
                if slot.state == "known" and slot.name and type(slot.qty) is int and slot.qty > 0:
                    key = ("物品", slot.name, slot.variant or "")
                    counts[key] = counts.get(key, 0) + slot.qty
            for slot in reading.summons:
                if slot.state == "known" and slot.name:
                    key = ("召唤兽", slot.name, "")
                    counts[key] = counts.get(key, 0) + 1
            for key in counts:
                good = self._goods.get(key)
                if good is not None and good.target > 0:
                    if (good.collected + self._reserved.get(key, 0)) >= good.target:
                        return None
            for key, qty in counts.items():
                self._reserved[key] = self._reserved.get(key, 0) + qty
            return counts

    def release(self, reservation: dict[tuple[str, str, str], int] | None) -> None:
        """Release a previously acquired in-flight quota reservation."""
        if not reservation:
            return
        with self._lock:
            for key, qty in reservation.items():
                left = self._reserved.get(key, 0) - qty
                if left > 0:
                    self._reserved[key] = left
                else:
                    self._reserved.pop(key, None)

    def record(self, reading: TradeReading) -> None:
        """Count one completed trade: the quantity of each item line, one per summon; then save."""
        with self._lock:
            for slot in reading.items:
                if slot.state == "known" and slot.name and type(slot.qty) is int:
                    good = self.get("物品", slot.name, slot.variant or "")
                    if good is not None:
                        good.collected += slot.qty
            for slot in reading.summons:
                if slot.state == "known" and slot.name:
                    good = self.get("召唤兽", slot.name, "")
                    if good is not None:
                        good.collected += 1
            self.save()

    # ---- files ------------------------------------------------------------------------------------------------
    def price_rows(self) -> list[PriceRow]:
        with self._lock:
            return [PriceRow(g.category, g.name, g.mode, g.variant, g.price) for g in self._goods.values()]

    def price_book(self) -> PriceBook:
        return PriceBook(self.price_rows())

    def active_price_rows(self) -> list[PriceRow]:
        with self._lock:
            return [PriceRow(g.category, g.name, g.mode, g.variant, g.price)
                    for g in self._goods.values() if g.enabled]

    def active_price_book(self) -> PriceBook:
        return PriceBook(self.active_price_rows())

    def export_price_csv(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["类别", "名称", "识别方式", "变体", "单价"])
            for row in self.price_rows():
                w.writerow([row.category, row.name, row.mode, row.variant, row.price])
        return path

    def export_excel(self, path: Path | str) -> Path:
        from .goods_excel import export_goods_excel
        return export_goods_excel(self.sorted_goods(), path)

    def import_excel(self, path: Path | str) -> int:
        from .goods_excel import import_goods_excel
        with self._lock:
            parsed = import_goods_excel(path, existing=dict(self._goods))
            self.replace_all(parsed)
        return len(parsed)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = {"version": VERSION, "goods": [g.__dict__ for g in self._goods.values()]}
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
