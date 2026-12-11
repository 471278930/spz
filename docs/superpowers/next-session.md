# 下一个会话：交接

写于 2026-12-04，2026-12-05 更新，2026-12-06 更新，2026-12-07 更新，2026-12-08 更新，2026-12-09 更新，2026-12-10 更新，2026-12-11 更新。先读 [progress.md](progress.md)（现状、架构、真机事实、怎么运行），再读这份。

## 1. 现状，一句话

点击、悬停、OCR / 逐字模板识别、货物清单（含 Excel 导入/导出、二级分类勾选收购、按账号独立定时自动喊话）与累计数量、存仓、图形界面、畅玩服兼容与真后台多窗口都已开发完，已提交并推送到 `origin`（`https://github.com/471278930/spz.git`）的 `feat/auto-trade-v1` 分支（尚未合并到 `main`）。**关键真机里程碑**：① 2026-12-06 时间服手动存仓与“源码界面全自动收货 + 自动存仓”闭环跑通；② 2026-12-09 畅玩服数字字模录入、交易窗口拖动动态定位与全自动成交跑通；③ **2026-12-10 09:50 真后台被遮挡全自动成交闭环通过**（`12007422` 叠放在 `12690565` 下方，通过 `WM_ACTIVATEAPP(1, 0)` 不抢焦点、2 步命中所有控件成交 50000 银两）；④ **2026-12-10 安全审查与 6 阶段缺陷加固完成**（详见 [security-audit-2026-12-10.md](security-audit-2026-12-10.md)）；⑤ **2026-12-10–11 定时自动喊话功能真机验证通过**（后台不点击、不发 `WM_ACTIVATEAPP`，纯 `WM_CHAR` + `VK_RETURN` 静默发送不弹窗不抢焦点；启动立刻首喊、后续 `间隔 + 3～5 秒随机抖动`；按账号独立维护手改喊话文本，详见 [2026-12-10-auto-shout-design.md](specs/2026-12-10-auto-shout-design.md)）。单元测试累计约 **1055** 项（相关套件、108 项 `test_runner.py` 与 `--selftest` 全通过）。**当前主要挂起项**：① 畅玩服后台 `Alt+E` 开背包与存仓真机复核（3.0-bg / 3.0a）；② 多窗口同时收货（同区服共享累计数量）复核；③ 如意丹逐字模板重启界面复测（3.0b）；④ 全量 `pytest` 回归 + 备份 `dist/收货助手/data/` 后重新打包 `dist/收货助手/收货助手.exe`。

## 2. 工作约定（用户的，必须遵守）

- 向用户征求下一步方向或确认时，**问句和选项整段用中文**，不要中英混杂（用户的全局 `CLAUDE.md`）。
- **涉及游戏机制先查清再设计，不要凭猜测**——用户批评过。不知道的写"未验证"，让用户描述或截图（记忆 `feedback-research-game-mechanics-first`）。
- TDD：先写失败的测试，看它失败，再写最少的代码。
- **不要用子代理开发**（用户明确要求；计划与评审也自己顺序做）。
- git：`git add` 只写明确的路径；提交信息末尾加 `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`；**不要提交** `config.toml`、`data/`（模板库、`price.csv`、`goods.json`）、`dist/`、`dist-test/`、`build/`、`logs/`、`probe_out/`、`docs/superpowers/probe-report.md`。用户没说提交之前不要提交。
- 真机检查要在管理员终端（或管理员 exe）、交易窗口打开、游戏在最前时进行；**一个交易窗口里确认框只能点一次**（点上就取消不了，银两/物品/召唤兽也锁定），真机验证确认框要新开一笔交易，勾上后只能用户手动点取消。
- 用户在游戏里扮演收货方，对方账号是用户的另一个标签页：需要“对方”动作（比如点交易）时，要提示用户并等他操作。
- 量截图坐标时用数值分析（cv2）加小块裁图，不要一次 `Read` 大图；**每量出一组结果就立刻写进 md**。上一会话两次读大图 5 分钟超时，中间结论差点全丢。

## 3. 待办（按建议的优先级）

### 3.0c 交易窗口可拖动与真后台被遮挡成交（2026-12-09–10 已完成并真机通过）

**根因（真机已证实）**：畅玩服的交易窗口**能拖动**（用户 2026-12-09 确认；progress 1c 第 2 条“固定、无法拖动”作废）。2026-12-09 08:59 / 09:38
用户点“采集数字字模”报“录入前交易窗口不在最前或已关闭”，守卫保存的两张画面
`logs/diag/silver-guard-20261209-085940-337754.png` 与 `093837-090748.png` 里交易窗口明明开着，但整个对话框比参考位置偏移 `(-27, -8)`：
标题栏 `(255,262)→(228,254)`，空格、复选框、交易按钮、物品页签都逐像素同偏移，其它界面（窗口外框、聊天窗、快捷栏）不动。
程序原来把交易窗口坐标写死成参考截图位置，所以一拖动标题栏就比对失败。用户选定方案：**动态识别窗口位置**（像背包/仓库那样按标题定位，再按实际位置平移所有交易控件坐标）。

**已完成（未提交）**：
- `mhxy_trade/layout.py`：线程级 `trade_origin() / set_trade_origin() / reset_trade_origin()`（threading.local；GUI 每窗口一个线程），
  `_client()` / `_clamped()` 加偏移，新增 `reference_title_band_rect()`，`park_point()` 跟随拖动窗口并夹在客户区内。
- `mhxy_trade/ui_state.py`：`trade_window_present(frame)` 先在当前偏移逐像素（含光标遮挡容差）比对标题栏；对不上时用
  `cv2.matchTemplate(TM_SQDIFF_NORMED, 阈值 0.12)` 全帧定位标题栏并复核（实测两张真机诊断图均为 0.0000 精确命中，无窗口的背包/仓库截图 0.0798/0.1294），
  找到就 `set_trade_origin`，其它 `detect_view / checkbox_state / trade_button_state / title_band_diff_count` 全部自动跟随。
- `tests/conftest.py`：每个用例前后 `reset_trade_origin()`。
- `mhxy_trade/reader.py`：`read()` 首帧改为 `self._capture_confirmed()`，在读视图前先定位拖动后的窗口。
- `mhxy_trade/cli.py`：`_press_silver_box` 先做一次守卫 `capture()` 拿到偏移后再计算 `silver_rect("own")` 与目标矩形；
  `_cmd_enroll_digits`、`_cmd_enroll_item`、`_cmd_enroll_summon` 均改为先 capture + `trade_window_present(frame)` 再算矩形。
