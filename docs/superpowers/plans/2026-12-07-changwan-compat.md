# 畅玩服兼容（阶段二）实现计划

**状态（2026-12-08）：全部任务完成，全套 977 passed（含当日补充的界面数字字模入口），`--selftest` 两服素材校验通过；未提交（用户未要求）。**
剩余仅真机验收，清单见 [next-session.md](../next-session.md) 第 3.0a 节。实施中与“真后台 + 多窗口 + 按区服分清单”
并行线整合时保留了 `ServerGoodsManager`，客户端版本作为独立的一条轴加入 `Controller` / 界面。

依据：[next-session.md](../next-session.md) 第 3.0a 节蓝图；全部坐标来自 [progress.md](../progress.md) 第 1c 节
（2026-12-07 阶段一逐像素测量）。用户决定：**保留并整合**工作区里尚未文档化的多窗口 / 按区服货物清单 / 后台探测
改动，不改写 `ServerGoodsManager` 的结构；畅玩服只新增“时间服 / 畅玩服”这一条客户端版本轴。

工作约定：TDD（先写失败测试）、不用子代理、不提交 git、每个任务后跑全套相关测试。

## Global Constraints

- `resolve_server()` 默认返回 `time`；任何测试用 `use_server("changwan")` 后必须复位。
- 时间服的既有函数签名、坐标与素材逐像素不变；新增参数一律可选（`title_pos=None`）。
- 畅玩服素材与时间服分开：交易素材 `mhxy_trade/assets/changwan/*.png`；存仓素材
  `mhxy_trade/assets/changwan/storage/*.png`；4 张共用存仓图（`flag_option_text`、`npc_option_text`、
  `popup_text`、`npc_sprite`）从时间服 `mhxy_trade/assets/storage/` 读取。
- 光标 4 张图（`cursor_sprite*` / `cursor_ibeam*`）两服共用 `mhxy_trade/assets/` 根目录。
- 数据目录：时间服 `data/`，畅玩服 `data_changwan/`，由 `server.data_dir_for()` 决定；两边的模板库与货物清单独立。
- 不提交 `data/`、`config.toml`、`dist/`、`logs/`、截图等运行数据。

## Task 1: 服务器上下文 `mhxy_trade/server.py` 与测试基线

**Files:** 新建 `mhxy_trade/server.py`、`tests/test_server.py`；改 `tests/conftest.py`。

**Interfaces（后续任务消费）：**

```python
Server = Literal["time", "changwan"]
SERVERS: tuple[Server, ...] = ("time", "changwan")
SERVER_LABELS: dict[str, str] = {"time": "时间服", "changwan": "畅玩服"}
get_server() -> Server
set_server(server: Server) -> None          # 非法值 ValueError
use_server(server: Server)                  # contextmanager，with 结束后恢复原值
resolve_server(server: Server | None = None) -> Server   # None -> 当前值
data_dir_for(base_dir: Path | str, server: Server | None = None) -> Path
# time -> base/"data"；changwan -> base/"data_changwan"
```

**Steps:**

1. 写 `tests/test_server.py`：默认 time；set/get；非法值；`use_server` 正常与异常时恢复；`resolve_server(None)`
   跟随当前值、显式值优先；`data_dir_for(Path("x"), "time") == Path("x/data")`、
   `data_dir_for(Path("x"), "changwan") == Path("x/data_changwan")`，`None` 用当前服。
2. 跑 `python -m pytest tests/test_server.py -q`，确认失败（模块不存在）。
3. 实现 `server.py`（模块级 `_current = "time"`，用 `threading.RLock` 保护；`use_server` 用 `try/finally`）。
4. `tests/conftest.py` 增加 autouse fixture：每个用例前后 `set_server("time")`。
5. 跑 `python -m pytest tests/test_server.py -q` → 通过。

**Expected:** 新增测试全过；既有测试不受影响。

## Task 2: 配置 `server`

**Files:** 改 `mhxy_trade/config.py`、`config.example.toml`、`tests/test_config.py`。

**Steps:**

