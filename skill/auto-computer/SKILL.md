---
name: auto-computer
description: >-
  Background-first Windows automation for files, spreadsheets, image layouts,
  Edge/Chrome web workflows (named pipes + Playwright Extension), and desktop UIA/OCR.
---

# Auto Computer

优先后台完成并读回核验。每任务读一次已有 `%AUTO_COMPUTER_HOME%\local-rules.md`。参数明确直接调。需要软件技巧时按需查下方参考，本机规则和已验证适配优先。`.\setup-auth.ps1 --check` 仅用于排障（安装末尾已自动校验）。

同一目标的明确步骤合为一个批次，只返回用于验收的字段、计数或结果文件。状态不明先读回，确认未执行的步骤才可换路线。

| 域 | 首选路径 | 要点 |
| --- | --- | --- |
| 文件/表格/图像 | `run_task.py`、`table_ops.py`、`edit_saved.py`、`image_layout.py`（多步 `batch`） | 写前备份、写后核对；未知表头行用 `--header-auto`（或 `--header-row N`）。 |
| 网页 | `edge-devtools.daily_browser_run` | 默认用已配对的日常登录浏览器。打开网站用 `open_site=true`，继续原对话或草稿时核对精确 URL。 |
| 显式要求隔离的网页任务 | `edge-devtools.open_and_run`（`profile="auto"`） | 多页用 `urls`/`pages` 复用浏览器，无头抓完自动关闭。 |
| Windows 桌面 | 已验证的适配 → 定向找控件 → OCR → 局部截图识别 | 可用控件就后台执行。图标没有控件和文字时，识别候选点后走受护栏保护的输入，再读回效果。 |
| 跨软件 | 先落盘读回再传下一域 | 状态不明先只读核查。 |

## 边界

- 禁止日常浏览器用原生调试端口、`--autoConnect`、`--enable-automation` 或绕弹窗；首次配对用 `.\pair-browser.cmd`。
- 禁止抢回用户切走的前台；删除无关文件/发送/发布/下单前核对目标；踩坑>1轮、反直觉结构或高频复用才沉淀到 `adapter_registry.py`，过时原地覆盖。
- 日常浏览器后台任务沿用原登录 profile、现有标签和草稿；先用已有可复用会话，必要时短暂前台连接同一 profile 后再切回最小化/后台。只等待页面就绪最多 7 秒，不刷新、不重开原标签；就绪前失败可按结构化 handoff 继续，动作结果不明时先读回状态，不能重试写操作。

参考：[文件表格](./references/tool-routes.md#域-1文件表格与图像) · [网页](./references/tool-routes.md#域-2网页自动化) · [桌面](./references/tool-routes.md#域-3windows-桌面uia--msaa--win32--ocr--借前台)
