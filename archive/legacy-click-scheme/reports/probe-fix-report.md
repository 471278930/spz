# 探测修复报告（2026-11-26）

针对 `docs/superpowers/probe-report.md` 实测暴露的两个问题：客户区原点错误、从终端启动时游戏不在前台。

## 结论

- **客户区就是参考截图本身。** `mhxy_trade/layout.py` 的 `CLIENT_SIZE` 已改为 `(1036, 831)`，
  `SCREENSHOT_CLIENT_ORIGIN` 已改为 `(0, 0)`。所有种子矩形仍保持截图坐标不变。
- **输入前等待游戏窗口位于最前。** 新增 `winapi.wait_for_foreground()`；probe 的点击阶段、
  CLI 的 `run` 命令、runner 的 `_wait_for_window()` 都会等待前台窗口。所有输入守卫未被削弱：
  每次 click / type / move 仍然要求当刻 `window_ok()` 为真。

## 变更清单（file:line）

### 问题 1：客户区原点

- `mhxy_trade/layout.py:23` `CLIENT_SIZE = (1036, 831)`
- `mhxy_trade/layout.py:24` `SCREENSHOT_CLIENT_ORIGIN = (0, 0)`；`:5` 文档同步改为 `CLIENT_SIZE`
- `tests/conftest.py:6,26-28` `fixture_frame` 改用 `CLIENT_SIZE` 裁剪，不再硬编码 768/1024
- `tests/test_imaging.py:4,9-10` fixture 形状断言改为按 `CLIENT_SIZE`（即 831×1036×3）
- `tests/test_layout.py:11,18` `CLIENT_W, CLIENT_H = CLIENT_SIZE`；`:47-50` 新增断言固定
  `(1036, 831)` / `(0, 0)`
- `tests/test_winapi_guards.py:15-20` 测试假窗口改用 `CLIENT_SIZE`
- `tools/make_assets.py:28` 文档由 1024×768 改为 `layout.CLIENT_SIZE`（裁剪逻辑早已使用常量）
- `mhxy_trade/model.py:64` `Game.capture()` 注释改为 `layout.CLIENT_SIZE`
- `tools/probe.py:20,78` 改用 `layout.SCREENSHOT_CLIENT_ORIGIN` / `layout.CLIENT_SIZE`；
  删除了自带的 `PROVISIONAL_ORIGIN = (6, 63)`；`:69-70` 的「(b) 客户区尺寸」按布局常量比较；
  `:72-73` 报告注明只有标题栏/四个按钮是静态区域，对方姓名、等级文字与游戏场景是动态的、已排除；
  点击阶段换用布局原点（`:131-135`）。
- `mhxy_trade/assets/*.png` 用 `python tools/make_assets.py` 重新生成，**逐字节像素一致**，
  因此没有产生 diff（`git diff --stat -- mhxy_trade/assets/` 为空）。

### 问题 2：等待前台窗口

- `mhxy_trade/winapi.py:272` `_FOREGROUND_POLL_S = 0.2`
- `mhxy_trade/winapi.py:279-281` `foreground_hint(timeout_s)`：统一的中文提示语
- `mhxy_trade/winapi.py:284-307` `wait_for_foreground(win, timeout_s, clock=None, on_wait=None)`：
  每 0.2 秒轮询 `window_ok()`，就绪返回 True，超时返回 False；`on_wait` 只在首次未就绪时调用一次
- `mhxy_trade/config.py:27,49,75,130` 新增配置项 `foreground_wait_s`，默认 10，按其他超时同样校验
  （非负数字）
- `config.example.toml:23-24` 文档化 `foreground_wait_s = 10`
- `mhxy_trade/cli.py:258-263` `run` 命令在创建 reader/runner 之前调用 `wait_for_foreground`，
  超时以中文报错退出（退出码 2），不发送任何输入
- `mhxy_trade/runner.py:287-302` `_wait_for_window()`：只有 `window_ok()` 为真**且**截图中存在交易窗口
  才返回 True；截图后再复查一次前台，期间离开前台就继续等待。轮询使用注入时钟与 `settle_s`
  （`_poll()`），并尊重 `stop`
- `tools/probe.py:123-129` 点击阶段前等待前台，超时则报告并跳过点击

## 测试固定关系

- 问题 1：
  - `tests/test_layout.py::test_verified_client_geometry`
  - `tests/test_layout.py::test_origin_has_a_single_source`
  - `tests/test_layout.py::test_every_rect_lies_inside_the_client_area`（用 `CLIENT_SIZE` 边界）
  - `tests/test_imaging.py::test_fixture_frame_is_client_size`
  - `tests/test_layout.py::test_make_assets_regenerates_the_committed_assets_exactly`（资产不变）
- 问题 2：
  - `tests/test_winapi_guards.py::test_wait_for_foreground_returns_at_once_when_already_ready`
  - `tests/test_winapi_guards.py::test_wait_for_foreground_polls_until_ready_and_instructs_once`
    （假 game 前 2 次 `window_ok()` 为 False 后为 True；断言等待、`clock.now()` 前进、提示只出现一次）
  - `tests/test_winapi_guards.py::test_wait_for_foreground_times_out`
  - `tests/test_cli.py::test_run_waits_for_the_foreground_window_then_starts`
    （假 game 前 2 次 False 后 True；断言等待结束前没有任何 click/type）
  - `tests/test_cli.py::test_run_aborts_without_input_when_foreground_never_arrives`
    （超时退出码 2、中文提示一次、无输入）
  - `tests/test_runner.py::test_wait_for_window_waits_while_not_foreground`
    （交易窗口已在屏幕上但前台为假时不得返回 True）
  - `tests/test_runner.py::test_wait_for_window_stops_without_foreground`
  - `tests/test_runner.py::test_run_forever_aborts_without_input_when_foreground_never_arrives`

## 命令与输出

```text
$ python tools/make_assets.py
D:\spz\mhxy_trade\assets\title_band.png
D:\spz\mhxy_trade\assets\empty_slot.png
D:\spz\mhxy_trade\assets\empty_summon_row.png
D:\spz\mhxy_trade\assets\items_layout.png
D:\spz\mhxy_trade\assets\summons_layout.png
D:\spz\mhxy_trade\assets\checkbox_checked.png
D:\spz\mhxy_trade\assets\checkbox_unchecked.png
D:\spz\mhxy_trade\assets\checkbox_unchecked_other.png
（随后 git diff --stat -- mhxy_trade/assets/ 为空：内容像素一致）
```

```text
$ python -m pytest tests/test_layout.py tests/test_imaging.py tests/test_winapi_guards.py tests/test_config.py tests/test_cli.py tests/test_runner.py -q
148 passed in 10.05s
```

```text
$ python -m pytest -q
337 passed in 17.11s
```

## 用户需要现场复验

1. 重新运行 `python tools/probe.py`。预期：(a) 只有 `MHXYMainFrame` 一个候选窗口；
   (b) 客户区尺寸显示 1036x831 且**不再出现「需报告用户」**；(c) `grab` 静态区域差异为 0、
   截图原点为 `(0, 0)`；(e) DPI 100%。`printwindow` 在该窗口上仍会失败（PrintWindow failed），
   这是已知的，`grab` 通过即可。
2. probe 进入点击阶段时会打印「请在 10 秒内点击游戏窗口，让游戏位于最前；程序会在游戏窗口位于最前时继续。」
   请在 10 秒内点一下游戏窗口；随后应看到「召唤兽」切换、再点「物品」恢复。
3. 复验通过后，再执行 Task 13（用 `python -m mhxy_trade run --config ...` 做真实交易联调）。
   从终端启动时同样会先提示点击游戏窗口，等待配置项 `foreground_wait_s`（默认 10 秒）。

## 注意事项

- `docs/superpowers/specs/2026-11-25-mhxy-auto-trade-design.md` 中关于「客户区 1036×831、原点 (0,0)」
  的实测记录随本次提交一并保留。
- `docs/superpowers/probe-report.md` 是上一次现场探测的产物（未跟踪），本次未改动。
- 本次没有新增依赖；测试全程不接触真实窗口/游戏/输入。

## Fix round 1（评审修复）

评审通过整体改动，指出一个 Important 和一个 Minor，均已修复。

### Important：非有限浮点配置

- `mhxy_trade/config.py:11` 引入 `math`。
- `mhxy_trade/config.py:76-80` `__post_init__` 的超时校验新增 `math.isfinite(value)`：
  `nan` / `inf` / `-inf` 现在与 bool、负数、非数字一样抛出中文 `ConfigError`，并点名配置项。
- `mhxy_trade/config.py:149-153` `_float_or_default` 同样拒绝非有限值，错误信息改为
  「配置项 {key} 必须是有限的非负数字」。
- 覆盖范围：`wait_confirm_s`、`step_timeout_s`、`settle_s`、`finalize_timeout_s`、`foreground_wait_s`
  全部要求有限且非负。
- 修复效果：`foreground_wait_s = nan` 不再让 `deadline = now() + nan` 永远无法超时；
  `inf` 同样在加载时即被拒绝。

### Minor：前台等待可被停止热键取消

- `mhxy_trade/winapi.py:284-307` `wait_for_foreground` 新增可选参数
  `is_stopped: Callable[[], bool] | None = None`；每次轮询最先检查它，为真立即返回 False（不发输入）。
- `mhxy_trade/cli.py:258-269` `run` 命令传入 `is_stopped=stop.is_set`：
  - 若等待期间停止热键触发：干净退出（退出码 0，打印「运行已停止。」），不再误报为前台超时。
  - 若正常超时：仍以中文报错退出（退出码 2）。
  - 若已就绪：继续进入 `run_forever`。

### 新增/更新的测试

- `tests/test_config.py:151-166`
  - `test_non_finite_timeouts_are_an_error`：`foreground_wait_s` 与 `settle_s` 分别加载
    `nan` / `inf` / `-inf`，断言 `ConfigError` 且点名叫法正确（6 例）。
  - `test_direct_non_finite_timeout_is_refused`：直接构造 `Config(foreground_wait_s=nan/inf/-inf)`
    也被拒绝（3 例）。
- `tests/test_winapi_guards.py:142-157` `test_wait_for_foreground_honours_the_stop_predicate`：
  假时钟 + 第 2 次探测即为真的停止谓词；断言 0.2 秒后返回 False、只轮询了 1 次 `window_ok()`、
  未发送任何输入。
- `tests/test_cli.py:202-275`：
  - `_NoopHotkey`（不触发停止）让超时路径可测；`test_run_aborts_without_input_when_foreground_never_arrives`
    改为使用它，仍是退出码 2、提示一次、无输入。
  - `_ForegroundAfter` 在首次就绪时设置真实 stop 事件；`test_run_waits_for_the_foreground_window_then_starts`
    用 `_attach_stop` 把该事件交给程序，断言等待 2 次后启动、`clock.now()==0.4`、无输入。
- 原有 `test_run_starts_and_stops_cleanly` 现在同时覆盖「等待期间停止热键触发」：退出码 0、
  输出含「停止」。

### 命令与输出

```text
$ python -m pytest tests/test_config.py tests/test_winapi_guards.py tests/test_cli.py -q
70 passed in 0.81s
```

```text
$ python -m pytest -q
347 passed in 17.37s
```

### 说明

- 除上述两项外未改行为：所有输入守卫仍在每次 click / type / move 前检查 `window_ok()`。
- 现场复验步骤与上文相同（重跑 `tools/probe.py`，再执行 Task 13）。

## Probe region fix

现场探测两次失败（`docs/superpowers/probe-report.md`）：四个按钮在原点 `(0, 0)` 处逐字节一致（差异 0），
但 `tools/probe.py` 手写的 `title_band` 矩形 `Rect(107, 70, 500, 20)` 右边到达交易框右缘（x≈602–614），
那里是半透明边缘、透出动态游戏场景，即使交易窗口完整存在也会有约 12 像素差异，导致闸门误判失败。
生产代码早已使用更安全的 `layout._TITLE_BAND = (110, 71, 493, 19)`（`layout.title_band_rect()`），
刻意避开会露出场景的圆角。

### 变更

- `tools/probe.py:19` 引入 `from mhxy_trade import layout`。
- `tools/probe.py:24-33` 删除手写的五个 `Rect`，`REGIONS` 改为直接调用生产布局：
  `layout.title_band_rect()`、`layout.tab_rect("items")`、`layout.tab_rect("summons")`、
  `layout.trade_button_rect()`、`layout.cancel_button_rect()`；报告标签保持不变
  （title_band / btn_items / btn_summons / btn_trade / btn_cancel）。
  `layout` 返回客户区坐标；客户区即参考截图（`SCREENSHOT_CLIENT_ORIGIN == (0, 0)`），故也等于截图坐标。
- `tools/probe.py:74-75` 中文说明改为「静态区域正好是程序运行时使用的五个区域……」，
  并明确排除对方姓名/等级文字、游戏场景和交易框半透明边缘。
- 未改动 layout、ui_state、assets 或任何运行时行为。
- 导入 `tools.probe` 不会在导入期接触窗口：`mhxy_trade.winapi` 仅在 `main()` 内导入；已用
  `python -c "import tools.probe, sys; print('winapi loaded:', 'mhxy_trade.winapi' in sys.modules)"`
  验证输出 `winapi loaded: False`，因此 `REGIONS` 可安全留在模块级。

### 覆盖测试

- 新增 `tests/test_probe_regions.py:7` `test_probe_regions_are_the_layout_regions`：
  断言 `tools.probe.REGIONS` 精确等于由上述五个 `layout` 调用构成的字典，防止 probe 再次与生产漂移。

### 命令与输出

```text
$ python -m pytest tests/test_probe_regions.py -q
1 passed in 0.03s
```

```text
$ python -m pytest -q
348 passed in 17.32s
```

### 用户需要现场复验

- 重跑 `python tools/probe.py`（保持交易窗口打开、游戏窗口在最前）。预期四个按钮仍为差异 0、原点 `(0, 0)`，
  且 `title_band` 现在应为差异 0 并精确匹配，`(c) grab 静态区域差异为 0: 是`；闸门通过后继续点击阶段验证。

## Probe foreground-before-capture

现场问题：`python tools/probe.py --no-click` 采到整帧 248 灰色。游戏窗口 hwnd 0xae16d8 可见、
未最小化（rect 99,155–1135,986），但被 VS Code 覆盖——`grab` 抓的是屏幕像素而不是窗口表面。
原 probe 只在点击阶段前调用 `wait_for_foreground`，因此 `--no-click`（以及任何超时路径）
会在窗口被遮挡时照常截图并报告巨大差异。

### 变更（file:line）

- `tools/probe.py:38` 新增 `CAPTURE_NOT_FOREGROUND_MSG`：「游戏窗口在采集前不在最前，未采集；
  请先点一下游戏窗口再重试。」
- `tools/probe.py:41-42` 新增 `ForegroundGateError`。
- `tools/probe.py:45-57` 新增 `ensure_foreground(game, timeout_s=FOREGROUND_WAIT_S, clock=None)`：
  复用点击阶段同一个 `winapi.wait_for_foreground`（中文提示 `foreground_hint` 只打印一次）；
  超时抛出 `ForegroundGateError`，消息为「游戏窗口在 {timeout} 秒内没有来到最前，未采集；
  请先点一下游戏窗口再重试。」时钟可注入，测试无需真实等待。
- `tools/probe.py:60-63` 新增 `require_foreground(game)`：每次采集前一次 `window_ok()` 复查；
  窗口已不在最前则抛出同样的错误，不再计算/报告差异。
- `tools/probe.py:66-70` 新增 `_abort_not_foreground(lines, error)`：把原因写入报告（不做任何
  比较），打印中文原因，返回退出码 2。
- `tools/probe.py:110-116` 第一次采集之前（点击与 `--no-click` 两条路径都会经过）调用
  `ensure_foreground(probe_game)`；超时直接返回 2，不创建输出目录、不截图。
- `tools/probe.py:126-129` `METHODS` 循环内每次 `capture_client` 前调用 `require_foreground`。
- `tools/probe.py:169-176` 原有点击阶段的前台等待保持不变；正常运行时首次等待已满足，
  不会额外延迟，行为与之前一致。

### 覆盖测试

