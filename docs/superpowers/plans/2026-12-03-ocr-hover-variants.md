# 悬停变体改用文字识别 Implementation Plan

> Executed inline by the session that wrote it (user: no subagents). Spec: the conversation of 2026-12-03 — the user maintains only the price table; no per-variant `enroll variant`.

**Goal:** 读取悬停提示框最后一行的文字，和价格表“变体”列比对来定价，不再要求逐个录入变体签名。

**Architecture:** 新模块 `textread.py`：`variant_from_readings`（纯逻辑：把多次识别结果和价格表变体比对，必须一致且唯一，否则未知）和 `RapidTextReader`（rapidocr，惰性加载，多个放大倍数）。`TradeReader` 在像素签名没匹配（`unknown`）且有提示框时，用文字识别兜底；`check-table` 不再要求悬停变体模板。旧的 `enroll variant` 保留作备用。

## Global Constraints
- 失败关闭：读错一个字、读出两个不同变体、倍数间不一致 → 未知，整笔拒绝。
- 变体列写提示框里的文字：`否定信仰`；多段用 `·` 分隔，各段按顺序都要出现，如 `火·魔力` 匹配“五行：火，属性：魔力”。
- 一个变体名若是另一个同时匹配变体名的子串，取更长的。
- 识别用最后一个文字带里最后 15 行像素、放大 3/4/5 倍；至少 2 个倍数一致。
- TDD；不提交（用户没要求）。

## Tasks
1. `textread.py` 纯逻辑 `normalize`、`variant_from_readings(variants, readings) -> str | None`（测试：精确、`·` 分段、漏字拒绝、两个倍数不一致拒绝、子串取长、不同变体冲突拒绝、标点/空格容错）。
2. `RapidTextReader.read(tooltip_crop) -> list[str]`（引擎可注入；测试用假引擎，真引擎用保存的真实截图做一个慢测试并允许跳过）。
3. `TradeReader` 接入：`text_reader` 关键字参数（默认 `None` = 不用）；`unknown` + 有提示框 → `variant_from_readings`；`run` 构造时传 `RapidTextReader()`（测试：不同格子各读各的、识别不出则未知并保存截图、没有 text_reader 行为不变）。
4. `check-table` 不再要求悬停变体模板（更新对应测试）；文档（progress、next-session、价格表写法）。
