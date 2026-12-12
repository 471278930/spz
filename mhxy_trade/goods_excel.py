"""Excel (.xlsx) import and export for the goods catalogue."""
from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .goods import Good, GoodsError, parse_wan_to_silver, silver_to_wan_number

EXCEL_HEADERS = [
    "货物分类",
    "类别",
    "名称",
    "货物别名",
    "识别方式",
    "变体",
    "悬停识别方式",
    "单价(万)",
    "累计收购数量",
    "已收数量",
    "是否按分类名输出文本",
    "是否收购",
]
PRICE_HEADERS = ("单价(万)", "单价")
REQUIRED_HEADERS = {"类别", "名称", "识别方式"}

_MATCH_LABELS = {"ocr": "OCR", "glyph": "逐字像素", "signature": "signature"}
_MATCH_VALUES = {
    "": "",
    "ocr": "ocr",
    "ocr文字识别": "ocr",
    "glyph": "glyph",
    "逐字像素": "glyph",
    "像素模板（逐字）": "glyph",
    "signature": "signature",
}
_TRUE_TEXTS = {"是", "true", "yes", "y", "1", "勾选"}
_FALSE_TEXTS = {"否", "false", "no", "n", "0", "不勾选"}


def _text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _parse_int(value: object, label: str, *, positive: bool, default: int | None = None) -> int:
    if value is None or (isinstance(value, str) and not value.strip()):
        if default is not None:
            return default
        raise GoodsError(f"{label}不能为空")
    if isinstance(value, bool):
        raise GoodsError(f"{label}必须是整数（不能是布尔值）")
    if isinstance(value, int):
        num = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise GoodsError(f"{label}必须是整数（收到 {value!r}）")
        num = int(value)
    else:
        s = str(value).strip()
        if not s.isdigit():
            raise GoodsError(f"{label}必须是整数（收到 {value!r}）")
        num = int(s)
    if positive and num <= 0:
        raise GoodsError(f"{label}必须是正整数")
    if not positive and num < 0:
        raise GoodsError(f"{label}不能小于 0")
    return num


def _parse_bool(value: object, label: str, *, default: bool) -> bool:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value == 1:
            return True
        if value == 0:
            return False
        raise GoodsError(f"{label}必须是“是”或“否”（收到 {value!r}）")
    s = str(value).strip().lower()
    if s in _TRUE_TEXTS:
        return True
    if s in _FALSE_TEXTS:
        return False
    raise GoodsError(f"{label}必须是“是”或“否”（收到 {value!r}）")


def _parse_match(value: object, mode: str) -> str:
    raw = _text(value)
    if mode != "悬停":
        if raw:
            raise GoodsError("只有“悬停”识别方式才能填写“悬停识别方式”")
        return ""
    key = raw.replace(" ", "").lower()
    if key == "":
        return "ocr"
    mapped = _MATCH_VALUES.get(key)
    if mapped is None:
        raise GoodsError(f"不支持的悬停识别方式：{raw!r}（可填 OCR 或 逐字像素）")
    return mapped


def _display_width(text: object) -> int:
    s = "" if text is None else str(text)
    return sum(2 if ord(ch) > 127 else 1 for ch in s)