- 新增 `tests/test_probe_foreground.py`
  - `test_ensure_foreground_raises_when_window_never_comes_to_front`：假游戏 + `FakeClock`，
    0.5 秒超时后抛 `ForegroundGateError`，时钟前进到 0.6，中文提示只打印一次。
  - `test_ensure_foreground_returns_once_the_window_is_in_front`：第 3 次轮询就绪，时钟 0.4。
  - `test_require_foreground_rejects_a_covered_window`：采集前复查拒绝被遮挡窗口。
  - `test_main_does_not_capture_or_report_diffs_when_window_never_comes_to_front`（参数化
    普通点击与 `--no-click` 两条路径）：`find_game_windows`、`dpi_scale_percent`、
    `wait_for_foreground`、`capture_client` 全部替身；断言退出码 2、`capture_client` 调用次数为 0、
    报告只有一条带原因的记录且不含「静态区域差异」。全程不接触真实窗口/输入。

### 命令与输出

```text
$ python -m pytest tests/test_probe_foreground.py tests/test_probe_regions.py tests/test_winapi_guards.py -q
19 passed in 0.11s
```

```text
$ python -m pytest -q
353 passed in 17.18s
```

### 用户需要现场复验

请在游戏窗口可见、且先用鼠标点一下游戏窗口让它到最前后，按原命令重跑：

```text
python tools/probe.py --no-click
```

预期：先看到「请在 10 秒内点击游戏窗口，让游戏位于最前；程序会在游戏窗口位于最前时继续。」；
若 10 秒内没有点到游戏窗口，则打印「游戏窗口在 10 秒内没有来到最前，未采集；请先点一下游戏
窗口再重试。」、退出码 2，且不会写出任何差异结果。成功进入采集后，四个按钮与 `title_band`
应仍为差异 0、原点 `(0, 0)`。

## Elevation check

现场确认：游戏客户端进程令牌 `TokenElevation = 1`（以管理员身份运行），而本程序不是。
Windows UIPI 因此拦截所有模拟输入：`PostMessage` 返回错误 5（拒绝访问），`SendInput` /
`SetCursorPos` 静默失效。此前用户看到的点击没有任何效果。程序现在会在采集/点击前检测权限，
不匹配时用中文说明并拒绝运行，而不是静默失败。

### 变更（file:line）

- `mhxy_trade/winapi.py:87-92` 新增 `ElevationMismatch(RuntimeError)` 与
  `ELEVATION_MISMATCH_MESSAGE`（含「游戏以管理员身份运行」「请右键以管理员身份重新打开终端，
  再运行本程序」）。
- `mhxy_trade/winapi.py:94-166` 新增 `token_elevated(pid)`、`current_process_elevated()`、
  `_token_elevated()` 与 `check_input_elevation(game_pid)`：ctypes 调用
  `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` → `OpenProcessToken(TOKEN_QUERY)` →
  `GetTokenInformation(TokenElevation)`；显式设置 64 位安全的 argtypes/restype，进程与令牌句柄
  都会关闭（当前进程伪句柄不关闭）。无法判断时返回 None 且不拦截；只有「游戏已提权且本进程
  未提权」才抛 `ElevationMismatch`。
- `tools/probe.py:101-108` 选中唯一窗口后、任何采集/点击之前调用
  `check_input_elevation(win.pid)`；不匹配时打印中文、退出码 2，不写差异结果。
- `tools/input_probe.py:69-75` 同样在任何采集/点击之前检查；不匹配时打印中文并退出 2。
- `tools/input_probe.py:46,97` 修复 `win32api.SetCursorPos(x, y)` →
  `SetCursorPos((x, y))`（pywin32 只接受一个元组）。
- `mhxy_trade/cli.py:27-28,209-212,252-254,463-465` `run` 命令取到游戏窗口后立即检查；
  `ElevationMismatch` 单独映射为退出码 2 并原样打印中文消息（不加「操作失败：」前缀）。
- 文档 `docs/superpowers/specs/2026-11-25-mhxy-auto-trade-design.md`：第 3 节约束与 6.6 操作
  各加一行「本程序必须以管理员身份运行；游戏客户端以管理员权限运行，普通权限进程的模拟输入
  会被 Windows UIPI 拦截。**[已验证]**」。
- `config.example.toml` 未改。

### 覆盖测试

- `tests/test_winapi_guards.py::test_check_input_elevation`（6 例，monkeypatch 两个令牌函数）：
  游戏已提权 + 本进程未提权 → `ElevationMismatch` 且消息含两段必需中文；双方都未提权、
  双方都提权、游戏未知、本进程未知 → 不抛。
- `tests/test_cli.py::test_run_refuses_without_capture_or_input_on_elevation_mismatch`：
  用 `ScriptedGame`（附 `.win.pid`）+ `game_factory`，检查抛错时退出码 2、中文消息、
  `game.calls == []`（无 capture/window_ok）、`game.actions == []`（无输入）。
- `tests/test_probe_foreground.py::test_main_refuses_before_capture_when_input_would_be_blocked`：
  `find_game_windows` / `check_input_elevation` 替身，退出码 2、`capture_client` 未被调用、
  未写报告。既有 probe 测试补了 `check_input_elevation` 的 no-op 替身，测试全程不查询真实
  进程/窗口/输入。
- `tests/test_input_probe.py`：`py_compile` 通过；AST 断言两处 `SetCursorPos` 都只传一个
  两元素元组。

### 命令与输出

```text
$ python -m pytest tests/test_winapi_guards.py tests/test_cli.py tests/test_probe_foreground.py tests/test_probe_regions.py tests/test_input_probe.py -q
49 passed in 0.72s
```

```text
$ python -m pytest -q
363 passed in 17.22s
```

### 用户需要现场复验

游戏客户端以管理员身份运行，所以请**右键终端 → 以管理员身份运行**，再执行：

```text
python tools/input_probe.py
```

预期不再出现「点击没有反应」而程序照常跑：权限检查通过后，按提示在 90 秒内点一下游戏窗口，
探测会真实切换「召唤兽 / 物品」视图；若忘记用管理员终端启动，程序会打印「游戏以管理员身份
运行……」并退出 2，不会再静默空点。

## Probe gate test strength

补齐评审指出的测试强度缺口：`tests/test_probe_foreground.py` 中 stubbed 的
`wait_for_foreground` 此前没有记录/断言，且主流程测试都在初始闸门失败处返回，从未进入
METHODS 采集循环，因此两个变异（删除初始 `ensure_foreground`、删除每次采集前的
`require_foreground`）都能存活。

### 变更（仅测试）

- `tests/test_probe_foreground.py:19` 新增 `_record(log, entry, value)` 动作日志助手。
- `tests/test_probe_foreground.py:62`（原主测试，`--no-click` 与普通两条参数化）：
  `wait_for_foreground`、`LiveGame.window_ok`、`capture_client`、`LiveGame.click` 全部写入
  同一个有序列动作日志；断言 `log == ["wait"]`（初始闸门恰好等待一次、且在所有采集/输入之前）、
  退出码 2、只写一条「未采集」记录且不含「静态区域差异」。
- `tests/test_probe_foreground.py:91` 新增
  `test_main_aborts_when_the_window_leaves_after_the_initial_gate`：初始闸门成功（等待返回
  True）后 `window_ok()` 变为 False；断言 `log == ["wait", "window_ok"]`、退出码 2、
  没有任何 capture/click 元组。
- `tests/test_probe_foreground.py:119` 新增
  `test_every_comparison_capture_is_preceded_by_a_foreground_check`：闸门成功后 METHODS 循环
  正常采集；断言精确序列
  `["wait", "window_ok", ("capture", "grab"), "window_ok", ("capture", "printwindow")]`，
  即每次 `capture_client` 前都先调用一次 `require_foreground`（`window_ok()`）。
- 未改生产代码（`tools/probe.py` 与上一提交一致）；未新增依赖；测试不触碰真实窗口/输入。

### 变异验证

临时删除 `tools/probe.py` 的初始 `ensure_foreground` 调用：4 个测试失败（初始等待变成
`window_ok`，日志首项错误）。恢复后临时删除 METHODS 循环里的 `require_foreground`：2 个测试
失败（采集前不再有 `window_ok`）。两次变异后都已恢复，`git diff -- tools/probe.py` 为空。

### 命令与输出

```text
$ python -m pytest tests/test_probe_foreground.py tests/test_probe_regions.py -q
9 passed in 0.20s
```

```text
$ python -m pytest -q
365 passed in 17.55s
```

## Elevation reach for enroll

评审指出：`run` 已检查权限，但四个 `enroll` 子命令仍会直接 `move_to()` / `capture()`，在这台
机器上同样会被 UIPI 静默拦截。本次把检查推广到所有会访问游戏窗口的 enroll 路径，并收紧两处断言。

### 变更

- `mhxy_trade/cli.py:215-221` 新增 `_require_input_game(game_factory)`：先 `_require_game`，
  再取窗口 pid 调 `check_input_elevation`；pid 未知（测试替身）时跳过。`ElevationMismatch`
  继续由 `main()` 映射为退出码 2 并原样打印中文消息。
- `mhxy_trade/cli.py:260` `run` 改用该助手（行为不变）。
- `mhxy_trade/cli.py:313,333,348,378` `enroll item` / `summon` / `variant` / `digits`
  的实时游戏路径改用该助手，在 `move_to` / `capture` 之前完成检查。
- `enroll item` / `summon` 的 `--from-png` 分支不调用 `_require_game`，也不做权限检查：
  完全不访问游戏（`mhxy_trade/cli.py:307-312,327-332` 未变）。
- `tools/input_probe.py:27` 删除未使用的 `imaging` 导入。
- `tests/test_cli.py:182` 的 `run` 权限拒绝测试改为精确断言
  `text.strip() == winapi.ELEVATION_MISMATCH_MESSAGE`，钉死「无 `操作失败：` 前缀」。
- `tests/test_probe_foreground.py:148` 的 `refuse(pid)` 现在记录入参，断言
  `seen == [fake_win.pid]`，确认检查拿到的是选中窗口的 pid。

### 新增测试

- `tests/test_cli.py:355` `test_enroll_live_path_refuses_without_input_on_elevation_mismatch`
  （4 例：item/summon/variant/digits）：检查抛错时退出码 2、消息精确等于
  `ELEVATION_MISMATCH_MESSAGE`、`game.calls == []`（无 move/capture/window_ok）、
  `game.actions == []`（无输入）。
- `tests/test_cli.py:375` `test_enroll_from_png_needs_no_game_and_no_elevation_check`：
  `--from-png` 路径退出 0，`check_input_elevation` 未被调用；`game=None` 使游戏工厂一旦被
  访问就抛错，从而证明完全没有游戏访问。
- 变异验证：临时让 `_require_input_game` 跳过 `check_input_elevation`，上述 4 例全部失败；
  恢复后 `git diff` 只包含本次预期改动。

### 命令与输出

```text
$ python -m pytest tests/test_cli.py tests/test_probe_foreground.py tests/test_probe_regions.py tests/test_input_probe.py -q
37 passed in 0.88s
```

```text
$ python -m pytest -q
370 passed in 17.61s
```

## Verified view switching

现场发现：游戏窗口刚激活、或操作者同时移动鼠标时，游戏会吞掉一次合成点击。此前 `TradeReader`
对“物品 / 召唤兽”标签只点一次就信任结果，被吞掉的点击会让召唤兽行从物品视图里读出，
整个交易被判为 unknown。标签点击是幂等的，因此改为“点击→等 `settle_s`→截图验证→最多重试，共 3 次”。

### 变更（file:line）

- `mhxy_trade/reader.py:41-42` 新增 `VIEW_SWITCH_ATTEMPTS = 3` 与视图中文名 `_VIEW_LABELS`。
- `mhxy_trade/reader.py:157-171` 新增 `TradeReader._switch_view(target)`：循环 3 次，每次调用既有的
  `_click()`（含 fresh-presence guard：`_check_stop()`、`window_ok()`、交易窗口存在、能识别视图）
  再 `_capture()` 验证；只有 `detect_view == target` 才返回该帧。3 次后仍失败抛中文 `ReadError`，
  消息点名目标视图（「连续 3 次点击“物品/召唤兽”后，交易窗口仍未切换到物品/召唤兽视图」）。
- `mhxy_trade/reader.py:59-60` 起始若在召唤兽视图，改用 `_switch_view("items")`。
- `mhxy_trade/reader.py:69` 读取召唤兽前改用 `_switch_view("summons")`，并直接用验证通过的帧读行。
- `mhxy_trade/reader.py:75` 召唤兽→物品的回路改用 `_switch_view("items")`。
- 金额、确认、交易、取消的点击未改动，仍是单次且带原验证。

### 工具同步

- `tools/probe.py:68-97` 新增 `switch_view(game, point, target, ...)`：点击标签→等待→截图→
  `ui_state.detect_view` 验证，最多 3 次；`view_of`/`sleep`/`click`/`on_click` 可注入，
  测试不接触真实窗口。返回 `(switched, last_frame)`。
- `tools/probe.py:229-240` 点击阶段的两个标签点击改用该助手，并在报告里附带「视图验证成功/失败」；
  仍然只点击 `btn_summons` 与 `btn_items` 两个视图标签。
- `tools/input_probe.py:28,121,127` 复用 `tools.probe.switch_view`，每种输入方式的“召唤兽”与
  “物品”点击都验证并最多重试 3 次，避免被吞一次点击就误判该输入方式不可用；
  仍然只点击这两个视图标签。

### 测试（全部使用假对象，不发送任何输入）

- `tests/fakes.py:92,114-120,237-239` 新增 `ScriptedGame.swallow_tab_clicks(n)`：接下来 n 次
  视图标签点击被游戏忽略，但仍记录为已发送动作。
- `tests/test_reader.py:99` `test_swallowed_first_tab_click_is_retried`：第一次“召唤兽”点击被吞，
  重试成功；物品与召唤兽读取均正确，且恰好向“召唤兽”标签发送 2 次点击（第 1 次被吞、第 2 次成功）。
- `tests/test_reader.py:113` `test_three_swallowed_tab_clicks_raise`：3 次全被吞，
  抛 `ReadError` 且只发送 3 次点击，消息含「召唤兽」。
- `tests/test_reader.py:124` `test_tab_retry_honours_the_stop_hotkey_between_attempts`：
  第一次点击后被吞、停止热键在第二次尝试前触发；guard 拒绝第二次点击，只有 1 次点击。
- `tests/test_reader.py:138` `test_tab_retry_sends_no_click_after_the_trade_window_closes`：
  第一次“物品”点击被吞，随后交易窗口关闭；guard 的新鲜截图在重试前发现窗口消失，未发送第 2 次点击。
- `tests/test_probe_foreground.py:88` `test_switch_view_retries_a_swallowed_click`：
  假 game 第一次点击被吞、第二次成功；恰好 2 次点击、2 次截图。
- `tests/test_probe_foreground.py:98` `test_switch_view_gives_up_after_three_swallowed_clicks`：
  3 次全吞后返回失败，恰好 3 次点击、绝不发第 4 次。

### 命令与输出

```text
$ python -m pytest tests/test_reader.py tests/test_probe_foreground.py tests/test_probe_regions.py tests/test_input_probe.py -q
29 passed in 4.84s
```

```text
$ python -m pytest tests/test_reader.py tests/test_probe_foreground.py -q -k "swallowed or retry or switch_view" -v
6 passed, 20 deselected in 1.16s
```

```text
$ python -m pytest -q
376 passed in 18.40s
```

### 说明

- 未新增依赖；测试全程使用 `ScriptedGame` / `_TabGame` 等假对象，不捕获真实窗口、不发送真实输入。
- 未改动除视图切换外的任何读取步骤或点击。

## View-switch verification retry

评审指出一个命名风险：读者在验证截图无法识别视图时直接中止，没有像 probe 那样把它当成
“不是目标视图”继续重试。两种输入路径因此不一致。另修复 `tools/input_probe.py` 中两个绕过
`LiveGame.click` 的点击助手不检查前台的问题——新增的重试最多会连点 3 次，若窗口已经离开前台，
不能继续发送。

### 变更（file:line）

- `mhxy_trade/reader.py:165-177` `_switch_view` 的每次验证直接调用 `detect_view(frame)`：
  - `ValueError`（无法识别视图）视为“不是目标视图”，在**同一帧**仍能匹配交易窗口标题栏
    （`trade_window_present(frame)` 为真）时 `continue` 重试；
  - 若同一帧里交易窗口已不存在，抛出既有的中文窗口关闭 `ReadError("交易窗口已关闭，已停止输入")`，
    不再发送点击；
  - `detect_view` 正常返回但视图不等于目标时，仍按原逻辑重试；
  - `_guard_input` 完全未改：它在点击前自己的 `detect_view` 失败仍按原样抛
    `ReadError("无法识别交易窗口当前的视图")`。
