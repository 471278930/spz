# 开发与实测进度

最后更新：2026-12-12

自动交易工具的现状：架构、已真机验证的事实、怎么运行、有哪些诊断工具。
**下一个会话先读这份，再读 [next-session.md](next-session.md)（待办、已知缺陷、工作约定）。**
设计文档：[最初设计](specs/2026-11-25-mhxy-auto-trade-design.md)、[瞄准点击](specs/2026-11-30-aimed-click-design.md)、[瞄准悬停](specs/2026-12-01-aimed-hover-and-new-items-design.md)、[界面与货物清单](specs/2026-12-03-gui-and-goods-design.md)、[自动存仓](specs/2026-12-05-storage-design.md)、[交易品类](specs/2026-12-05-trade-kind-design.md)、[Excel、二级分类与喊话文本](specs/2026-12-06-excel-groups-shout-design.md)、[定时自动喊话](specs/2026-12-10-auto-shout-design.md)。实现计划在 `plans/` 下同名文件。

---

## 1. 当前状态（2026-12-12）

- 分支 `feat/auto-trade-v1`，已提交并推送至远程仓库 `origin`（`https://github.com/471278930/spz.git`），尚未合并到 `main`。单元测试总计 **1074** 项（`pytest --collect-only` 实测；存仓、畅玩服与瞄准 124 项套件及核心/执行器/界面套件全通过）。
- **2026-12-12 畅玩服真后台自动存仓完整闭环真机通过 + 存仓安全提速**：
  - **真机实测通过**（`败家仔2[28699263]`，畅玩服[再续前缘]，后台模式，竖版背包，14:55:13–14:55:58，**全程 45 秒**）：后台 `Alt+E` 开背包计数 `17` 格 → 双导标旗校验（紫 + 黄）→ 右键去程旗并动态定位无半身像「送我去那里」传送至长安城天台 `(352,245)`（3s）→ 识别畅玩服仓库管理员 + F9 + 点击「我要进行仓库操作」打开仓库（3s）→ 选第 1 页 → **28 秒内连续存入 14 件、自动跳过第 5 格不可存物品并关闭「不能帮你保存这样东西。」弹框、3 次满页自动翻页（1→2→3→4 页）** → 关仓库 → 开背包用回程导标旗飞回收货点并关背包按 F9 完成。
  - **修复 5 处畅玩服实机差异**：
    1. 独立背包支持「横版 / 竖版（经典）」自动识别（[storage_layout.py](../../mhxy_trade/storage_layout.py)、[storage_ui.py](../../mhxy_trade/storage_ui.py) 通过标题栏 `⇄` 按钮 `bag_toggle.png` 区分，竖版格子偏移 `(-105, 219)`）；
    2. 单点导标旗校验去掉第 1 格角落花纹掩码后，支持紫 / 红 / 黄 / 青 4 色任意顺序或同色两面，仍严格拒绝合成旗与其他物品；
    3. 畅玩服存仓 75 张素材全部独立校准（新增参考截图 `docs/reference/screenshots/changwan/09-bag-compact.png` ～ `14-flag-dialog-no-portrait.png`，不再共用时间服模板）：独立裁切 `flag_option_text`、`npc_sprite`（畅玩服场景 NPC 为时间服 ~1.25× 缩放）、`npc_option_text` + `npc_option_rect`（开场白少 1 行高出 22 px，避免误点「跨服仓库」）、`popup_text`；
    4. 导标旗 / 管理员对话框与不可存弹框改为对话框纵列动态定位（同时校验黄字召回率 `≥ 60%` 与精确率 `≥ 65%`）并按实时位置点击，彻底解决有无 NPC 半身像时选项上下偏移 20 px 的问题；
    5. 畅玩服仓库页签使用「显示名称」大按钮模式（5×5）；「显示编号」小按钮模式暂未量坐标。
  - **存仓安全提速**（保留全部守卫、真实光标尖端定位、`tip_inside` 边距与点击后结果验真）：消除 `_park()` 重复 `settle_s`、连续点击传 `already_parked`、新增 `_click_tol`（56×56 背包格 `±14 px` 仍距四边 `≥ 14 px`；NPC / 关闭 `X` 维持 `±1 px`）、补齐 `_aim_step_move` 与 `_aim_press_after_aim`、点击后改用 `RETRY_SETTLE_S (0.06s)` + 轮询验证、达到阈值直接带已开背包进流程并复用验证后画面。
- **2026-12-11 交易执行链提速与 `PrintWindow` 缓冲复用**：
  - `aiming.py` / `clicking.py` / `hovering.py` / `reader.py` / `runner.py` / `winapi.py`：缩短瞄准与点击等待节奏（`LOCATE_WAIT_S` `0.2→0.08`、`LOCATE_GAP_S` `0.15→0.07`、`LOCATE_TRIES` `4→6`、`RETRY_SETTLE_S` `0.12→0.06`、`TRAVEL_S` `0.15→0.07`、`CLICK_SPACING_S` `0.15→0.12`、`PARK_WAIT_S` `0.25→0.10`、`VERIFY_POLL_GAP_S` `0.25→0.08`，路径插值步数 `6..10→4..6`、步间 `10..25ms→8..16ms`，数字键间隔 `30ms→20ms`）。
  - 新增短步校准 `step_move` 与 `_press_after_aim`（闭环微调直接 `move_to`，避免重复插值路径与冗余全量守卫；**最高危的“交易按钮”仍保留按压前最后一道独立整窗截屏守卫 `_aim_press`**）、`already_parked` 跳过首轮冗余停车；`tip_inside_now` 支持直接复用刚读出提示框的同一帧校验指针未漂移与光标尖端（命中即省一次 `locate()` 往返，未命中仍回退实时测量）；`_confirm_own` 移除独立中性点失焦瞄准，改为由 `click_verified` 验证重试直接省去约 2.5s；`_verify_silver` / `_wait_trade_button_enabled` / `_wait_for_window_gone` 改用 `_fast_poll()`（≤0.08s），且 `_finalize` 已确认连续 2 帧消失时标记 `_window_confirmed_gone` 跳过 `run_forever` 的重复等待。
  - `winapi.py` 新增线程局部复用的 `_PrintWindowBuffer`（`threading.local()` 复用 GDI DC、兼容位图与 DIB 缓冲），避免每帧反复申请/释放 GDI 对象与 3.3 MB 缓冲；变尺寸或截图失败时自动销毁重建。
  - **预期单笔耗时（机器自身动作，不含等待对方确认/点交易，默认 `settle_s = 0.3`，正常零重试）**：
    - 纯图标物品（1–3 件，`items`）：常规 ~3.3s（范围 **2.8–4.5s**，原 ~10–11s）；
    - 1 件悬停物品（`items`）：逐字 `glyph` 常规 ~4.0s（**3.5–5.0s**），`OCR` 常规 ~4.3s（**3.8–5.5s**，原 ~13.5–15s；实机配置仿真纯 `sleep` 已压至 `2.53s`）；
    - 3 件全悬停（`items`）：`glyph` **5.0–7.0s** / `OCR` **6.0–8.5s**（原 ~20–22s）；
    - 含召唤兽（`trade_kind="both"`）：以上再 **+1.5–2.2s**（原 +4.5s）。
    - （若确认框首击被银两框吞掉触发补点约 +1.0s；后台银两框触发右侧中转瞄准约 +1.2–1.5s。）
- **2026-12-11–12 多开资源优化、关键日志落盘与 5 窗口并发核查**：
  - **空闲等待 CPU 降载**：`ui_state._locate_title_band()` 改为 **2× 降采样灰度粗定位（`@lru_cache` 缓存模板、最多检查前 4 个候选自动排除仓库蓝色标题栏）+ 极小 ROI 全分辨率精定位 + `_band_ok()` 像素级验真**，并给全局 `_finder` 初始化加线程锁；`trade_window_present(frame, *, allow_search=True)` 优先检查上次记忆位置和默认位置；`runner._wait_for_window()` 每 0.3s 仅查已知位置，全图搜索拖动位置降频为每 `1.0s`（`_IDLE_FULL_SEARCH_INTERVAL_S`）一次（首次进入空闲立即全图搜索）。本机 12 逻辑核 5 窗口空闲并发 3 秒实测：CPU 时间由 `3.41s`（约 **1.13 核 / 9.5%**）降至 `0.64s`（约 **0.21 核 / 1.78%**），降幅 **81%**。
  - **GUI 日志行数上限 + 关键日志按天落盘**：`gui/app.py` 限制 `log_box` 最近 **1000 行**、`results` 最近 **500 行**，防止多开长挂机导致 UI 无限膨胀；`gui/controller.py` 新增 `is_key_log()` 与线程安全的 `_persist_key_log()`，交易结果/存仓/启停/失败/出错/警告/超限/中止/取消等关键日志按天自动追加写入 `logs/events/YYYYMMDD.log`（全局汇总）与 `logs/windows/<角色_hash>/events/YYYYMMDD.log`（单窗口独立），高频“等待交易窗口”与正常“已喊话”不刷盘。
  - **5 窗口并发资源与串号安全核查**：单进程多线程共享 `TemplateStore`、`Assets` 与加锁懒加载 `RapidOCR`（`_LockedTextReader`），5 窗物理内存常态约 **90–140 MB**（首次触发 OCR 后约 **130–200 MB**）；默认后台模式（`BackgroundGame`）下各窗口独立绑定 `hwnd`/`WSGAME`、线程局部 `layout._ORIGIN` / `_PW_LOCAL`、定向 `PostMessageW`、填后本窗银两读回校验与 `GoodsStore.reserve()` 原子限额，不会串号录错金额（前提是勿将多窗切到前台 `LiveGame` 模式）。
- **2026-12-10–11 定时自动喊话功能（真机验证通过，详见 [2026-12-10-auto-shout-design.md](specs/2026-12-10-auto-shout-design.md)）**：
  - 真机后台探针 `tools/bg_chat_probe.py` 实锤三项机制：① 聊天输入框固定客户区坐标（时间服 `Rect(100,802,502,21)`、畅玩服 `Rect(89,801,371,23)`，不随交易窗拖动）；② 后台 `WM_PASTE`/`Ctrl+V`/`Ctrl+A` 无效，且对聊天框发鼠标左键会把被遮挡窗口弹到最上层；③ 不发 `WM_ACTIVATEAPP`、不点击，直接对 `WSGAME` 子窗口按需 `VK_END`+`VK_BACK` 清空 + 逐字 `WM_CHAR` + `VK_RETURN` 可静默发中文且不抢焦点、不弹窗、不碰剪贴板。
  - 实现 `mhxy_trade/shout.py`（`ShoutScheduler`、`normalize_shout_text`、`has_chat_text`）、`layout.chat_input_rect()`、`config` 喊话字段、`winapi` 前后台双通道原语（后台静默 `WM_CHAR`/`VK_RETURN`，前台瞄准点击+加锁剪贴板粘贴恢复）、`TradeRunner.run_forever(on_idle=...)` 非交易空闲间隙调度（启动立刻首喊，后续 `设定间隔 + 3～5 秒随机抖动`，发前与回车前复查无交易窗口）。
  - **按账号独立喊话内容**：`settings.json` 新增 `window_shout_texts`（按 `区服|角色名[ID]` 独立保存），“运行”页按窗口独立配置定时喊话开关与间隔，左侧边栏“喊话文本”随选中账号自动切换并显示当前账号归属，成交刷新不再覆盖手改内容，提供“重生成”按钮；多账号后台真机实测通过。
