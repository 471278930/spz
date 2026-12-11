# 交易品类设置 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 运行页可选只交易物品 / 只交易召唤兽 / 两者都交易；只召唤兽时直接切到召唤兽页读完再切回物品页。

**Architecture:** 新增 `Config.trade_kind` 贯穿配置、界面与读取器。`TradeReader.read()` 按品类分支：只物品不碰召唤兽页；只召唤兽直接切过去读、读完切回物品页；两者保持现有顺序。执行器依赖“读完停在物品页”的不变量，因此不改。

**Tech Stack:** Python 3.14、dataclasses、customtkinter、pytest。

**Spec:** `docs/superpowers/specs/2026-12-05-trade-kind-design.md`

## Global Constraints

- 设置值只有 `"items"`、`"summons"`、`"both"`，默认 `"both"`；非法值抛 `ConfigError`，消息含键名。
- 不改变执行器、决策、日志、累计数量的语义；未读取的一类在 `TradeReading` 里是空元组。
- 只召唤兽读完必须切回物品页（执行器只用物品页的己方确认框坐标）。
- 用户要求：不用子代理；写完计划立即开始写代码。
- 用户没说提交之前不要 `git commit`（项目约定），本计划的步骤不含提交。
- 中文文案：界面选项用“只交易物品”“只交易召唤兽”“物品和召唤兽”。

## Review Focus

- 窗口本来停在召唤兽页而设置为只物品：必须先切到物品页，且全程不点召唤兽页。
- 窗口本来停在召唤兽页而设置为只召唤兽：不再多按一次召唤兽页签，读完仍切回物品页。
- 旧 `settings.json` 没有 `trade_kind`：按“两者都交易”启动，不报错。
- 配置文件写了非法 `trade_kind`：启动前给出含键名的中文错误。
- 只召唤兽时对方银两必须从召唤兽页的帧读取（切回物品页前），不能拿切回后的帧凑数。

---

### Task 1: `Config.trade_kind`

**Files:**
- Modify: `mhxy_trade/config.py`（`TradeKind`、`_KEYS`、dataclass 字段、`__post_init__`、`load`）
- Modify: `config.example.toml`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `mhxy_trade.config.TradeKind = Literal["items", "summons", "both"]`；`Config.trade_kind: TradeKind = "both"`；TOML 键 `trade_kind`。

- [ ] **Step 1: 写失败测试**

在 `tests/test_config.py` 末尾追加：

```python
def test_trade_kind_defaults_to_both(tmp_path):
    cfg = Config.load(write(tmp_path, 'mode = "observe"\n'))
    assert cfg.trade_kind == "both"


@pytest.mark.parametrize("kind", ["items", "summons", "both"])
def test_trade_kind_is_loaded(tmp_path, kind):
    cfg = Config.load(write(tmp_path, f'mode = "observe"\ntrade_kind = "{kind}"\n'))
    assert cfg.trade_kind == kind


def test_unknown_trade_kind_is_refused_naming_the_key(tmp_path):
    with pytest.raises(ConfigError) as e:
        Config.load(write(tmp_path, 'mode = "observe"\ntrade_kind = "全部"\n'))
    assert "trade_kind" in str(e.value)


def test_direct_bad_trade_kind_is_refused():
    with pytest.raises(ConfigError) as e:
        Config(mode="observe", trade_kind="summon")
    assert "trade_kind" in str(e.value)
```