- `mhxy_trade/gui/controller.py`：`collect_digits`、`collect_icon`、`collect_summon`、`collect_text` 均改为 capture + `trade_window_present(frame)` 之后再算矩形。
- `mhxy_trade/enroll.py` / `mhxy_trade/hovering.py`：`enroll_variant` 在 `parked_frame = game.capture()` 后补 `window_ok` 与 `trade_window_present` 校验；`read_hover` 在 `park()` 之后再算 `slot_rect`。
- 测试：全套 **995 passed（349.99 秒）** + 2026-12-09 17:02 补银两逐字录入修复后 `test_controller.py` / `test_multi_window_controller.py`（46 passed）与 `test_gui_smoke.py`（13 passed）全部通过。

**2026-12-09 16:57 真机复测进展与二次修复**：
- 拖动窗口定位、后台点击己方银两框、清空并单通道输入 `12345` 均已**真机通过**（无 `silver-guard` 报错，也顺带证实后台单通道数字键只打 1 个数字，不再双打）。
- 报错原因（诊断图 `logs/diag/enroll-20261209-165707-silver-12345.png`）：畅玩服 `2`（11×7，列 9..15）与 `3`（11×8，列 16..23，列 16 有 1 像素抗锯齿边缘）紧贴无空白列，一次打 `12345` 被切出 4 段触发粘连拒绝（且谷底切分会丢掉列 16 污染 `3` 字模）。同时验证：畅玩服蓝字（≥1 万）与黑字（<1 万）前景掩码逐像素全等，`2`/`3` 单独录入后 `read_number` 可精确读出紧贴的 `12345`。
- 已修复：`mhxy_trade/gui/controller.py` 新增 `_silver_enroll_plan`，多位数银两录入（如默认的 `1234567890` 或 `12345`）自动逐个清空输入 `1..9`，最后用 `10` 录入 `0`，避免任何相邻粘连与位数截短，并在弹窗实时显示当前进度。

**2026-12-09 17:34 真机试跑发现并修复三处缺陷**：
- 证实畅玩服 `qty` 与 `silver` 的 `0–9` 十个字模逐像素 100% 一致（`data_changwan/glyphs/qty` 与 `silver` 已全齐）。
- 17:34:55 真机悬停 `制造指南书` 命中（`aim.jsonl` `hit: true`）后未成交且停止按钮卡死，查出三处原因并已全部修复：① `controller._LockedTextReader` 误写了 `read_line` 缺少 `read` 方法导致所有 OCR 悬停物品直接抛 `AttributeError` 崩溃；② `textread._rapid_engine` 未关文本框检测与 180° 翻转，导致带空格的 `种类 爪刺，等级 90` 被读成 `['06','06','06']`，改为 `RapidOCR(use_text_det=False, use_angle_cls=False)` 后 3/3 精确读出；③ `controller._launch_window` 发 `idle` 事件时线程尚未退出，`_WindowWorker.alive` 仍返回 `True` 导致按钮卡在“停止”，且运行页不展示 `出错了/失败` 日志，现已修复竞态并在点击停止时立即反馈“正在停止……”。相关 74 项测试（`test_multi_window_controller` / `test_controller` / `test_textread` / `test_gui_smoke`）与 `--selftest` 全部通过。

**2026-12-09 22:27–22:31 畅玩服真机多位置拖动联测（首单全自动 50000 成交）与三处缺陷修复**：
- **里程碑**：`22:27:22` 畅玩服全自动成交首单（`制造指南书 · 种类 爪刺，等级 90`，50000 银两，悬停/填银两/失焦/确认/点交易全部 1–2 步命中）。
- 随后反复拖动交易窗口到不同位置暴露出三处问题并已全部修复且用真机原图复核通过：
  1. `layout._clamped`：拖到最左侧 `(-211, -159)` 时 `tooltip_search_rect` 缩窄到 `w=293`（装不下 341 像素提示框）导致连悬停 4 次 `tooltip absent`，现贴边向内平移保持 `w=420`。
  2. `ui_state._matches_ui`：畅玩服拖到奇数坐标时抗锯齿边缘漂移 1–4 像素（≤1%）导致 `OWN_CONFIRM_UNKNOWN` / `UNKNOWN_SCREEN`，畅玩服控件比对允许 ≤2% 差异（时间服保持严格逐像素一致，真实状态差 ≥25%）。
  3. `textread.normalize`：`22:30:41`、`22:31:24` OCR 把 5 像素逗号读成 `.`（`种类 爪刺.等级 90`）导致拒收点取消，现非小数点 `.`/`。` 统一归为 `，`（两张真机图均命中）。
- 相关 7 个测试套件（172 passed）全通过。

**2026-12-09 22:43–22:45 后台窗口 `12007422` 排查**：
- `22:43:32` 后台捕获到 `12007422` 交易窗口但拒收 `制造指南书`：实测 `224332-a-item0.png` 仅 `(3,53)` 1 个边缘像素差 1 RGB，已修复 `templates.TemplateStore.match_icon`（畅玩服允许 ≤1% 像素、色差 ≤4）并验证命中。
- `22:45` `12007422` 被放到 `12690565` 下方后卡在“等待交易窗口出现……”（但 `build_aimer` 刚用 `PrintWindow` 测出光标偏移 `(-8,-5)`）：已同步给 `ui_state._band_ok` 补畅玩服标题栏微漂容差（≤0.5% 像素、色差 ≤8），并新增只读工具 `tools/bg_trade_check.py`（在管理员终端运行即可直接抓出被遮挡窗口的 `PrintWindow` 画面和标题栏匹配分，不靠猜）。

- `22:53`–`23:13` `12007422` 在被 `12690565` 遮挡的后台模式下已跑通交易窗口检测、图标识别、悬停 OCR 读取 `种类 爪刺，等级 90`，唯独移到 `己方银两框` 时连报 4 次 `AIM_CURSOR_LOST`。
- **2026-12-10 09:09 探针实锤根因并修复**（`logs/diag/bg-msg-20261210-090934.txt`）：
  - `WSGAME` 非激活时普通位置可画蓝箭头，但移进银两框不画 I 形光标；`WM_ACTIVATE (0x0006)` 虽有效但在 `12690565` 前台时会抢焦点（禁用）；
  - `PostMessageW(WSGAME, WM_ACTIVATEAPP, 1, 0)` 在 `12690565` 前台遮挡下立刻恢复 I 形光标（`(392, 303, 0.0)`）且 **`抢焦点=False`、`遮挡保持=True`**。
  - 已在 `mhxy_trade/winapi.py` 的 `BackgroundGame` 输入前统一发送 `WM_ACTIVATEAPP(1, 0)`（绝不发 `WM_ACTIVATE`），并补回归测试 `tests/test_background_game.py`。
