# Auto Computer

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%2F11%20(x64%20%2F%20ARM64)-0078D4.svg)](#)

**Auto Computer 让 AI 在 Windows 上替你跑完整个工作流程。** 把文件、表格、浏览器和桌面软件交给同一个 Agent。默认在后台处理，确实需要鼠标时才短暂借用前台，完成后交回。

支持 Codex、Antigravity 和兼容 stdio MCP 的客户端。安装器一起交付 Agent 操作指引、MCP 服务和命令行脚本。

[安装与更新](#给-ai-agent-的一键安装--更新指令) · [最小化使用浏览器](#最小化时使用日常浏览器) · [v1.6.1 与 v1.8.1 技术对比和实测](./docs/v1.8.1.md)

## 可以交给它的任务

| 场景 | 直接对 Agent 说 |
| :--- | :--- |
| 库存、订单与报价对账 | 「对照这两份库存表，按商品编号找出价格或数量不一致的行。」 |
| 批量整理本地资料 | 「在这个文件夹里找出已经核对的订单，批量更新 CSV 的状态，然后读回确认。」 |
| 从多页网页收集字段 | 「后台读取这几页商品，提取名称、价格和库存，整理成表格。」 |
| 处理已登录的网页 | 「在我已授权的浏览器标签页里找出待处理工单，汇总编号和状态。」 |
| 操作 Windows 软件 | 「打开 Obsidian，新建一条笔记，写入这段内容。」 |
| 把网页、文件和桌面串起来 | 「先从网页提取商品信息，和本地清单核对，再把核准过的字段填到桌面软件。」 |

## 从 v1.6.1 升到 v1.8.1 有什么变化

**最直观的变化是可以让已登录的浏览器保持最小化。** 在已打开的 Edge 或 Chrome 里[启用后台网页扩展](#最小化时使用日常浏览器)，可按站点授权，也可一次允许该配置下的所有普通网站。两个浏览器分别授权。

| 任务 | v1.6.1 | v1.8.1 |
| :--- | :--- | :--- |
| 在日常浏览器里查订单 | 通过 Playwright 扩展连接已登录页面 | 新增独立的后台扩展，通过 Native Messaging 连接本机，直接读写网页结构（DOM）。需要新页时在已有窗口里创建非活动标签 |
| 找到表单里的“订单号” | 主要用网页选择器定位 | 可按标签、角色和名称查找，支持同源内嵌页面。Playwright 通道还可按需读取可访问性树（ARIA） |
| 持续检查同一页 | 多次调用分别读取结果 | 可在空闲 45 秒内续用会话，同一视图只返回变化项。可记住已验证的只读字段 |
| 批量查多个商品 | 无头浏览器已能批量打开网址、关闭任务页 | 进一步跟踪任务打开的子页。后台扩展用完即可回收安全的自建页，保留原标签、草稿和用户接手的页面 |
| 读取桌面软件里的库存表 | 已支持 Windows UI 自动化（UIA）和常用控件操作 | 批量获取控件属性。软件支持时，可用 TextPattern 读正文、GridPattern 读单元格 |
| 识别没有控件的自绘界面 | 已用 Windows OCR 识别窗口文字 | 可只识别指定区域，按关键词和条数筛选，并复用识别引擎 |
| 操作旧版 Windows 软件 | 已有 MSAA 和 Win32 工具 | 桌面 MCP 可复用已验证的控件定位规则，读取唯一匹配项，或对受支持的原生输入框填写并回读 |
| 对账并保留完整报告 | 默认把差异明细传回 Agent | 可把完整明细留在本地，只返回摘要、样例和报告位置。XLSX 改为逐步解析，降低峰值内存 |

**同机复测**　两版报告都保留了 600 处 CSV 差异，逐项核对一致。启用精简返回后，传给 Agent 的 JSON 从 64,948 字节降至 1,297 字节，对账和写报告的中位耗时从 12.274 ms 增至 14.450 ms。字节数衡量返回量，实际 Token 用量取决于模型和上下文。

[查看技术细节、适用条件与复测方法](./docs/v1.8.1.md) · [发布说明](https://github.com/LXG1218/auto-computer/releases/tag/v1.8.1) · [源码差异](https://github.com/LXG1218/auto-computer/compare/v1.6.1...v1.8.1)

## 借用前台时是什么样

借用前台时，屏幕边缘亮起可点击穿透的极光，顶栏提示 Agent 正在操作。白色指针只有在点击时才显示浅蓝色圆圈，约 200 毫秒后淡出。按 `Esc` 可急停，坐标点击和拖动期间你接管鼠标也会停止操作。

![前台极光边框、顶部提醒和点击前后的白色指针](./docs/media/foreground-18.png)

图中极光、提示和指针由实际渲染器离屏生成。指针放大 4 倍展示，100% 缩放时约 20 × 24 像素。

## 给 AI Agent 的一键安装 / 更新指令

复制下面整段发给你正在用的 Agent。它会先检查电脑上已有的环境，再按你的选择安装、接入和验收。

```text
请帮我在 Windows 上安装或更新 https://github.com/LXG1218/auto-computer 的 Auto Computer，并验证我选择的宿主可以使用它。

1. 先检查，再安装
   - 先查当前 Agent、已有 Auto Computer 安装目录与 runtime.json，以及能用的 Python 3.10+、Node.js/npm 和 Edge 或 Chrome。复用已有且兼容的工具、版本和路径。已有安装优先沿用其 HomeDir、ToolsDir 和已配好的 Python 环境。
   - 缺少 Python、Node.js/npm 等通用依赖时，优先按我已有的存储偏好放在可写的 D: 或 E: 共享工具目录（如 E:\DevTools），供其他项目复用。未给过路径偏好时，问我是否把它们统一放在 D: 或 E: 的某个目录。没有合适的数据盘时，给出当前用户可写的位置，由我选定。使用官方来源，核对实际可执行路径和版本，让本次安装进程能找到它们。保留其他项目已有的环境和全局设置。
   - 默认只接入当前 Agent。发现本机还有其他可接入的 Agent 时，列出已发现的宿主，问我是否一起接入。如果还需要决定共享依赖路径，把这两个问题合并问一次。我已明确选择的路径或宿主直接沿用。

2. 按选定路径和宿主安装
   - 从官方仓库取得源码。已有干净的检出就快进更新，有本地修改时先保留原检出，再用独立的干净源码目录。没有 Git 时可下载官方 Release 的源码 ZIP。
   - 项目专用文件放在 Auto Computer 自己的目录。MCP 服务放在 <HomeDir>\mcp，Skill 和 MCP 注册项放在对应宿主支持的位置。Python 包放本项目的 .venv，Playwright CLI 放 <ToolsDir>\playwright。首次安装可用 -HomeDir 指定项目目录，默认是 %LOCALAPPDATA%\AutoComputer（已有 AUTO_COMPUTER_HOME 时优先使用）。-ToolsDir 可单独指定，默认是 HomeDir\tools。即使项目放在数据盘，宿主的 Skill 和 MCP 配置也按该宿主的目录规则写入。
   - 用 install.ps1 的 -Target codex、-Target antigravity 或 -Target generic 接入所选客户端。Codex 自动注册需要当前 PowerShell 能找到 codex CLI。仅在我同意同时接入 Codex 和 Antigravity 时使用 -Target all。通用客户端从 <HomeDir>\mcp-config.json 导入对应的两个 stdio MCP 条目，Skill 按该宿主支持的方式安装。多个宿主复用同一个 HomeDir。
   - 新机器装好共享的基础 Python 后，让安装器在项目目录创建 .venv。已有兼容且用于本项目的 Python 环境可以用 -PythonExe 复用，确需给该环境补包时加 -InstallPythonDeps。Node.js 和 npm 需能在当前 PowerShell 中找到。需要截图、按键等前台工具时，核对 WinApp 是否可用，并说明缺失的能力。
   - 升级时沿用原 HomeDir，保留我的 local-rules.md、本机软件和站点适配（adapters，含画像卡）、浏览器令牌（secrets）和登录配置（profiles）。只合并 Auto Computer 的 edge-devtools 和 windows-uia 注册项，保留其他 MCP、用户全局规则和网络代理设置。浏览器沿用已有扩展授权，不向 chrome-devtools 加 --autoConnect。
   - 同步项目发布的 SKILL.md 和 references 中的通用软件技巧。通用技巧按需查阅，遇到冲突以我的当前指令、本机规则和已验证的本机适配为准。如果我曾直接改过这些同名文件，更新前按宿主分别备份自定义内容，并告诉我备份位置。我的本机规则和适配继续保存在 HomeDir 的持久化位置。

3. 验证并把结果告诉我
   - 看安装器末尾的环境自检，重载所选宿主并核对它实际加载的 MCP 路径。升级时再验证一个本次版本新增的工具参数或功能。仅使用公开网页不需要配对。需要最小化操作日常浏览器时，按下文启用后台扩展，先征得我同意再登记本机连接。使用原 Playwright 通道且缺少授权时运行 pair-browser.cmd。保留已有配对，浏览器内的权限确认由我完成。
   - 列出实际安装或复用的 Python、Node.js、项目 HomeDir、ToolsDir、宿主 Skill 和 MCP 配置位置。升级后核对本机规则和适配仍可读取。明确哪些宿主已接入、哪些能力已验证，以及还缺什么或需要我完成哪一步。
```

## 命令行安装

先准备可用的 Python 3.10+、Node.js 和 npm。需要网页能力时准备 Edge 或 Chrome。下面以仅接入 Codex 为例，安装时需能运行 `codex`。

```powershell
git clone https://github.com/LXG1218/auto-computer.git
cd auto-computer
.\install.ps1 -Target codex
```

- 安装 Antigravity 时用 `-Target antigravity`。通用客户端用 `-Target generic` 生成配置。`-Target all` 会为 Codex、Antigravity 与通用配置准备接入，Codex 自动注册仍需 CLI。
- 新安装可用 `-HomeDir 'E:\Tools\AutoComputer'` 指定项目目录。升级沿用实际安装目录，保留原有适配、令牌、登录配置和本机规则，并接收本次发布随附的通用软件技巧。
- 安装器默认使用已验证的 Playwright CLI `0.1.25`，已有同版会直接复用。`runtime.json` 记录实际工具路径、CLI 版本与本机运行时构建标识。升级后重新加载宿主 MCP，确认宿主使用该运行时。
- 安装器末尾会运行环境自检，独立排障可以执行 `.\setup-auth.ps1 --check`。只有需要操作日常已登录的标签页时才需要配对扩展，已配对的浏览器可继续使用。

## 最小化时使用日常浏览器

公开网页可以使用无头浏览器批量处理，逐页释放，无需配对。使用日常账号时，后台扩展优先复用目标标签。原有 Playwright 扩展仍可用。为避免 Edge 重连时唤起窗口，原通道只在目标配置唯一普通窗口已位于前台时新建连接。两种通道都不会为后台任务启动可见的日常浏览器。独立登录空间需另行授权。

首次使用可选的后台扩展时，先用下列命令为当前 Windows 账户登记本机连接程序。示例使用 Edge 的 Default 配置。Chrome 用户把 `edge` 改为 `chrome`。其他配置请指定实际目录名，例如 `-Profile 'Profile 1'`。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\AutoComputer\enable-quiet-browser.ps1" -Browser edge
```

1. 自定义安装路径请把命令中的目录换成自己的 HomeDir。脚本会输出扩展文件夹的位置。
2. 打开 `edge://extensions` 或 `chrome://extensions`，打开开发人员模式，选择“加载解压缩的扩展”，选中脚本输出的文件夹。
3. 已加载过扩展的用户只需到扩展管理页点“重新加载”。首次配对时在 15 分钟内点击拼图图标，打开“Auto Computer · 后台网页”，确认当前浏览器配置，点“允许所有网站”，再确认浏览器的权限提示。此后该配置的普通 HTTP 和 HTTPS 网站无需逐站授权。若只想授权当前网站，可在该页选择“允许本站”。
   Edge 和 Chrome 分别授权，每种浏览器同时配对一个配置。隐私窗口、浏览器设置、扩展商店等受保护页面不在授权范围。若配对超时，重跑对应浏览器的命令再点“重新连接”。可在扩展中撤销全站授权，之前单独授予的站点权限可能仍保留。
4. 出现“后台连接就绪”后可最小化窗口。扩展在授权网站使用 DOM，支持筛选、名单读取、填写和同源内嵌页面。冻结、被丢弃、登录跳转、要求真实用户交互或缺少授权的页面可能无法操作。此时保留现场，不强行唤起窗口。

任务只回收自己创建且确认安全的页面。原有标签、用户接手页、未确认的写入和草稿会保留。看见 `would_open_window` 时，先读取目标链接，核实后按新任务页打开。链接以外的网站脚本弹窗不一定能拦截。

可在扩展中撤销单站权限。彻底停用时用同一命令追加 `-Disable`，并在浏览器中移除扩展。登记使用 [Edge 本机消息机制](https://learn.microsoft.com/en-us/microsoft-edge/extensions/developer-guide/native-messaging)，后台标签使用 [Chromium 标签接口](https://developer.chrome.com/docs/extensions/reference/api/tabs)。不需要打开日常浏览器的远程调试端口。

## 四个项目的应用场景对比

以下四项目对照保留原测试版本 **Auto Computer v1.6.0**。本次升级单独比较 [v1.6.1 与 v1.8.1](./docs/v1.8.1.md)，没有重新测试其他三个项目。

**✓ 支持　△ 有条件或实验功能　× 项目公开入口未覆盖**

### 平台与桌面

| 应用场景 | **Auto Computer v1.6.0** | dsh-computer-use-win v0.6.4 | jason-skill 0.3.0-draft | Codex Computer Use |
| :--- | :--- | :--- | :--- | :--- |
| Windows 原生桌面 | ✓ | ✓ | ✓ | ✓ |
| macOS 原生桌面 | × | × | ✓ | ✓ |
| 后台定位应用窗口 | ✓ | ✓ | ✓ | ✓ |
| 桌面截图、鼠标点击和键盘输入 | ✓ | ✓ | ✓ | ✓ |
| 后台读取控件与直接填写 | ✓ | ✓ | ✓ 无障碍控件 | △ 无障碍路径 |
| 桌面专用 OCR 文字识别 | ✓ | ✓ | × | × |
| 同窗多个已确认动作一次提交 | ✓ | ✓ | ✓ | × |
| 屏幕边缘接管提示与 Esc 急停 | ✓ | ✓ | × | × |
| 项目提供 Windows 虚拟机操作 | × | ✓ 本机 Hyper-V | × | × |
| 项目提供 macOS 虚拟桌面 | × | × | △ Apple Silicon | × |

### 网页与浏览器

| 应用场景 | **Auto Computer v1.6.0** | dsh-computer-use-win v0.6.4 | jason-skill 0.3.0-draft | Codex Computer Use |
| :--- | :--- | :--- | :--- | :--- |
| 网页界面点击、输入与填表 | ✓ | ✓ | ✓ | ✓ |
| 按网页结构（DOM）读取与填表 | ✓ | ✓ | ✓ 配套浏览器 | × |
| 专用无头浏览器运行 | ✓ | ✓ | ✓ 配套浏览器 | × |
| 复用日常已登录标签页（结构化） | ✓ 扩展授权 | △ 实验功能 | △ 配套连接 | × |
| 一次请求读取多个公开网址 | ✓ | × | △ 命令批处理 | × |

### 文件、数据与接入

| 应用场景 | **Auto Computer v1.6.0** | dsh-computer-use-win v0.6.4 | jason-skill 0.3.0-draft | Codex Computer Use |
| :--- | :--- | :--- | :--- | :--- |
| 在图形文件管理器内整理文件 | ✓ | ✓ | ✓ | ✓ |
| 本地文件直接查找和整理 | ✓ | × | ✓ 文件工作流 | × |
| CSV / Excel 按业务字段直接对账 | ✓ | × | × | × |
| 批量修改 CSV，执行前备份并读回 | ✓ | × | × | × |
| 按模板批量合成与排版图片 | ✓ | × | × | × |
| 接入独立 stdio MCP 客户端 | ✓ | ✓ | △ 配套驱动 MCP | × |
| 本机控件适配规则随升级保留 | ✓ | × | × | × |

对照范围是各项目及其文档要求的配套工具。Codex Computer Use 可以通过图形界面操作浏览器和文件，本表的 DOM 与文件专用入口只看 Computer Use 自身。[Auto Computer 工具说明](./skill/auto-computer/references/tool-routes.md) · [DSH v0.6.4](https://github.com/Yu-tao-Li/dsh-computer-use-win/blob/v0.6.4/README.md) · [Jason Skill](https://github.com/13jiason13/jason-skill) · [Codex Computer Use](https://help.openai.com/en/articles/20001510-manage-browser-and-computer-use-in-your-enterprise-workspace)

## 各场景的速度和 Token 实测

下表沿用 **v1.6.0 的四项目历史测试**。同一台 Windows 11 ARM64 电脑、同一个合成测试窗或本地测试页。耗时为预热后中位数。文本 Token 估算衡量工具返回量，按 ASCII 字符 ÷ 4、其他字符 ÷ 1.5 计算。

| 应用场景 | **Auto Computer v1.6.0** | dsh-computer-use-win v0.6.4 | jason-skill 0.3.0-draft | Codex Computer Use |
| :--- | :--- | :--- | :--- | :--- |
| **后台定位同一窗口** · 各测 9 次 | **2.69 ms** | 7.77 ms | 76.06 ms | 11.78 ms |
| **后台读取同一状态字段** · 各测 5 次 | **62 ms** · 5/5 · **约 104 文本 Token** · 单个控件 | 132 ms · 5/5 · 约 198 文本 Token · 单个控件 | 150.66 ms · 5/5 · 约 457 文本 Token · 窗口控件快照 | 0/5 · 这个测试窗未返回可用的无障碍状态 |
| **前台截取同一个窗口** · 各测 5 次 | **68 ms** · 1 张图 | 74.98 ms · 1 张图 | 280.34 ms · 1 张图 | 3,116 ms · 1 张图 |
| **无头网页读取同一字段** · 各测 5 次 | **3.84 ms** · **约 14 文本 Token** · 定向读取 | 4.04 ms · 约 220 文本 Token · 网页无障碍概要与元数据 | 47.62 ms · 约 96 文本 Token · 定向读取与元数据 | × 该桌面功能无无头 DOM 入口 |
| **直接查找文件并对账两份 CSV** · 测 7 次 | **80.1 ms** · **约 522 文本 Token** | × 无此专用对账入口 | × 无此专用对账入口 | × 无此专用对账入口 |

窗口定位只比较耗时，各工具的枚举范围不同。前台截图只计单帧返回，图片 Token 由宿主和模型计量。整项任务的模型用量还取决于结果筛选、提示、图片和缓存。

<details>
<summary>查看测试过程和早期对照</summary>

- **窗口定位** · Auto Computer 用常驻 MCP 按进程查找。DSH 用常驻 MCP 枚举后匹配。Jason 用 agent-desktop 1.3.1 常驻 MCP 按应用查找。Codex Computer Use 用 `sky.list_windows()`。Jason 同机改用逐次启动 CLI 时为 90.74 ms。[agent-desktop MCP 文档](https://github.com/vercel-labs/agent-desktop/blob/v1.3.1/README.md)
- **后台读状态** · 目标为 WinForms 窗口里的 `Status: Ready for review`。Auto Computer 和 DSH 根据状态标签查找一个控件。Jason 读取同一窗口的紧凑控件快照，包含其他控件。Codex Computer Use 尝试无障碍文本读取，未取得该字段。
- **前台截图** · 使用同一个 WinForms 测试窗口和状态内容，工具各返回一组可核对的窗口截图。测的是发起工具调用至单张截图返回的时间。
- **无头网页** · 复用已打开的隔离浏览器标签。三者分别使用常驻 MCP，读回同一个本地测试页的 `LOTUS-731`。Auto Computer 调用 `run_actions` 按选择器读文本，DSH 读取页面无障碍概要，Jason 使用 agent-browser 0.43.0 按选择器取可见文本。启动浏览器和打开页面在计时之外。
- **文件与 CSV** · 查找 16 份文本中的关键词，再对账两份各 500 行的 CSV。Auto Computer 用 `run_task.py batch` 一次完成两步。分开调用的中位数为 143.0 ms，返回约 500 文本 Token。
- **早期三项目、10 场景记录** · 原表覆盖 6 个网页场景和 4 个桌面场景，使用 Auto Computer v1.3.0 架构。原版本、耗时、工具次数和估算口径见 [历史对照](https://github.com/LXG1218/auto-computer/blob/5e7f2cd8a7fcb93f88aa83ac478fc41fdf84e67b/README.md#L81)。

</details>

## 项目结构

```text
auto-computer/
├── install.ps1       # 一键完整安装与无损升级入口
├── setup-auth.ps1    # 各域环境与权限就绪自检
├── pair-browser.cmd  # Chrome / Edge 日常扩展配对入口
├── mcp/              # 桌面与命名管道浏览器 MCP 服务及借前台安全护栏
├── skill/            # Agent 路由规范、通用规则与三域执行脚本
├── templates/        # 宿主 MCP 配置模板
└── tests/            # 离线单元与回归测试集
```

## License

[MIT](./LICENSE)