- **2026-12-10 安全审查与缺陷加固（详见 [security-audit-2026-12-10.md](security-audit-2026-12-10.md)）**：完成全仓库 6 阶段高→低优先级修复：① 提交前对方交易快照复核（防撤单重发调包 `OFFER_CHANGED`）+ 己方物品/召唤兽格全空校验（`OWN_ITEMS_NOT_EMPTY` / `OWN_SUMMONS_NOT_EMPTY`）；② 运行中每笔动态读取最新 `active_price_book()`、原子编辑 `replace_item()`、锁内 `reset_collected()`、`match_of()` 优先启用项；③ 逐字像素模板非标点 `_MAX_DIST` 收紧至 `3`、`_TEXT_X = 120` 对齐且仅按最后一行算起点、`textread` 修复数字后句点归一化；④ 点交易后连续 2 帧确认窗口关闭防单帧黑屏误记账、同区服多窗口限额在途预占 `reserve/release`、急停热键重启修复、“全部开始”先保存当前窗口配置、关窗等待线程释放键鼠；⑤ 自动存仓停车点与交易窗偏移解耦（`STORAGE_PARK_POINT`）、到仓 >3s 补按 F9、回程滤除黑屏且连续 2 帧确认、仓库翻页环绕前页、存物前校验仓库双旗、0 存入防死循环与自定义阈值生效；⑥ WinAPI 权限拒绝准确报 `ElevationMismatch`、GDI 句柄释放、输入循环逐次校验前台与 `try/finally` 释放按键、`_MAX_SPLIT_DEPTH = 6`、内存日志 2000 条上限与跨服标题防呆。
- **2026-12-09–10 畅玩服 + 真后台里程碑**：
  - 畅玩服**数字字模**（`data_changwan/glyphs/qty` 与 `silver` 0–9 全齐，且两框字体 100% 逐像素一致）、**交易窗口拖动动态定位**（含贴边平移与 1–4 px 抗锯齿微漂容差）、**OCR 悬停读取**（`RapidOCR(use_text_det=False, use_angle_cls=False)` 与逗号归一化）均已真机跑通；
  - 2026-12-09 22:27 / 22:41 畅玩服全自动成交多笔（`50000` 银两，`制造指南书 · 种类 爪刺，等级 90`）；
  - **2026-12-10 09:50 真后台被遮挡全自动成交闭环通过**：`12007422` 叠放在 `12690565` 下方，通过 `BackgroundGame._ensure_bg_active` 发送 `PostMessageW(WSGAME, WM_ACTIVATEAPP, 1, 0)`，**不抢前台焦点、不改变遮挡顺序**，完整跑通检测交易窗 → 图标识别 → 悬停 OCR → 己方银两框 I 形光标（2 步命中）→ 输入 50000 → 中性点失焦 → 己方确认框 → 点交易成交（`095006-a.json`，50000 银两）及超时后台取消（`095454-a.json`）。
- **真机已通过**：观察 / 填价 / 全自动三档各成交一笔（2026-12-01，总价 500）；单个物品 + 单个召唤兽的交易能成交（2026-12-02，用户确认）。
- **点击**：游戏自绘光标尖端相对系统指针有随机偏移，游戏按尖端判定。每次点击前量出尖端、校正后再按下（第 3 节）。旧盲点击方案已删除（`ad14e25`）。
- **悬停**：读取和 `enroll variant` 都瞄准悬停（`hovering.read_hover`）；读完提示框再量一次尖端确认没离开这一格。2026-12-02 的真机日志里每次都命中（`aim.jsonl` 的“悬停：…”行，`hit: true`）。
- **悬停变体不再逐个采集**：价格表 / 货物清单的“变体”列直接写提示框里的文字（`否定信仰`、`火·魔力`），程序两种识别方式任选：
  - **OCR**（`textread.py`，rapidocr）：3/4/5 倍各读一次，至少两次读到同一个变体且没有一次读成别的变体才认；
  - **逐字像素模板**（`glyphtext.py`）：提示框最后一行按 14 像素字宽切格，每个字与字模库逐像素比对，一个字只采一次、全局共用。如意丹的“火”字 OCR 读不出，用它。
  - 认不出都是“未知”，整笔拒绝，不会读错成别的字。
- **图形界面 + exe**（2026-12-03 初版，2026-12-06 扩展）：`python -m mhxy_trade.gui` 或 `dist/收货助手/收货助手.exe`（`python tools/build_exe.py` 构建，清单要求管理员）。
  - **货物页与 Excel 维护**（2026-12-06 新增，**未真机 / 新版 exe 验证**）：新增 `货物分类`、`货物别名`、`是否按分类名输出文本`、`是否收购` 四个字段（兼容旧 `goods.json`）；表格以 2 级分类树展示，支持对整个分类或单个货物勾选收购（`☑` / `⊟` / `☐`）及“全选 / 全不选”；支持 `.xlsx` 导入（全量校验通过后覆盖替换，空 `已收数量` 保留原值）与导出；启动运行和 `run` 只检查并收已勾选的货物（`active_price_book()`），未勾选的一律拒收（`DISABLED`）。
  - **左下角喊话文本**（2026-12-06 新增，**未真机验证**）：侧边栏左下角自动根据已勾选货物生成可编辑、可一键复制的喊话文本（默认前缀 `#Y天台收`，存 `settings.json`，如 `#Y天台收货物1别名=====3W 货物别名2=====4W`）；勾选“按分类名输出文本”的同分类货物只输出一次分类名（同价输出单价、不同价输出区间如 `3W-5W`）。
  - 采集图标 / 名称 / 字模：默认“自动”，程序自己找该采集的那一格（一个物品只采一次，所有变体共用）；找不到或有多个候选会报错，不猜；也可手动指定第几格。
  - 运行页：选模式、单笔上限、银两框位数、**交易品类**（只交易物品 / 只交易召唤兽 / 物品和召唤兽，默认后者，存 `settings.json`）、开始 / 停止；日志页看记录。
    - 只物品：不碰召唤兽页；只召唤兽：直接切到召唤兽页读完再切回物品页；未读取的一类不进读取结果、不算钱。
- **累计收购数量**（`goods.py`）：已收 ≥ 目标就整笔拒绝（`QUOTA_FULL`）；未满但会超出就整笔收下，之后不再收；只有真正成交才累计，观察 / 填价档不计；存在 `goods.json`，重启接着算。
- **数据目录跟着启动位置走**：exe 用 exe 旁边的 `data/`，源码运行用当前目录的 `data/`。**两边的模板库是分开的**，见 next-session 3.6c。
- **存仓功能**（2026-12-05 设计，2026-12-06 实现）：背包占用 ≥17 格时，用两面导标旗去仓库、把除旗以外的物品全部右键存仓、再飞回收货点。设计：[2026-12-05-storage-design.md](specs/2026-12-05-storage-design.md)；计划：[plans/2026-12-05-storage.md](plans/2026-12-05-storage.md)。**代码任务 1–10 已完成，手动 `store` 真机完整闭环已两次跑通（2026-12-06 14:32 存入 16 件并跳过 2 件不可存；14:35 存入 18 件并满页翻到第 2 页后关闭仓库、飞回收货点）**；打包 exe 尚未重新构建（`dist/收货助手/收货助手.exe` 仍是 2026-12-05 旧版）。截图和已量坐标见第 1b 节。
- **畅玩服兼容（交易与后台存仓双闭环均已真机通过）**：阶段一新增零输入无损采集工具 `tools/capture_changwan.py`（含 7 项测试 `tests/test_capture_changwan.py`），完成交易与存仓 1036×831 无损参考图采集（`docs/reference/screenshots/changwan/01..14`）及全量逐像素坐标测量。阶段二实现 `mhxy_trade/server.py` 客户端上下文、`Config.server`、两服交易与存仓独立素材（存仓 75 张全独立，支持横/竖版背包、4 色单点导标旗、1.25× NPC、动态对话定位）、数字条纹去底、提示框灰色边框、界面“时间服 / 畅玩服”切换与“采集数字字模”入口。2026-12-09–10 畅玩服真后台交易闭环通过，**2026-12-12 畅玩服真后台自动存仓完整闭环（含 3 次翻页、不可存弹框跳过与回程，全程 45 秒）真机通过**。
- **真后台 + 单助手多窗口 + 按区服分清单（2026-12-07 晚进行中，Step 1–5 已完成，停在 Step 6 真机复核）**：两轮真机后台探测（`tools/bg_probe.py`）已证实 `MHXYMainFrame` 后台 `PrintWindow` 实时截图与 `WSGAME` 子窗口 `PostMessage` 后台点击、自绘光标、银两输入、`Alt+E` 全部可用；后台引擎（`BackgroundGame`）、按区服分清单（`ServerGoodsManager` + 线程安全 `TemplateStore`）、多窗口并发 `Controller`、界面改造（区服栏、左侧窗口列表 + 右侧独立控制区、`bg_mode`、日志过滤、`GoodDialog` 后台采集）与命令行 `--background/--hwnd` 均已实现并通过单测；全量 977 个测试通过、`--selftest` 全部通过，详见第 1d 节与 [next-session.md](next-session.md)。

## 1a. 两个数据目录（2026-12-04 实测状态）

数据目录跟着启动位置走，所以现在有两份，**互不相通**：

| 目录 | 内容 | 谁在用 |
|---|---|---|
| 项目根 `data/` | 模板库：icons 5 种（飞行符、包子、魔兽要诀、超级金柳露、如意丹）、summons 3 只、glyphs 的 qty 与 silver 各 0-9；`price.csv`（GBK，Excel 存的）；旧的 `enroll variant` 提示框截图 | 命令行 `run --config config.toml`、源码运行的界面 |
| `dist/收货助手/data/` | `goods.json`（用户在界面里录了：魔兽要诀 / 悬停 / OCR / 变体“神佑复生” / 单价 50000 / 目标 10）、icons、index.json、`price.csv`；`glyphs/` 于 2026-12-04 从项目根拷入并在 index.json 登记（qty、silver 各 0-9），`_all_gaps` 已通过 | 打包 exe |

- 用户在 exe 里录的魔兽要诀那一行是合法的（名称、模式、变体、单价、目标都通过校验），采集图标也成功了。
- 在 exe 里点“开始运行”曾报“缺少 qty 字模 0-9、缺少 silver 字模 0-9”：该目录原本没有数字字模。2026-12-04 已把项目根的 `glyphs/` 拷进去并在 `index.json` 登记。2026-12-08 起界面货物页有“采集数字字模”按钮（`DigitsDialog`）：可自动点进己方银两框、清空并输入 `1234567890` 一次录全 0–9，也可读取对方数量框里显示的数字；畅玩服 `data_changwan/` 这种全新数据目录不再需要手工拷贝字模。

## 1b. 存仓功能（2026-12-05 设计，2026-12-06 实现完成，真机验收进行中）

用户需求：自动收货时背包会被收到的物品填满；背包占用 **≥17 格**时，人物用导标旗去仓库，把除两面导标旗以外的物品全部右键存进仓库，再用第二面旗回到收货点继续收货。

