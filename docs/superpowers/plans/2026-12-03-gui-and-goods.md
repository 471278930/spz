# 图形界面、货物录入、累计数量、逐字模板 Implementation Plan

> Executed inline by the session that wrote it (user: no subagents). Spec: [specs/2026-12-03-gui-and-goods-design.md](../specs/2026-12-03-gui-and-goods-design.md).

**Goal:** 带界面的 exe：录入货物（识别方式、悬停、单价、累计数量）、逐字模板识别、累计数量规则。

**Architecture:** `goods.py`（`Good`、`GoodsStore`：goods.json 读写、导出 price.csv、累计规则）；`decision.decide(..., goods=None)` 加 `QUOTA_FULL`；`runner` 成交后 `goods.record`；`glyphtext.py`（逐字模板）；`gui/`（customtkinter）；`tools/build_exe.py`（PyInstaller）。

## Global Constraints
- 已收 ≥ 目标（目标 0 = 不限）→ 拒绝整笔（`QUOTA_FULL`）；未满但会超出 → 整笔收下；只有 `completed` 才计数；观察/填价不计；goods.json 原子写。
- 失败关闭；用户可见文字中文；TDD；不提交。

## Tasks
1. 货物数据层：`goods.py` + `decide` + `runner` 接入 + CLI `--goods`/默认读取 goods.json。
2. 逐字模板：`glyphtext.py`（切字、字模库 `textglyphs`、采集、读取）并接入 `reader`。
3. 界面：`gui/app.py` 货物页/运行页/日志页/采集对话框；入口 `python -m mhxy_trade.gui`。
4. 打包：`tools/build_exe.py`；构建并启动冒烟验证。
