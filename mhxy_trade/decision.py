"""Fail-closed acceptance decision for one trade.

Every rule is evaluated; the decision rejects when any rule fires, and only an
empty reason list accepts the trade.  A rejected trade never carries a total,
so no amount can be typed from a partial computation.
"""
from __future__ import annotations

from enum import Enum

from .config import Config
from .model import Decision, TradeReading
from .pricebook import PriceBook


class Reason(str, Enum):
    UNKNOWN_ITEM = "UNKNOWN_ITEM"
    UNKNOWN_SUMMON = "UNKNOWN_SUMMON"
    NOT_IN_TABLE = "NOT_IN_TABLE"
    VARIANT_NOT_LISTED = "VARIANT_NOT_LISTED"
    QTY_UNREADABLE = "QTY_UNREADABLE"
    OTHER_SILVER_UNREADABLE = "OTHER_SILVER_UNREADABLE"
    OTHER_PAYS = "OTHER_PAYS"
    EMPTY_TRADE = "EMPTY_TRADE"
    ZERO_TOTAL = "ZERO_TOTAL"
    OVER_CAP = "OVER_CAP"
    DIGITS_OVERFLOW = "DIGITS_OVERFLOW"
    QUOTA_FULL = "QUOTA_FULL"
    DISABLED = "DISABLED"

    def __str__(self) -> str:
        # Plain "UNKNOWN_ITEM" for logs/JSON, not "Reason.UNKNOWN_ITEM".
        return self.value


def decide(reading: TradeReading, book: PriceBook, cfg: Config, goods=None) -> Decision:
    """``goods`` (a ``GoodsStore``) adds the cumulative quota: a line already at its target refuses the trade."""
    reasons: list[Reason] = []
    total = 0

    for slot in reading.items:
        if slot.state == "empty":
            continue
        price = _item_price(book, slot, reasons)
        if goods is not None and price is not None:
            if not goods.is_enabled("物品", slot.name, slot.variant or ""):
                reasons.append(Reason.DISABLED)
            elif goods.is_full("物品", slot.name, slot.variant or ""):
                reasons.append(Reason.QUOTA_FULL)
        qty_ok = type(slot.qty) is int and slot.qty > 0
        if not qty_ok:
            reasons.append(Reason.QTY_UNREADABLE)
        elif price is not None:
            total += price * slot.qty

    for slot in reading.summons:
        if slot.state == "empty":
            continue
        if slot.state != "known" or not slot.name:
            reasons.append(Reason.UNKNOWN_SUMMON)
            continue
        price = book.summon_price(slot.name)
        if price is None:
            reasons.append(Reason.NOT_IN_TABLE)
        else:
            total += price
            if goods is not None:
                if not goods.is_enabled("召唤兽", slot.name):
                    reasons.append(Reason.DISABLED)
                elif goods.is_full("召唤兽", slot.name):
                    reasons.append(Reason.QUOTA_FULL)

    if reading.other_silver is None:
        reasons.append(Reason.OTHER_SILVER_UNREADABLE)
    elif reading.other_silver != 0:
        reasons.append(Reason.OTHER_PAYS)

    if all(slot.state == "empty" for slot in reading.items) and all(
        slot.state == "empty" for slot in reading.summons
    ):
        reasons.append(Reason.EMPTY_TRADE)

    if total <= 0:
        reasons.append(Reason.ZERO_TOTAL)
    if cfg.max_total is not None and total > cfg.max_total:
        reasons.append(Reason.OVER_CAP)
    if cfg.max_silver_digits is not None and len(str(total)) > cfg.max_silver_digits:
        reasons.append(Reason.DIGITS_OVERFLOW)

    accept = not reasons
    return Decision(accept, total if accept else None, tuple(reason.value for reason in reasons))


def _item_price(book: PriceBook, slot, reasons: list[Reason]) -> int | None:
    """Price of one item slot, recording why it cannot be priced (if so)."""
    if slot.state != "known" or not slot.name:
        reasons.append(Reason.UNKNOWN_ITEM)
        return None
    mode = book.item_mode(slot.name)
    if mode is None:
        reasons.append(Reason.NOT_IN_TABLE)
        return None
    if mode == "悬停":
        if slot.variant is None or slot.variant not in book.variants(slot.name):
            reasons.append(Reason.VARIANT_NOT_LISTED)
            return None
        price = book.item_price(slot.name, slot.variant)
        if price is None:  # defensive: listed variant without a price row
            reasons.append(Reason.NOT_IN_TABLE)
        return price
    if mode == "图标":
        if slot.variant is not None:
            # A variant on an icon-only item means the reading is inconsistent;
            # never fall back to the un-varianted price.
            reasons.append(Reason.UNKNOWN_ITEM)
            return None
        price = book.item_price(slot.name)
        if price is None:  # defensive: name known but no priced row
            reasons.append(Reason.NOT_IN_TABLE)
        return price
    # PriceBook only exposes 图标/悬停, but refuse anything unexpected.
    reasons.append(Reason.NOT_IN_TABLE)
    return None