- 设计已被用户批准：[2026-12-05-storage-design.md](specs/2026-12-05-storage-design.md)。选的是**方案二**：先做图形界面“立即存仓”按钮 / `store` 子命令，真机跑通后再挂到自动交易成交后。
- **实现计划已写**：[plans/2026-12-05-storage.md](plans/2026-12-05-storage.md)（2026-12-06 写完，11 个任务，TDD）。用户明确说“计划写完直接开始写代码，不要用子代理”。
- **已实现（任务 1–10，2026-12-06）**：右键/按键原语（`winapi.right_press`、`tap_keys`）、布局与素材（`storage_layout.py`、`storage_assets.py`、`tools/make_storage_assets.py`，生成 70 张模板）、识别（`storage_ui.py`）、流程与失败分支（`storage.py`）、日志（`storage_log.py`）、命令行 `store`、界面“立即存仓”按钮、自动模式成交后触发（`Config.storage_threshold`，默认 17，0 关闭；界面勾选框“背包满了自动存仓（≥17 格）”）。
- **任务 11（真机验收）进行中**：模拟测试全部通过。第一次真机（07:48，只跑到“数背包”就停了）意外验证了两件事：**空背包格模板可用**——诊断图里 4 个空格（含右下角带花纹的第 20 格）与暂定模板逐像素相等；**背包窗口位置不固定**（已按标题定位修复，见上）。之后的三次尝试与修复见下面几条，下一步是传送后找管理员与完整流程。
- 用户补充的机制（已写进设计第 2 节）：仓库最多 25 页，当前只开了 3 页；页号是 25 个序号、一行 10 个，点序号切换；**收货点不固定**，仓库地点固定，用导标旗飞；Alt+E 开关背包；每次传送完按一次 F9；右键一次即存入；有些物品弹“不能帮你保存这样东西”。
- **2026-12-06 第一次真机跑 `store`，失败并已修复**：`BAG_NOT_OPENED`。诊断图里背包其实是开着的，但**背包窗口被拖动过，比参考截图高了 16 像素**（标题在 (489,279)，参考是 (489,295)，x 不变；全图其它静态 UI 逐像素一致）。原实现所有格子/标题/页号坐标都是参考截图的绝对坐标。现在改为：**用标题模板在全图定位窗口，格子、页号坐标都按标题位置平移**（`storage_ui.bag_window_pos` / `warehouse_window_pos`，`storage_layout` 的 rect 函数接受标题位置）；同一帧的诊断图验证：20 格全部认得（16 占用、4 空）、两面旗都命中、无 `unknown`。同一趟还修了窗口枚举：游戏进程的 0×0 客户区辅助窗口过去会在 `EnumWindows` 回调里抛异常（ctypes 打印 “Exception ignored” 且枚举提前结束），现在跳过它继续枚举。
- **2026-12-06 修复后真机复跑通过（任务 11 第 1 步）**：`python -m mhxy_trade store --config config.toml` 输出“不需要存仓：背包占用 16 格，少于 17 格。”，无 ctypes 报错；背包被程序正常打开、计数、关闭。
- **2026-12-06 08:18 真机第二次尝试（背包 17 格）**：背包计数、右键第 1 格导标旗、导标旗对话框都成功；点在“送我去那里”上时失败 `FLAG_OPTION_FAILED`。原因：**鼠标移到选项上后游戏把整行背景高亮**（实测 (16,28,32)→(70,92,102)），选项文字的黄字不动、但游戏光标图标盖住约 10%；原 `flag_dialog_present` 用整块区域逐像素相等，于是守卫认为对话框不在，瞄准在移动后拒绝截图（`aim.jsonl` 里 `outcome: REFUSED`），**没有按下**。已改为：**导标旗 / NPC 对话框的在场判定只比黄色字模像素**（参考字模的纯黄像素至少 60% 仍在原位；实测悬停后 90%、光标最坏位置 81%），背景高亮不再影响判定。`popup_present` 暂未改（弹框文字是白色，还没遇到悬停问题）。
- **2026-12-06 08:38 真机第三次尝试（背包 17 格）**：传送**成功**（08:38:13 点“送我去那里”，诊断图背景与仓库落地场景逐像素一致），但 20 秒后 `TELEPORT_TIMEOUT`。原因：**传送后背包窗口不会自动关闭**（与设计第 2 节用户口述的“换场景会关掉”不符），开着的背包正好盖住仓库管理员（NPC 在 (410,339)–(494,448)，背包窗口约 x 245–766、y 261–594），`find_npc` 找不到。已改为 `StorageRunner._arrive_at_warehouse`：传送等待期间**只要看到背包就按 Alt+E 关掉**；如果在加载画面里按下的 Alt+E 被游戏吞掉，会重试（中间确认背包是否消失），直到管理员模板出现或 20 秒超时。模拟里新增“传送后背包仍开着”的假世界，真机行为已覆盖。
- **2026-12-06 12:44 真机第四次尝试（背包 17 格）**：传送后自动关背包、找到管理员（关背包后不先按 F9 也能找到）、按 F9、鼠标移到仓库管理员 (452,393) **全部通过**，但没有按下，报 `NPC_NOT_FOUND`（`UNEXPECTED_SCREEN`，`aim.jsonl` 里 `仓库管理员` 为 `steps: 0, outcome: REFUSED`）。原因：**鼠标悬停在仓库管理员上时，人物本体整体变亮（约 +30 RGB）、脚下“仓库管理员”名字从黄色变红、27×27 游戏光标也盖在身上**，且周围玩家名字/摆摊泡泡会飘进 84×109 框边缘；原 `find_npc` 用整块 `TM_SQDIFF_NORMED`（阈值 0.10），悬停后升到 0.1114，`_screen_is("warehouse_scene")` 守卫拒拍导致瞄准第 0 步退出。同时确认光标在 NPC 上仍保持蓝色箭头（匹配分 0.0337）。已改为：**只取 NPC 人物本体 50×75 子区域（`NPC_BODY_IN_SPRITE = Rect(18, 13, 50, 75)`）做 `TM_CCOEFF_NORMED`（阈值 `NPC_CORR_MIN = 0.55`，对亮度增益不变）**——实测原图 1.00、真机悬停+光标（`124402`）0.78（光标移到最坏中心 0.67）、身后盖满摆摊泡泡（`074755`）0.75；所有非 NPC 图与次佳匹配均 ≤ 0.38。模拟新增 `hover_highlights_npc=True` 覆盖。
- **2026-12-06 13:02 真机按键未开背包（已加固）**：用户通过键盘快捷键（Alt+Tab）切回游戏窗口后，连续两次 `BAG_NOT_OPENED`（`130226`、`130247`，且终端因 `format_storage_outcome` 只打印了截图路径而漏了中文原因）。排查发现三处问题已一并修复：① `winapi._key` 原来把硬件扫描码 `wScan` 填 0，且 `tap_keys` 在 Alt 按下与 E 按下、E 抬起与 Alt 抬起之间为 0 ms 间隔，现已用 `MapVirtualKeyW` 填真实扫描码并在组合键之间加 30 ms 间隔（按住 60 ms）；② `_ensure_bag` 补上设计文档要求的“首次没开再按一次”（每次等 2.5 秒，共两次）；③ `format_storage_outcome` 在仅有截图路径时保留中文失败原因。若快捷键切窗口后仍偶发打不开，再验证一次“鼠标点游戏画面切到最前”对照排查。
- **2026-12-06 13:28 真机第五次尝试（一路打通到仓库存物与弹框跳过！）**：数背包(17) → 导标旗传送 → 关背包 → 找管理员 → F9 → 点管理员 → 点“我要进行仓库操作” → 开仓库选第 1 页 → **右键第 3 格存入成功** → **右键第 4 格弹出“不能保存”并点击弹框正文关掉跳过**，全部通过！随后扫描第 5 格前报 `UNKNOWN_SLOT`（“仓库右侧背包有格子判不准”，截图 `logs/diag/storage-20261206-132850.png`）。原因：**第 4 格被右键并跳过后，格子外留下一圈黄色发光选中框，外光晕越过分隔线渗入相邻格子边缘 4 像素**（第 3 格刚清空，右边缘 `rel_x 46..49` 被渗红，落在原 `46×46` 内缩 2 像素的 `slot_inner` 里，有 92 个非底色像素导致既不逐像素等于空格也不够 200 阈值 → `unknown`）；实测选中框自身内侧光晕宽 6 像素（`rel 0..5` / `44..49`）。修复：把 `slot_inner` 改为内缩 6 像素的 **`38×38`**（`SLOT_INNER_OFFSET=6, SLOT_INNER_SIZE=38`，`rel 6..43`），同时避开相邻格 4 像素外光晕与本格 6 像素内光晕；实测所有参考图与真机图无 `unknown`，全部占用格非底色像素 ≥ 589（远高于阈值 200），`132850` 全部 40 格（仓库 8 占 12 空、背包 16 占 4 空）精确识别。
- **2026-12-06 14:18 真机第六次尝试（13 件全部存入、2 件跳过、翻页成功；发现仓库内不能右键用旗，已修复）**：全程零误点把全部 13 件可存物品存入第 1 页、跳过第 4/9 格两件不可存物品；第 19 格存入后第 1 页正好 20/20，程序多翻了一次到第 2 页，随后在仓库窗口还开着时右键第 2 格回程导标旗——**实测仓库窗口内右键任何物品（包括导标旗）都会直接存进仓库，不会弹出传送对话框**，结果把第 2 根导标旗存进第 2 页，接着重试点击空掉的第 2 格报 `FLAG_DIALOG_TIMEOUT`。已修复三处：① `_store_items` 在满页翻页前先检查后面还有没有待存的占用格，没有就不再多余翻页；② 存完后先点仓库右上角关闭 X（`warehouse_close_rect`，相对标题偏移 `(295, -1)` 尺寸 `18×16`，参考中心 `(808, 269)`）关掉仓库，再 `Alt+E` 打开单独背包，校验第 2 格回程导标旗后在单独背包里右键使用；③ `_return_to_trade_spot` 同样在回程传送等待期间检测到背包开着就按 `Alt+E` 关掉（防止开着的背包既盖住管理员误判传送已完成，又在回收货点后触发 `WINDOWS_STILL_OPEN`）。假世界 `ScriptedStorageWorld` 已改为真机行为（仓库内右键 0/1 格直接存进仓库）。

- **2026-12-06 14:32 & 14:35 真机完整闭环连续两次通过！**：
  - 14:32–14:34：满背包 20 格 → 飞仓库 → 存入 16 件（跳过第 4、9 格两件不可存） → 关仓库 → 开背包用回程旗 → 飞回收货点并关背包按 F9，完成。
  - 14:35–14:37：满背包 20 格 → 飞仓库 → 第 1 页存满 16 件后**自动翻到第 2 页**存入最后 2 件（共 18 件） → 关仓库 → 开背包用回程旗 → 飞回收货点，完成。

- **2026-12-06 15:09 源码界面全自动联测发现并修复“旧像素签名覆盖 OCR”缺陷**：放“神佑复生 + 否定信仰 + 超级金柳露”（应 70000）实付 60000（两本兽决都算成否定信仰 10000）。根因：`data/index.json` 的旧版 `variants.魔兽要诀.否定信仰` 里当年误录进了“神佑复生”的提示框像素签名，而 `reader._name_by_text` 仅在旧签名未命中时才走 OCR，导致用户明明在界面选了“悬停 · OCR”，却被隐藏的旧像素签名抢先误判成“否定信仰”。已修复：`reader._name_by_text` 在 `goods` 指定了 `ocr` / `glyph` 时一律以指定方式为准、不再被旧像素签名覆盖，并清除了 `data/index.json` 中错录的旧版魔兽要诀像素签名。同时确认：14:58 启动与 15:09 交易后的自动存仓检查均已正常触发（16 格跳过）。
- **2026-12-06 15:42 真机发现并修复“相邻零间隔数字（如 `02`）读回 unreadable”缺陷**：输入 `70200`（以及 15:08 的 `60200`）时银两校验失败报 `unreadable`。根因：银两框里 `0`（宽 7 px）与 `2`（宽 8 px）紧挨着没有空白分隔列（合成 11×15 一段），原 `digits._parse_span` 的谷底切分总是丢弃切分列 `cut`，把 `2` 左下角第 1 列切掉导致匹配失败。已修复：`_parse_span` 先尝试不丢列的紧贴切分（左侧精确匹配一个已知字模 + 递归解析右侧，仍要求唯一解），失败再走原谷底切分；实测全部 100 组 `00..99` 紧贴数字和两张真机诊断图（`150817` 读回 `60200`、`154210` 读回 `70200`）全部精确识别。

- **2026-12-06 15:48 全自动收货 + 自动存仓真机闭环首次跑通！**：15:47 启动检查（16 格跳过）→ 15:48 成交 70200（神佑复生 + 否定信仰 + 超级金柳露 + 大海龟）→ 15:48:36 自动触发存仓（19 格）→ 飞仓库存 14 件满第 1 页 → 自动翻第 2 页再存 3 件（共 17 件）→ 关仓库、开背包用回程旗、飞回收货点恢复等待交易。
- **2026-12-06 15:53 如意丹真机识别修复与 16:12 排查**：两处原因导致 15:51/15:53 如意丹判“未知”：① `goods.json` 里如意丹仍设为 OCR（OCR 漏读“火”字：`['五行属性魔力', '五行：属性魔力', '五行：属性：魔力']`），应切为逐字像素（`glyph`）；② `glyphtext._MARGIN = 20` 过大——实测 `：`（11 像素）和 `，`（16 像素）之间距离仅 17 像素，导致即使 0 像素精确命中也被判成 `?`。已把 `_MARGIN` 改为 `10`（同字 0–1 像素、`：` 与 `，` 17 像素、汉字间 ≥ 38 像素），并从真机提示框 `155354-a-tooltip0.png` 录入了“五行：火，属性：魔力” 9 个字模。16:12 再次失败经离线复核：`logs/20261206/161200-a-tooltip0.png` 用当前新代码已可精确读出 `['五行：火，属性：魔力']` 并命中变体，实机失败系运行中的旧 GUI 进程未重启（仍用内存里旧 `_MARGIN = 20`），待下个会话重启界面复测确认。

