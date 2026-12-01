# 梦幻西游端游自动收货交易 Implementation Plan

> **历史文档（2026-12-01 标注）**：v1 的实现计划，已执行完毕。其中的点击相关任务（盲点击、`click_verified` 的螺旋搜索、`click_bias`、双输入通道、点击校准工具）已被瞄准点击取代并从代码里删除——**不要照这份计划再实现点击**。当前状态见 [progress.md](../progress.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 对方在面对面交易窗口放上物品或召唤兽并勾选确认后，程序自动识别、按本地价格表算总价、填入己方银两、勾选确认并点"交易"。

**Architecture:** Python 包 `mhxy_trade`。识别全部是对游戏客户区画面做精确像素匹配（图标、数字字模、召唤兽整行、悬停提示的文字像素），不用 OCR/机器学习。纯逻辑（读取、决策、状态机）只依赖 `Game` 接口，所以能用 `docs/reference/screenshots/` 里的 9 张真实截图和一个脚本化的假游戏做测试；真实窗口截图和 SendInput 只在 `winapi.py` 里。

**Tech Stack:** Python 3.14（已装 numpy、Pillow、pytest；需新装 pywin32）、tomllib（标准库）。不用 opencv。

**Spec:** `docs/superpowers/specs/2026-11-25-mhxy-auto-trade-design.md`（下称"设计文档"）。执行者必须先读它，尤其是第 4、6 节。

## Global Constraints

- Windows；游戏是多标签客户端；游戏画面推算为 1024×768（未验证），系统缩放 100%，交易窗口位置固定。
- 前台操作：游戏窗口必须在最前、非最小化；用系统级模拟键鼠（SendInput）；点击位置 = 客户区原点 + 相对偏移。
- 精确像素匹配；不用 OCR 或机器学习；不读内存、不注入、不抓包。
- 只有对方勾选确认后才开始读取。读取顺序固定：先读完所有图标、数量、对方银两（鼠标不能压在格子上），再逐个悬停读提示，最后点"召唤兽"按钮读 3 行类型名，再点回"物品"视图。
- 金额 = 物品单价 × 数量 + 每只召唤兽单价（同类型两只算两次）；物品最多 3 格，召唤兽最多 3 行，可同时出现。
- 三档运行：观察 / 填价 / 全自动。观察档唯一允许的操作：点"物品/召唤兽"视图按钮、把鼠标移到物品格上；不点取消、勾选、"交易"，不输入金额。填价档不点"交易"。
- 拒绝规则（任一触发 → 点"取消"并写日志）：格子/数量/召唤兽名无法唯一确定或不在价格表；悬停提示没出现、被遮挡或变体未列出；对方支付银两不是 0；物品和召唤兽都为空；总价为 0 或超过单笔上限；读回银两与总价不一致；勾选后读回未显示已勾选；任一步骤超时。游戏窗口丢失、被遮挡、交易窗口中途消失 → 停止全部键鼠输入（不点取消）。
- 进入"全自动"档必须已配置单笔上限 `max_total` 和 `max_silver_digits`。
- 价格表是 UTF-8 CSV，列固定为 `类别,名称,识别方式,变体,单价`；类别∈{物品,召唤兽}；识别方式∈{图标,悬停,名称}，召唤兽固定为"名称"；悬停物品每个愿意收的变体一行，没列的变体一律拒收。
- 第一版只维护"魔兽要诀"这一种悬停物品，但代码不得写死物品类别；带数值的悬停物品（九眼天珠、精魄灵石）对方放上按"未知"处理。
- 每笔交易写一条日志，含决策时刻整个交易窗口的截图。
- 全局热键随时停止所有自动操作。
- 每个 git 提交信息末尾加一行 `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`。

## Review Focus

以下是设计文档隐含、但没有任何任务原本会测的情况，每条都已在括号里的任务中加了测试：

1. 新交易窗口一打开就停在"召唤兽"视图（上一笔留下的状态）：必须先判断当前视图再读，不能假设是物品视图（Task 9）。
2. 数量框读不出来或被鼠标遮住：拒绝，绝不当成 1（Task 5、Task 8）。
3. 价格表被 Excel 保存后带 BOM、空行、"1,000"、小数、重复行：报出错的行号，绝不把价格静默当成 0（Task 7）。
4. 价格表里有行但没录入对应模板：`check-table` 报错，"全自动"档拒绝启动（Task 12）。
5. 总价位数超过银两输入框能输入的位数：拒绝，不输入被截断的金额（Task 8）。

---

### Task 1: 脚手架、共享模型、截图夹具

**Files:**
- Create: `pyproject.toml`、`.gitignore`（忽略 `__pycache__/`、`logs/`、`probe_out/`）、`mhxy_trade/__init__.py`、`mhxy_trade/model.py`、`mhxy_trade/imaging.py`、`tests/conftest.py`、`tests/test_imaging.py`
- 先在 `d:\spz` 执行 `git init`（目录目前不是仓库，后面所有提交步骤依赖它）。

**Interfaces:**
- Produces（`model.py`）：
  - `Image = np.ndarray`（H×W×3、uint8、RGB）
  - `@dataclass(frozen=True) class Rect: x:int; y:int; w:int; h:int`，方法 `crop(img)->Image`、`center()->tuple[int,int]`
  - `Side = Literal["own","other"]`；`View = Literal["items","summons"]`；`SlotState = Literal["empty","known","unknown"]`
  - `@dataclass(frozen=True) class ItemSlot: index:int; state:SlotState; name:str|None=None; variant:str|None=None; qty:int|None=None; note:str=""`
  - `@dataclass(frozen=True) class SummonSlot: index:int; state:SlotState; name:str|None=None; note:str=""`
  - `@dataclass(frozen=True) class TradeReading: items:tuple[ItemSlot,...]; summons:tuple[SummonSlot,...]; other_silver:int|None; unknown_crops:dict[str,Image]=field(default_factory=dict, compare=False, repr=False)`（键如 `"item0"`、`"summon1"`，存放读不出的格子/行的原图，供日志保存）
  - `@dataclass(frozen=True) class Decision: accept:bool; total:int|None; reasons:tuple[str,...]`
  - `class Game(Protocol)`：`capture()->Image`（客户区 1024×768）、`move_to(x,y)`、`click(x,y)`、`type_digits(text:str)`、`window_ok()->bool`，坐标均为客户区坐标。
  - `class Clock(Protocol)`：`now()->float`、`sleep(s:float)->None`
- Produces（`imaging.py`）：`load_png(path)->Image`、`save_png(img, path)->None`、`paste(img, rect, patch)->None`（原地）、`locate_exact(img, patch, around:tuple[int,int], radius:int)->tuple[int,int]|None`（在 around±radius 内找 patch 的左上角，逐像素完全相等才算找到）
- Produces（`tests/conftest.py`）：`FIXTURES`（= `docs/reference/screenshots`）、`FIXTURE_CLIENT_ORIGIN = (6, 63)`（**临时估算**：截图 1036×831，减去 1024×768 后左右各 6、上方 63；Task 2 校正）、pytest fixture `fixture_frame(n:int)->Image`（返回第 n 张截图裁出的客户区 1024×768）和 `fixture_raw(n:int)->Image`（整张 1036×831）。

- [ ] **Step 1: 写失败的测试** `tests/test_imaging.py`

```python
def test_fixture_frame_is_client_size(fixture_frame):
    assert fixture_frame(1).shape == (768, 1024, 3)

def test_fixture_raw_is_full_screenshot(fixture_raw):
    assert fixture_raw(1).shape == (831, 1036, 3)

def test_rect_crop_and_paste():
    img = np.zeros((10, 10, 3), np.uint8); r = Rect(2, 3, 4, 5)
    assert r.crop(img).shape == (5, 4, 3) and r.center() == (4, 5)
    paste(img, r, np.full((5, 4, 3), 7, np.uint8))
    assert img[3, 2].tolist() == [7, 7, 7] and img[2, 2].tolist() == [0, 0, 0]
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_imaging.py -v`，预期因 `mhxy_trade` 不存在而 FAIL。
- [ ] **Step 3: 实现** 上面 Interfaces 中的全部内容。`conftest.py` 按文件名前缀 `f"{n:02d}-"` 找截图。`pyproject.toml` 声明依赖 numpy、pillow、pywin32 和 `testpaths = ["tests"]`。
- [ ] **Step 4: 运行确认通过** — `python -m pytest tests/test_imaging.py -v`，预期 3 passed。
- [ ] **Step 5: 提交** — `git add -A && git commit`（含 `docs/`）。

---

### Task 2: 真实窗口截图与键鼠探测（闸门）

这是整个方案最大的未验证假设：真实截图是否与参考截图逐像素一致。**如果本任务验收失败，立即停止，向用户报告，不要继续 Task 13。** Task 3–12 只用截图夹具，可以在等待用户配合实测时先做。

**Files:**
- Create: `mhxy_trade/winapi.py`、`tools/probe.py`、`tests/test_locate.py`、`docs/superpowers/probe-report.md`（运行探测后写入）
- Modify: `mhxy_trade/imaging.py`（`locate_exact` 已在 Task 1 定义，这里补测试）
- 先执行 `python -m pip install pywin32`。

**Interfaces:**
- Consumes: `Image`、`Rect`、`Game`（Task 1）
- Produces（`winapi.py`）：
  - `@dataclass(frozen=True) class GameWindow: hwnd:int; title:str; cls:str; pid:int; client:Rect`（`client` 为屏幕坐标）
  - `find_game_windows()->list[GameWindow]`：可见顶层窗口中进程名为 `mhtab.exe` 或 `mhmain.exe` 的；进程 DPI 感知必须在调用前设置
  - `capture_client(win, method:Literal["grab","printwindow"])->Image`
  - `class LiveGame`：实现 `Game`，`__init__(win:GameWindow, method:str)`；`window_ok()` 检查窗口存在、可见、未最小化、是前台窗口；`click/move_to/type_digits` 用 SendInput 发真实鼠标/键盘事件，客户区坐标加上客户区屏幕原点；`type_digits` 只接受 `0-9`，其他字符抛 `ValueError`

- [ ] **Step 1: 写失败的测试** `tests/test_locate.py`

```python
def test_locate_exact_finds_shifted_patch():
    rng = np.random.default_rng(0); img = rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)
    patch = img[50:90, 60:120].copy()
    assert locate_exact(img, patch, around=(58, 48), radius=5) == (60, 50)

def test_locate_exact_returns_none_when_absent_or_out_of_radius():
    rng = np.random.default_rng(1); img = rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)
    patch = img[50:90, 60:120].copy()
    assert locate_exact(img, patch, around=(10, 10), radius=3) is None
    patch[0, 0] ^= 1
    assert locate_exact(img, patch, around=(60, 50), radius=2) is None

def test_type_digits_rejects_non_digits():
    with pytest.raises(ValueError):
        LiveGame.validate_digits("12a")
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_locate.py -v`
- [ ] **Step 3: 实现** `winapi.py`（`LiveGame.validate_digits` 为静态方法）以及 `locate_exact` 的边界处理。
- [ ] **Step 4: 运行确认通过** — 预期 3 passed。
- [ ] **Step 5: 写 `tools/probe.py`**：列出候选窗口；对每种截图方式保存整张客户区图到 `probe_out/`；用参考截图 01 里这些静态区域做逐像素比较（区域用 Task 1 的临时原点换算：交易窗口标题条、"物品/召唤兽/交易/取消"四个按钮），并用 `locate_exact` 在临时原点附近 ±12 像素搜索真实偏移；然后用 `LiveGame` 点"召唤兽"按钮，验证左侧面板变成 3 行文字，再点"物品"恢复。所有结果追加到 `docs/superpowers/probe-report.md`。
- [ ] **Step 6: 实测（需要用户配合）**：请用户让机器人账号所在标签页在最前，用另一个账号向它发起交易，窗口保持打开。运行 `python tools/probe.py`。
  验收（写进 probe-report.md）：(a) 只有一个候选窗口，或用户指定哪个；(b) 记下真实客户区尺寸，若不是 1024×768 则报告用户；(c) 至少一种截图方式的静态区域差异为 0 字节；(d) 点"召唤兽"后面板切换、点"物品"后恢复；(e) 记下 DPI 缩放比例（必须是 100%）。
  根据 (c) 求得的偏移，修正 `tests/conftest.py` 的 `FIXTURE_CLIENT_ORIGIN`。(c) 不为 0 → 停止，报告。
- [ ] **Step 7: 提交**。

---

### Task 3: 布局、静态资源、窗口/视图/勾选框检测

**Files:**
- Create: `mhxy_trade/layout.py`、`mhxy_trade/assets.py`、`mhxy_trade/ui_state.py`、`tools/make_assets.py`、`mhxy_trade/assets/*.png`（由脚本从截图夹具生成并提交）、`tests/helpers.py`、`tests/test_ui_state.py`

**Interfaces:**
- Consumes: `Rect`、`Image`、`Side`、`View`（Task 1）
- Produces（`layout.py`，全部返回客户区坐标）：`slot_rect(side,i)`、`qty_rect(side,i)`、`silver_rect(side)`、`checkbox_rect(side,view)`、`summon_row_rect(side,i)`、`tab_rect(view)`、`trade_button_rect()`、`cancel_button_rect()`、`park_point()->tuple[int,int]`（交易窗口标题条上的一点，鼠标停在这里不会触发任何悬停）、`tooltip_search_rect(slot_index:int)->Rect`（该格上方可能出现提示框的范围，供 Task 6 使用）
- Produces（`assets.py`）：`load_assets()->Assets`，字段：`title_band`、`empty_slot`、`empty_summon_row`、`items_layout`（物品视图己方区域参考图）、`summons_layout`（召唤兽视图己方区域参考图）、`checkbox_checked`、`checkbox_unchecked`，均为 `Image`
- Produces（`ui_state.py`）：`trade_window_present(frame)->bool`、`detect_view(frame)->View`、`checkbox_state(frame,side,view)->Literal["checked","unchecked","unknown"]`
- Produces（`tests/helpers.py`，后面所有测试共用）：`crop_slot(frame,i,side="other")`、`crop_row(frame,i,side="other")`、`crop_qty(frame,side,i)`、`crop_silver(frame,side)`、`blank(frame)`（把交易窗口区域涂成纯黑的副本）、`to_client(rect_in_screenshot_coords)->Rect`、`close_to(a:Rect,b:Rect,tol:int)->bool`、`center(rect)->tuple[int,int]`

**起点坐标**（截图坐标，来自人工读图，误差约 ±3 像素；实现时在夹具上逐像素量准，减去客户区原点得到客户区坐标）：

| 区域 | 物品视图 | 召唤兽视图 |
|---|---|---|
| 己方/对方银两框 | x 220–322，y 107–127 / 303–323 | 同左 |
| 己方/对方 3 个格子 | x 123–176、180–232、236–288；y 134–186 / 331–383 | —— |
| 己方/对方数量框 | 同格子的 x；y 194–214 / 390–411 | —— |
| 己方/对方确认勾选框 | x 299–322；y 135–158 / 331–354 | x 328–352；y 107–131 / 303–327 |
| 召唤兽 3 行名称 | —— | x 130–321；己方行中心 y≈146、176、205；对方行中心 y≈342、372、401 |
| 视图按钮 物品 / 召唤兽 | x 384–452 / 478–546，y 107–127 | 同左 |
| 交易 / 取消按钮 | x 384–452 / 478–546，y 391–411 | 同左 |

- [ ] **Step 1: 写失败的测试** `tests/test_ui_state.py`（用截图夹具；`blank(frame)` 指把交易窗口区域涂成纯黑的副本）

```python
@pytest.mark.parametrize("n", range(1, 10))
def test_window_present_on_all_fixtures(fixture_frame, n):
    assert trade_window_present(fixture_frame(n))

def test_window_absent_when_blanked(fixture_frame):
    assert not trade_window_present(blank(fixture_frame(1)))

@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 7, 8, 9])
def test_item_view(fixture_frame, n):
    assert detect_view(fixture_frame(n)) == "items"

def test_summon_view(fixture_frame):
    assert detect_view(fixture_frame(6)) == "summons"

@pytest.mark.parametrize("n,own,other,view", [
    (1, "unchecked", "unchecked", "items"), (2, "unchecked", "checked", "items"),
    (3, "unchecked", "checked", "items"),   (4, "checked", "checked", "items"),
    (5, "unchecked", "checked", "items"),   (6, "unchecked", "checked", "summons")])
def test_checkbox_states(fixture_frame, n, own, other, view):
    f = fixture_frame(n)
    assert checkbox_state(f, "own", view) == own and checkbox_state(f, "other", view) == other

def test_checkbox_unknown_when_covered(fixture_frame):
    assert checkbox_state(fixture_frame(7), "own", "items") == "unknown"   # 07 的提示框盖住了己方确认框
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_ui_state.py -v`
- [ ] **Step 3: 实现** `layout.py`（常量放一处，函数只做换算）、`tools/make_assets.py`（从夹具 01、02、06 按 `layout.py` 的区域裁出参考图并写入 `mhxy_trade/assets/`）、`assets.py`、`ui_state.py`。判断一律是"与参考图逐像素相等"，都不相等返回 `unknown`/`False`，不做近似。`detect_view` 把己方区域分别与 `items_layout`、`summons_layout` 比较，两者都不等时抛 `ValueError("unknown view")`。
- [ ] **Step 4: 运行确认通过** — 预期全部 passed。
- [ ] **Step 5: 提交**。

---

### Task 4: 模板库、图标与召唤兽行识别

**Files:**
- Create: `mhxy_trade/templates.py`、`mhxy_trade/recognize.py`、`tests/test_templates.py`、`tests/test_recognize.py`

**Interfaces:**
- Consumes: `Image`、`ItemSlot`、`SummonSlot`（Task 1）；`slot_rect`、`summon_row_rect`（Task 3）；`Assets`（Task 3）
- Produces（`templates.py`）：
  - `class DuplicateIcon(Exception)`，属性 `existing:str`
  - `class TemplateStore`：`__init__(root:Path)`；`add_icon(name,img)`（相同像素已登记在另一个名字下 → 抛 `DuplicateIcon`；同名则覆盖）、`match_icon(img)->list[str]`（所有逐像素相等的名字）、`has_icon(name)->bool`、`add_summon(name,row_img)`、`match_summon(row_img)->list[str]`、`has_summon(name)->bool`；以及 Task 5、6 要用的 `add_glyph/glyphs/add_variant/match_variant/variants`（在对应任务里实现）
  - 数据落盘在 `root` 下（PNG + 一个 JSON 索引），`TemplateStore(root)` 重新打开后内容仍在
- Produces（`recognize.py`）：`read_item_icons(frame, store)->tuple[ItemSlot,...]`（对方 3 格；空格 `state="empty"`；唯一命中 `known` 并填 `name`；零个或多个命中 `unknown` 并在 `note` 说明原因；`qty`、`variant` 此时都是 None）、`read_summon_rows(frame, store)->tuple[SummonSlot,...]`（对方 3 行，规则同上）

- [ ] **Step 1: 写失败的测试**

```python
def test_enrolled_icon_matches_other_frames(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("精魄灵石", crop_slot(fixture_frame(2), 0))         # 夹具 02 对方第 1 格
    assert store.match_icon(crop_slot(fixture_frame(3), 0)) == ["精魄灵石"]
    assert store.match_icon(crop_slot(fixture_frame(4), 0)) == ["精魄灵石"]

def test_duplicate_icon_under_other_name_rejected(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path); store.add_icon("甲", crop_slot(fixture_frame(2), 0))
    with pytest.raises(DuplicateIcon) as e: store.add_icon("乙", crop_slot(fixture_frame(3), 0))
    assert e.value.existing == "甲"

def test_store_persists(tmp_path, fixture_frame):
    TemplateStore(tmp_path).add_icon("甲", crop_slot(fixture_frame(2), 0))
    assert TemplateStore(tmp_path).has_icon("甲")

def test_read_icons_empty_known_unknown(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    store.add_icon("魔兽要诀", crop_slot(fixture_frame(8), 0))        # 08 的第 1 格没有被悬停
    slots = read_item_icons(fixture_frame(9), store)                   # 09：第 1 格同一图标，第 2 格有别的图标，第 3 格被悬停
    assert [s.state for s in slots] == ["known", "unknown", "unknown"]
    assert slots[0].name == "魔兽要诀"
    assert read_item_icons(fixture_frame(1), store)[0].state == "empty"

def test_hovered_slot_is_unknown_not_wrong_match(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path); store.add_icon("魔兽要诀", crop_slot(fixture_frame(8), 0))
    assert read_item_icons(fixture_frame(7), store)[0].state == "unknown"   # 07 第 1 格被悬停（高亮框+鼠标指针）

def test_summon_rows(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    for i, name in enumerate(["大海龟", "树怪", "赌徒"]): store.add_summon(name, crop_row(fixture_frame(6), i))
    assert [s.name for s in read_summon_rows(fixture_frame(6), store)] == ["大海龟", "树怪", "赌徒"]
    store2 = TemplateStore(tmp_path / "other")
    assert [s.state for s in read_summon_rows(fixture_frame(6), store2)] == ["unknown"] * 3
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_templates.py tests/test_recognize.py -v`
- [ ] **Step 3: 实现** `TemplateStore`（用字节哈希做 O(1) 查找）和 `read_item_icons`/`read_summon_rows`。空格/空行判断用 `Assets.empty_slot`/`empty_summon_row` 逐像素相等。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交**。

---

### Task 5: 数字字模（数量框与银两框）

**Files:**
- Create: `mhxy_trade/digits.py`、`tests/test_digits.py`
- Modify: `mhxy_trade/templates.py`（加 `add_glyph`、`glyphs`）

**Interfaces:**
- Consumes: `TemplateStore`、`Image`（Task 4）；`qty_rect`、`silver_rect`（Task 3）
- Produces（`digits.py`）：
  - `Font = Literal["qty","silver"]`
  - `@dataclass(frozen=True) class NumberRead: kind: Literal["blank","number","unreadable"]; value:int|None`
  - `segment_glyphs(box:Image)->list[Image]`：按"整列都是底色"切分，每个字符裁到自己的外接框
  - `read_number(box, font, store)->NumberRead`：框内全是底色 → `blank`；每个字符都能在该字体的字模里精确找到 → `number`；否则 `unreadable`
  - `enroll_sample(store, font, text:str, box)->None`：`len(segment_glyphs(box)) != len(text)` 时抛 `ValueError`，否则把第 i 个字符图存为 `text[i]` 的字模
- Produces（`templates.py`）：`add_glyph(font, ch, img)`、`glyphs(font)->dict[str,Image]`

数量框和银两框的字体可能不同，所以字模按 `font` 分开存。夹具里只出现过数量"1"和银两"0""100"，所以只测这些；0–9 全部采集放在 Task 13 的实测里。

- [ ] **Step 1: 写失败的测试**

```python
def test_qty_blank_vs_number(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path); f = fixture_frame(2)
    enroll_sample(store, "qty", "1", crop_qty(f, "other", 0))
    assert read_number(crop_qty(f, "other", 0), "qty", store) == NumberRead("number", 1)
    assert read_number(crop_qty(f, "other", 1), "qty", store) == NumberRead("blank", None)

def test_qty_unreadable_when_glyph_unknown(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)                                       # 没有任何字模
    assert read_number(crop_qty(fixture_frame(2), "other", 0), "qty", store).kind == "unreadable"

def test_silver_100_roundtrip(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_sample(store, "silver", "100", crop_silver(fixture_frame(3), "own"))
    assert read_number(crop_silver(fixture_frame(4), "own"), "silver", store) == NumberRead("number", 100)
    assert read_number(crop_silver(fixture_frame(1), "own"), "silver", store).kind == "blank"

def test_enroll_sample_length_mismatch(tmp_path, fixture_frame):
    with pytest.raises(ValueError):
        enroll_sample(TemplateStore(tmp_path), "silver", "10", crop_silver(fixture_frame(3), "own"))
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_digits.py -v`
- [ ] **Step 3: 实现**。底色取框内出现最多的颜色；字模图是裁到外接框的像素块，比较时逐像素相等。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交**。

---

### Task 6: 悬停提示的定位与文字匹配

提示框位置不固定（始终在被悬停物品上方）、半透明，所以先定位，再只比对文字像素。

**Files:**
- Create: `mhxy_trade/tooltip.py`、`tests/test_tooltip.py`
- Modify: `mhxy_trade/templates.py`（加 `add_variant`、`match_variant`、`variants`）

**Interfaces:**
- Consumes: `Rect`、`Image`、`TemplateStore`（Task 4）；`tooltip_search_rect`（Task 3）
- Produces（`tooltip.py`）：
  - `find_tooltip(frame, slot_index:int)->Rect|None`：在 `tooltip_search_rect(slot_index)` 内找提示框（按它的边框或黄色标题行定位）；没有则 None
  - `tooltip_visible(frame)->bool`：任一格上方能找到提示框
  - `text_mask(frame, rect)->np.ndarray`（bool，形状与 rect 相同）：按文字颜色提取，只取图标右侧的文字列（起点约在提示框左边缘右侧 120 像素，由 07–09 三张截图量得 119、121、122），忽略半透明背景
  - `variant_signature(mask, lines:tuple[int,...]=(0,-1))->bytes`：按水平投影切行，取指定行（默认第一行标题和最后一行），各自裁到外接框后序列化；与提示框在屏幕上的位置无关
  - `@dataclass(frozen=True) class TooltipRead: state: Literal["matched","unknown","absent"]; variant:str|None`
  - `read_tooltip(frame, slot_index, item:str, store, lines=(0,-1))->TooltipRead`
- Produces（`templates.py`）：`add_variant(item:str, variant:str, signature:bytes)`、`match_variant(item:str, signature:bytes)->str|None`、`variants(item:str)->list[str]`

- [ ] **Step 1: 写失败的测试**（期望矩形用截图坐标换算，容差 6 像素）

```python
@pytest.mark.parametrize("n,slot,expected", [(7, 0, (7, 128, 313, 169)), (8, 1, (53, 126, 314, 170)), (9, 2, (128, 150, 315, 168))])
def test_find_tooltip_near_known_position(fixture_frame, n, slot, expected):
    r = find_tooltip(fixture_frame(n), slot)
    assert r is not None and close_to(r, to_client(expected), tol=6)

def test_no_tooltip_when_not_hovering(fixture_frame):
    assert find_tooltip(fixture_frame(2), 0) is None and not tooltip_visible(fixture_frame(2))

def test_variant_roundtrip_and_other_items_dont_match(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    f7 = fixture_frame(7); sig = variant_signature(text_mask(f7, find_tooltip(f7, 0)))
    store.add_variant("魔兽要诀", "神佑复生", sig)
    assert read_tooltip(f7, 0, "魔兽要诀", store) == TooltipRead("matched", "神佑复生")
    assert read_tooltip(fixture_frame(8), 1, "魔兽要诀", store).state == "unknown"   # 九眼天珠的提示
    assert read_tooltip(fixture_frame(2), 0, "魔兽要诀", store).state == "absent"

def test_signature_ignores_translucent_background(fixture_frame):
    f = fixture_frame(7).copy(); r = find_tooltip(f, 0); mask = text_mask(f, r)
    sig = variant_signature(mask)
    rng = np.random.default_rng(0); region = f[r.y:r.y + r.h, r.x:r.x + r.w]
    region[~mask] = rng.integers(0, 90, region[~mask].shape, dtype=np.uint8)     # 非文字像素换成暗色噪声（各通道 < 90，不含文字颜色）
    assert variant_signature(text_mask(f, r)) == sig

def test_signature_independent_of_position(fixture_frame):
    f = fixture_frame(7); r = find_tooltip(f, 0); mask = text_mask(f, r)
    shifted = np.zeros((r.h, r.w + 40), bool); shifted[:, 40:] = mask            # 文字整体右移 40 像素
    assert variant_signature(shifted) == variant_signature(mask)
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_tooltip.py -v`
- [ ] **Step 3: 实现**。文字颜色阈值要在夹具 07–09 上看实际像素定：标题黄色、说明白色、数值行黄绿色。若图标里的黄色像素混进掩码，必须靠"只取文字列"排除。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交**。

---

### Task 7: 价格表

**Files:**
- Create: `mhxy_trade/pricebook.py`、`tests/test_pricebook.py`

**Interfaces:**
- Produces：
  - `@dataclass(frozen=True) class PriceRow: category:Literal["物品","召唤兽"]; name:str; mode:Literal["图标","悬停","名称"]; variant:str; price:int`
  - `class PriceBookError(Exception)`，属性 `row:int`（CSV 里的行号，表头为第 1 行）、`message:str`
  - `class PriceBook`：`@classmethod load(path:Path)->PriceBook`；`rows()->list[PriceRow]`；`item_mode(name:str)->str|None`（"图标"/"悬停"/None）；`item_price(name:str, variant:str="")->int|None`；`summon_price(name:str)->int|None`；`variants(name:str)->list[str]`
- 校验：列头必须正好是 `类别,名称,识别方式,变体,单价`；单价必须是正整数（拒绝 "1,000"、"1000.5"、空、0、负数）；类别/识别方式取值合法；召唤兽的识别方式必须是"名称"且变体为空；图标物品变体必须为空；悬停物品变体不能为空；同一 (类别,名称,变体) 不能重复；同一物品名不能同时是"图标"和"悬停"。

- [ ] **Step 1: 写失败的测试**

```python
GOOD = "类别,名称,识别方式,变体,单价\n物品,材料甲,图标,,1000\n物品,魔兽要诀,悬停,技能甲,2000\n物品,魔兽要诀,悬停,技能乙,3000\n召唤兽,召唤兽甲,名称,,4000\n"

def test_lookups(tmp_path):
    b = PriceBook.load(write(tmp_path, GOOD))
    assert b.item_mode("材料甲") == "图标" and b.item_mode("魔兽要诀") == "悬停" and b.item_mode("没有") is None
    assert b.item_price("材料甲") == 1000 and b.item_price("魔兽要诀", "技能乙") == 3000
    assert b.item_price("魔兽要诀", "技能丙") is None and b.item_price("魔兽要诀") is None
    assert b.summon_price("召唤兽甲") == 4000 and b.variants("魔兽要诀") == ["技能甲", "技能乙"]

def test_excel_bom_blank_lines_and_spaces(tmp_path):
    p = tmp_path / "p.csv"; p.write_bytes(b"\xef\xbb\xbf" + (GOOD.replace("\n", "\r\n") + "\r\n\r\n").encode("utf-8"))
    assert len(PriceBook.load(p).rows()) == 4
    assert PriceBook.load(write(tmp_path, GOOD.replace("材料甲", " 材料甲 "))).item_price("材料甲") == 1000

@pytest.mark.parametrize("bad_price", ["1,000", "1000.5", "", "0", "-5", "一千"])
def test_bad_price_names_the_row(tmp_path, bad_price):
    with pytest.raises(PriceBookError) as e: PriceBook.load(write(tmp_path, GOOD.replace("1000", bad_price, 1)))
    assert e.value.row == 2

def test_duplicate_row_rejected(tmp_path):
    with pytest.raises(PriceBookError) as e: PriceBook.load(write(tmp_path, GOOD + "物品,材料甲,图标,,999\n"))
    assert e.value.row == 6

@pytest.mark.parametrize("line", ["物品,甲,悬停,,100", "物品,甲,图标,变体,100", "召唤兽,乙,图标,,100", "怪物,丙,图标,,100", "物品,魔兽要诀,图标,,100"])
def test_inconsistent_rows_rejected(tmp_path, line):
    with pytest.raises(PriceBookError): PriceBook.load(write(tmp_path, GOOD + line + "\n"))

def test_wrong_header_rejected(tmp_path):
    with pytest.raises(PriceBookError) as e: PriceBook.load(write(tmp_path, GOOD.replace("单价", "价格")))
    assert e.value.row == 1
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_pricebook.py -v`
- [ ] **Step 3: 实现**，用 `csv` 模块、`utf-8-sig` 编码；忽略全空行；各字段 `strip()`。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交**。

---

### Task 8: 配置与决策规则

**Files:**
- Create: `mhxy_trade/config.py`、`mhxy_trade/decision.py`、`tests/test_config.py`、`tests/test_decision.py`

**Interfaces:**
- Consumes: `TradeReading`、`ItemSlot`、`SummonSlot`、`Decision`（Task 1）；`PriceBook`（Task 7）
- Produces（`config.py`）：
  - `class ConfigError(Exception)`
  - `@dataclass(frozen=True) class Config`：`mode:Literal["observe","fill","auto"]`；`max_total:int|None`；`max_silver_digits:int|None`；`wait_confirm_s:float=60`；`step_timeout_s:float=5`；`settle_s:float=0.3`（每次操作后等界面更新）；`finalize_timeout_s:float=30`；`stop_hotkey:str="ctrl+alt+f12"`；`data_dir:Path=Path("data")`；`log_dir:Path=Path("logs")`；`tooltip_lines:dict[str,tuple[int,...]]`（默认空，表示用 `(0,-1)`）
  - `Config.load(path:Path)->Config`（TOML，用 `tomllib`）：`mode=="auto"` 且 `max_total` 或 `max_silver_digits` 缺失 → 抛 `ConfigError`，错误信息含缺失的键名；未知的键 → `ConfigError`
- Produces（`decision.py`）：
  - `class Reason(str, Enum)`：`UNKNOWN_ITEM`、`UNKNOWN_SUMMON`、`NOT_IN_TABLE`、`VARIANT_NOT_LISTED`、`QTY_UNREADABLE`、`OTHER_SILVER_UNREADABLE`、`OTHER_PAYS`、`EMPTY_TRADE`、`ZERO_TOTAL`、`OVER_CAP`、`DIGITS_OVERFLOW`
  - `decide(reading:TradeReading, book:PriceBook, cfg:Config)->Decision`：收集所有触发的原因（不是遇到第一个就返回），`accept` 当且仅当原因为空；总价 = Σ 物品单价×数量 + Σ 召唤兽单价；同一物品占多格分别计价后相加。`max_total`/`max_silver_digits` 为 None 时跳过对应检查。

- [ ] **Step 1: 写失败的测试**

```python
BOOK = PriceBook.load(write_csv(GOOD))      # 与 Task 7 相同的示意价格表
def item(i, name, qty, variant=None, state="known"): return ItemSlot(i, state, name, variant, qty)
EMPTY3 = tuple(ItemSlot(i, "empty") for i in range(3)); SEMPTY3 = tuple(SummonSlot(i, "empty") for i in range(3))
CFG = Config(mode="observe", max_total=None, max_silver_digits=None)

def test_total_items_and_summons():
    r = TradeReading((item(0, "材料甲", 3), item(1, "魔兽要诀", 1, "技能甲"), EMPTY3[2]),
                     (SummonSlot(0, "known", "召唤兽甲"), SummonSlot(1, "known", "召唤兽甲"), SummonSlot(2, "empty")), 0)
    assert decide(r, BOOK, CFG) == Decision(True, 3 * 1000 + 2000 + 2 * 4000, ())

def test_same_item_in_two_slots_is_summed():
    r = TradeReading((item(0, "材料甲", 2), item(1, "材料甲", 5), EMPTY3[2]), SEMPTY3, 0)
    assert decide(r, BOOK, CFG).total == 7000

@pytest.mark.parametrize("slot,reason", [
    (ItemSlot(0, "unknown", note="x"), Reason.UNKNOWN_ITEM),
    (item(0, "没录价", 1), Reason.NOT_IN_TABLE),
    (item(0, "魔兽要诀", 1, None), Reason.VARIANT_NOT_LISTED),
    (item(0, "魔兽要诀", 1, "技能丙"), Reason.VARIANT_NOT_LISTED),
    (item(0, "材料甲", None), Reason.QTY_UNREADABLE),
    (item(0, "材料甲", 0), Reason.QTY_UNREADABLE)])
def test_item_rejections(slot, reason):
    d = decide(TradeReading((slot, EMPTY3[1], EMPTY3[2]), SEMPTY3, 0), BOOK, CFG)
    assert not d.accept and reason in d.reasons and d.total is None

def test_unknown_summon_rejected():
    r = TradeReading(EMPTY3, (SummonSlot(0, "unknown"), SummonSlot(1, "empty"), SummonSlot(2, "empty")), 0)
    assert Reason.UNKNOWN_SUMMON in decide(r, BOOK, CFG).reasons

def test_other_silver_must_be_zero_and_readable():
    ok = (item(0, "材料甲", 1), EMPTY3[1], EMPTY3[2])
    assert Reason.OTHER_PAYS in decide(TradeReading(ok, SEMPTY3, 50), BOOK, CFG).reasons
    assert Reason.OTHER_SILVER_UNREADABLE in decide(TradeReading(ok, SEMPTY3, None), BOOK, CFG).reasons

def test_empty_trade_rejected():
    assert Reason.EMPTY_TRADE in decide(TradeReading(EMPTY3, SEMPTY3, 0), BOOK, CFG).reasons

def test_cap_and_digit_limits():
    r = TradeReading((item(0, "材料甲", 10), EMPTY3[1], EMPTY3[2]), SEMPTY3, 0)      # 总价 10000
    assert decide(r, BOOK, replace(CFG, max_total=10000)).accept
    assert Reason.OVER_CAP in decide(r, BOOK, replace(CFG, max_total=9999)).reasons
    assert decide(r, BOOK, replace(CFG, max_silver_digits=5)).accept
    assert Reason.DIGITS_OVERFLOW in decide(r, BOOK, replace(CFG, max_silver_digits=4)).reasons
```

`tests/test_config.py`：`auto` 缺 `max_total` → `ConfigError` 且信息含 `max_total`；`auto` 缺 `max_silver_digits` 同理；`observe` 两个都可缺；写了未知键 → `ConfigError`；缺省值与 Interfaces 一致。

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_config.py tests/test_decision.py -v`
- [ ] **Step 3: 实现** `Config.load` 和 `decide`。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交**。

---

### Task 9: 读取器（TradeReader）

**Files:**
- Create: `mhxy_trade/reader.py`、`tests/fakes.py`、`tests/test_reader.py`

**Interfaces:**
- Consumes: `Game`、`TradeReading`、`ItemSlot`、`SummonSlot`（Task 1）；`layout`、`ui_state`（Task 3）；`TemplateStore`、`read_item_icons`、`read_summon_rows`（Task 4）；`read_number`（Task 5）；`read_tooltip`、`tooltip_visible`（Task 6）；`PriceBook`（Task 7）；`Config`（Task 8）
- Produces：
  - `class ReadError(Exception)`
  - `class TradeReader`：`__init__(game:Game, store:TemplateStore, book:PriceBook, cfg:Config, clock:Clock)`；`read()->TradeReading`
  - `read()` 的步骤（顺序固定）：① 截图，`detect_view`，若在召唤兽视图先点"物品"按钮；② `move_to(park_point)`；③ 截图，`read_item_icons`，对每个 `known` 的格子用 `read_number` 读数量（读不出 → 该格改成 `unknown`、`qty=None`），读 `other_silver`；④ 对每个 `book.item_mode(name)=="悬停"` 的格子：`move_to(格子中心)`，每 `cfg.settle_s` 截图一次，最多等 `cfg.step_timeout_s`，用 `read_tooltip(frame, i, name, store, cfg.tooltip_lines.get(name,(0,-1)))` 读提示；然后 `move_to(park_point)` 并确认 `tooltip_visible` 为假（仍可见 → 抛 `ReadError`）；`matched` 时写入 `variant`，其他情况该格改成 `unknown`；⑤ 点"召唤兽"按钮、截图、`read_summon_rows`；⑥ 点回"物品"按钮并确认 `detect_view=="items"`。所有 `unknown` 的格子/行，把原图裁下来放进 `TradeReading.unknown_crops`。任一步的 `Game.window_ok()` 为假 → 抛 `ReadError`。
- Produces（`tests/fakes.py`）：
  - `class ScriptedGame`：实现 `Game`；`actions: list[tuple]` 记录所有 `("move",x,y)`、`("click",x,y)`、`("type",text)`；`capture()` 按当前视图/悬停状态返回预设帧；`set_view_frames(items=..., summons=..., hover={slot:frame})`；`start_in(view)`；`ignore_move_away` 开关（模拟提示框不消失）；`window_lost_after(n)`（第 n 次 `Game` 调用之后 `window_ok()` 开始返回 False）
  - `three_item_base(fixture_frame)->Image`（同时以 pytest fixture `base3` 提供）：以夹具 01 为底，把夹具 07–09 里没被悬停的对方格子、数量框、"对方已确认"勾选框贴上去，得到三格都有物品、无悬停的干净帧；悬停帧直接用夹具 07/08/09
  - `FakeClock`：`now()` 返回累计时间，`sleep(s)` 只累加、不真等
  - `CFG`：`Config(mode="observe", max_total=None, max_silver_digits=None, settle_s=0.05, step_timeout_s=1)`
  - 一个 pytest fixture `enrolled`：返回已录入好的 `(store, book)`——图标（魔兽要诀、九眼天珠、精魄灵石，取自夹具 07/08 未被悬停的格子）、变体（魔兽要诀/神佑复生，取自夹具 07 提示框）、数量字模"1"（夹具 02）、银两字模"0"（夹具 02 的对方银两框）、召唤兽名（大海龟、树怪、赌徒，取自夹具 06）；价格表里只有魔兽要诀/神佑复生 2000，另有 `材料甲`

- [ ] **Step 1: 写失败的测试**

```python
def test_three_items_only_hovers_the_hover_item(enrolled, base3, fixture_frame):
    game = ScriptedGame(); game.set_view_frames(items=base3, summons=fixture_frame(6),
                                                hover={0: fixture_frame(7)})
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert [s.name for s in r.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert r.items[0].variant == "神佑复生" and r.items[1].variant is None
    assert [s.qty for s in r.items] == [1, 1, 1] and r.other_silver == 0
    moves = [a for a in game.actions if a[0] == "move"]
    assert (("move", *center(slot_rect("other", 0))) in game.actions) and not any(
        a for a in moves if a[1:] == center(slot_rect("other", 1)))      # 只悬停了第 1 格
    assert [a for a in game.actions if a[0] == "click"] == [("click", *center(tab_rect("summons"))), ("click", *center(tab_rect("items")))]

def test_summons_only_trade(enrolled, fixture_frame):                    # 夹具 05 + 06：物品视图为空、对方已确认
    game = ScriptedGame(); game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert all(s.state == "empty" for s in r.items) and [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]

def test_starts_in_summons_view(enrolled, fixture_frame):               # Review Focus 1
    game = ScriptedGame(); game.start_in("summons"); game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert game.actions[0] == ("click", *center(tab_rect("items")))

def test_tooltip_that_never_disappears_aborts(enrolled, base3, fixture_frame):
    game = ScriptedGame(); game.ignore_move_away = True
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    with pytest.raises(ReadError): TradeReader(game, *enrolled, CFG, FakeClock()).read()

def test_cursor_over_slot_marks_unknown_not_wrong(enrolled, fixture_frame):
    game = ScriptedGame(); game.set_view_frames(items=fixture_frame(7), summons=fixture_frame(6))   # 07 第 1 格有高亮和指针
    r = TradeReader(game, *enrolled, CFG, FakeClock()).read()
    assert r.items[0].state == "unknown" and "item0" in r.unknown_crops

def test_unreadable_quantity_makes_slot_unknown(tmp_path, enrolled, fixture_frame):                # Review Focus 2
    _, book = enrolled
    store = TemplateStore(tmp_path); store.add_icon("精魄灵石", crop_slot(fixture_frame(2), 0))      # 有图标，没有任何数字字模
    game = ScriptedGame(); game.set_view_frames(items=fixture_frame(2), summons=fixture_frame(6))
    r = TradeReader(game, store, book, CFG, FakeClock()).read()
    assert r.items[0].state == "unknown" and r.items[0].qty is None                                # 绝不是 1

def test_tooltip_that_never_appears_marks_slot_unknown(enrolled, base3, fixture_frame):
    game = ScriptedGame(); game.set_view_frames(items=base3, summons=fixture_frame(6), hover={})    # 悬停后始终没有提示框
    clock = FakeClock(); r = TradeReader(game, *enrolled, CFG, clock).read()
    assert r.items[0].state == "unknown" and clock.now() >= CFG.step_timeout_s

def test_window_lost_aborts(enrolled, fixture_frame):
    game = ScriptedGame(); game.window_lost_after(2); game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    with pytest.raises(ReadError): TradeReader(game, *enrolled, CFG, FakeClock()).read()
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_reader.py -v`
- [ ] **Step 3: 实现** `TradeReader.read` 和 `tests/fakes.py`。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交**。

---

### Task 10: 状态机（TradeRunner）

**Files:**
- Create: `mhxy_trade/runner.py`、`tests/test_runner.py`
- Modify: `tests/fakes.py`（给 `ScriptedGame` 加对话框模拟，见下面"测试用的假游戏行为"）

**Interfaces:**
- Consumes: Task 1 的 `Game`、`Clock`、`TradeReading`、`Decision`；Task 3 的 `layout`、`ui_state`；Task 5 的 `read_number`；Task 8 的 `Config`、`decide`；Task 9 的 `TradeReader`、`ReadError`
- Produces：
  - `@dataclass(frozen=True) class TradeOutcome: kind: Literal["completed","observed","filled","rejected","cancelled","aborted"]; reasons:tuple[str,...]; total:int|None`
  - `class TradeRunner`：`__init__(game, reader:TradeReader, book, store, cfg, logbook, stop:threading.Event, clock)`；`run_once()->TradeOutcome`（从"检测到交易窗口"处理到这一笔结束）；`run_forever()->None`（循环：等窗口出现 → `run_once()` → 回到空闲，直到 `stop` 被置位）
  - `logbook` 只需要有 `record(outcome, reading, frame)` 方法（Task 11 实现，这里用测试替身）
- 行为按设计文档 6.1：等待对方勾选（`wait_confirm_s` 超时 → 点"取消"，`cancelled`）→ `reader.read()` → `decide` → 拒绝则点"取消"，`rejected` → `observe` 档到此返回 `observed` → 点己方银两框、`type_digits(str(total))`，每 `settle_s` 读回一次 `read_number(silver_rect("own"),"silver")`，最多等 `step_timeout_s`，必须读到等于 total，否则点"取消"，`rejected` → 点己方确认框，每 `settle_s` 读一次 `checkbox_state("own", "items")`，最多等 `step_timeout_s`，必须为 `checked`，否则点"取消"，`rejected` → `fill` 档到此返回 `filled` → 点"交易"，等待窗口消失（`finalize_timeout_s`）→ `completed`；超时则重新截图：仍是交易窗口 → 点"取消"，`cancelled`；出现未知画面 → 不点击，置位 `stop`，`aborted`。每一步前检查 `stop` 和 `game.window_ok()`，失败即 `aborted` 且之后不再有任何输入。

**测试用的假游戏行为**（`ScriptedGame` 模拟真实对话框，帧都来自夹具）：
- `type_digits(text)`：把 text 用 store 里的 `silver` 字模渲染进当前帧的己方银两框（字符间隔 2 像素）；`corrupt_typing=True` 时渲染成别的数字，模拟读回不一致。
- 点己方确认框：把 `Assets.checkbox_checked` 贴到己方确认框；`checkbox_sticks=False` 时不贴，模拟勾选失败。
- 点"交易"：按 `after_trade` 换帧：`"gone"`（夹具 04 的交易窗口区域涂黑，表示成交后关闭）、`"popup"`（04 上盖一块纯色矩形，表示出现未知弹窗）、`"same"`（保持不变，表示对方还没点）。点"取消"：换成 `gone` 帧。
- 基础场景工厂 `one_item_trade(**opts)`（pytest factory fixture），返回对象 `s`，带 `.game .runner(mode=...) .logbook .clock .cfg .stop`：物品视图 = 夹具 02（对方第 1 格是精魄灵石、数量 1、对方已确认），召唤兽视图 = 夹具 06 把对方三行贴成空行；价格表默认只有 `物品,精魄灵石,图标,,100`（`price_table=""` 时为空表）；`silver` 字模取自夹具 03 的"100"，`qty` 字模"1"取自夹具 02，所以总价 100 可以被读回。可选项：`after_trade`、`corrupt_typing`、`checkbox_sticks`、`other_confirms=False`（帧改为夹具 01）、`vanish_after_type`（键入后窗口消失）、`window_ok=False`。`s.logbook.records` 是 `(outcome, reading)` 列表。
- `two_trades`：先是 `one_item_trade(after_trade="gone")`，窗口消失后第二笔出现，第二笔一开始停在召唤兽视图；`.run_until_stopped()` 在第二笔结束后置位 stop，返回两笔的 `TradeOutcome` 列表。

- [ ] **Step 1: 写失败的测试**

```python
TAB_CENTERS = {center(tab_rect("items")), center(tab_rect("summons"))}

def test_observe_mode_only_moves_and_clicks_tabs(one_item_trade):
    s = one_item_trade(); out = s.runner(mode="observe").run_once()
    assert out.kind == "observed" and out.total == 100 and not any(a[0] == "type" for a in s.game.actions)
    assert all(a[0] == "move" or (a[0] == "click" and a[1:] in TAB_CENTERS) for a in s.game.actions)

def test_fill_mode_types_total_checks_box_never_trades(one_item_trade):
    s = one_item_trade(); out = s.runner(mode="fill").run_once()
    assert out.kind == "filled" and ("type", "100") in s.game.actions
    assert ("click", *center(checkbox_rect("own", "items"))) in s.game.actions
    assert ("click", *center(trade_button_rect())) not in s.game.actions

def test_auto_mode_completes(one_item_trade):
    s = one_item_trade(after_trade="gone")
    assert s.runner(mode="auto").run_once().kind == "completed"
    assert s.game.actions[-1] == ("click", *center(trade_button_rect()))

def test_unknown_item_is_cancelled_and_logged(one_item_trade):
    s = one_item_trade(price_table=""); out = s.runner(mode="auto").run_once()      # 价格表里没有精魄灵石
    assert out.kind == "rejected" and "NOT_IN_TABLE" in out.reasons
    assert s.game.actions[-1] == ("click", *center(cancel_button_rect())) and s.logbook.records[-1][0] == out

def test_silver_readback_mismatch_cancels_without_confirming(one_item_trade):
    s = one_item_trade(corrupt_typing=True); out = s.runner(mode="auto").run_once()
    assert out.kind == "rejected" and ("click", *center(checkbox_rect("own", "items"))) not in s.game.actions

def test_checkbox_not_sticking_cancels(one_item_trade):
    s = one_item_trade(checkbox_sticks=False); out = s.runner(mode="auto").run_once()
    assert out.kind == "rejected" and s.game.actions[-1] == ("click", *center(cancel_button_rect()))

def test_other_never_confirms_times_out(one_item_trade):
    s = one_item_trade(other_confirms=False); out = s.runner(mode="auto").run_once()
    assert out.kind == "cancelled" and s.clock.now() >= s.cfg.wait_confirm_s

def test_window_disappears_mid_flow_sends_no_more_input(one_item_trade):
    s = one_item_trade(vanish_after_type=True); out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and s.game.actions[-1][0] == "type"                # 之后没有任何点击

def test_unknown_screen_after_trade_click_stops_without_clicking(one_item_trade):
    s = one_item_trade(after_trade="popup"); out = s.runner(mode="auto").run_once()
    assert out.kind == "aborted" and s.stop.is_set() and s.game.actions[-1] == ("click", *center(trade_button_rect()))

def test_still_trade_window_after_timeout_cancels(one_item_trade):
    s = one_item_trade(after_trade="same"); out = s.runner(mode="auto").run_once()
    assert out.kind == "cancelled" and s.game.actions[-1] == ("click", *center(cancel_button_rect()))

def test_stop_event_prevents_all_input(one_item_trade):
    s = one_item_trade(); s.stop.set()
    assert s.runner(mode="auto").run_once().kind == "aborted" and s.game.actions == []

def test_window_not_ok_prevents_all_input(one_item_trade):
    s = one_item_trade(window_ok=False)
    assert s.runner(mode="auto").run_once().kind == "aborted" and s.game.actions == []

def test_run_forever_handles_two_trades_in_a_row(two_trades):
    outcomes = two_trades.run_until_stopped()
    assert len(outcomes) == 2 and outcomes[0].kind == "completed"
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_runner.py -v`
- [ ] **Step 3: 实现** `TradeRunner`；所有等待用注入的 `clock`，测试里不得出现真实 `time.sleep`。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交**。

---

### Task 11: 日志与全局热键

**Files:**
- Create: `mhxy_trade/logbook.py`、`mhxy_trade/hotkey.py`、`tests/test_logbook.py`、`tests/test_hotkey.py`

**Interfaces:**
- Consumes: `TradeOutcome`（Task 10）、`TradeReading`（Task 1）、`save_png`（Task 1）
- Produces：
  - `class Logbook`：`__init__(log_dir:Path, clock:Callable[[],datetime]=datetime.now)`；`record(outcome, reading:TradeReading|None, frame:Image)->Path`，写 `log_dir/YYYYMMDD/HHMMSS-<序号>.json` 和同名 `.png`，返回 json 路径。JSON 字段：`time`、`kind`、`reasons`、`total`、`items`（每格 `state/name/variant/qty/note`）、`summons`、`other_silver`、`screenshot`（png 文件名）、`unknown_crops`（文件名列表）。`reading` 为 None 时 `items`/`summons` 写空列表。同一秒内多笔不覆盖（序号递增）。`reading.unknown_crops` 里的每张图存为同名前缀加 `-<键>.png`（如 `-item0.png`），供用户之后用 `enroll ... --from-png` 命名并填价。
  - `parse_hotkey(text:str)->tuple[int,int]`（修饰键掩码，虚拟键码）；支持 `ctrl`/`alt`/`shift` 加 `f1`–`f12` 或单个字母/数字；无法解析抛 `ValueError`
  - `class StopHotkey`：`__init__(text:str, stop:threading.Event)`；`start()`/`close()`；用 `RegisterHotKey` 在独立线程监听，触发后 `stop.set()`

- [ ] **Step 1: 写失败的测试**

```python
def test_record_writes_json_and_png(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=lambda: datetime(2026, 11, 25, 20, 30, 1))
    p = lb.record(TradeOutcome("rejected", ("UNKNOWN_ITEM",), None), READING, fixture_frame(2))
    data = json.loads(p.read_text(encoding="utf-8"))
    assert p.parent.name == "20261125" and data["kind"] == "rejected" and data["reasons"] == ["UNKNOWN_ITEM"]
    assert (p.parent / data["screenshot"]).exists()

def test_same_second_does_not_overwrite(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=lambda: datetime(2026, 11, 25, 20, 30, 1))
    assert lb.record(OUT, None, fixture_frame(2)) != lb.record(OUT, None, fixture_frame(2))

def test_unknown_crops_are_saved(tmp_path, fixture_frame):
    lb = Logbook(tmp_path, clock=lambda: datetime(2026, 11, 25, 20, 30, 1))
    reading = replace(READING, unknown_crops={"item0": crop_slot(fixture_frame(2), 0)})
    p = lb.record(OUT, reading, fixture_frame(2)); data = json.loads(p.read_text(encoding="utf-8"))
    assert data["unknown_crops"] and all((p.parent / n).exists() for n in data["unknown_crops"])

@pytest.mark.parametrize("text,expected", [("ctrl+alt+f12", (MOD_CONTROL | MOD_ALT, VK_F12)), ("shift+q", (MOD_SHIFT, ord("Q")))])
def test_parse_hotkey(text, expected): assert parse_hotkey(text) == expected

@pytest.mark.parametrize("bad", ["", "ctrl+", "f13", "ctrl+alt", "ctrl+ab"])
def test_parse_hotkey_rejects(bad):
    with pytest.raises(ValueError): parse_hotkey(bad)
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_logbook.py tests/test_hotkey.py -v`
- [ ] **Step 3: 实现** 两个模块。`StopHotkey` 无法单元测试，保持它只做"注册、监听、`stop.set()`"，在 Task 13 实测。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交**。

---

### Task 12: 录入工具、命令行和 check-table

**Files:**
- Create: `mhxy_trade/enroll.py`、`mhxy_trade/cli.py`、`mhxy_trade/__main__.py`、`tests/test_enroll.py`、`tests/test_cli.py`、`config.example.toml`、`data/price.csv`（只有表头一行）

**Interfaces:**
- Consumes: Task 1–11 的全部接口；`LiveGame`、`find_game_windows`（Task 2）
- Produces（`enroll.py`）：
  - `class EnrollError(Exception)`
  - `enroll_item(icon:Image, store, book, name:str)->None`：`icon` 与空格参考图相同 → `EnrollError`；`DuplicateIcon` 转成 `EnrollError`，信息含"同图标不同名"，且当 `book.item_mode(existing)!="悬停"` 时提示"请在价格表里把它改为悬停"
  - `enroll_summon(row:Image, store, book, name:str)->None`：`row` 为空行 → `EnrollError`
  - `enroll_digits(box:Image, store, font:Font, text:str)->None`：`segment_glyphs` 个数不等于 `len(text)` → `EnrollError`
  - `enroll_variant(game, store, book, item:str, variant:str, slot:int, out_dir:Path)->None`：`book.item_mode(item)` 必须是"悬停"且 `variant` 在 `book.variants(item)` 里，否则 `EnrollError`；`move_to` 该格、等待提示框，取签名并 `add_variant`，同时把提示框截图存到 `out_dir/<item>-<variant>.png` 供用户核对；已有同一变体且签名不同 → `EnrollError`（提示文字不稳定）
- Produces（`cli.py`，`python -m mhxy_trade <命令>`）：
  - `run --config PATH [--mode observe|fill|auto]`：加载配置（`--mode` 覆盖 `mode`）、价格表、模板库；**先做 `check-table` 的检查，失败则退出码 2 且不启动**；找游戏窗口（0 个或多个都退出码 2）；启动 `StopHotkey`；循环 `TradeRunner.run_forever()`
  - `check-table --config PATH`：列出价格表里缺模板的行（物品图标、悬停变体、召唤兽名），以及 `qty` 字模缺哪些数字、`silver` 字模缺哪些数字；全部齐备退出码 0，否则 1
  - `enroll item|variant|summon|digits ...`：`item`/`summon` 接受 `--slot N`/`--row N`（先把鼠标停到 `park_point` 再截图裁剪）或 `--from-png PATH`（日志里保存的未知图标/行）；`digits` 接受 `--font`、`--text` 和要读的框（`--box qty:N` 或 `--box silver`）；成功打印录入了什么
- 测试内小助手（写在 `tests/test_enroll.py`）：`hovering(frame, slot)`（返回 `ScriptedGame`，其 `capture()` 始终返回 `frame`）、`flip_one_text_pixel(frame)->Image`（把提示框文字里的一个像素翻成背景色）
- `config.example.toml`：列出 Config 全部键，`mode="observe"`，`max_total` 和 `max_silver_digits` 留注释说明"全自动前必须填"。

- [ ] **Step 1: 写失败的测试**

```python
def test_enroll_item_rejects_empty_slot(tmp_path, fixture_frame):
    with pytest.raises(EnrollError): enroll_item(crop_slot(fixture_frame(1), 0), TemplateStore(tmp_path), BOOK, "材料甲")

def test_enroll_item_duplicate_hints_hover(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path); enroll_item(crop_slot(fixture_frame(2), 0), store, BOOK, "材料甲")
    with pytest.raises(EnrollError) as e: enroll_item(crop_slot(fixture_frame(3), 0), store, BOOK, "材料乙")
    assert "同图标不同名" in str(e.value) and "悬停" in str(e.value)

def test_enroll_variant_requires_hover_row_in_table(tmp_path, fixture_frame):               # BOOK 即 Task 7 的 GOOD 价格表
    game, store = hovering(fixture_frame(7), slot=0), TemplateStore(tmp_path)
    with pytest.raises(EnrollError): enroll_variant(game, store, BOOK, "材料甲", "x", 0, tmp_path)          # 不是悬停物品
    with pytest.raises(EnrollError): enroll_variant(game, store, BOOK, "魔兽要诀", "技能丙", 0, tmp_path)   # 变体不在价格表

def test_enroll_variant_detects_unstable_tooltip(tmp_path, fixture_frame):
    store = TemplateStore(tmp_path)
    enroll_variant(hovering(fixture_frame(7), slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path)
    flipped = flip_one_text_pixel(fixture_frame(7))                                          # 测试内小助手：把提示框里一个文字像素翻成背景色
    with pytest.raises(EnrollError): enroll_variant(hovering(flipped, slot=0), store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path)

def test_enroll_digits_length_mismatch(tmp_path, fixture_frame):
    with pytest.raises(EnrollError): enroll_digits(crop_silver(fixture_frame(3), "own"), TemplateStore(tmp_path), "silver", "10")

def test_check_table_lists_missing_templates(tmp_path):                                   # Review Focus 4
    rc, out = cli(["check-table", "--config", cfg_with_table(tmp_path, GOOD)])
    assert rc == 1 and "材料甲" in out and "技能甲" in out and "召唤兽甲" in out

def test_check_table_passes_when_complete(tmp_path):                                      # 所有模板、字模 0-9 都录入后
    assert cli(["check-table", "--config", complete_cfg(tmp_path)])[0] == 0

def test_run_auto_refuses_when_templates_missing(tmp_path):
    rc, out = cli(["run", "--config", cfg_with_table(tmp_path, GOOD), "--mode", "auto"], game=None)
    assert rc == 2 and "check-table" in out

def test_run_auto_refuses_without_cap(tmp_path):
    rc, out = cli(["run", "--config", complete_cfg(tmp_path, no_cap=True), "--mode", "auto"])
    assert rc == 2 and "max_total" in out
```

（`cli(argv, game=...)` 是测试里调用 `cli.main(argv, game_factory=...)` 并捕获输出的小助手；`cli.main` 接受 `game_factory` 参数，便于注入 `ScriptedGame`。）

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_enroll.py tests/test_cli.py -v`
- [ ] **Step 3: 实现**。`cli.main(argv, game_factory=None)->int` 用 `argparse`，错误信息中文。
- [ ] **Step 4: 运行确认通过**；再跑全部 `python -m pytest -q`，预期全部通过。
- [ ] **Step 5: 提交**。

---

### Task 13: 实测验收（需要用户配合）

设计文档第 8 节的未验证项在这里逐条解决。每一步写下实际结果；与设计假设不符就更新设计文档和 `probe-report.md`，并停下来告诉用户。**前提：Task 2 已通过。**

**Files:**
- Modify: `docs/superpowers/specs/2026-11-25-mhxy-auto-trade-design.md`（第 8 节）、`docs/superpowers/probe-report.md`、`config.example.toml`（把实测得到的 `max_silver_digits` 等写成说明）
- 如实测得到新的典型画面，补进 `docs/reference/screenshots/` 并为它们补夹具测试。

- [ ] **Step 1: 录入数字字模。** 用户让另一个账号放上可叠加物品，数量依次凑出 0–9 全部数字（如 10、23、456、789），机器人账号每次执行 `python -m mhxy_trade enroll digits --font qty --text <数量>`；再在己方银两框里分别键入 `0123456789` 和 `9876543210`，执行 `enroll digits --font silver --text 0123456789`。
  预期：`check-table` 不再报告缺字模。同时记录数量框和银两框能容纳的最大位数，把银两位数上限写进 `max_silver_digits` 的说明。
- [ ] **Step 2: 录入图标和召唤兽。** 对价格表里的每一行执行 `enroll item/variant/summon`。魔兽要诀的变体各录两次（两次独立悬停）。
  预期：第二次录入不报"提示文字不稳定"。若报错，说明提示文字像素不稳定，改 `text_mask` 的取色或 `tooltip_lines`，并记录原因。
- [ ] **Step 3: 观察档。** `python -m mhxy_trade run --config config.toml --mode observe`，让另一个账号分别放：只有物品、只有召唤兽、物品加召唤兽、魔兽要诀、一个价格表里没有的物品、对方支付银两不为 0。
  预期：日志里的识别结果与实际一致，未知情况都是 `rejected`；窗口、鼠标、勾选框都没被点（除视图按钮和悬停）。检查 `logs/` 里的截图。
- [ ] **Step 4: 陌生人。** 请用户用一个不是好友的号发起交易，确认窗口同样直接弹出、识别正常。把"关系"栏不同的画面存为新夹具。
- [ ] **Step 5: 填价档。** `--mode fill`，确认金额键入正确、己方勾选已打上、"交易"按钮没被点。
- [ ] **Step 6: 全自动，小额。** 价格表只放很低的单价，`max_total` 设得很低，`--mode auto`。记录并写入设计文档第 8 节：点"交易"后界面如何显示；对方还没点"交易"时窗口是否保持；超时取消能否生效；有没有弹窗；对方在我方勾选后还能不能取消交易。
- [ ] **Step 7: 热键。** 在运行中按 `stop_hotkey`，预期立即不再有任何键鼠输入，进程停止。
- [ ] **Step 8: 把验证结果写回设计文档第 8 节，把 `[未验证]` 改成实测结论；提交。**
