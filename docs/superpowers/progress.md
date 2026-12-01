# 开发与实测进度

最后更新：2026-12-01

自动交易工具的现状：架构、已真机验证的事实、怎么运行、有哪些诊断工具。
**下一个会话先读这份，再读 [next-session.md](next-session.md)（待办、已知缺陷、工作约定）。**
最初的设计与计划见 [设计文档](specs/2026-11-25-mhxy-auto-trade-design.md)、[实现计划](plans/2026-11-25-mhxy-auto-trade.md)（历史文档，其中点击方式已被取代）；点击方式的现行设计见 [瞄准点击设计](specs/2026-11-30-aimed-click-design.md)。

---

## 1. 当前状态

- 分支 `feat/auto-trade-v1`，**尚未合并**（用户决定先不处理分支；没有配置远程仓库）。657 个单元测试全部通过（`python -m pytest -q`，约 70 秒）。
- **真机：观察档、填价档、全自动档在瞄准点击下各成功一笔真实交易（总价 500）**，2026-12-01 21:18–21:22。
- **点击间歇失败的问题已解决**：根因是游戏自绘光标的尖端与系统指针有随机偏移，而游戏按尖端判定点击。现在每次点击前先在截图里量出尖端、把指针校正到尖端落在控件内再按下（第 3 节）。
- **旧的盲点击方案已废弃并从代码里删除**（提交 `ad14e25`）；资料归档在 [archive/legacy-click-scheme/](../../archive/legacy-click-scheme/README.md)。瞄准点击是唯一的点击方式，配置项 `aim_clicks` 已废弃（写 `true` 仍接受并忽略，其他值报错）。
- 已知缺陷和待办见 [next-session.md](next-session.md)。最主要的一条：全自动按过一次"交易"之后，程序还会每隔几秒再点（冗余，目前观察到没有副作用）。

## 2. 架构

数据流：`run` → 等游戏窗口到最前 → 启动自检（找光标）→ 循环：等交易窗口 → 读取（`TradeReader`）→ 决策（`decision`）→ 执行（`TradeRunner`）→ 记日志（`Logbook`）。

| 模块 | 职责 |
|---|---|
| `winapi.py` | Windows 层：找窗口、`grab` 截图（1036×831 客户区）、SendInput 鼠标键盘、管理员权限检查、等游戏到最前。`LiveGame` 只有这些输入原语：`move_to`、`move_path_to`（分段平滑移动）、`pointer_client`、`press`（原地按下松开）、`type_digits`、`press_backspaces` |
| `aiming.py` | 瞄准点击的核心：`SpriteFinder`（带掩码模板匹配找箭头光标和 I 形光标）、`aim`（闭环校正）、`Aimer`（`aim_press`、`press_in_place`、日志）、`build_aimer`（启动自检）、`AimLog`（`aim.jsonl`） |
| `clicking.py` | `click_verified`：一次带验证的点击的固定节奏（停车 → 走近 → 瞄准按下 → 停车 → 轮询验证），失败时按预算重试 |
| `reader.py` | `TradeReader`：固定顺序读取交易窗口（物品、悬停提示、数量、召唤兽、对方银两），切视图标签走瞄准点击并验证 |
| `runner.py` | `TradeRunner`：一次交易的状态机（等对方确认 → 己方银两 → 勾确认 → 点交易 / 取消），所有输入前都过守卫 |
| `decision.py` | 全部拒付规则；任何一条触发就拒绝，只有全部通过才接受 |
| `ui_state.py`、`recognize.py`、`digits.py`、`tooltip.py` | 精确像素匹配：交易窗口是否存在、视图、勾选框、交易按钮状态、图标/召唤兽行/数字字模/悬停提示。认不出就报"未知"，从不猜 |
| `layout.py` | 所有控件在客户区里的位置（逐像素量出）；`park_point`（停车点，画面空地）、`neutral_rect`（对话框底部的失焦区） |
| `templates.py`、`enroll.py`、`pricebook.py`、`config.py`、`logbook.py`、`hotkey.py`、`cli.py` | 模板库与录入、价格表、配置、每笔 JSON 日志、全局停止热键、命令行 |

测试替身在 `tests/fakes.py`：`ScriptedGame`（脚本化的假游戏）、`CursorWorld`（模拟游戏自绘光标及其随机偏移、I 形光标、光标停车滞后等）、`DirectAimer`（流程测试用：指针就是尖端，不画光标）。瞄准相关的测试用真的 `Aimer` + `CursorWorld`，其余流程测试用 `DirectAimer`。

## 3. 点击是怎么工作的（瞄准点击）

游戏自己画了一个 27×27 的鼠标图标（箭头，尖端在左上角），它相对系统指针偏移约 ±20 像素（实测到过 x 48 / y 21），**长距离移动一次就重新随机，静止或按下期间不变；游戏按图标尖端判定点击，不是按系统指针。**

