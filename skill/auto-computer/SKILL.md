---
name: auto-computer
description: >-
  Background-first Windows automation for files, spreadsheets, image layouts,
  Edge/Chrome web workflows (named pipes + Playwright Extension), and desktop UIA/OCR.
---

# Auto Computer

每任务读一次已有 `%AUTO_COMPUTER_HOME%\local-rules.md`。按本机分流和已验证适配直接批量执行，仅读回验收字段。结果不明先查证，禁止重放写入。删除、发送、发布、下单前确认授权和目标。

- 文件用 `run_task.py batch`，对账有完整报告时加 `--result-mode compact`。修改前备份，跨软件先核验落盘文件。
- 登录页用 `daily_browser_run`，新站传 `open_site=true`，原标签和草稿严守配置及完整 URL。优先按 role/name 或 label 定位，多轮用 `keep_session` 和最新 `continuation`。公开页用 `open_and_run(profile="auto")` 无头批量处理。
- 后台禁止弹窗、还原、抢焦点、切账号、开日常调试端口或绕授权。连接失败不转前台。桌面先用 `run_actions` 绑定、定向控件、OCR。确需鼠标才短暂借前台，用完退回后台，用户接管即停。

按需查[命令与参数](./references/tool-routes.md)。首次授权用 `pair-browser.cmd`。