**截图**：用户提供 9 张，已从临时目录存到 `docs/reference/screenshots/`（未提交），全部是 1036×831 客户区原图：
`storage-01-bag-open`（背包满、收货点）、`storage-02-flag-dialog`、`storage-03-warehouse-open`（仓库第 1 页）、`storage-04-warehouse-npc`（落地后未点 NPC）、`storage-04-npc-crop`（84×109 NPC 裁图）、`storage-05-npc-dialog`、`storage-06-popup`、`storage-07-trade-spot-returned`、`storage-08-warehouse-page2`。

**已从截图上量的坐标（2026-12-05）**：

| 项 | 实测值 |
|---|---|
| 格子排列 | **5 列 × 4 行**（设计文档原来按口述写的“4 列 × 5 行”是错的，已改正） |
| 单独打开的背包（storage-01） | 格内左上 x = 504, 554, 605, 656, 707；y = 349, 399, 450, 501；格内约 50×50，间距 51 |
| 仓库窗口左侧仓库格（storage-03/08） | x = 239, 289, 340, 391, 442；y = 347, 397, 448, 499；格内约 49–50×50 |
| 仓库窗口右侧背包格 | x = 545, 595, 646, 697, 748；y = 347, 397, 448, 499（比单独背包**右移 41、上移 2**，位置不同，不能共用常量） |
| 空格底色 | **BGR (218,177,185)**；仓库空格内是纯色 |
| 占用判定 | 从格内偏移 6 取 38×38（避开相邻选中框 4 px 外光晕与本格 6 px 内光晕），数非底色像素：普通空格 0，占用格 ≥ 589，阈值取 200 能分开 |
| 四角花纹 | 四个角的格子即使空着也有 410–472 个非底色像素（固定的边角花纹），会被阈值误判成“占用”。**做法：按 20 个格子位置各裁一个空格模板（从 storage-08 第 2 页裁），逐格精确比对** |
| 页号按钮（第 1 行） | 前 3 个框约 x 240–259 / 261–279 / 281–299，y 556–577（约 20×22，间距约 21）；选中态与未选中态的**纯色条纹**（按钮内 x+12、y+6 取 4×10）不同：选中 RGB (17,32,69)，未选中 (60,86,137)，精确匹配；按钮上的数字不参与判定 |
| 页号行第 2、3 行 | **还没量**：25 页是 25 个序号、一行 10 个；第 2、3 行的行距等 `storage-09` |
| 对话框外框 | 导标旗 / NPC / 弹框共用同一外框：**x 182..867，y 422..639**（686×218）；右上角关闭 X 中心约 **(851,434)** |
| 导标旗对话框（storage-02） | 选项“送我去那里”文字像素范围 **x 210..288，y 465..480**（点击矩形取 (205,463,110,20)）；问题行随旗子坐标变化，**不能用来识别**，用选项文字识别 |
| NPC 对话框（storage-05） | 选项“我要进行仓库操作”文字 **x 210..336，y 509..524**（点击矩形取 (205,505,150,24)） |
| 弹框（storage-06） | 文字“不能帮你保存这样东西。”**x 201..360，y 435..450**；关闭 X 同右上角 (851,434) |
| 仓库窗口关闭 X | 相对仓库标题 `(504,262)` 偏移 `(295,-1)`、矩形 `(799,261,18,16)`，中心 **(808,269)**（`storage-03`/`08`/`141952` 一致） |
| 窗口标题模板 | 单独背包标题“道具行囊”在 **x 489..544，y 295..307**；仓库标题“仓库”在 **x 504..531，y 262..275**；两者都是静态像素，可做窗口在场判定 |
| NPC 定位 | `npc_sprite`（84×109）在 storage-04 位于左上 **(410,339)**、中心 **(452,393)**；`find_npc` 取其人物本体子区域 `Rect(18,13,50,75)` 做 `TM_CCOEFF_NORMED`（阈值 `NPC_CORR_MIN = 0.55`）：原图 1.00、真机悬停+光标 0.78（最坏光标 0.67）、摆摊泡泡遮边 0.75、非 NPC/次佳 ≤ 0.38 |
| 两面导标旗 | **第 1、2 格不是同一个图标**：第 1 格是蓝紫色旗，第 2 格是绿黄色旗（storage-01/08 都如此）。**要裁两个模板**，不能用一个模板验两格（设计文档第 6.6 节写的“从第 1 格裁一个 52×52”不够）。**同一面旗在仓库右侧背包格里的画法比单独背包格左移 2 像素**，所以两套格子各裁一套（共 4 张） |

**还缺的素材 / 待验证**：

- `storage-09-warehouse-pages.png`：仓库开到 4 页以上时的页号行，用来量第 2、3 行行距。只影响“真机使用第 4 页以后”，当前 3 页的开发与验收不受影响。
- **空背包格参考图已不需要**：2026-12-06 的诊断图里 4 个空格（含右下角花纹格）与暂定模板（仓库空格的副本）逐像素相等。
- **两面旗要两个图标模板**：第 1 格蓝紫旗、第 2 格绿黄旗；设计文档原先的“单个导标旗模板”已改成两个。
- 背包在“单独打开”和“仓库窗口内”两处的位置已确认不同，必须两套坐标。

## 1c. 畅玩服兼容（2026-12-07 阶段一、二完成；2026-12-08 补界面数字字模入口；待真机验收）

**用户确认的游戏机制与产品决策**：
1. 除**交易界面、背包界面、仓库界面**外，其余全部与时间服一致（自绘鼠标箭头与 I 形光标、物品悬停提示框、导标旗对话框“送我去那里”、仓库管理员 NPC 外观与对话框“我要进行仓库操作”、不可存弹框“不能帮你保存这样东西。”）。已在全部 8 张无损原图上用时间服 `SpriteFinder` 验证通过（匹配分 0.0198–0.0476，远低于阈值 0.10）。
2. ~~畅玩服交易窗口位置固定，无法拖动~~ **【2026-12-09 真机作废】交易窗口能拖动**（用户确认；详见本节末尾“交易窗口可拖动”一条，程序已改为按标题栏动态定位）。
3. 存仓导标旗依然固定放在背包 **第 1、2 格**；仓库页签面板**默认展开**；最多 **5 行 × 5 列 = 25 个仓库**；页签按钮上的**绿色文字代表该仓库已满**。
4. 货物清单与模板库**完全独立**（时间服继续用 `data/`，畅玩服用 `data_changwan/`）；在界面“运行”页提供“时间服 / 畅玩服”切换按钮，同时保留配置项 `server = "time" | "changwan"`。

**已采集的无损原图（`docs/reference/screenshots/changwan/`，全部 `1036×831` PNG，未提交）**：
`01-trade-empty.png`、`02-trade-other-confirmed.png`、`03-trade-both-confirmed.png`、`04-trade-summons.png`、`05-trade-tooltip.png`、`06-bag-open.png`、`07-warehouse-open.png`、`08-warehouse-empty-page.png`。

**畅玩服交易界面实测坐标（`1036×831` 客户区，原点 `(0,0)`）**：

| 控件 / 区域 | 实测值（客户端坐标） | 说明与关键差异 |
|---|---|---|
| 对话框外框 | `(251, 261, 534, 362)` | x 251..784，y 261..622 |
| 标题栏 `title_band` | `(255, 262, 526, 26)` | 避开圆角，01–05 逐像素全等 |
| 停车点 `park_point` | `(900, 540)` | 与时间服相同，对话框右侧 116 px、距四边 >100 px |
| 中性失焦条 `neutral_rect` | `(530, 610, 100, 11)` | 按钮下方、底边上方，01–05 全等 |
| 物品格 `slot_rect` | `56×56`，x=`(264, 324, 384)`，y=`336`（己）/ `526`（对） | 间距 60，6 个空格逐像素全等 |
| 数量框 `qty_rect` | 内缩 `50×22`，x=`(267, 327, 387)`，y=`397`（己）/ `587`（对） | 外框 56×24 四角圆角渐变伸入 8 px；内缩后经 `digits._MARGIN_X=5,_MARGIN_Y=1` 零噪点，02 干净切出 11×4“1” |
| 己方银两框 `silver_rect("own")` | `(369, 301, 108, 22)` | 纯色底 `[177,184,200]`，03 干净切出 11×7“5”和“0” |
| 对方银两框 `silver_rect("other")` | `(369, 495, 108, 22)` | **半透明透出 1 px 水平双色条纹 `[47,55,78]` / `[51,62,87]`**：`digits.py` 需按奇偶行双背景去底并归一化，实测后 02 对方“0”与 03 己方“0”掩码逐像素全等；畅玩服数字字体与时间服不同，需独立录入 |
| 确认勾选框 `checkbox_rect` | `20×20`：物品己 `(455,337)` / 对 `(455,527)`；召唤兽己 `(489,302)` / 对 `(489,492)` | **物品页在偶行(336/526)、召唤兽页在奇行(301/491)**，外圈 22×22 圆角差 20 px；内缩 1 px 取 `20×20` 后双视图、双边选中态 100% 逐像素全等 |
| 召唤兽行 `summon_row_rect` | x=`266`, w=`212`, h=`24`；y 己 `(336,368,400)` / 对 `(522,554,586)` | 均为偶行，5 个空行全等；04 对方第 0 行文字在 x 273..304、y 527..541 |
| 视图页签 `tab_rect` | 物品 `(535, 299, 94, 26)`、召唤兽 `(633, 299, 94, 26)` | 尺寸 94×26 |
| 交易 / 取消按钮 | 交易 `(532, 584, 94, 26)`、取消 `(638, 584, 94, 26)` | 尺寸 94×26 |
| 视图探针 `view_probe_rect` | 物品 `(450, 552, 32, 28)`、召唤兽 `(484, 518, 32, 28)` | 01/02/03/05 全等、与 04 不同，避开格子与提示框 |
| 悬停提示框 `tooltip` | 05 实测 `Rect(115, 599, 341, 210)`；搜索框 `_clamped(slot_x - 180, 582, slot_x + 240, 820)` | **两项关键差异**：① 边框为 `RGB(187,187,187)`（`tooltip._FRAME_MIN_CHANNEL` 需降至 `180`，已验证时间服 01–09 零误报全命中）；② 画在对方物品格**下方**，搜索底边截在 `820` 避开 `y=824` 聊天栏白边，`TEXT_COLUMN_X=120` 不变 |

**畅玩服背包与仓库实测坐标（`1036×831` 客户区）**：

| 控件 / 区域 | 实测值 | 说明与验证结果 |
|---|---|---|
| 格子规格与底色 | 5 列 × 4 行，`SLOT_PITCH = 55`，`SLOT_SIZE = 56`，内缩 6 px 取 `44×44` | 空格底色 **`EMPTY_BG_RGB = (177, 185, 224)`**；空四角非底色像素 ≤10，所有占用格 ≥826，阈值 `200` 区分度 >20 倍；06 单独背包空格与 07 仓库右侧背包、08 仓库空页逐像素全等 |
| 导标旗图标 | `ICON_INTERIOR = Rect(6, 6, 44, 44)` | 第 1、2 格在单独背包（06）与仓库右侧背包（07）中 **0 像素偏移、逐像素全等** |
| 单独背包标题与网格 | 标题 `Rect(485, 254, 66, 20)`；网格原点 `(500, 326)`（相对标题 `(15, 72)`） | 标题带上下蓝色边距以防误匹配仓库右侧暗底小标题（06 为 0.0000，07/08 为 0.0914 且被 `region_matches` 拒绝） |
| 仓库标题与网格、关闭 X | 标题 `Rect(504, 182, 30, 14)`；左仓原点 `(210, 284)`（相对 `(-294, 102)`）；右背原点 `(549, 284)`（相对 `(45, 102)`）；关闭 X `Rect(827, 181, 18, 17)`（相对 `(323, -1)`） | 07/08 标题精确匹配 0.0000，其余帧 ≥0.234 |
| 仓库页签按钮（25 页） | 5 列 × 5 行（`PAGE_BUTTON_VERIFIED_MAX = 25`）；按钮 `114×26`；第 1 页左上 `(221, 566)`（相对标题 `(-283, 384)`）；列距 `115`、行距 `27` | 选中/未选中背景条取按钮内偏移 `(8, 8, 4, 10)`（避开居中文字，不受绿字满仓影响）；实测 07/08 全部 7 个已有页签（含绿字“仓库4”与第 2 行“仓库6/7”）100% 精确识别，8–25 页零误报 |

