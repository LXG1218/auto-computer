# 工具命令参考

## 本机工具路径

```powershell
$acHome = if ($env:AUTO_COMPUTER_HOME) { $env:AUTO_COMPUTER_HOME } else { Join-Path $env:LOCALAPPDATA 'AutoComputer' }
$runtime = Get-Content -Raw -Encoding utf8 -LiteralPath (Join-Path $acHome 'runtime.json') | ConvertFrom-Json
$py = if ($env:AUTO_COMPUTER_PYTHON) { $env:AUTO_COMPUTER_PYTHON } else { $runtime.python }
```

## 域 1：文件、表格与图像

```powershell
& $py .\scripts\run_task.py file-find --root 'D:\Source' --glob '*.xlsx' --recursive
& $py .\scripts\run_task.py table-reconcile --left 'D:\A.csv' --right 'D:\B.xlsx' --header-row 5 --key '商品编号' --columns '价格,库存'
& $py .\scripts\edit_saved.py csv --file 'D:\Orders.csv' --backup-root "$acHome\backups" --key-column '编号' --key '2609' --column '状态' --before '待核对' --after '已核对'
& $py .\scripts\run_task.py batch --steps '[{"op":"edit-csv","file":"D:\\Orders.csv","backup_root":"backups","key_column":"编号","key":"2609","column":"状态","before":"待核对","after":"已核对"},{"op":"read-text","file":"D:\\Orders.csv","contains":"2609"}]'
```
- `edit_saved.py csv` 与 `batch` 中的 `edit-csv` 均支持 `--header-row` / `header_row`（非首行表头 CSV 可与 `table-reconcile` 保持一致）。
- 合并同一目标的步骤。只做文本核验时传 `read-text.contains`；读取被截断且未命中时，只能判定已读取部分未命中。对账需要交付全量差异时保存并核验 `out_csv` 或 `out_json`。
- 批次对账已指定完整报告时，可传 `batch --result-mode compact --steps <JSON>`。返回仍含统计、样例、报告路径和失败位置，批次内的 `$prev` / `$step[n]` 引用继续读取完整步骤结果。

## 域 2：网页自动化

### 1) `edge-devtools` MCP（命名管道：`auto` 匿名 / `kept` 专用登录）
- 入口为 `%AUTO_COMPUTER_HOME%\mcp\edge_mcp.cjs`。按本机规则指定浏览器，保留网络分流。公开页默认无头，后台请求不能接入已显示或正在显示的专用窗口。
- `open_and_run` / `list_tabs` / `inspect_tab` / `open_tab` / `close_tab` / `run_actions` / `stop_auto_browser`：
  - `profile="auto"`（默认）：匿名临时/隔离任务；
  - `profile="kept"` 是独立持久登录空间（`profiles/<browser>-kept`）。用户明确要求可见的首次登录时才传 `visible:true`。该空间不继承日常账号，核对登录身份后才可处理账号数据。
  - `open_and_run` 用 `read` 或 `read_list` 取数后默认省略摘要。多页传 `urls` / `pages`，串行复用无头浏览器，每页完成就释放本页及可证实归属的弹窗。没有其他页面时自动退出并返回 `browser_closed=true`。后台默认 `close_after=true`。明确需要留页才传 false，用完按 `target_id` 逐一 `close_tab`。禁止按标题或进程批量关窗。`inspect_tab` 可传 `selector`、`control_type`、`text_contains`、`max_candidates`、`text_limit=0` 定向过滤。

### 2) 日常浏览器

- 最小化新建连接时，用户同意后在安装目录运行 `enable-quiet-browser.ps1 -Browser edge` 或 `-Browser chrome`，可选 `-Profile 'Profile 1'`。加载扩展目录，升级点“重新加载”。每个浏览器在目标配置中点一次“允许所有网站”，普通网站无需逐站授权。仅需当前站点可选“允许本站”。不替用户确认。每浏览器限一个配置。旧 Playwright 通道首次配对用 `pair-browser.cmd`。
- `transport=native` 优先用 DOM，按需传 `frame` 指向唯一同源 iframe。仅 Playwright 支持 `format="aria"`。站点未授权、连接断开、窗口变化或目标冻结时不强制激活、不绕过授权。遇到 `would_open_window` 可读链接的 href，核实安全和目标后改用后台新页。原页面自行跳转先核实，禁止重复提交。
- 只读任务用完即回收。需核实写结果时保留会话，再用最新票据回读。最后一次确认该页无需保留才传 `finish_page:true`，不能同时传 `keep_session:true`。用户原页、接手页、草稿与不明结果均保护。独立登录和旧的本机回退建议仍受下述授权边界约束。

