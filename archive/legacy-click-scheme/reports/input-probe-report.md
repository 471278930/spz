# 输入方式探测报告

# 输入方式探测报告

时间：2026-11-26 20:35:51
- 初始视图：items
- SendInput（当前实现）：点“召唤兽”后视图 = items（没有切换）
- SetCursorPos+mouse_event：失败 TypeError: SetCursorPos() takes exactly 1 argument (2 given)
- PostMessage：失败 error: (5, 'PostMessage', '拒绝访问。')

## 结论
- 游戏接受的输入方式：无


# 输入方式探测报告

时间：2026-11-26 20:42:55
- 初始视图：items
- 光标测试：失败 TypeError: SetCursorPos() takes exactly 1 argument (2 given)
- SendInput（当前实现）：点“召唤兽”后视图 = items（没有切换）
- SetCursorPos+mouse_event：失败 TypeError: SetCursorPos() takes exactly 1 argument (2 given)
- PostMessage：失败 error: (5, 'PostMessage', '拒绝访问。')

## 结论
- 游戏接受的输入方式：无


# 输入方式探测报告

时间：2026-11-26 20:50:37
- 初始视图：items
- 光标测试：SetCursorPos 返回 None，期望 (611, 272)，实际 (611, 272)
- SendInput（当前实现）：点“召唤兽”后视图 = summons（切换成功）
  - 同方式点回“物品”后视图 = items
- SetCursorPos+mouse_event：点“召唤兽”后视图 = summons（切换成功）
  - 同方式点回“物品”后视图 = items
- PostMessage：点“召唤兽”后视图 = items（没有切换）

## 结论
- 游戏接受的输入方式：SendInput（当前实现）, SetCursorPos+mouse_event


# 输入方式探测报告

时间：2026-11-26 20:59:07
- 初始视图：items
- 光标测试：SetCursorPos 返回 None，期望 (611, 272)，实际 (611, 272)
- SendInput（当前实现）：点“召唤兽”后视图 = items（没有切换）
- SetCursorPos+mouse_event：点“召唤兽”后视图 = items（没有切换）
- PostMessage：点“召唤兽”后视图 = items（没有切换）

## 结论
- 游戏接受的输入方式：无