一次瞄准点击（`click_verified` + `Aimer`）：

1. 守卫停车到画面空地（900,580）→ 等 `TRAVEL_S`（0.15 秒，让游戏看到一次真实的指针移动）；
2. `move_path_to` 走到控件中心附近，等一下；
3. 截图，在 ±90 像素窗口里找光标尖端（带掩码的 `TM_SQDIFF_NORMED`，阈值 `MATCH_MAX=0.10`，有歧义就当没找到）；
4. 把系统指针平移"目标 − 尖端"，重新量，最多 8 步直到误差在 ±1 像素内（通常 2–3 次测量）；
5. 最后一次守卫截图后，**原地按下**（`press_in_place`；如果指针在量完之后被动过，拒绝按下，按"未收敛"重来）；
6. 停车 → 等 `PARK_WAIT_S`（0.25 秒，光标要一点时间才离开控件）→ 最多 `VERIFY_POLLS`（3）次截图验证，验证不过才算没点中；
7. 每次尝试的结果是 `pressed / CURSOR_NOT_FOUND / NOT_CONVERGED / REFUSED`；一个点击最多 `AIM_CLICK_ATTEMPTS`（4）次尝试；全部都是找不到光标 → 整个运行停止（`AIM_CURSOR_LOST`）。

要点：

- **每次截图、移动、按下之前都过守卫**：停止热键、游戏窗口在最前、交易窗口还在（`_input_problem`，认为窗口消失时会再采样 `TRADE_WINDOW_SAMPLES`=4 次才拒绝，避免重绘闪一帧就中断）。任何一步拒绝都不点击（失败关闭）。
- **己方银两框上光标会变成青色 5×22 的 I 形**：箭头模板认不出，所以银两框的瞄准同时认箭头和 I 形光标（逐像素颜色差匹配，`IBEAM_MAX=300`），I 形的热点相对图片左上角是 (-1,+10)，瞄准容差 x ±8、y ±1（框宽 102）。
- **己方确认框勾上之后不能取消，银两、物品、召唤兽也都不能再改**（用户确认）。一个交易窗口里确认框只会被点一次；已勾选的确认框程序绝不再点（`precheck` 返回 `done`）。
- 诊断：每次瞄准一行到 `logs/<日期>/aim.jsonl`（目标、每步误差、尖端、指针、偏移、是否命中）；一个点击用完尝试仍失败时保存 `logs/diag/aim-fail-*.png`。
- 依赖：`opencv-python`（运行时依赖，写在 `pyproject.toml`）。
- 游戏以管理员权限运行 → **工具必须从管理员终端启动**，否则 Windows UIPI 会静默吞掉所有合成输入（程序启动时会检查并用中文提示）。

## 4. 真机已验证的事实

| 事实 | 依据 |
|---|---|
| 游戏客户区 1036×831，原点 (0,0)，与 9 张参考截图同尺寸；`grab` 可用，`printwindow` 不稳定 | `tools/probe.py`，静态区域逐像素差异 0 |
| 游戏进程以管理员权限运行；普通权限下合成输入被拦截 | 探测 + 令牌检查 |
| 游戏自绘光标的尖端偏移随机、移动一次后冻结（静止 8 秒不漂移）；SetCursorPos 与 SendInput 的移动游戏都看得到，偏移量级相同 | `tools/cursor_sprite_probe.py`，[报告](cursor-sprite-probe.md) |
| **游戏按光标尖端判定点击**：尖端在标签内、指针在外 8/8 成功；指针在内、尖端在外 0/8 | `tools/cursor_hotspot_probe.py`，[报告](cursor-hotspot-probe.md) |
| 闭环瞄准有效：20/20 次在 8 步内收敛到 ±1 像素，平均 2.5 次测量 | 同上 |
| 己方银两框上光标变成 I 形；其热点 y 恒为 +10（12/12），x 约 −1，散布 −6…+2 | `tools/aim_hover_probe.py`（[报告](aim-hover-probe.md)）、`tools/ibeam_probe.py`（[报告](ibeam-probe.md)） |
| 点完停车后立刻截图，游戏光标还没离开控件，确认框读成"未勾选/未知" → 点完先等 0.25 秒再读，没读到再读最多 3 次 | `aim.jsonl` + 用户肉眼观察 |
| 己方确认框勾上后不能取消，银两/物品/召唤兽也锁定；对方只有在我方确认之后才能点"交易" | 用户 |
| 点"交易"之后按钮外观不变（仍像"可用"），要等对方也点交易窗口才关闭；所以"按钮还是可用"不能证明点击没生效 | 用户（2026-12-01） |
| 游戏会画光标，停在标题栏上会让"窗口是否存在"的逐像素判断失败 → 停车点在画面空地 (900,580) | `logs/diag/absent-*.png` |
| 数字字形颜色随输入框焦点/背景变化 → 字模按前景形状匹配；银两框有闪烁光标、会吞前导 0 → 录入逐位、自动清空输入 | 实机截图对比 |
| 物品图标带堆叠数量角标与锁标 → 比较时屏蔽左上/右上角 | 实机图标对比 |
| 「交易」按钮有灰色（不可点）与深红（可点）两种状态 | 探测 + 抓图 |