- **2026-12-10 09:49–09:54 真机复测通过**：
  - `12007422` 放在 `12690565` 下方，不抢焦点、不改遮挡；
  - `09:50:06`（`095006-a.json`）后台全自动成交 **50000** 银两（`制造指南书 · 种类 爪刺，等级 90`），悬停 / 银两框 / 失焦 / 确认框 / 交易按钮全部 2 步命中；
  - `09:54:12–09:54:54`（`095454-a.json`）第二笔同样 2 步完成并在对方超时未点交易后 2 步后台点取消。

**剩余待复核**：
1. 后台 `Alt+E` 开背包（2026-12-09 22:43:58 曾报 `BAG_NOT_OPENED`，加上 `WM_ACTIVATEAPP(1, 0)` 后复核）与畅玩服后台存仓（右键、F9、导标旗、翻页、关仓库回程）。
2. 多窗口同时运行收货（同区服共用累计数量、不同区服独立清单）。

**注意**：偏移是线程级的（`threading.local`），不要改成全局；GUI 多窗口并发时每个线程只看自己的画面。测试里构造“拖动帧”的写法见
`tests/test_trade_position.py::dragged()`（把 `dialog_rect()` 整块裁下来、原位涂黑、贴到偏移位置）。

### 3.0-bg 真后台 + 单助手多窗口 + 按区服分清单（2026-12-07 进行中，直接从 Step 4 接续）

- **已锁定的用户决策**：
  1. 推进顺序：先完成真后台引擎 + 单助手多窗口独立控制 + 按区服分清单，畅玩服收货/存仓界面坐标另起一步单独适配（注意 3.0a 的 `mhxy_trade/server.py` 与本线的按区服货物清单 `ServerGoodsManager` 需衔接好，不要互相覆盖）；
  2. 多开方式：每个账号拖成独立游戏窗口（保持还原可见、不最小化，可被其他窗口完全遮挡）；
  3. 按区服分清单：同区服共用价格、勾选与合并累计已收目标，图标/召唤兽名称/字模模板库全区服通用；
  4. 界面布局：左侧窗口列表 + 右侧独立控制区，支持一键全部启停，也支持逐个窗口单独启停、改模式和看各自日志。
- **已完成的步骤（Step 1–5，全部绿灯）**：
  - 探测工具：`tools/bg_probe.py`、`tests/test_bg_probe.py`（9 passed）；实测结论见 `progress.md` 第 1d 节与第 4 节（特别注意后台数字键只能单通道 `WM_KEYDOWN`/`WM_KEYUP`，不要发 `WM_CHAR`）。
  - Step 1（后台引擎）：`mhxy_trade/winapi.py`（`parse_window_title`、`find_game_windows` 跳过 `XYWZ_CHAT`、`find_input_child`、`BackgroundGame`）+ `tests/test_background_game.py`（与 `test_winapi_guards.py` 共 45 passed）。
  - Step 2（按区服分清单 + 并发安全模板库）：`mhxy_trade/server_goods.py`（`ServerGoodsManager`）、`mhxy_trade/templates.py`（`TemplateStore` 加 `RLock`）+ `tests/test_server_goods.py`（与 `test_goods.py`/`test_templates.py` 共 40 passed）。
  - Step 3（多窗口并发控制器）：`mhxy_trade/gui/controller.py`（`WindowInfo`、`_LinkedStopEvent`、引用计数共享 `StopHotkey`、加锁共享 `RapidTextReader`、独立日志目录与窗口配置、支持指定 `hwnd` 后台采集）+ `tests/test_multi_window_controller.py`（与 `tests/test_controller.py` 共 31 passed）。
  - **Step 4（界面改造，2026-12-07 完成）**：`mhxy_trade/gui/app.py` 新增区服切换/新建/复制栏与侧边栏当前区服提示；运行页左侧窗口列表 + 刷新/全部开始/全部停止、右侧独立控制区（模式、上限、品类、自动存仓、`bg_mode` 后台开关），选中窗口自动载入并按窗口保存配置；日志页可按窗口过滤；`GoodDialog` 用运行页选中的 `hwnd` 做后台采集。`tests/test_gui_smoke.py` 10/10 passed（与 `test_controller.py`、`test_multi_window_controller.py`、`test_goods.py` 合计 65 passed）。
  - **Step 5（命令行后台参数，2026-12-07 完成）**：`mhxy_trade/cli.py` 的 `run` / `store` 新增 `--background` 与 `--hwnd`（十进制或 `0x` 十六进制）；后台模式跳过“等游戏窗口到最前”，多开时用 `--hwnd` 指定窗口，未指定且多窗口时报中文清单；`tests/test_cli.py` 新增 5 个用例，69 passed。
- **卡顿/重试事件记录（2026-12-07 19:57–20:27，已过去）**：运行 `python -m pytest tests/test_gui_smoke.py -q` 时，因创建多个 Tk 窗口耗时 11.09 秒超过 10 秒同步等待阈值，命令转为后台任务 `task-259`；随后调度流程在等待该后台任务衔接处卡住并反复重试约 30 分钟，用户叫停后先记录进度。**避坑**：跑 `tests/test_gui_smoke.py` 预留 >10 秒异步完成时间（本次实测 10 passed 用时 18.51 秒）。
- **下一步接续（Step 6，剩余真机复核项）**：
  1. ~~① 后台单通道数字键只打 1 个数字；② 后台闭环瞄准悬停读出提示框；⑤ 畅玩服真后台全自动成交（被另一个游戏窗口遮挡、不抢焦点）~~ **均已于 2026-12-09–10 真机通过**；
  2. 剩余复核：③ 后台 `Alt+E`、右键与 `F9`（畅玩服后台存仓一起测）；④ 单助手同时控制多窗口收货，同区服共用累计数量、不同区服各用各的清单；⑥ 跑一次全量 `python -m pytest -q`（约 1006 项）与 `--selftest`。

### 3.0a 畅玩服兼容（交易闭环已真机通过，剩余存仓与切服复核）

**状态：交易全流程（字模录入、拖动定位、观察/填价/全自动、被遮挡后台成交）均已真机通过；剩余存仓与切回时间服复核。** 测量与蓝图见 [progress.md](progress.md) 第 1c 节。实现位置：