**阶段二实现（2026-12-08 完成，全部单测通过）**：

- **服务器上下文**：新增 `mhxy_trade/server.py`（`Server` / `SERVERS` / `SERVER_LABELS`、`get_server` / `set_server` / `use_server` / `resolve_server`、`data_dir_for`）。时间服数据目录 `data/`，畅玩服 `data_changwan/`；测试 `tests/conftest.py` 每个用例前后复位为 `time`。
- **配置**：`Config.server`（默认 `time`，严格校验），`config.example.toml` 已加说明；命令行加载配置后立即 `set_server(cfg.server)`，命令行使用畅玩服时需把 `data_dir` 写成 `data_changwan`。
- **交易布局与素材**：`layout.py` 按当前客户端返回两套矩形（保留原函数签名）；`assets.py` 按客户端加载 `assets/` 或 `assets/changwan/`，4 张光标图两服共用；`tools/make_assets.py --server time|changwan|all`，畅玩服 10 张交易图已生成（另 4 张光标图两服共用）。
- **存仓布局与素材**：`storage_layout.py` 的格子/标题/页签/关闭 X/旗子内区/底色/内缩全部按客户端动态取值，新增 `page_strip_rect()` 与各访问函数；`storage_ui.py` 不再在导入期固化常量；`storage_assets.py` 按客户端加载，旗子/ NPC / 弹框 4 张共用时间服素材；`tools/make_storage_assets.py --server time|changwan|all`，畅玩服 68 张存仓图已生成。窗口位置仍按标题模板定位，格子坐标相对标题平移。
- **数字与提示框**：`digits._foreground` 支持奇偶行双背景条纹，`_segments` / `_valley_segments` 把背景归一化为 `(0,0,0)` 后再裁剪，02 对方“0”与 03 己方“50”跨框可读；`tooltip._FRAME_MIN_CHANNEL` 200 → 180，05 提示框定位 `(115,599,341,210)`，时间服 01–09 零误报。
- **执行器与入口**：`TradeReader` / `TradeRunner` / `StorageRunner` 构造时 `set_server(cfg.server)`；控件名改为运行时 `_aim_control_name()`。
- **界面**：`Controller` 新增 `server` 设置与 `switch_server()`（运行中拒绝；切换前保存当前清单；切换 `data_dir` 并重建 `TemplateStore` 与 `ServerGoodsManager`）；运行页新增“游戏服务器（时间服 / 畅玩服）”分段开关，侧边栏显示“当前区服 · 客户端”；`gui/launcher.py --selftest` 同时校验两服交易与存仓素材。打包仍用整个 `mhxy_trade/assets` 目录，无需改参数。
- **界面数字字模入口（2026-12-08 补，2026-12-09 修复畅玩服相邻数字粘连）**：`Controller.collect_digits(font, box, text, hwnd=...)` 复用 `cli._parse_box` / `_press_silver_box` 与 `enroll.enroll_digits`。2026-12-09 16:57 真机复测畅玩服拖动窗口已成功过守卫、瞄准并单通道后台输入 `12345`（同时证实后台单通道数字键只打 1 个数字），诊断图 `logs/diag/enroll-20261209-165707-silver-12345.png` 暴露新问题：畅玩服字体中 `2`（11×7）与 `3`（11×8，最左列有 1 像素抗锯齿边缘）紧贴无空白列，一次输入 `12345` 时合并成 `11×15` 触发粘连拒绝（且若强行谷底切分会丢掉 `3` 的最左列导致后续单独读 `3` 失败）；已用诊断图验证 `2`/`3` 单独录入后 `digits.read_number` 的不丢列紧贴切分可精确读出 `12345`，且蓝字 `5`（≥1 万）与黑字 `5`（`50`）掩码 100% 全等。已修复：`Controller.collect_digits` 在银两框录入多位数（如默认 `1234567890` 或 `12345`）时自动拆成逐个非零数字单独清空输入并录入（`0` 最后用 `10` 录入，`1` 右侧有 3 列空白不粘连），既彻底避免粘连和丢列，也避免游戏银两位数截短，同时更新 `DigitsDialog` 提示文案与回归测试（`test_collecting_multi_digit_silver_enrols_one_by_one_so_adjacent_digits_cannot_touch`）。
- **银两框录入前置守卫诊断（2026-12-08 晚，真机首次点“采集字模”报“录入前交易窗口不在最前或已关闭”）**：`cli._press_silver_box` 的守卫原来只抛一句中文、不留任何画面证据，无法区分“窗口关了 / 后台截图没截到 / 标题栏被挡”。现在守卫拒绝时会把**那帧被拒绝的画面**存到 `logs/diag/silver-guard-<时间戳>.png`，并在报错末尾附上原因（`window_ok` 不可用的说明，或“标题栏与参考图相差 N 像素”）与截图路径。真机复现一次即可据此定位。新增 `test_cli.py::test_enroll_silver_guard_failure_keeps_the_rejected_frame`、`test_enroll_silver_guard_reports_an_unusable_window`；全套 **979 passed**。
- **交易窗口可拖动（2026-12-09 真机确认，代码与测试已完成，待真机复测）**：08:59 / 09:38 真机点“采集数字字模”报“录入前交易窗口不在最前或已关闭”，守卫留下的画面（`logs/diag/silver-guard-20261209-085940-337754.png`、`093837-090748.png`）里交易窗口开着，但**整个对话框比参考位置偏移 (-27, -8)**（标题栏 (255,262)→(228,254)，空格 (264,336)→(237,328)、复选框、交易按钮、物品页签逐像素同偏移，窗口外框/聊天窗/快捷栏不动）。用户确认“交易窗口能拖动”，所以 1c 第 2 条“位置固定、无法拖动”**作废**。已全部实现动态定位：① `layout` 线程级 `trade_origin/set_trade_origin/reset_trade_origin`（`_client/_clamped` 加偏移，新增 `reference_title_band_rect()`，`park_point` 跟随拖动窗口并夹在客户区内）；② `ui_state.trade_window_present` 当前偏移对不上时用 `cv2.matchTemplate(TM_SQDIFF_NORMED)` 全帧定位标题栏并复核（阈值 0.12；实测两张真机诊断图均为 0.0000 精确命中，无窗口的背包/仓库截图 0.0798/0.1294），命中即更新偏移；③ `reader.read()` 改为首帧 `_capture_confirmed()`；④ `cli._press_silver_box` 先守卫 `capture()` 拿到偏移后再算 `silver_rect("own")` 与目标矩形；⑤ `cli._cmd_enroll_digits / _cmd_enroll_item / _cmd_enroll_summon`、`gui/controller.py` 的 `collect_digits / collect_icon / collect_summon / collect_text`、`enroll.enroll_variant`、`hovering.read_hover` 全部改为先捕获并 `trade_window_present` 定位后再算矩形；⑥ 同步修了 4 项已知缺陷：`runner._confirm_own` 的 `aim_capture` 拒绝时补记 `last["guard"]`（防止最后一次尝试按停止热键误报 `AIM_CURSOR_LOST`）、`runner._press_trade_button` 点交易后窗口立即关闭时直接报 `completed` 不再多采样 4 次停车、`winapi.LiveGame.press / right_press` 加 `try/finally` 防中途 `KeyboardInterrupt` 卡住鼠标键、`tools/aim_hover_probe.py` 与 `tools/ibeam_probe.py` 补 `ElevationMismatch` 中文提示。测试：新增 `tests/test_trade_position.py`（5）以及 `test_cli.py`、`test_reader.py`、`test_controller.py`、`test_enroll.py`、`test_runner.py`、`test_winapi_guards.py` 的拖动与缺陷回归用例，全套 **995 passed（349.99 秒）**、`--selftest` 全部通过。**剩余：真机复测**（见 next-session 3.0c）。


- **2026-12-09 17:34 畅玩服真机首跑发现并修复三处缺陷 + 证实数量/银两字模全等**：
  1. **畅玩服数量框与银两框 0–9 字体 100% 一致**：`data_changwan/glyphs/qty` 与 `silver` 全部 10 个数字（`0..9`）经逐像素掩码比对 `glyph_matches` 全部为 `True`（`1` 为 `11×4`，`3` 为 `11×8`，其余为 `11×7`）。
  2. **修复 `_LockedTextReader` 缺少 `.read()` 导致所有 GUI OCR 悬停物品直接崩溃**（`mhxy_trade/gui/controller.py`）：17:34:55 真机悬停 `制造指南书` 命中（`aim.jsonl` `hit: true`）后立刻抛出 `AttributeError: '_LockedTextReader' object has no attribute 'read'`（原先误写成了 `read_line`），已改为 `read`。
  3. **修复畅玩服 `制造指南书` OCR 误读为 `06`**（`mhxy_trade/textread.py`）：`tooltip_row_image()` 已裁出单行正立文字，旧版 `RapidOCR()` 的检测与角度分类会丢掉带空格的 `种类 爪刺，等级` 并把 `90` 翻转成 `06`。改为 `RapidOCR(use_text_det=False, use_angle_cls=False)` 后，`05-trade-tooltip.png`（`种类 爪刺，等级 90`）与时间服 `07`/`09` 均 3/3 精确读出，`--selftest`（`ABC123`）通过。
  4. **修复多窗口停止按钮卡死与运行页不显示报错**（`mhxy_trade/gui/controller.py`、`mhxy_trade/gui/app.py`）：线程 `finally` 原来在线程彻底退出前就发 `("win_state", (hwnd, "idle"))`，而 `worker.alive` 只看 `thread.is_alive()`，导致界面刷新按钮时误判仍运行、按钮永久卡在红色“停止”；且运行页结果框漏显 `失败`/`出错`/`停止` 日志。已改为发 `idle` 前先置 `worker.state = "idle"` 与 `worker.thread = None`（`alive` 同时检查 `state != "idle"`），点击停止/全部停止立即显示“正在停止……”，运行页同步展示错误与状态日志，并同步刷新侧边栏状态点与数字字模按钮。新增 3 个回归测试（`test_multi_window_controller.py`、`test_textread.py`），相关 74 项测试与 `--selftest` 全通过。

- **2026-12-09 22:27 畅玩服全自动成交首单（50000 银两，制造指南书 `种类 爪刺，等级 90`），并修复随后多位置拖动测试暴露的三处缺陷**：
  1. **拖到屏幕左边缘时提示框搜索区缩窄（导致反复悬停 4 次 `tooltip absent`）**（`mhxy_trade/layout.py`）：`22:28:15` / `22:29:30` 窗口被拖到 `origin=(-211, -159)`，原 `_clamped` 把左边界截在 0 后没有补回右边界，搜索区缩成 `w=293`（小于 341 像素宽的提示框），`find_tooltip` 找不到右边框。现改为贴边时向客户区内平移以保留参考尺寸（`w=420`、`h=238`），参考位置 `(0,0)` 结果不变。
  2. **畅玩服拖动到奇数坐标时 1–4 个抗锯齿像素微漂（导致 `OWN_CONFIRM_UNKNOWN` / `UNKNOWN_SCREEN`）**（`mhxy_trade/ui_state.py`）：`22:28:15` 己方确认框右边缘 4 像素差 1 RGB、`22:28:54` 视图探针 1 像素差 54 RGB、`22:31:24` 交易按钮 1 像素差 5 RGB（均 ≤1.0%，而真实状态差异或遮挡 ≥25%）。畅玩服的 `detect_view` / `checkbox_state` / `trade_button_state` 改用 `_matches_ui` 容忍 ≤2% 像素差异（时间服保持严格逐像素相等）。
  3. **OCR 把提示框 5 像素逗号读成句号（导致悬停后拒收点取消）**（`mhxy_trade/textread.py`）：`22:30:41` 与 `22:31:24` 两张真机提示框截图 OCR 读出 `种类 爪刺.等级 90`，因 `.`→`。` 不等于变体里的 `，` 被判未知并取消。现 `normalize()` 把非小数点的 `.`/`。` 统一归为 `，`，`_START` 也纳入 `。`，两张真机截图均 2/3 投票精确命中 `种类 爪刺，等级 90`。新增 3 项回归测试（`test_trade_position.py`、`test_textread.py`），相关 7 个套件共 **172 passed**。

