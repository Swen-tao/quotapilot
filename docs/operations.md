# QuotaPilot 运维、配置与命令行手册

> 本文档承接从首页 README 下沉的详细配置、CLI 子命令、离线时区换算、飞书定时任务、Windows 托盘参数与离线验证步骤。
> 想快速了解产品能力与 30 秒体验，请返回 [README.zh-CN.md](../README.zh-CN.md) / [README.md](../README.md)。

## 1. 本地安装与启动方式

### 直接运行（无需构建）

```powershell
# Windows PowerShell
$env:PYTHONPATH = "src"
python -B -m quotapilot serve
```

```bash
# macOS / Linux
PYTHONPATH=src python3 -B -m quotapilot serve
```

### 离线安装到已有 Python 3.12+ 环境

仓内自带 PEP 517 构建后端，可离线生成纯 Python wheel 并注册 `quotapilot` 命令：

```powershell
python -m pip install --no-index --no-build-isolation .
quotapilot serve
```

## 2. 本地配置、数据目录与安全边界

1. **初始化私有配置**：复制只读示例为本地配置后再编辑，并重启服务：
   ```powershell
   Copy-Item -LiteralPath config.example.json -Destination config.local.json
   ```
   也可在任意子命令前后传入 `--config path/to/config.local.json`。多套配置请分目录存放，避免共享同一个 `data/`。
2. **凭据与权限隔离**：密钥、飞书收件人及 Webhook 地址一律通过环境变量传入。只有可信的本地配置文件可声明外部命令、路径、环境变量名与外部接口；Web 界面编辑的元数据保存在 `data/state.json`，同 ID 覆盖配置默认值。
3. **默认只读与离线保护**：默认 `external=false`，仅读取已指定的本地 JSON 摘要；显式开启 `external=true` 后才会调用外部 CLI 与网络采集。HTTP 服务仅绑定 `127.0.0.1` 回环并校验 `Host` 与 `Origin`，请勿公网暴露。
4. **轮询频率**：使用本地配置时 `serve` 启动即采一次，之后默认每 `600` 秒刷新；传 `--interval 0` 可关闭后台轮询。只读示例配置默认等待手动刷新。
5. **数据文件说明（同一配置目录的 `data/` 下，明文私有存储，备份前请先停写）**：
   - `state.json`：当前池状态与界面编辑覆盖；
   - `snapshots.jsonl`：规范化额度观测快照；
   - `reservations.jsonl`：PAIOS KEEP 在途占额与核销日志；
   - `events.jsonl`：通知投递记录（不归档助手原文或原始命令输出）。

## 3. 常用 CLI 子命令

```powershell
python -B -m quotapilot ingest codex "剩余 62%，2 小时 30 分后重置"
python -B -m quotapilot check
python -B -m quotapilot recommend --task-type coding --privacy private --estimate 5 --unit "%"
python -B -m quotapilot radar --dry-run
python -B -m quotapilot digest --dry-run
python -B -m quotapilot digest --lang en --dry-run
python -B -m quotapilot digest --urgent --dry-run
python -B -m quotapilot mcp
```

- `check`：采集并归档观测快照。
- `radar`：更新公开重置预告并预览加急提醒。
- `digest`：读取当前状态生成日报/晚报，加 `--refresh` 先刷新采集。
- `--dry-run`：仅控制消息投递，已启用的只读采集器仍可能查询接口。单池失败体现在各池 `status` / `error` 中；投递失败退出码为 `1`，配置或权限错误退出码为 `2`。

## 4. 晚报、加急提醒与 Windows 计划任务

在 `notifications` 中选择 `lark_cli` 或 `webhook`，填好对应环境变量后先用 `--dry-run` 预览。真实投递同时要求 `external=true` 与显式发送开关：

- `digest --send`：发送当天晚报；
- `radar --send`：发送当前紧急重置提醒；
- `serve --send-urgent`：后台轮询命中紧急窗口时推送。

成功投递按北京时间日期或事件 ID 去重；遇到网络超时导致结果不明时，重发前先确认远端是否已收到。

### 注册每日定时任务（Windows）

```powershell
# 预演注册（默认宿主本地时间 21:30，仅采集与预览）
.\scripts\install-nightly-task.ps1 -DryRun

# 正式注册（如需启用真实发送加 -Send，调整时间用 -At 20:30）
.\scripts\install-nightly-task.ps1 -At 21:30 -Send

# 预演并卸载
.\scripts\install-nightly-task.ps1 -Uninstall -DryRun
.\scripts\install-nightly-task.ps1 -Uninstall
```

## 5. Windows 托盘 Mini HUD 与独立桌面窗口

```powershell
powershell.exe -STA -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File .\scripts\tray.ps1 -Port 8765
```

- **托盘图标色义**：青色（健康/富余）、橙色（紧急冲刺）、靛蓝（即将续费）、红色（偏紧/离线）、灰色（其他/未知）；悬停显示摘要。
- **左键单击**：弹出无边框暗色 WPF Mini HUD，展示重置预告、配速对照条与倒计时、本地安全阀汇总及异步「刷新」按钮；点外部或按 `Esc` 收起。
- **独立应用窗口**：右键菜单「打开独立配额台窗口」或点击 HUD 内「打开配额台」，自动以 Chrome / Edge `--app=http://127.0.0.1:8765 --window-size=1360,880` 启动无地址栏窗口。
- **配合计划任务自启**：若服务端已由其他方式常驻托管，启动托盘时追加 `-NoSpawnServer`；从计划任务启动务必保留 `-STA`。

## 6. 离线重置时间换算 API

```python
from quotapilot.reset_radar import convert_reset_time_to_bj

start = convert_reset_time_to_bj("2026-12-26 10:00 PST")
end = convert_reset_time_to_bj("2026-12-26 19:00 UTC")
print(start["comparison"])
# 2026-12-26 10:00:00 PST / 2026-12-26 11:00:00 PDT / 2026-12-26 18:00:00 UTC → 2026-12-27 02:00:00 北京时间
print(start["bj_text"], end["bj_text"])
# 2026-12-27 02:00:00 2026-12-27 03:00:00
```

支持显式时区（`PST`/`PDT`/`PT`/`UTC`/`GMT`/`Z`/`BJ`/`BJT`/`CST` 按北京时间解释，北美中部请写 `-06:00`）、带偏移 ISO 8601 与 Unix 时间戳（`|ts| > 10**11` 按毫秒，否则按秒）。拒绝无时区时间；美西夏令时跳变/重复时刻抛出 `ValueError`。

## 7. 离线全量测试

```powershell
$env:PYTHONPATH = "src"
python -B -m unittest discover -s tests -p "test_*.py" -v
```

测试使用临时目录、真实子进程、回环 HTTP、MCP stdio 与并发文件锁，需要 Git 以执行仓库卫生守卫，无需真实模型账号、付费调用或飞书收件人。