- `mhxy_trade/server.py`：`Server` / `SERVERS` / `SERVER_LABELS`、`get_server` / `set_server` / `use_server` / `resolve_server`、`data_dir_for`（`data/` 与 `data_changwan/`）。
- `config.py` / `config.example.toml`：`server` 配置项（默认 `time`）。
- `layout.py` / `assets.py` / `tools/make_assets.py --server time|changwan|all`：两服交易布局与 10 张交易素材（另 4 张光标图共用）（`mhxy_trade/assets/changwan/`）。
- `storage_layout.py` / `storage_assets.py` / `storage_ui.py` / `tools/make_storage_assets.py --server ...`：两服存仓布局与 68 张素材；运行期不再固化布局常量。
- `digits.py`（奇偶行双色条纹去底 + 背景归一化）、`tooltip.py`（边框阈值 180）、`runner.py` / `reader.py` / `storage.py` / `cli.py`（同步 `set_server(cfg.server)`，控件名运行时解析）。
- `gui/controller.py`（`server` 设置与 `switch_server`，切换前保存清单）、`gui/app.py`（运行页“游戏服务器（时间服 / 畅玩服）”开关、侧边栏“当前区服 · 客户端”）、`gui/launcher.py`（`--selftest` 校验两服素材）。
- 测试：`tests/test_server.py`、`test_changwan_trade.py`、`test_changwan_storage.py`、`test_changwan_reading.py` 及既有测试扩展，全量 **977 passed（302.55 秒）**。

**畅玩服真机验收进展**：

1. ~~管理员终端启动 `python -m mhxy_trade.gui`，运行页切到“畅玩服”；确认 `data_changwan/` 被创建、侧边栏显示“当前区服 · 畅玩服”~~ **已通过（2026-12-09）**；
2. ~~畅玩服录数字字模与图标：`data_changwan/glyphs/qty` 与 `silver` 0–9 已全部录齐（两框逐像素全等），`制造指南书` 图标已录入~~ **已通过（2026-12-09）**；
3. ~~观察 / 填价 / 全自动档（含多位置拖动与被遮挡后台模式）：`制造指南书 · 种类 爪刺，等级 90` 50000 银两多次全自动成交~~ **已通过（2026-12-09–10）**；
4. **待测**：召唤兽页读取与成交（召唤兽行模板 + 名称匹配）；
5. **待测**：存仓（`store` / “立即存仓” / 交易后自动存仓），确认后台 `Alt+E`、5×4 背包与仓库、25 个页签按钮（5×5）、双旗、右键、F9、关闭 X、飞回收货点；
6. **待测**：切回时间服，确认时间服原清单与模板不受影响。

**未验证 / 需真机复核**：畅玩服实际悬停高亮、游戏光标偏移、背包/仓库窗口拖动是否与时间服一致（代码沿用时间服机制，但只在 8 张截图验证过）；仓库存到第 8 页以后（07/08 里页签 8–25 是空位，代码按 5×5 网格推算，`page_button_verified(25)` 为 True，遇到实际第 8 页以后要复核）。

**已知限制**：客户端上下文是进程级的，同一个助手进程不能同时操作时间服与畅玩服窗口。多开时请只开同一种客户端；两种客户端要同时收货，就开两个助手进程（各自选择服务器与数据目录）。界面“全部开始”不会按客户过滤窗口标题，操作前请自己在窗口列表里确认。

### 3.0 存仓功能（2026-12-05 新增，代码完成、真机验收进行中，最优先）

- 设计：[2026-12-05-storage-design.md](specs/2026-12-05-storage-design.md)，用户已批准；机制、流程、反目标、第 9 节的判断都在里面。
- 用户明确说：“计划写完直接开始写代码，不要用子代理。” → 用 `superpowers:writing-plans` 写计划，然后用 `superpowers:executing-plans` 在当前会话顺序实现，不派子代理。
- 计划：[plans/2026-12-05-storage.md](plans/2026-12-05-storage.md)（11 个任务，TDD；执行方式 native，不用子代理）。
- **任务 1–10 已实现（2026-12-06）**：右键/按键原语、布局与素材（`mhxy_trade/storage_layout.py`、`storage_assets.py`、`tools/make_storage_assets.py`）、识别（`storage_ui.py`）、流程与失败分支（`storage.py`）、日志（`storage_log.py`）、命令行 `store`、界面“立即存仓”按钮、自动模式成交后触发（`Config.storage_threshold`，默认 17，0 关闭；界面勾选框“背包满了自动存仓（≥17 格）”）。模拟测试全部通过。
- **2026-12-06 第一次真机 `store` 的教训（已修复）**：
  - **背包 / 仓库窗口是可拖动的，位置不固定**。真机背包标题在 (489,279)，参考截图在 (489,295)。现在两个窗口都先用标题模板在全图定位（`storage_ui.bag_window_pos` / `warehouse_window_pos`），格子、页号按钮的坐标按标题位置平移（`storage_layout` 的 rect 函数多了 `title_pos` 参数）。**以后新增任何窗口内坐标，都要写成相对标题的偏移，不要写绝对坐标。**
  - 游戏进程有一个 0×0 客户区的可见辅助窗口，窗口枚举回调现在跳过它（`find_game_windows`），不会再打印 ctypes 的 “Exception ignored”，也不会提前结束枚举。
  - 同一张诊断图验证了**空背包格模板可用**：4 个空格（含右下角花纹格）与暂定模板逐像素相等。
- **2026-12-06 第二次真机（背包 17 格，已修复悬停问题）**：
  - 背包计数、右键第 1 格导标旗、导标旗对话框出现都成功；点“送我去那里”时 `FLAG_OPTION_FAILED`。
  - 原因：游戏光标悬停到选项上时**整行背景高亮**，原 `flag_dialog_present` 整块逐像素相等 → 守卫认为对话框消失 → 瞄准拒绝截图（`aim.jsonl` 的 `送我去那里` 为 `REFUSED`），没有按下。
  - 修复：`storage_ui.option_text_present` **只比黄色字模像素**（参考字模纯黄像素至少 60% 在原位），`flag_dialog_present` / `npc_dialog_present` 都改用它。实测悬停后保留 90%，光标最坏位置 81%。**以后给“可悬停的选项/按钮”做在场判定，不要用整块背景逐像素相等。**
  - `popup_present` 仍是精确匹配（弹框文字是白色，尚未遇到悬停问题）；若“不能保存”弹框也出现类似失败，按同样的思路改。