- **2026-12-09 22:43 后台窗口 `12007422` 联测修复与诊断工具**：
  - `12007422` 在后台模式 22:43:32 实测成功定位交易窗口并后台点取消，但把 `制造指南书` 判成 `UNKNOWN_ITEM`（`224332-a-item0.png` 对比模板仅 `(3,53)` 边缘 1 个像素差 1 RGB：`[142,151,187]` vs `[143,152,188]`）。已给 `templates.TemplateStore.match_icon` 补充畅玩服 ≤1% 像素且色差 ≤4 的回退匹配（时间服保持严格逐像素一致），现场截图复核直接命中 `['制造指南书']`。
  - 同步给 `ui_state._band_ok` 补充畅玩服标题栏 ≤0.5% 像素且色差 ≤8 的微漂容差（防止拖动/后台时的 1 像素微漂导致一直卡在“等待交易窗口出现……”），并新增零输入只读诊断脚本 `tools/bg_trade_check.py` 用于抓取被遮挡窗口的 `PrintWindow` 实时画面与标题栏匹配分。相关 87 项测试全通过。

  - 22:53:53 `12007422` 在被遮挡后台模式下已完整通过检测交易窗口 → 识别 `制造指南书` 图标 → 悬停读取 `种类 爪刺，等级 90`，但在 22:53:56 点击 `己方银两框` 时连报 4 次 `CURSOR_NOT_FOUND`（`AIM_CURSOR_LOST`）。22:54 初次在 `aiming.Aimer.aim_press` 补充 `_aim_text_field_staged` 框外借位回退，但 23:13 复测仍失败。
  - **2026-12-09 晚–2026-12-10 早实机多轮探针定位根因并彻底修复（`tools/bg_trade_check.py --cursor-test / --watch-silver / --msg-probe`）**：
    1. 实测排除“遮挡本身导致画不出光标”（`bg-msg-20261210-090934.txt` 中被 `12690565` 遮挡的 `top_left (200,150)` 在普通 `WM_MOUSEMOVE` 下即可画出蓝箭头 `(209,141)`）；
    2. 真正原因是：**`WSGAME` 处于非激活态时，普通控件正常画蓝箭头，但移入银两文本框时既隐藏蓝箭头也不画 I 形光标**（`M0_plain` / `M1_setcursor` / `M2_sendmsg` / `M3_top_and_child` / `M4_ncactivate` 全部 `silver=None`）；
    3. 对比验证 `WM_ACTIVATE (0x0006)` 虽能让银两框出 I 形光标，但当同为梦幻窗口的 `12690565` 在前台时会**抢走前台焦点并改变遮挡顺序**（`bg-watch-20261209-233313.txt` 实锤 `抢焦点=True 遮挡保持=False`），因此绝对禁用；
    4. **`M5_activateapp`（`PostMessageW(WSGAME, WM_ACTIVATEAPP, 1, 0)`）一击命中**：在 `12690565` 前台且遮挡 `12007422` 银两框时，立刻画出完美 I 形光标 `silver=(392, 303, 0.0)`，且 **`抢焦点=False`、`遮挡保持=True`**！
    5. 已修复 `mhxy_trade/winapi.py`：新增 `WM_ACTIVATEAPP = 0x001C` 与 `BackgroundGame._ensure_bg_active(child)`，在后台 `move_to` / `move_path_to` / `_press_button` / `type_digits` / `press_backspaces` / `tap_keys` 前发 `PostMessageW(child, WM_ACTIVATEAPP, 1, 0)`（绝不发 `WM_ACTIVATE`）。新增回归测试 `tests/test_background_game.py::test_background_never_posts_wm_activate_which_steals_focus`。
  - **2026-12-10 09:49–09:54 真机复测通过（被遮挡真后台全自动成交里程碑）**：
    - `12007422` 放在 `12690565` 下方，全程不抢焦点、不弹窗到最前；
    - `09:50:06`（`logs/windows/砰砰砰·[12007422]_3347a6/20261210/095006-a.json`）：全自动成交 **50000** 银两（`制造指南书 · 种类 爪刺，等级 90`），`悬停：制造指南书` / `己方银两框` / `中性点失焦` / `己方确认框` / `交易按钮` 全部 **2 步命中**；
    - `09:54:12–09:54:54`（`095454-a.json`）：第二笔同样 2 步完成填价、失焦、确认、点交易，对方未点交易触发 `FINALIZE_TIMEOUT` 后 2 步后台点击 `取消按钮` 正常结束。

- **测试**：2026-12-09 全套 995 passed 后新增 11 项真机回归用例（累计 1006 项），`test_background_game` + `test_winapi_guards`（47）、`test_multi_window_controller`（9）、`test_aiming` + `test_controller`（99）及 `--selftest` 全部通过。

## 1d. 真后台 + 单助手多窗口 + 按区服分清单（2026-12-07 进行中）

- **已确认需求与设计边界**：
  1. 推进顺序：先完成真后台引擎 + 单助手多窗口独立控制 + 按区服分清单，畅玩服收货/存仓界面坐标另起一步单独适配；
  2. 多开方式：每个账号拆成独立游戏窗口（保持还原可见、不最小化，可被其他窗口完全遮挡）；
  3. 按区服分清单：按窗口标题自动解析区服名与角色名；同区服多开窗口共用同一份 `GoodsStore`（合并累计已收目标），图标/召唤兽名称/字模模板库全区服通用；
  4. 界面布局：左侧窗口列表 + 右侧独立控制区，支持一键全部启停与逐窗单独启停/配置/日志。
- **两轮真机后台探测结论（`tools/bg_probe.py`，2026-12-07 19:06 / 19:14，畅玩服[再续前缘]窗口被完全遮挡在后台）**：
  - 顶层窗口枚举发现独立聊天窗 `XYWZ_CHAT`（`梦幻西游 聊天窗口`，需过滤）；`MHXYMainFrame`（`1036×831`）内部包含真正渲染与接收输入的 `WSGAME` 子窗口（`1024×768`，客户区相对顶层偏移 `(6, 57)`；多标签时隐藏标签对应 `visible=False` 的 `WSGAME`）。
  - 后台实时截图：`MHXYMainFrame` 使用 `PrintWindow(PW_CLIENTONLY | PW_RENDERFULLCONTENT)` 在完全遮挡状态下每秒变化 8 万–11 万像素，画面清晰无损。
  - 后台鼠标点击与自绘光标：向 `WSGAME` 发 `PostMessage(WM_MOUSEMOVE/WM_LBUTTONDOWN/WM_LBUTTONUP)` 成功把「物品」切到「召唤兽」再切回，不抢焦点（`foreground` 不变）、不动物理鼠标；后台移动同样带游戏自绘光标随机偏移，`SpriteFinder` 匹配分 `0.0235`（箭头）/ `0.0`（I 形），可直接复用现有闭环瞄准 `Aimer`。
  - 后台键盘输入：后台点击银两框输入数字 + 退格生效（**重要踩坑**：同时发 `WM_KEYDOWN` + `WM_CHAR` 会打出两个 `1` 即 `11`，正式代码改用单通道 `WM_KEYDOWN` + `WM_KEYUP`）；后台 `Alt+E` 成功打开游戏背包（OCR 读出「道具行囊」）。
  - 待真机复核项：单通道数字键确认只打 1 个数字、后台闭环瞄准悬停弹提示框（探测中未瞄准单次移动因 `(-28, -3)` 偏移偏到第 1 格左外侧 2 像素）、后台右键 `WM_RBUTTONDOWN/UP` 与 `F9`、点卡服实机复测。
- **已完成并绿灯的代码与测试（Step 1–3）**：
  - 后台探测工具：`tools/bg_probe.py` + `tests/test_bg_probe.py`（9 passed）。
  - **Step 1（后台引擎与窗口解析）**：`mhxy_trade/winapi.py` 新增 `parse_window_title`、`find_game_windows` 过滤 `XYWZ_CHAT`、`find_input_child`（找可见非空 `WSGAME`）、`BackgroundGame`（虚拟指针、顶层→子窗口坐标平移、`PrintWindow` 截图、`PostMessageW` 鼠标/单通道数字/组合键），配套 `tests/test_background_game.py`（与 `tests/test_winapi_guards.py` 合计 45 passed）。
  - **Step 2（按区服分清单与线程安全模板库）**：新增 `mhxy_trade/server_goods.py`（`ServerGoodsManager`，`默认区服` 兼容原 `data/goods.json` 与 `price.csv`，命名区服存 `data/servers/`，同区服共享同一 `GoodsStore` 实例）；`mhxy_trade/templates.py`（`TemplateStore` 加 `RLock` 保护并发读写 `index.json`），配套 `tests/test_server_goods.py`（与 `tests/test_goods.py`、`tests/test_templates.py` 合计 40 passed）。
  - **Step 3（多窗口并发控制器）**：改造 `mhxy_trade/gui/controller.py`（`WindowInfo`、`_LinkedStopEvent` 单窗隔离停止、引用计数共享全局 `StopHotkey` 防 1409 重复注册报错、加锁共享 `RapidTextReader`、独立窗口线程/配置/日志目录、`scan_windows`/`start_window`/`stop_window`/`start_all_windows`/`stop_all_windows`/`store_window_now`、支持指定 `hwnd` 后台采集），配套 `tests/test_multi_window_controller.py`（与 `tests/test_controller.py` 合计 31 passed）。
- **Step 4–5 已完成（2026-12-07）**：
  - **Step 4（界面改造）**：`mhxy_trade/gui/app.py` 新增区服切换/新建/复制栏与侧边栏当前区服提示；运行页左侧窗口列表（刷新、全部开始、全部停止）+ 右侧独立控制区（模式、单笔上限、位数、品类、自动存仓、`bg_mode` 后台开关），选中窗口自动载入并按窗口保存各自配置；日志页可按窗口过滤；`GoodDialog` 用运行页选中的 `hwnd` 做后台采集。`tests/test_gui_smoke.py` 10/10 passed（相关套件合计 65 passed）。
  - **Step 5（命令行后台参数）**：`mhxy_trade/cli.py` 的 `run` / `store` 新增 `--background` 与 `--hwnd`（十进制或 `0x` 十六进制）；后台模式跳过“等游戏窗口到最前”，多开时用 `--hwnd` 指定窗口，未指定且多窗口时报中文清单；`tests/test_cli.py` 新增 5 个用例，69 passed。
  - **Step 6 已完成部分**：全量 `python -m pytest -q` → 967 passed（265.31 秒）；`python -m mhxy_trade.gui --selftest` → 全部通过。
- **剩余待办（Step 6 真机复核，需要用户在游戏里配合）**：
  1. 后台单通道数字键确认只打 1 个数字；
  2. 后台闭环瞄准悬停能读出提示框；
  3. 后台右键与 `F9` 生效；
  4. 单助手同时控制多窗口收货：同区服共用累计数量、不同区服各用各的清单；
  5. 与 3.0a 畅玩服适配衔接（代码已合并；真机可一起复核）。

## 2. 架构

数据流：`run` → 等游戏窗口到最前 → 启动自检（找光标）→ 循环：等交易窗口 → 读取（`TradeReader`）→ 决策（`decision`）→ 执行（`TradeRunner`）→ 记日志（`Logbook`）。界面走 `gui/controller.py`：同样的读取/决策/执行，外加货物清单和后台线程。