## 5. 真机结果（2026-12-01）

`tools/aim_check.py`（数据见 [aim-check.md](aim-check.md)）：

| 控件 | 首次命中 |
|---|---|
| 视图标签（往返） | 80/80（每轮 20/20，平均 2.1–2.4 次测量） |
| 中性点失焦 | 55/55 |
| 己方银两框（I 形光标） | 15/15（键入 1 后银两框确实变化） |
| 己方确认框 | 每个交易窗口第一次点击都勾上（用户肉眼确认；程序验证也读到"勾选"） |

三档各一笔（`config.toml` 里的旧开关当时叫 `aim_clicks = true`）：

- 21:18 观察档：成交一笔，总价 500；
- 21:20 填价档：填 500、勾确认、不点交易；
- 21:22 全自动档：500 成交。程序按了 4 次"交易"（约每 7 秒一次），因为用户没有及时到另一个号点交易，窗口一直开着；**第一次点击其实就生效了**（第 4 节）。

## 6. 已知缺陷与未解之谜

详见 [next-session.md](next-session.md)。摘要：

- 按过一次"交易"后的冗余重复点击（需要设计一个"点一次、然后等"的流程）；
- 对方账号的标签页在最前时，读取视图曾连续 3 次"找不到游戏光标"（21:22:30–35），原因未明；
- 评审留下的低优先级事项（`import cv2` 惰性导入、`LiveGame.press` 的 `try/finally`、连续瞄准失败的停机断路器、`aim_check` 的小问题、`AIM_CURSOR_LOST` 停机后 `run` 退出码仍是 0 等）；
- 未解：I 形光标热点 x 方向 −6…+2 的散布成因；游戏图标偏移的成因；图标模板对其它皮肤/缩放是否通用（启动自检在不通用时会直接拒绝运行，不会盲点）；各常量（匹配阈值 0.10、歧义距离、搜索范围、尝试次数）等更多真机数据出来后可调。

## 7. 使用方式速查

```bash
# 管理员终端，游戏窗口保持最前
python -m mhxy_trade check-table --config config.toml
python -m mhxy_trade run --config config.toml --mode observe   # 只识别，不做交易操作
python -m mhxy_trade run --config config.toml --mode fill      # 填价、勾确认，不点交易
python -m mhxy_trade run --config config.toml --mode auto      # 全自动（必须先在配置里设 max_total 和 max_silver_digits）
python -m mhxy_trade enroll digits|item|summon|variant ...     # 录入模板（银两框会自动瞄准、清空、输入）

# 诊断工具（管理员终端、交易窗口打开；除 probe.py 外都会动鼠标）
python tools/probe.py                     # 只截图，检查截图与坐标是否与参考一致
python tools/aim_check.py                 # 瞄准点击的真机检查（完整：标签 20、中性点 10、银两框 10、确认框 1；勾上确认框后要你自己点取消）
python tools/aim_check.py --confirm-only  # 只测确认框（新开一笔交易再跑）
python tools/cursor_sprite_probe.py       # 游戏光标图标的位置与偏移（只移动，不点击）
python tools/cursor_hotspot_probe.py      # 点击热点是图标尖端还是系统指针（只点物品/召唤兽标签）
python tools/aim_hover_probe.py           # 银两框上光标的样子（只移动）
python tools/ibeam_probe.py               # I 形光标的热点位置（只移动）
python tools/make_assets.py               # 从参考截图重新生成 mhxy_trade/assets
```

停止热键：`Ctrl+Alt+F12`（任何时候按下都会立即停止所有自动操作）。

运行日志：`logs/<日期>/` 下每笔一个 JSON + 截图，`aim.jsonl` 是瞄准日志；`logs/diag/` 是诊断截图（`aim-fail-*`、`silver-mismatch-*`、`checkbox-mismatch-*`、`absent-*`）。

## 8. 不在版本库里的东西

`config.toml`（用户的配置）、`data/` 下的模板库（`icons/`、`summons/`、`glyphs/`、`index.json`）和 `data/price.csv` 的修改、`logs/`、`probe_out/`、`docs/superpowers/probe-report.md`（`tools/probe.py` 的输出）都不提交。`logs/diag/` 里有 849 个旧的诊断截图，其中相当一部分是修复前测试套件写进来的（成批出现的 `checkbox-mismatch-*`、`silver-mismatch-*` 基本都是；现在测试在临时目录里运行，不再污染），真机留下的混在里面；要清理的话先看一眼再删。