- **2026-12-06 第三次真机（送到仓库后，已修复）**：
  - “送我去那里”现在能真正按下并传送（悬停问题已解决）；诊断图背景与仓库落地场景逐像素一致。
  - 失败原因 `TELEPORT_TIMEOUT`：**背包窗口传送后不会自动关闭**，正好盖住仓库管理员（NPC (410,339)–(494,448)，背包约 x 245–766、y 261–594），`find_npc` 找不到。
  - 修复：`StorageRunner._arrive_at_warehouse` 在传送等待里**看到背包就按 Alt+E 关掉**，加载画面里被吞掉的按键会重试；假世界新增 `bag_stays_open_after_teleport=True` 覆盖这条真机行为。
- **2026-12-06 第四次真机（12:44，移到仓库管理员但未点击，已修复）**：
  - 传送后关背包、找到管理员（未按 F9 前也能找到）、按 F9、鼠标移到仓库管理员 (452,393) 全部成功，但未点击，报 `NPC_NOT_FOUND`（`UNEXPECTED_SCREEN`，`aim.jsonl` `仓库管理员` 为 `steps: 0, outcome: REFUSED`）。
  - 原因：鼠标悬停到仓库管理员上后，**人物整体变亮（~+30 RGB）、脚下名字变红、27×27 光标盖在身上**，加上边缘的玩家名字，原 `TM_SQDIFF_NORMED`（阈值 0.10）升到 0.1114，`_screen_is("warehouse_scene")` 守卫拒拍，瞄准还没走第 1 步就被拒绝。同时确认光标在 NPC 上仍为蓝色箭头（得分 0.0337）。
  - 修复：`find_npc` 改为只取人物本体 50×75 子区域（`NPC_BODY_IN_SPRITE = Rect(18, 13, 50, 75)`）做 `TM_CCOEFF_NORMED`（阈值 `NPC_CORR_MIN = 0.55`），对悬停高亮不变、避开边缘玩家名与摆摊泡泡。实测原图 1.00、真机悬停+光标 0.78（最坏光标 0.67）、摆摊泡泡 0.75、非 NPC 与次佳匹配均 ≤ 0.38；假世界新增 `hover_highlights_npc=True` 覆盖。
- **2026-12-06 第五次真机（13:28，已打通至存物与弹框跳过，已修复选中框光晕渗边）**：
  - 补齐 `tap_keys` 硬件扫描码、30 ms 组合键间隔与 `_ensure_bag` 二次重试后，**一路走通**：开背包计数(17) → 导标旗传送 → 关背包 → 找管理员 → F9 → 点管理员 → 点“我要进行仓库操作” → 开仓库选第 1 页 → 存入第 3 格 → 第 4 格弹“不能保存”并点弹框正文关掉跳过。
  - 随后扫描第 5 格时报 `UNKNOWN_SLOT`（`logs/diag/storage-20261206-132850.png`）：第 4 格留下的**黄色发光选中框外光晕渗入相邻第 3 空格右边缘 4 像素**，撞进了原 `46×46`（内缩 2 像素）的 `slot_inner`。
  - 修复：`slot_inner` 改为内缩 6 像素的 `38×38`（避开相邻 4 px 外光晕与本格 6 px 内光晕），实测 `132850` 全部 40 格精确识别（仓库 8 占 12 空、背包 16 占 4 空，无 `unknown`）。
- **2026-12-06 第六次真机（14:18，13 件全存、2 件跳过、翻页通过；发现仓库内右键旗子会存旗，已修复）**：
  - 13 件可存物品全部存入、2 件不可存物品跳过，最后一件正好填满第 1 页（20/20）时多余翻到了第 2 页，接着在仓库窗口内右键第 2 格回程导标旗，**游戏把第 2 根旗子存进了仓库**，随后重试点击空掉的第 2 格超时。
  - 修复：① `_store_items` 仅在后面仍有待存占用格时才满页翻页；② 存完后先点仓库右上角 X（`warehouse_close_rect`）关仓库、再 `Alt+E` 打开单独背包、校验并用第 2 格回程旗；③ `_return_to_trade_spot` 在回程传送等待里检测到背包开着就按 `Alt+E` 关掉。
- **2026-12-06 14:32 & 14:35 手动 `store` 完整闭环连续两次通过**：14:32 存入 16 件（跳过第 4、9 格不可存）；14:35 第 1 页存满 16 件自动翻第 2 页存入最后 2 件（共 18 件），关仓库、开背包用回程旗飞回收货点。
- **2026-12-06 15:09–15:48 源码界面全自动联测：修复两处交易识别缺陷后，全自动收货 + 自动存仓首次真机跑通**：
  - 修复 **旧版像素签名覆盖 OCR**（`mhxy_trade/reader.py`）：`data/index.json` 中错录的旧版魔兽要诀像素签名抢先于 OCR 把“神佑复生”判成“否定信仰”（70000 算成 60000）。已改为在 `goods.json` 指定 `ocr` / `glyph` 时一律以指定方式为准、不被旧 `variants` 覆盖，并清理了 `data/index.json` 里的错录签名。
  - 修复 **相邻零间隔数字切分**（`mhxy_trade/digits.py`）：银两框里 `0`（7 px）和 `2`（8 px）紧挨着无空白列，原 `_parse_span` 谷底切分丢掉 1 列把 `2` 切残导致 `60200` / `70200` 读回 `unreadable`。已增加不丢列的紧贴切分（100 组 `00..99` 及两张真机图 `150817`/`154210` 全过）。
  - **15:48 真机闭环通过**：15:47 启动检查（16 格跳过）→ 15:48 成交 **70200**（神佑复生 + 否定信仰 + 超级金柳露 + 大海龟）→ 15:48:36 自动触发存仓（19 格）→ 存 14 件满第 1 页 → 自动翻第 2 页存 3 件（共 17 件）→ 关仓库、用回程旗返回收货点继续等待交易。
