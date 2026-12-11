# 瞄准悬停 + 录入新物品/召唤兽 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task, in this session, sequentially, **without subagents** (the user's instruction). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 悬停读取（运行时的 `TradeReader` 和 `enroll variant`）改成瞄准：把游戏光标尖端校正进目标物品格再读提示框，读完证明尖端没离开；然后真机录入 3 种物品（超级金柳露、魔兽要诀、如意丹）和 3 只召唤兽。

**Architecture:** `aiming.Aimer` 增加只瞄准不按下的 `aim_hover` 和单次量尖端的 `tip_inside_now`；新模块 `hovering.py` 的 `read_hover` 把“停车 → 走近 → 瞄准 → 轮询提示框 → 再量尖端”做成一个带守卫回调的例程，`reader._hover_tooltip` 和 `enroll.enroll_variant` 共用它。测试替身里 `ScriptedGame` 在挂了 `CursorWorld` 时按尖端判断悬停哪一格（现在按系统指针，所以旧测试看不到偏移问题）。

**Tech Stack:** Python 3.14、numpy、opencv-python、pytest；全套 `python -m pytest -q`（约 70 秒）。

**Spec:** [2026-12-01-aimed-hover-and-new-items-design.md](../specs/2026-12-01-aimed-hover-and-new-items-design.md)（读这份计划前先读它；第 4 节是用户截图的实测结论，第 6 节是设计）。

## Global Constraints

- 悬停读取过程中**只移动、不按下**；每次截图、移动前都过守卫（停止热键、游戏窗口在最前、交易窗口还在）。
- 悬停尝试次数 = `AIM_CLICK_ATTEMPTS`（4）；轮询提示框的超时 = `cfg.step_timeout_s`；读完再量尖端的边距 = `TIP_MARGIN`（3）。
- 失败关闭：任何失败 → 该格“未知”、整笔交易被拒；绝不把一格读成别的格的变体。所有尝试都只是“找不到光标”→ `AimCursorLost`（停机）。
- 用户可见的报错/提示全部中文；日志控件名 `悬停：<物品名>`（写进 `aim.jsonl`）。
- TDD：先写失败的测试、看它失败、再写最少的代码。
- **不提交**：用户本次没有要求提交，计划里没有提交步骤。用户之后要求提交时：`git add` 只写明确的路径，提交信息末尾加 `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`；永不提交 `config.toml`、`data/` 下的模板库和 `data/price.csv` 的修改、`logs/`、`probe_out/`、`docs/superpowers/probe-report.md`。
- 不改 `tooltip_lines` 的默认值 `(0, -1)`（设计第 4 节已验证两个悬停物品都能用）。
- 非目标：九眼天珠/精魄灵石、重复点“交易”的缺陷（next-session 3.1）、分支合并。

## Review Focus

1. 相邻两格是同一种悬停物品、变体不同：每格读到自己的变体，不串（Task 3 测试）。
2. 提示框已出现，但读之前/之后指针被动过、尖端离开了这一格：这次尝试作废并重来，不采信（Task 2 测试）。
3. 光标图标始终找不到：悬停阶段停机（`AimCursorLost`，设置停止事件，保存诊断图），不按下任何键（Task 3 测试）。
4. 瞄准过程中按停止热键：之后不再有任何输入，悬停期间从不按下（Task 3 测试）。
5. 录入变体时尖端验证不了：什么都不录（不写模板、不存截图）（Task 4 测试）。

---

## File Structure

| 文件 | 变更 |
|---|---|
| `mhxy_trade/aiming.py` | 加 `Aimer.aim_hover`、`Aimer.tip_inside_now`；`describe_aim_attempts` 认 `aimed` |
| `mhxy_trade/hovering.py` | **新建**：`HoverResult`、`read_hover` |
| `mhxy_trade/reader.py` | `_hover_tooltip` 改用 `read_hover` |
| `mhxy_trade/enroll.py` | `enroll_variant` 加 `aimer` 参数，改用 `read_hover` |
| `mhxy_trade/cli.py` | `_cmd_enroll_variant` 建瞄准器 |
| `tests/fakes.py` | `ScriptedGame` 按尖端悬停；`DirectAimer.aim_hover/tip_inside_now/hovered`；`tooltip_over` |
| `tests/test_aiming.py`、`tests/test_cursor_world.py`、`tests/test_hovering.py`（新）、`tests/test_reader.py`、`tests/test_enroll.py`、`tests/test_cli.py` | 对应测试 |
| `docs/superpowers/progress.md`、`next-session.md` | Task 5 |