1. 在 `tests/test_config.py` 增加失败测试：默认 `Config(mode="observe").server == "time"`；
   `Config.load` 读取 `server = "changwan"`；非法值（如 `"free"`、非字符串）抛 `ConfigError`；
   未知键检查仍工作（`server` 加入 `_KEYS`）。
2. 跑 `python -m pytest tests/test_config.py -q` 看失败。
3. `Config` 增加 `server: Server = "time"`，`__post_init__` 校验属于 `SERVERS`；`_KEYS` 加 `"server"`；
   `Config.load` 用 `_str_or_default(data, "server", "time")`。
4. `config.example.toml` 增加：

   ```toml
   # 游戏客户端版本：time = 时间服（data/），changwan = 畅玩服（data_changwan/）。
   # 命令行使用畅玩服时，把 data_dir 设为 data_changwan。
   server = "time"
   ```

5. 跑 `python -m pytest tests/test_config.py -q` → 通过。

**Ruling:** 命令行 `data_dir` 仍是权威路径，不自动改；畅玩服需显式写 `data_dir = "data_changwan"`
（GUI 自动用 `data_dir_for`）。原因：`data_dir` 允许用户指向任意目录，自动映射会覆盖用户的显式选择。
代价：只改 `server` 不改 `data_dir` 的命令行用户会读到时间服模板库；`config.example.toml` 已写明。

## Task 3: 交易布局与素材按服务器切换

**Files:** 改 `mhxy_trade/layout.py`、`mhxy_trade/assets.py`；改 `tools/make_assets.py`；
新建 `tests/test_changwan_trade.py`。

**Interfaces:** `layout` 的所有公开函数签名不变、内部按 `resolve_server()` 取几何；`assets.load_assets()`
按当前服务器加载（时间服根目录，畅玩服 `assets/changwan/`，光标图两服都从根目录取）。
`load_assets` 用 `@lru_cache(maxsize=2)`，键为 `(server, ASSET_DIR)`；测试需要时调用
`load_assets.cache_clear()`。

**畅玩服几何（1036×831 客户区，来自 progress 1c）：**

| 函数 | 畅玩服值 |
|---|---|
| `dialog_rect` | `(251, 261, 534, 362)` |
| `title_band_rect` | `(255, 262, 526, 26)` |
| `park_point` | `(900, 540)`（与时间服同） |
| `slot_rect` | `56×56`，x=`(264,324,384)`，y own=336 / other=526 |
| `qty_rect` | `50×22`，x=`(267,327,387)`，y own=397 / other=587 |
| `silver_rect` | own `(369,301,108,22)` / other `(369,495,108,22)` |
| `checkbox_rect` | `20×20`：items own `(455,337)` other `(455,527)`；summons own `(489,302)` other `(489,492)` |
| `summon_row_rect` | `(266, y, 212, 24)`，y own `(336,368,400)` / other `(522,554,586)` |
| `tab_rect` | items `(535,299,94,26)` / summons `(633,299,94,26)` |
| `trade_button_rect` | `(532,584,94,26)` |
| `cancel_button_rect` | `(638,584,94,26)` |
| `view_probe_rect` | items `(450,552,32,28)` / summons `(484,518,32,28)` |
| `tooltip_search_rect(i)` | `_clamped(slot_x - 180, 582, slot_x + 240, 820)`，slot_x 同上 |
| `neutral_rect` | `(530,610,100,11)` |

**素材来源（`tools/make_assets.py --server changwan`）：**

- `title_band` ← 01 at 畅玩服 `title_band_rect`
- `empty_slot` ← 01 at `slot_rect("other", 0)`
- `empty_summon_row` ← 04 at `summon_row_rect("own", 0)`
- `items_layout` ← 01 at `view_probe_rect("items")`
- `summons_layout` ← 04 at `view_probe_rect("summons")`
- `checkbox_checked` ← 03 at `checkbox_rect("other", "items")`
- `checkbox_unchecked` ← 01 at `checkbox_rect("own", "items")`
- `checkbox_unchecked_other` ← 01 at `checkbox_rect("other", "items")`
- `trade_button_enabled` ← 03 at `trade_button_rect()`
- `trade_button_disabled` ← 01 at `trade_button_rect()`
- 光标 4 张：复制根目录现有素材。
- 输出目录 `mhxy_trade/assets/changwan/`。