- `tools/input_probe.py:41-43` 新增 `_require_foreground(game)`：`game.window_ok()` 为假时抛
  `winapi.GameWindowNotReady("游戏窗口已不在最前或已关闭，未发送输入")`，由既有异常处理打印
  原中文提示「游戏窗口已不在最前或已关闭，停止。」并终止。
- `tools/input_probe.py:52-76` `_click_setcursor` 与 `_click_postmessage` 改为接收 `game`，
  在发送任何光标移动/消息前后检查前台；`_click_setcursor` 若在按下与抬起之间窗口离开前台，
  会先抬起左键再失败关闭（与 `LiveGame.click` 一致）。
- `tools/input_probe.py:126-130` 两个方法列表项传入 `game`；仍然只点击“召唤兽/物品”两个视图标签。

### 测试（假对象，不发送任何输入）

- `tests/fakes.py:93,123-129,236-238` 新增
  `ScriptedGame.make_view_unknown_on_captures(*indices)`：指定的截图序号返回“标题栏仍在、
  但无法识别视图”的帧（内部用 `popup_overlay`），区别于窗口已关闭。
- `tests/test_reader.py:152` `test_unrecognizable_verification_frame_is_retried`：
  第一次召唤兽验证截图无法识别但窗口仍在 → 继续重试，第二次成功；召唤兽读取正确，
  恰好向召唤兽标签发送 2 次点击。
- `tests/test_reader.py:164` `test_unrecognizable_verification_on_all_attempts_raises`：
  3 次验证截图全部无法识别且窗口仍在 → `ReadError`，恰好 3 次点击，无第 4 次。
- `tests/test_reader.py:174`
  `test_unrecognizable_verification_with_closed_window_raises_without_another_click`：
  第一次验证截图里交易窗口已关闭 → 立即 `ReadError`（含「交易窗口已关闭」），只有 1 次点击。
- `tests/test_input_probe.py:32` `test_click_helpers_require_the_window_to_stay_in_front`：
  AST 断言 `_click_setcursor` / `_click_postmessage` 都调用 `_require_foreground`，
  且该守卫调用 `game.window_ok()`；无需导入 pywin32 脚本即可固定该行为。

### 命令与输出

```text
$ python -m pytest tests/test_reader.py tests/test_input_probe.py tests/test_probe_foreground.py -q
32 passed in 5.49s
```

```text
$ python -m pytest tests/test_reader.py tests/test_input_probe.py -q -k "unrecognizable or require_the_window" -v
4 passed, 18 deselected in 0.82s
```

```text
$ python -m pytest -q
380 passed in 19.65s
```

### 说明

- 未新增依赖；测试不接触真实窗口、不发送真实输入。
- 除上述验证重试与前台检查外未改行为。






## Enroll foreground wait

- 录入命令（item / summon / variant / digits）现在与 run 一样，在调用任何游戏接口前等待游戏窗口到最前
  （读取 `cfg.foreground_wait_s`，默认 10 秒），超时则以退出码 2 和中文提示「……未执行录入……」结束，不发送任何输入。
- `--from-png` 路径不等待、不访问游戏窗口；`run` 的前台等待行为（可由停止热键取消）保持不变。
- `mhxy_trade/winapi.py` 中面向用户的异常文本（窗口未就绪、客户区、SendInput、鼠标按下/松开等）全部改为中文。


## Touching digit splitting

现场问题：`python -m mhxy_trade enroll digits --font qty --text 10 --box qty:0` 报
「框里有 1 个字形，但文字“10”是 2 个字符」。原因是 `1` 和 `0` 在某一列通过像素相连，
不存在整列都是底色的间隙，`segment_glyphs` 只返回 1 段。CLI 走的是
`mhxy_trade/enroll.py:79` 的 `enroll_digits`，不是只被测试使用的 `enroll_sample`；
现在两处都通过 `segments_for_enrollment` 使用操作者给的字符数（`expected=len(text)`）。

### 算法

- `mhxy_trade/digits.py:67` `_split_at_valleys(fg_columns, parts)`：在整体墨迹跨度上做区间 DP。
  切分列本身当作分隔符，不属于任何一侧，因此单像素接触列可以被干净地丢掉。主代价是
  `parts-1` 个切分列的墨迹像素总数；主代价相同时，次代价取各段宽度与平均宽度的平方偏差
  （即向均匀间距靠拢）。每个返回段必须非空且至少含一个前景像素；总列数不足 `2*parts-1` 时返回空。
- `mhxy_trade/digits.py:165` `segment_glyphs(box, expected=None)`：
  - `expected is None` 时完全保持原来的“整列都是底色”切分；
  - 先做零间隙切分；若段数已经 `>= expected`，原样返回（干净的 `100` 和“段数不匹配”仍走旧路径，
    不匹配仍由调用方的计数检查拒绝）；
  - 只有零间隙段数少于 `expected`（即有字形粘连）时，才在整体墨迹跨度上调用
    `_split_at_valleys`，每段再裁到自己的外接框；失败则回退到旧段，让计数检查报错。
- `mhxy_trade/digits.py:187` `segments_for_enrollment` 是两处录入的共同入口：
  干净的零间隙样本原样返回、不提示；只有“零间隙段数少于 `len(text)`”发生粘连切分时才要求人工确认
  （见下方 “Touching digit confirmation”）。`mhxy_trade/digits.py:284`
  `enroll_sample(box, store, font, text, confirm=None)` 与 `mhxy_trade/enroll.py:79`
  `enroll_digits(..., confirm=None, input_fn=None)` 都走这条路径；计数检查仍在写任何字模之前执行，
  原子性不变。
- `mhxy_trade/digits.py:266` `read_number`：仍先做零间隙切分。每段先尝试精确匹配；匹配不到时，
  把它当作一个连通墨迹跨度，在“局部墨迹极小列”（`col <= 左右邻列`）处递归二分，每侧裁到自己的
  外接框后继续解析，最多 3 层（`_MAX_SPLIT_DEPTH = 3`，`digits.py:212`）。只有某一段恰好存在一个
  有效切分时才接受；0 个或 >=2 个有效切分都返回 `unreadable`，绝不猜。所有段都解析成功且拼接结果
  是数字，才返回 `number`。

### 测试（全部用 fixtures 里的真实字模，不接触真实窗口/输入）

- `tests/test_digits.py:64` `test_enroll_sample_splits_two_touching_glyphs_after_confirmation`：
  把 qty 的 `1` 和 silver 的 `0` 粘贴在空白 qty 框内，中间只留 1 列并用 1 个前景像素连接（因此没有
  整列是底色）。`enroll_sample` 在人工确认后切成 2 段，存下 `1`、`0`，且像素与源字模完全一致。
- `tests/test_enroll.py:108` `test_enroll_digits_splits_touching_10_after_confirmation`：同样构造，
  走 CLI 实际调用的 `enroll_digits(..., "qty", "10", input_fn=...)`，验证现场报错路径已修复。
- `tests/test_digits.py:131` `test_read_number_splits_two_touching_glyphs`：先用 fixture 04 的
  分离样本录入 `1`、`0`，再读取 `1` 与 `0` 单像素接触的框，得到 `NumberRead("number", 10)`。
- `tests/test_digits.py:140` `test_read_number_rejects_a_segment_with_two_valid_splits`：
  `0 1 0` 单像素粘连，两个接缝都能切出有效解析；结果必须是 `unreadable`。
- `tests/test_digits.py:151` `test_read_number_rejects_a_touching_span_needing_more_than_three_levels`：
  9 个真实字形单像素粘连成一个跨度，无法在 3 层内完整解析（同时也会命中多切分保守拒绝）；
  结果 `unreadable`。
- `tests/test_digits.py:161` `test_every_touching_01_sequence_is_unreadable_or_numerically_correct`：
  遍历所有长度 1-5 的 `{0,1}` 序列（62 个）并单像素粘连；每个结果要么 `unreadable`，要么数值正确。
- 原有的干净间隙测试（`100`、单字形、空白、光标导致的 unreadable、长度不匹配）全部保持通过。

### 命令与输出

```text
$ python -m pytest tests/test_digits.py tests/test_enroll.py tests/test_reader.py tests/test_runner.py -q
88 passed in 15.18s
```

```text
$ python -m pytest -q
393 passed in 20.18s
```

### 仍需现场确认

- 没有拿到真实 `10` 框的截图（已请求但未提供）。上面所有“粘连”都是把 fixture 里的真实字模粘贴成
  单像素接触来验证的；真实游戏里两字的接触列、`1`/`0` 的列墨迹分布、以及 `0` 的内部空洞是否比接触列
  更低，都还没有实测。若接触列不是局部极小列，`read_number` 仍会保守地返回 `unreadable`；
  `enroll_digits` 则依赖 `_split_at_valleys` 选中的低墨迹列，真实字体下可能切偏。
- fixtures 里没有 qty 字体的 `0`（qty 框只出现过 `1`）。测试里的 qty “10” 用的是 silver 字体的
  `0` 像素，字号/轮廓可能与真实 qty `0` 不同；需要真实截图确认 qty `0` 的宽度和列分布。
- 建议用真实 `10` 框补一张截图后，重跑
  `python -m mhxy_trade enroll digits --font qty --text 10 --box qty:0`，再读取一个真实的数量框
  确认 `read_number` 返回 `number, 10`。
- 读取遵循“恰好一个有效切分才接受”的规则：2 字和 4 字全粘连（如 `10`、`1001`）可能因唯一的平衡
  切分而成功；3 字和 5 字全粘连（如 `100`、`10010`）会因存在多个有效切分而 `unreadable`。属性测试
  覆盖了全部 62 个长度 1-5 的 `{0,1}` 序列，未发现错误数字。
- 未新增依赖；未改 margin 裁剪、背景色选择或 `blank` 语义；所有消息仍为中文。


## Touching digit confirmation

### 问题（评审 Medium）

当 `len(text)` 大于框内真实字形数时，`_split_at_valleys` 会强行把跨度切成 `len(text)` 段，计数检查
因此必然通过。实测：qty 框里只有 `1`，`enroll_digits(..., "10")` 不报错，把 `1` 的残片存成
`1`（1×1 裁剪）和 `0`（10×2 裁剪），属于静默错录，违反 `mhxy_trade/enroll.py:1-7` 的
“绝不静默写入字模”约定。

### 修复

- `mhxy_trade/digits.py:187` `segments_for_enrollment(box, text, confirm=None)` 成为两处录入的共同入口：
  - 先做零间隙切分；只要零间隙段数 `>= len(text)`（干净的单个/带间隙样本）就原样返回，绝不提示；
  - 只有零间隙段数少于 `len(text)`、且 `_valley_segments` 确实切出 `len(text)` 段时才要求确认；
  - `confirm is None` → `ValueError("框内字形粘连，无法自动确认位数；请交互运行时确认")`；
  - `confirm(prompt)` 返回 False → `ValueError("未确认字形粘连切分，没有录入任何字模")`；
  - 两种情况都在任何 `add_glyph` 之前抛出，store 保持不变；
  - prompt 含切分前检测到的段数、操作者给的 `text`、切分列（trimmed interior 的绝对列号），
    并以 `[y/N]: ` 结尾。
- `mhxy_trade/digits.py:284` `enroll_sample(box, store, font, text, confirm=None)`：参数顺序改为
  与 `enroll_digits`、`read_number` 一致的 box-first；未确认时抛 `ValueError`。
- `mhxy_trade/enroll.py:79` `enroll_digits(..., confirm=None, input_fn=None)`：默认 confirm 用
  `input_fn or input` 打印并读入一行；`y`/`yes`/`是` 为 True，EOF/OSError 或其它答案为 False。
  被拒时转成 `EnrollError`，CLI 仍以中文「录入失败：…」退出。
- `mhxy_trade/cli.py:386` `_cmd_enroll_digits` 把 `input_fn` 传入；`cli.py:464`
  `main(..., input_fn=None)` 允许测试/非交互调用注入 stdin 实现。

### 测试

- `tests/test_digits.py:81` `test_enroll_sample_refuses_a_short_box_without_confirmation`：
  框里只有 `1`、`text="10"`、`confirm=None` → `ValueError`，store 为空。
- `tests/test_digits.py:93` `test_enroll_sample_refuses_a_rejected_short_box_split`：
  `confirm=False` → `ValueError`，store 为空。
- `tests/test_digits.py:103` `test_enroll_sample_confirmed_short_box_is_the_human_verified_path`：
  `confirm=True` → 写入（明确记录为人工确认路径）。
- `tests/test_digits.py:111` / `:122`：干净的 `10` 和 `100` 不调用 confirm；
  `tests/test_enroll.py:146` / `:159`：`enroll_digits` 同样不提示。
- `tests/test_enroll.py:125` `test_enroll_digits_refuses_a_short_box_split_when_declined`：
  `input_fn` 返回 `n` → `EnrollError`，store 为空。
- `tests/test_enroll.py:135` `test_enroll_digits_writes_a_confirmed_short_box_split`：
  `input_fn` 返回 `y` → 写入。
- `tests/test_cli.py:344` `test_cli_enroll_digits_confirms_a_touching_split`：
  注入 `input_fn` 返回 `n` → 退出码 2、无字模；返回 `是` → 退出码 0、存入 `1`/`0`；
  prompt 含「检测到 1 段」和「切分列」。
- 读取行为不变（仍只接受唯一有效切分）。

### 命令与输出

```text
$ python -m pytest tests/test_digits.py tests/test_enroll.py tests/test_cli.py tests/test_reader.py tests/test_runner.py -q
133 passed in 17.29s
```

```text
$ python -m pytest -q
404 passed in 20.97s
```

### 说明与仍需现场确认

- 本次只改了录入确认路径与测试；未新增依赖，未改 margin/背景/blank 语义，未接触真实窗口或输入。
- 真实 `10` 框的截图仍未提供；qty 字体的 `0` 仍用 silver `0` 像素模拟。现场确认项同上一节：
  真实接触列是否是最低墨迹列、qty `0` 的列分布、以及
  `enroll digits --font qty --text 10 --box qty:0` 在真实画面下的切分位置。
- 人工确认只能防止“操作者把位数说错”；确认框内容会明确显示切分前列数、目标数字和切分列，
  操作者需要自己核对交易框。


## Read-error detail

现场问题：一次实时 observe 运行只记录了 `{"kind":"rejected","reasons":["READ_ERROR"], ...}`，
没有说明是哪一步读取失败，操作者无法诊断。`TradeReader` 抛出的 `ReadError` 本来都带中文步骤说明，
但 runner 在 R5 分支把异常消息丢弃了。

### 变更（file:line）

- `mhxy_trade/runner.py:79-81` `run_once` 的 `except ReadError as exc` 把异常传给 `_handle_read_error(exc)`。
- `mhxy_trade/runner.py:189-209` `_handle_read_error(exc)` 统一构造
  `reasons = ("READ_ERROR", str(exc))`（`"READ_ERROR"` 仍在首位），空消息时使用中文回退
  「读取交易窗口失败（未提供详细原因）」；五个返回分支全部沿用该 `reasons`。控制流、取消/中止语义与
  outcome kind 均未改变。
- `mhxy_trade/reader.py:214` `_guard_input` 的窗口检查消息改为
  「发送输入前游戏窗口丢失、被遮挡或交易窗口已关闭」。
- `mhxy_trade/reader.py:228` `_require_window` 的窗口检查消息改为
  「读取过程中游戏窗口丢失、被遮挡或交易窗口已关闭」。
- 其余 `ReadError` 消息经核对均已点名失败步骤：悬停提示未消失（含物品名）、交易窗口已关闭、
  连续 3 次点击后视图未切换（含目标视图名）、已按下停止热键、无法截取游戏画面、无法识别当前视图。

### 测试

- `tests/test_runner.py:107` `_FailingReader` 默认抛出 `ReadError("测试原因")`，可自定义消息。
- `test_read_error_cancels_when_window_present`：断言 `reasons == ("READ_ERROR", "测试原因")`，
  取消点击仍发生，并断言 logbook 收到完全相同的 reasons。
- `test_read_error_aborts_when_window_lost`：窗口丢失时 `aborted`、无点击、reasons 含详细消息。
- 新增 `test_read_error_in_observe_mode_reports_detail_without_clicking`：observe 模式
  `rejected`、无点击、reasons 与 logbook 一致。
- 新增 `test_read_error_empty_message_uses_a_chinese_fallback`：空消息时第二项为中文回退。