---

### Task 1: 只瞄准不按下的入口，和测试替身的尖端悬停

**Files:**
- Modify: `mhxy_trade/aiming.py`（`Aimer` 类、`describe_aim_attempts`）
- Modify: `tests/fakes.py`（`ScriptedGame._set_mouse`、`DirectAimer`、新函数 `tooltip_over`）
- Test: `tests/test_aiming.py`、`tests/test_cursor_world.py`

**Interfaces:**
- Produces（`aiming.py`）：
  - `Aimer.aim_hover(self, game, rect: Rect, *, capture: Callable[[], Image | None], move: Callable[[int, int], bool]) -> AimResult`：就是 `aim(...)`（默认容差 `(AIM_TOL, AIM_TOL)`），结果存进 `self.last` 并返回；**绝不按下**。成功时 `outcome == OUTCOME_AIMED`。
  - `Aimer.tip_inside_now(self, game, rect: Rect, *, capture: Callable[[], Image | None]) -> bool`：用 `locate`（两次截图一致）量一次尖端，找到且 `tip_inside(tip, rect)` 为真才返回 True；量不到、`capture` 返回 None、尖端在格外都是 False。
- Produces（`tests/fakes.py`）：
  - `DirectAimer.aim_hover(game, rect, *, capture, move) -> AimResult`、`DirectAimer.tip_inside_now(game, rect, *, capture) -> bool`（指针就是尖端：一次守卫截图，指针不在格中心才 `move(*center)`；`tip_inside_now` 判断指针在格内）、`DirectAimer.hovered: list[Rect]`（每次悬停瞄准的格子，和点击用的 `aimed` 分开，免得改动现有对 `aimed` 的断言）。
  - `tooltip_over(base: Image, frame: Image, slot: int) -> Image`：`base` 的副本，只把 `frame`（参考截图 7/8/9 对应格 0/1/2）里 `find_tooltip(frame, slot)` 那块提示框贴上去（没有高亮边框、没有原截图里的光标）。

- [ ] **Step 1: 写失败的测试** — `tests/test_aiming.py` 末尾（“Aimer, the aim log”一节之后）加：

```python
def test_aim_hover_aims_and_never_presses():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    game = SimpleNamespace(pointer_client=world.read_pointer,
                           press=lambda: pytest.fail("a hover must never press"))
    aimer = make_aimer(world)
    result = aimer.aim_hover(game, RECT, capture=world.capture, move=world.move)
    assert result.outcome == "aimed" and result.tip == (335, 111)
    assert aimer.last is result
    assert world.events[-1] == ("capture",)      # the last thing is a measurement: the pointer stays put


def test_aim_hover_reports_a_lost_cursor_and_a_refusal():
    world = World([(12, -5)], reroll=False, start=(335, 111))
    game = SimpleNamespace(pointer_client=world.read_pointer)
    lost = make_aimer(world, visible=False).aim_hover(game, RECT, capture=world.capture, move=world.move)
    assert lost.outcome == "CURSOR_NOT_FOUND"
    refused = make_aimer(world).aim_hover(game, RECT, capture=lambda: None, move=world.move)
    assert refused.outcome == "REFUSED"


def test_tip_inside_now_is_true_only_for_a_found_tip_inside_the_rect():
    world = World([(12, -5)], reroll=False, start=(323, 116))      # tip (335, 111): RECT's centre
    game = SimpleNamespace(pointer_client=world.read_pointer)
    assert make_aimer(world).tip_inside_now(game, RECT, capture=world.capture) is True
    assert make_aimer(world, visible=False).tip_inside_now(game, RECT, capture=world.capture) is False
    assert make_aimer(world).tip_inside_now(game, RECT, capture=lambda: None) is False
    world.pointer = (200, 200)                                     # tip (212, 195): outside RECT
    assert make_aimer(world).tip_inside_now(game, RECT, capture=world.capture) is False


def test_describe_aim_attempts_covers_hover_attempts():
    assert describe_aim_attempts([("aimed", True), ("aimed", False)]) == (
        "尝试 2 次：第 1 次读到提示框、第 2 次没读到提示框（或光标已离开这一格）")
```

`tests/test_cursor_world.py` 加（顶部补 `from mhxy_trade.layout import slot_rect`、`from mhxy_trade.tooltip import find_tooltip`、`from tests.fakes import ... three_item_base, tooltip_over`）：