- **3.0b 当前待办（新会话优先处理）**：
  1. **如意丹逐字模板真机复测与排查**（高优）：
     - 15:51 / 15:53 失败原因：如意丹原先设为 OCR（OCR 漏读“火”字：`['五行属性魔力', '五行：属性魔力', '五行：属性：魔力']`），且 `mhxy_trade/glyphtext.py` 原 `_MARGIN = 20` 过大（实测 `：` 11 px 与 `，` 16 px 距离仅 17 px，导致 0 像素匹配也被判成 `?`）。
     - 已修复 `_MARGIN = 10`（`tests/test_glyphtext.py` 9 passed），并从 `155354-a-tooltip0.png` 录入了“五行：火，属性：魔力” 9 个字模到 `data/`。
     - **16:12 再次失败的原因已定位**：用新代码离线验证 `logs/20261206/161200-a-tooltip0.png`，已能精确读出 `['五行：火，属性：魔力']` 并命中变体；16:12 真机仍失败是因为**当时运行中的 `python -m mhxy_trade.gui` 进程尚未重启**（内存里仍是旧 `_MARGIN = 20`，且点击保存时把 `data/goods.json` 的变体字段写回了 `"五行：火，属性：魔力"`）。
     - 下个会话第一步：**彻底关闭旧界面后重启 `python -m mhxy_trade.gui`** 复测如意丹（`data/goods.json` 里 `variant` 建议统一为 `火·魔力` 或保持两种写法都测通）；如重启后仍不识别，立即对照新日志的 `tooltip0.png` 与 `aim.jsonl` 排查。另外可考虑优化编辑弹窗的按钮文案，避免用户把“采集图标”和“采集字模”混淆。
  2. **重新打包 `dist/收货助手/收货助手.exe`**：当前 exe 仍是 `2026-12-05 09:10` 旧版，不含存仓功能、Excel/分类/喊话功能和今日所有修复（`tools/build_exe.py` 已补 `--hidden-import openpyxl`，`--selftest` 已覆盖 `openpyxl`）。打包前**务必先备份保留 `dist/收货助手/data/`**（或按用户选择同步项目根 `data/`），打完再恢复并跑 `--selftest`。
  3. **存仓异常分支验收**：故意换错第 1/2 格旗子确认停机不误点。
  4. **顺带记录的已知小问题**：
     - 15:09 对方取消交易时窗口关闭，因 `TradeRunner` 点完交易后只看窗口消失，仍记成了 `completed` 并累计了已收数量（与 3.1 同属点交易后的终态判定局限）。
     - `format_storage_outcome` 在仅有截图路径时吞掉失败原因的问题已于本会话修复（`mhxy_trade/cli.py`）。
- **下一步是任务 11：真机验收**（管理员终端/管理员 exe、游戏最前、Ctrl+Alt+F12 停止）：
  1. ~~背包 <17 格点“立即存仓” → 应报“不需要存仓”，只开关一次背包~~ **已通过（2026-12-06）**；
  2. ~~背包 ≥17 格 → 完整走完存仓、弹框跳过、满页翻页、关仓库、开背包用回程旗、飞回收货点~~ **已连续两次通过（14:32 / 14:35）**；
  3. ~~自动模式成交一笔后触发自动存仓（背包满时），背包不满时跳过~~ **已通过（15:47 16 格跳过，15:48 成交 70200 变 19 格后自动存 17 件并回程）**；
  4. 复测如意丹逐字像素识别（重启界面后）；
  5. 故意换错旗子 → 确认停机不误点；
  6. 备份 `dist/收货助手/data/` 并重新打包新版 `dist/收货助手/收货助手.exe`。
- **已从截图上量的坐标在 progress.md 第 1b 节**（格子 5 列 × 4 行、三套格子的 x/y、空格底色、占用阈值、四角花纹、页号按钮第 1 行、对话框/弹框/选项、窗口标题、NPC 匹配位置、两面旗）。不要再从“4 列 × 5 行”的口述出发。
- **两面导标旗图标不同**：第 1 格蓝紫旗、第 2 格绿黄旗，各裁一个模板；同一面旗在仓库右侧背包格里左移 2 像素，另裁一套（共 4 张，已生成）。
- 仍缺的素材：`storage-09-warehouse-pages.png`（只影响第 4 页以后的行距）。空背包格参考图已不需要：2026-12-06 的诊断图里 4 个空格与暂定模板逐像素相等。

### 3.6c 数据目录缺数字字模（2026-12-08 界面入口实现，2026-12-09 真机验收通过）

**已处理（两次）**：① 2026-12-04 把项目根 `data/glyphs/`（qty、silver 各 0-9）拷进 `dist/收货助手/data/glyphs/` 并在 `index.json` 登记；② 2026-12-08 实现界面录入入口（`DigitsDialog` + `Controller.collect_digits`），2026-12-09 针对畅玩服 `2`/`3` 紧贴粘连补了 `_silver_enroll_plan`（多位数时逐个清空输入 `1..9`，最后输入 `10` 录 `0`），已在畅玩服实机录齐 `data_changwan/glyphs/qty` 与 `silver` 的 0–9 并跑通全自动交易（且证实畅玩服两框字形 100% 逐像素一致）。

**剩余小复核**：切回时间服时确认时间服原有字模与货物清单不受影响（合并在 3.0a 第 6 步）。

原始记录：

用户界面里点“开始运行”报：
```
还不能开始：
缺少 qty 字模：0 1 2 3 4 5 6 7 8 9（0-9 全部需要）
缺少 silver 字模：0 1 2 3 4 5 6 7 8 9（0-9 全部需要）
```
原因：exe 的数据目录是 **exe 旁边的 `data/`**（`dist/收货助手/data/`），那是新目录：有 `goods.json`（用户已录魔兽要诀 / 悬停 / OCR / 神佑复生 / 50000 / 目标 10）、icons、index.json、price.csv，但**没有 `glyphs/`**（qty、silver 各 10 个数字字模）。项目根 `data/` 里有，但界面和 exe 都不看那里（progress.md 第 1a 节）。另外**当时界面里没有录入数字字模的入口**（只有图标、名称、字模三样；2026-12-08 已补，见本节开头）。

可选做法（历史记录；用户最终选了 a，2026-12-08 已实现）：
- a) 给界面加“数字字模”录入：引导用户把数字打进对方数量框 / 己方银两框，复用 `enroll digits`（银两框能自动瞄准、清空、输入；数量框要用户放好物品、填好数字）。最完整，但比 b 慢。
- b) 让界面/exe 可以指定别的数据目录（设置里选目录，或启动时把项目根 `data/` 当作数据目录），直接沿用已有的字模和模板。最快。
- c) 在界面上提示“把项目根目录的 data/glyphs 拷到 exe 旁边的 data/”。只救急。

### 3.1 全自动按过一次“交易”之后的冗余重复点击（已知缺陷）