### 命令与输出

```text
$ python -m pytest tests/test_runner.py tests/test_reader.py -q -k "read_error or read_errors or swallowed or retry or switch_view or unrecognizable or window_lost"
13 passed, 45 deselected in 3.22s
```

```text
$ python -m pytest -q
406 passed in 22.32s
```

### 说明

- 未改控制流、取消/中止语义或 outcome kind；未新增依赖；测试全程不接触真实窗口/输入。

## Shape matching and icon overlays

基于实盘截图 `logs/20261126/222307-a.png`（`reasons` 含 `UNKNOWN_ITEM`、`QTY_UNREADABLE`、
`OTHER_SILVER_UNREADABLE`）确认的两个问题：录入时对侧格子有堆叠数量角标、交易时没有；录入用的
己方银色框是聚焦背景 `≈(204,200,224)`，对侧银色框是未聚焦背景 `≈(184,180,224)`。字形逐像素
RGB 比对因此失配。本次改为“形状精确匹配 + 忽略固定角标区域”。

### 变更（file:line）

- `mhxy_trade/digits.py:217` 新增 `_glyph_mask`：对字形原始裁剪调用既有的 `_foreground`，
  返回 `(pixel != 背景色).any(axis=2)` 的布尔前景掩码。背景色仍由“框内出现次数最多的颜色”
  规则选择；掩码在比较时现算，存储的仍是原始裁剪（供人工查看）。
- `mhxy_trade/digits.py:228` `_match_glyph` 改为比较掩码：先要求掩码形状相同，再要求每个布尔
  完全相同（`np.array_equal`）。0 个命中或多于 1 个命中都返回 `None`，由原有 `_parse_span`
  继续走山谷切分/歧义拒绝，最终报 `unreadable`。
- `mhxy_trade/templates.py:33` 新增 `_ICON_OVERLAY_SIZE=24` 与哨兵值 `(0,0,0)`；
  `:37` 新增 `mask_icon`：把 52×52 图标裁剪的左上 24×24（堆叠数量角标）和右上 24×24
  （锁定标记）填成哨兵，其余像素原样保留。小于 24×24 的合成测试图不做处理（没有角标几何）。
- `mhxy_trade/templates.py:67` `_Section` 接受可选 `transform`，在载入、写入、匹配前统一应用；
  `:120` 仅 icons 分区传入 `mask_icon`，summons/glyphs 仍为恒等变换（字形继续存原始裁剪）。
  `add_icon` 的重复像素检查经 `_Section.match` 同样先掩码。
- `mhxy_trade/recognize.py:23` `read_item_icons` 先对每个格子裁剪和空槽参考图分别调用
  `mask_icon` 再做空槽比较与模板匹配（空槽两角本来没有角标，掩码对比较结果无影响）。

### 掩码定义与“仍为精确匹配”的理由

- 字形掩码 `M(p) = any(p[c] != B[c])`，其中 `B` 是框内出现次数最多的颜色。聚焦/未聚焦只改变
  `B` 的具体 RGB 值，不改变“哪些像素是背景”这一布尔集合；因此同一数字在两种框状态下掩码
  完全相同。
- 比对条件是“掩码形状相同且逐布尔相同”，没有任何容差、距离或最近邻：差一个布尔即不匹配。
  多个已知字模同时命中仍是歧义，返回 `unreadable`，规则未放宽。
- 图标只屏蔽两个固定 24×24 角区；角区之外的每个像素仍按原有 SHA-1 像素键 + `np.array_equal`
  精确比较，因此不同物品图标不会因角区屏蔽而误配。

### 测试（全部使用 fixture/合成图，无真实窗口或输入）

- `tests/test_digits.py:190`：用 fixture 04 的己方银框取“0”，把背景重染为聚焦色
  `(204,200,224)` 后录入，再分别以聚焦色和重染的未聚焦色 `(168,164,208)` 读取，均得到 `0`。
- `tests/test_digits.py:203`：录入“0”后把掩码中一个内部前景像素改为背景（掩码差 1 位），
  读取必须为 `unreadable`。
- `tests/test_digits.py:223`：用 Pillow 默认字体逐字渲染 0-9，经 `segment_glyphs` +
  `_foreground` 得到十个掩码，断言 `(shape, bytes)` 两两不同。
- `tests/test_templates.py:91`：在真实图标左上角画合成堆叠角标后录入，可与无角标图标互相匹配。
- `tests/test_templates.py:102`：带角标的已录入图标仍不匹配另一个真实物品图标。
- `tests/test_recognize.py:28`：在整帧的格子裁剪上画角标，`read_item_icons` 仍识别为已知物品。
- 原有干净间隙、粘连切分、歧义拒绝、悬停格 unknown、空槽检测等测试全部保持通过。

### 命令与输出

```text
$ python -m pytest tests/test_digits.py tests/test_templates.py tests/test_recognize.py -q
36 passed in 2.81s
```

```text
$ python -m pytest -q
412 passed in 22.59s
```

实盘数据核验（用 `logs/20261126/222307-a.png` 的对侧银色框，先重染成聚焦色录入“0”，再读
原始未聚焦框）：

```text
$ python -c "... enroll_sample(focused, store, 'silver', '0'); read_number(box, 'silver', store) ..."
focused enrol read focused: NumberRead(kind='number', value=0)
focused enrol read LIVE unfocused: NumberRead(kind='number', value=0)
```

### 实盘复检步骤

1. 在己方银色框处于聚焦状态时重新录入数字字模（`python -m mhxy_trade enroll digits --font silver
   --text <数字>`），确保模板来自本次修复后的 `data/glyphs/`。
2. 对同一物品重新录入图标（`python -m mhxy_trade enroll item <物品名>`），录入时无论对侧显示
   堆叠数量 n 或锁定标记，均会存入屏蔽角标后的像素。
3. 让对侧放入同一物品（堆叠数量改为 1，最好无锁定标记），运行
   `python -m mhxy_trade run --mode observe`。
4. 查看当天 `logs/<日期>/<时间>-*.json`：不应再出现 `UNKNOWN_ITEM`、`QTY_UNREADABLE`、
   `OTHER_SILVER_UNREADABLE`；对应 item 应解析出正确名称/数量，对侧银两应为 `0` 或正确数值。

## Caret-tolerant silver enrolment

实盘发现银色框是文本输入框：框中文字后有一条闪烁的输入光标，且用户输入的前导 `0` 不会被显示
（输入 `01234` 游戏只显示 `1234`）。原有 `enroll digits` 只截一帧，可能把光标录成字模（现有
字模里 `0` 就是 1×1 的切条），导致对侧银色框明明显示 `0` 却读成 `unreadable`。

- **轮询取无光标帧**：`mhxy_trade/enroll.py:80` 新增 `_poll_capture()`，按注入时钟每隔
  `settle_s` 截取一次，直到 `step_timeout_s`；优先采用零间隙段数恰好等于 `len(text)` 的第一帧
  （无光标、无粘连）。只有零间隙段数偏少、且谷底切分正好得到 `len(text)` 段时，才回退到原有的
  人工确认流程（`mhxy_trade/digits.py:198` `confirmed_valley_segments()`）。
- **拒绝不可信字形**：`mhxy_trade/digits.py:228` `implausible_glyph_index()` 检查每个已切分
  字形，宽 < 2 或高 < 5 即视为光标切条/噪点；`enroll_digits`（`mhxy_trade/enroll.py:150`）
  按位置报中文 `EnrollError`，不写入任何字模。单这一条即可拦住现有的 1×1 `0`。
- **前导 0 提示**：`mhxy_trade/digits.py:188` `_split_prompt()` 在零间隙段数少于文字长度且文字
  以 `0` 开头时，附加“游戏输入框可能隐藏了开头的 0”的中文提示，引导操作者回答 `n`。
- **CLI 接入**：`mhxy_trade/cli.py:386-402` 改为传入一个每次调用都重新截取并裁剪银色/数量框的
  `capture_box()`，由 `enroll_digits` 轮询；原有停放、settle 与前台检查不变。

其余行为保持不变：确认门、长度/重复字符/像素冲突检查、先检查后写入的原子性、按形状匹配。

测试（`tests/test_enroll.py:222-271`，全部为合成帧，无真实窗口/输入）：

```text
$ python -m pytest tests/test_enroll.py tests/test_digits.py tests/test_cli.py -q
84 passed in 4.53s
```

```text
$ python -m pytest -q
416 passed in 23.16s
```

## Enrol polling foreground guard

录入数字时现在会在 `step_timeout_s` 内反复截屏，若期间游戏窗口失去前台或关闭，遮挡后的画面
不能成为字模。

- `mhxy_trade/cli.py:27` 引入 `GameWindowNotReady`；`mhxy_trade/cli.py:398-405` 的
  `capture_box()` 在每次 `game.capture()` 之前先检查 `game.window_ok()`，不就绪即抛出
  `winapi.GameWindowNotReady`（中文消息），由 `main()` 既有的 `RuntimeError` 分支映射为
  “操作失败”/退出码 2，且不写入任何字模。
- 测试 `tests/test_cli.py::test_cli_enroll_digits_stops_when_window_leaves_during_poll`：
  假游戏在第一帧之后的第二次前台检查变为不就绪，录入中止、退出码 2、模板库为空。
- 同时更新 `test_live_enroll_waits_for_foreground_then_proceeds` 的轮询计数：数字录入新增一次
  截屏前的前台检查。

```text
$ python -m pytest tests/test_cli.py -q
36 passed in 1.37s
```

## Per-trade console summary

现场问题：observe 运行时控制台只打印启动行，每笔交易的结果只写进 JSON 日志，操作者以为程序没有动作。
现在每写入一条交易记录，就在 stdout 追加一行中文摘要。

### 变更（file:line）

- `mhxy_trade/cli.py:33-103` 新增 `_KIND_ZH` / `_REASON_ZH` 中文对照表与
  `format_outcome(outcome, reading) -> str`：类型译为成交/观察/已填价/拒绝/已取消/中止；总价缺失显示「无」；
  物品显示 `名称×数量`（空格跳过、无名显示「未知物品」）；召唤兽显示名称（未知显示「未知召唤兽」）；
  原因译为中文、未知原因原样保留，格式为 `｜原因：...`；对方银两缺失显示「未知」。
  字段缺失时不抛异常（`getattr` + None 判断）。
- `mhxy_trade/cli.py:106-115` 新增 `_SummaryLogbook` 代理：先调用真实 `Logbook.record`，再打印摘要。
- `mhxy_trade/cli.py:382-383` `run` 命令改用 `_SummaryLogbook(Logbook(cfg.log_dir))`；
  `runner.Logbook` Protocol 未变，注入 stub logbook 的测试不受影响；`Logbook` 本体未改。

### 测试

- `tests/test_cli.py:309-357`：`format_outcome` 覆盖 observed（物品/召唤兽/总价/对方银两）、
  rejected 两个已知原因的中文翻译、未知原因原样保留、aborted 无 reading（无/未知）、
  未知物品/召唤兽、completed。
- `tests/test_cli.py:360-410` `test_run_prints_one_summary_line_and_still_writes_the_log`：
  用 `ScriptedGame` 呈现一笔真实可读交易（精魄灵石×1、总价 100），断言 stdout 恰好一行
  `本笔结果：` 且含「观察」「总价 100」，并断言 tmp `logs/` 下真实 `Logbook` 写出了
  `kind == "observed"` 的 JSON。全程不接触真实窗口/输入。

### 命令与输出

```text
$ python -m pytest tests/test_cli.py tests/test_logbook.py -q
52 passed in 2.59s
```

```text
$ python -m pytest -q
424 passed in 22.97s
```

## Double-confirm window absence

现场问题：一次 fill-mode 运行以 `READ_ERROR：交易窗口已关闭，已停止输入` 中止，但报警截图
`logs/20261126/230115-a.png` 显示交易窗口仍然打开、物品与对方勾选都在。说明单次 `grab` 截图
会因撕裂/重绘短暂漏掉交易窗口，读者却据此判定窗口已关闭。同界面的 observe-mode 运行正常。

### 变更（file:line）

- `mhxy_trade/reader.py:217-238` 新增 `TradeReader._confirm_trade_window(frame)`：
  - 帧里能看到交易窗口 → 原样返回该帧，不额外截图（正常路径行为不变）；
  - 看不到 → 先 `_check_stop()`，用注入时钟 `sleep(cfg.settle_s)`，再次 `_check_stop()`，
    然后 `_capture()`（其前后各做一次 `window_ok()`，失败按既有窗口丢失消息关闭）；第二帧
    能看到窗口则返回第二帧（瞬时缺失被忽略），否则返回 `None`（确认已关闭）。
  - 说明：`settle_s` 来自配置且使用注入时钟，测试不真实等待。
- `mhxy_trade/reader.py:212-215` `_guard_input` 的输入前检查改为调用该助手：`None` 才抛既有的
  `ReadError("交易窗口已关闭，已停止输入")`；第二帧恢复时继续用第二帧做 `detect_view`，随后
  照常发送 move/click。`stop` 在等待前后都检查，等待期间触发则不发送任何输入。
- `mhxy_trade/reader.py:165-179` `_switch_view` 的验证截图同样先经过该助手：`None` 抛出同一
  中文 `ReadError`，不再发送点击；第二帧恢复时按普通验证帧继续（能识别且为目标视图则接受，
  否则按原逻辑重试）。`_switch_view` 原有的“无法识别视图”重试语义保留。
- 未改 `TradeRunner._wait_for_window_gone`（等待语义不变）、tooltip/窗口丢失文案、控制流或
  取消/中止语义；未新增依赖。

### 测试（全部使用 `ScriptedGame` 假对象，不接触真实窗口/输入）

- `tests/fakes.py:94,136-142,240-241` 新增 `ScriptedGame.make_trade_window_absent_on_captures(*indices)`
  与 `_absent_captures`：指定截图序号返回“交易窗口已关闭”的帧，但窗口实际仍打开，模拟单次
  `grab` 撕裂/重绘造成的瞬时缺失。
- `tests/test_reader.py:272` `test_guard_ignores_one_transient_missing_window`：guard 第 1 次截图
  缺失、复查截图恢复 → 不抛错、move 照常发送、交易读取成功。
- `tests/test_reader.py:282` `test_guard_raises_when_both_captures_lack_the_window`：两次截图都缺失
  → 既有 `ReadError`（含「交易窗口已关闭」）、没有任何输入、只发生 3 次截图。
- `tests/test_reader.py:293` `test_guard_stop_during_the_double_confirm_sends_no_input`：等待期间
  停止热键触发 → 第二次截图都不再发生、无输入、`ReadError`。
- `tests/test_reader.py:306` `test_switch_view_ignores_one_transient_missing_window`：点击“召唤兽”后
  第一次验证截图缺失、复查恢复 → 正常读出行、不会为了确认再点一次。
- `tests/test_reader.py:318` `test_switch_view_raises_when_both_captures_lack_the_window`：两次验证
  截图都缺失 → 既有「交易窗口已关闭」`ReadError`，不再发送第二次点击。

### 命令与输出

```text
$ python -m pytest tests/test_reader.py -q
24 passed in 6.83s
```

```text
$ python -m pytest -q
429 passed in 25.36s
```

### 说明

- 只有“截图看不到交易窗口”的两处输入守卫会多截一张；窗口正常时完全不增加截图。
- 游戏窗口本身丢失时仍在等待前后 `window_ok()` 失败关闭，不会继续发送输入。
- 未新增依赖；测试全程不接触真实窗口/输入。

## Reliable view switch

现场假设：游戏窗口刚获得前台时，游戏会吞掉最初的合成点击，或需要一个“游戏内”的聚焦点击。
`tools/input_probe.py` 的一次运行切换成功、后一次在同一健康且最前的窗口上失败，fill 模式也曾
报「连续 3 次点击“召唤兽”后，交易窗口仍未切换到召唤兽视图」。

### 变更（file:line）

- `mhxy_trade/layout.py:29-35,157-165` 新增 `_WARMUP = (900, 580)` 与 `warmup_point()`：
  客户区坐标上的空地，避开了交易框（x<=606, y<=428）、左侧面板（x<107）、右侧图标列/任务追踪
  （y<=320）、右下圆形按钮（x>=960, y>=690）、底部聊天区（y>=648）与底部快捷栏（y>=755）。
  在 fixture 01 中该点 11×11 邻域是草地场景像素：40+ 种不同颜色，中心像素 `(102,147,50)`，
  不是平坦的 UI 面板。`tests/test_layout.py` 固定了“避开所有面板”和“fixture 01 场景像素”两条断言。