```python
def test_a_slot_is_hovered_by_the_tip_not_the_pointer(fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld(offsets=[(40, 10)]))
    idle = three_item_base(fixture_frame)
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, fixture_frame(7), 0),
                                            1: tooltip_over(idle, fixture_frame(8), 1)})
    cx, cy = slot_rect("other", 0).center()
    game.move_to(cx, cy)                          # the pointer is in slot 0, the tip (+40,+10) in slot 1
    assert find_tooltip(game.capture(), 1) is not None
    game.move_to(cx - 40, cy - 10)                # now the tip is on slot 0's centre
    assert find_tooltip(game.capture(), 0) is not None


def test_a_pointer_hit_world_hovers_by_the_pointer(fixture_frame):
    game = ScriptedGame(cursor_world=CursorWorld(offsets=[(40, 10)], hit="pointer"))
    idle = three_item_base(fixture_frame)
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, fixture_frame(7), 0)})
    game.move_to(*slot_rect("other", 0).center())
    assert find_tooltip(game.capture(), 0) is not None
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_aiming.py tests/test_cursor_world.py -q -k "hover or tip_inside_now or describe_aim_attempts_covers"`。预期：`aim_hover`/`tip_inside_now`/`tooltip_over` 不存在而失败（`AttributeError`/`ImportError`）。

- [ ] **Step 3: 实现** `Aimer.aim_hover`、`Aimer.tip_inside_now`（`locate` 抛出的 `_Refused` 在这里捕获并返回 False）；`describe_aim_attempts` 里 `outcome == OUTCOME_AIMED` 时文字是 `"读到提示框"`（hit 为真）/`"没读到提示框（或光标已离开这一格）"`（否则）。

- [ ] **Step 4: 实现测试替身** — `tooltip_over`；`DirectAimer` 的两个方法和 `hovered` 列表；`ScriptedGame._set_mouse` 里 `hit = self._slot_at(x, y)` 改成 `self._slot_at(*self._hit_point())`（`_hit_point` 在无 `CursorWorld` 或 `hit="pointer"` 时就是指针）。

- [ ] **Step 5: 运行确认通过** — `python -m pytest tests/test_aiming.py tests/test_cursor_world.py -q`，预期全部通过（含原有测试）。

---

### Task 2: 共用的悬停例程 `read_hover`

**Files:**
- Create: `mhxy_trade/hovering.py`
- Test: `tests/test_hovering.py`（新）

**Interfaces:**
- Consumes: `Aimer.aim_hover` / `Aimer.tip_inside_now`（Task 1）；`aiming.AIM_CLICK_ATTEMPTS`、`OUTCOME_AIMED`、`OUTCOME_REFUSED`；`clicking.TRAVEL_S`；`layout.slot_rect`；`tooltip.read_tooltip`、`find_tooltip`、`TooltipRead`；`TemplateStore`。
- Produces（`hovering.py`）：

```python
@dataclass(frozen=True)
class HoverResult:
    read: TooltipRead                       # state "absent" when no usable reading was made
    tooltip: Image | None                   # the tooltip box as read (a copy), None when none was read
    attempts: tuple[tuple[str, bool | None], ...]   # (outcome, hit) per attempt, for describe_aim_attempts
    frame: Image | None = None              # the last frame captured (diagnostics)
    refused: bool = False                   # a guard said no (capture None / park or move False)

def read_hover(game, aimer, store: TemplateStore, index: int, item: str, lines: tuple[int, ...], *,
               capture: Callable[[], Image | None], park: Callable[[], bool],
               move: Callable[[int, int], bool], clock: Clock, settle_s: float, poll_s: float,
               timeout_s: float, check_stop: Callable[[], None] | None = None,
               tries: int = AIM_CLICK_ATTEMPTS) -> HoverResult
```

一次尝试的固定节奏：`park()` → `clock.sleep(TRAVEL_S)` → `move(*slot_rect("other", index).center())` → `clock.sleep(settle_s)` → `aimer.aim_hover(...)` → 轮询提示框（每轮 `check_stop()`、`clock.sleep(poll_s)`、`capture()`、`read_tooltip`；`state != "absent"` 就取 `find_tooltip(frame, index)` 的裁剪副本并停止，超过 `timeout_s` 为 absent）→ 非 absent 时 `aimer.tip_inside_now(...)` 必须为真才采信。每次尝试结束调用 `aimer.log(f"悬停：{item}", hit)`（找不到光标/未收敛 `hit=None`；没读到或尖端不在格内 `False`；采信 `True`）并把 `(outcome, hit)` 追加进 `attempts`（`outcome` 是 `OUTCOME_AIMED` 或 aim 的失败 outcome）。读到 `unknown`（提示框在、变体没录）且尖端验证通过 → 立即返回，不重试。`aim` 返回 `REFUSED`、`park`/`move` 返回 False、`capture` 返回 None → 立即 `refused=True` 返回。用完 `tries` 次 → `read=TooltipRead("absent", None)`、`tooltip=None`。

