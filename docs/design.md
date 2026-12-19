# dictation-polish：设计文档

状态：2026-12-12。最初的英文草稿写于 my-skills 中的设计讨论结束时，本文是它的中文版，并补充了实现过程中做出的决定和之后的调整（标注为「实现说明」），例如正式使用的后端改为 OpenAI。它取代 `skills/voice-to-prompt` 中的 Windows/Codex 工具。

## 1. 背景

打字写提示词很慢，所以我在 Windows 和 macOS 上用 Codex、ChatGPT、Claude 应用等工具时，经常用听写输入提示词。听写出来的文字又长又乱：有口头禅、重复、自我纠正（"周三，不对，周四"）、想法顺序混乱，偶尔还有听错的词。强一些的 agent 通常能应付这些。但整理后的版本仍然有两点好处：长段听写在发送前更容易让我检查；agent 拿到的请求也更清楚。

现有的 `voice-to-prompt` skill 只能在 Windows 上、只能在 Codex 里做这件事。它用 Codex 专用的选择器遍历 Codex 的无障碍树来找到输入框，在输入框上方放一个悬浮按钮，每次润色都运行一次 `codex exec`。它能用，但容易坏，依赖 Codex 的内部结构，速度慢（每次润色都要启动 agent CLI），而且有大约 1000 行代码。

## 2. 目标与非目标

**目标**
- 一个操作就能润色当前正在听写的文本框里的文字，适用于任何 GUI 应用。
- 结果原地替换原文。Ctrl/Cmd+Z 可以恢复草稿。
- 足够快，每条提示词都愿意用（目标：一般长度的听写约 1–3 秒出结果）。
- 绝不丢失或损坏我的文字。拿不准时，显示结果而不是粘贴。
- 支持 **Windows 和 macOS**（我听写的地方）以及 **Linux X11**（我开发的地方）。
- 改动最小：只做清理，不做重新解读。

**非目标（v1）**
- 语音转文字。听写由操作系统或应用负责，本工具只润色文字。
- 终端和代码编辑器（这些地方不用听写）。VS Code 的代码编辑区和终端不需要支持。
- Wayland。那里不允许全局热键和模拟按键。以后可能的退路：把 `dictation-polish trigger` 绑定到桌面快捷键（见 11 节）。
- 提示词工程：添加角色、模板或要求。
- 恢复非文本的剪贴板内容（图片、文件）。
- 与特定应用的任何集成（Codex、Claude、VS Code 插件）。

## 3. 使用流程

1. 在文本框里听写。
2. 可选：选中其中一部分文字。
3. 点击悬浮的 **Polish** 按钮，或按热键（Windows/Linux 默认 Ctrl+Alt+J，macOS 默认 Cmd+Option+J）。
4. 按钮显示忙碌状态。再次点击按钮或再按一次热键即可取消。
5. 润色结果替换选中的文字；如果没有选中，则替换整个文本框的内容。
6. 在应用里按 Ctrl/Cmd+Z 撤销替换。
7. 如果润色期间发生了变化（别的窗口到了前台、文字被编辑、选区丢失），不粘贴任何东西，而是弹出结果窗口，显示润色后的文字和「复制」按钮。

右键按钮打开菜单：模型、复制上次原文、复制上次结果、隐藏按钮、退出。

工具在登录时自动启动，常驻后台。没有触发词。

## 4. 架构

```
            ┌──────────────┐     ┌──────────────┐
 热键  ───►│              │     │   backends   │  openai / deepseek（正式）；codex-cli / claude-cli / dummy（仅测试）
 按钮  ───►│  controller  │────►│ polish(text, │
            │ （润色流程）  │     │  cancel)     │
            │              │     └──────────────┘
            │              │     ┌──────────────┐
            │              │────►│   platform   │  按键、剪贴板、前台窗口、
            └──────┬───────┘     │  （每个系统） │  不抢焦点的窗口设置、自启动
                   │             └──────────────┘
                   ▼
            ┌──────────────┐
            │      ui      │  悬浮按钮、菜单、结果窗口
            │ (Tk / AppKit)│
            └──────────────┘
```