- `mhxy_trade/reader.py:44-45` `VIEW_SWITCH_ATTEMPTS = 4`、`TAB_CLICK_GAP_S = 0.15`。
- `mhxy_trade/reader.py:161-194` `_switch_view`：每次尝试点标签、0.15 秒后再点同一标签（第一次已
  生效时第二次是无害空操作）、等 `cfg.settle_s`、截图验证；第一次失败且尚未预热时，先向
  `warmup_point()` 发送且只发送一次预热点击（同样经过 `_guard_input`，尊重 `stop`/`window_ok()`、
  等待 `settle_s`），再继续剩余尝试；最多 4 次尝试，全失败仍抛原来的中文 `ReadError`。
- `mhxy_trade/reader.py:209-214` `_click` 增加可选 `settle_s` 参数，仅用于标签双击的 0.15 秒间隔；
  其余调用行为不变。
- `tools/probe.py:39-41,69-99` `switch_view` 同步：默认 4 次尝试、每次双击、首次失败后一次预热点击
  （默认 `layout.warmup_point()`，可用 `warm_up` 注入），全部使用其既有的 `sleep`/`click` 注入点。
- `tools/input_probe.py:134-136` 注释同步；其两种标签切换本就复用 `switch_view`，因此自动获得新行为，
  绕过 `LiveGame.click` 的点击助手仍逐次检查前台，预热点击也经过它们。

### 测试（全部使用 `ScriptedGame`/`_TabGame` 假对象，不接触真实窗口/输入）

- `tests/test_reader.py`
  - `test_warmup_is_sent_after_the_first_failed_attempt_then_the_switch_succeeds`：第一次尝试两次
    点击均被吞，恰好一次预热点击位于第一次失败尝试之后、第二次成功点击之前，读取正确。
  - `test_every_attempt_swallowed_raises_with_one_warmup`：8 次标签点击全被吞 → `ReadError`，
    恰好 4 次尝试（8 次标签点击）+ 1 次预热点击，没有其它点击。
  - `test_warmup_is_not_sent_after_the_trade_window_is_gone`：第一次尝试失败后窗口关闭 →
    guard 拒绝，第二次验证截图后即 `ReadError`，没有预热点击。
  - `test_warmup_honours_the_stop_hotkey`：第二次点击后停止热键触发 → 预热点击被 guard 拒绝。
  - 既有切换测试按双击次数更新（成功切换 = 2 次点击；第一次被吞、同一尝试的第二次点击成功），
    “全部吞掉”“无法识别验证帧”“瞬时缺失窗口”“窗口关闭”等测试索引随新增的 guard 截图调整，
    仍是非空断言。
- `tests/test_layout.py::test_warmup_point_is_away_from_every_ui_panel` 与
  `::test_warmup_point_lies_on_scene_pixels_in_fixture_01`。
- `tests/test_probe_foreground.py`：双击内被吞一次即成功、首次尝试失败后恰好一次预热再成功、
  4 次尝试全失败时恰好 9 次点击（8 次标签 + 1 次预热）且 4 次截图。
- `tests/test_runner.py:407` 成功一次“召唤兽”切换的点击计数由 1 改为 2（双击）。

### 命令与输出

```text
$ python -m pytest tests/test_layout.py tests/test_reader.py tests/test_probe_foreground.py tests/test_input_probe.py tests/test_probe_regions.py -q
92 passed in 7.98s
```

```text
$ python -m pytest -q
435 passed in 25.33s
```

### 说明

- 未新增依赖；所有消息仍为中文；测试不接触真实窗口/输入。
- 预热只发送一次，且仅在第一次尝试失败后仍有剩余尝试时发送；窗口丢失或停止热键触发后绝不补发。
- 需要在真实游戏上复验：保持交易窗口打开、游戏窗口在最前，重跑 `python tools/input_probe.py`，
  确认「召唤兽 / 物品」切换成功；若首次尝试仍被吞，报告应显示预热后切换成功。

## Absent-window capture dump

实盘 fill 运行以 `READ_ERROR：交易窗口已关闭，已停止输入` 中止，而报警截图显示交易窗口仍开着；
双重确认的两次截图却都判定标题栏缺失。为留下证据，`_confirm_trade_window` 在第二次截图仍缺失时：

- 把两次截图保存到 `<log_dir>/diag/absent-YYYYmmdd-HHMMSS-1.png` / `-2.png`；
- 抛出的中文 `ReadError` 单行附带：两次截图相对标题栏资产的差异像素数、两次 `game.window_ok()` 结果、
  两个文件路径；
- 保存失败被忽略但计数仍保留。控制流不变：仍然只多截一次、只在两次都缺失时抛错、不发送任何输入。

### 变更清单

- `mhxy_trade/ui_state.py` 新增 `title_band_diff_count(frame)`（标题栏差异像素数，无行为变更）
- `mhxy_trade/reader.py` `_confirm_trade_window` 抽出 `_raise_window_absent` 做诊断转储与报错
- `tests/test_reader.py` 新增两例：两次均缺失 → 消息含计数/`window_ok`/两个路径且文件存在；
  仅一次缺失 → 读取继续且不写任何诊断文件

### 命令与输出

```text
$ python -m pytest tests/test_reader.py -q
29 passed in 8.85s
```

```text
$ python -m pytest -q
437 passed in 26.40s
```

## Park point off the title band

实盘诊断帧证明：旧的 `layout.park_point()` 为 (200, 80)，落在标题栏模板矩形（110..602, 71..90）内。
游戏会在鼠标位置绘制自己的指针，帧中标题栏唯一的差异就是 x170–196、y71–84 的 27×14 光标块；
于是 `trade_window_present` 把带光标的标题栏与模板比较，误判窗口不存在，双重确认随后报「交易窗口已关闭」。

### 变更

- `mhxy_trade/layout.py`：删除 `_PARK`（200, 80），`park_point()` 改为复用 `warmup_point()`
  （客户区 (900, 580)，fixture 01 中的草地场景），并更新注释说明原因。停放点现在不落在
  标题栏、任一勾选框/按钮/标签/格子/行、或提示框搜索矩形上，也不影响预热逻辑。
- `tests/test_layout.py`：移除旧的“停在标题栏”断言，新增三条：停放点在 1036×831 内；以停放点为中心
  的 30×20 区域与所有检测矩形均不相交；在停放点粘贴一块 27×14 的合成光标后
  `trade_window_present` 仍为真。
- 无其它行为变更；阅读器/执行器本就通过 `park_point()` 停放鼠标。

## Automated silver enrolment

现场问题：`enroll digits --font silver --text X --box silver` 依赖操作者手动把 X 打进己方银两框。
实际银两框会保留上一次的内容或残留输入光标，导致字模被合并/污染（实盘库里 `3`、`4` 出现了
19×19 与 19×18 的裁剪，而框内有效区域约 92×20），随后 `read_number` 读不出金额，触发
`SILVER_MISMATCH`。

### 变更

- `mhxy_trade/cli.py` 的 `enroll digits` 在 `--box silver` 时改为程序驱动：点击
  `layout.silver_rect("own").center()`，发送 12 次退格，再 `type_digits(text)`，然后才进入原有的
  「轮询无光标帧 → 切分 → 录入」流程。`qty:0/1/2` 路径完全没有点击/退格/输入，行为不变。
- `mhxy_trade/model.py` 的 `Game` Protocol 新增 `press_backspaces(times: int)`。
- `mhxy_trade/winapi.py` 的 `LiveGame.press_backspaces` 使用 SendInput 发送 `times` 组
  VK_BACK（0x08）按下/抬起；仍在发送前调用 `_require_ready()`（前台/可见性守卫），负数次数抛
  `ValueError`。`_VK_BACK` 为新增常量。
- `tests/fakes.py` 的 `ScriptedGame.press_backspaces` 记录 `("backspaces", n)` 动作，并像真实
  编辑框一样从己方银两框内容尾部删除字符后重绘（`_record` 也把它算作一次输入动作）。
- `mhxy_trade/digits.py` 新增 `_MAX_GLYPH_WIDTH = 14` / `_MAX_GLYPH_HEIGHT = 12` 与
  `oversized_glyph_index()`：宽 > 14 或高 > 12 的段不是单个数字（字体中一位数字约 11×7），
  是数字粘连或光标粘在数字上。`mhxy_trade/enroll.py` 在原有「太小」检查之后按位置报中文
  `EnrollError`（点名 19×19 这类尺寸并提示粘连/光标），在任何 `add_glyph` 之前抛出。
- CLI 帮助文本更新：`--text` / `--box` 说明 `silver` 由程序自动点击、清空并输入；silver 成功行
  打印「已自动清空并输入，已录入 … 字模：…」。

### 测试（全部使用假对象/合成帧，不接触真实窗口/输入）

- `tests/test_cli.py::test_cli_enroll_digits_silver_clears_and_types_the_value`：预先在假银两框放入
  旧值 `11`；断言动作顺序精确为 click(银两框中心) → backspaces(12) → type("100") → move(park)，
  最终框内容为 `100`，并从干净帧存入与 fixture 完全一致的 `1`/`0` 字模。
- `tests/test_cli.py::test_cli_enroll_digits_parks_and_reads_the_qty_box`：qty 路径动作仍只有一次
  `move`（无点击、无退格、无输入）。
- `tests/test_cli.py::test_cli_enroll_digits_silver_help_says_it_types_for_you`：帮助文本包含
  「由程序自动点击、清空并输入」。
- `tests/test_enroll.py::test_enroll_digits_rejects_a_merged_or_caret_glued_segment`：单个 19×19
  段 → `EnrollError`，消息点名第 1 个、19×19、粘连/光标，且 store 保持原样。
- `tests/test_winapi_guards.py::test_press_backspaces_sends_vk_back_times`（monkeypatch
  `_send`/`_require_ready`）：5 次退格发送 5 组 VK_BACK 按下/抬起。
  `test_press_backspaces_refuses_a_negative_count` 与参数化的「窗口不就绪不发送输入」也覆盖该新方法。

### 命令与输出

```text
$ python -m pytest tests/test_enroll.py tests/test_cli.py tests/test_winapi_guards.py -q
98 passed in 2.95s
```

```text
$ python -m pytest -q
445 passed in 27.58s
```

### 说明

- 未新增依赖；所有面向操作者的消息仍为中文；测试全程不接触真实窗口或输入。
- 自动输入仍走 `LiveGame` 的既有前台守卫：点击、退格、输入前都会确认游戏窗口可见且在最前。

## Silver enrolment diagnostics

### 问题

`enroll digits --font silver --text 5` / `7` 在新增的「宽>14 或高>12」守卫下失败，但无从判断是真实字形
本来就比 14 px 宽，还是银两框没被清空（框中心点击会把输入光标放在旧文字中间，随后输入被合并成后缀）。
另外，非法 `--text` 会先点击、连发 12 次退格，最后才抛出未包装的 `ValueError`。

### 变更（file:line）

- `mhxy_trade/enroll.py` 新增 `validate_digits_text()`：非数字或空串抛既有中文 `EnrollError`
  （「只能录入 0-9 的数字」）。`enroll_digits` 自身与 CLI 都调用它。
- `mhxy_trade/cli.py` `_cmd_enroll_digits`：在打开游戏或发送任何输入之前校验 `--text`；
  `--box silver` 的点击点由 `silver_rect("own").center()` 改为右端
  `silver_rect("own").x + w - 6`（同一 y），退格次数由 12 改为 16。
- `mhxy_trade/enroll.py` `enroll_digits(..., diag_dir=None)`：银色录入失败时把最后一次截取的框图
  保存到 `<log_dir>/diag/enroll-<ts>-<font>-<text>.png`，并在中文错误后追加
  「字形尺寸（高×宽）：…；限制：宽<2 或高<5 为太小，宽>14 或高>12 为太大；诊断截图 <路径>」。
  保存失败被吞掉，绝不覆盖原始拒绝原因。
- `mhxy_trade/cli.py` 将 `Path(cfg.log_dir) / "diag"` 传入上述参数。
- `mhxy_trade/digits.py`：疑似尺寸常量改为公开的 `MIN/MAX_GLYPH_WIDTH/HEIGHT`；新增
  `glyph_matches(segment, glyph)`（掩码形状与逐布尔完全相同），`_match_glyph` 复用它。
- `mhxy_trade/enroll.py` 在写任何字模之前做回读：`text` 中已在库里的每个数字，其对应段必须与已存
  字模形状一致；不一致按位置报中文 `EnrollError`。尚未录入的目标数字允许是新的。

### 测试

- `tests/test_cli.py::test_cli_enroll_digits_rejects_bad_text_before_any_input`（空串 / `1a` / 全角数字）：
  退出码 2、中文提示、`game.actions == []` 且 `game.calls == []`（连游戏都没打开）。
- `tests/test_cli.py::test_cli_enroll_digits_silver_clears_and_types_the_value`：动作精确为
  右端点点击 → `backspaces 16` → `type 100` → 停放。
- `tests/test_cli.py::test_cli_enroll_digits_silver_failure_saves_a_diagnostic`：16×13 的超大字形
  → 退出码 2，消息含「字形尺寸（高×宽）：13×16」、四项尺寸限制、`logs/diag/enroll-*-silver-5.png`
  路径，且文件确实存在、模板库仍为空。
- `tests/test_enroll.py::test_enroll_digits_reads_back_an_already_enrolled_digit`：库里已有一个错误形状的
  `0`，录入真实 `100` 时在第 2 个位置报错，旧字模未被覆盖。
- 原有测试全部保持通过。

### 命令与输出

```text
$ python -m pytest tests/test_enroll.py tests/test_cli.py -q
81 passed in 3.12s
```

```text
$ python -m pytest -q
450 passed in 27.09s
```

### 说明与仍需现场确认

- 未新增依赖；所有面向操作者的消息仍为中文；测试全程不接触真实窗口/输入。
- 若库里某个数字的旧字模本身已被污染，回读会拒绝覆盖它（这是「每个已录入数字都必须与当前段一致」
  的直接结果）。现场若要修复这类字模，需先手动移除 `data/glyphs/silver/` 下对应条目，再重新录入。

## Silver read-back excludes the target digit

### 问题（评审阻断）

上一版回读把 `text` 中**所有**已录入数字都拿来比对，包括本次要重录的目标数字。现场库里 `5`、`7`
本来就是被污染的 16×8 / 16×9 字模，重录时回读必然报「形状不一致」，操作者无法从 CLI 修复它们。

### 变更

- `mhxy_trade/enroll.py` `enroll_digits` 的回读只针对**非目标**数字：
  - 目标 = `text` 的最后一个字符（输入光标所在、本次要录入/覆盖的字形）；
  - 所有字符等于目标字符的位置都跳过回读，允许覆盖已存字模（包括被污染的旧模板）；
  - 其余位置若数字已在库里，仍要求其段与已存字模形状一致，不一致按位置报中文 `EnrollError`；
  - `text` 只有一位时没有可回读的上下文，只剩原有的段数/尺寸检查。
- 失败转储、右端点击、16 次退格、先校验后输入等其余行为不变。

### 测试

- `tests/test_enroll.py::test_enroll_digits_target_digit_overwrites_a_polluted_template`：
  库里是 16×8 的污染 `5`，录入干净单字形 `5` 成功，字模被覆盖为 6×3。
- `tests/test_enroll.py::test_enroll_digits_reads_back_the_non_target_digit`：
  库里污染 `5`、干净 `2`，录入 `25` 成功（`2` 回读通过，目标 `5` 被覆盖）。
- `tests/test_enroll.py::test_enroll_digits_read_back_rejects_a_wrong_non_target_digit`：
  库里 `2` 的形状与画面不符时录入 `25`，在第 1 个位置报错，且不写入任何字模。
- 其余录入/CLI 测试全部保持通过。

### 命令与输出

```text
$ python -m pytest tests/test_enroll.py tests/test_cli.py -q
83 passed in 2.97s
```

```text
$ python -m pytest -q
452 passed in 27.00s
```

## Caret bar trimming

### 问题（现场阻断）

现场失败转储 `logs/diag/enroll-20261128-152926-silver-5.png` 与 `...-152941-silver-7.png` 显示：
银两框里的数字后面紧贴着输入光标。光标是一条 1–2 px 宽、比数字更高的竖条（约 16–19 px，
而字模约 11 px），且与数字相连。零间隔切分因此把「数字 + 光标」并成一段，段高超过 12 px
上限，录入被拒绝；光标为实心，轮询也等不到它消失。

