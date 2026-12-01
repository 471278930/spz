# 瞄准点击 Implementation Plan

> **已执行完毕（2026-12-01）**；其中"旧路径保留、`aim_clicks` 开关"部分已被取代——旧方案已删除，`aim_clicks` 废弃（见[设计文档](../specs/2026-11-30-aimed-click-design.md)顶部的说明）。后来的改动（I 形光标、确认框验证轮询、一笔交易只测一次确认框、移除旧方案）见 [progress.md](../progress.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 点击前从截图里找到游戏自绘光标的尖端，把系统指针平移到尖端落进控件，再原地按下左键，替代现有"在系统指针附近盲猜"的点击；旧路径保留，用配置项 `aim_clicks` 切换（默认关闭）。

**Architecture:** 新增纯逻辑模块 `mhxy_trade/aiming.py`（精灵定位 + 闭环瞄准 + 日志，不依赖 Windows，输入全部走调用方传入的带守卫回调）。`LiveGame` 只增加 `pointer_client()`、`press()` 两个原语。`click_verified` 增加 `aim` 模式；`TradeReader`、`TradeRunner` 在 `aimer` 不为 `None` 时走新的瞄准分支，为 `None` 时一行旧代码都不走新分支。

**Tech Stack:** Python 3.14、numpy、Pillow、pywin32、**opencv-python（新增运行时依赖，环境里已装 5.0.0.93，`tools/` 下的探测脚本早已在用）**、pytest。

**Spec:** `docs/superpowers/specs/2026-11-30-aimed-click-design.md`（下称"设计文档"）。执行者必须先读它，尤其是第 1、5 节。

## Global Constraints

- 在当前分支 `feat/auto-trade-v1` 上做。工作区里有用户的未跟踪文件和已改动的 `data/price.csv`，**每次提交都用显式路径 `git add <文件>`，绝不用 `git add -A` / `git add .`**。
- 每个提交信息末尾加一行 `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`。
- 基线：`python -m pytest -q` 现有 544 个测试全部通过；**每个任务结束时必须仍然全部通过**。开关关闭（`aimer=None`）时行为与现在逐字节一致，旧测试一个都不改（Task 6 对 `tests/fakes.py` 的重构、Task 3 往一个参数化列表里加一项除外）。
- 面向操作者的所有消息、日志详情用中文；机器原因码用大写英文（`AIM_FAILED`、`AIM_CURSOR_LOST`）。
- 所有坐标用客户区坐标。点击热点是游戏光标精灵的尖端（模板左上角），不是系统指针。
- 精灵匹配常量：`MATCH_MAX = 0.10`（带掩码的 `TM_SQDIFF_NORMED`）、掩码做 3×3 腐蚀、`AMBIGUITY_DIST = 15`、`ROI_PAD = 90`、`TIP_MARGIN = 3`、`AIM_TOL = 1`、`AIM_ITERS = 8`、`AIM_CLICK_ATTEMPTS = 4`；定位先等 `LOCATE_WAIT_S = 0.2`，再最多 `LOCATE_TRIES = 4` 次截图、间隔 `LOCATE_GAP_S = 0.15`，**连续两帧匹配位置完全一致**才采信。
- 瞄准模式不使用 `click_alt` 通道、螺旋偏移、`click_bias`、`initial_offset`。
- 任何守卫拒绝（停止热键、窗口丢失/不在最前、交易窗口消失）都不得按下；最后一次测量之后到按下之间不得再移动指针。

## Review Focus

1. 搜索范围内有两个光标样图案（参考截图里本来就带着真实光标）：必须按"找不到"处理，不能猜一个去点（Task 2、Task 6）。
2. 修正移动后偏移又变了（最坏情形：每次移动都重新随机）：必须 `NOT_CONVERGED`、一次都不按下，而不是在没收敛的位置点（Task 2、Task 8）。
3. 瞄准过程中停止热键触发、游戏窗口丢失、交易窗口被关：零次按下（Task 2、Task 8、Task 9）。
4. 己方确认框已经是勾选状态：瞄准模式下也绝不再点，否则会反选（Task 7）。
5. 精灵模板整体失效（换皮肤/缩放）：不能让之后每一笔交易都中止并把窗口留着，必须设置停止并报 `AIM_CURSOR_LOST`（Task 8、Task 9、Task 10、Task 12）。

---

### Task 1: 精灵模板进资产库，提交设计文档与实验证据

**Files:**
- Create: `docs/reference/cursor-sprite.png`、`docs/reference/cursor-sprite-mask.png`（从 `probe_out/sprite-template.png`、`probe_out/sprite-mask.png` 复制；`probe_out/` 被 git 忽略）
- Modify: `mhxy_trade/assets.py`（`Assets` 加 `cursor_sprite: Image`、`cursor_sprite_mask: Image`，各 27×27×3；掩码 0/255）、`tools/make_assets.py`（`build_assets` 多收这两张参考图，`write_assets` 照常写出；同时更新所有调用 `build_assets` 的地方，先 `grep -rn build_assets`）、`mhxy_trade/assets/cursor_sprite.png`、`mhxy_trade/assets/cursor_sprite_mask.png`（由 `python tools/make_assets.py` 生成）
- Test: `tests/test_layout.py`（资产尺寸断言）
- Commit 但不改动：`docs/superpowers/specs/2026-11-30-aimed-click-design.md`、本计划、`tools/cursor_sprite_probe.py`、`tools/cursor_hotspot_probe.py`、`docs/superpowers/cursor-sprite-probe.md`、`docs/superpowers/cursor-hotspot-probe.md`（设计文档引用它们作证据）

**Interfaces:**
- Produces: `load_assets().cursor_sprite`、`load_assets().cursor_sprite_mask`，均为只读 `np.ndarray`，形状 `(27, 27, 3)`；模板左上角即点击热点。

- [ ] **Step 1: 写失败测试** `test_assets_have_the_layout_sizes` 末尾追加：`a.cursor_sprite.shape == (27, 27, 3)`、`a.cursor_sprite_mask.shape == (27, 27, 3)`、掩码只含 0/255、掩码里 255 的像素数 == 375。
- [ ] **Step 2: 运行** `python -m pytest tests/test_layout.py -q`，预期失败（`Assets` 没有该字段）。
- [ ] **Step 3: 实现** 复制两张参考图进 `docs/reference/`；扩展 `Assets` 与 `make_assets`（参考图原样复制并校验尺寸，风格同 `load_trade_button_enabled_reference`）；运行 `python tools/make_assets.py` 生成两张资产。`test_make_assets_regenerates_the_committed_assets_exactly` 必须保持通过。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过（544 + 新断言）。
- [ ] **Step 5: 提交**：`git add docs/reference/cursor-sprite.png docs/reference/cursor-sprite-mask.png mhxy_trade/assets.py mhxy_trade/assets/cursor_sprite.png mhxy_trade/assets/cursor_sprite_mask.png tools/make_assets.py tests/test_layout.py docs/superpowers/specs/2026-11-30-aimed-click-design.md docs/superpowers/plans/2026-11-30-aimed-click.md tools/cursor_sprite_probe.py tools/cursor_hotspot_probe.py docs/superpowers/cursor-sprite-probe.md docs/superpowers/cursor-hotspot-probe.md`，信息 `feat: add the game cursor sprite as an asset and record the hotspot evidence`。

### Task 2: `aiming.py` 核心——精灵定位与闭环瞄准

**Files:**
- Create: `mhxy_trade/aiming.py`、`tests/test_aiming.py`
- Modify: `pyproject.toml`（`dependencies` 加 `"opencv-python"`）、`tests/helpers.py`（加 `paint_cursor`）

**Interfaces:**
- Consumes: `load_assets().cursor_sprite` / `.cursor_sprite_mask`（Task 1）；`model.Rect`、`model.Image`。
- Produces（`mhxy_trade/aiming.py`）：
  - 常量见 Global Constraints；`OUTCOME_AIMED = "aimed"`、`OUTCOME_PRESSED = "pressed"`、`OUTCOME_CURSOR_NOT_FOUND = "CURSOR_NOT_FOUND"`、`OUTCOME_NOT_CONVERGED = "NOT_CONVERGED"`、`OUTCOME_REFUSED = "REFUSED"`。
  - `@dataclass(frozen=True) class AimResult: outcome: str; target: tuple[int,int]; tip: tuple[int,int] | None; pointer: tuple[int,int] | None; errors: tuple[tuple[int,int], ...]`，`errors` 是每次测量的 `目标 − 尖端`。
  - `class SpriteFinder: __init__(self, template: Image, mask: Image)`；`@classmethod from_assets(cls) -> SpriteFinder`；`find(self, frame: Image, roi: Rect) -> tuple[int, int, float] | None`，返回 `(尖端x, 尖端y, 得分)`。
  - `aim_roi(rect: Rect) -> Rect`：以 `rect.center()` 为中心、边长 `2*ROI_PAD+1` 的矩形（`find` 自己裁剪到画面内）。
  - `tip_inside(tip, rect: Rect, margin: int = TIP_MARGIN) -> bool`；`rect` 宽或高小于 `2*margin+1` 抛 `ValueError`。
  - `locate(finder, roi, capture, sleep) -> tuple[int,int] | None`；`capture` 返回 `None` 表示守卫拒绝，此时抛模块内部异常 `_Refused`（不对外导出，`aim` 捕获）。
  - `aim(rect: Rect, *, finder, capture, pointer, move, sleep) -> AimResult`：`capture: Callable[[], Image | None]`、`pointer: Callable[[], tuple[int,int]]`、`move: Callable[[int,int], bool]`（`False` = 守卫拒绝）、`sleep: Callable[[float], None]`。
- tests/helpers.py: `paint_cursor(frame: Image, tip: tuple[int,int]) -> None`——就地把 `cursor_sprite` 里掩码为 255 的像素贴到 `tip` 处，超出画面部分裁掉。

- [ ] **Step 1: 写失败测试**（`tests/test_aiming.py`）：
  - `test_finder_locates_the_native_sprite_in_the_reference_fixtures`：对 `fixture_raw(1..9)`（整幅截图，1036×831）用整帧 ROI 调 `find`，位置依次应为 `{1:(668,259),2:(664,357),3:(405,285),4:(508,255),5:(410,253),6:(481,303),7:(136,348),8:(210,346),9:(269,364)}`，得分 `≤ 0.06`。（这些是实机截图里本来就带着的真实光标，是现成的真值。）
  - `test_painted_sprite_is_found_at_the_exact_tip`：在 fixture 01 的 `(300,140)`、`(520,110)`、`(410,400)`、`(350,415)` 各贴一个，用 `aim_roi` 搜，位置精确等于贴的位置，得分 `< 0.01`。
  - `test_two_sprites_in_the_roi_are_ambiguous`：贴在 `(300,140)` 和 `(340,140)`，`find` 返回 `None`；只贴一个返回非 `None`。
  - `test_a_roi_smaller_than_the_template_or_off_the_frame_returns_none`：ROI 宽 20、ROI 完全在画面外，均返回 `None`，不抛异常。
  - `test_non_finite_scores_are_treated_as_no_match`：整幅纯色画面 `find` 返回 `None`。
  - 用桩世界测试逻辑（桩 `finder.find` 返回 `指针+偏移`，桩 `move` 更新指针，可配置"每次移动偏移都重新随机"）：
    - `test_aim_converges_in_two_measurements_for_a_stable_offset`：偏移 `(12,-5)`，结果 `outcome == "aimed"`，`errors == ((-12,5),(0,0))`，且世界事件日志的最后一项是截图（最后一次测量后没有移动）。
    - `test_aim_gives_up_when_every_move_rerolls_the_offset`：偏移序列每次都不同，`outcome == "NOT_CONVERGED"`，测量次数恰好 `AIM_ITERS`。
    - `test_aim_reports_cursor_not_found_after_locate_tries`：`find` 恒返回 `None` → `CURSOR_NOT_FOUND`，截图 `LOCATE_TRIES` 次，`sleep` 的第一个参数是 `LOCATE_WAIT_S`，没有任何移动。
    - `test_locate_needs_two_identical_consecutive_measurements`：`find` 依次返回位置 A、B、B → 采信 B（共 3 次截图）；A、B、A、B → `None`。
    - `test_a_refused_capture_or_move_stops_at_once`：`capture` 返回 `None` → `REFUSED` 且无移动；`move` 返回 `False` → `REFUSED`。
    - `test_tip_inside_uses_the_margin`：70×23 的矩形，距边 2 像素为 `False`、3 像素为 `True`；5×5 矩形抛 `ValueError`。
- [ ] **Step 2: 运行** `python -m pytest tests/test_aiming.py -q`，预期失败（模块不存在）。
- [ ] **Step 3: 实现** `mhxy_trade/aiming.py` 与 `paint_cursor`，并更新 `pyproject.toml`。`SpriteFinder.__init__` 把掩码任一通道 >0 视为不透明、`cv2.erode` 3×3 后转 `float32` 三通道。`find` 要点：ROI 裁到画面内、小于模板返回 `None`；`cv2.matchTemplate(sub, template, cv2.TM_SQDIFF_NORMED, mask=mask)`；**先 `np.nan_to_num(res, nan=1.0, posinf=1.0, neginf=1.0)`**（带掩码匹配在纯色区域会给出 inf/NaN）；最小得分 `> MATCH_MAX` 返回 `None`；把最佳位置周围 `|dx|<AMBIGUITY_DIST` 且 `|dy|<AMBIGUITY_DIST` 的格子置 1.0 后，若剩余最小得分仍 `≤ MATCH_MAX` 则视为歧义返回 `None`。`aim` 循环：`locate` → 误差 → 若 `max(|ex|,|ey|) ≤ AIM_TOL` 且 `tip_inside` 则成功，否则 `move(指针 + 误差)`，最多 `AIM_ITERS` 次测量。
- [ ] **Step 4: 运行** `python -m pytest tests/test_aiming.py -q` 然后 `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/aiming.py tests/test_aiming.py tests/helpers.py pyproject.toml`，信息 `feat: locate the game cursor sprite and aim its tip at a rectangle`。

### Task 3: `LiveGame.pointer_client()` 与 `LiveGame.press()`

**Files:**
- Modify: `mhxy_trade/winapi.py`、`tests/test_winapi_guards.py`

**Interfaces:**
- Produces: `LiveGame.pointer_client(self) -> tuple[int, int]`（`GetCursorPos` 减客户区屏幕原点；读不到抛 `GameWindowNotReady("读不到系统指针位置")`）；`LiveGame.press(self) -> None`（原地按下并抬起左键，**不移动指针**）。

- [ ] **Step 1: 写失败测试**（沿用该文件的 `game`、`sent` fixture 和 `monkeypatch` 风格）：
  - `test_pointer_client_subtracts_the_client_origin`：`_client_rect_screen` 返回 `Rect(10,8,…)`、`_get_cursor_pos` 返回 `(110,58)` → `(100,50)`；`_get_cursor_pos` 返回 `None` → 抛 `GameWindowNotReady`。
  - `test_press_sends_down_then_up_and_never_moves`：`_require_ready` 置空、`winapi.time.sleep` 置空；`sent` 恰好 2 项，`call[0].mi.dwFlags` 依次含 `_MOUSEEVENTF_LEFTDOWN`、`_MOUSEEVENTF_LEFTUP`，且都不含 `_MOUSEEVENTF_MOVE`。
  - `test_press_releases_the_button_when_the_window_leaves_between_down_and_up`：`window_ok` 第一次真、之后假 → 先发抬起再抛 `GameWindowNotReady`，`sent` 的最后一项是 LEFTUP。
  - 在现有 `test_input_refused_when_window_not_ok` 的参数化列表里追加 `lambda g: g.press()`。
- [ ] **Step 2: 运行** `python -m pytest tests/test_winapi_guards.py -q`，预期失败。
- [ ] **Step 3: 实现** 两个方法；`press` 的守卫、按下/抬起间隔 0.05 秒、窗口丢失先抬起再失败关闭，与 `click` 里按键部分完全一致（复用相同的中文消息）。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/winapi.py tests/test_winapi_guards.py`，信息 `feat: add pointer readback and an in-place press to LiveGame`。

### Task 4: 配置项 `aim_clicks`

**Files:**
- Modify: `mhxy_trade/config.py`、`config.example.toml`、`tests/test_config.py`

**Interfaces:**
- Produces: `Config.aim_clicks: bool = False`；TOML 键 `aim_clicks`，必须是 `true`/`false`，否则 `ConfigError("配置项 aim_clicks 必须是 true 或 false（当前 …）")`；`Config(aim_clicks="yes")` 直接构造同样抛该错误。

- [ ] **Step 1: 写失败测试**：默认 `False`；`aim_clicks = true` 读出 `True`；`aim_clicks = 1`、`"true"` 抛 `ConfigError` 且消息含 `aim_clicks`；直接构造非布尔抛 `ConfigError`；`config.example.toml` 里有一行被注释的 `# aim_clicks = false` 及中文说明（测试读文件断言包含 `aim_clicks`）。
- [ ] **Step 2: 运行** `python -m pytest tests/test_config.py -q`，预期失败。
- [ ] **Step 3: 实现**（`_KEYS` 加项；`__post_init__` 校验类型；`from_toml` 读取）。示例配置说明里写清：先默认关闭，真机验证（`tools/aim_check.py`）通过后再改为 `true`。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/config.py config.example.toml tests/test_config.py`，信息 `feat: add the aim_clicks config switch`。

### Task 5: `Aimer`、`AimLog`、尝试详情

**Files:**
- Modify: `mhxy_trade/aiming.py`、`tests/test_aiming.py`

**Interfaces:**
- Consumes: Task 2 的 `aim`、`SpriteFinder`、`AimResult`；`model.Clock`。
- Produces：
  - `class AimLog: __init__(self, log_dir: Path, now: Callable[[], datetime] = datetime.now)`；`record(self, control: str, result: AimResult, hit: bool | None = None) -> None`，往 `<log_dir>/<YYYYMMDD>/aim.jsonl` 追加一行 UTF-8 JSON（`ensure_ascii=False`）：`time`（`%H:%M:%S`）、`control`、`target`、`outcome`、`steps`（`len(errors)`）、`errors`、`tip`、`pointer`、`offset`（`tip − pointer`，缺一为 `null`）、`hit`。写入失败（`OSError`）静默忽略。
  - `class Aimer: __init__(self, finder: SpriteFinder, clock: Clock, log: AimLog | None = None)`；属性 `last: AimResult | None`；`aim_press(self, game, rect: Rect, *, capture, move, press: Callable[[], bool]) -> AimResult`（`pointer=game.pointer_client`、`sleep=self.clock.sleep`；`aim` 得到 `aimed` 后调用 `press()` 一次，返回 `False` 则结果为 `REFUSED`，否则 `pressed`；结果存入 `self.last`；**不写日志**）；`log(self, control: str, hit: bool | None = None) -> None`（把 `self.last` 写进 `AimLog`，无 `last` 或无 `log` 时什么都不做）。
  - `describe_aim_attempts(attempts: Sequence[tuple[str, bool | None]]) -> str`、`all_cursor_lost(attempts) -> bool`（非空且每项的 outcome 都是 `CURSOR_NOT_FOUND`）。

- [ ] **Step 1: 写失败测试**：
  - `test_aim_log_appends_one_json_line_per_record`：注入 `now` 为 `datetime(2026,11,30,21,5,6)`，写两条后文件 `…/20261130/aim.jsonl` 有 2 行，第一行解析后 `control == "召唤兽标签"`、`steps == 2`、`offset == [12,-5]`、`hit is None`；含中文的行按 UTF-8 读回不乱码。
  - `test_aim_log_swallows_write_errors`：`log_dir` 指向一个已存在的普通文件，`record` 不抛异常。
  - `test_aim_press_presses_exactly_once_when_aimed`：桩世界 + 计数的 `press`；`pressed` 且 `press` 调了 1 次；`aim` 失败时 `press` 调 0 次；`press` 返回 `False` 得 `REFUSED`；`aimer.last` 是最近一次结果；`aim_press` 本身不产生日志，`aimer.log("x", True)` 才产生。
  - `test_describe_aim_attempts_is_chinese_and_counts_every_try`：`[("CURSOR_NOT_FOUND",None),("NOT_CONVERGED",None),("pressed",False),("pressed",True),("pressed",None)]` → `"尝试 5 次：第 1 次找不到游戏光标、第 2 次瞄准未收敛、第 3 次已点击但未命中、第 4 次命中、第 5 次已点击（无法验证）"`。
  - `test_all_cursor_lost`：空列表 `False`；全是 `CURSOR_NOT_FOUND` `True`；混入一个 `NOT_CONVERGED` `False`。
- [ ] **Step 2: 运行** `python -m pytest tests/test_aiming.py -q`，预期失败。
- [ ] **Step 3: 实现**。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/aiming.py tests/test_aiming.py`，信息 `feat: add the Aimer, the aim log and attempt diagnostics`。

### Task 6: 假游戏的"光标世界"

**Files:**
- Modify: `tests/fakes.py`
- Create: `tests/test_cursor_world.py`

**Interfaces:**
- Consumes: Task 2 的 `tests/helpers.paint_cursor`。
- Produces（`tests/fakes.py`）：
  - `class CursorWorld: __init__(self, offsets: Sequence[tuple[int,int]] = ((14,-6),), reroll: Literal["long","every","never"] = "long", long_move_px: int = 30, hit: Literal["tip","pointer"] = "tip", sprite_visible: bool = True, hide_after_presses: int | None = None)`：游戏光标尖端 = 系统指针 + 当前偏移。`reroll="long"`：单次移动距离 ≥ `long_move_px` 时换下一个偏移（循环取 `offsets`）；`"every"`：每次移动都换；`"never"`：始终用第一个。`hide_after_presses=n`：按下 n 次之后不再画精灵。
  - `ScriptedGame(..., cursor_world: CursorWorld | None = None)`；有世界时：`capture()` 在画面上用 `paint_cursor` 画出精灵（`sprite_visible` 为假或已隐藏时不画）；新增 `pointer_client() -> tuple[int,int]`、`move_path_to(x, y)`（等同 `move_to`，同样记录 `("move",x,y)`）、`press()`（记录 `("press",)`，并按**尖端**命中，`hit="pointer"` 时按指针命中）；`click(x,y)`（旧路径）在有世界时也按尖端命中；新增属性 `press_points: list[tuple[int,int]]`（每次按下的命中点）。无世界时所有旧行为不变。
  - `AIM_CONTROL_RECTS: list[Rect]`：模块级列表，当前含两个标签、己方确认框、己方银两框、交易按钮、取消按钮（Task 10 追加中性矩形）。
  - 实现方式：把 `ScriptedGame.click` 里"命中分派"部分抽成 `_click_at(x, y)`，`click` 与 `press` 都调它；`_record` 的动作集合加入 `"press"`。

- [ ] **Step 1: 写失败测试**（`tests/test_cursor_world.py`）：
  - `test_the_sprite_is_painted_at_pointer_plus_offset`：世界偏移 `(14,-6)`，`move_to(300,140)` 后 `capture()`，用 `SpriteFinder.from_assets().find(frame, aim_roi(...))` 在 `(314,134)` 找到。
  - `test_press_hits_the_control_under_the_tip_not_the_pointer`：偏移 `(14,-6)`，指针放在召唤兽标签中心 → `press()` 后视图仍是物品；指针放在 `标签中心 − (14,−6)` → `press()` 后视图变成召唤兽。
  - `test_legacy_click_also_follows_the_tip_in_a_cursor_world`：同上用 `click(标签中心)` 不切换视图。
  - `test_reroll_modes`：`long` 模式下小于 30 像素的移动偏移不变、大于等于 30 的移动换成下一个偏移；`every` 每次都换；`never` 从不换。
  - `test_hide_after_presses_stops_painting_the_sprite`。
  - `test_native_sprites_in_fixtures_01_to_06_never_sit_fully_inside_an_aim_roi`：对 `AIM_CONTROL_RECTS` 里每个控件的 `aim_roi`，用 Task 2 的原生光标位置表（fixture 1–6）断言 27×27 的精灵外框没有整个落在 ROI 内。（守住"画面里不会出现第二个光标"这个假设。）
  - 世界为 `None` 时，现有 `tests/` 全部不受影响（跑全量即验证）。
- [ ] **Step 2: 运行** `python -m pytest tests/test_cursor_world.py -q`，预期失败。
- [ ] **Step 3: 实现**（上述重构 + 新类）。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add tests/fakes.py tests/test_cursor_world.py`，信息 `test: add a cursor world to the scripted game`。

### Task 7: `click_verified` 的瞄准模式

**Files:**
- Modify: `mhxy_trade/clicking.py`、`tests/test_clicking.py`

**Interfaces:**
- Produces: `click_verified(..., aim: Callable[[], str] | None = None, record_aim: Callable[[str, bool | None], None] | None = None)`（追加的两个关键字参数）。`aim` 回调由调用方绑好控件矩形，返回 `OUTCOME_*` 字符串；`record_aim(outcome, hit)` 在每次尝试结束时调用（按下并验证过的传验证结果，瞄准失败的传 `None`）。

模式语义（`aim is not None` 时；`aim is None` 时旧代码路径一字不动）：`tries` 是**总尝试次数，瞄准失败也算一次**；每次尝试 = `park()` → `sleep(TRAVEL_S)` → [`precheck`] → `move(x, y)` 粗移动 → `sleep(settle)` → （点击间隔规则同旧路径）→ `aim()` → 若 `"refused"`（`REFUSED`）立即返回 `False`；非 `"pressed"` 则 `record_aim(outcome, None)` 并进入下一次尝试；`pressed` 则 `sleep(settle)` → `park()` → `capture()` → `verify` → `record_aim("pressed", hit)`，命中返回 `True`。不使用 `ordered_offsets`、`click_bias`、`initial_offset`、`avoid`、通道交替。

- [ ] **Step 1: 写失败测试**（沿用该文件的桩游戏风格，用事件日志记录 `park/move/aim/capture`）：
  - `test_aim_mode_runs_park_travel_aim_park_capture_and_never_calls_click`：成功时事件序列精确为 `park, move(目标), aim, park, capture`，`game.click` 零次，返回 `True`，`record_aim` 收到 `[("pressed", True)]`。
  - `test_an_aim_failure_counts_as_an_attempt_and_is_retried`：`aim` 依次返回 `NOT_CONVERGED`、`pressed` → 两次尝试，`record_aim` 收到 `[("NOT_CONVERGED", None), ("pressed", True)]`。
  - `test_the_aim_budget_is_tries_including_failures`：`tries=4` 且 `aim` 恒 `NOT_CONVERGED` → 返回 `False`，`aim` 恰好调 4 次，`capture` 零次。
  - `test_a_missed_press_is_retried_with_a_fresh_aim`：`verify` 先 `False` 后 `True` → `aim` 两次，`record_aim` 收到 `[("pressed", False), ("pressed", True)]`。
  - `test_a_refused_aim_gives_up_at_once`：`aim` 返回 `REFUSED` → 返回 `False`，之后不再有任何事件。
  - `test_an_already_checked_box_is_never_aimed_at`：`precheck` 返回 `"done"` → 返回 `True`，`aim` 零次；返回 `"blocked"` → `False`，`aim` 零次。
  - `test_aim_mode_ignores_bias_initial_offset_and_the_spiral`：`game.click_bias=(4,4)`、`initial_offset=(1,1)`，所有粗移动目标都恰好是 `(x, y)`。
- [ ] **Step 2: 运行** `python -m pytest tests/test_clicking.py -q`，预期失败。
- [ ] **Step 3: 实现**：在 `click_verified` 开头 `if aim is not None: return _click_verified_aimed(...)`，新分支写成独立的私有函数，旧循环不动。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/clicking.py tests/test_clicking.py`，信息 `feat: add an aimed mode to click_verified`。

### Task 8: 读取器的瞄准模式（视图标签）

**Files:**
- Modify: `mhxy_trade/reader.py`、`tests/test_reader.py`

**Interfaces:**
- Consumes: Task 5 的 `Aimer`、`describe_aim_attempts`、`all_cursor_lost`；Task 7 的 `click_verified(aim=…, record_aim=…)`；Task 6 的 `CursorWorld`。
- Produces: `TradeReader.__init__(..., stop=None, aimer: Aimer | None = None)`；`class AimCursorLost(ReadError)`（`reader.py` 内）。`aimer is None` 时 `_switch_view` 走旧代码；否则走新的 `_switch_view_aimed(target)`：用 `click_verified(..., aim=lambda: aimer.aim_press(game, tab_rect(target), capture=self._capture_confirmed, move=self._move_path_guarded, press=self._press_guarded).outcome, tries=AIM_CLICK_ATTEMPTS, park=self._park_move, move=self._move_path_guarded, capture=self._capture_confirmed, verify=<detect_view == target>, record_aim=…)`。新增私有方法 `_move_path_guarded(x, y) -> bool`（`_guard_input()` 后 `game.move_path_to(x, y)`、`_require_window()`、返回 `True`）与 `_press_guarded() -> bool`（`_guard_input()` 后 `game.press()`、`_require_window()`、返回 `True`）。失败时：每次尝试用 `aimer.log("视图标签：物品/召唤兽", hit)` 记日志；若所有尝试都是 `CURSOR_NOT_FOUND`（`all_cursor_lost`）→ 设置 `self.stop`（不为 `None` 时）并抛 `AimCursorLost`，消息含"找不到游戏光标"与 `describe_aim_attempts`；否则抛普通 `ReadError`，消息形如 `连续 N 次点击“召唤兽”后，交易窗口仍未切换到召唤兽视图；<describe_aim_attempts>`；两种失败都像 `_raise_window_absent` 那样把最后一帧存到 `log_dir/diag/aim-fail-<时间戳>.png`（保存失败不掩盖原错误）。

- [ ] **Step 1: 写失败测试**（用现有 `test_reader.py` 的 `ScriptedGame` 装配方式，加 `cursor_world`，`Aimer(SpriteFinder.from_assets(), FakeClock())`）：
  - `test_aimed_reader_switches_views_when_the_cursor_is_14px_off`：世界偏移 `(14,-6)`，读完一笔含召唤兽的交易，读数正确；`game.actions` 里没有 `("click", …)`，有 `("press",)`；`game.stray_clicks == []`。
  - `test_the_legacy_reader_misses_in_the_same_world`：同一世界、`aimer=None` → 抛 `ReadError`（证明这个世界确实复现了问题）。
  - `test_a_swallowed_aimed_press_is_retried_with_a_fresh_aim`：`swallow_tab_clicks(1)` → 视图仍切换成功，恰好 2 次 `press`。
  - `test_cursor_never_found_raises_aim_cursor_lost_and_sets_stop`：`sprite_visible=False` → `AimCursorLost`，`stop.is_set()`，零次 `press`，`log_dir/diag/aim-fail-*.png` 存在。
  - `test_a_non_converging_aim_raises_a_plain_read_error_and_presses_nothing`：`reroll="every"` → 抛 `ReadError` 但不是 `AimCursorLost`，`stop` 未设置，零次 `press`，消息含"瞄准未收敛"。
  - `test_stop_during_the_aim_sends_no_press`：第一次瞄准截图后触发停止 → `ReadError`，零次 `press`。
  - `test_the_aim_log_has_one_line_per_attempt`：注入 `AimLog(tmp_path)`，成功切换后 `aim.jsonl` 里有一行，`hit == true`，`control` 含"视图标签"。
- [ ] **Step 2: 运行** `python -m pytest tests/test_reader.py -q`，预期失败。
- [ ] **Step 3: 实现**（上述接口）。`_switch_view` 旧函数体不动，只在最前面加一行分派。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/reader.py tests/test_reader.py`，信息 `feat: switch trade views with aimed clicks`。

### Task 9: 执行器的瞄准底座与单次点击（银两框、取消）

**Files:**
- Modify: `mhxy_trade/runner.py`、`mhxy_trade/cli.py`（`_REASON_ZH`）、`tests/test_runner.py`、`tests/test_cli.py`

**Interfaces:**
- Consumes: Task 5 的 `Aimer`、`all_cursor_lost`；Task 8 的 `AimCursorLost`。
- Produces（`TradeRunner`）：`__init__(..., clock, aimer: Aimer | None = None)`；常量导入 `AIM_CLICK_ATTEMPTS`；私有 `_aim_capture() -> Image | None`、`_aim_move(x, y) -> bool`、`_aim_press() -> bool`（三者都先过 `_input_problem()`，把原因/画面存进 `_guard_reason/_guard_frame`，被拒返回 `None`/`False`；`_aim_move` 用 `game.move_path_to`，`_aim_press` 用 `game.press`）；`_aimed_click(rect, control, *, attempts=AIM_CLICK_ATTEMPTS) -> str`，返回 `"pressed"`、`"REFUSED"`、`"AIM_FAILED"` 或 `"AIM_CURSOR_LOST"`：每次尝试 `_park(settle=False)` → `sleep(TRAVEL_S)` → `_aim_move(rect.center())` → `sleep(cfg.settle_s)` → `aimer.aim_press(...)` → `aimer.log(control)`；`pressed` 后 `sleep(cfg.settle_s)` 返回；`REFUSED` 立即返回；用完 `attempts` 次后若 `all_cursor_lost` 返回 `AIM_CURSOR_LOST` 否则 `AIM_FAILED`，并把最后一帧存为 `diag/aim-fail-<时间戳>.png`（用现有 `_save_diag_frame(frame, "aim-fail")`）。`_click(rect)` 开头加分派：`aimer` 不为空时调 `_aimed_click`，控件名按 `{silver_rect("own"): "己方银两框", cancel_button_rect(): "取消按钮"}` 取（其余回退 `"控件"`），`pressed` 返回 `True`，其余把 `_guard_reason` 设为对应原因后返回 `False`。`_input_failure` 里 `AIM_CURSOR_LOST` 与 `UNKNOWN_SCREEN`、`WINDOW_LOST` 一样 `self.stop.set()`。`_handle_read_error` 最前面加：`exc` 是 `AimCursorLost` 时 `self.stop.set()` 并返回 `_finish("aborted", ("AIM_CURSOR_LOST", str(exc)), None, None)`。
- `cli._REASON_ZH` 增加 `"AIM_FAILED": "瞄准失败"`、`"AIM_CURSOR_LOST": "找不到游戏光标，已停止"`。

- [ ] **Step 1: 写失败测试**（沿用 `test_runner.py` 现有的装配辅助，加 `cursor_world` 与 `aimer`）：
  - `test_aimed_cancel_hits_the_cancel_button_with_a_17px_offset`：auto 档读到一笔会被拒绝的交易（沿用现有"未知物品被拒"的用例装配），世界偏移 `(-17,-12)` → 结果 `rejected`，窗口被关闭（取消生效），`game.stray_clicks == []`。
  - `test_a_cancel_that_cannot_be_aimed_aborts_with_aim_failed`：`reroll="every"` → `kind == "aborted"`、`reasons == ("AIM_FAILED",)`、`stop` 未设置、零次取消按下、`log_dir/diag/aim-fail-*.png` 存在。
  - `test_a_cancel_with_no_visible_cursor_aborts_and_stops_the_run`：`sprite_visible=False` → `reasons == ("AIM_CURSOR_LOST",)` 且 `stop.is_set()`。
  - `test_aim_cursor_lost_read_error_stops_the_run`：读取器抛 `AimCursorLost` → 结果 `("AIM_CURSOR_LOST", <消息>)` 且 `stop.is_set()`，没有任何点击。
  - `tests/test_cli.py::test_reason_translations_cover_the_aim_reasons`：两个新原因码都有中文。
- [ ] **Step 2: 运行** `python -m pytest tests/test_runner.py tests/test_cli.py -q`，预期失败。
- [ ] **Step 3: 实现**。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/runner.py mhxy_trade/cli.py tests/test_runner.py tests/test_cli.py`，信息 `feat: aim the single clicks (own silver box, cancel) and stop on a lost cursor`。

### Task 10: 中性矩形、失焦与己方确认框

**Files:**
- Modify: `mhxy_trade/layout.py`、`mhxy_trade/runner.py`、`tests/test_layout.py`、`tests/test_runner.py`、`tests/fakes.py`（`AIM_CONTROL_RECTS` 追加 `neutral_rect()`）

**Interfaces:**
- Produces: `layout.neutral_rect() -> Rect`（客户区坐标，至少 12×12）。已核实对话框底部那一条 `y=414..425`、`x=107..606` 在 fixture 01–06 里逐像素完全一致，建议取 `Rect(310, 414, 100, 12)`；`neutral_point()` 保持原样（旧路径用）。
- `TradeRunner._defocus_after_typing`：`aimer` 不为空时改为**尽力而为**——先过 `_input_problem()`（被拒返回 `False`），再 `_aimed_click(neutral_rect(), "中性点失焦", attempts=1)`；`pressed` 后 `sleep(NEUTRAL_CLICK_SETTLE_S)` 并 `_park()`；`AIM_FAILED`/`AIM_CURSOR_LOST` **跳过**这一步、不当作失败（`_park()` 后返回 `True`）；`REFUSED` 返回 `False`。
- `_confirm_own`：`aimer` 不为空时向 `click_verified` 传 `aim=lambda: aimer.aim_press(game, checkbox_rect("own","items"), capture=self._aim_capture, move=self._aim_move, press=self._aim_press).outcome`、`tries=AIM_CLICK_ATTEMPTS`、`record_aim`（同时 `aimer.log("己方确认框", hit)`）、保留 `precheck` 与 `park`；不传 `initial_offset`、`click`、`click_alt`。失败收尾：若 `all_cursor_lost(attempts)` → `stop.set()` 并 `_finish("aborted", ("AIM_CURSOR_LOST", 详情), None, reading)`（不再去点取消）；否则沿用现有 `CHECKBOX_NOT_CHECKED` 路径（先 `_guarded_cancel`，再存 `checkbox-mismatch` 诊断帧），详情里用 `describe_aim_attempts(attempts)` 代替 `_offset_detail`。

- [ ] **Step 1: 写失败测试**：
  - `tests/test_layout.py::test_neutral_rect_is_static_clear_and_big_enough`：宽高都 ≥ 12；在 `fixture_frame(1..6)` 里该区域逐像素相同；不与任何标签、勾选框、银两框、物品格、数量框、交易/取消按钮相交；完全落在 `dialog_rect()` 内。
  - `tests/test_cursor_world.py::test_native_sprites_...` 因 `AIM_CONTROL_RECTS` 追加了 `neutral_rect()` 而覆盖它（该测试不改，只跑）。
  - `test_aimed_confirm_ticks_the_box_with_a_20px_offset`：fill 档、世界偏移 `(14,-6)`，结果 `filled`，`own_confirm_checked`，按下次数 == 银两框 1 + 中性点 1 + 确认框 1。
  - `test_a_swallowed_confirm_press_is_retried_until_it_ticks`：`swallow_own_confirm_clicks=1` → 确认框共 2 次按下后勾上。
  - `test_confirm_exhaustion_cancels_and_lists_the_aim_attempts`：`swallow_own_confirm_clicks=99` → `rejected`、`reasons[0] == "CHECKBOX_NOT_CHECKED"`，详情含"尝试 4 次"与"已点击但未命中"，取消按下发生，`diag/checkbox-mismatch-*.png` 存在。
  - `test_confirm_with_a_vanished_cursor_stops_the_run`：世界 `hide_after_presses=2`（银两框、中性点各按一次后精灵消失）→ `aborted`、`("AIM_CURSOR_LOST", …)`、`stop.is_set()`、没有取消按下。
  - `test_the_defocus_step_is_skipped_when_it_cannot_be_aimed`：给 `runner.aimer` 换成桩（`aim_press` 返回 `NOT_CONVERGED`）→ `_defocus_after_typing()` 返回 `True` 且零次按下；桩返回 `REFUSED` → 返回 `False`。
- [ ] **Step 2: 运行** `python -m pytest tests/test_layout.py tests/test_runner.py tests/test_cursor_world.py -q`，预期失败。
- [ ] **Step 3: 实现**。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/layout.py mhxy_trade/runner.py tests/test_layout.py tests/test_runner.py tests/fakes.py`，信息 `feat: aim the defocus click and the own confirm box`。

### Task 11: 交易按钮的瞄准点击

**Files:**
- Modify: `mhxy_trade/runner.py`、`tests/test_runner.py`

**Interfaces:**
- Consumes: Task 9 的 `_aimed_click` 相关私有方法（`_aim_*`）、Task 5 的 `Aimer`。
- Produces: `TradeRunner._finalize_aimed(total, reading) -> TradeOutcome`；`_finalize` 在 `_wait_trade_button_enabled` 通过之后加一行分派（`aimer` 不为空时 `return self._finalize_aimed(total, reading)`），**`_finalize` 其余代码不动**。

`_finalize_aimed` 的语义（与 `_finalize` 的决策表一致，只把"移动到偏移点 + `game.click`"换成"粗移动 + 瞄准 + 原地按下"）：最多 `AIM_CLICK_ATTEMPTS`（4）次尝试，瞄准失败也算一次；每次尝试都 `_park(settle=False)` → `sleep(TRAVEL_S)` → 停车状态下 `_input_problem()` 并确认 `trade_button_state == "enabled"`（否则走 `_after_finalize_timeout`，绝不点）→ `_aim_move` 粗移动 → `sleep(settle_s)` → `aimer.aim_press(game, trade_button_rect(), …)` → `aimer.log("交易按钮")`；按下后 `sleep(settle_s)`、`_park_if_window_present()`，然后 `step_timeout_s` 内轮询窗口：关闭 → `completed`；仍开着且按钮仍是 `enabled` 且还有尝试 → 下一次尝试；按钮变灰或已是最后一次 → 再等满 `finalize_timeout_s`，超时走 `_after_finalize_timeout`（带 `describe_aim_attempts` 详情）。轮询逻辑单独写成私有方法 `_poll_trade_window(deadline, total, reading) -> tuple[str, TradeOutcome | None, Image | None]`，只供新分支使用（旧 `_finalize` 里的闭包不动，这是有意的少量重复，为的是不碰旧路径）。所有尝试都没按下时：全是 `CURSOR_NOT_FOUND` → `stop.set()` 并 `aborted`（`AIM_CURSOR_LOST`）；否则走 `_after_finalize_timeout`。

- [ ] **Step 1: 写失败测试**（auto 档，`AUTO_CFG`，`cursor_world`）：
  - `test_aimed_trade_click_completes_with_a_20px_offset`：偏移 `(-17,-12)` → `completed`，交易按钮恰好 1 次按下，`stray_clicks == []`。
  - `test_a_swallowed_trade_press_is_retried_with_a_fresh_aim`：`swallow_trade_clicks=1` → 2 次按下后 `completed`。
  - `test_the_aimed_trade_budget_is_four_presses`：`after_trade="same"`（窗口不关、按钮保持可用）→ 交易按钮恰好 4 次按下，等满 `finalize_timeout_s` 后 `cancelled`（`FINALIZE_TIMEOUT`），详情含"尝试 4 次"。
  - `test_aim_failures_never_press_the_trade_button`：`reroll="every"` → 交易按钮零次按下；结果是 `aborted`（取消也瞄不准，`AIM_FAILED`）。
  - `test_a_slow_counterparty_after_the_aimed_press_is_not_cancelled`：`after_trade="disabled"`、窗口第 25 秒关闭、`finalize_timeout_s=40` → `completed`，1 次按下，零次取消按下。
  - `test_no_aimed_trade_press_lands_near_the_cancel_button`：所有 `press_points` 都不在取消按钮矩形内。
  - `test_a_grey_button_is_never_aimed_at`：`trade_button_never_enables=True` → 沿用 `TRADE_BUTTON_DISABLED` 取消路径，交易按钮零次按下。
- [ ] **Step 2: 运行** `python -m pytest tests/test_runner.py -q`，预期失败。
- [ ] **Step 3: 实现**。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/runner.py tests/test_runner.py`，信息 `feat: press the trade button with an aimed click`。

### Task 12: 启动自检与命令行接线

**Files:**
- Modify: `mhxy_trade/aiming.py`、`mhxy_trade/cli.py`、`tests/test_aiming.py`、`tests/test_cli.py`

**Interfaces:**
- Produces（`aiming.py`）：`class AimSetupError(Exception)`；`build_aimer(game, cfg: Config, clock: Clock) -> tuple[Aimer, tuple[int, int]]`：游戏缺少 `press`/`pointer_client`/`move_path_to` 任一方法 → `AimSetupError`；`move_to(park_point())`、`sleep(cfg.settle_s)`、在 `aim_roi` 里用 `locate` 找精灵，找不到 → `AimSetupError("找不到游戏光标：…")`（中文，提示检查游戏皮肤/缩放并用 `tools/cursor_sprite_probe.py` 复核）；成功返回 `(Aimer(SpriteFinder.from_assets(), clock, AimLog(cfg.log_dir)), 尖端 − 系统指针)`。
- `cli._cmd_run`：`ready` 之后、创建读取器和执行器之前，`cfg.aim_clicks` 为真时调用 `build_aimer`，打印 `光标尖端相对系统指针偏移 (dx,dy)；瞄准点击已启用。`，并把 `aimer` 传给 `TradeReader` 和 `TradeRunner`；`AimSetupError` 转 `_CliError`（退出码 2）。`aim_clicks` 为假时代码路径与现在完全一致。

- [ ] **Step 1: 写失败测试**：
  - `test_build_aimer_reports_the_offset`：`ScriptedGame` + `CursorWorld(offsets=[(14,-6)])` → 返回的偏移 `(14,-6)`，且游戏被移到了停车点。
  - `test_build_aimer_refuses_when_the_cursor_cannot_be_found`：`sprite_visible=False` → `AimSetupError`，消息含"找不到游戏光标"。
  - `test_build_aimer_refuses_a_game_without_the_aim_primitives`：用没有 `press` 的桩游戏 → `AimSetupError`。
  - `tests/test_cli.py::test_run_with_aim_clicks_prints_the_offset_and_starts`：配置 `aim_clicks = true` + 光标世界 → 输出含"光标尖端相对系统指针偏移 (14,-6)"，正常停止退出码 0（装配沿用 `test_run_starts_and_stops_cleanly`）。
  - `tests/test_cli.py::test_run_with_aim_clicks_exits_2_when_the_cursor_is_not_found`：`sprite_visible=False` → 退出码 2、输出含"找不到游戏光标"，游戏上没有任何 `("click",…)`/`("press",)`。
  - `test_run_without_aim_clicks_never_builds_an_aimer`：配置不含该项 → 既有行为不变（现有 CLI 测试全部通过即验证）。
- [ ] **Step 2: 运行** `python -m pytest tests/test_aiming.py tests/test_cli.py -q`，预期失败。
- [ ] **Step 3: 实现**。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add mhxy_trade/aiming.py mhxy_trade/cli.py tests/test_aiming.py tests/test_cli.py`，信息 `feat: self-check the cursor sprite at startup and wire aim_clicks into run`。

### Task 13: 真机验证工具与文档

**Files:**
- Create: `tools/aim_check.py`、`tests/test_aim_check.py`
- Modify: `docs/superpowers/progress.md`、`docs/superpowers/specs/2026-11-30-aimed-click-design.md`（状态行改为"已批准（2026-11-30）"）

**Interfaces:**
- Produces（`tools/aim_check.py`，用户在管理员终端运行，**只点标签、确认框和中性点，绝不点交易和取消**）：流程同 `tools/checkbox_probe.py` 的启动（找窗口、`check_input_elevation`、等前台、确认交易窗口存在）；先 `build_aimer`（自检失败直接中文报错退出）；然后：标签往返 20 次（物品↔召唤兽各 10 次）、中性点失焦 10 次（只统计能否找到光标与是否收敛，这是该位置第一次实测）、先在己方银两框填入 1，再确认框勾选/取消各 10 次。每次点击用生产的 `Aimer.aim_press`（回调用 `LiveGame` 自带的 `window_ok` 守卫）并停车后验证，统计**首次尝试命中率**、平均测量步数、每次点击耗时；结果追加写入 `docs/superpowers/aim-check.md`。纯函数 `verdict(tab_hits, tab_total, box_hits, box_total) -> str`：标签与确认框都 100% 首次命中才是"通过"，否则"未通过"并列出两个比例。

- [ ] **Step 1: 写失败测试**：`test_verdict_passes_only_on_full_first_attempt_hits`（`(20,20,20,20)` 通过；`(19,20,20,20)`、`(20,20,19,20)` 未通过且文本含各自比例）；`test_aim_check_compiles_and_never_references_the_trade_or_cancel_buttons`（`py_compile`，并用 AST/源码断言不出现 `trade_button_rect`、`cancel_button_rect`）。
- [ ] **Step 2: 运行** `python -m pytest tests/test_aim_check.py -q`，预期失败。
- [ ] **Step 3: 实现** 工具；更新 `progress.md`：新增一节说明（a）实测结论——点击热点是光标精灵尖端、偏移约 ±20 像素且每次长距离移动重新随机，旧的盲猜方案因此时灵时不灵；`docs/reference/cursor-wand.png` 其实是"召唤兽"标签截图，旧的光标测量作废；（b）如何启用——`python tools/aim_check.py` 通过后在 `config.toml` 里把 `aim_clicks = true`，再按观察 → 填价 → 全自动逐档上线；（c）仍未验证项（确认框/交易按钮/银两框/取消按钮上的闭环点击、偏移成因、模板对其它客户端皮肤是否通用）；并把"下一步计划"一节改成以此为准。
- [ ] **Step 4: 运行** `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交** `git add tools/aim_check.py tests/test_aim_check.py docs/superpowers/progress.md docs/superpowers/specs/2026-11-30-aimed-click-design.md`，信息 `feat: add the aimed-click live check and document how to enable it`。

---

## Self-Review

- **设计文档覆盖**：目标 1–4 → Task 2/5/7–11；5.1 资产 → Task 1；5.2 → Task 2；5.3 → Task 3；5.4 → Task 7；5.5 各接入点 → Task 8（标签）、9（银两框、取消）、10（中性点、确认框）、11（交易按钮）；5.5a 失败结果与系统性停机 → Task 8–11；5.6 配置与自检 → Task 4、12；5.7 诊断 → Task 5（`aim.jsonl`）、Task 8–10（`aim-fail` 诊断帧、中文详情）；5.8 测试策略 → Task 2、6（含参考截图原生光标守卫）；5.9 真机验证 → Task 13。
- **类型一致**：`AimResult.outcome` 的五个取值、`OUTCOME_*` 常量、`Aimer.aim_press(game, rect, *, capture, move, press)`、`click_verified(aim=…, record_aim=…)`、`describe_aim_attempts` / `all_cursor_lost` 的入参 `Sequence[tuple[str, bool | None]]` 在各任务中一致；`_aimed_click` 的返回值取值集合与 Task 9/10 的用法一致。
- **未决事项（留给实现者）**：各常量真机数据出来后可调；`neutral_rect()` 的具体取值（Task 10 给了建议值与必须满足的测试条件）；`ScriptedGame` 里命中分派抽取的细节。
- **新增依赖** `opencv-python` 是本计划自己的决定（设计文档没有指名 OpenCV，但指定了带掩码的 `TM_SQDIFF_NORMED`，纯 numpy 实现会慢且阈值要重新标定）；交付说明里需要向用户明示。
