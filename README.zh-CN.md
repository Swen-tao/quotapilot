# QuotaPilot

[English](README.md) · [采集器说明](docs/adapters.md) · [PAIOS 契约](docs/paios-contract.md) · [MIT 许可](LICENSE)

QuotaPilot 在本机展示订阅额度、API 现金、临期赠金和自动化轮次。你可以看出哪些池消耗过快、哪些额度可能到期作废，以及哪些订阅需要复盘续费。后端和测试只用 Python 3.12+ 标准库，网页无需构建。

## 第一次启动

在仓库根目录打开 PowerShell，执行以下命令。

```powershell
$env:PYTHONPATH = "src"
python -B -m quotapilot serve
```

打开[本机监控台](http://127.0.0.1:8765)。没有读数时，点「演练沙盒」即可体验冲刺倒计时、历史曲线和重置雷达。演练数据只驻留在当前页面内存中，页面暂停向后端发请求。退出演练后再编辑真实工具。已经运行的服务端定时采集仍按原有计划工作。浏览器只记忆主题和语言偏好。

点「校准」拖动滑块或输入余量，也可以点「助手汇报」选择目标池，粘贴「剩余 62%，2 小时 30 分后重置」。总览的三条轨道表示各账本的有效读数占比。卡片外环表示剩余额度，内环光点标记账期进度。无上限的资金池只显示余额。切换「余量趋势」中的工具，悬停或用左右键查看最近最多 24 个观测点。按 **Ctrl+K** 或 **⌘K** 可搜索工具、切换视图或复制飞书日报。

macOS 或 Linux 可执行 `PYTHONPATH=src python3 -B -m quotapilot serve`。如需安装到已有 Python 环境，执行 `python -m pip install --no-index --no-build-isolation .`，之后可以直接调用 `quotapilot`。仓内的 PEP 517 构建后端可离线生成纯 Python wheel。

## 分账和体检

| 账本 | 账户类型 | 计算口径 |
| --- | --- | --- |
| 订阅额度 | `subscription` | 分池看账期、用量和有效读数，不叠加 5 小时窗与周窗 |
| API 资金 | `api_cash`、`expiring_grant` | 现金和赠金分列，同类同币种才求和 |
| 本地安全阀 | `local_guardrail` | 各工具单独计轮次，北京时间零点换日 |

采集超时、读数缺失、过期或超出校准有效期时，状态为 `stale_unknown`。有余额但没有额度上限时，可展示余额，百分比仍未知。重置雷达会列出未来 24 小时内的预告和重置卡。额度未知时只提示核实，额度有效时才推荐冲刺待办。实际重置资格以个人账号为准。

## 离线核对重置时间

设置 `PYTHONPATH=src` 后，可在 Python 中直接换算公告时间。以下用合成的 Tibo 重置窗口演示，起止时间均为示例。

```python
from quotapilot.reset_radar import convert_reset_time_to_bj

start = convert_reset_time_to_bj("2026-12-26 10:00 PST")
end = convert_reset_time_to_bj("2026-12-26 19:00 UTC")
print(start["comparison"])
# 2026-12-26 10:00:00 PST / 2026-12-26 11:00:00 PDT / 2026-12-26 18:00:00 UTC → 2026-12-27 02:00:00 北京时间
print(start["bj_text"], end["bj_text"])
# 2026-12-27 02:00:00 2026-12-27 03:00:00
```

`bj_iso` 和 `utc_iso` 带显式偏移。`source_tz` 保留来源标识，`resolved_tz` 给出 `PT` 实际采用的 `PST` 或 `PDT`。对照行中的两种太平洋时间分别按 UTC−8 和 UTC−7 表示同一时刻。`PT` 采用现行美国规则，3 月第二个周日 02 时跳到 03 时，11 月第一个周日 02 时回到 01 时。遇到不存在或重复的时间会抛出 `ValueError`，请核对原公告的偏移。

也接受 `UTC`、`GMT`、`Z`、带偏移的 ISO 8601 时间和 Unix 时间戳（绝对值大于 `10**11` 按毫秒，否则按秒）。`BJ`、`BJT`、`CST` 均按北京时间解释。若公告中的 `CST` 指北美中部标准时间，请写明 `-06:00`。无时区的日期时间会被拒绝。此函数不读取本机配置，也不改变雷达的解析方式。

## 本机配置与数据

1. 首次配置可执行 `Copy-Item -LiteralPath config.example.json -Destination config.local.json`，已有本地配置时请直接编辑。也可以在子命令前后传 `--config path/to/config.local.json`。修改配置后重启服务。
2. 先核对需要的来源、监控池、上限和币种，停用不需要的项。密钥、收件人及 Webhook 地址通过环境变量传入。只有本地配置可声明命令、文件路径、环境变量名及外部接口。界面编辑会保存到 `data/state.json`，同 ID 的编辑结果优先于配置文件。
3. 默认 `external=false`，允许读取已指定的本地 JSON 摘要。显式开启后才会调用外部 CLI 和网络服务。服务只绑定回环地址，检查 Host 与 Origin，默认信任本机进程。请勿公开转发。使用本地配置时启动后立即采集，之后每 600 秒刷新一次，传 `--interval 0` 可关闭后台采集。只读示例默认等待手动刷新。
4. 同一配置目录共享 `data/`。`state.json` 保存当前状态，`snapshots.jsonl` 记录规范化观测，`reservations.jsonl` 记录在途占额与核销，`events.jsonl` 记录投递结果。不归档助手原文或命令输出。这些是明文文件，请放在本机私有目录，多套配置用不同目录。备份前先停写，再一起备份本地配置和数据。

## 常用命令

```powershell
python -B -m quotapilot ingest codex "剩余 62%，2 小时 30 分后重置"
python -B -m quotapilot check
python -B -m quotapilot recommend --task-type coding --privacy private --estimate 5 --unit "%"
python -B -m quotapilot radar --dry-run
python -B -m quotapilot digest --dry-run
python -B -m quotapilot digest --urgent --dry-run
python -B -m quotapilot mcp
```

`check` 采集并归档。`radar` 根据配置更新公开预告并预览加急消息。`digest` 默认读当前状态，可加 `--refresh` 先采集。`--dry-run` 只控制投递，已启用的采集器仍可能访问只读接口。单源失败时请看各池的 `status` 和 `error`。投递失败退出码为 1，输入或权限错误为 2。

## 晚报与加急提醒

在 `notifications` 中选择 `lark_cli` 或 `webhook`，填好环境变量名后先预览。正式投递同时需要 `external=true` 和明确发送指令。`digest --send` 发送当天晚报，`radar --send` 发送当前紧急事件，`serve --send-urgent` 在后台采集发现紧急窗口时发送。按北京时间日期或事件 ID 对成功投递去重。网络超时后重新投递前，请先确认远端是否已收到。

Windows 下执行 `.\scripts\install-nightly-task.ps1 -DryRun` 预演安装。去掉 `-DryRun` 会注册每天宿主本地时间 21:30 的任务，默认只采集和预览。安装时另传 `-Send` 才会启用真实投递。可用 `-At 20:30` 调整时间。先用 `-Uninstall -DryRun` 预演卸载，再用 `-Uninstall` 删除任务。任务使用仓库根目录配置和执行账户可见的环境变量。

## Windows 托盘 Mini HUD 与独立桌面窗口

不想常驻浏览器标签页时，可启动零第三方依赖的 PowerShell 5.1 系统托盘伴侣：

```powershell
powershell.exe -STA -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File .\scripts\tray.ps1 -Port 8765
```

- **托盘图标**用青色表示健康或富余，橙色表示紧急冲刺，靛蓝表示即将续费，红色表示偏紧或离线，其他状态显示灰色。鼠标悬停可查看各家剩余额度摘要。
- **左键单击托盘图标**打开 Mini HUD，查看重置预告、主力池进度条与倒计时、本地安全阀与待校准汇总。色条表示剩余额度，竖标表示剩余账期。点击「刷新」可异步更新，点击外部或按 `Esc` 收起。
- 在托盘右键菜单点**「打开独立配额台窗口」**，或在悬浮卡点**「打开配额台」**，会自动用 Chrome / Edge 的 `--app=http://127.0.0.1:8765 --window-size=1360,880` 打开无地址栏独立窗口。也可在浏览器菜单选择“安装为应用”或创建同名桌面快捷方式并固定到任务栏。
- **登录自启提示**：若后端服务已由 Windows 计划任务或其他方式托管，启动托盘时加上 `-NoSpawnServer`（避免重复拉起或退出时误停服务）；通过计划任务启动时务必带上 `-STA`。

## 离线复验

```powershell
$env:PYTHONPATH = "src"
python -B -m unittest discover -s tests -p "test_*.py" -v
```

测试使用临时目录、真实子进程、回环 HTTP 服务、MCP 标准输入输出和并发文件锁。卫生守卫需要 Git。无需真实模型账号、付费调用或飞书收件人。真实供应商响应和当前计费条款需另行核实。