- [ ] **Step 1: 写失败的测试** — `tests/test_hovering.py`：

```python
"""read_hover: the aimed hover shared by the reader and `enroll variant`."""
import json

import pytest

from mhxy_trade.aiming import AIM_CLICK_ATTEMPTS, AimLog, Aimer, SpriteFinder, all_cursor_lost
from mhxy_trade.hovering import read_hover
from mhxy_trade.layout import park_point, slot_rect
from mhxy_trade.templates import TemplateStore
from mhxy_trade.tooltip import TooltipRead, find_tooltip, text_mask, variant_signature
from tests.fakes import CursorWorld, FakeClock, ScriptedGame, three_item_base, tooltip_over
from tests.helpers import crop_slot, in_rect

OFFSET = (40, 10)     # unaimed, a pointer on slot 0's centre would put the tip inside slot 1
ITEM, SLOT0 = "魔兽要诀", slot_rect("other", 0)


def make_scene(fixture_frame, tmp_path, world, *, hover=True):
    idle, f7 = three_item_base(fixture_frame), fixture_frame(7)
    store = TemplateStore(tmp_path / "store")
    store.add_icon(ITEM, crop_slot(idle, 0))
    store.add_variant(ITEM, "甲", variant_signature(text_mask(f7, find_tooltip(f7, 0))))
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, f7, 0)} if hover else {})
    return game, store


def hover(game, store, clock=None, log=None, **overrides):
    clock = clock or FakeClock()
    aimer = overrides.pop("aimer", None) or Aimer(SpriteFinder.from_assets(), clock, log)
    kwargs = dict(capture=lambda: game.capture(),
                  park=lambda: game.move_to(*park_point()) or True,
                  move=lambda x, y: game.move_path_to(x, y) or True,
                  clock=clock, settle_s=0.05, poll_s=0.05, timeout_s=1.0)
    kwargs.update(overrides)
    return read_hover(game, aimer, store, 0, ITEM, (0, -1), **kwargs), aimer


def test_the_slot_is_read_when_the_tip_is_a_slot_away_from_the_pointer(fixture_frame, tmp_path):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    result, _ = hover(game, store)
    assert result.read == TooltipRead("matched", "甲")
    assert result.attempts == (("aimed", True),) and not result.refused
    assert in_rect(SLOT0, game.cursor_world.tip(game.pointer_client()))
    assert game.press_points == []                       # a hover never presses
    rect = find_tooltip(game.capture(), 0)
    assert result.tooltip is not None and result.tooltip.shape[:2] == (rect.h, rect.w)


def test_a_tip_that_leaves_the_slot_voids_the_attempt(fixture_frame, tmp_path):
    # Review focus 2: the tooltip is on screen, but the pointer is nudged one slot over before the tip
    # is measured again -- that reading must not be trusted; the next attempt re-aims and succeeds.
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    aimer = Aimer(SpriteFinder.from_assets(), FakeClock())
    real, done = game.capture, []

    def capture():
        frame = real()
        if aimer.last is not None and not done:          # the first capture after the aim: the poll
            done.append(1)
            x, y = game.pointer_client()
            game.move_to(x + 56, y)
        return frame

    game.capture = capture
    result, _ = hover(game, store, aimer=aimer, clock=aimer.clock)
    assert result.attempts == (("aimed", False), ("aimed", True))
    assert result.read == TooltipRead("matched", "甲")


def test_a_lost_cursor_uses_every_attempt_and_is_reported_as_lost(fixture_frame, tmp_path):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(sprite_visible=False))
    result, _ = hover(game, store)
    assert result.read.state == "absent" and result.tooltip is None
    assert result.attempts == (("CURSOR_NOT_FOUND", None),) * AIM_CLICK_ATTEMPTS
    assert all_cursor_lost(result.attempts) and game.press_points == []


def test_a_tooltip_that_never_shows_costs_every_attempt(fixture_frame, tmp_path):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]), hover=False)
    clock = FakeClock()
    result, _ = hover(game, store, clock=clock)
    assert result.read.state == "absent"
    assert result.attempts == (("aimed", False),) * AIM_CLICK_ATTEMPTS
    assert clock.now() >= AIM_CLICK_ATTEMPTS * 1.0


def test_an_unlisted_variant_is_unknown_after_a_single_attempt(fixture_frame, tmp_path):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    store2 = TemplateStore(tmp_path / "empty")           # the icon is known, no variant is enrolled
    store2.add_icon(ITEM, crop_slot(three_item_base(fixture_frame), 0))
    result, _ = hover(game, store2)
    assert result.read.state == "unknown" and result.tooltip is not None
    assert result.attempts == (("aimed", True),)


@pytest.mark.parametrize("guard", ["capture", "park", "move"])
def test_a_refusing_guard_ends_the_hover_at_once(fixture_frame, tmp_path, guard):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    refuse = {"capture": dict(capture=lambda: None), "park": dict(park=lambda: False),
              "move": dict(move=lambda x, y: False)}[guard]
    result, _ = hover(game, store, **refuse)
    assert result.refused and result.read.state == "absent" and game.press_points == []


def test_every_attempt_is_logged_under_the_hover_control_name(fixture_frame, tmp_path):
    game, store = make_scene(fixture_frame, tmp_path, CursorWorld(offsets=[OFFSET]))
    hover(game, store, log=AimLog(tmp_path / "logs"))
    rows = [json.loads(line) for line in
            next((tmp_path / "logs").glob("*/aim.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert [(r["control"], r["outcome"], r["hit"]) for r in rows] == [("悬停：魔兽要诀", "aimed", True)]
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_hovering.py -q`，预期 `ModuleNotFoundError: mhxy_trade.hovering`。