### 变更

- `mhxy_trade/digits.py` 新增 `trim_caret` / `trim_carets`：
  - 合理高度带：取同字体已存字模的 `max(高度)+2`；忽略高度超过 `MAX_GLYPH_HEIGHT` 的污染字模，
    避免旧的光标污染模板把高度带抬高而失效；库里没有可用字模时用段自身高度，并封顶为 13。
  - 当段高超过高度带且宽度大于 4 时，检查最左/最右列的墨迹跨度；只有连续 1–2 px、且跨度
    超过高度带的边缘列才是光标条，整条丢弃后重新裁到新的包围盒。
  - 每次只从一侧修剪（优先墨迹更高的那侧），每侧最多 3 px，宽度降到 4 及以下立即停止，
    因此 `1`（整段就是一条约 4 px 宽的竖条）不会被误删。
  - 干净的单个数字高度不超过高度带，原样返回，裁剪结果逐像素不变。
- 应用时机：`read_number` 在掩码匹配前、`enroll_sample` 与 `enroll_digits` 在
  `implausible_glyph_index` / `oversized_glyph_index`、回读和写入前，都先做同样的裁剪。
- 段数/尺寸守卫、确认门、先校验后输入、失败转储等其余行为不变；无新依赖。

### 测试

- `tests/test_digits.py::test_caret_trimmed_from_silver_enrolment_and_stored_mask_is_the_clean_digit`：
  `5` 右侧粘一条 2 px 宽、15 行高的光标条，录入成功后字模与干净 `5` 逐像素相同。
- `tests/test_digits.py::test_caret_trimmed_while_reading_500`：
  `500` 末尾粘光标条，`read_number` 读出 500。
- `tests/test_digits.py::test_caret_trimming_never_changes_a_clean_digit`（0–9 参数化）：
  干净数字裁剪前后完全一致。
- `tests/test_digits.py::test_caret_trimming_leaves_a_touching_digit_pair_for_the_reader`：
  粘连的 `10` 不被裁坏，仍由阅读器按原有谷值切分读成 10。
- `tests/test_digits.py::test_caret_trimming_leaves_the_legacy_19x19_blob_for_the_size_guard`：
  19×19 大块不属于 1–2 px 光标条，原样保留并继续被尺寸守卫拒绝。
- `tests/test_digits.py::test_silver_100_roundtrip` 更新：带光标的键入框（fixture 03）现在读回 100；
  孤立光标（fixture 09）仍是不可读。

### 命令与输出

```text
$ python -m pytest tests/test_digits.py tests/test_enroll.py tests/test_cli.py -q
116 passed in 6.48s
```

```text
$ python -m pytest -v --no-header -p no:cacheprovider -o faulthandler_timeout=90
473 passed in 29.57s
```

## Tolerate black redraw frames

交易窗口校验现在最多采样 4 次（间隔 `settle_s`），只有全部采样都看不到窗口才判定关闭；
`_wait_for_window_gone` 也要求连续两次采样都看不到窗口，避免视图切换时的纯黑重绘帧被误判为窗口已关闭。

## Caret-only box is blank

实盘 fill 模式以 `OWN_SILVER_UNREADABLE` 中止：决策截图里己方银两框除输入光标（1–2 px 宽的高竖条）外为空。
`read_number` 把这条光标当成一个字形段，匹配不到任何字模，返回 `unreadable`，运行器的己方清空检查因此中止。

### 变更

- `mhxy_trade/digits.py`：切分并 `trim_carets` 之后，丢弃「宽 ≤ 2 且高 ≥ 8」的纯光标段（无论位于何处）；
  若没有剩余段，`read_number` 返回 `NumberRead("blank", None)`；其余段照常解析，夹在数字中间的光标
  被跳过，不会污染数字。真实数字最窄的 `1` 也有 4 px 宽，因此该规则不会把数字变成 blank。
- `blank` 的其它语义（框内均匀无前景）不变；录入路径未改。

### 测试

- `tests/test_digits.py::test_empty_focused_box_with_only_a_caret_reads_blank`（左右两个位置）：纯光标框读 `blank`。
- `tests/test_digits.py::test_a_real_one_glyph_is_not_mistaken_for_a_caret`：真实 4 px 宽的 `1` 读 `number 1`。
- `tests/test_digits.py::test_trailing_free_caret_bar_after_500_is_ignored`：`500` 后隔 2 px 的独立光标读 `number 500`。
- `tests/test_digits.py::test_caret_between_digits_does_not_corrupt_the_number`：光标夹在 `5` 与 `0` 之间仍读 `number 50`。
- `tests/test_digits.py::test_silver_100_roundtrip`：fixture 09 己方框仅含光标（16×1），预期由 `unreadable`
  改为 `blank`。

### 命令与输出

```text
$ python -m pytest tests/test_digits.py -q
38 passed in 3.38s
```

### 说明

- 未新增依赖；测试不接触真实窗口/输入。

## Silver read-back diagnostics

实盘一次 fill 运行中，己方银两框已正确填入 500（截图与后续读取均为 500），但输入后的回读在
`step_timeout_s` 内始终未匹配，最终以 `SILVER_MISMATCH` 拒绝，且没有留下逐次轮询的证据。

### 变更

- `mhxy_trade/runner.py`：`_verify_silver` 每次轮询记录 `read_number` 的 `(kind, value)`；超时仍未
  匹配时把最后一张帧保存到 `log_dir/diag/silver-mismatch-<时间戳>.png`（与 reader 相同的目录约定），
  并在 `SILVER_MISMATCH` 之后的第二个原因里给出紧凑中文详情：读回序列、期望总额、轮询次数与截图
  路径。`_verify_checkbox` 同样记录每次轮询的勾选状态与轮询次数，超时保存
  `checkbox-mismatch-<时间戳>.png` 并附在 `CHECKBOX_NOT_CHECKED` 之后。两者都先做受保护的取消
  点击，只有确认可以返回该原因时才保存证据；保存失败只显示「截图保存失败」，不掩盖原始失败。
- `tests/fakes.py`：`ScriptedGame` 新增 `unreadable_after_type`，输入成功后把己方银两框涂成任何
  字模都无法匹配的实心块，模拟始终 `unreadable` 的回读。
- `tests/test_runner.py`：新增三条测试：银两始终不可读时原因包含 `SILVER_MISMATCH`、期望 100、
  轮询次数与 `unreadable` 序列，且诊断文件存在；确认框不粘时同样断言 `CHECKBOX_NOT_CHECKED` 的
  逐次 `unchecked` 序列与 `checkbox-mismatch-*.png`；正常 fill 成功时不生成任何诊断文件。

### 命令与输出

```text
$ python -m pytest tests/test_runner.py -q
45 passed in 11.73s
```
```text
$ python -m pytest -q
481 passed in 31.42s
```

### Park the pointer before reading back

- `_verify_silver`：`type_digits` 之后、开始回读轮询之前，先把鼠标停到 `layout.park_point()`
  并等待 `settle_s`；轮询期间不再移动鼠标，避免游戏指针的竖条与菱形被当成银两数字。
- `_verify_checkbox`：点击己方确认框之后同样先停鼠标再轮询，避免指针盖住勾选框导致 `unknown`。
- `_own_side_problem`：清洁检查前先停鼠标，避免操作者留在己方银两框或勾选框上的指针污染检查，
  失败语义仍然是先停输入、不点击。
- 所有停放都走现有输入保护（`stop`、`window_ok`、新截图仍能识别交易窗口）。

## Trade button states and click retries

现场探测已证明：交易框的「交易」按钮有两种外观——不可用的灰色（fixture 01）和可用的深红色
（现场抓图 `probe_out/client_grab.png`）。之前的闸门只拿灰色参考图比较，所以按钮已启用时
反而失败；操作者也看到点在「物品/召唤兽/交易/确认」上“没有反应”，最可能是点在了尚未启用的
按钮上，或点击被游戏吞掉。

### 交易按钮参考图与资产

- 新增 `docs/reference/screenshots/10-trade-button-enabled.png`：从现场抓图
  `probe_out/client_grab.png` 的 `layout.trade_button_rect()`（70×23）裁出，**只包含按钮本身**
  （深红底、边框和「交易」文字），不含对方姓名、等级、角色名或任何游戏场景/个人信息。
- `tools/make_assets.py:28,41-54` 新增 `TRADE_BUTTON_ENABLED_FIXTURE = 10` 与
  `load_trade_button_enabled_reference()`：fixture 10 本身已是 70×23 裁剪（不是整幅截图），
  生成器校验尺寸后原样复制；`tools/make_assets.py:57-69` 同时从 fixture 01 的
  `trade_button_rect()` 生成灰色 `trade_button_disabled`。两者沿用与其它资产相同的写盘流程。
- `mhxy_trade/assets.py:24-25` 新增 `trade_button_enabled` / `trade_button_disabled`；
  `mhxy_trade/assets/trade_button_enabled.png`、`trade_button_disabled.png` 已提交。

### 状态判定

- `mhxy_trade/ui_state.py:54-62` 新增
  `trade_button_state(frame) -> "enabled" | "disabled" | "unknown"`：只做 70×23 裁剪与两张资产
  的逐像素精确比较；两者都不匹配时返回 `unknown`，绝不猜测，因此被鼠标/提示框遮挡或重绘中的
  按钮不会被点击。

### 执行器

- `mhxy_trade/runner.py:354-380` `_wait_trade_button_enabled()`：在点击「交易」前，按 `settle_s`
  轮询状态直到 `enabled`，上限 `step_timeout_s`。一直是 `disabled`/`unknown` 时**不发送任何点击**，
  返回 `cancelled`，原因首项为 `TRADE_BUTTON_DISABLED`，第二项为中文详情
  （如「交易按钮在 1 秒内始终不可用（观察到：灰显（不可用）…），未点击交易」）。
- `mhxy_trade/runner.py:318-352` `_finalize()`：启用后再点击「交易」，随后保留原有的等待关窗逻辑。
  若关窗前窗口仍在且按钮仍为 `enabled`（点击被吞），在 `settle_s` 之后再次点击，最多 3 次；
  一旦窗口关闭或状态不再是 `enabled` 即停止重试。
- `mhxy_trade/runner.py:267-316` `_verify_checkbox()`：首次点击后验证；状态不是 `checked` 时
  重试点击（含首次共最多 3 次），每次点击后重新停放并轮询。状态读到 `checked` 时立即返回，
  因此重试绝不会把已勾选的框再点掉。最终仍不是 `checked` 则走原有拒绝路径
  （`CHECKBOX_NOT_CHECKED` + 取消 + 诊断截图）。
- 常量 `CHECKBOX_CLICK_ATTEMPTS = TRADE_BUTTON_CLICK_ATTEMPTS = 3`（`runner.py:38-39`）。

### 探测闸门

- `tools/probe.py:37-39` 把四个非交易区域保留为严格比较的 `STRICT_REGIONS`；交易按钮单独用
  `TRADE_BUTTON_REGION` 与 `TRADE_BUTTON_STATE_ZH` 处理。
- `tools/probe.py:116-141` `observe_trade_button()` 对两张资产分别做逐像素精确匹配，
  任一匹配即接受，返回 `enabled` / `disabled` / `unknown` 与用于推算原点的命中位置。
- `tools/probe.py:223-248` 主循环对比四个严格区域后单独比较交易按钮，并在报告中用中文写明
  观察到的状态（「可用（深红，已启用）」或「灰显（不可用）」）；两者都不匹配才判为闸门失败。

### 测试（全部使用假对象/参考截图，不接触真实窗口或输入）

- `tests/test_ui_state.py`：
  - `test_trade_button_states`：fixture 01/02/03 → `disabled`，fixture 04 → `enabled`；
  - `test_trade_button_assets_are_exact_reference_crops`：启用/灰色资产分别与 fixture 04/01 的
    `trade_button_rect()` 裁剪逐像素相同；
  - `test_trade_button_unknown_when_covered_or_blanked`：整框涂黑或改一个像素 → `unknown`。
- `tests/test_runner.py`：
  - `test_trade_button_enabled_after_a_delay_is_clicked_once_and_completes`：按钮延迟启用后恰好
    1 次「交易」点击并完成；
  - `test_trade_button_never_enabled_cancels_without_clicking`：始终灰显 → `cancelled` /
    `TRADE_BUTTON_DISABLED`，中文详情，无「交易」和「取消」点击；
  - `test_swallowed_trade_click_is_retried_until_the_window_closes`：第一次点击被吞、重试后关窗
    → 完成，恰好 2 次（≤3）「交易」点击；
  - `test_trade_click_retries_stop_after_three_attempts`：窗口始终不关 → 恰好 3 次点击后走原有超时
    取消路径，绝无第 4 次；
  - `test_swallowed_checkbox_click_is_retried_and_succeeds_with_two_clicks`：确认框第一次点击被吞、
    重试成功 → 恰好 2 次勾选点击；
  - `test_checkbox_checked_on_first_poll_is_clicked_exactly_once`：第一次轮询即 `checked` →
    恰好 1 次勾选点击。
- `tests/fakes.py`：`ScriptedGame` 新增 `trade_button_enable_after_captures`、
  `trade_button_never_enables`、`swallow_trade_clicks`、`swallow_own_confirm_clicks`，并在己方确认
  勾选后按真实规则绘制灰色/深红「交易」按钮（弹窗画面不绘制，保持 `unknown`）。
- `tests/test_layout.py`：新增两张按钮资产的 70×23 尺寸断言。
- `tests/test_probe_regions.py`：新增四个严格区域与交易按钮单独区域的结构断言，以及
  `observe_trade_button` 对灰色/深红/空白帧分别返回 `disabled`/`enabled`/`unknown`。
- `tests/test_layout.py::test_make_assets_regenerates_the_committed_assets_exactly` 自动覆盖新增资产：
  `python tools/make_assets.py` 的产物与已提交 PNG 逐像素一致。

### 命令与输出

```text
$ python tools/make_assets.py
D:\spz\mhxy_trade\assets\title_band.png
D:\spz\mhxy_trade\assets\empty_slot.png
D:\spz\mhxy_trade\assets\empty_summon_row.png
D:\spz\mhxy_trade\assets\items_layout.png
D:\spz\mhxy_trade\assets\summons_layout.png
D:\spz\mhxy_trade\assets\checkbox_checked.png
D:\spz\mhxy_trade\assets\checkbox_unchecked.png
D:\spz\mhxy_trade\assets\checkbox_unchecked_other.png
D:\spz\mhxy_trade\assets\trade_button_enabled.png
D:\spz\mhxy_trade\assets\trade_button_disabled.png
```

```text
$ python -m pytest tests/test_ui_state.py tests/test_layout.py tests/test_probe_regions.py tests/test_runner.py -q
154 passed in 16.16s
```

```text
$ python -m pytest -q
502 passed in 36.00s
```

### 说明与现场复验

- 未新增依赖；所有面向操作者的说明仍为中文；测试全程不接触真实窗口或输入。
- 现场复验：保持交易窗口打开、游戏窗口在最前，重跑 `python tools/probe.py --no-click`。
  预期 `btn_trade` 行以中文报告当前状态（按钮已启用时应为「可用（深红，已启用）」），
  四个其它区域仍为严格精确匹配，闸门通过。
- 复验自动交易时，若「交易」按钮尚未启用，运行器会等待到 `step_timeout_s`，超时以
  `TRADE_BUTTON_DISABLED` 取消且不点击；若点击被吞，会自动重试最多 3 次。

## Cursor offset compensation

现场反馈：梦幻西游会让程序移动后的系统光标与游戏实际指针存在偏差，点击有时命中、有时落到
物品/召唤兽/交易/确认之外。推测机制是游戏在我们的绝对移动之后、按下左键之前用 `SetCursorPos`
挪动系统光标，于是 down/up 发生在被挪动后的位置。

### 光标校正（`mhxy_trade/winapi.py`）

- `_get_cursor_pos()` 读取 `GetCursorPos`（屏幕坐标），失败返回 None；`_offset_exceeds()` 用
  平方距离比较阈值。
- `_abs_move_screen(sx, sy)` 抽取自原 `_abs_move`，按屏幕坐标生成绝对移动；`_abs_move` 仍按客户区
  坐标调用它。
