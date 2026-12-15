---
name: auto-computer
description: Background-first Windows automation for files, spreadsheets, image layouts, Edge/Chrome and desktop UIA/OCR.
---

每任务读一次已有 `%AUTO_COMPUTER_HOME%\local-rules.md`。按本机分流和适配批量执行，只读验收字段。结果不明先核实，不重写。删除、发送、发布、下单前确认授权和目标。

- 文件 `run_task.py batch`，有完整对账报告加 `--result-mode compact`。改前备份，跨软件核验落盘。
- 公开页 `open_and_run(profile="auto")` 逐页回收。登录页 `daily_browser_run` 用原配置、完整 URL、role/name 或 label。新页 `open_site=true`，续用 `keep_session` 和最新 `continuation`。写入核实后 `finish_page=true`。手动开的任务页用完即 `close_tab`，保留用户标签和草稿。
- 后台禁弹窗、还原、抢焦点、切账号、开日常调试端口或绕授权。连接失败不转前台。桌面 `run_actions` 优先绑定、控件，再局部 OCR。仅鼠标需要时借前台，用完退回，接管即停。

按需查[授权和参数](./references/tool-routes.md)。
