<div align="center">

<img src="src/quotapilot/web/logo.svg" width="64" height="64" alt="QuotaPilot Logo">

# QuotaPilot

**你本机的 AI 额度精算值守台与调度罗盘**  
<sub>它不是另一个记账脚本，也不是只看余量的菜单条——它帮你回答：**此刻谁快撞墙、哪笔额度快过期、下一单派给谁。**</sub>

<p>
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/Dependencies-Zero-0F766E?style=flat-square" alt="Zero Dependencies">
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-475569?style=flat-square" alt="Platforms">
  <img src="https://img.shields.io/badge/Local--First-127.0.0.1-1D4ED8?style=flat-square" alt="Local-First">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-64748B?style=flat-square" alt="MIT License"></a>
</p>

<p>
  <a href="#界面速览内置演练沙盒数据">界面速览</a> ·
  <a href="#支持的数据源">支持的数据源</a> ·
  <a href="#和同类工具怎么选">同类对比</a> ·
  <a href="#工作原理">工作原理</a> ·
  <a href="#隐私与权限边界">隐私与权限</a> ·
  <a href="#30-秒零配置体验">快速体验</a> ·
  <a href="README.md">English</a>
</p>

</div>

---

## 为什么做 QuotaPilot？

同时使用 Codex、Antigravity、Claude、Grok、DeepSeek 等多个订阅和 API 账本时，每天总会遇到三件事：
- **5 小时限流窗突然撞墙**，代码写到一半被迫中断。
- **订阅余量与临期赠金白白作废**，等到重置才想起来没用完。
- **派单全靠猜**：怕隐私代码误走公网池、怕误烧 API 现金、怕撞上本地安全阀上限。

QuotaPilot 只做观察、精算和问路，**不替你启动任务、不偷偷花钱、不上传数据**，打开 5 秒内给出有理有据的判断。

---

## 界面速览（内置演练沙盒数据）

![QuotaPilot 配额台（暗色主题）](docs/assets/dashboard-dark.png)

> 顶部**精算值守台**只推一条此刻最需处理的异常；左栏**额度矩阵**统一采用 **「色条 = 剩余额度 · 竖标 = 剩余账期」**（条比竖标短说明烧偏快，条比竖标长说明有富余可冲刺）；右栏联动最近 24 次观测趋势与 24 小时重置时间线。

<details>
<summary>展开查看：重置雷达（暗色）、亮色英文界面与托盘形态</summary>

![QuotaPilot 重置雷达](docs/assets/radar-dark.png)

![QuotaPilot 亮色主题与英文界面](docs/assets/dashboard-light-en.png)

> **Windows 托盘 Mini HUD（可选）**：不想常驻浏览器标签页时，可启动零依赖 PowerShell 5.1 托盘伴侣——图标按状态变色，左键弹出悬浮速览（同口径配速条 + 倒计时），右键支持 `--app` 无地址栏独立窗口（托盘实拍图待补）。

</details>

---

## 和同类工具怎么选？

