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
