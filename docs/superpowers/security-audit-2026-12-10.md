# 安全审查与缺陷修复记录（2026-12-10）

日期：2026-12-10  
范围：`mhxy_trade/` 全量代码审查（交易状态机、识别与决策、多窗口与后台输入、自动存仓、GUI 与持久化）及按优先级由高到低完成的 6 阶段修复与 24 项回归测试。

---

## 一、修复汇总（按优先级从高到低）

### 1. 严重：交易提交前防调包复核 + 己方格子全空校验
- **风险**：
  1. 陌生人发起面对面交易时窗口直接弹出。原逻辑仅在 `_wait_confirm()` 与 `reader.read()` 读取对方内容，之后填银两、勾己方确认、点“交易”全程不再复核对方内容，且守卫为容忍重绘黑屏允许最多 4 次采样（~0.9–1.2 秒），存在撤单后迅速重发低价/空交易导致按旧高价付款的调包风险。
  2. `_own_side_problem()` 只检查己方银两框与己方确认框，未检查己方 3 个物品格与 3 行召唤兽格是否为空，误放物品/宝宝会被全自动交易送出。
- **修复**：
  - `mhxy_trade/model.py`：`TradeReading` 新增 `own_summons_non_empty` 与 `offer_snapshot`（默认兼容既有构造与比较）。
  - `mhxy_trade/ui_state.py`：新增 `own_items_empty()`、`own_summons_empty()`、`other_offer_snapshot()`、`other_offer_matches()`（时间服逐像素，畅玩服沿用 `<=1% / <=4 RGB` 微漂容差）。
  - `mhxy_trade/reader.py`：读取物品视图时采集 `offer_snapshot`；读取召唤兽视图时顺带校验 `own_summons_empty()`。
  - `mhxy_trade/runner.py`：在 `_own_side_problem()`、`_confirm_own()` 的 `precheck`、`_press_trade_button()` 点交易前三个干净停车帧检查点复核己方全空与对方内容未变，任一不符立即中止（`OWN_ITEMS_NOT_EMPTY` / `OWN_SUMMONS_NOT_EMPTY` / `OFFER_CHANGED`）。
  - `mhxy_trade/cli.py`：`_REASON_ZH` 补齐对应中文原因翻译。

### 2. 严重：运行中价格表实时生效 + 原子编辑 + 线程安全清零 + `match_of` 修复
- **风险**：
  1. `Controller._run()` 与 `_run_window()` 启动时只传一份静态 `active_price_book()` 快照，运行期间 GUI 仍允许编辑价格，调低价格后界面和喊话显示新价但后台仍按旧高价实付。
  2. `GoodDialog._save()` 改名/改变体时先 `remove(old_key)` 再 `upsert(new_good)`，校验失败会直接删丢原货物；`_reset()` 在 `GoodsStore._lock` 外直接改 `g.collected = 0`。
  3. `GoodsStore.match_of(name)` 按字典顺序返回第一条同名货物的识别方式，即使该行已取消勾选（`enabled=False`）。
- **修复**：
  - `mhxy_trade/reader.py`、`mhxy_trade/runner.py`：新增 `_current_book()`，挂接 `GoodsStore` 时每笔交易动态读取最新 `active_price_book()`。
  - `mhxy_trade/goods.py`：新增原子 `replace_item(old_key, good)`、锁内 `reset_collected()`；`match_of()` 优先选用已启用行。
  - `mhxy_trade/gui/app.py`：`_reset()` 改用 `reset_collected()`，`GoodDialog._save()` 改用 `replace_item()`。

### 3. 高危：逐字像素模板误判加固 + OCR 句点归一化边界修复
- **风险**：
  1. `glyphtext._MAX_DIST = 8` 过宽，字模库未录全时形近未录字（如 `大/太`、`土/士`、`力/刀` 等 4–8 px 差异）可能误命中高价已录字；`_TEXT_X = 112` 与 `tooltip.TEXT_COLUMN_X = 120` 不一致，且 `origin` 取全提示框易被图标右侧亮像素干扰。
  2. `textread._NON_DECIMAL_DOT` 不会把紧跟数字后的句点/句号（如 `等级90.`、`等级90.种类`）转成逗号。
- **修复**：
  - `mhxy_trade/glyphtext.py`：非标点字最大距离收紧为 `_MAX_DIST = 3`（标点 `_PUNCT_MAX_DIST = 6`，兼容实测如意丹 `：` 5 px 偏移），`_TEXT_X` 统一为 `120`，`origin` 改为仅按最后一行 `band` 计算。
  - `mhxy_trade/textread.py`：`_NON_DECIMAL_DOT` 改为 `r"。|(?<!\d)\.|(?<=\d)\.(?!\d)"`，保留 `1.5` 等小数同时归一化所有非小数句点/句号。

### 4. 高危：成交终态 2 帧防黑屏误判 + 多窗口限额预占 + 共享热键修复 + GUI 防呆
- **风险**：
  1. `_press_trade_button()` 单帧不见窗口即判 `"completed"`，单帧重绘黑屏会提前记账并累加已收数量。
  2. 同区服多窗口并发交易时，多个窗口在成交前同时通过 `is_full()` 造成限额竞态超收。
  3. 急停热键触发后监听线程直接退出且 `_global_stop` 置位；多窗口部分退出后重启新窗口时 `_acquire_hotkey()` 见 `refcount != 0` 不重建事件也不重启热键线程。
  4. 点击“全部开始”前未保存当前选中窗口右侧表单改动；关闭主窗口直接 `destroy()` 可能强杀正在按键/按鼠标的 daemon 线程。