2026-12-01 21:22 的全自动那笔，交易按钮在 21:22:03–21:22:25 被点了 4 次（约每 7 秒）。用户的解释：**第一次点击就生效了**——我方点交易之后，要对方也点交易窗口才会关闭；那时用户没来得及到另一个号点，所以窗口一直开着，程序看到按钮“还是可用”就以为没点上，又点了 3 次。点完之后按钮外观不变，所以**“按钮仍可用”不能用来判断点击是否生效**。

现在的代码（`runner._press_trade_button`）：最多 `AIM_CLICK_ATTEMPTS`（4）次尝试，每次点完等 `step_timeout_s`，窗口没关且按钮仍是 `enabled` 就重新瞄准再点。要改成“点一次，然后等”。需要先和用户确认的设计点：

- 点一次之后就一直等到 `finalize_timeout_s`（默认 30 秒）窗口关闭，超时再走现有的取消路径？
- 如果第一次真的被吞了（这个风险现在没有信号可判断），要不要在较长间隔（比如 15 秒）后补一次？还是宁可超时取消（安全，但对方要重新来）？
- 要不要在等待期间打印“已点交易，等对方点交易……”（`status` 回调，和现有的提示一致）？

相关测试：`tests/test_runner.py` 里 `test_trade_press_retries_stop_after_the_attempt_budget`、`test_a_swallowed_trade_press_is_aimed_again_until_the_window_closes`、`test_aimed_trade_*` 一组。

### 3.6 真机验收（按顺序）

1. **界面里的采集**：采集图标（自动找格）、召唤兽名称（切到召唤兽页）、字模（悬停读提示框并切字）、**数字字模**（货物页“采集数字字模”：银两框自动清空/输入后读取，数量框只读对方显示的数字）。真机要确认：自动找格能找到唯一的那一格；切字对真实提示框的每个字都切对（`enroll_line` 会拒绝字数不符或已录字不一致）；数字字模在空数据目录（如 `data_changwan/`）里能把 qty、silver 的 0–9 都存进去，重启界面后“开始运行”不再报缺字模。
2. **OCR**：魔兽要诀（`否定信仰`、`神佑复生`）在观察档能否稳定读出。`logs/<日期>/aim.jsonl` 的“悬停：…”行和每笔 JSON 的 `items[].variant` 是依据；读不出会判“未知”并保存 `tooltip*.png`，收集这些提示框来调。
3. **逐字模板**：如意丹（`火·魔力`）先采集图标，再采集字模（输入 `五行：火，属性：魔力`），观察档验证；再换第 2、3 格各放一次同类物品，确认不串。
4. **累计数量**：全自动档成交一笔后看 `goods.json` 的 `collected` 是否加上、目标满后是否拒整笔（原因 `QUOTA_FULL`）；观察 / 填价档不应计数。
5. **多物品**：同一笔里两个魔兽要诀不同技能、不同格子，都要读对（2026-12-02 曾因标题像素不稳定失败，已改为只比最后一行）。
6. **交易品类**（2026-12-05 新增）：分别用只物品、只召唤兽各跑一笔观察档。只物品时日志里不应有召唤兽页签点击；只召唤兽时应直接切到召唤兽页、读完切回物品页，读取结果里没有物品、总价只算召唤兽。
7. **Excel 导入导出、二级分类勾选与喊话文本**（2026-12-06 新增）：导出 `.xlsx` → 在 Excel 修改价格/分类/别名并新增条目（`已收数量` 留空）→ 导回确认全量覆盖且旧条目 `已收数量` 保留；只勾选部分分类/货物后启动观察档，确认未勾选货物即使缺模板也能启动且对方放入未勾选货物时拒收（原因 `未勾选收购`）；检查左下角喊话文本的分类去重、区间价格（`3W-5W`）、前缀保存与一键复制。

### 3.2 对方账号标签页在最前时“找不到游戏光标”

2026-12-01 21:22:30–35，读取视图的瞄准点击连续 3 次 `CURSOR_NOT_FOUND`（其中一行其实量到了一次尖端 (530,124) 但 `outcome` 仍是 `CURSOR_NOT_FOUND`）。2026-12-02 的另一组失败已经查明是**光标被窗口边缘裁掉**（尖端偏移 19,66，停车点离边缘不够远）和光标图标超出搜索窗口：已把停车点改到 (900,540)、启动自检搜索窗口改为 ±130。若再出现，保留 `logs/diag/aim-fail-*.png` 看光标画没画。

### 3.3 `_park_if_window_present` 在交易成功后多做几次采样（2026-12-09 已修复）

按下“交易”后窗口立刻关闭时，`runner._press_trade_button` 现在会先检查窗口是否已经关闭，若已关闭直接返回 `completed`，不再在 `_park_if_window_present` → `_input_problem` 里多做 `TRADE_WINDOW_SAMPLES`（4）次采样；新增单测 `test_completed_trade_does_not_burn_extra_samples_parking_a_closed_window`。

### 3.4 评审留下的低优先级事项

- `import cv2` 在 `aiming.py` 模块顶层（`glyphtext`、`textread` 也用它），连纯识别的命令也要装 opencv；影响不大。
- ~~`LiveGame.press` 在按下与松开之间的 50 毫秒没有 `try/finally`，Ctrl+C 恰好落在这里可能留下按住的左键。~~ **2026-12-09 已修复**：`LiveGame.press` 与 `right_press` 均已用 `try/finally` 确保释放按键（`test_press_and_right_press_release_button_on_interrupt`）。
- 一个降级的模板只是间歇性找得到（或持续 `NOT_CONVERGED`）时，每笔交易都会中止并把窗口留着；可加“连续 N 笔瞄准中止就停机”的断路器。
- ~~`runner._confirm_own` 里 `aim_capture` 被守卫拒绝时没有设置 `last["guard"]`：最后一次尝试时按停止热键可能被报成 `AIM_CURSOR_LOST`。~~ **2026-12-09 已修复**（`test_stop_during_confirm_own_aim_capture_reports_stopped_not_cursor_lost`）。
- 中性失焦区的中心 (360,420) 紧挨“交易”按钮下方、离召唤兽视图探针行不远：尖端 y≈412 且偏移 −8 时可能盖住探针行 → `UNKNOWN_SCREEN`（停运行，失败关闭）。
- `tools/aim_check.py`：`_fill_silver` 在一次未验证的按下之后才键入数字；某一阶段被 `Abort` 打断时只报“中止”；文档没有提醒不要在有真实对方的窗口里运行。~~`tools/aim_hover_probe.py`、`tools/ibeam_probe.py` 的管理员权限检查没有包 `try/except`。~~ **2026-12-09 已补 `ElevationMismatch` 中文捕获**。
- `AIM_CURSOR_LOST` 停机后 `run` 的退出码仍是 0。
- 流程测试里的抓图序号依赖运行流程（`tests/test_reader.py` 的 `FIRST_VERIFICATION` / `CAPTURES_PER_ATTEMPT`）。
- 界面：关闭窗口时只设置停止事件就 `destroy()`，后台线程可能还在跑最后一步（有守卫，不会盲点）；`goods.json` 在成交时由后台线程写、界面也可能在写，目前靠 `GoodsStore` 的锁，但没有跨进程保护。
- 界面里没有“从截图导入”采集（用户问过，还没做）：要求客户区原始 1036×831 像素、含对方物品格及其悬停提示。