- `LiveGame.click`：先 `_require_ready()`，发送到目标屏幕点 `p = client_origin + (x, y)`，等 0.05 秒
  后读回真实光标；偏差 > 2 px 时发送校正移动 `p + (p - actual)`（抵消加性偏移），每隔 0.05 秒复查，
  最多 3 次。最终残差写入 `self.last_click_offset`（`actual - p`，屏幕像素）。
  - 3 次校正后残差仍 > 2 px：≤ 6 px 时在**当前真实位置**点击；> 6 px 时抛中文
    `CursorWarpError(GameWindowNotReady)`，**不发送任何按下/抬起**（fail closed）。
  - 之后保留原有的 `_require_ready()`（移动与按下之间）与按下/松开之间的 `window_ok()` 复查，
    窗口丢失仍先松开左键再失败关闭。
- 新增中文异常 `CursorWarpError`，消息含偏差像素、偏差向量与「未点击」。

### 位置重试验证点击（`mhxy_trade/clicking.py`）

- `spiral_offsets(radius, step=2)`：确定性 2 px 步进螺旋，(0,0) 起，再按环
  `(m,0),(0,m),(-m,0),(0,-m),(m,m),(m,-m),(-m,m),(-m,-m)…`，全部满足 `max(|dx|,|dy|) ≤ radius`。
- `within_radius(point, centre, radius)`：欧氏距离判定，供禁止区使用。
- `click_verified(game, x, y, verify, settle, clock, radius=5, tries=5, *, click=None,
  capture=None, avoid=None)`：一次点击 → 等待 `settle` → 截图 → `verify(frame)`；失败则按螺旋偏移
  重试，最多 `tries` 次点击，首次成功即返回 True；`click` 可注入经过调用方守卫的点击（返回 False
  立即放弃），`capture` 可返回 None（守卫取消失败关闭），`avoid` 跳过禁止点。耗尽返回 False。

### 调用点

- `mhxy_trade/reader.py::_switch_view`：每次尝试改为 `click_verified`（`tries=VIEW_SWITCH_TRIES=3`），
  验证条件 `detect_view == target`；保留 4 次尝试上限与首次失败后的 `warmup_point()` 预热点击，
  标签点击总数 ≤ 4 × 3 = 12。验证截图仍经 `_confirm_trade_window` 双重确认，窗口确实关闭时抛原有
  中文 `ReadError`。删除原双击/`TAB_CLICK_GAP_S` 逻辑。
- `mhxy_trade/runner.py::_confirm_own`（替换 `_verify_checkbox`）：`click_verified` 验证
  `checkbox_state == "checked"`，每次点击后先停放指针再截图；最多 `CHECKBOX_CLICK_ATTEMPTS=3` 次；
  守卫拒绝立即失败关闭，耗尽仍走原有取消 + `CHECKBOX_NOT_CHECKED` 诊断截图。
- `mhxy_trade/runner.py::_finalize`：交易按钮启用后，`click_verified` 逐偏移点击，每次点击后只轮询
  `step_timeout_s`（不再每条等待完整 `finalize_timeout_s`）判断窗口是否关闭；仍开着就试下一个偏移，
  最多 3 个；每次点击前重新确认按钮仍为 `enabled`；`avoid` 禁止落在取消按钮中心 8 px 内。全部耗尽
  仍走原有 `_after_finalize_timeout` 取消路径。

### 测试（全部使用假对象/monkeypatch，不接触真实窗口/输入）

- `tests/test_winapi_guards.py`
  - `test_click_compensates_for_an_additive_cursor_warp`：每次移动后光标 = 命令 + (3,2)，断言发送了
    校正移动 `(2,3)`、最终光标在目标 `(5,5)`、`last_click_offset == (0,0)`、只按下/抬起一次。
  - `test_click_refuses_without_pressing_when_the_cursor_stays_seven_pixels_off`：光标始终偏 7 px，
    3 次校正后抛 `CursorWarpError`，`last_click_offset == (7,0)`，只发送 4 次移动、无按下/抬起。
- `tests/test_clicking.py`：首次未命中第二次偏移命中（恰好 2 次点击）；全部未命中时按 5 个偏移耗尽
  返回 False；禁止区内的偏移被跳过且所有点都在半径内；螺旋确定性/去重；守卫拒绝时立即停止。
- `tests/fakes.py`：`ScriptedGame` 的控件改为按矩形命中（偏移点击仍算作该控件），新增
  `tab_hot_offset` / `own_confirm_hot_offset`（只有点在该偏移才生效）；`queue_trade` 的第二个交易
  改为在关闭后第 6 次截图出现，给「两次连续缺失」确认留出余量。
- `tests/test_reader.py::test_tab_that_only_reacts_at_an_offset_takes_two_verified_clicks`：标签只在
  center+(2,0) 生效，每次切换恰好 2 次点击。
- `tests/test_runner.py`：`test_own_confirm_that_only_reacts_at_an_offset_takes_two_clicks`（恰好 2 次、
  第二次在偏移点）；`test_trade_retry_never_clicks_near_the_cancel_button`（交易重试点全部距取消中心
  > 8 px）。原有计数断言按新语义更新（成功切换 1 次点击、重试落在偏移点、4 次尝试 × 3 个偏移）。

### 命令与输出

```text
$ python -m pytest tests/test_reader.py tests/test_runner.py tests/test_cli.py tests/test_winapi_guards.py tests/test_clicking.py -q
172 passed in 26.05s
```

```text
$ python -m pytest -q
512 passed in 35.09s
```

### 说明与现场复验

- 未新增依赖；所有面向操作者的消息仍为中文；测试全程不接触真实窗口/输入。
- 需要现场复验：真实运行时观察 `LiveGame.last_click_offset`（可临时打印），确认游戏偏移是否近似
  加性；若是，校正后残差应收敛到 2 px 内。若游戏偏移不是加性（每次命令被固定挪到同一位置），
  3 次校正后仍会偏，此时 > 6 px 的点击会以中文 `CursorWarpError` 拒绝，需再测量偏移规律。

## Finalize wait semantics

评审指出上一版 `_finalize` 改变了交易点击后的等待语义：原实现会等完整 `finalize_timeout_s`
（默认 30 秒）再取消，而当时每个偏移只等 `step_timeout_s`，3 个偏移后约 15 秒即取消——慢一点的
对手方会被误取消，即使我们的点击已经成功。

### 变更（`mhxy_trade/runner.py::_finalize`）

- 点击前仍要求交易按钮为 `enabled`（灰显/未知绝不点击），偏移仍来自 `clicking.spiral_offsets`，
  且永远避开取消按钮中心 8 px。
- 每次交易点击后先轮询 `step_timeout_s`（`settle_s` 间隔，尊重 `stop` 与 `window_ok`）：
  - 窗口关闭 → `completed`；
  - 仍开着且按钮**仍为 `enabled`**（什么都没变，点击大概率被吞）→ 只有在还有下一个偏移时才重试；
  - 按钮变为 `disabled`/`unknown`（说明我们的确认已登记，正在等对手方）→ **不再点击**，直接进入最终等待。
- 最后一次（或按钮状态改变后的）交易点击后，最多等待 `cfg.finalize_timeout_s`（不再只等
  `step_timeout_s`）让窗口关闭；超时后才走原有路径：重新截图 → 仍是交易窗口则受保护的 `取消` 并
  返回 `cancelled`（`FINALIZE_TIMEOUT`）；无法识别视图则 `stop` + `aborted`（`UNKNOWN_SCREEN`）。
- 最终等待期间同样检查 `stop`（`STOPPED`，不再发送任何点击）与游戏窗口（`WINDOW_LOST`）。
- 其余守卫、诊断、光标偏移补偿与 `click_verified`（视图标签、己方确认框）保持不变。

### 测试（假对象，无真实窗口/输入）

- `tests/fakes.py`：`after_trade="disabled"` 模拟我方交易点击成功后按钮变灰、窗口继续等待对手方；
  新交易入队时清除该状态。
- `tests/test_runner.py`
  - `test_slow_counterparty_after_the_trade_click_is_not_cancelled`：按钮变灰后对手方在第 25 秒关窗，
    `finalize_timeout_s=40` → `completed`，恰好 1 次交易点击，绝无取消点击。
  - `test_stop_during_the_final_counterparty_wait_aborts_without_cancelling`：按钮变灰后最终等待期间
    触发停止热键 → `aborted`（`STOPPED`），1 次交易点击，无取消点击。
  - `test_swallowed_trade_click_is_retried_until_the_window_closes`：第一次被吞、第二次命中关窗 →
    2 次交易点击并 `completed`。
  - `test_trade_click_retries_stop_after_three_attempts`：窗口始终开着且按钮始终可用 → 3 个偏移后
    等满最终超时，再取消并 `cancelled`，绝不发第 4 次交易点击。

### 命令与输出

```text
$ python -m pytest tests/test_runner.py tests/test_clicking.py tests/test_reader.py tests/test_winapi_guards.py tests/test_cli.py -q
174 passed in 27.89s
```

```text
$ python -m pytest -q
514 passed in 38.10s
```

## Closed-loop clicks with drift

### 结论

- **先停车再验证。** 共享的 `click_verified` 每次点击后都先把指针移到 `layout.park_point()`
  （经调用方的输入守卫）、等待 `settle_s`，然后才截图交给验证器。确认框之前会被游戏自己画出的
  指针挡住而读成 `unknown`，现在不会了；标签页/交易按钮同样先停车，行为不变。
- **漂移容忍搜索。** 每个动作在半径 12 px、步长 2 px 的确定性螺旋内搜索，并记住上一次成功的
  偏移 `game.click_bias`（默认 `(0,0)`）：新动作先试它，再走螺旋；不同偏移成功时更新。
  每个动作的点击数有上限（确认框 10 次），目标确实不存在时快速失败。
- **勾选安全。** 每次尝试前先停车并读状态：`checked` → 直接成功并**绝不点击**（避免反选）；
  `unchecked` → 可点；`unknown` → 停止（fail closed）。因此不可能把已勾选的框点掉。
- **交易按钮。** 保留 `enabled` 闸门；偏移仍在半径 12 内，但绝不进入取消按钮中心 12 px；
  每次点击后先停车再做按钮状态截图；`finalize_timeout_s` 的最终等待语义保持 0bc846a 的行为。
- **读取器标签页。** 使用同一 helper、验证前先停车；首次尝试失败后的 warm-up 点击行为不变。

### 变更（file:line）

- `mhxy_trade/clicking.py`：新增 `ordered_offsets()`（bias 优先）、`learned_bias()`、
  `remember_bias()`；`click_verified` 默认 `radius=12, tries=10`，新增 `park`/`precheck` 参数，
  每次点击执行 `park → settle → capture → verify`，成功时按偏移更新 `click_bias`。
- `mhxy_trade/winapi.py`：`LiveGame.click_bias` 初始化为 `(0, 0)`。
- `mhxy_trade/runner.py`：新增 `CLICK_SEARCH_RADIUS=12`、`CHECKBOX_CLICK_ATTEMPTS=10`、
  `CANCEL_FORBIDDEN_RADIUS=12`；`_confirm_own` 使用 precheck 并在 helper 内停车；
  `_finalize` 用 bias 优先的半径 12 螺旋，点击后 `_park_if_window_present()` 再轮询按钮状态，
  成功时记住偏移；`_park(settle=False)` 供 helper 统一等待 `settle_s`。
- `mhxy_trade/reader.py`：`_switch_view` 传 `radius=12` 和经守卫的 `_park_move`，验证截图前先停车；
  warm-up 语义不变。

### 测试（假对象，无真实窗口/输入）

- `tests/test_clicking.py`：新增 (6,-4) 热区被螺旋找到且每次验证截图前都已停车（动作顺序断言）、
  已勾选时零点击、`click_bias` 在下一个动作中优先、两次动作间偏移漂移仍都成功、半径/点击上限。
- `tests/test_runner.py`：交易重试点既不进入取消按钮 12 px 内，也都在交易按钮 12 px 内。
- `tests/test_reader.py`：因每次点击后新增一次守卫停车捕获，更新了受影响的捕获序号；bias 学会后
  物品页切换一次命中的断言。

### 命令与输出

```text
$ python -m pytest tests/test_clicking.py tests/test_runner.py tests/test_reader.py -q
106 passed in 27.02s
```

```text
$ python -m pytest -q
519 passed in 34.80s
```

## Fresh pointer travel per click

两次现场宽螺旋点击探测（召唤兽标签）给出互相矛盾的结论：A 次在偏移 (0,0) 首次点击即成功；B 次在
20 个位置全部失败，只在 (-8,+4) 成功。偏移并不稳定——游戏更像是在短时间内于几乎同一位置收到
多枚合成点击时**吞掉**其中一些（没有真实指针移动、没有新的悬停）。因此共享的验证点击助手改为
“每次尝试都有真实指针行程”，并配合更保守的节奏。

### 变更（file:line）

- `mhxy_trade/clicking.py`
  - 新增常量 `CLICK_SPIRAL_STEP = 4`、`TRAVEL_S = 0.15`、`CLICK_SPACING_S = 0.25`；
    `spiral_offsets` 默认步长改为 4（半径 12）。
  - `click_verified` 每次尝试固定为：受守卫的 `move_to(park_point())` → `sleep(0.15)` →
    （可选）precheck 截图 → 受守卫的 `move_to(target)` → `sleep(settle)` → click →
    `sleep(settle)` → 受守卫的 `move_to(park_point())` → capture → verify。新增 `move`（任意点
    受守卫移动，返回 False 即 fail closed）与 `record(offset, hit)` 参数；两次点击按下之间强制
    至少 0.25 秒（在 settle 之外）。默认 `tries=8`，仍先试 `click_bias` 再走螺旋。
  - precheck 语义不变（`done` 不点击、`blocked` 不点击），因此已勾选确认框绝不被反选。
- `mhxy_trade/runner.py`
  - `CHECKBOX_CLICK_ATTEMPTS = 8`；`_confirm_own` 传入受守卫的 `move` 和 `record`，失败详情为
    原有逐次勾选状态 + `尝试偏移：(+0,+0)未命中、…` + `最后光标偏移：…`（读
    `LiveGame.last_click_offset`，假对象没有时为“未知”）。
  - `_finalize` 每次交易点击前同样先 `_park` → 睡 0.15 秒 → 在停车状态下重新确认按钮仍为
    `enabled` → 移到按钮 → settle → 点击；偏移改用 4 px 螺旋（仍最多 3 个、仍避开取消按钮
    12 px）。最终超时的 `FINALIZE_TIMEOUT` 详情附带已发送的偏移与最后光标偏移。
- `mhxy_trade/reader.py`：`_switch_view` 传入新的 `_move_guarded`，使每个标签点击同样有真实
  指针行程；预热、4 次尝试 × 3 个偏移的上限与所有守卫保持不变。
- `tools/click_calibration.py`：四个校准动作（召唤兽 / 物品 / 勾选 / 取消勾选）全部改走
  生产用的 `click_verified`，并在报告中逐项打印解析出的偏移（`解析偏移：(dx,dy)`，已处于目标
  状态时打印“无需点击”）。

### 测试（全部使用假对象，不接触真实窗口/输入）

- `tests/test_clicking.py`
  - `test_swallowed_clicks_are_retried_after_a_park_travel_sequence`：假对象吞掉前两次点击，第三次
    成功；断言每次尝试精确为 `move(park) → move(target) → click → move(park) → capture`，恰好
    3 次点击。
  - `test_a_click_that_requires_travel_succeeds_on_the_first_attempt`：只有“上一步来自停车点”的
    点击才生效；首次尝试即成功，恰好 1 次点击。
  - `test_click_downs_are_spaced_on_the_injected_clock`：三次点击按下间隔均 ≥ 0.25 秒。
  - 既有 bias 优先、螺旋边界、禁止区、已勾选不点击等测试按 4 px 螺旋更新。
- `tests/test_runner.py`
  - `test_checkbox_mismatch_reports_the_tried_offsets_and_last_cursor_offset`：失败详情包含 8 个
    未命中偏移与“最后光标偏移”。
  - `test_every_trade_click_is_preceded_by_fresh_pointer_travel`：交易点击前两步是
    `move(park)`、`move(交易按钮)`。
  - 仅按偏移生效的确认框改用 4 px 偏移（`(4,0)`）。
- `tests/test_reader.py`：标签热区改用 4 px；因每次尝试新增停车/移动守卫截图，验证截图索引与
  预热/停止阈值按新序列更新。

### 命令与输出

```text
$ python -m pytest tests/test_clicking.py tests/test_runner.py tests/test_reader.py -q
111 passed in 26.36s
```

```text
$ python -m pytest -q
524 passed in 37.26s
```