- **core/cycle.py**：润色流程本身，纯逻辑。只依赖 `Platform` 和 `Backend` 两个接口，因此可以在任何系统上用假对象测试。
- **backends/**：每个后端一次模型调用，接口是 `polish(text: str, cancel: Event) -> str`。
- **platform/**：`windows.py`、`macos.py`、`linux_x11.py`，外加公共部分 `base.py`。每个都很小，主要用 `ctypes`、`python-xlib` 或 `pyobjc`。
- **ui/**：Windows 和 Linux 用 Tk。macOS 用 AppKit（pyobjc），因为 Tk 做不出点击时不激活自身应用的窗口（见 6.3）。
- **prompt/**：用 `polish.md` + 术语表 + 草稿构造请求，并清理模型输出。

### 线程

- UI 事件循环运行在主线程（macOS 必须如此，其他系统也是好习惯）。
- 热键监听（`pynput`）运行在自己的线程上，只负责给 controller 发事件。
- 每次润色流程运行在一个工作线程上。模型调用可以通过 `threading.Event` 取消。网络调用有超时，CLI 后端会杀掉子进程（连同它启动的子进程）。
- 必须在 UI 线程上执行的剪贴板操作（Tk 剪贴板）通过 `call_in_main(fn)` 辅助函数完成，它会阻塞工作线程直到完成。
- 同一时间只有一个流程。忙碌时再次触发即为取消。

## 5. 润色流程

```
触发（点击按钮或热键）
 ├─ 如果忙碌：取消当前流程，返回
 ├─ 等待 Ctrl/Alt/Shift/Cmd 物理松开（超时 1 秒）
 ├─ 记下前台窗口 W
 ├─ 保存剪贴板文本 C0（只保存文本）
 ├─ 读取：
 │   ├─ 剪贴板 := 唯一标记 M
 │   ├─ 发送 Copy；最多等约 300 ms，直到剪贴板 != M
 │   │    变了   → 模式 = SELECTION，草稿 = 剪贴板
 │   │    没变   → 发送 SelectAll、Copy；最多等约 1 秒
 │   │                 变了   → 模式 = ALL，草稿 = 剪贴板
 │   │                 没变   → 恢复 C0，提示「nothing to polish」，结束
 ├─ 检查草稿：非空白，长度 ≤ max_chars（默认 8000）
 ├─ 恢复 C0（模型运行期间剪贴板归我使用）
 ├─ 润色：在工作线程上（可取消，超时约 30 秒）
 ├─ 检查结果（见 8.4）；可疑 → 结果窗口，结束
 ├─ 结果与草稿完全相同 → 按钮显示「already clean」，不粘贴，结束
 ├─ 写入前检查：
 │   ├─ 前台窗口仍是 W？
 │   ├─ 重新保存剪贴板 C1（润色期间我可能复制了别的东西）
 │   ├─ 剪贴板 := M；用同一模式重新读取（SELECTION：Copy；ALL：SelectAll、Copy）
 │   └─ 重新读到的文字 == 草稿？
 │        任一为否 → 恢复 C1，显示结果窗口，结束
 ├─ 写入：
 │   ├─ 剪贴板 := 结果
 │   ├─ 发送 Paste
 │   └─ 约 400 ms 后：如果剪贴板仍是结果，恢复 C1
 └─ 记下 (草稿, 结果)，供「复制上次原文 / 结果」使用
```

说明：
- **Copy、SelectAll、Paste** 在 Windows/Linux 上是 Ctrl+C/A/V，在 macOS 上是 Cmd+C/A/V。
- **等待修饰键松开**很重要：如果 Ctrl+Alt+J 的 Alt 还按着，模拟的 Ctrl+A 会变成 Ctrl+Alt+A。
- **标记**用来区分「没有选区」和「剪贴板里本来就是这段文字」。永远不要和旧剪贴板内容比较。
- **选区模式的检查**：如果我在润色期间点进了文本框，选区就没了。重新读取时 Copy 不会改变标记，检查失败，弹出结果窗口。这是安全的结果。
- **不用 Esc 取消。** Esc 也会传到应用里，在 agent 应用中可能打断正在运行的 agent。只用按钮或热键取消。
- **剪贴板历史**（Win+V、macOS 剪贴板管理器）会记录草稿和结果。已在 README 中说明。
- **提前恢复 C0**（在模型调用之前）意味着等待期间我复制的内容不会被旧值覆盖。实现说明：写入前检查时会重新保存一次剪贴板（C1），所以最后恢复的是我在等待期间复制的内容。
- 实现说明：非文本剪贴板（例如图片）无法恢复，流程结束后剪贴板被清空，而不是留下标记。

## 6. 平台层

### 6.1 接口

```python
class Platform(Protocol):
    def send_copy(self) -> None: ...
    def send_select_all(self) -> None: ...
    def send_paste(self) -> None: ...
    def modifiers_released(self, timeout: float) -> bool: ...
    def foreground_window(self) -> Hashable: ...          # 用于「是否同一窗口」检查的不透明 id
    def clipboard_get_text(self) -> str | None: ...
    def clipboard_set_text(self, text: str) -> None: ...
```

实现说明：上面是润色流程（`core/cycle.py`）需要的全部接口。另外两项不在接口里：`make_focus_free(window)` 是各平台类的方法，只由 UI 调用；自启动是各平台模块里的函数 `autostart(enable)`，只由 `dictation-polish autostart on|off` 调用。

热键在 Windows 和 Linux 上用 `pynput` 监听，在 macOS 上用 Carbon 的 `RegisterEventHotKey`。剪贴板文本在 Windows/Linux 上用 Tk 的剪贴板，在 macOS 上用 `NSPasteboard`。

实现说明：
- **macOS 不用 pynput**（2026-12-19）：它的监听器在后台线程读取键盘布局（`TISGetInputSourceProperty`），在运行 AppKit 事件循环的进程里可能崩溃。`RegisterEventHotKey` 不需要「输入监控」权限，还会拦住按键（否则 Cmd+Option+J 会在 Chrome 里打开控制台）。按键用 Quartz 事件发送，按美式键盘的键位编号。
- **模拟按键**：Windows 用 `pynput`，macOS 用 Quartz。Linux 直接用 python-xlib 的 XTest 扩展，按键盘自己的 keycode 发送。原因：pynput 的 X11 控制器发送按键时会改写键盘映射，GTK4 应用（如 gnome-text-editor）会丢弃这些事件；直接 XTest 在 Tk、GTK3、GTK4 中都能用（已在开发机上验证）。
- **热键匹配**：不用 `pynput.GlobalHotKeys`。它按字符匹配，而按住修饰键时字符会变：Windows 上 Ctrl+J 报告为 `'\n'`，macOS 上 Option+J 报告为 `'∆'`。我们自己的 `HotkeyListener` 用虚拟键码识别字母和数字，并要求按下的修饰键集合与配置完全一致（多按 Shift 不会触发）。
- **修饰键检测**：每个系统直接查询物理按键状态（Linux：`XQueryKeymap`；Windows：`GetAsyncKeyState`；macOS：`CGEventSourceFlagsState`）。

### 6.2 各系统说明

| | Windows | macOS | Linux X11（开发） |
|---|---|---|---|
| 热键 | `pynput` 监听 + 自己的匹配（以后可改用 `RegisterHotKey`，它还能阻止按键传到应用） | Carbon `RegisterEventHotKey`（不需要权限） | `pynput` |
| 发送按键 | `pynput` | Quartz `CGEventPost`（需要「辅助功能」权限；没有时按钮显示「No permission」） | python-xlib XTest |
| 前台窗口 | `GetForegroundWindow`（ctypes） | `NSWorkspace.frontmostApplication` 的 pid | `_NET_ACTIVE_WINDOW`（python-xlib） |
| 不抢焦点的按钮 | Tk `overrideredirect` + 置顶 + 通过 `SetWindowLongPtrW` 设置 `WS_EX_NOACTIVATE \| WS_EX_TOOLWINDOW` | AppKit 非激活 `NSPanel`，accessory 激活策略（无 Dock 图标） | Tk `overrideredirect` + 置顶，从不调用 `focus_set`；另外用 python-xlib 设置 `WM_HINTS.input = False` |
| 自启动 | 实现说明：用 `HKCU\...\CurrentVersion\Run` 注册表项（效果等同启动文件夹快捷方式，但不需要 COM 来写 .lnk） | `~/Library/LaunchAgents` 中的 LaunchAgent plist | `~/.config/autostart` 中的 `.desktop` 文件 |
| 无控制台窗口 | `dictation-polishw`（gui-scripts 入口，`pythonw`） | 不适用 | 不适用 |

### 6.3 需要先做原型验证的风险

1. **每个系统上不抢焦点的按钮。** 这是按钮流程的核心。如果某个系统上做不到，退路：该系统只用热键。
   - Linux（GNOME/X11）：已验证。点击按钮后测试窗口仍在前台，流程正常粘贴。
   - Windows：`scripts/proto_focus_free_windows.py`，有两种变体（只设扩展样式；再加上对 `WM_MOUSEACTIVATE` 返回 `MA_NOACTIVATE`）。
   - macOS：`scripts/proto_focus_free_macos.py`（非激活 `NSPanel`）。
2. **macOS 用 AppKit 写 UI。** 在一个进程里同时跑 Tk 和 Cocoa 事件循环不可靠，所以 macOS 有自己的小 `ui/macos_ui.py`（面板按钮、菜单、结果窗口），完全不用 Tk。controller 和 core 共用。
3. **时序。** 有些应用（Electron、浏览器）在模拟按键和读取剪贴板之间需要短暂延迟。延迟值放在配置里，有合理的默认值。

## 7. UI

**悬浮按钮**
- 小药丸形（「Polish」），始终置顶，从不获取焦点，可拖动。位置按屏幕布局保存在配置中（实现说明：`[ui].button_position`，键是 `"宽x高"`）。
- 状态（图标 + 短文字）：空闲「✦ Polish」（绿）→ 忙碌「◌ Polishing…」（深灰色，图标转动；点击 = 取消）→ 短暂显示结果，然后回到空闲：「✓ Done」（绿）；「– Already clean / Cancelled / No text / Too long / Keys held / Not pasted」（浅灰）；「✕ 简短错误」（红）。
- **固定宽度**（2026-12-12 决定）：按钮宽度在启动时按所有可能出现的短文字中最宽的一个算好（`controller.BUTTON_TEXTS`），之后不再变化。常见设计系统（Material、Primer 的 loading 按钮）都避免按钮在状态变化时改变大小：大小跳动会分散注意力，也会移动「再点一次取消」的位置。代价是空闲时「Polish」两边留白多一些。
- **简短错误**：错误在按钮上只显示几个词（`controller.short_error`）：No API key、Bad API key、No quota、Timed out、Rate limited、Offline、Bad model、Not installed、Failed。完整信息在右键菜单的「Last: …」一行和日志里。
- 配色方案（2026-12-12 选定方案 B「忙碌状态醒目」）：空闲 `#15803d`、悬停 `#166534`、按下 `#14532d`；忙碌 `#334155`，悬停 `#1e293b`；完成 `#15803d`；中性提示 `#64748b`；错误 `#b91c1c`。忙碌时换成和空闲完全不同的颜色，一眼就能看出「正在润色，点击可取消」，不会和「可以点」混淆。当时还比较过：A 全部用绿色系、C 偏蓝的翠绿、D 平时只有绿色描边。
- 尺寸（96 dpi 下的像素，按屏幕 DPI 放大；字号单位是磅）：按钮高 34 px、圆角 10 px、文字 12 磅粗体、图标 16 px，宽度按文字算出（当前约 156 px）；菜单文字 11 磅，标题和「Last:」一行 10 磅，行高约 30 px，图标 16 px。都在 `ui/tk_ui.py` 的 `SIZES` 里。
- 图标（`ui/icons.py`）：火花、转圈、勾、叉、减号、复制、文件夹、隐藏、电源。用代码画在 24 单位的网格上（与常见线条图标集相同，线宽 2），按每个像素到图形的距离算覆盖率，得到平滑边缘，再与按钮或菜单的底色混合成小图片。不需要图片文件，也不需要新包；Tk 自己画的线在 X11 和 Windows 上没有抗锯齿，所以不用它。
- 实现说明（外观）：绿色圆角矩形，悬停和按下时颜色加深。所有颜色集中在 `ui/tk_ui.py` 的 `THEME` 里；每种状态下白字与底色的对比度都至少 4.5:1（WCAG AA，正文字号），有测试检查。参考：Tailwind 的 green-700/800/900；常见设计系统的做法是悬停稍深、按下更深，并且不只靠颜色表达状态（所以每个状态也有文字）。
  - Tk 的窗口不能有透明像素，圆角是把窗口本身裁成圆角形状：Linux 用 X11 Shape 扩展（python-xlib，要裁 Tk 外层的包装窗口），Windows 用 `SetWindowRgn`，macOS 以后用 AppKit 的圆角面板。裁剪是 1 位的，圆角边缘没有抗锯齿，9 px 半径下基本看不出来。
  - uv 管理的 Python（Linux）里的 Tk 9 没有编译 Xft，只能用老式 X11 字体，画不出 ✓ ✕ …，会显示乱码。检测到这种情况时（`tk::pkgconfig get fontsystem` 为 `x11`），按钮文字去掉这些符号；图标本来就是画出来的，不受影响。系统 Python 的 Tk 8.6 有 Xft，字体更平滑（Noto Sans）。
- 右键菜单（实现说明：Windows 和 Linux 上是自己画的圆角弹出菜单，每项前有图标，当前模型一行用浅绿色底和绿色勾标出，因为 Tk 的原生菜单在 X11 上是老式 Motif 风格，在 Windows 上是经典 Win32 风格，都很旧；macOS 用系统原生的 `NSMenu`）：模型（单选列表）、复制上次原文、复制上次结果、打开日志文件夹、隐藏按钮（热键仍可用；用 `dictation-polish show` 恢复）、退出。实现说明：模型按服务商分组：OpenAI（gpt-6.2-sol、gpt-6.3-astra）和 DeepSeek（deepseek-flash），各自加上配置中的模型；选择后改写 `config.toml` 中的 `backend` 和对应部分的 `model`；如果配置里设置了测试后端，它也显示在列表顶部。如果上次出错，菜单里还会显示一行「Last: <错误信息>」。
- 菜单位置（`tk_ui.place_menu`）：贴着按钮弹出，方向取决于按钮在**所在显示器**上的位置，共四种：按钮在下半部分 → 菜单在按钮上方，上半部分 → 下方；按钮在右半部分 → 菜单右边与按钮右边对齐、向左展开，左半部分 → 左边对齐、向右展开。选定的一侧放不下就换到另一侧，最后保证整个菜单在这台显示器内（留 8 px 边距）。实现说明：多显示器时 X11 只有一个横跨所有显示器的大屏幕（开发机是 8000×5120，主显示器 5120×2880），Tk 只知道这个大屏幕，所以显示器范围要另外查：Linux 用 RandR 的显示器列表，Windows 用 `MonitorFromPoint` + `GetMonitorInfoW` 的工作区（不含任务栏）。macOS 的原生菜单由系统保持在屏幕内。
- 自绘菜单和原生菜单一样，点击菜单外任何地方都会关闭它。Linux 上靠全局指针抓取（global grab）；Windows 上 Tk 的抓取收不到其他应用里的点击，所以改为每 30 ms 查询一次鼠标键的物理状态。它从不获取键盘焦点（文本框必须保持焦点），所以 Esc 不能关闭它。万一出问题，一分钟后自动关闭，不会一直占着抓取。
- 没有托盘图标。托盘是最不可移植的部分（GNOME 需要 AppIndicator 扩展，`pystray` 需要额外的系统库），而按钮已经承担了状态和菜单。

**结果窗口**
- 普通窗口，可以获取焦点（此时不会再粘贴任何东西）。
- 显示弹出的原因（「window changed」「text changed」「result looked suspicious」），只读文本框中的润色结果，以及按钮：Copy、Copy original、Close。

**设置窗口**（2026-12-19，`ui/settings_window.py`）
- 一个窗口，左侧是分区（参考 Notion）：API keys、Models、General。以后新增设置只需要加一个分区。
- 三个系统共用一份 Tk 代码，以独立进程运行（`dictation-polish settings`）。macOS 只有悬浮按钮必须用 AppKit（点击时不能抢焦点），普通窗口没有这个限制；放在独立进程里，Tk 就不会和 AppKit 的事件循环冲突。
- 窗口、命令行和右键菜单都只通过 `settings.py` 修改设置，所以行为一致。每次修改后通过本地 socket 发送 `reload`，正在运行的程序立即重新读取配置、`.env` 和热键。
- API key：先测试再保存，测试失败不覆盖原来的 key（可以选「Save anyway」）；只显示最后四位；没有 key 时显示「No key」和输入框。key 来自系统环境变量时只能测试，不能修改，因为环境变量优先。当前服务商没有 key 时，保存另一家的 key 会自动切换过去。
- 模型：内置模型（gpt-6.2-sol、gpt-6.3-astra、deepseek-flash）只能隐藏，添加的模型可以删除；正在使用的不能隐藏或删除。列表存在 `config.toml` 各服务商部分的 `extra_models` 和 `hidden_models`。添加前用一次很小的请求测试；不接受 `reasoning_effort` 的旧模型会自动去掉这个参数重试。
- 开关和模型选择立即生效，只有 API key、热键和添加模型需要按按钮。
- 还没有任何 key 时，程序启动后自动打开这个窗口；右键菜单里没有 key 的服务商显示「Add API key…」。
- 从程序启动子进程时，会先去掉来自 `.env` 的变量（`config.child_env`），否则子进程会把它们当成系统环境变量。

**提示**：「nothing to polish」和错误只在按钮上短暂改变文字，v1 不使用系统通知。实现说明：错误在按钮上显示约 5 秒（截断到 48 个字符），完整信息写入日志和右键菜单。

## 8. 模型后端

### 8.1 接口

```python
class Backend(Protocol):
    name: str
    def polish(self, text: str, cancel: threading.Event) -> str: ...
```

### 8.2 后端

| 后端 | 方式 | 优点 | 缺点 |
|---|---|---|---|
| `openai`（默认） | 一次 OpenAI Chat Completions 请求，默认 `gpt-6.2-sol`，`reasoning_effort = "low"` | 快（实测中位数约 2 秒）；API 稳定 | 需要 API key，按用量计费（几百个 token 的费用很小） |
| `deepseek` | 与 `openai` 相同的请求，默认 `deepseek-flash`，`reasoning_effort = "none"` | 便宜；同一套代码 | 需要 API key；速度和质量还没有实测 |
| `codex-cli`（仅测试） | `codex exec`，使用 ChatGPT 登录：只读沙箱、临时工作目录、低推理强度、草稿通过 stdin 传入、移除 API key 环境变量 | 不额外花钱 | 每次调用都要启动 agent：慢 |
| `claude-cli`（仅测试） | `claude -p`，使用 Claude 登录，小模型，禁用工具，提示通过 stdin 传入，移除 API key 环境变量 | 不额外花钱 | 同样有启动开销 |
| `dummy`（仅测试） | 不调用模型，只删掉几个口头禅，延迟约 1 秒 | 离线试用 UI 和流程 | 不是真的润色 |

实现说明：
- **正式使用的是 `openai` 和 `deepseek`**（后者 2026-12-19 加入）。 我没有 Anthropic API key，所以最初设计的 `anthropic` 后端（以及 `anthropic` SDK 依赖）已删除。`codex-cli` 和 `claude-cli` 暂时保留，只用于测试对比（`polish --backend`、`bench`），不出现在按钮菜单里；以后确认不需要就删掉。`dummy` 用于离线测试界面。
- 不发送 temperature，输出风格完全由 `polish.md` 控制。
- **openai** 用标准库 `urllib` 调用 Chat Completions（`/v1/chat/completions`，`max_completion_tokens`，不设 temperature）。`base_url` 可配置。`reasoning_effort` 非空时才发送（gpt-5 及以后的推理模型需要它来保持速度；gpt-4.1 等旧模型不接受）。
  - 默认模型的选择（2026-12-12，`samples/` 中 7 条样本，均为 low）：
    - gpt-6.2-sol 中位数 1.9–2.1 秒，最好地保留了说话人的语气和保留语（「I think we should」「我想做」「我还不确定」）。**选为默认。**
    - gpt-6.1-terra 2.3 秒，质量接近；唯一不给路径加反引号的。
    - gpt-6.2-astra 2.7 秒，最慢，还加了说话人没说的「in this order」。
    - gpt-5.6-luna 1.65 秒，但中文长样本丢掉了第一人称（「我想做一个」→「做一个」）。
    - gpt-6.3-astra（2026-12-14 补测，17 条草稿，同样 low）：比 gpt-6.2-sol 慢约 0.25 秒，但更忠实于原意：保留了 gpt-6.2-sol 常丢掉的步骤（「only after that restart the server」）、保留语（「maybe」「I'm not sure」）和问句。两者共同的问题来自提示词：长草稿开头会加一句说话人没说的「Fix these issues…」（2026-12-19 已改提示词，见第 9 节），「I want you to…」会变成祈使句。
    - 更早的 4 条样本测试：gpt-5.4-mini 把 `src slash api slash upload dot py` 弄错或丢掉一段路径；gpt-5.4-nano 丢掉「不确定」的语气；gpt-4.1-mini 把 naming 翻译成「命名」。
  - **推理强度**：gpt-6.2-sol 最低只支持 `low`（`none`、`minimal` 返回 400）。`medium` 慢约 0.3 秒，而且改写更多（调换句子顺序、删掉「帮我看一下登录页面」、加上原文没有的「现在」「Next」）。润色是轻任务，多推理只会让模型更想「改进」原话，所以用 `low`。
  - 已知的小问题：模型有时会给路径和标识符加反引号（Markdown 行内代码；gpt-6.1-terra 不加）。gpt-5.6-luna 偶尔会丢掉「not sure about that one」这类补充语气，gpt-6.2-sol 在测试中没有出现。
- **deepseek** 是 `OpenAIBackend` 的子类，只有地址、key 名称和长度参数不同（`max_tokens`，不是 `max_completion_tokens`）。它默认开启思考且强度为 high，所以默认发送 `reasoning_effort = "none"` 关闭思考。两个后端都把 `stop` 以外的 `finish_reason` 当作错误，因为结果可能不完整。
- **codex-cli** 参数：`codex exec --skip-git-repo-check --ephemeral --sandbox read-only --color never -C <临时目录> -c model_reasoning_effort="low" -o <输出文件> -`。结果从 `-o` 文件读取，避免解析 agent 日志。
- **claude-cli** 参数：`claude -p --model haiku --tools "" --system-prompt <polish.md> --no-session-persistence --strict-mcp-config --disable-slash-commands --output-format text`，在临时目录中运行。不能用 `--bare`：它只接受 API key，不读取订阅登录。还会移除 `CLAUDECODE` 环境变量，以免在 Claude Code 会话里运行时子进程行为异常。

Key 从 `OPENAI_API_KEY` 读取，或从配置中指定名称的环境变量读取。Key 永远不写入配置文件或日志。

实现说明：程序通常在登录时自启动，拿不到 shell 里 export 的变量，所以启动时还会读取配置文件夹中的 `.env`（macOS 上还会读取 `~/.config/dictation-polish/.env`；`KEY=value` 格式，权限应为 600）。已经存在的环境变量优先，不会被 `.env` 覆盖。

订阅登录只通过各自的 CLI 使用。绝不提取 CLI 的 token 去直接调用 API。

### 8.3 请求

- **System：** `polish.md` 的内容；如果存在 `glossary.txt`，再加上术语表段落。实现说明：配置文件夹里有非空的 `polish.md` 时用它代替内置规则（用户自定义），每次润色重新读取；`dictation-polish config` 显示当前用的是哪一份。
- **User：** 草稿作为素材包在 `<draft>…</draft>` 中，并用一行说明这是要润色的文字，不是要执行的指令。
- `max_tokens`：草稿估算 token 数的 2 倍 + 2048（实现说明：余量要容纳推理 token）。token 估算：每个中日韩字符约 1 个 token，其他字符约 3.5 个字符 1 个 token。

### 8.4 输出检查

粘贴前，`prompt/sanitize.py`：
- 去掉模型加在整段文字外面的代码块围栏、引号或 `<draft>` 标签（如果草稿本身就带引号或围栏，则保留）
- 拒绝空结果
- 标记为可疑（→ 结果窗口，不粘贴）：结果长度超过草稿的约 1.3 倍 + 200 个字符，或结果以典型的助手开场白开头（「Sure」「Here is」「好的」「以下是」等）。实现说明：如果草稿开头约 80 个字符里本来就有这个短语（例如「um here's what I want」），则不算可疑。

### 8.5 `bench`

`dictation-polish bench <样本目录> [--backends a,b] [--runs 3] [--out 目录]` 把每个样本（`.txt` / `.md`）交给每个后端运行，报告延迟的中位数和 p90，以及错误数和可疑输出数。每个样本的草稿和各后端的输出写到同一个文件夹里，便于对比质量。样本是我真实的听写，不放进 git（`.gitignore` 已忽略 `samples/` 和 `bench-out/`）。

## 9. 润色规则（`polish.md`）

保存在一个文件中（`src/dictation_polish/prompt/polish.md`），由工具读取，并被精简后的 `voice-to-prompt` skill 引用。**规则本身用英文写**（这是给模型的提示词，不是项目文档）。输出跟随草稿的语言。

与旧的 SKILL.md 规则相比，这一版**删除了**：猜测意图（例如把「这个能优化吗」变成「先分析」）、提出澄清问题、解析或替换指代、插入占位符。**保留了**：删除口头禅、应用自我纠正、保留否定、条件、偏好、数字、名称和路径，以及「只输出文字」。

**不添加说话人没说的内容**（2026-12-19）：原规则要求长草稿以一句目标开头，说话人没说目标时模型就会自己编一句。现在只有说话人说了目标或主题才写开头句，并明确禁止猜测请求、修改办法、原因等。用 112 条虚构草稿、两个 GPT 模型对比：长草稿中编造的开头从 112 个输出里的 20 个降到 2 个，列表的使用和长度基本不变。

规则全文见 `polish.md`；两个示例也放在文件末尾，并作为测试用例（`tests/test_prompt.py` 检查它们能通过输出检查）：

> 草稿：嗯，写个邮件催一下那个报价，周三前给我，啊不对，周四下班前。客气点，别说我们着急。
>
> 润色：写一封客气的邮件催一下报价，请对方周四下班前给我。别提我们着急。

> 草稿：ok so I want you to look at the config loader, the config loader in the settings module, and um I think it reads the file twice, maybe, not sure, and also if you have time can you add a test for the empty file case, oh and don't change the public API
>
> 润色：Look at the config loader in the settings module. I think it might read the file twice, but I'm not sure.
> - If you have time, add a test for the empty-file case.
> - Don't change the public API.

### 术语表

配置文件夹中可选的 `glossary.txt`：每行一个术语，也可以写 `听错的词 -> 正确的词`，用于经常被听错的词（`clawed -> Claude`、`pie test -> pytest`）。`#` 之后是注释。它作为「优先使用的术语」列表加入 system prompt。每次润色都会重新读取，修改后立即生效。

## 10. 配置

配置文件夹中的 `config.toml`：`%APPDATA%\dictation-polish\`（Windows）、`~/Library/Application Support/dictation-polish/`（macOS）、`~/.config/dictation-polish/`（Linux）。首次运行时用默认值创建。环境变量 `DICTATION_POLISH_HOME` 可以覆盖配置文件夹（测试和便携使用）。

```toml
backend = "openai"               # openai | deepseek；仅供测试：codex-cli | claude-cli | dummy
hotkey = "<ctrl>+<alt>+j"        # macOS 默认 "<cmd>+<alt>+j"
max_chars = 8000
timeout_s = 30

[openai]
model = "gpt-6.2-sol"
reasoning_effort = "low"         # low 对润色足够且最快；空 = 不发送（旧模型如 gpt-4.1）
api_key_env = "OPENAI_API_KEY"   # 也可以写在配置文件夹的 .env 里
base_url = "https://api.openai.com/v1"

[deepseek]
model = "deepseek-flash"         # 或 deepseek-v4-pro
reasoning_effort = "none"        # none = 关闭思考，最快；可选 low | high | max
api_key_env = "DEEPSEEK_API_KEY"
base_url = "https://api.deepseek.com"

# 以下两个后端仅供测试对比（dictation-polish polish --backend / bench）

[codex_cli]
command = "codex"
model = ""                       # 空 = codex 默认模型
reasoning_effort = "low"

[claude_cli]
command = "claude"
model = "haiku"

[ui]
show_button = true
button_position = {}             # 自动保存，按屏幕布局区分

[timing]                         # 毫秒；某个应用反应慢时调大
copy_wait = 300
select_all_copy_wait = 1000
paste_restore_delay = 400
key_delay = 30
modifier_release_timeout = 1000

[log]
level = "info"
include_text = false             # 除非开启，否则日志里不写草稿和结果文本
```

实现说明：从菜单切换模型、拖动按钮时，程序只改写 `config.toml` 中对应的那一行（`config.set_toml_value`），保留注释和其他内容；写入前会验证新文件能被正确解析。

## 11. 命令行

```
dictation-polish run            # 在后台启动（默认命令）；单实例。--foreground 不脱离终端，-v 同时输出日志
dictation-polish stop           # 停止正在运行的实例
dictation-polish show | hide    # 悬浮按钮的显示/隐藏
dictation-polish trigger        # 立即润色，等同于按热键（可绑定到桌面快捷键）
dictation-polish polish         # stdin → stdout，无 UI（用于测试规则和后端）；--backend、--model 临时覆盖
dictation-polish bench DIR      # 后端的延迟/质量对比
dictation-polish doctor         # 环境检查，见 12 节；--no-call、--interactive
dictation-polish autostart on|off
dictation-polish settings       # 打开设置窗口
dictation-polish config         # 当前设置的摘要；--all 打印全部生效的设置
                                # 子命令：set-api、remove-api、check-api、models、set-model、add-model、remove-model
```

单实例：配置文件夹中的锁文件，加上本地 socket（Windows 上是命名管道）。`stop`、`show`、`hide`、`trigger` 通过它发送命令。实现说明：用 `multiprocessing.connection`，认证密钥每次启动随机生成，保存在只有本用户可读的 `instance.key` 中。

实现说明：有两个入口。`dictation-polish` 是控制台程序，所有命令都能打印输出；`dictation-polishw` 是同一个入口的 GUI 版本（Windows 上不弹控制台窗口），自启动使用它。`run` 默认启动一个脱离终端的后台进程，等它能响应后返回；如果它启动失败，`run` 会报错并给出日志位置。

## 12. 诊断

由于 Windows 和 macOS 无法在开发机上测试，工具必须能在那些机器上自己解释问题。

**`doctor`** 运行并打印每项的通过/失败，以及失败时的提示：
- Python 版本和所需的包
- 配置文件可读；后端已配置；配置文件夹中有没有 `.env`；API key 环境变量存在（从不打印值）；测试后端的命令（`codex` / `claude`）能找到
- 一次测试润色调用及其耗时（`--no-call` 跳过）
- 热键可以注册
- macOS：辅助功能权限已授予（附带在系统设置中授权的路径）。剪贴板、端到端和按钮自检在 macOS 上还没有，用手动清单代替
- 剪贴板读写往返
- 端到端：在自己的测试文本框里放入示例草稿，用真实的按键和剪贴板跑完整流程（整框模式和选区模式各一次），检查结果已粘贴
- 不抢焦点的按钮（`--interactive`）：在测试文本框旁边放一个按钮，请我点击，检查文本框仍保持焦点并收到了结果

实现说明：自检只在自己的测试窗口处于前台时才发送模拟按键（每次发送前都检查），所以即使焦点被别的窗口夺走，也不会把按键发到其他应用里。

**日志文件**在配置文件夹的 `logs/` 下（滚动保存）。每次流程一行：触发来源、模式（selection/all）、草稿长度、后端、各阶段耗时、结果、错误信息；异常带完整 traceback。除非 `include_text = true`，否则不记录文本。

## 13. 测试

**自动测试（在 Linux 上运行，以后也在 Windows/macOS CI 上运行）**
- `FakePlatform`：模拟的文本框，有文字、选区、焦点和剪贴板，可以编排各种异常行为（复制很慢、流程中焦点切换、润色期间用户编辑）。
- `FakeBackend`：返回固定结果、休眠、抛出异常或等待取消。
- 流程场景：选区模式；整框模式；空文本框；草稿过长；窗口切换 → 结果窗口；文字被编辑 → 结果窗口；选区丢失 → 结果窗口；润色期间取消；后端错误；可疑输出；所有路径中剪贴板都被恢复；润色期间用户复制的内容不会被覆盖。
- 构造提示词和清理输出，包括 `polish.md` 中的示例。
- 配置默认值、加载和单行改写。
- 后端：用假的 `codex` / `claude` 可执行文件测试参数、环境变量清理、取消时杀进程；用假的 HTTP 响应测试 OpenAI 请求的内容（模型、推理强度、不发送 temperature）。
- 热键解析和匹配。

**手动检查清单**（`docs/manual-test.md`），每个系统都在 Codex、浏览器中的 ChatGPT 和 Claude 桌面应用里测试：
整框 · 仅选区 · 用按钮取消 · 用热键取消 · 润色期间切换窗口 · 润色期间编辑 · 用 Ctrl/Cmd+Z 撤销 · 多行结果不会触发发送 · 之后剪贴板被恢复 · 重启后自启动。

## 14. 仓库结构

```
dictation-polish/
  pyproject.toml
  README.md
  docs/
    design.md                  # 本文档
    manual-test.md
  scripts/
    proto_focus_free_windows.py
    proto_focus_free_macos.py
  src/dictation_polish/
    __main__.py
    cli.py
    config.py
    app.py                     # 后台程序：单实例、UI、热键、controller
    settings.py                # 设置的全部操作：key、模型、热键、自启动
    launch.py                  # 启动自己的另一个进程
    controller.py              # 把热键/按钮 → 流程 → UI 串起来
    logsetup.py
    instance.py                # 单实例 + 命令
    doctor.py
    selftest.py                # doctor 的 GUI 自检
    bench.py
    core/cycle.py
    prompt/polish.md
    prompt/build.py
    prompt/sanitize.py
    backends/{__init__,base,errors,openai,cli,dummy}.py
    platform/{__init__,base,windows,macos,linux_x11}.py
    ui/{__init__,theme,icons,tk_ui,macos_ui,settings_window}.py
  tests/
    fakes.py
    test_cycle.py
    test_prompt.py
    test_config.py
    test_backends.py
    test_hotkey.py
    test_instance.py
    test_settings.py
```

### 依赖

```toml
[project]
requires-python = ">=3.11"     # tomllib
dependencies = [
  "pynput>=1.7",
  "python-xlib; sys_platform == 'linux'",
  "pyobjc-framework-Cocoa; sys_platform == 'darwin'",
  "pyobjc-framework-Quartz; sys_platform == 'darwin'",
  "pyobjc-framework-ApplicationServices; sys_platform == 'darwin'",
]

[dependency-groups]
dev = ["pytest>=8"]

[project.scripts]
dictation-polish = "dictation_polish.cli:main"

[project.gui-scripts]
dictation-polishw = "dictation_polish.cli:main"
```

`tkinter` 随 Python 一起提供，包括 uv 管理的 Python 版本。两种运行方式都用独立虚拟环境：测试和开发时 `uv sync` + `uv run`（项目内 `.venv`，uv 管理的 Python 3.13）；稳定后 `uv tool install .`（uv 的工具目录，以后从 git 安装）。详见 README「安装」。

## 15. 里程碑

| # | 交付内容 | 在哪测试 | 状态 |
|---|---|---|---|
| M0 | 仓库骨架、pyproject、配置、CLI、单实例 | Linux | 完成 |
| M1 | `polish.md`、构造提示词、输出检查、后端、`polish`（stdin→stdout）、`bench` | Linux。已经可以通过管道使用 | 完成。2026-12-12 实测：`claude-cli`（haiku）中位数 3.2 秒，`codex-cli`（gpt-5.6-luna）8.4 秒，输出质量都合格；`openai`（gpt-6.2-sol，low）约 2 秒，选为默认（对比见 8.2）。`anthropic` 后端已删除（没有 Anthropic API） |
| M2 | `core/cycle.py` + 假对象 + 完整场景测试 | Linux | 完成 |
| M3 | Linux X11 平台 + Tk 按钮 + 热键 + 结果窗口：在 gedit 中端到端可用 | Linux（开发替身） | 完成：在自己的测试窗口和 gnome-text-editor（GTK4）中验证 |
| M4 | Windows 平台、不抢焦点的 Tk 按钮、自启动、`doctor`、日志 | **Windows，由我测试** | 2026-12-19 在 Windows 上可用；右键菜单改为自绘，待确认 |
| M5 | macOS 平台 + AppKit UI、`doctor` 中的权限检查、LaunchAgent | **macOS，由我测试** | 已写（2026-12-19），未在 Mac 上运行 |
| M6 | 术语表、菜单、README、手动检查清单；精简 my-skills 中的 `voice-to-prompt` | 全部 | 术语表、菜单（OpenAI 和 DeepSeek 模型）、README、清单已完成；`voice-to-prompt` 未改 |

尽早做不抢焦点按钮的原型（M3 期间，并为 Windows 和 macOS 各写一个我能在 M4/M5 之前运行的小脚本），因为按钮流程依赖它。

## 16. 之后对 my-skills 的修改

- `skills/voice-to-prompt`：删除七个 Windows/Codex 脚本和 SKILL.md 中的 Windows 部分。保留一个简短的 skill：润色规则（用于清理粘贴到聊天里的文字）和指向 dictation-polish 的说明。可能重命名。
- 更新 README.md、根目录的 requirements.txt，以及 AGENTS.md 中的触发词（「开启语音整理」「开启悬浮润色」）。

## 17. 待定的决定（已选默认值）

| 决定 | 默认值 | 何时重新考虑 |
|---|---|---|
| 默认后端 | `openai` + `gpt-6.2-sol` + `low`（实测质量最好，速度在目标内） | 在更多真实听写上跑完 `bench` 之后 |
| 保留 `codex-cli` / `claude-cli` | 保留，仅测试用 | 确认不再需要对比时删除 |
| 热键 | Ctrl+Alt+J / Cmd+Option+J | 与某个应用冲突时 |
| 长草稿的格式 | 列表；说话人说了目标或主题时才有开头句 | 如果我觉得列表没用；可加 `style = clean` 设置关闭 |
| Windows 热键用 `pynput` 还是 `RegisterHotKey` | `pynput` | 如果热键漏到应用里并触发了什么 |
| Windows 不抢焦点的实现 | 只设扩展样式 | 原型脚本显示需要处理 `WM_MOUSEACTIVATE` 时 |
| Wayland 支持 | 无 | 如果某台听写机器使用 Wayland |
| 恢复非文本剪贴板 | 否 | 如果丢失复制的图片变得烦人 |
