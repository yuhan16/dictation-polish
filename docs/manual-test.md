# 手动测试清单

每个系统都在三个应用里测试：**Codex**、**浏览器中的 ChatGPT**、**Claude 桌面应用**。Linux 上额外用 gnome-text-editor 做开发替身。

开始前：

```bash
dictation-polish doctor --interactive
```

所有项目应为 PASS（或有说明的 SKIP）。为了不花钱，可以先把 `backend` 设为 `dummy`（仅测试用）测界面，再换回 `openai` 测一遍整框和选区。

## 准备（每个系统一次）

- [ ] Windows：`python scripts\proto_focus_free_windows.py`，记录变体 A 是否可用；不行再试 `--subclass`（变体 B）。
- [ ] macOS：`python scripts/proto_focus_free_macos.py`，记录面板点击后前台应用是否不变。
- [ ] macOS：第一次运行时授予「辅助功能」权限并重启程序；授权前点按钮应显示「No permission」。
- [ ] macOS：在 Chrome 里按 Cmd+Option+J，触发润色而不是打开控制台。
- [ ] `dictation-polish run`，按钮出现在屏幕右下角，可以拖动；重启后位置保持。

## 每个应用

| # | 步骤 | 预期 | Codex | ChatGPT | Claude |
|---|---|---|---|---|---|
| 1 | 听写一段，不选中，点按钮 | 整个文本框被替换；按钮闪 ✓ | | | |
| 2 | 只选中中间一句，按热键 | 只有选中部分被替换 | | | |
| 3 | 点按钮后在「…」状态再点一次 | 显示「cancelled」，文字不变 | | | |
| 4 | 按热键后在「…」状态再按一次热键 | 同上 | | | |
| 5 | 点按钮后立刻切换到别的窗口 | 不粘贴；弹出结果窗口「window changed」 | | | |
| 6 | 点按钮后立刻在文本框里打字 | 不粘贴；弹出结果窗口「text changed」 | | | |
| 7 | 粘贴成功后按 Ctrl/Cmd+Z | 恢复原来的草稿 | | | |
| 8 | 润色一段长的、多要点的听写 | 结果是目标句 + 列表；**消息没有被发送出去** | | | |
| 9 | 润色前复制一段文字 X；润色后粘贴 | 粘贴出来的是 X（剪贴板已恢复） | | | |
| 10 | 润色期间复制一段文字 Y；结束后粘贴 | 粘贴出来的是 Y | | | |
| 11 | 空文本框里点按钮 | 按钮显示「nothing to polish」 | | | |

## 系统级

- [ ] `dictation-polish autostart on`，重启（或注销再登录）后按钮自动出现。
- [ ] `dictation-polish hide` / `show` / `stop` 都生效；`stop` 后再 `run` 可以重新启动。
- [ ] 右键菜单切换模型后，`config.toml` 中的 `backend` 和对应部分（`[openai]` 或 `[deepseek]`）的 `model` 被更新，注释保留。
- [ ] 按住热键约一秒再松开，正常润色，不会显示「Cancelled」。
- [ ] 选中一整行（三击，包括换行）后润色，下一行没有被接上来。
- [ ] Windows：按 Ctrl+Alt+Del 再返回，或锁屏再解锁，然后输入字母 j，不会触发润色；热键仍然有效。
- [ ] Windows：把按钮拖到外接显示器，拔掉显示器后运行 `dictation-polish show`（或重启程序），按钮回到主屏幕。
- [ ] macOS：切换到法语（AZERTY）键盘布局，不选中文字点按钮，整个文本框被润色，前台应用没有退出。测试前先保存其他内容。
- [ ] Windows：右键菜单是圆角自绘样式；点击其他应用或桌面时关闭；打开和关闭菜单后，文本框仍有焦点，可以直接打字。
- [ ] 没有任何 key 时启动，设置窗口自动打开。粘贴错误的 key 会被拒绝；粘贴正确的 key 后，不重启就能润色。
- [ ] 设置窗口：能用 Ctrl/Cmd+V 粘贴 key；文字清晰、没有被截断；改热键后新热键立即生效；开关「Start at login」后重新登录确认。
- [ ] 设置窗口已打开时再点「Settings…」，原来的窗口回到最前面。
- [ ] 后端出错时（例如临时断网），按钮显示简短的错误；右键菜单里有「Last: …」。
- [ ] 日志文件中每次润色一行，不含文字内容。

## 记录

| 系统 | 日期 | 结果 / 问题 |
|---|---|---|
| | | |