**Steps:**

1. 写 `tests/test_changwan_trade.py`（先用 `use_server("changwan")`）：
   - 用 `docs/reference/screenshots/changwan/01..05` 验证 `trade_window_present`、`detect_view`、
     `checkbox_state`、`trade_button_state` 的预期状态（01：未勾/灰按钮；02：对勾；03：双边勾/红按钮；
     04：召唤兽视图）。
   - `layout` 的每个 rect 与上面表格逐项相等（含 `tooltip_search_rect` 的边界）。
   - `load_assets()` 的 10 张交易图与从截图按上述来源裁出的像素逐像素相等。
   - 切回 `time` 后 `slot_rect("own",0) == Rect(124,135,52,52)`（既有时间服行为不变）。
2. 跑新测试看失败。
3. 改 `layout.py`：把现有时间服常量收进 `_TIME_*` 字典/元组，新增 `_CHANGWAN_*`，函数体按
   `resolve_server()` 选择。保留 `CLIENT_SIZE`、`SCREENSHOT_CLIENT_ORIGIN` 与 `_check_*`。
4. 改 `assets.py`：`_asset_dir(server)`；`load_assets()` 内部对当前 server 取图；光标名从根目录
   `ASSET_DIR` 取，其余从 `ASSET_DIR / "changwan"`。
5. 改 `tools/make_assets.py`：`--server time|changwan|all`（默认 time）；畅玩服分支按上表裁剪，
   光标图从现有根素材复制；`--all` 先生成时间服再生成畅玩服。运行 `python tools/make_assets.py --server changwan`。
6. 跑新测试 + `tests/test_layout.py tests/test_ui_state.py tests/test_recognize.py tests/test_tooltip.py` → 全过。

**Expected:** 时间服全部测试原样通过；畅玩服实图测试全过。

## Task 4: 存仓布局、素材与识别按服务器切换

**Files:** 改 `mhxy_trade/storage_layout.py`、`storage_assets.py`、`storage_ui.py`、`storage.py`（只改导入）、
`tools/make_storage_assets.py`；新建 `tests/test_changwan_storage.py`。

**Interfaces（`storage_layout`）：**

- 删除调用方在导入期固化的常量依赖；新增按当前服务器的访问函数：
  `slot_size() -> int`、`slot_inner_offset() -> int`、`empty_bg_rgb() -> tuple[int,int,int]`、
  `empty_nonbg_max() -> int`（两服均 200）、`slot_count() -> int`（20）、
  `page_buttons_per_row()`、`page_button_rows()`、`page_button_verified_max()`、
  `overlay_white_run_min()`（= `slot_size()`）。
- 保留 `SLOT_COUNT` 常量（两服都 20）供循环使用。
- `bag_slot_rect(i, title_pos=None)` / `warehouse_slot_rect(i, title_pos=None)` /
  `warehouse_bag_slot_rect(i, title_pos=None)` / `warehouse_close_rect(title_pos=None)` /
  `page_button_rect(page, title_pos=None)`：`None` 用当前服务器的参考标题位置。
- 新增 `page_strip_rect(button_rect) -> Rect`：时间服偏移 `(12,6,4,10)`，畅玩服 `(8,8,4,10)`。
- `slot_inner(rect)` / `flag_interior(rect)` 按当前服务器取值。
- 对话框 / 选项 / 弹框矩形两服一致，保持常量。
- 参考标题位置：`reference_title_pos(kind)`（`"bag"` / `"warehouse"`），测试与素材工具用。

**畅玩服存仓几何（progress 1c）：**

- 5 列 × 4 行；`SLOT_PITCH=55`、`SLOT_SIZE=56`、内缩 6 取 `44×44`；空底色 `(177,185,224)`。
- 背包标题 `(485,254,66,20)`；网格原点 `(500,326)`（相对标题 `(15,72)`）。
- 仓库标题 `(504,182,30,14)`；左仓原点 `(210,284)`（相对 `(-294,102)`）；右背原点 `(549,284)`（相对 `(45,102)`）；
  关闭 X `(827,181,18,17)`（相对 `(323,-1)`）。