### 说明

- 未新增依赖；所有面向操作者的消息仍为中文；测试全程不接触真实窗口/输入。
- 现场复验：重跑 `python tools/click_calibration.py`，每个动作应打印 `解析偏移：…`；若某个动作
  返回失败，报告会列出尝试过的偏移，结合 `LiveGame.last_click_offset` 判断游戏偏移规律。

## Alternate input methods

现场证据：视图标签用 SendInput 已能可靠切换（学习到偏移 (+0,+4)），但己方确认框在 8 个偏移上
始终不切换；早先的输入探测显示 `SetCursorPos + mouse_event` 同样能切换交易视图，说明不同控件
对两种输入通道的接受程度不同，且银两输入框可能仍持有键盘焦点。

### 输入通道交替（`mhxy_trade/`）

- `mhxy_trade/winapi.py`：新增 `LiveGame.click_alt(x, y)`。与 `click` 相同的前台/就绪检查：
  移动前 `_require_ready()`；`SetCursorPos((screen_x, screen_y))`（pywin32 只接受一个元组）；
  0.05 秒后读取光标残差到 `last_click_offset`；按下前再次 `_require_ready()`；
  `mouse_event(MOUSEEVENTF_LEFTDOWN)`，0.05 秒后若 `window_ok()` 为假先
  `mouse_event(MOUSEEVENTF_LEFTUP)` 再抛中文 `GameWindowNotReady`（失败关闭）；正常则抬起。
  `click`（SendInput）未改动。
- `mhxy_trade/clicking.py`：`click_verified` 新增 `click_alt` 与 `step` 参数；每次点击按已发送次数
  交替：第 0 次 `click`（SendInput）、第 1 次 `click_alt`（SetCursorPos）、第 2 次 `click`……
  学习偏移 `click_bias` 仍然优先；`record` 回调改为 `(offset, hit, method)`，诊断里显示每次尝试
  用了哪种方法。没有 `click_alt` 的假对象回退到 `click`，旧测试语义不变。
- `mhxy_trade/runner.py`：`_confirm_own` 传入两个带守卫的回调；确认框改用 2 px 步长、半径 10 px、
  最多 20 次点击、settle 取 `min(cfg.settle_s, 0.15)`；失败详情列出「方法+偏移」对
  （如 `(+0,+0)SendInput未命中、(+2,+0)SetCursorPos未命中`）。交易按钮路径仍是 3 个偏移与原有
  finalize 语义，未改。
- `mhxy_trade/reader.py`：`VIEW_SWITCH_TRIES = 2`，仍为 4 次外层尝试，因此每个视图切换最多 8 次
  标签点击；`_switch_view` 同样交替两种输入通道。

### 输入框失焦（`neutral_point`）

- `mhxy_trade/layout.py`：新增 `neutral_point()`，客户区坐标 `(350, 421)`。它是交易框内按钮下方的
  静态对话框背景条：避开所有银两框、物品格、数量框、勾选框、视图标签、交易/取消按钮、三个
  提示搜索矩形和两个视图探测区；fixture 01–05 在该处像素完全一致。
- `mhxy_trade/runner.py`：`_confirm_own` 在搜索确认框之前执行一次 `_defocus_after_typing()`：
  受守卫的 `click(*neutral_point())`（SendInput）→ 0.15 秒 settle → 受守卫停车。它不计入 20 次
  确认框尝试、不重试；只有 fill/auto 路径会发送（observe 在输入前已返回），交易按钮路径不受影响。
- `tools/click_calibration.py`、`tools/checkbox_probe.py`：在确认框阶段前发送同样的中性点击。
  `checkbox_probe` 改为使用生产 `click_verified`（交替输入、每区域最多 20 次、步长 2、短 settle），
  每次点击后都先停车再读取，整个探测预计 40 秒内完成。

### 测试（假对象/monkeypatch，不接触真实窗口或输入）

- `tests/test_clicking.py::test_input_methods_alternate_and_click_alt_rescues_a_rejected_sendinput`：
  假对象拒绝所有 SendInput、只在 SetCursorPos 偏移命中；第二次尝试成功，动作序列为
  `click` → `click_alt`，诊断记录两种方法。
- `tests/test_winapi_guards.py::test_click_alt_moves_with_a_tuple_then_presses_and_releases`：
  monkeypatch `win32api.SetCursorPos`/`mouse_event`，断言先传一个 `(5, 5)` 元组，再按下/松开。
  `::test_click_alt_releases_the_button_when_the_window_leaves_between_down_and_up`：按下后窗口
  离开前台，先松开左键再抛中文错误。
- 预算：`tests/test_runner.py::test_checkbox_budget_is_at_most_twenty_attempts`（恰好 20 次）、
  确认框失败详情含 20 组「方法+偏移」；`tests/test_reader.py::test_every_attempt_swallowed_raises_with_one_warmup`
  （8 次标签点击）；交易仍为 3 次、取消禁止区不变（既有测试）。
- 失焦：`tests/test_layout.py::test_neutral_point_is_static_and_clear_of_every_control`；
  `tests/test_runner.py::test_neutral_defocus_click_is_sent_once_between_typing_and_the_checkbox`、
  `::test_a_checkbox_that_only_reacts_after_a_defocus_click_still_fills`、
  `::test_no_neutral_click_in_observe_mode`、
  `::test_neutral_click_is_not_part_of_the_trade_button_path`。

### 命令与输出

```text
$ python -m pytest tests/test_clicking.py tests/test_winapi_guards.py tests/test_layout.py tests/test_runner.py tests/test_reader.py -q
197 passed in 28.28s
```

```text
$ python -m pytest -q
534 passed in 38.27s
```

### 说明

- 未新增依赖（pywin32 本就在 `pyproject.toml` 中）；所有面向操作者的消息仍为中文；测试不接触
  真实窗口/输入。
- 现场复验：重跑 `python tools/click_calibration.py`，确认框阶段现在应先看到一次中性点击，再以
  SendInput/SetCursorPos 交替搜索；若仍不勾选，报告与日志会列出每次的方法+偏移。

## Click retry budgets

现场证据：游戏会随机吞掉合成点击、并施加随机小偏移——同一次“召唤兽”标签点击在 A 运行首次就成功，
B 运行却要试约 20 个位置；22×22 的确认框比 70×23 的标签更容易失败。旧的预算（标签 4、确认框 20、
交易 3）对标签明显偏小。

### 变更

- `mhxy_trade/clicking.py`
  - 共享预算常量：`VIEW_CLICK_ATTEMPTS = 12`、`CHECKBOX_CLICK_ATTEMPTS = 30`、
    `TRADE_CLICK_ATTEMPTS = 6`、`SEARCH_RADIUS = 12`、`FINE_SPIRAL_STEP = 2`、
    `RETRY_SETTLE_S = 0.12`。
  - 两次按下之间的最小间隔 `CLICK_SPACING_S` 由 0.25 秒降到 0.15 秒（每次尝试的 settle 另计）。
  - 新增 `describe_attempts()`：中文紧凑诊断「尝试 N 次，偏移：(+dx,+dy)方法未命中、…」，
    `命中`/`未命中`/`发送` 区分验证结果。
- `mhxy_trade/reader.py::_switch_view`
  - 视图标签改为一次共享验证点击：12 次尝试、2 px 螺旋半径 12 px、学习偏移优先、SendInput 与
    SetCursorPos 交替、每次点击前都有新的 park→标签行程、每次尝试 settle 0.12 秒。
  - 失败时抛出的 `ReadError` 附带尝试次数与每个（方法, 偏移）组合。旧的“首次失败后预热一次点击”
    被移除（真实指针行程 + 双通道交替已覆盖同一问题）。
- `mhxy_trade/runner.py::_confirm_own`
  - 己方确认框：30 次尝试、2 px 螺旋半径 12 px、settle 0.12 秒，其余（学习偏移优先、双通道交替、
    每次行程、点击前先停车读状态）不变。
  - 失败详情改为「尝试 30 次，偏移：…，最后光标偏移：…」。
- `mhxy_trade/runner.py::_finalize`
  - 交易按钮：6 次尝试，仍只在按钮 `enabled` 时点击，仍避开取消按钮中心 12 px，最后一次点击后
    仍等满 `finalize_timeout_s`；失败详情附带尝试次数与发送过的偏移。
- `tools/checkbox_probe.py`、`tools/click_calibration.py`
  - 预算改为直接引用生产常量（30/12/2/0.12 与 12/12/2/0.12），探测结果与生产一致。
  - 本仓库不存在 `tools/checkpoint_probe`；视图标签与确认框的探测由上述两个工具覆盖。
- 保留项：已勾选的确认框绝不点击；交易重试绝不靠近取消；确认框前仍有中性失焦点击；所有输入守卫
  （stop、`window_ok()`、交易窗口存在、视图可识别）不变。

### 测试

- `tests/test_clicking.py`：共享预算常量与 `describe_attempts()` 中文格式；点击间隔 ≥0.15 秒。
- `tests/test_reader.py`：标签 12 次预算且失败详情列出 12 组方法+偏移；单次吞点击后按 +2 px 重试；
  stop 热键在第二次点击前生效；12 次全部无法识别时恰好 12 次点击；偏移 (4,0) 热区沿 2 px 螺旋命中。
- `tests/test_runner.py`：确认框恰好 30 次、详情「尝试 30 次」；交易恰好 6 次、详情「尝试 6 次」，
  仍以取消结束。
- `tests/test_probe_foreground.py`：两个探测工具的预算常量与生产一致。

```text
$ python -m pytest tests/test_clicking.py tests/test_runner.py tests/test_reader.py tests/test_probe_foreground.py -q
127 passed in 28.00s

$ python -m pytest -q
533 passed in 37.60s
```

### 说明

- 未新增依赖；所有面向操作者的消息仍为中文；测试不接触真实窗口/输入。
- 现场复验：重跑 `python tools/checkbox_probe.py` 与 `python tools/click_calibration.py`，确认
  确认框/标签在 30/12 次预算内完成；若仍失败，报告会列出尝试次数与每次的方法+偏移。

## Checkbox click micro-offset

现场证据：操作者观察到己方确认框的每次尝试都落在目标点左上方 1–2 px（最终仍能勾上），
而视图标签和「交易」按钮点击准确、不得改动。

### 变更（file:line）

- `mhxy_trade/clicking.py:115-131` `ordered_offsets(radius, step, bias, initial_offset=None)`：
  先产出可选的 `initial_offset`，再产出学习到的 `bias`，最后是原螺旋，并对重复偏移去重；
  不传 `initial_offset` 时顺序与原来完全一致。
- `mhxy_trade/clicking.py:159,217` `click_verified` 新增可选关键字参数
  `initial_offset: tuple[int, int] | None = None`；给定后第一次点击在 `target + initial_offset`。
  命中后仍由 `remember_bias` 写入 `game.click_bias`。
- `mhxy_trade/runner.py:53` 新增 `CHECKBOX_CLICK_INITIAL_OFFSET = (2, 2)`；`runner.py:371`
  己方确认框调用传入该值（右下补偿）。
- 视图标签（`reader.py` 的 `_switch_view`）与交易按钮（`runner.py::_finalize`）的调用不传
  `initial_offset`，首次点击仍按学习偏移/螺旋原点进行。precheck 只读取，未改动。
- `tools/checkbox_probe.py:28,42,143` 直接引用生产的初始偏移并传入 `click_verified`，
  探测与生产一致。

### 覆盖测试

- `tests/test_clicking.py:345` 首个点击位于 `target+(2,2)`，只接受该偏移的假对象恰好 1 次点击，
  并学习 `click_bias == (2, 2)`。
- `tests/test_clicking.py:357` 顺序为 `initial_offset` → 学习偏移 → 螺旋。
- `tests/test_clicking.py:369` 不传 `initial_offset` 时首次点击仍是原点（标签/交易行为不变）。
- `tests/test_clicking.py:378` 失败详情仍逐条列出尝试（含 `(+2,+2)SendInput未命中`）。
- `tests/test_runner.py` 确认框首个点击点更新为 `centre+(2,2)`；失败详情包含 `(+2,+2)` 且排在最前；
  `tests/test_probe_foreground.py:123-133` 断言探测工具的初始偏移与生产一致且为 `(2, 2)`。

### 命令与输出

```text
$ python -m pytest tests/test_clicking.py tests/test_runner.py tests/test_reader.py tests/test_probe_foreground.py -q
131 passed in 28.09s
```

```text
$ python -m pytest -q
537 passed in 37.84s
```

### 说明

- 学习偏移是共享的：确认框在 `(2,2)` 成功后，之后的交易搜索也会先从那一点开始（交易调用本身
  仍未传 `initial_offset`）；交易按钮 70×23，2 px 偏移仍在按钮内。
- 预算、输入方式交替、失焦点击、守卫与 finalize 语义均未改动；未新增依赖；测试不接触真实窗口/输入。

## Interpolated pointer path

现场证据：几分钟前还能生效的点击，在后续一次运行中完全不被游戏接收（在 ±4 px、SendInput 与
SetCursorPos+mouse_event 两种通道、共 12 次已验证尝试全部被忽略；画面停留在「物品」，交易窗口
明明已打开）。最可能的原因是：游戏在看到多次自动化活动后，会拒绝把指针瞬移到目标的合成输入。

### 变更（file:line）

- `mhxy_trade/winapi.py:49` 新增路径参数：`_PATH_MOVES_MIN, _PATH_MOVES_MAX = 6, 10`、
  每步 `10–25 ms`、驻留 `60–120 ms` 的随机区间。
- `mhxy_trade/winapi.py:385-416` `LiveGame._sleep` / `_move_point` / `_travel_to`：从
  `GetCursorPos` 读取当前位置，向目标插值出 6–10 个绝对移动点（最后一个点精确等于目标），
  每点后短随机停顿；所有点都夹取到客户区内；当前位置不可读时退化为单次移动。
- `mhxy_trade/winapi.py:418-425` 新增 `LiveGame.move_path_to`：供 `click_verified` 的
  park→target 新鲜移动使用，停车本身仍用单次跳转的 `move_to`。
- `mhxy_trade/winapi.py:427-476` `click` 用 `_travel_to` 走路径、驻留后再读回纠偏；原有
  偏移补偿、`last_click_offset`、`CursorWarpError`、按下前/松开前守护与失败释放全部保留。
- `mhxy_trade/winapi.py:478-508` `click_alt` 同样走路径（每个点用 `SetCursorPos`，最后一点
  精确等于目标），按键仍用 `mouse_event`。
- `mhxy_trade/clicking.py:203-211` `click_verified` 的默认 `move` 优先调用
  `game.move_path_to`（不存在时回退 `move_to`），使 park→target 不再瞬移。
- `LiveGame.__init__` 新增可选 `clock` 参数（默认 `None` 用真实时间），用于测试观测停顿。

### 覆盖测试

- `tests/test_winapi_guards.py:246` 点击发送 6–10 个移动事件、最后一点精确为目标，且所有
  按键事件都在整条路径之后。
- `tests/test_winapi_guards.py:262` 路径步停顿落在 `10–25 ms`、驻留落在 `60–120 ms`，
  按下/松开间 `0.05 s` 保持不变。
- `tests/test_winapi_guards.py:272` 路径后窗口失焦时，在按下之前停止且不发送任何按键。
- `tests/test_winapi_guards.py:285` 指针从客户区外出发时，所有插值点仍夹在客户区内。
- `tests/test_winapi_guards.py:294` `click_alt` 用 `SetCursorPos` 走路径（末点为目标），
  按键用 `mouse_event`。
- `tests/test_winapi_guards.py:165,190` 原有纠偏/拒绝测试改为按路径语义断言（末段路径点 →
  纠偏点，共 3 次纠偏、不发送按键）。
- `tests/test_clicking.py:225` `click_verified` 的 park→target 走 `move_path_to`，停车仍走
  `move_to`。

### 命令与输出

```text
$ python -m pytest tests/test_winapi_guards.py tests/test_clicking.py -q
52 passed in 0.23s
```

```text
$ python -m pytest -q
543 passed in 37.85s
```

### 说明

- 未新增依赖；面向操作者的消息仍为中文；测试不接触真实窗口/输入。
- 偏移、学习偏差、预算、输入方式交替、失焦点击、按钮门控、禁区与 finalize 语义均未改动。
- 路径点被夹取到客户区：实时指针在客户区外时，最前面的插值点会贴在客户区边缘，随后平滑进入目标。

Summons/confirm offset = (1,1)