并在 `test_every_value_is_loaded` 的 TOML 里加 `trade_kind = "items"`，断言 `cfg.trade_kind == "items"`。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_config.py -q -k trade_kind`
Expected: FAIL（`Config` 没有 `trade_kind`）

- [ ] **Step 3: 实现**

- 文件顶部：`TradeKind = Literal["items", "summons", "both"]`、`TRADE_KINDS: tuple[str, ...] = ("items", "summons", "both")`。
- `_KEYS` 加 `"trade_kind"`。
- dataclass 字段：`trade_kind: TradeKind = "both"`（放在 `tooltip_lines` 之后或之前均可）。
- `__post_init__`：`if self.trade_kind not in TRADE_KINDS: raise ConfigError(f"配置项 trade_kind 必须是 {' / '.join(TRADE_KINDS)} 之一（当前 {self.trade_kind!r}）")`。
- `load`：传 `trade_kind=_str_or_default(data, "trade_kind", "both")`（`__post_init__` 负责取值校验）。
- `config.example.toml`：在 `mode` 说明后加：

```toml
# 交易品类：items（只交易物品）、summons（只交易召唤兽）、both（两者都交易，默认）。
# trade_kind = "both"
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_config.py -q`
Expected: PASS

---

### Task 2: 读取器按品类分支

**Files:**
- Modify: `mhxy_trade/reader.py`（`read()`）
- Test: `tests/test_reader.py`

**Interfaces:**
- Consumes: `Config.trade_kind`、现有 `_switch_view`、`_read_items`、`_read_tooltips`、`_read_other_silver`、`read_summon_rows`。
- Produces: `TradeReader.read()` 在 `items` 时返回 `summons=()`，在 `summons` 时返回 `items=()`；两者读取后窗口都停在物品页。

- [ ] **Step 1: 写失败测试**

在 `tests/test_reader.py` 追加（`make_reader` 接受 `cfg`，用 `replace` 构造）：

```python
def test_items_only_never_touches_the_summons_tab(enrolled, base3, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=base3, summons=fixture_frame(6), hover={0: fixture_frame(7)})
    r = make_reader(game, enrolled, cfg=replace(CFG, trade_kind="items")).read()
    assert [s.name for s in r.items] == ["魔兽要诀", "九眼天珠", "精魄灵石"]
    assert r.summons == ()
    assert game.press_points == []


def test_items_only_switches_from_the_summons_view_to_items(enrolled, fixture_frame):
    game = ScriptedGame()
    game.start_in("summons")
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = make_reader(game, enrolled, cfg=replace(CFG, trade_kind="items")).read()
    assert r.summons == ()
    assert game.press_points == [center(tab_rect("items"))]


def test_summons_only_goes_straight_to_the_summons_view_and_back(enrolled, fixture_frame):
    game = ScriptedGame()
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = make_reader(game, enrolled, cfg=replace(CFG, trade_kind="summons")).read()
    assert r.items == ()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert r.other_silver == 0
    assert game.press_points == [center(tab_rect("summons")), center(tab_rect("items"))]


def test_summons_only_already_on_the_summons_view_only_switches_back(enrolled, fixture_frame):
    game = ScriptedGame()
    game.start_in("summons")
    game.set_view_frames(items=fixture_frame(5), summons=fixture_frame(6))
    r = make_reader(game, enrolled, cfg=replace(CFG, trade_kind="summons")).read()
    assert [s.name for s in r.summons] == ["大海龟", "树怪", "赌徒"]
    assert game.press_points == [center(tab_rect("items"))]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_reader.py -q -k trade_kind or -k "only_never or items_only or summons_only"`
Expected: FAIL（读取器仍固定读两类）

- [ ] **Step 3: 实现 `TradeReader.read()`**

把 `read()` 改成按 `self.cfg.trade_kind` 分支，保持 `both` 的原流程：

```python
def read(self) -> TradeReading:
    frame = self._capture()
    kind = self.cfg.trade_kind
    if kind == "items":
        if self._view_of(frame) == "summons":
            self._switch_view("items")
        return self._read_items_only()
    if kind == "summons":
        if self._view_of(frame) == "items":
            self._switch_view("summons")
        return self._read_summons_only()
    # both: unchanged
    ...
```

新增两个私有方法：

```python
def _read_items_only(self) -> TradeReading:
    self._move(park_point())
    frame = self._capture()
    unknown: dict[str, Image] = {}
    items = self._read_items(frame, unknown)
    items = self._read_tooltips(items, frame, unknown)
    other_silver = self._read_other_silver(frame)
    return TradeReading(tuple(items), (), other_silver, unknown)