- 首选 `daily_browser_run`。例如 `{"browser":"edge","profile":"Default","url":"https://example.com/orders","actions":[{"op":"read","selector":"#order-count"}]}`。工具在获准会话中确认目标 URL 后才操作，并集中处理连接和断开。动作支持 `read`（支持 `as:"text"|"count"|"attribute"`，返回格式与专用浏览器一致）、`wait_for`、`read_list`、`click`、`fill`、`select`、`check`、`uncheck`。有动作时默认跳过额外摘要。
- 默认使用已配对的日常浏览器配置。打开网址时传 `open_site:true`，允许在同一配置中导航空白页。继续已有对话、表单或草稿时保留默认的精确 URL 匹配。
- 后台不得用浏览器命令行打开网站、切标签、还原窗口、抢焦点或开启原生调试。没有目标配置的正常窗口时不启动日常浏览器。原 Playwright 通道仅在 Edge 目标配置唯一普通窗口本就在前台时新建连接。已授权且已连接的会话可在后台复用。
- 后台任务不能借前台补救。公开任务可用同浏览器的 `auto`。用户允许独立登录时，仅默认配置新开站点的简单只读任务可同时传 `open_site:true` 和 `fallback_to_kept:true`。检查返回的 `fallback_used` 与账号。保留原会话、草稿、写操作和续接任务的配置。专用空间已独立授权且核验账号后，可直接使用 `open_and_run(profile="kept")`。
- **按名称找控件**。先用 `{"op":"inspect","scope":"main","filter":"保存","limit":5}` 查看 DOM 候选，或加 `"format":"aria"` 按可访问性树查看。按需减小 `read.text_limit`。写操作用唯一精确匹配，例如 `[{"op":"fill","label":"订单号","value":"A100"},{"op":"read","role":"textbox","name":"订单号"}]`。控件重名时加 `scope`，不盲点第一个。ARIA 不可用时可单独重读 controls。
- **同页连续操作**。开始时传 `keep_session:true`。下一次传相同浏览器、配置、URL 和最新 `continuation`，省略 `open_site`。每次续用后票据轮换，空闲 45 秒释放。最后一次省略 `keep_session`。页面、URL 或票据变化时重新只读核验。
- **增量与记忆**。完整的末步 `inspect` 返回 `view_id` 时，续用同一筛选可传 `delta_base`。按 `changes[].index` 从 0 起替换或追加条目，再按 `count` 截短。返回 `items` 时以整份新结果为准。稳定的 `read` / `read_list` 可加 `remember_as:"order_count"`，确认 `saved_bindings` 后，在相同站点完整 URL、浏览器和配置中用 `{"op":"read","binding":"order_count"}` 读取。只保存已核验的简单定位信息，禁用订单号、个人信息等动态内容作名称。别名不能执行写入。
- 若返回 `needs_readback`，先核对实际状态，再决定如何继续。已完成的写操作不得重复。
- 若保存、发送或导出后跳页或读回失败，先查原账号里的回执或落盘文件。只有确定尚未执行的动作才能改用其他路线。
- MCP 不可用时可向 `browser_task.py` 的标准输入传同样的 JSON。以下命令只用于排障。初次配对需用户在场，禁止用命令行绕过授权。

```powershell
& $py .\scripts\browser_session.py reconnect --browser edge --profile Default --strict-foreground
& $py .\scripts\browser_session.py detach --browser edge --profile Default
```

## 域 3：Windows 桌面（UIA → MSAA → Win32 → OCR → 借前台）

优先读取指定控件。长文本和表格可用 `read` 的 `key="text"` 或 `"grid"`，检查 `available`、`truncated` 和 `incomplete`。文本上限 4096 字符，表格最多 20 行 × 10 列。重名写入先细化条件，已核实顺序才传从 0 开始的 `index`。控件不可读再识别局部图像，例如 `{"op":"read","automationId":"__fg_ocr__","region":[10,20,480,160],"keywords":["库存"],"limit":5}`。区域为窗口内物理像素 x、y、宽、高，返回坐标仍以原窗口为准。