- 页签 5 列 × 5 行；按钮 `114×26`；第 1 页左上 `(221,566)`（相对标题 `(-283,384)`）；列距 115、行距 27；
  已核实 1..25。
- 旗子内区 `Rect(6,6,44,44)`。

**素材来源（`tools/make_storage_assets.py --server changwan`）：**

- `bag_title` ← 06 at `(485,254,66,20)`；`warehouse_title` ← 07 at `(504,182,30,14)`
- `flag_icon_0/1` ← 06 单独背包第 0/1 格（56×56）
- `flag_icon_0_warehouse/1_warehouse` ← 07 仓库右侧背包第 0/1 格
- `warehouse_empty_00..19` / `warehouse_bag_empty_*` / `bag_empty_*` ← 08 仓库空页 20 格
  （实测 06/07/08 的空格逐像素相等；四角格非底色 ≤10，占用格 ≥826）
- `page_selected` ← 07 第 1 页按钮 `page_strip_rect`；`page_unselected` ← 07 第 2 页按钮
  （实测 07/08 的选中/未选中条各自逐像素相等）
- 4 张共用图不写畅玩服目录，由 `load_storage_assets` 回落到时间服 `assets/storage/`。
- 输出 `mhxy_trade/assets/changwan/storage/`。

**Steps:**

1. 写 `tests/test_changwan_storage.py`：用 06/07/08 验证
   `bag_window_pos` 命中 06 与 07 的右侧背包（07 中单独背包标题不存在）、`warehouse_window_pos` 命中 07/08、
   `bag_slots` 在 06 为 16 占 4 空、`warehouse_page_slots` 在 08 全空、`flag_present(0/1)` 在 06/07 命中、
   `page_buttons` 在 07 选中页 1、在 08 选中页 2、页 8 之后 `selected is None`、`page_button_verified(25) is True`；
   时间服默认值不变（`slot_inner(Rect(0,0,52,52)) == Rect(6,6,38,38)`、`page_button_rect(1) ==` 时间服旧值）。
2. 跑新测试看失败。
3. 重构 `storage_layout.py`：保留旧常量名作为“当前服务器”的模块级函数/常量兼容（`EMPTY_BG_RGB` 等仍可从
   `storage_ui` 导入的地方改为函数调用；`storage.py` 只删不用的导入）。
4. 改 `storage_assets.py`：按 server 选目录，共用图回落；`@lru_cache(maxsize=2)`。
5. 改 `storage_ui.py`：所有导入期常量改为运行时调用；`_OVERLAY_WHITE_RUN_MIN` 改函数；
   `page_buttons` 用 `page_buttons_per_row()/page_button_rows()` 与 `page_strip_rect`。
6. 改 `tools/make_storage_assets.py`：`--server time|changwan|all`，畅玩服分支按上表；运行
   `python tools/make_storage_assets.py --server changwan`。
7. 跑 `tests/test_storage_layout.py tests/test_storage_ui.py tests/test_storage.py tests/test_changwan_storage.py -q`。

**Expected:** 时间服存仓测试全过；畅玩服实图测试全过。

## Task 5: 数字条纹去底、提示框阈值、执行器与命令行同步

**Files:** 改 `mhxy_trade/digits.py`、`tooltip.py`、`runner.py`、`cli.py`；改 `tests/test_digits.py`、
`tests/test_tooltip.py`；新建 `tests/test_changwan_reading.py`。

**Steps:**

1. 写失败测试：
   - `tests/test_changwan_reading.py`：用 02 对方银两框与 03 己方银两框，先手动从 03 录入 `5`、`0` 模板，
     `read_number` 在 02 对方框读出 `0`（验证奇偶双色条纹去底与跨框掩码一致）。
   - `tests/test_digits.py`：合成“偶行/奇行两种背景色 + 同一字形”与“实心底色”得到相同前景掩码。
   - `tests/test_tooltip.py`：加一条 187 灰色边框可被 `find_tooltip` 找到的合成用例。