def export_goods_excel(goods: Sequence[Good], path: Path | str) -> Path:
    """Export ``goods`` to an ``.xlsx`` workbook atomically."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "收货列表"
    ws.freeze_panes = "A2"

    header_font = Font(bold=True, color="1F2937")
    header_fill = PatternFill(fill_type="solid", fgColor="E5E7EB")
    ws.append(EXCEL_HEADERS)
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill

    for g in goods:
        match_label = _MATCH_LABELS.get(g.match or "ocr", g.match) if g.mode == "悬停" else ""
        ws.append([
            g.group,
            g.category,
            g.name,
            g.alias,
            g.mode,
            g.variant,
            match_label,
            silver_to_wan_number(g.price),
            g.target,
            g.collected,
            "是" if g.use_group_text else "否",
            "是" if g.enabled else "否",
        ])

    for col_idx in range(1, len(EXCEL_HEADERS) + 1):
        max_len = max(_display_width(ws.cell(row=r, column=col_idx).value) for r in range(1, ws.max_row + 1))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 10), 40)

    tmp = target.with_name(f".{target.stem}.tmp{target.suffix or '.xlsx'}")
    try:
        wb.save(tmp)
    finally:
        wb.close()
    os.replace(tmp, target)
    return target


def import_goods_excel(path: Path | str, *, existing: dict[tuple[str, str, str], Good] | None = None) -> list[Good]:
    """Read and validate a goods workbook. Raises ``GoodsError`` on invalid headers or rows."""
    source = Path(path)
    wb = load_workbook(source, data_only=True)
    try:
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        try:
            raw_header = next(rows_iter)
        except StopIteration as exc:
            raise GoodsError("Excel 文件为空，缺少表头") from exc

        col_index: dict[str, int] = {}
        for idx, cell in enumerate(raw_header):
            name = _text(cell)
            if name and name not in col_index:
                col_index[name] = idx

        missing = sorted(REQUIRED_HEADERS - set(col_index))
        price_header = next((h for h in PRICE_HEADERS if h in col_index), None)
        if price_header is None:
            missing.append("单价(万)")
        if missing:
            raise GoodsError("Excel 表头缺少必填列：" + "、".join(missing))

        def cell(row: tuple[object, ...], header: str) -> object:
            idx = col_index.get(header)
            return row[idx] if idx is not None and idx < len(row) else None

        parsed: list[Good] = []
        seen: set[tuple[str, str, str]] = set()
        item_modes: dict[tuple[str, str], str] = {}
        for row_no, row in enumerate(rows_iter, start=2):
            if all(v is None or (isinstance(v, str) and not v.strip()) for v in row):
                continue
            try:
                group = _text(cell(row, "货物分类"))
                category = _text(cell(row, "类别"))
                name = _text(cell(row, "名称"))
                alias = _text(cell(row, "货物别名"))
                mode = _text(cell(row, "识别方式"))
                variant = _text(cell(row, "变体"))
                match = _parse_match(cell(row, "悬停识别方式"), mode)
                price = parse_wan_to_silver(cell(row, price_header), "单价(万)")
                target = _parse_int(cell(row, "累计收购数量"), "累计收购数量", positive=False, default=0)

                raw_collected = cell(row, "已收数量")
                key = (category, name, variant)
                if raw_collected is None or (isinstance(raw_collected, str) and not raw_collected.strip()):
                    collected = existing[key].collected if existing and key in existing else 0
                else:
                    collected = _parse_int(raw_collected, "已收数量", positive=False)

                use_group_text = _parse_bool(cell(row, "是否按分类名输出文本"), "是否按分类名输出文本", default=False)
                enabled = _parse_bool(cell(row, "是否收购"), "是否收购", default=True)

                good = Good(
                    category=category,
                    name=name,
                    mode=mode,
                    variant=variant,
                    price=price,
                    target=target,
                    collected=collected,
                    match=match,
                    group=group,
                    alias=alias,
                    use_group_text=use_group_text,
                    enabled=enabled,
                )
                good.check()
                if key in seen:
                    raise GoodsError(f"存在重复货物：{category} / {name} / {variant}")
                name_key = (category, name)
                prev_mode = item_modes.get(name_key)
                if prev_mode is not None and prev_mode != mode:
                    raise GoodsError(f"“{name}”同时存在{prev_mode}和{mode}两种识别方式")
                seen.add(key)
                item_modes[name_key] = mode
                parsed.append(good)
            except GoodsError as exc:
                raise GoodsError(f"第 {row_no} 行：{exc}") from exc
        return parsed
    finally:
        wb.close()