### 3.5 分支整合

问用户：合并到 `main` / 推送并开 PR / 先保持现状。当前没有远程仓库，开 PR 需要先配远程。（按 `superpowers:finishing-a-development-branch` 的流程，先跑全套测试，再给出选项；**不要替用户决定**。）

### 3.7 长期

整理货物清单与单价、设置合理的单笔上限（用户的 exe 里单笔上限填的是 100000）、按 `aim.jsonl` 调参。

## 4. 未解之谜（都不阻塞，需要更多真机数据）

- I 形光标热点 x 方向 −6…+2 的散布成因（靠银两框 x 容差 ±8 吃掉）。
- 游戏光标偏移为什么每次长距离移动都重新随机；实测到过 19/66 这种大偏移，是否还有更大的（更大就会在离窗口边缘近的地方被裁）。
- 图标模板（箭头 27×27、I 形 5×22）对其它客户端皮肤/缩放是否通用：启动自检找不到光标就拒绝运行，不会盲点。
- 常量要不要调：`MATCH_MAX=0.10`、`AMBIGUITY_DIST=15`、`ROI_PAD=90`、`SETUP_ROI_PAD=130`、`TIP_MARGIN=3`、`AIM_TOL=1`、`AIM_ITERS=8`、`AIM_CLICK_ATTEMPTS=4`、`PARK_WAIT_S=0.25`、`VERIFY_POLLS=3`。
- 光标形状在其它悬停处（按钮、勾选框）会不会变：会变就表现为“找不到”，失败关闭。
- 非 100% DPI / 多显示器下绝对移动的 ±1 像素取整：没有测过。
- 逐字模板：游戏字体是否真的处处等宽 14 像素（目前只验证了“所带技能：…”“五行：火，属性：…”这类行）；换字体或换客户端要重验。

## 5. 做过的主意（都可以被否决）

- **opencv-python 作为运行时依赖**；**customtkinter** 做界面；**PyInstaller 文件夹形式**（单文件每次启动解压 OCR 模型）。
- **变体列直接写提示框文字**、OCR 用 3/4/5 倍投票、逐字模板按 14 像素切格；旧的 `enroll variant` 像素签名保留作备用（匹配时优先）。
- **默认只比对提示框最后一个文字带**（标题的黄色边缘随背景变，差 5 像素就匹配不上）。
- **停车点 (900,540)**、启动自检搜索窗口 ±130、`trade_window_present` 容忍光标大小的差异块。
- **界面采集默认“自动”找格**（一个物品只采一次）；**界面有数字字模入口**（2026-12-08 新增 `DigitsDialog`，见 3.6c）。
- **累计数量**：满则拒整笔，未满可超一笔，只有 `completed` 计数。
- **数据目录跟着启动位置**：exe 用 exe 旁边的 `data/`；命令行在有 `goods.json` 时用它。
- **打包后把系统的 VC++ 运行库覆盖进 `_internal`**（旧 msvcp140 14.16 会让 `import onnxruntime` 崩溃，系统的 14.51 正常）；PyInstaller 入口不能叫 `__main__`（在 `mhxy_trade/gui/launcher.py`）。
- **所有测试在临时工作目录里运行**（`tests/conftest.py`）。
- **Excel 导入/导出（`openpyxl`）**：导出 `.xlsx` 时空分类保持空串（不写成 `"未分类"`）；导入全量覆盖当前收货列表，先校验全表再原子替换（任意行出错不改原列表），`已收数量` 留空时保留同名同变体原值。
- **二级分类勾选与喊话文本**：启动检查与运行只加载已勾选货物的 `active_price_book()`，未勾选货物在决策层报 `DISABLED`（`未勾选收购`）；勾选“按分类名输出文本”的同分类货物只输出一次分类名，同价输出单价、不同价输出区间（如 `3W-5W`）。
- **畅玩服兼容**：用进程级客户端上下文 `server.py`（时间服 / 畅玩服），不把客户端放进每个 `Game` 对象；两服数据目录 `data/` 与 `data_changwan/` 完全独立；命令行 `data_dir` 仍是权威路径（畅玩服要显式写 `data_changwan`），界面切换时自动映射；切换客户端前先保存当前货物清单；存仓格子背景归一化为 `(0,0,0)` 后再裁剪，解决条纹背景在小字形裁剪上不可靠的问题。

## 6. 怎么验证

```bash
python -m pytest -q                         # 全套，约 350 秒，约 1006 个
python -m pytest tests/test_runner.py -q    # 执行器（含真的 Aimer + CursorWorld）
python -m pytest tests/test_goods.py tests/test_controller.py tests/test_gui_smoke.py -q   # 货物清单、Excel/喊话、界面逻辑与窗口冒烟
python -m pytest tests/test_background_game.py tests/test_winapi_guards.py -q             # 后台消息与窗口守卫
python -m mhxy_trade.gui --selftest         # 自检，写 selftest.txt
python tools/build_exe.py --no-admin --out=check   # 打包到 dist-check/，不弹管理员，跑 --selftest 验证
```

真机三档顺序：先 `--mode observe`，再 `--mode fill`，最后 `--mode auto`；界面里同理。都要管理员；对方（另一个标签页）要用户配合勾确认、点交易。

## 7. 新会话的开场建议

直接说想做哪一条，比如：“先测畅玩服后台 `Alt+E` 和存仓（3.0a / 3.0-bg）”，或者“先测多窗口同时收货与累计数量”，或者“先处理点交易后冗余点击（3.1）”，或者“跑全量测试并重新打包新版 exe”。同名实现计划与设计在 `plans/`、`specs/` 下；畅玩服阶段二计划见 `plans/2026-12-07-changwan-compat.md`。