2. 跑测试看失败。
3. `digits._foreground`：分别取偶行、奇行众数底色；两者不同且各覆盖该奇偶行 ≥60% 像素时，按奇偶行
   分别判定前景；否则保持原“全局众数”逻辑。`_glyph_mask` 自动受益。
4. `tooltip._FRAME_MIN_CHANNEL = 180`。
5. `runner.py`：删除 `_AIM_CONTROL_NAMES` 字典，改为函数

   ```python
   def _aim_control_name(rect: Rect) -> str:
       if rect == silver_rect("own"): return "己方银两框"
       if rect == cancel_button_rect(): return "取消按钮"
       return "控件"
   ```

   `TradeRunner.__init__`、`TradeReader`、`StorageRunner` 构造时调用 `set_server(cfg.server)`（若尚未是）。
6. `cli.py`：`_load_config` 返回后由各 `_cmd_*` 调 `set_server(cfg.server)`；可集中在 `_load_config` 里做
   （唯一入口），并给 `run`/`store`/`check-table`/`enroll` 全部生效。
7. 跑 `tests/test_digits.py tests/test_tooltip.py tests/test_runner.py tests/test_cli.py tests/test_changwan_reading.py -q`。

**Expected:** 时间服数字 / 提示框测试全过；畅玩服实图读出数字；执行器动态控件名测试通过。

## Task 6: 图形界面服务器切换与打包自检

**Files:** 改 `mhxy_trade/gui/controller.py`、`mhxy_trade/gui/app.py`、`mhxy_trade/gui/launcher.py`；
改/新建 `tests/test_controller.py`、`tests/test_gui_smoke.py`。

**保留现有 `ServerGoodsManager` / 多窗口接口，只新增一条客户端版本轴。**

**Controller：**

- `settings.json` 新增 `"server"`（默认 `"time"`），非法值回落 `"time"`。
- `self.server` 属性返回当前 `Server`；构造时 `set_server(self.server)`。
- `self.data_dir = data_dir_for(self.base, self.server)`；通过现有 `data_dir` 参数覆盖时仍尊重覆盖（若传入则不再按 server 映射）。
- `switch_server(server)`：`busy`（有 worker 或单窗口运行/存仓）时抛 `ControllerError`；否则
  `set_server`、持久化 settings、重建 `TemplateStore` 与 `ServerGoodsManager`（指向新 data_dir），
  重新加载货物，发 `("goods", None)` 事件；清 `load_assets.cache_clear()`。
- `config()` 传 `server=self.server`。
- 采集 / 运行 / 存仓线程启动前再次 `set_server(self.server)`（防止其他服务器上下文残留）。

**App：**

- 侧边栏副标题显示当前服务器中文名（`SERVER_LABELS`）。
- 运行页卡片最上方新增“游戏服务器：时间服 / 畅玩服”分段按钮（`running` / `working` / `storing` 时禁用）。
  切换成功后 `refresh_goods()`、`refresh_shout_text()`、更新副标题；失败弹中文提示。

**launcher / build_exe：**

- `--selftest` 依次 `use_server("time")`、`use_server("changwan")` 加载交易与存仓素材，任一失败写 `selftest.txt`。
- `tools/build_exe.py` 已打包整个 `mhxy_trade/assets` 目录，无需改参数（确认路径即可）。

**Steps:**

1. 写失败测试：
   - Controller：默认 time；`switch_server("changwan")` 后 `data_dir == base/"data_changwan"`、货物清单独立、
     `set_server` 生效；`busy` 时拒绝；重启后从 settings 恢复。
   - GUI 冒烟：切换按钮存在且切换后副标题变化（沿用现有 smoke 测试的跳过条件）。
2. 跑测试看失败。
3. 实现 Controller / App / launcher。
4. 跑 `tests/test_controller.py tests/test_multi_window_controller.py tests/test_gui_smoke.py -q`。

**Expected:** 现有控制器与冒烟测试全过；新增切换测试通过。

## Task 7: 全量验证与文档