- **修复**：
  - `mhxy_trade/runner.py`：`_press_trade_button()` 立即关闭分支与 `poll()` 均要求连续 2 帧不见窗口才判 `"completed"`，同时维持 `< 2 * settle_s` 的即时成交耗时约束。
  - `mhxy_trade/goods.py`、`mhxy_trade/runner.py`：新增线程安全在途预占 `reserve()` / `release()`，`is_full()` 计入 `collected + reserved`，交易执行包在 `try/finally` 内自动释放。
  - `mhxy_trade/gui/controller.py`：`_acquire_hotkey()` 检测 `_global_stop.is_set()` 或热键线程已退出时重建停止事件与热键实例；新增 `wait_stopped(timeout=1.5)`。
  - `mhxy_trade/gui/app.py`：`_start_all_windows()` 启动前先保存当前选中窗口配置；`_close()` 先等待工作线程收尾再销毁窗口。

### 5. 中危：自动存仓流程缺陷修复
- **风险**：
  1. `StorageRunner._park()` 复用跟随交易窗口拖动偏移的 `layout.park_point()`，交易窗拖到左上（如 `(-211, -159)`）时存仓停车点落在 `(689, 381)` 正压在背包格上导致报错停机。
  2. 回程等待仅判“无背包且无 NPC”，黑屏过图帧会提前跳出并把 `F9` 打进黑屏；到仓库后若人群盖住管理员永远等不到 `find_npc()` 才按 `F9`。
  3. 翻页只往后查 `page > current`，默认停在满页第 2 页时找不到有空位的第 1 页；仓库内未调用已实现的 `flag_present(..., in_warehouse=True)` 校验前两格旗子；全不可存物品占满 ≥17 格时会每次成交无限白跑仓库；手动存仓硬编码 `threshold=17` 且 `store_window_now` 未捕获 `ConfigError`。
- **修复**：
  - `mhxy_trade/storage_layout.py`、`mhxy_trade/storage.py`：引入独立 `STORAGE_PARK_POINT = (900, 540)`；到仓库 >3s 未见 NPC 自动补按 `F9`；回程过滤纯黑加载帧并要求连续 2 帧非黑屏到达；翻页支持向后找满后环绕检查前页；存物前校验仓库右侧前两格为双旗；记录 0 存入防死循环跳过标志。
  - `mhxy_trade/cli.py`、`mhxy_trade/gui/controller.py`：手动存仓沿用 `cfg.storage_threshold`、`format_storage_outcome` 输出实际阈值、`store_window_now` 捕获 `ConfigError`。

### 6. 中低危：Windows 输入与权限校验加固、切分深度与内存日志上限
- **修复**：
  - `mhxy_trade/winapi.py`：`_kernel32` / `_advapi32` 改用 `WinDLL(..., use_last_error=True)`，普通权限进程访问高权限游戏遇到 `ERROR_ACCESS_DENIED` 时准确判定为 `ElevationMismatch`；`_capture_printwindow` 收口 GDI 句柄释放；`LiveGame.type_digits` / `press_backspaces` / `_travel_to` 逐字/逐点校验 `window_ok()` 并在 `finally` 释放按键；`BackgroundGame._press_button` 补齐 `try/finally` 确保抬起消息必发。
  - `mhxy_trade/digits.py`：`_MAX_SPLIT_DEPTH` 从 `3` 提升至 `6`（支持最多 7 位连续紧贴数字切分）。
  - `mhxy_trade/gui/controller.py`：内存日志（`_all_logs` / `worker.logs` / `worker.results`）限制上限 `2000` 条防长期挂机膨胀；启动窗口与存仓前校验窗口标题与当前时间服/畅玩服选择是否明显冲突。

---

## 二、仍保留的架构级注意项（后续演进参考）
- **成交 vs 对方取消的终态区分**：点“交易”后若对方反悔点“取消”或因背包满/银两不足关闭窗口，仍会因窗口消失被记为 `completed`（已收数量可能偏高，待后续结合游戏成交提示/银两变化进一步区分）。
- **磁盘截图轮转**：`logs/YYYYMMDD/*.png` 与 `logs/diag/*.png` 尚未做自动按天/容量清理，24/7 长期挂机或遇恶意刷交易时需关注磁盘空间。
- **提示框多行变体**：OCR 与逐字模板当前默认读取最后 15px 一行，后续拓展需要看多行属性（如精魄灵石部位行）的物品时需按配置扩展行读取。

---

## 三、验证记录（2026-12-10）
- 新增 `tests/test_security_fixes.py`：**24 passed**（覆盖以上全部 6 个阶段的核心场景）
- 关联套件全部通过（0 failed）：
  - `tests/test_runner.py`：**108 passed**
  - `tests/test_reader.py`：**55 passed**
  - `tests/test_changwan_trade.py` + `tests/test_trade_position.py`：**28 passed**
  - `tests/test_goods.py` + `tests/test_controller.py` + `tests/test_multi_window_controller.py`：**53 passed**
  - `tests/test_glyphtext.py` + `tests/test_textread.py`：**23 passed**
  - `tests/test_gui_smoke.py`：**13 passed**
  - `tests/test_storage.py`：**21 passed**
  - `tests/test_changwan_storage.py` + `tests/test_cli.py`：**86 passed**
  - `tests/test_winapi_guards.py` + `tests/test_background_game.py` + `tests/test_digits.py`：**97 passed**（含 `test_multi_window_controller.py` 同批）
- `python -m mhxy_trade.gui --selftest`：**全部通过**