1. **`windows-uia` MCP（`mcp/desktop_mcp.py`）**：
   - 已知目标窗口和已验证绑定时，直接调用 `run_actions`。示例 `{"hwnd":"0x12345","binding_app":"Example","actions":[{"op":"invoke","binding":"apply"},{"op":"read","binding":"status","key":"name"}]}`。`binding_app` 用窗口所属进程名（省略 `.exe`），`binding` 用已登记的动作名。工具核对 PID 并要求绑定只命中一个控件。出现失败时按返回的步骤结果定向检查，再继续尚未完成的动作。
   - MSAA 绑定仅做唯一的只读定位。Win32 绑定仅对已验证的原生编辑控件做 `set_value` 并读回。两条路线各用一个单动作调用。原先的 UIA 绑定继续支持批量。
   - 需要找控件时，先按进程 `list_windows`（Win32 进程内直查，不拉起 UIA 守护进程；默认已过滤输入法/0×0 噪声窗，必要时传 `include_hidden:true`），再用控件名或 ID 定向 `inspect_window`。重复查看同一窗口、同一筛选时可传上次完整结果的 `tree_id` 作 `delta_base`。后台执行仍强制 `AutoSetFocus=false`（空闲 10 分钟自动回收守护进程）。
   - **短暂借前台**。仅确需鼠标时使用 `foreground_desktop`（传 `foreground=true`、`expected_pid`、`expected_bounds`、`expected_foreground`）。`click`/`drag` 自动先检 `POINT_COVERED` 遮挡。保留极光提示与 `Esc` 急停。仅在该前台步骤需要显示已确认的目标窗口时，才可用 `window_lifecycle(action="restore", hwnd, pid, bounds)`，最后用同一实例 `action="finish", lease_id` 归还。用户切换窗口时保持现状。
   - **无文字图标**：宿主具备看图能力时，可针对可见目标窗口调用 `foreground_desktop(action="screenshot", region=[x,y,width,height])`，坐标是窗口内物理像素。把候选图中位置加上 `screenBounds` 左上角与 `cropOffset`。有唯一候选后，用同一 MCP 实例的 `screenshotId` 调单点 `click_batch`。截图过期、遮挡、布局变化或用户接管时重新确认目标。点后检查页面／控件状态或输出文件。
   - **同窗多点前台点击**：先用 `foreground_desktop(action="screenshot")` 取得 `screenshotId`。已确认同一窗口里有多个稳定且互不影响的点击点时，一次调用 `action="click_batch"`，传 `screenshot_id`、按执行顺序排列的 `points=[[x,y],...]`（物理屏幕坐标）及前台核验参数。本机逐点复核并依次点击。用户接管或目标发生变化时，按返回的部分执行结果核验已完成的动作，再用新截图规划剩余点。动作间确需等待界面稳定时才传 `interval_ms`。
   - **静默启动**。仅对 `%AUTO_COMPUTER_HOME%\adapters\launch\<id>.json` 已核验的桌面应用使用 `launch_registered_app(id)`。启动前核对实际文件版本，应用升级后先重新验证后台启动方式。Chrome 和 Edge 一律走网页工具，禁止通过桌面启动器、外链或命令行补开可见窗口。
   - **自绘无控件桌面应用（如微信 4.x `Weixin`、QQ/钉钉/飞书/千牛等）**：
     - 碰到桌面应用先查 `adapter_registry.py profile-get <AppName>`；已知控件树为空（如微信 4.x 进程 `Weixin` / 窗类 `Qt51514QWindowIcon`）**直接跳过 `inspect_window` 找子控件**，且勿在无桌面会话的 shell 中调 `GetWindowRect`。
     - **单次前台发消息（首推，1 次调用省 `list_windows` + 1 次极光）**：`run_actions(process="Weixin", allow_foreground=true, actions=[{"op":"set_value","automationId":"__fg_search_and_send__","name":"<联系人>","value":"<消息>"}])`（强核验 `headerMatched=true` 后才输入，未匹配或重名中止；内置 2x 放大 OCR + 像素差分抗换字体核验、动态分界与 `Enter`/按钮发送）。也可传 `hwnd` 或分步调 `__fg_search_open__` 与 `__fg_send_message__`。
     - **通用自绘 OCR 原语**：`__fg_ocr__`（只读 `op="read"` 纯后台抓屏，无需 `allow_foreground=true`）、`__fg_click_text__`（`op="invoke", name="<文案>"`）、`__fg_type_verify__`（`op="set_value", value="<文本>", name="<锚点>", submit=true|false`）。
2. **后台脚本与三层记忆沉淀**：

```powershell
& $py .\scripts\msaa_background.py --hwnd 0x12345 --pid 1234 --name '搜索'
& $py .\scripts\win_background.py set-native-edit --hwnd 0x12345 --control-hwnd 0x12346 --pid 1234 --text '内容'
& $py .\scripts\window_ocr.py --hwnd 0x12345 --pid 1234 --keyword '搜索' --language-tag zh-Hans-CN
& $py .\scripts\adapter_registry.py profile-record Weixin app '{"process":"Weixin","main_class":"Qt51514QWindowIcon","ui_kind":"self_drawn_ocr","preferred_route":"__fg_search_and_send__"}' --evidence "verified"
& $py .\scripts\adapter_registry.py record Example apply uia '{"name":"Apply","control_type":"button"}' --verification tested_background --evidence "readback ok"
```

## 升级与三层记忆系统约定

- 通过 `.\install.ps1` 升级时，完整保留 `%AUTO_COMPUTER_HOME%\adapters`（含 `profiles/` 画像卡）、`secrets`、`profiles` 与本机私有 `local-rules.md`。
- 本机私密分流规则写于 `%AUTO_COMPUTER_HOME%\local-rules.md`，严禁提交到公开仓库。项目发布的通用软件技巧写在 Skill 的 `references/`，由本页对应任务域链接，随安装器同步。只查当前任务需要的条目，并优先采用本机规则和已验证的本机适配。
- **记忆防膨胀门槛**：只有“踩坑超过 1 轮试错 / 进程名或控件反直觉 / 高频复用”的稳定事实才写入 `%AUTO_COMPUTER_HOME%\adapters\profiles\`；软件改版失效时原地覆盖，不追加流水账。
