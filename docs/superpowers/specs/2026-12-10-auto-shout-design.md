# 定时自动喊话功能：设计

写于 2026-12-10。现状与架构见 [progress.md](../progress.md)。

## 1. 意图与目标

自动收货运行期间需要持续在游戏内喊话招揽卖家。本功能在点击“开始运行”后、处于**非交易空闲间隙**时，每隔设定时间（附带随机抖动）自动把最新的喊话文本填进游戏左下角聊天输入框并按回车发出去，同时完整支持**后台被遮挡窗口**，不抢系统焦点、不把被遮挡窗口弹到最上层、也不干扰交易或存仓。

**明确目标**：
1. 在“运行”页按窗口独立配置定时自动喊话开关（默认关闭）与喊话间隔秒数（默认 30 秒）；命令行配置同样支持。
2. 点击“开始运行”进入等待交易的空闲状态后**立即发送一次**，之后每次间隔为 `设定间隔 + 3～5 秒随机抖动`。
3. 每次发送前实时读取最新喊话文本，且**以用户在左下角喊话框里手工修改过的文本为准**（按区服保存，交易成交刷新货物表时不再覆盖手改内容；侧边栏新增“重生成”按钮可随时恢复按勾选货物自动拼装）。
4. 后台被遮挡窗口照常发送，且绝不抢焦点、不改变窗口遮挡层叠顺序、不动系统鼠标、不污染系统剪贴板。

**非目标 / 反目标**：
- 不自动切换游戏内聊天频道（由玩家在游戏内预先选好当前/世界等频道）。
- 不在交易进行中或自动存仓过程中打断插队发送；发前与回车前若检测到交易窗口突然弹出，立即放弃本次喊话把控制权还给交易流程。
- 后台模式下绝不向聊天框发送鼠标左键点击，避免触发窗口弹到最上层。

## 2. 真机实测结论（2026-12-10）

通过 [bg_chat_probe.py](../../../tools/bg_chat_probe.py) 在畅玩服被遮挡后台窗口完成三轮实测（`probe_out/bg_chat/run-20261210-142513`、`144908`、`155913`），确认以下游戏机制：

1. **聊天输入框客户区坐标（1036×831，固定位置不随交易窗拖动）**：
   - 时间服：`Rect(100, 802, 502, 21)`
   - 畅玩服：`Rect(89, 801, 371, 23)`
2. **后台粘贴无效**：`WSGAME` 子窗口为 ANSI 窗口（`IsWindowUnicode=False`），后台 `WM_PASTE`（Post/Send）均无反应，后台 `PostMessageW(Ctrl+V)` 会把 `'v'` 当普通字符打进框里；同理后台 `Ctrl+A` 无效。
3. **窗口弹到最上层的元凶**：Z-order 逐条二分实测证实，向聊天框发送 `WM_LBUTTONDOWN/UP` 会导致被遮挡的游戏窗口弹到最上层（`mid_top` 由遮挡窗口变为游戏窗口）；而单独发送 `WM_CHAR`、`VK_RETURN` 均保持 `抢焦点=False`、`弹出=False`、`动系统鼠标=False`。
4. **后台安静发送方案实锤**：在不发送 `WM_ACTIVATEAPP`、不点击聊天框的前提下，直接向 `WSGAME` 子窗口发送：
   - 若内区存在残留文字：`VK_END` + `VK_BACK`（实测 100% 清空回 0 像素）；
   - 逐字 `PostMessageW(child, WM_CHAR, ord(ch), 1)`（实测 `#Y测1`、`哈哈哈` 均清晰完整写入，无乱码无双打）；
   - `PostMessageW(child, WM_KEYDOWN/UP, VK_RETURN)`（实测立刻发出消息并清空输入框至 0 像素）。

## 3. 备选方案与取舍

| 方案 | 做法 | 取舍 |
|---|---|---|
| **方案 A（已选）** | 前后台分通道：后台用实测通过的纯 `WM_CHAR` + `VK_RETURN`（不点击、不发 `WM_ACTIVATEAPP`、不碰剪贴板，按需 `End+Backspace` 清空残留）；前台用瞄准点击聊天框 + 加锁剪贴板粘贴（发送后恢复原剪贴板）+ `Enter` + 移回停车点。由 `TradeRunner.run_forever` 空闲钩子单线程调度。 | 后台完全静默、不弹窗、多开零剪贴板冲突；前台贴合常规粘贴行为；单线程串行天然不与交易/存仓竞争。 |
| 方案 B | 后台统一用鼠标点击聊天框 + 粘贴。 | 真机已否定：后台粘贴无效且左键点聊天框会把被遮挡窗口弹到最上层。 |
| 方案 C | 独立定时器线程并发喊话。 | 需要额外窗口操作互斥锁，容易在交易/存仓中途插队抢鼠标键盘，复杂度和风险均高于方案 A。 |

## 4. 模块设计

### 4.1 布局与配置（`layout.py`、`config.py`、`config.example.toml`）
- `layout.py`：在 `_TIME` / `_CHANGWAN` 中登记 `chat_input` 矩形，新增 `chat_input_rect() -> Rect`（不叠加 `trade_origin()`）。
- `config.py`：`Config` 新增可选字段（向后兼容旧配置）：
  - `auto_shout: bool = False`
  - `shout_interval_s: float = 30.0`（有限正数）
  - `shout_jitter_min_s: float = 3.0`、`shout_jitter_max_s: float = 5.0`（`0 <= min <= max`）
  - `shout_text: str = ""`（供命令行直接配置；界面运行时由动态回调提供）

