# 旧的盲点击方案（已废弃，仅作历史资料）

**2026-12-01 起，这套方案已从代码里删除。** 现在唯一的点击方式是瞄准点击（见 `docs/superpowers/progress.md` 第 3 节和 `docs/superpowers/specs/2026-11-30-aimed-click-design.md`）。

## 它是什么

在系统指针位置盲点：每次点击前把指针从空地走到控件中心，按下左键，截图验证；没生效就在控件周围按螺旋（步长 2–4 像素、半径 12）换位置重试，并记住最近一次成功的偏移（`click_bias`），SendInput 与 SetCursorPos+mouse_event 两个通道交替，按下前用 `GetCursorPos` 回读做偏移补偿（`CursorWarpError`），召唤兽标签和确认框加 1–2 像素右下补偿，标签 12 次、确认框 30 次、交易按钮 6 次的重试预算。

## 为什么废弃

根因是游戏自己画了一个鼠标图标，**图标尖端相对系统指针有 ±20 像素量级的随机偏移，而游戏按图标尖端判定点击**（`tools/cursor_hotspot_probe.py`，2026-11-30）。旧方案按系统指针点，所有补偿都是在碰运气，所以标签（70×23）时灵时不灵，确认框（22×22）几乎全靠运气。瞄准点击先在截图里量出尖端再校正指针，2026-12-01 真机：标签 80/80、中性点 55/55、银两框（I 形光标）15/15 首次命中，观察/填价/全自动三档各成交一笔。

## 里面有什么

| 路径 | 内容 |
|---|---|
| `reports/probe-fix-report.md` | 2026-11 下旬起为旧方案逐轮修复写的报告（近 2000 行），当时很多"假设"（反自动化限流、完成交易后需要真实点击等）已被上面的根因取代 |
| `reports/input-probe-report.md`、`click-calibration.md`、`checkbox-probe.md` | 旧诊断工具的真机输出 |
| `reports/click-offset.md`、`cursor-at-click.md`、`cursor-offset.md` | 早期对"光标偏移"的测量。**作废**：它们依赖的 `docs/reference/cursor-wand.png` 其实是"召唤兽"标签的截图，不是光标 |
| `reports/cursor-wand-is-actually-the-summons-tab.png` | 上面那张截图 |
| `tools/click_offset_probe.py`、`cursor_at_click_probe.py`、`cursor_offset_measure.py` | 对应的早期探测脚本（未纳入过版本控制） |

## 代码在哪里

删除前的最后一个提交是 `90d18d6`（旧方案与瞄准点击并存，`aim_clicks` 开关）：`git show 90d18d6:mhxy_trade/clicking.py` 等可以看到完整的旧实现。`tools/input_probe.py`、`tools/click_calibration.py`、`tools/checkbox_probe.py` 同样可以从那个提交取回。删除本身是提交 `ad14e25`，想恢复旧方案可以回退它（但其后的文档和测试改动要一并考虑）。