1. `python -m pytest -q`（全套，含畅玩服实图测试）→ 全绿。
2. 更新 `docs/superpowers/progress.md` 第 1c 节为“阶段二已完成”，补充实现位置；更新
   `docs/superpowers/next-session.md` 3.0a 的完成状态与剩余真机验收步骤（畅玩服实机验收、重新打包）。
3. 不提交 git（用户未要求）。

## Task 8（2026-12-08 补充）：界面数字字模入口

**背景**：畅玩服的 `data_changwan/` 是全新数据目录，里面没有 qty / silver 的 0–9 字模，点“开始运行”会报“缺少 qty 字模 / silver 字模 0-9 全部需要”；界面原先只有图标、召唤兽名称、字模三种采集，没有数字字模入口（见 next-session 3.6c）。用户选择“加界面录入入口”（原方案 a）。

**Files:** 改 `mhxy_trade/gui/controller.py`、`mhxy_trade/gui/app.py`；改 `tests/test_controller.py`、`tests/test_gui_smoke.py`；更新 `docs/superpowers/progress.md`、`docs/superpowers/next-session.md`。

**接口：**

```python
Controller.collect_digits(font: str, box: str, text: str, *, hwnd: int | None = None) -> None
# font: "qty" | "silver"
# box:  "qty:0" | "qty:1" | "qty:2" | "silver"
# 与命令行 enroll digits 同语义；校验全部在开游戏之前完成。
```

**Steps:**

1. 写失败测试：
   - `test_controller.py`：qty 只读（`game.actions == [("move", *park_point())]`，只存对应数字）；silver 清空 16 次退格 + 输入 + 存字模（复用 `ScriptedGame(silver_glyphs=..., cursor_world=CursorWorld(ibeam_over_text=True))`）；非法 font / box / text / 银两以 0 开头在 `game.calls == []` 时抛 `ControllerError`；`_press_silver_box` 抛 `_CliError` 时干净报错。
   - `test_gui_smoke.py`：货物页有“采集数字字模”按钮；`DigitsDialog` 默认银两框 + `1234567890`，切换数量框后传 `qty:2`；非法数字在弹窗 note 里显示“0-9”。
2. 跑测试看失败（`AttributeError: collect_digits`）。
3. 实现 `Controller.collect_digits`：校验 → `_collect` → qty 取 `qty_rect("other", index)` 只读；silver 用 `_press_silver_box` + `press_backspaces(16)` + `type_digits(text)` → `park_point` → `enroll_digits(capture_box, ..., confirm=lambda _p: False, diag_dir=logs/diag)`。
4. 实现 `DigitsDialog`：银两框/数量框分段按钮、格位分段按钮（银两框时隐藏）、数字输入（默认 `1234567890`）、操作提示与结果 note；采集目标用运行页选中的 `hwnd`（后台），没有则前台。货物页工具栏加按钮，运行中禁用。
5. 跑 `tests/test_controller.py tests/test_cli.py tests/test_enroll.py tests/test_server.py tests/test_changwan_reading.py -q`（160 passed）、`tests/test_gui_smoke.py -q`（13 passed）、全量 `pytest -q`（977 passed）、`python -m mhxy_trade.gui --selftest`（全部通过）。

**Rulings:**

- 粘连切分在界面里不交互确认（`confirm` 恒为 False）：worker 线程没有可用的交互终端；直接拒绝并提示分几次录，绝不按猜测写入。代价：粘连数字只能用命令行录入。
- 银两框以 `0` 开头的文字在开游戏前就拒绝：游戏输入框会隐藏开头的 0（`0123` 只显示 `123`），必然切错；默认 `1234567890` 一次覆盖 0–9。若游戏截短 10 位，界面提示分两次录。

## Verification

```bash
python -m pytest tests/test_server.py tests/test_config.py tests/test_changwan_trade.py -q
python -m pytest tests/test_changwan_storage.py tests/test_changwan_reading.py -q
python -m pytest tests/test_controller.py tests/test_gui_smoke.py -q   # 含界面数字字模入口
python -m pytest -q
python -m mhxy_trade.gui --selftest
```