def _read_summons_only(self) -> TradeReading:
    self._move(park_point())
    frame = self._capture()
    unknown: dict[str, Image] = {}
    summons = read_summon_rows(frame, self.store)
    for row in summons:
        if row.state == "unknown":
            unknown[f"summon{row.index}"] = summon_row_rect("other", row.index).crop(frame).copy()
    other_silver = self._read_other_silver(frame)
    self._switch_view("items")   # the runner's verified confirm flow uses the items view
    return TradeReading((), summons, other_silver, unknown)
```

（`read_summon_rows` 返回元组；`TradeReading.summons` 已接受元组。）

- [ ] **Step 4: 跑读取器全部测试**

Run: `python -m pytest tests/test_reader.py -q`
Expected: PASS（含原有 both 流程测试）

---

### Task 3: 界面与控制器

**Files:**
- Modify: `mhxy_trade/gui/controller.py`（`_load_settings` 默认、`config()`）
- Modify: `mhxy_trade/gui/app.py`（`TRADE_KINDS` 映射、运行页控件、`_toggle` 保存）
- Test: `tests/test_controller.py`、`tests/test_gui_smoke.py`

**Interfaces:**
- Consumes: `Config.trade_kind`。
- Produces: `settings.json` 的 `trade_kind`；`App.trade_kind` 是 `CTkSegmentedButton`；`Controller.config(mode).trade_kind` 取自设置。

- [ ] **Step 1: 写失败测试**

`tests/test_controller.py` 追加：

```python
def test_trade_kind_defaults_to_both_and_reaches_the_config(tmp_path):
    c = make(tmp_path)
    assert c.config("observe").trade_kind == "both"
    c.save_settings(trade_kind="summons")
    assert c.config("observe").trade_kind == "summons"
```

`tests/test_gui_smoke.py` 追加（顶部补 `import json`）：

```python
def test_the_run_page_saves_the_trade_kind(tmp_path, monkeypatch):
    c = Controller(tmp_path, hotkey_factory=lambda *a: None, clock=FakeClock(), text_reader_factory=lambda: None)
    try:
        window = App(c)
    except Exception as exc:
        pytest.skip(f"no display: {exc}")
    window.update()
    window.trade_kind.set("只交易召唤兽")
    seen = []
    monkeypatch.setattr(c, "start", lambda mode: seen.append(mode))
    window._toggle()
    window.update()
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["trade_kind"] == "summons"
    assert seen == ["observe"]
    window.destroy()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_controller.py::test_trade_kind_defaults_to_both_and_reaches_the_config tests/test_gui_smoke.py::test_the_run_page_saves_the_trade_kind -q`
Expected: FAIL（没有 `trade_kind` 设置/控件）

- [ ] **Step 3: 实现控制器**

- `_load_settings` 的 `defaults` 加 `"trade_kind": "both"`。
- `config()` 里 `Config(..., trade_kind=self.settings.get("trade_kind", "both"))`。

- [ ] **Step 4: 实现界面**

`app.py` 顶部加：

```python
TRADE_KINDS = {"只交易物品": "items", "只交易召唤兽": "summons", "物品和召唤兽": "both"}
```

在 `_run_page` 的卡片里，现有 `max_digits` 之后加行 4/5：

```python
ctk.CTkLabel(card, text="交易品类", font=font(13), text_color=MUTED).grid(row=4, column=0, sticky="w", padx=22, pady=(0, 2))
self.trade_kind = ctk.CTkSegmentedButton(card, values=list(TRADE_KINDS), font=font(13), selected_color=ACCENT, height=36)
current_kind = next((k for k, v in TRADE_KINDS.items() if v == self.c.settings.get("trade_kind")), "物品和召唤兽")
self.trade_kind.set(current_kind)
self.trade_kind.grid(row=5, column=0, columnspan=3, sticky="w", padx=22, pady=(0, 4))
ctk.CTkLabel(card, text="只交易某一类时，另一类不读取、不算钱。", font=font(11), text_color=MUTED).grid(
    row=6, column=0, columnspan=3, sticky="w", padx=22, pady=(0, 18))