- [ ] **Step 3: 实现 `hovering.py`**（`HoverResult`、`read_hover`，按上面的节奏；内部用一个私有异常在轮询里表示“守卫拒绝”）。

- [ ] **Step 4: 运行确认通过** — `python -m pytest tests/test_hovering.py -q`。如果第一个测试里找不到光标（提示框下沿进了搜索窗口干扰了模板匹配），**这是真实的发现**：先看 `aim.jsonl` 式的结果（`result.attempts`）和帧，再决定是调 `ROI`/阈值还是记进风险，不要靠放宽匹配硬过。

---

### Task 3: `TradeReader` 用 `read_hover`

**Files:**
- Modify: `mhxy_trade/reader.py`（`_hover_tooltip`；顶部 import `read_hover`）
- Test: `tests/test_reader.py`（新增瞄准悬停测试；已有悬停测试保持不动应当仍通过）
- 可能连带：任何依赖悬停物品读取时抓图次数的测试（只改常量/期望，不改行为）

**Interfaces:**
- Consumes: `read_hover`、`HoverResult`（Task 2）；`aiming.all_cursor_lost`、`describe_aim_attempts`；`reader` 已有的 `_capture_confirmed`、`_park_move`、`_move_path_guarded`、`_check_stop`、`_poll_delay`、`_save_aim_failure`。
- Produces: `TradeReader._hover_tooltip(self, index: int, name: str) -> tuple[TooltipRead, Image | None]`（签名不变）。

行为：用 `read_hover(self.game, self.aimer, self.store, index, name, lines, capture=self._capture_confirmed, park=self._park_move, move=self._move_path_guarded, clock=self.clock, settle_s=self.cfg.settle_s, poll_s=self._poll_delay(), timeout_s=self.cfg.step_timeout_s, check_stop=self._check_stop)`；`all_cursor_lost(result.attempts)` → `self._save_aim_failure(result.frame)`、设置 `self.stop`、抛 `AimCursorLost(f"找不到游戏光标，瞄准悬停无法工作，已停止；悬停“{name}”时{describe_aim_attempts(result.attempts)}")`；其余情况返回 `(result.read, result.tooltip)`；之后“停车并等所有提示框消失，否则 `ReadError`”的逻辑原样保留。

- [ ] **Step 1: 写失败的测试** — `tests/test_reader.py`（import 补 `tooltip_over`、`three_item_base`、`paste`、`slot_rect`；已有 `_StopWhenAimed`、`aimed_reader`、`FAR`）：

