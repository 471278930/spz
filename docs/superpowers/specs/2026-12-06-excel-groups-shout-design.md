# Excel 导入导出、二级分类勾选与喊话文本：设计

写于 2026-12-06。现状与架构见 [progress.md](../progress.md)。

## 1. 意图与目标

收货货物变多后，仅靠界面逐条录入维护成本高，且不同阶段需要只收一部分分类或货物，并在游戏内喊话招揽卖家。本功能满足四点需求：

1. **Excel 导入 / 导出**：通过 `.xlsx` 表格批量导出、编辑并导回维护收货列表。
2. **新增货物字段**：录入与维护 `货物分类`、`货物别名`、`是否按分类名输出文本`、`是否收购`。
3. **二级分类树与勾选收购**：货物列表按分类折叠/展开以二级菜单展示，支持勾选整个分类或单个货物参与本次收购。
4. **自动生成喊话文本**：根据当前已勾选的货物，自动在主界面左下角文本框生成可编辑、可一键复制的喊话内容。

## 2. 用户已确认的决策

1. **Excel 导入模式**：采用**全量覆盖当前收货列表**（适合“导出 → 在 Excel 增删改 → 导回同步”的工作流）。全表校验通过后再原子替换；任意行校验失败时整表回滚、不改动原有列表。若 Excel 中同名同变体货物的 `已收数量` 留空（或整列省略），导入时保留原有已收数量。
2. **同分类多单价按分类名输出**：当同一分类下勾选了多个“按分类名输出文本”的货物时，分类名只输出一次——单价相同时输出单个价格（如 `兽决=====3W`），单价不同时输出价格区间（如 `兽决=====3W-5W`）。

## 3. 数据模型与兼容性（`mhxy_trade/goods.py`）

- `Good` 新增字段（均带默认值，向后兼容旧版 `goods.json`）：
  - `group: str = ""`（货物分类；空白时界面归入 `DEFAULT_GROUP = "未分类"`）
  - `alias: str = ""`（货物别名；空白时 `display_alias` 依次回退到 `variant`、`name`）
  - `use_group_text: bool = False`（是否按分类名输出文本）
  - `enabled: bool = True`（是否勾选收购）
- 校验规则（`Good.check()`）：`group`、`alias` 须为字符串，`use_group_text`、`enabled` 须为布尔值；当 `use_group_text=True` 时，必须填写非空 `group`（否则抛出 `GoodsError`）。
- `GoodsStore` 新增分类排序 `sorted_goods()`（命名分类按名称排序在前，“未分类”在后）、`groups()`、勾选控制（`is_enabled`、`set_enabled`、`set_group_enabled`、`set_all_enabled`）、`active_goods()`、`active_price_book()`、`replace_all()` 以及 `export_excel()` / `import_excel()`。

## 4. Excel 12 列格式与校验（`mhxy_trade/goods_excel.py`）

使用 `openpyxl` 读写 `.xlsx`（工作表名 `收货列表`，首行冻结并加粗底色）：

- **12 个表头**：`货物分类`、`类别`、`名称`、`货物别名`、`识别方式`、`变体`、`悬停识别方式`、`单价`、`累计收购数量`、`已收数量`、`是否按分类名输出文本`、`是否收购`。
- **必填列**：`类别`、`名称`、`识别方式`、`单价`。其余列可省略（按默认值或保留原 `已收数量` 处理）。
- **校验与细节**：
  - 导出时若 `group == ""` 则写空字符串，不写入 `"未分类"`，避免往返导入后把未分组货物固化为字面分类 `"未分类"`。
  - 导入时以 `data_only=True` 打开并在 `finally` 中调用 `wb.close()` 释放文件锁；先完整解析并校验所有行（拒绝布尔值冒充整数、非正单价、负数数量、不支持的悬停识别方式、重复 `(类别, 名称, 变体)` 键、同一 `(类别, 名称)` 混用图标与悬停），全部通过后调用 `GoodsStore.replace_all` 原子替换。
  - 导出写入临时文件后通过 `os.replace` 原子落盘。

## 5. 交易过滤（`decision.py`、`cli.py`、`gui/controller.py`）

- `GoodsStore.active_price_book()` 仅包含 `enabled=True` 的货物。
- **启动检查与运行**：`Controller.start()`、`Controller._run()` 与命令行 `cli._cmd_run()` 只读取并检查 `active_price_book()` 的模板缺口，未勾选货物即使未采集模板也不阻塞运行；若货物清单非空但全部未勾选，`Controller.start()` 直接拒绝并提示“请先在货物清单中勾选至少一项要收购的货物”。
- **决策拒绝**：`decision.Reason` 新增 `DISABLED = "DISABLED"`（中文：`未勾选收购`），在 `decide(..., goods=...)` 中明确拒绝未勾选的物品和召唤兽。
- **模板采集**：`collect_icon` 与 `collect_summon` 仍使用全量 `price_book()`，允许先为未勾选的货物采集模板。

## 6. 喊话文本规则与界面（`goods.py`、`gui/app.py`）

- **价格格式（`format_price_w`）**：`>= 10000` 转为 `W` 并去掉小数末尾多余的 `0`（如 `30000 -> 3W`、`35000 -> 3.5W`、`12500 -> 1.25W`）；`< 10000` 保留原数字（如 `500 -> 500`）。
- **文本拼装（`build_shout_text`）**：仅包含 `enabled=True` 的货物，无勾选时返回空串。默认前缀为 `DEFAULT_SHOUT_PREFIX = "#Y天台收"`（保存在 `settings.json` 的 `shout_prefix`），格式示例：`#Y天台收货物1别名=====3W 货物别名2=====4W`。按首见顺序保留条目；同一分类下勾选了 `use_group_text=True` 的货物只输出一次分类名，价格相同输出单价、不同输出 `最低-最高` 区间。
- **界面布局（`gui/app.py`）**：
  - 左侧边栏左下角：新增“喊话文本”卡片（前缀输入框、可自由编辑的多行文本框与“复制”按钮），货物勾选、编辑、导入或前缀变化时即时刷新。
  - 货物页：顶部新增“导入 Excel”和“导出 Excel”按钮；表格改为 `show="tree headings"` 的二级分类树（`☑` 全选、`⊟` 部分勾选、`☐` 未选），点击首列或按空格键可切换分类或单品勾选，底部新增“全选 / 全不选”。
  - 新增/编辑弹窗（`GoodDialog`）：采用 `CTkScrollableFrame` 承载表单，新增“货物分类”可编辑下拉框、“货物别名”输入框与“按分类名输出喊话文本”复选框。

## 7. 验证与依赖

- 新增依赖 `openpyxl`（已加入 `pyproject.toml`、`tools/build_exe.py` 的 `--hidden-import` 及 `mhxy_trade/gui/launcher.py` 的 `--selftest`）。
- 单元测试：已覆盖 `tests/test_goods.py`、`tests/test_controller.py`、`tests/test_gui_smoke.py`（全量 `python -m pytest -q` 共 863 项通过）。
- 真机与新版打包 exe 验收：待进行（需重新打包 `dist/收货助手/收货助手.exe` 后实测 Excel 往返、分类勾选拒收与喊话复制）。