| 工具 | 核心定位与优势 | 与 QuotaPilot 的差异 |
|---|---|---|
| **[CodexBar](https://github.com/steipete/CodexBar)** | macOS 原生菜单栏体验极佳，覆盖大量供应商（另有 Linux 桌面版） | QuotaPilot 主打 **Windows 友好 + 跨平台零构建 Web**，重心不只是“看到条”，而是配速预警、调度排序与重置冲刺决策 |
| **[ccusage](https://github.com/ryoppippi/ccusage)** | 轻快 CLI，专注从本地日志汇总每日/每周/每月 Token 与成本 | QuotaPilot 除本地 Token 统计外，额外覆盖**实时限流窗、现金/赠金分账与安全阀护栏** |
| **[TokenTracker](https://github.com/xiufengsun/TokenTracker)** | 覆盖面极广（40+ 工具）、可视化和桌面小组件丰富 | QuotaPilot 坚持**零第三方依赖（纯 Python 标准库 + 原生 HTML/CSS/JS）**，并提供 **PAIOS KEEP 防误释放占额账本与 MCP 只读接口** |
| **QuotaPilot** | **精算值守台 + 隐私/成本调度罗盘** | 只想快速看一眼余量选 CodexBar；只想做 Token 报表选 ccusage / TokenTracker；需要**多账本防混算、按隐私和配速派单、重置雷达与 KEEP 占额**时选 QuotaPilot |

---

## 支持的数据源

| 来源 | 采集方式 | 核心读数 | 默认是否联网 |
|---|---|---|---|
| **Codex CLI** | `codex app-server` JSON-RPC | `5h` / `weekly` 窗口、重置倒计时 | 需显式开启 `external=true` |
| **Antigravity** | `agy usage --json` 或本地摘要 JSON | `5h` / `weekly`、`gemini-*` / `3p-*` 双组窗口 | 开启 `allow_agy_usage` 或离线读文件 |
| **Grok CLI** | `grok usage --json` | `weekly` 窗口与百分比 | 需显式开启 `external=true` |
| **DeepSeek API** | `GET /user/balance`（环境变量密钥） | 现金（`topped_up`）与赠金（`granted`）严格分列 + 闲时半价提示 | 需显式开启 `external=true` |
| **本地安全阀** | `contract_gate` 本地 JSON | 按工具计每日轮次（北京时间零点换日） | 否（纯本地只读） |
| **通用 HTTP** | `generic_http` 声明式 JSON 路径 | 任意自托管或第三方余额/上限字段 | 需显式开启 `external=true` |
| **手动 / 助手汇报** | 弹窗校准、粘贴文本或 `ingest` CLI | 自然语言（如「剩余 62%，2 小时 30 分后重置」） | 否（纯本地） |
| **重置雷达（AIHOT）** | 四路公开重置监控（ETag 增量复验） | Codex / Antigravity / Claude / Grok Bot 预告与近期重置 | 需显式开启 `external=true` |

> 各采集器字段映射、健康判定阈值与故障码详见 [docs/adapters.md](docs/adapters.md)。

---

## 工作原理

```mermaid
flowchart LR
  S["本地/只读采集源<br/>CLI · API · JSON · 手动汇报"] --> N["规范化与三账本分账<br/>订阅 / 现金·赠金 / 安全阀"]
  N --> H["健康精算与配速引擎<br/>0 / stale_unknown / 无上限"]
  H --> W["Web 主台 & 托盘 HUD<br/>值守 · 矩阵 · 趋势 · 雷达"]
  H --> D["只读问路 & KEEP 账本<br/>CLI · HTTP · MCP stdio"]
  H --> F["飞书晚报 / 加急提醒<br/>（默认关闭，按需开启）"]
```

- **三账本严禁混算**：`subscription`（5h 与周窗分列）、`api_cash / expiring_grant`（同类同币种才求和）、`local_guardrail`（独立轮次计数）。
- **三态绝不造假**：`剩余 0`（已用尽）、`stale_unknown`（过期或缺失，保留上次时间，不画假百分比）、`无上限资金池`（只显示余额）。

---

## 隐私与权限边界

| 维度 | 说明 |
|---|---|
| **会读取什么** | 仅读取你在 `config.local.json` 里显式启用的采集命令、本地摘要 JSON 或环境变量密钥 |
| **绝不读取什么** | 不读私人聊天记录、不读浏览器 Cookie、不读第三方 SQLite 会话库、不扫描未声明目录 |
| **数据存放在哪** | 全部落在同配置目录的 `data/` 下（明文私有 JSON / JSONL：`state.json`、`snapshots.jsonl`、`reservations.jsonl`、`events.jsonl`） |
| **会不会越权操作** | 服务仅绑定 `127.0.0.1` 回环并校验 Host/Origin；默认 `external=false` 离线只读；**绝不自动派单、静默发消息或动用现金** |

---

## 30 秒零配置体验

无需账号或 API Key。两行命令启动后点击右上角 **「演练沙盒」**（纯浏览器内存数据，零写入）：

```powershell
# Windows PowerShell（macOS / Linux：PYTHONPATH=src python3 -B -m quotapilot serve）
$env:PYTHONPATH = "src"
python -B -m quotapilot serve
```

浏览器打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)（按 `Ctrl+K` / `⌘K` 呼出指令面板）。

| 使用形态 | 适合场景 | 入口文档 |
|---|---|---|
| **Web 主监控台** | 跨平台完整值守、趋势、雷达与手动校准 | 上方两行命令即开 |
| **Windows 托盘 Mini HUD** | 后台常驻、桌面一眼速览、独立 `--app` 窗口 | [ops §5](docs/operations.md#5-windows-托盘-mini-hud-与独立桌面窗口) |
| **CLI / MCP / 飞书晚报** | 自动化接入 PAIOS 调度、定时推送与离线测试 | [docs/operations.md](docs/operations.md) |

---

## 非目标与已知限制

- **不是代理或账号池切换器**：不转发模型请求，不管理或轮换多账号 OAuth 凭证。
- **不保证前端等于后端幂等**：`localStorage` 演练与 UI 提示仅作观测，防重复提交与核销以真实回执及 KEEP 日志为准。
- **外部格式依赖**：供应商 CLI/API 响应或公开重置页可能随上游变更，实际计费与重置资格始终以官方账号为准。

## 深入文档与许可

- [产品设计边界（DESIGN.md）](DESIGN.md) · [运维与命令手册（docs/operations.md）](docs/operations.md) · [采集器说明（docs/adapters.md）](docs/adapters.md) · [PAIOS 契约（docs/paios-contract.md）](docs/paios-contract.md)
- 基于 [MIT License](LICENSE) 开源。
