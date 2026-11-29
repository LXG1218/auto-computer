# Auto Computer

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%2F11%20(x64%20%2F%20ARM64)-0078D4.svg)](#)

**Auto Computer 让 AI 帮你操作 Windows。** 直接跟 Agent 说「用 Auto Computer 对比这两份库存表」，它会读文件、处理数据、操作网页或桌面软件，并把结果核对给你。

- **文件和表格** · 整理文件、对账 CSV 和 Excel、批量更新 CSV。
- **网页** · 后台读取多个公开网页、填写表单，也能在一次配对后使用你授权的 Chrome / Edge 标签页。
- **桌面软件** · 用窗口控件在后台点击、填写和读回。遇到必须操作鼠标或键盘的步骤，才短暂借用前台。

支持 Codex、Antigravity 和兼容 stdio MCP 的客户端。安装器一起交付操作指引、MCP 服务和命令行脚本。

## 借用前台时是什么样

屏幕边缘会亮起可点击穿透的极光，顶部提示正在借用前台。坐标操作只显示一个活动指针。移动效果沿实际轨迹留下青蓝紫星尘，点击位置会出现对焦框和从中心散开的微爆。按 `Esc` 可急停。在坐标点击或拖动过程中，你接管鼠标时也会停止。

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

## 和其他项目怎么选

| 项目 | 适合谁 | 操作方式 |
| :--- | :--- | :--- |
| **Auto Computer** | 用 Codex、Antigravity 或通用 MCP 在 Windows 上处理日常工作的用户 | 文件和表格直接读写，公开网页后台处理，也能操作配对过的日常浏览器。桌面优先走控件，必要时短暂借用前台。 |
| [dsh-computer-use-win](https://github.com/Yu-tao-Li/dsh-computer-use-win) | 主要在 Windows 上用 DeepSeek Harness 操作网页和桌面的用户，也可接入独立 MCP | 支持桌面控件、OCR、操作提示和虚拟机工作方式。网页默认在 DSH 自己的浏览器内后台处理。 |
| [Jason Skill](https://github.com/13jiason13/jason-skill) | 希望在 Windows 和 macOS 上复用 Codex 工作流的用户 | 提供文件、网页和桌面工作流及验收步骤。仓库的 0.3.0-draft 搭配 `agent-browser` 和 `agent-desktop`，并按平台提供安装指引。 |
| [Codex Computer Use](https://help.openai.com/en/articles/20001510-manage-browser-and-computer-use-in-your-enterprise-workspace) | 在 Codex 里直接操作 Windows 或 macOS 桌面应用的用户 | 可以查看窗口截图或可访问的控件，直接操作需要视觉判断的界面。 |

## 速度和 Token

### 与 Codex Computer Use 同机定位窗口

在 Windows 11 ARM64 上，两边都找到同一个已打开的 WinForms 演示窗口。Auto Computer v1.6.0 的 `list_windows` 按进程名查询，Computer Use 的 `sky.list_windows()` 查询可操作窗口后按标题筛选。预热后交替运行 9 次，每次各调用一个工具，耗时取中位数。

| 方式 | 一次定位耗时 | 工具原始返回的文本估算 | 只保留命中窗口的文本估算 |
| :--- | ---: | ---: | ---: |
| **Auto Computer v1.6.0** | **14 ms** | **约 79 token** | **约 40 token** |
| Codex Computer Use | 31 ms | 约 213 token | 约 47 token |

统计范围为该场景的工具往返时间和返回文本。Token 按 ASCII 字符 ÷ 4、其他字符 ÷ 1.5 估算。两边都可以在本机先筛选，再把命中的窗口交给模型。使用截图或执行多步桌面任务时，实际耗时和用量取决于任务和 Agent。

### Auto Computer v1.6.0 本地任务

一项任务在 16 个文本文件中查找关键词，命中两份文件，再对账两份各 500 行的 CSV。预热后各跑 7 次，批量入口 `run_task.py batch` 一次处理两步，耗时中位数 **80.1 ms**，工具返回约 **522 token**。分开调用查找和对账的中位数为 143.0 ms，返回约 500 token。这个例子里，批量节省了一次调用和进程启动时间，合并后的结果文本略大。

按同一字符口径，桌面和浏览器两个 MCP 的 `tools/list` 共 13 个工具定义，合计约 **1,229 token**。这项统计衡量工具定义体积，宿主实际加载多少取决于它的工具加载方式。

### 其他项目公开数据的口径

- **Jason Skill** 的公开实验在 macOS 上比较 Cua Driver 和 agent-desktop。例如按钮任务的工具循环中位数为 0.4934 秒和 1.5125 秒。该场景、驱动和计时口径与上面的 Windows 测试不同。[Jason Skill 基准](https://github.com/13jiason13/jason-skill/blob/main/jason-skill-0.3.0-draft/skills/jason-skill/references/benchmark.md)
- **dsh-computer-use-win** 的官网演示一次浏览器任务用了 10 步、41 秒。0.6.4 还报告默认懒加载的初始工具入口为 703 字符，完整 26 个工具的定义为 28,270 字符。这个数字衡量的是工具定义体积。[浏览器演示](https://github.com/Yu-tao-Li/dsh-computer-use-win/blob/main/README.en.md#interface-tour) · [工具懒加载说明](https://github.com/Yu-tao-Li/dsh-computer-use-win/blob/main/CHANGELOG.md)

## 如何减少等待和工具调用

- **批量交给本机执行。** 读多页公开网页、批量改文件或在同一个窗口点多个互不影响的位置，Agent 可以一次提交。本机逐步执行并汇报结果。界面会换页或弹窗时，先看完变化再继续。
- **只读当前需要的信息。** 网页可以仅读取指定字段，桌面可以按控件名筛选。控制返回内容的大小，减少 Agent 阅读整页或整棵控件树的次数。
- **保存常用软件的操作经验。** 通用技巧随项目发布，每台电脑的控件适配、浏览器配对资料和本机规则随更新保留。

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