| 模块 | 职责 |
|---|---|
| `winapi.py` | Windows 层：找窗口（过滤 `XYWZ_CHAT` 与 0×0 窗）、`grab` / 线程复用 `_PrintWindowBuffer` 截图（1036×831 客户区）、管理员权限检查、等游戏到最前。前台 `LiveGame`（`SendInput` + 剪贴板恢复）与后台 `BackgroundGame`（定向 `PostMessageW` 至 `WSGAME`、`WM_ACTIVATEAPP(1,0)` 保持 I 形光标、静默 `WM_CHAR`/`VK_RETURN` 喊话） |
| `server.py` | 当前游戏客户端上下文（`time` / `changwan`）：`get_server` / `set_server` / `use_server` / `resolve_server`、两服数据目录映射 `data_dir_for` |
| `aiming.py` | 瞄准核心：`SpriteFinder`（箭头 / I 形光标）、`aim`（闭环 + 短步 `step_move`）、`Aimer`（`aim_press`、`aim_hover`、`tip_inside_now` 复用提示框帧）、`build_aimer`（启动自检，失败时存 `logs/diag/aim-setup-fail-*.png`）、`AimLog` |
| `hovering.py` | `read_hover`：瞄准悬停 + 轮询提示框 + 读完复量尖端（支持 `step_move` / `already_parked`）；`TradeReader` 和 `enroll_variant` / 界面采集共用 |
| `clicking.py` | `click_verified`：一次带验证的点击的固定节奏（支持 `already_parked`），失败按预算重试 |
| `reader.py` | `TradeReader`：固定顺序读取（物品、悬停、数量、召唤兽、对方银两）；悬停变体在 `goods` 指定 `ocr`/`glyph` 时严格按指定方式读取 |
| `runner.py` | `TradeRunner`：一次交易的状态机（含空闲降频全图搜索 `_IDLE_FULL_SEARCH_INTERVAL_S = 1.0`、`_fast_poll()`、`_confirm_own` 验证重试、`on_idle` 喊话与 `on_completed` 存仓钩子）；成交（`completed`）时给 `goods.record()` 计数 |
| `shout.py` | `ShoutScheduler`：空闲间隙定时自动喊话（首喊立发、后续 `间隔 + 3～5s 随机抖动`、发前与回车前复查无交易窗） |
| `storage.py`、`storage_ui.py`、`storage_layout.py`、`storage_assets.py`、`storage_log.py` | 自动存仓流程、两服背包/仓库/NPC/弹框识别与布局素材、按天 JSONL 存仓步骤日志 |
| `decision.py` | 全部拒付规则（含 `QUOTA_FULL`、`DISABLED`）；任一条触发就拒绝 |
| `textread.py` | OCR 读提示框最后一行：`tooltip_row_image`、`RapidTextReader`（`use_text_det=False, use_angle_cls=False`）、`variant_from_readings`（`·` 分段、词边界、投票、逗号归一化） |
| `glyphtext.py` | 逐字模板：`cells_of`（14 像素切格）、`enroll_line`、`read_line`、`GlyphTextReader` |
| `goods.py`、`server_goods.py` | `Good` / `GoodsStore`（含线程安全 `reserve`/`release` 限额预占、分类/别名/勾选、喊话生成）与按区服分清单管理 `ServerGoodsManager` |
| `goods_excel.py` | Excel（`.xlsx`）12 列导出与全量校验导入（`openpyxl`，导入失败回滚） |
| `ui_state.py`、`recognize.py`、`digits.py`、`tooltip.py` | 精确像素匹配（畅玩服允许抗锯齿微漂）；`trade_window_present` 先查上次/默认位置，按需走 2× 灰度粗到精全图定位并容忍光标遮挡 |
| `layout.py` | 按当前客户端返回两服交易窗口控件位置（时间服 / 畅玩服）及聊天框 `chat_input_rect`；线程级拖动偏移 `_ORIGIN`、`park_point`（画面空地 900,540） |
| `templates.py`、`enroll.py`、`pricebook.py`、`config.py`、`logbook.py`、`hotkey.py`、`cli.py` | 线程安全模板库、录入、价格表、配置、交易日志、热键、命令行（支持 `--background`/`--hwnd`） |
| `gui/controller.py` | 界面逻辑层（无 tkinter，可测试）：多窗口并发控制、按区服货物清单、按账号喊话文本、引用计数热键、加锁共享 OCR、关键日志按天落盘（全局 + 单窗口 `events/YYYYMMDD.log`） |
| `gui/app.py`、`gui/launcher.py` | 窗口（customtkinter 深色主题、二级分类勾选树、左侧窗口列表 + 右侧独立控制、日志框 1000 行 / 结果框 500 行上限、`GoodDialog` / `DigitsDialog`）与入口（`--selftest` 自检，打包版崩溃写 `crash.log`） |
| `tools/build_exe.py` | PyInstaller 打包（含 `openpyxl`、`--no-admin` 生成测试副本、`--out=名字` 换输出目录） |

测试替身在 `tests/fakes.py`：`ScriptedGame`（挂了 `CursorWorld` 时**按尖端**判断点击和悬停）、`CursorWorld`、`DirectAimer`（`aim_press` 和 `aim_hover`）、`tooltip_over`（把参考截图的提示框贴到别的帧上）。

## 3. 点击和悬停是怎么工作的

游戏画一个 27×27 的鼠标图标（尖端在左上角），相对系统指针偏移 10–20 像素左右，实测到过 48；**长距离移动一次就重新随机；游戏按尖端判定点击和悬停。**

- **瞄准点击**（`click_verified` + `Aimer.aim_press`）：守卫停车（若已在停车点则首轮跳过）→ 等 `TRAVEL_S`（0.07s）→ 走近（`move_path_to`，4–6 步）→ `locate()` 等 `LOCATE_WAIT_S`（0.08s）并在 ±90 像素窗口找尖端（`MATCH_MAX=0.10`，歧义算没找到，连续 2 帧坐标一致才采信，间隔 `LOCATE_GAP_S=0.07s`、最多 `LOCATE_TRIES=6` 次）→ 用 `step_move` 短步平移指针重新量，最多 8 步到 ±1 像素 → 原地按下（指针在量完之后被动过就拒绝；交易按钮按压前仍再走一遍独立整窗截屏守卫 `_aim_press`）→ 停车 `PARK_WAIT_S`（0.10s）→ 最多 3 次截图验证（间隔 `0.08s`）。输入银两后不再单独瞄准中性失焦条，直接对己方确认框做 `click_verified`（若首击被银两框吞掉，验证到 `unchecked` 后自动重试）。最多 4 次尝试；全是找不到光标 → `AIM_CURSOR_LOST` 停机。
- **瞄准悬停**（`read_hover`）：同样的走近和瞄准，但不按下；提示框出现后**复用刚读出提示框的那一帧验证尖端仍在这一格内且指针未漂移**（该帧未检出光标时回退完整 `locate()` 复量），否则作废重来。尝试次数同点击。
- **启动自检**（`build_aimer`）：停车后找光标，搜索窗口 ±130（`SETUP_ROI_PAD`，比点击用的 ±90 大，因为刚到停车点时偏移可能很大）。找不到就拒绝启动并存下当时的截图。
- **安全守卫（fail-closed）**：大跨度移动、读图、填银两及交易按钮按下前均执行完整守卫（停止热键、游戏窗口可用、最新截屏确认交易窗口与视图仍在；认为窗口消失时会再采样 4 次）；`aim()` 闭环内紧跟 `locate()` 双帧确认后的短步微调与非交易按钮按压复用刚通过的窗口确认并仍实时校验停止热键与 `window_ok()`。任何一步拒绝都不输入。
- 游戏以管理员权限运行 → **工具必须从管理员终端（或管理员 exe）启动**，否则 UIPI 会静默吞掉合成输入；程序启动时会检查并提示。

## 4. 真机已验证的事实

| 事实 | 依据 |
|---|---|
| 游戏客户区 1036×831；`grab` 可用，`printwindow` 不稳定 | `tools/probe.py` |
| 游戏进程管理员权限；普通权限下合成输入被拦截 | 探测 + 令牌检查 |
| 游戏自绘光标尖端偏移随机、移动一次后冻结；按尖端判定点击 | `tools/cursor_sprite_probe.py`、`tools/cursor_hotspot_probe.py` |
| 闭环瞄准有效：20/20 次在 8 步内收敛到 ±1 像素 | 同上 |
| 己方银两框上是 I 形光标，热点 y 恒为 +10 | `tools/aim_hover_probe.py`、`tools/ibeam_probe.py` |
| 己方确认框勾上后不能取消，银两 / 物品 / 召唤兽锁定；对方只有在我方确认之后才能点“交易” | 用户 |
| 点“交易”之后按钮外观不变，要等对方也点窗口才关 | 用户 |
| 游戏会画光标：盖在标题栏上会让“窗口是否存在”误判 → `trade_window_present` 容忍一个光标大小的差异块；停车点放画面中部（900,540），离各边 >100 像素，避免尖端被窗口边缘裁掉 | `logs/diag/absent-*.png`、`aim-setup-fail-*.png` |
| 悬停瞄准在真机上每笔都命中 | `logs/20261202/aim.jsonl`“悬停：…”行 |
| 游戏进程有一个客户区 0×0 的可见顶层辅助窗口；枚举时必须跳过 | 2026-12-06 `store` 报 ctypes 回调里的 `游戏窗口的客户区为空（0x0）` |
| 背包窗口可以被拖动，位置不固定：2026-12-06 真机标题在 **(489,279)**，参考截图在 (489,295)，x 不变；仓库窗口同理按标题定位 | `logs/diag/storage-20261206-074813.png`；按标题平移后 20 格、两面旗全部认出 |
| 对话框选项被游戏光标悬停时**整行背景变亮**（暗纹 (16,28,32)→(70,92,102)），黄色文字像素不变；游戏光标图标会盖住约 10% 的字 | 2026-12-06 08:18 的 `logs/diag/storage-20261206-081823.png` 与 `logs/20261206/aim.jsonl`（`送我去那里` 结果 `REFUSED`） |
| **用导标旗传送后，背包窗口不会自动关闭**（与原先口述的“换场景会关掉”不符）；开着的背包会盖住仓库管理员 | 2026-12-06 08:38 的 `logs/diag/storage-20261206-083834.png`：画面是仓库落地场景，背包仍开，NPC 搜索区被背包完全遮住 |
| **鼠标悬停仓库管理员时人物本体变亮（~+30 RGB）、名字由黄变红，光标保持蓝色箭头**；玩家名字与摆摊泡泡可覆盖 84×109 框边缘 | 2026-12-06 12:44 的 `logs/diag/storage-20261206-124402.png` 与 `074755.png`；改用本体 50×75 `TM_CCOEFF_NORMED`（阈值 0.55）后原图 1.00 / 真机悬停 0.78 / 摆摊泡泡 0.75 / 非 NPC ≤ 0.38 |
| **仓库右侧背包右键不可存物品后会留下黄色发光选中框**：外光晕渗入相邻格子边缘 4 像素、内光晕宽 6 像素 | 2026-12-06 13:28 的 `logs/diag/storage-20261206-132850.png`；`slot_inner` 改为内缩 6 像素的 38×38 后所有空格精确匹配、占用格 ≥ 589 非底色像素 |
| **仓库窗口打开时，右键右侧背包里的导标旗会把旗子存进仓库，而不是使用导标旗** | 2026-12-06 14:18 真机实测；改为存完先点右上角 X 关仓库，再 Alt+E 开单独背包使用第 2 格回程旗 |
| 提示框半透明，**标题的黄色边缘像素随背景变化**：同一物品在 1 格和第 2 格录的提示框，正文全同，标题差 5 像素 → 默认只比对最后一个文字带（`DEFAULT_LINES=(-1,)`） | `logs/20261202/222702-a-tooltip1.png` 与参考截图 |
| 提示框最后一行等宽 14 像素/字；同一段文字在不同格子上逐字像素差 0，不同字至少差 55 | 参考截图 + 真机截图 |
| OCR 读得出“所带技能：神佑复生 / 否定信仰”，**读不出“火”字**（各种缩放、加粗、切段都试过） | 真机提示框截图 |
| 数字字形颜色随焦点/背景变；银两框有闪烁光标、吞前导 0 | 实机截图 |
| 顶层窗口枚举存在独立聊天窗 `XYWZ_CHAT`（需过滤），主窗口 `MHXYMainFrame`（`1036×831`）内嵌渲染子窗口 `WSGAME`（`1024×768`，偏移 `(6, 57)`，隐藏标签 `visible=False`） | `tools/bg_probe.py`（2026-12-07 19:06 / 19:14，畅玩服实测） |
| **真后台可用**：游戏窗口被完全遮挡时，`MHXYMainFrame` 用 `PrintWindow(PW_CLIENTONLY \| PW_RENDERFULLCONTENT)` 实时刷新（8 万–11 万像素/秒） | `probe_out/bg/report.md`、`cap_3c0b20_printwindow_full_1.png` |
| **真后台鼠标/光标/`Alt+E` 可用**：向 `WSGAME` 发 `PostMessage` 可切页、移动自绘光标（`SpriteFinder` 箭头 `0.0235`/I 形 `0.0`）、后台 `Alt+E` 开背包，不抢焦点、不动物理鼠标 | `probe_out/bg/report.md`、`click_4a09ca_post_move_click_after.png`、`bag_4a09ca_after.png` |
| **后台数字键避坑**：同时发送 `WM_KEYDOWN` + `WM_CHAR` 会打出两个 `1`（`11`），后台输入数字需只发单通道 `WM_KEYDOWN` + `WM_KEYUP` | `probe_out/bg/silver_4a09ca_after.png` 像素分析；2026-12-09 16:57 与 2026-12-10 09:50 实机 50000 填价复核通过 |
| **畅玩服交易窗口可拖动且存在 1–4 像素抗锯齿微漂**：拖到奇数坐标时确认框/视图探针/交易按钮/图标/标题栏边缘偶发 1–4 px（≤1%）色差；拖到左边缘时原提示框搜索区会缩窄 | 2026-12-09 实机诊断图（`silver-guard-*`、`224332-a-item0.png`、`222815`–`223124`） |
| **畅玩服数量框与银两框 0–9 字模 100% 一致**：蓝字（≥1 万）与黑字掩码逐像素全等，`2` 与 `3` 紧贴无空白列（需逐个录入防粘连） | 2026-12-09 16:57–17:14 `data_changwan/glyphs/qty` 与 `silver` 逐像素比对 |
| **后台非激活 `WSGAME` 银两框不画 I 形光标，必须发 `WM_ACTIVATEAPP(1, 0)`（绝不能发 `WM_ACTIVATE`）**：非激活态下普通控件画蓝箭头，但文本框既不画箭头也不画 I 形；`WM_ACTIVATE (0x0006)` 在同进程兄弟窗口在前时会抢焦点弹到最前，而 `WM_ACTIVATEAPP (0x001C, 1, 0)` 立刻恢复 I 形光标且不抢焦点、不改遮挡 | `logs/diag/bg-watch-20261209-233313.txt`、`logs/diag/bg-msg-20261210-090934.txt` 及 2026-12-10 09:50 真机成交 |
| **大跨度移动后光标偏移完全重随机（符号都会变）**：同一笔交易内各控件间 `offset` 可从 `[-29, 3]` 跳到 `[+21, -4]`、`[-24, 0]`，**不能**靠缓存上次偏移预测下一控件首次落点 | `logs/windows/.../20261209/aim.jsonl`、`20261210/aim.jsonl` |