```python
# ---- hovering aims the tip into the slot --------------------------------------------------------------------------
SLOT_OFFSET = (40, 10)     # unaimed, a pointer on slot 0's centre puts the tip inside slot 1


def hover_scene(fixture_frame, world, *, two_items=False):
    """base3 plus the tooltips of fixtures 07 (slot 0) and 08 (slot 1); optionally slot 1 also holds 魔兽要诀."""
    idle = three_item_base(fixture_frame)
    if two_items:
        paste(idle, slot_rect("other", 1), slot_rect("other", 0).crop(idle).copy())
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=idle, summons=fixture_frame(6),
                         hover={0: tooltip_over(idle, fixture_frame(7), 0),
                                1: tooltip_over(idle, fixture_frame(8), 1)})
    return game


def test_aimed_hover_reads_the_slot_even_when_the_tip_is_a_slot_away(enrolled, fixture_frame, tmp_path):
    game = hover_scene(fixture_frame, CursorWorld(offsets=[SLOT_OFFSET]))
    r = aimed_reader(game, enrolled, tmp_path).read()
    assert r.items[0].variant == "神佑复生" and game.stray_clicks == []
    assert [in_rect(tab_rect(v), p) for v, p in zip(("summons", "items"), game.press_points)] == [True, True]
    assert len(game.press_points) == 2                  # only the two view tabs: a hover never presses


def test_adjacent_slots_of_the_same_item_each_read_their_own_variant(enrolled, fixture_frame, tmp_path):
    # Review focus 1.  Slot 1's tooltip (fixture 08's text) stands in for a second skill of the same icon.
    store, _book = enrolled
    f8 = fixture_frame(8)
    store.add_variant("魔兽要诀", "技能乙", variant_signature(text_mask(f8, find_tooltip(f8, 1))))
    game = hover_scene(fixture_frame, CursorWorld(offsets=[SLOT_OFFSET]), two_items=True)
    r = aimed_reader(game, enrolled, tmp_path).read()
    assert [s.variant for s in r.items[:2]] == ["神佑复生", "技能乙"]


def test_a_cursor_that_is_never_found_stops_the_run_at_the_hover(enrolled, fixture_frame, tmp_path):
    # Review focus 3.
    game = hover_scene(fixture_frame, CursorWorld(sprite_visible=False))
    stop = threading.Event()
    with pytest.raises(AimCursorLost) as excinfo:
        aimed_reader(game, enrolled, tmp_path, stop=stop).read()
    assert "悬停" in str(excinfo.value) and "魔兽要诀" in str(excinfo.value)
    assert stop.is_set() and game.press_points == []
    assert list((tmp_path / "diag").glob("aim-fail-*.png"))


def test_stop_during_the_hover_aim_sends_nothing_more(enrolled, fixture_frame, tmp_path):
    # Review focus 4.
    game = hover_scene(fixture_frame, CursorWorld(offsets=[SLOT_OFFSET]))
    stop = _StopWhenAimed(game, center(slot_rect("other", 0)))
    with pytest.raises(ReadError):
        aimed_reader(game, enrolled, tmp_path, stop=stop).read()
    assert game.press_points == []


def test_the_hover_attempt_is_in_the_aim_log(enrolled, fixture_frame, tmp_path):
    game = hover_scene(fixture_frame, CursorWorld(offsets=[SLOT_OFFSET]))
    aimed_reader(game, enrolled, tmp_path, log=AimLog(tmp_path)).read()
    rows = [json.loads(line) for line in
            next(tmp_path.glob("*/aim.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert [(r["outcome"], r["hit"]) for r in rows if r["control"] == "悬停：魔兽要诀"] == [("aimed", True)]
```

