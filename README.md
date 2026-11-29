# Auto Computer

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%2F11%20(x64%20%2F%20ARM64)-0078D4.svg)](#)

**Auto Computer 让 AI 在 Windows 上替你跑完整个工作流程。** 把文件、表格、浏览器和桌面软件交给同一个 Agent。能在后台完成的步骤就后台跑，遇到必须使用鼠标或键盘的步骤才短暂借用前台，做完继续在后台处理。

支持 Codex、Antigravity 和兼容 stdio MCP 的客户端。安装器一起交付 Agent 操作指引、MCP 服务和命令行脚本。

## 可以交给它的任务

| 场景 | 直接对 Agent 说 |
| :--- | :--- |
| 库存、订单与报价对账 | 「对照这两份库存表，按商品编号找出价格或数量不一致的行。」 |
| 批量整理本地资料 | 「在这个文件夹里找出已经核对的订单，批量更新 CSV 的状态，然后读回确认。」 |
| 从多页网页收集字段 | 「后台读取这几页商品，提取名称、价格和库存，整理成表格。」 |
| 处理已登录的网页 | 「在我已授权的浏览器标签页里找出待处理工单，汇总编号和状态。」 |
| 操作 Windows 软件 | 「打开 Obsidian，新建一条笔记，写入这段内容。」 |
| 把网页、文件和桌面串起来 | 「先从网页提取商品信息，和本地清单核对，再把核准过的字段填到桌面软件。」 |

## 借用前台时是什么样

借用前台时，屏幕边缘亮起可点击穿透的极光，顶栏提示 Agent 正在操作。单个极光指针用星尘标出移动路线，点击时用对焦框和微爆标出命中点。按 `Esc` 可急停，坐标点击和拖动期间你接管鼠标也会停止操作。

![前台极光边框、单指针星尘拖尾、点击对焦框和微爆](./docs/media/aurora-foreground.png)

图中的边缘极光、指针和点击动画由本项目实际渲染器生成，界面为演示用。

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
   - 看安装器末尾的环境自检，重载所选宿主并核对它实际加载的 MCP 路径。升级时再验证一个本次版本新增的工具参数或功能，按实际结果报告安装和加载状态。仅在我需要操作日常已登录的 Chrome / Edge 且尚未配对时，运行对应项目目录里的 pair-browser.cmd，请我在浏览器里完成一次授权。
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
- 安装器末尾会运行环境自检，独立排障可以执行 `.\setup-auth.ps1 --check`。只有需要操作日常已登录的标签页时才需要配对扩展，已配对的浏览器可继续使用。

## Auto Computer 把常用的 Windows 操作连成一个流程

桌面控件、截图、鼠标键盘、浏览器和文件整理都能用。Auto Computer 会优先使用控件、网页结构和文件直读，让更多步骤在后台完成。同一份任务可以先抓网页、再核对表格，最后填写桌面软件，有需要时短暂借用前台。

| Windows 任务 | **Auto Computer** | dsh-computer-use-win | jason-skill | Codex Computer Use |
| :--- | :--- | :--- | :--- | :--- |
| 找窗口、读控件、点击和输入 | **按进程找窗口、按控件筛选、后台填写。** 自绘界面可用 OCR 或坐标，稳定点击点可一次提交，由本机逐点复核。 | 桌面控件、OCR、截图和输入 | 使用 agent-desktop 处理窗口及桌面操作 | 从截图或可访问控件定位并操作桌面 |
| 读取网页、填写表单 | **公开多页一次读取，按字段返回。** 配对后也能处理日常 Chrome / Edge 已登录标签页。 | 默认使用专用浏览器，可在后台操作网页 | 使用 agent-browser 执行浏览器工作流 | 可在浏览器窗口中执行桌面操作 |
| 处理文件、核对业务表格 | **直接对账 CSV / Excel，按商品编号等字段批量更新 CSV。** 支持非首行表头，写前备份，写后核验。 | 可操作桌面中的目标软件 | 提供文件整理和核验工作流 | 可通过打开的应用读写文件或表格 |
| 跨网页、文件和桌面完成任务 | **一次安装交付 Skill、MCP 和 CLI。** 在同一流程中复用浏览器授权、软件控件适配和本机规则。 | 以 DeepSeek Harness 插件和 Windows MCP 为入口 | 通过 Codex Skill 串接文件、浏览器与桌面工具 | 通过 Codex 自带的桌面交互入口使用 |

对比范围为各项目公开交付的 Windows 路线。[DSH 文档](https://github.com/Yu-tao-Li/dsh-computer-use-win) · [Jason Skill 文档](https://github.com/13jiason13/jason-skill) · [Codex Computer Use 说明](https://help.openai.com/en/articles/20001510-manage-browser-and-computer-use-in-your-enterprise-workspace)

## 速度和 Token 效率

### Windows 后台对比

#### 四项目同机定位窗口

在同一台 Windows 11 ARM64 上，四个工具都找到了同一个 WinForms 测试窗口。**Auto Computer v1.6.0 在这个场景的耗时最短，原始返回文本也最少**，中位数 **2.85 ms**、约 **80 Token**。

![窗口定位耗时与返回文本。Auto Computer 2.85 ms、约80 Token。dsh-computer-use-win 8.16 ms、约2455 Token。jason-skill 94.91 ms、约88 Token。Codex Computer Use 12.09 ms、约249 Token。](./docs/media/window-lookup-benchmark.png)

- 预热后按轮换顺序各测 9 次。Auto Computer 和 DSH 使用常驻 stdio MCP。Jason Skill 使用其 0.3.0-draft 选用的 Windows ARM64 agent-desktop 1.3.1 CLI，计入每次命令启动耗时。Codex Computer Use 调用 `sky.list_windows()`。
- Auto Computer 和 Jason 按进程或应用定向查找。DSH 查询至多 50 个可见窗口，Codex Computer Use 查询可操作窗口，两者在本机匹配目标。Token 估算使用原始工具结果的紧凑 JSON，ASCII 字符 ÷ 4，其余字符 ÷ 1.5。该图衡量一次窗口定位调用的耗时和文本量。模型总用量还取决于提示、结果筛选及是否使用截图。

#### 后台读取状态字段

保持 WinForms 测试窗在后台，读取状态字段 `Status: Ready for review`。预热后各调用 5 次，保持焦点在原窗口。

| 方式 | 读到目标状态 | 单次调用中位数 | 返回量 |
| :--- | ---: | ---: | :--- |
| **Auto Computer v1.6.0 · UIA 定向读控件** | **5/5** | **64 ms** | **约 104 文本 Token** |
| Codex Computer Use · 无障碍文本 | 0/5 | 无成功样本 | 该测试窗没有返回可用无障碍文本 |

结果衡量这一窗口、这一字段。后台定位窗口的能力见上方四项目图。

### Windows 前台对比 · 截图读状态

把同一个合成测试窗置于前台。两边都从同一个窗口取得截图，画面中可读到相同的状态。预热后交替调用各 5 次，统计从工具发起到截图返回的中位数。

| 方式 | 单次截图中位数 | 这一步的返回 |
| :--- | ---: | :--- |
| **Auto Computer v1.6.0 · 前台窗口截图** | **68 ms** | 1 张窗口截图 |
| Codex Computer Use · Windows 视觉截图 | **3.12 秒** | 1 张窗口截图 |

这一组体现的是 Windows 视觉操作拿到一帧的时间。模型看图判断、点击或输入、后续重截图都会再占用任务时间。两边实际的图片 Token 取决于 Agent 和模型的图像计费口径。

### 三项目同机对比 · 10 个网页和桌面场景（历史记录）

这组原始 Windows 11 ARM64 记录覆盖 6 个网页场景和 4 个桌面场景，包括取字段、填写、查列表、定位窗口和读回。指标适用于当时的版本与工具加载配置。新版的同条件测量见上面的四项目实测图。[原始对比记录](https://github.com/LXG1218/auto-computer/blob/5e7f2cd8a7fcb93f88aa83ac478fc41fdf84e67b/README.md#L81)

| 当时测试的项目 | 10 场景总耗时 | 平均耗时 | 工具调用 | 静态上下文 | 动态总量 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Auto Computer（v1.3.0 架构）** | **1,285.8 ms** | **128.6 ms** | **11 次** | **约 1,812 Token** | **5,342 Token** |
| dsh-computer-use-win v0.6.4 | 5,344.9 ms | 534.5 ms | 17 次 | 约 7,796 Token | 9,619 Token |
| jason-skill 0.3.0-draft | 12,968.8 ms | 1,296.9 ms | 14 次 | 约 1,822 Token | 6,278 Token |

v1.6.0 继续支持公开网页取字段、表单动作、列表读取、桌面窗口定位与控件读回，并新增同窗批量点击。历史数字来自上述原记录，完整的 10 场景时延和 Token 需要原始任务样例和执行脚本才能按同一口径重测。DSH 0.6.4 在 DeepSeek Harness 默认按需加载工具，独立 MCP 的配置可以不同。[DSH v0.6.4 发布说明](https://github.com/Yu-tao-Li/dsh-computer-use-win/releases/tag/v0.6.4)

### Auto Computer v1.6.0 文件和表格实测

查找 16 份文本中的关键词，再对账两份各 500 行的 CSV。预热后各跑 7 次，`run_task.py batch` 一次完成两步，中位数 **80.1 ms**，工具返回约 **522 Token**。分开调用的中位数为 143.0 ms，返回约 500 Token。这个例子节省了一次工具往返和进程启动，合并后的文本略大。

<details>
<summary>查看其他项目的公开测量口径</summary>

- Jason Skill 在 macOS 比较 Cua Driver 和 agent-desktop，按钮任务的中位数分别为 0.4934 秒和 1.5125 秒。[原始基准](https://github.com/13jiason13/jason-skill/blob/main/jason-skill-0.3.0-draft/skills/jason-skill/references/benchmark.md)
- DSH 项目展示过一次 10 步、41 秒的浏览器操作，并报告 v0.6.4 默认按需加载时初始工具入口为 703 字符。耗时来自演示实例，字符数衡量工具定义体积。[浏览器演示](https://github.com/Yu-tao-Li/dsh-computer-use-win/blob/main/README.en.md#interface-tour) · [更新记录](https://github.com/Yu-tao-Li/dsh-computer-use-win/blob/main/CHANGELOG.md)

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