## 5. 真机结果

- 2026-12-01：`tools/aim_check.py` 标签 80/80、中性点 55/55、银两框 15/15、确认框每窗口首次即勾上；三档各成交一笔（总价 500）。
- 2026-12-02：单个物品、单个召唤兽的交易成交（用户确认）。多物品交易先因“标题栏被光标盖住”误判窗口关闭（已修），再因提示框标题像素不稳定判“未知”（已修：默认只比最后一行）。
- 2026-12-03/04：界面里录入魔兽要诀（悬停 / OCR / 神佑复生 / 50000 / 目标 10），采集图标成功；点“开始运行”报缺 qty、silver 的 0-9 字模——exe 用的是它旁边的 `data/`，那边还没录数字字模（第 1a 节、next-session 3.6c）。更早一次“没有找到可以采集的物品”是用户当时没切回游戏窗口，不是程序问题。
- 2026-12-06（存仓）：`store` 分五次真机尝试——① 16 格“不需要存仓”通过（顺带修复背包窗口被拖动、绝对坐标失效）；② 17 格右键导标旗、对话框正常，点“送我去那里”因**悬停高亮**被拒（已修）；③ 传送成功，但**背包不自动关**、盖住管理员（已修，改为传送中关背包）；④ 传送后关背包、找到管理员、按 F9、鼠标移到管理员均通过，因**悬停管理员高亮+红名+光标**导致守卫拒拍未按下（已修）；⑤ 补齐按键扫描码与组合键间隔后一路打通到**点管理员 → 开仓库 → 选第 1 页 → 存入第 3 格 → 第 4 格弹“不能保存”并关弹框跳过**，随后因第 4 格黄色选中框光晕渗入第 3 空格边缘 4 像素导致 `UNKNOWN_SLOT`（已把 `slot_inner` 缩为内缩 6 像素的 38×38 修复）；⑥ 14:32 / 14:35 手动 `store` 完整闭环连续两次通过，15:48 源码界面全自动成交 70200 + 自动存仓 17 件并回程首次跑通。
- 2026-12-09（畅玩服字模 + 拖动 + 全自动）：解决畅玩服 `2`/`3` 粘连完成 0–9 全部字模采集（且证实 `qty`/`silver` 全等）；修复 `_LockedTextReader`、`RapidOCR` 识别与停止按钮竞态；22:27 首单全自动成交 50000 银两（`制造指南书 · 种类 爪刺，等级 90`），随后修复拖到左边缘提示框搜索区缩窄、奇数坐标微漂、OCR 逗号误读句号，多位置拖动连续成交。
- 2026-12-10（真后台被遮挡全自动成交）：通过 `tools/bg_trade_check.py --msg-probe` 定位非激活 `WSGAME` 银两框无 I 形光标根因，改用 `WM_ACTIVATEAPP(1, 0)` 不抢焦点；09:50 在 `12007422` 被 `12690565` 遮挡下全自动成交 50000 银两（各控件均 2 步命中），09:54 第二笔同样 2 步完成并在超时后后台取消。

## 6. 已知缺陷与未解之谜

详见 [next-session.md](next-session.md)。摘要：

- **本轮提速后的短等待节奏与去掉中性点失焦待实机复测**：已通过全量 1067 项单元测试，需在实机 `fill` / 小额 `auto` 下观察 `aim.jsonl` 的收敛步数、命中率，以及确认框是否被银两框吞首击并顺畅补点；
- 全自动按过一次“交易”后还会冗余重复点击（3.1）；
- 畅玩服数字字模采集与真后台全自动收货均已实机通过，**仍待复核**：后台 `Alt+E` 开背包与畅玩服存仓（2026-12-09 22:43 曾报 `BAG_NOT_OPENED`，加上 `WM_ACTIVATEAPP(1, 0)` 后尚未复测）、多窗口同时收货同区服共享累计数量、以及畅玩服仓库第 8 页以后的页签按钮；
- **存仓异常分支与第 4 页以后待补测**（第 1b 节）：时间服手动 `store` 与全自动收货+自动存仓闭环已于 2026-12-06 真机通过；仍缺换错旗子异常分支验收，以及时间服页号行第 2、3 行行距（只影响第 4 页以后）；
- **部分界面与新功能待真机 / 新版 exe 验收**：如意丹逐字模板重启界面复测（3.0b）、Excel 导入/导出、二级分类勾选收购、左下角喊话文本及重打包新版 `dist/收货助手/收货助手.exe`；
- **同一助手进程不能同时操作时间服与畅玩服窗口**：客户端上下文是进程级的；多开时只开同一种客户端，或开两个助手进程。界面“全部开始”不按客户端过滤窗口；
- 对方账号标签页在最前时曾连续“找不到游戏光标”（3.2）；
- 低优先级评审项（next-session 3.4）与若干未解谜题（next-session 第 4 节）。

## 7. 使用方式速查

```bash
# ---- 图形界面（推荐）----
python -m mhxy_trade.gui                  # 源码运行（管理员终端）；数据在当前目录的 data/
#   货物页“采集数字字模”：银两框自动瞄准/清空/输入（默认 1234567890 一次录全 0–9），数量框只读取对方显示的数字
#   运行页先切“时间服 / 畅玩服”，数据目录自动用 data/ 或 data_changwan/，两边的字模与货物清单互不影响
dist\收货助手\收货助手.exe                  # 打包版（双击会要管理员）；数据在 exe 旁边的 data/
python tools/build_exe.py                 # 重新打包到 dist/收货助手（--no-admin 生成测试副本，--out=名字 换目录）

# ---- 命令行 ----
python -m mhxy_trade run --config config.toml --mode observe|fill|auto
python -m mhxy_trade run --config config.toml --background --hwnd 0x1a2b   # 后台模式 + 指定多开窗口
python -m mhxy_trade store --config config.toml          # 立即存仓（背包 ≥17 格才出发）
python -m mhxy_trade check-table --config config.toml
python -m mhxy_trade enroll digits|item|summon|variant ...
# 有 data/goods.json 时，run 用其中已勾选（enabled=true）货物的价格和累计数量；没有时用 data/price.csv。

# 价格表 / 货物清单里的变体写法：
#   物品,魔兽要诀,悬停,否定信仰,10000        （变体列 = 提示框“所带技能：”后面的字）
#   物品,如意丹,悬停,火·魔力,30000           （多段用 · 分隔，按顺序都要出现；用逐字像素识别）
#   物品,超级金柳露,图标,,40000
#   召唤兽,大海龟,名称,,200

# ---- 诊断工具（管理员终端，交易窗口打开；除 probe.py 外都会动鼠标）----
python tools/probe.py                     # 只截图，检查截图与坐标
python tools/capture_changwan.py          # 畅玩服无损截图采集工具（只截屏不发输入）
python tools/bg_trade_check.py            # 后台 PrintWindow 只读排查（--cursor-test / --watch-silver / --msg-probe 可做后台光标消息诊断）
python tools/bg_chat_probe.py             # 后台聊天框输入/清空/回车/Z-order 探测（--zorder-probe / --enter-only）
python tools/aim_check.py                 # 瞄准点击检查（确认框一个交易窗口只点一次）
python tools/aim_check.py --confirm-only  # 只测确认框（新开一笔交易再跑）
python tools/cursor_sprite_probe.py       # 光标图标的位置与偏移（只移动）
python tools/cursor_hotspot_probe.py      # 点击热点是尖端还是指针（只点标签）
python tools/aim_hover_probe.py           # 银两框上光标的样子（只移动）
python tools/ibeam_probe.py               # I 形光标热点（只移动）
python tools/make_assets.py --server time|changwan|all          # 生成交易素材（畅玩服到 assets/changwan）
python tools/make_storage_assets.py --server time|changwan|all  # 生成存仓素材（畅玩服到 assets/changwan/storage）
```

**时间服 / 畅玩服**：命令行在 `config.toml` 里写 `server = "changwan"`，并把 `data_dir` 设为 `data_changwan`；图形界面在“运行”页顶部的“游戏服务器”分段开关直接切换，自动使用 `data_changwan/`。两服的模板库、货物清单、累计数量互不相通。

停止热键 `Ctrl+Alt+F12`；界面里也有“停止”按钮。本地日志位置：
- **关键运行日志（按天自动追加）**：全局汇总 `logs/events/YYYYMMDD.log`，各窗口独立 `logs/windows/<角色_hash>/events/YYYYMMDD.log`（记录成交/拒收汇总、存仓、启停、失败、出错、超限等关键事件；界面日志框仅保留最近 1000 行、结果框保留最近 500 行）；
- **逐笔交易与存仓明细**：`logs/<日期>/` 或 `logs/windows/<角色_hash>/<日期>/`（每笔一个 JSON + 截图、`aim.jsonl`、`storage.jsonl`）；
- **诊断截图**：`logs/diag/` 或各窗口 `diag/`（`aim-fail-*`、`aim-setup-fail-*`、`absent-*`、`silver-mismatch-*`、`checkbox-mismatch-*`）。打包版崩溃时会在 exe 旁边写 `crash.log`；`--selftest` 会写 `selftest.txt`。

## 8. 不在版本库里的东西

`config.toml`、`settings.json`、`selftest.txt`、`data/`（模板库、`price.csv`、`goods.json`）、`data_changwan/`、`dist/`、`dist-test/`、`build/`、`logs/`、`probe_out/`、`docs/superpowers/probe-report.md` 都不提交。`logs/diag/` 里有大量旧诊断截图（其中不少是修复前测试套件写进来的；现在测试都在临时目录里跑），要清理先看一眼。