（`variant_signature`、`text_mask`、`find_tooltip` 已在文件顶部 import。）

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_reader.py -q -k "aimed_hover or adjacent_slots or never_found_stops or during_the_hover or hover_attempt_is_in"`。预期：旧的 `_hover_tooltip` 不瞄准，读到的是错的格/没读到而失败。

- [ ] **Step 3: 实现** `reader._hover_tooltip`（按上面的行为）。

- [ ] **Step 4: 运行确认通过** — `python -m pytest tests/test_reader.py -q`（含原有悬停测试：`test_three_items_only_hovers_the_hover_item`、`test_tooltip_that_never_appears_marks_slot_unknown`、`test_stop_hotkey_aborts_reader_during_tooltip_poll`、`test_unmatched_tooltip_saves_item_and_tooltip_crops`、`test_tooltip_that_never_disappears_aborts`，它们用 `DirectAimer`，所以 `DirectAimer.aim_hover` 必须在 Task 1 里写对）。

- [ ] **Step 5: 全套回归** — `python -m pytest -q`。悬停多了抓图、`clock.sleep`，只有依赖“含悬停物品的读取抓了几次”的断言会受影响：只改这些常量/期望（例如 `tests/test_reader.py` 的 `FIRST_VERIFICATION`、`CAPTURES_PER_ATTEMPT` 若它们用了含悬停物品的场景），**不改产品行为**，并在改动处用一句注释写明为什么多了几次。预期：全部通过。

---

### Task 4: `enroll variant` 用瞄准悬停

**Files:**
- Modify: `mhxy_trade/enroll.py`（`enroll_variant`）
- Modify: `mhxy_trade/cli.py`（`_cmd_enroll_variant`）
- Test: `tests/test_enroll.py`、`tests/test_cli.py`

**Interfaces:**
- Consumes: `read_hover`（Task 2）；`aiming.build_aimer`、`AimSetupError`、`all_cursor_lost`、`describe_aim_attempts`；`ui_state.trade_window_present`；`layout.park_point`。
- Produces: `enroll_variant(game, store, book, item, variant, slot, out_dir, *, aimer, clock=None, settle_s=0.0, step_timeout_s=5.0, lines=(0, -1)) -> Path`——`aimer` 是新增的**必填关键字参数**；其余行为、顺序和报错不变：校验价格表/槽位/图标 → 停车截图核对格内图标（不对就不悬停）→ 悬停读提示框 → 变体冲突检查 → 存模板和截图。

悬停部分：守卫回调和 `cli._press_silver_box` 同一套——`capture()` 在 `game.window_ok()` 为假或 `trade_window_present(frame)` 为假时返回 None；`park()`/`move()` 先过 `capture()` 再 `game.move_to(*park_point())`/`game.move_path_to(x, y)`。结果处理：`result.refused` → `EnrollError("录入前交易窗口不在最前或已关闭；没有录入任何内容")`；`all_cursor_lost(result.attempts)` → `EnrollError("找不到游戏光标，没能把光标对准物品格；没有录入任何内容。" + describe_aim_attempts(...))`；`result.tooltip is None` → 沿用原来的 `EnrollError("鼠标停在物品格上后没有出现悬停提示（提示可能被遮挡，或游戏窗口不在前台）")`；否则用 `result.tooltip`（提示框裁剪）算签名：`variant_signature(text_mask(crop, Rect(0, 0, w, h)), lines)`，存截图用同一块裁剪。`cli._cmd_enroll_variant`：`_require_input_game` 之后用 `build_aimer(game, cfg, clock)` 建瞄准器（`AimSetupError` → `_CliError(str(exc))`），传给 `enroll_variant`。

- [ ] **Step 1: 改现有测试并写失败的测试**
  - `tests/test_enroll.py`：现有 7 个 `enroll_variant(...)` 调用都加 `aimer=DirectAimer(), clock=FakeClock()`（`test_enroll_variant_requires_a_visible_tooltip` 已有 `clock`/`step_timeout_s`，只加 `aimer`）；新增：

```python
def aimed_variant_scene(fixture_frame, tmp_path, world):
    idle = three_item_base(fixture_frame)
    store = TemplateStore(tmp_path / "store")
    store.add_icon("魔兽要诀", crop_slot(idle, 0))
    game = ScriptedGame(cursor_world=world)
    game.set_view_frames(items=idle, hover={0: tooltip_over(idle, fixture_frame(7), 0),
                                            1: tooltip_over(idle, fixture_frame(8), 1)})
    return game, store


def test_enroll_variant_aims_the_tip_onto_the_slot_before_reading(tmp_path, fixture_frame):
    game, store = aimed_variant_scene(fixture_frame, tmp_path, CursorWorld(offsets=[(40, 10)]))
    clock = FakeClock()
    enroll_variant(game, store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path / "out",
                   aimer=Aimer(SpriteFinder.from_assets(), clock), clock=clock,
                   settle_s=0.05, step_timeout_s=1)
    f7 = fixture_frame(7)
    expected = variant_signature(text_mask(f7, find_tooltip(f7, 0)))
    assert store.match_variant("魔兽要诀", expected) == "技能甲"      # slot 0's text, not slot 1's
    assert game.press_points == []


def test_enroll_variant_stores_nothing_when_the_cursor_cannot_be_found(tmp_path, fixture_frame):
    # Review focus 5.
    game, store = aimed_variant_scene(fixture_frame, tmp_path, CursorWorld(sprite_visible=False))
    clock = FakeClock()
    with pytest.raises(EnrollError) as e:
        enroll_variant(game, store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path / "out",
                       aimer=Aimer(SpriteFinder.from_assets(), clock), clock=clock,
                       settle_s=0.05, step_timeout_s=1)
    assert "找不到游戏光标" in str(e.value) and "没有录入任何内容" in str(e.value)
    assert store.variants("魔兽要诀") == [] and not (tmp_path / "out").exists()