### 4.2 底层输入原语（`model.py`、`winapi.py`）
- `BackgroundGame`（`chat_needs_click = False`）：
  - `clear_chat_text(times: int)`：不发 `WM_ACTIVATEAPP`，向 `WSGAME` 发送 `VK_END` + `times` 次 `VK_BACK`。
  - `input_chat_text(text: str)`：不发 `WM_ACTIVATEAPP`，逐字 `PostMessageW(child, WM_CHAR, ord(ch), 1)`。
  - `submit_chat()`：不发 `WM_ACTIVATEAPP`，向 `WSGAME` 发送 `VK_RETURN` 按下与抬起。
- `LiveGame`（`chat_needs_click = True`）：
  - `_KEY_NAMES` 补充 `ctrl`、`a`、`v`、`enter`、`end`、`backspace`。
  - `clear_chat_text(times: int)`：`SendInput` 发送 `Ctrl+A` + `Backspace`。
  - `input_chat_text(text: str)`：加全局剪贴板锁，读取原剪贴板文字 → 写入 `CF_UNICODETEXT` → `SendInput` 发送 `Ctrl+V` → `finally` 恢复原剪贴板。若打开剪贴板失败则回退 `KEYEVENTF_UNICODE` 逐字发送。
  - `submit_chat()`：`SendInput` 发送回车键。

### 4.3 定时喊话调度器（新增 `mhxy_trade/shout.py`）
- `normalize_shout_text(text: str) -> str`：把换行合并为空格并去掉首尾空白。
- `has_chat_text(frame: Image, rect: Rect) -> bool`：裁剪输入框内缩 3 像素区域，统计高亮像素（`max(R,G,B) > 140`）数量超过 30（避开 16 像素闪动竖线光标）即判定有残留文字。
- `ShoutScheduler`：
  - 构造参数：`game, aimer, cfg, clock, stop, text_provider, status=None, jitter_rng=random.uniform`。
  - `_next_due: float | None = None`，首次空闲调用 `maybe_shout()` 立即触发；之后置为 `clock.now() + cfg.shout_interval_s + jitter_rng(cfg.shout_jitter_min_s, cfg.shout_jitter_max_s)`。
  - 执行前、清空后、输入前、回车前均检查 `stop`、`game.window_ok()` 与 `not trade_window_present(frame)`；若中途出现交易窗口立即中止本次喊话且不推迟计时器。
  - 后台模式若检测到残留文字，分批调用 `clear_chat_text(20)`（最多 6 批）直至内区清空再输入并回车。
  - 前台模式先用 `Aimer`（支持 `text_field=True` 及聊天框上方 `y=759` 中转瞄准回退）点击 `chat_input_rect()`，清空、粘贴、回车后再停回 `park_point()`。
  - 喊话文本为空时记录一次日志并延后一个周期，避免每 0.3 秒刷屏。

### 4.4 交易循环衔接（`runner.py`、`controller.py`、`cli.py`）
- `TradeRunner.run_forever(on_completed=None, on_idle=None)` 与 `_wait_for_window(on_idle=None)`：每次确认窗口可用且无交易窗口时调用 `on_idle()`。
- `Controller`：
  - `settings.json` 新增 `window_shout_texts: dict[str, str]`（按账号 `stable_key` 独立保存手改喊话文本）与 `shout_custom_texts: dict[str, str]`（未选窗口时的区服默认兜底），线程安全读写；提供 `effective_shout_text(server, hwnd=...)`、`effective_shout_text_for_key(stable_key, server)`、`save_custom_shout_text(text, server, hwnd=...)`、`clear_custom_shout_text(server, hwnd=...)`、`has_custom_shout_text(server, hwnd=...)`。
  - `window_configs` 新增 `auto_shout`（默认 `False`）与 `shout_interval_s`（默认 `30`），在 `_run_window` 和旧单窗 `_run` 中构造 `ShoutScheduler` 挂到 `runner.run_forever(on_idle=scheduler.maybe_shout)`，各窗口实时读取本账号的最新喊话文本。
- `cli.py`：`_cmd_run` 在 `cfg.auto_shout` 开启时挂接 `ShoutScheduler`。

### 4.5 图形界面（`mhxy_trade/gui/app.py`）
- 左侧边栏“喊话文本”卡片：
  - 标题栏在“复制”旁新增“重生成”按钮；处于手工修改态时标题显示 `喊话文本（已手改）`。
  - 绑定文本框编辑事件实时写入 `save_custom_shout_text`；`refresh_goods()`（含成交刷新）不再覆盖手改内容；修改前缀或点“重生成”时清除该区服手改标记并重新按勾选货物生成。
- “运行”页右侧窗口配置卡片：
  - 在“后台运行”开关下方新增一行：`定时自动喊话` 开关 + `间隔（秒）` 输入框 + `（实际间隔 +3～5 秒抖动）` 提示，按窗口独立载入与保存。

## 5. 验证计划
- 单元测试（TDD）：覆盖 `layout` 聊天框坐标、`config` 新字段校验、`shout.py` 立即首喊 / 3～5 秒随机抖动 / 空文本跳过 / 交易窗口出现即中断 / 后台残留清空与不点击 / 前台粘贴与恢复剪贴板、`winapi` 后台纯消息不发 `WM_ACTIVATEAPP` 与前台剪贴板回退、`controller` 手改文本持久化和成交不覆盖、`app.py` GUI 冒烟测试。
- 真机复测：后台多开被遮挡状态下跑通“开始运行 → 立刻首喊 → 间隔+抖动续喊 → 期间来交易正常成交 → 交易结束恢复喊话”，确认全程不弹窗、不抢焦点，并在时间服确认聊天框坐标与输入正常。