```

`_toggle` 的 `save_settings` 加 `trade_kind=TRADE_KINDS[self.trade_kind.get()]`。

- [ ] **Step 5: 跑测试确认通过**

Run: `python -m pytest tests/test_controller.py tests/test_gui_smoke.py -q`
Expected: PASS

---

### Task 4: 只召唤兽的整笔交易（执行器集成）

**Files:**
- Test: `tests/test_runner.py`（只加测试；生产代码不改，本任务证明 Task 2 的不变量成立）

**Interfaces:**
- Consumes: `Config.trade_kind`、`ScriptedGame`、`trade_frames`、`load_assets().empty_summon_row`。

- [ ] **Step 1: 写失败测试（先确认它在旧读取器下会走错路径）**

在 `tests/test_runner.py` 追加：

```python
def test_a_summons_only_auto_trade_completes(one_item_trade, fixture_frame):
    from dataclasses import replace as _replace
    from mhxy_trade.assets import load_assets
    from mhxy_trade.layout import summon_row_rect
    from mhxy_trade.imaging import paste
    from tests.helpers import crop_row

    s = one_item_trade(price_table="召唤兽,大海龟,名称,,100\n")
    s.store.add_summon("大海龟", crop_row(fixture_frame(6), 0))
    summons = fixture_frame(6).copy()
    empty = load_assets().empty_summon_row
    for i in (1, 2):
        paste(summons, summon_row_rect("other", i), empty)
    s.game.set_view_frames(items=fixture_frame(1), summons=summons)
    s.cfg = _replace(s.cfg, trade_kind="summons")

    outcome = s.runner(mode="auto").run_once()

    assert outcome.kind == "completed" and outcome.total == 100
    assert s.game.own_confirm_checked   # ticked in the items view after switching back
    assert [a for a in s.game.actions if a[0] == "type"] == [("type", "100")]
```

说明：`one_item_trade` 已注册 `qty`/`silver` 字模；`items=fixture_frame(1)` 是空物品页；`fixture_frame(6)` 的其他侧已确认。

- [ ] **Step 2: 跑测试**

Run: `python -m pytest tests/test_runner.py::test_a_summons_only_auto_trade_completes -q`
Expected: PASS（若 Task 2 未完成则 FAIL）

- [ ] **Step 3: 无需生产代码改动**

若失败，修正 Task 2 的读取顺序，不要在 runner 里加视图分支。

---

### Task 5: 文档与全套回归

**Files:**
- Modify: `docs/superpowers/progress.md`（第 1 节现状加一行）
- Modify: `docs/superpowers/next-session.md`（第 3 节待办：真机验收加一条）

**Interfaces:**
- 无。

- [ ] **Step 1: 更新文档**

`progress.md` 第 1 节加：运行页新增“交易品类”（只物品 / 只召唤兽 / 两者，默认两者）；只召唤兽时直接切召唤兽页读数，读完切回物品页；未读取的一类不算钱。`next-session.md` 的真机验收清单加：分别用只物品、只召唤兽各跑一笔观察档，确认页签点击次数与日志物品/召唤兽列表符合预期。

- [ ] **Step 2: 跑全套测试**

Run: `python -m pytest -q`
Expected: 全部通过（原 762 个 + 新增）

- [ ] **Step 3: 不提交**

按项目约定等用户明确要求再提交。

---

## Self-Review

- 规格覆盖：设置值/默认/校验（Task 1）、只物品与只召唤兽的读取顺序（Task 2）、界面与持久化（Task 3）、执行器不变量（Task 4）、文档与回归（Task 5）。
- Review Focus 的五条都各有测试：窗口起始视图两条（Task 2）、旧 settings 默认（Task 3 的默认值测试）、非法配置值（Task 1）、只召唤兽的对方银两来自召唤兽帧（Task 2 断言 `other_silver == 0` 且读取发生在切回前）。
- 类型一致：`TradeKind` / `trade_kind` 在 config、controller、app、reader 中同名同值。