def test_enroll_variant_stops_when_the_game_window_is_gone(tmp_path, fixture_frame):
    game, store = aimed_variant_scene(fixture_frame, tmp_path, CursorWorld())
    game.window_ok_flag = False
    with pytest.raises(EnrollError) as e:
        enroll_variant(game, store, BOOK, "魔兽要诀", "技能甲", 0, tmp_path / "out",
                       aimer=DirectAimer(), clock=FakeClock())
    assert "已关闭" in str(e.value) and store.variants("魔兽要诀") == []
```

  - `tests/test_cli.py`：`test_cli_enroll_variant_saves_template_and_screenshot` 改用带 `CursorWorld()` 的场景（`three_item_base` + `tooltip_over`，图标从 `crop_slot(idle, 0)` 录入），多断言 `game.press_points == []`；`test_live_enroll_waits_for_foreground_then_proceeds` 的 variant 分支同样换成带 `CursorWorld()` 的场景，`polls` 断言对 variant 改为 `> 3`（守卫会多次调用 `window_ok`）；新增 `test_cli_enroll_variant_refuses_when_the_cursor_cannot_be_found`：普通 `ScriptedGame()`（没有光标世界）→ `rc == 2`、输出含“找不到游戏光标”、`("press",) not in game.actions`、模板库里没有变体。

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_enroll.py tests/test_cli.py -q -k "variant"`。预期：`enroll_variant() got an unexpected keyword argument 'aimer'` 等。

- [ ] **Step 3: 实现** `enroll_variant` 和 `_cmd_enroll_variant`。

- [ ] **Step 4: 运行确认通过** — `python -m pytest tests/test_enroll.py tests/test_cli.py -q`。

---

### Task 5: 文档、全套验证、交给用户的真机步骤

**Files:**
- Modify: `docs/superpowers/progress.md`（第 1 节状态与测试数、第 7 节“使用方式速查”加“录入新品种”）
- Modify: `docs/superpowers/next-session.md`（第 3.6 节、测试数、指向设计和计划）

- [ ] **Step 1: 全套测试** — `python -m pytest -q`，预期全部通过；记下测试总数（原来 658）。

- [ ] **Step 2: 更新 `progress.md`**：状态里写明悬停已改瞄准（尚未真机验证）；第 2 节架构表加 `hovering.py`；第 7 节加“录入新品种”的步骤，内容取自设计文档第 6 节第 7 条（价格表行格式：`物品,超级金柳露,图标,,单价`；`物品,魔兽要诀,悬停,<技能名>,单价`；`物品,如意丹,悬停,<五行·属性>,单价`；`召唤兽,<名称>,名称,,单价`；`check-table`；`enroll item/summon/variant`；**稳定性检查 = 对同一变体再运行 `enroll variant` 若干次，提示文字变了会报“提示文字不稳定”**；观察档逐种验证；填价/全自动各一笔）；测试数改成 Step 1 的数字。

- [ ] **Step 3: 更新 `next-session.md`**：第 3.6 节改成“真机验收新品种”并链接设计文档；测试数同步；写明“悬停是否按光标尖端判定、提示框下沿是否干扰找光标”仍待真机验证。

- [ ] **Step 4: 把需要用户做的真机步骤和价格表位置（`data/price.csv`）告诉用户**，并列出开始真机前要确认的三件事：管理员终端、`config.toml` 的 `max_total` / `max_silver_digits`、对方账号标签页。

---

## 自检记录

- **规格覆盖**：设计第 6 节 1（Task 1）、2（Task 2）、3（Task 2 的失败语义 + Task 3 的 `AimCursorLost`）、4（Task 3 保留“等提示消失”）、5（Task 4）、6（Task 1 的替身 + Task 2/3/4 的测试）、7（价格表/录入/验收：Task 5 文档 + 交给用户的步骤，真机部分不在代码里）；第 7 节“待用户提供”写进 Task 5 的最后一步。
- **类型一致**：`read_hover` 的参数名在 Task 2 定义，Task 3/4 按同名调用；`HoverResult.attempts` 与 `describe_aim_attempts`/`all_cursor_lost` 的 `(outcome, hit)` 元组格式一致；`Aimer`/`DirectAimer` 的 `aim_hover`、`tip_inside_now` 签名相同。
- **范围**：没有加 `tools/hover_check.py`——设计里“重复读 5 次”的稳定性检查用 `enroll variant` 重复运行就能做（它对已录入变体会比对签名，不一致就报“提示文字不稳定”）。
