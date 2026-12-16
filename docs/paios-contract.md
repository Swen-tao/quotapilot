# PAIOS integration / 调度契约

QuotaPilot exposes a read-only advisor and a separate, local reservation journal. The advisor never starts a job. The caller controls dispatch, egress sealing and receipt verification. MCP tools cannot mutate state.

## 问路 / Recommendation

`POST /api/recommend`、`python -m quotapilot recommend` 和 MCP `quota_recommend` 使用相同判据。

```json
{"task_type":"coding","privacy":"private","estimate":5,"unit":"%","cash_authorized":false}
```

- `privacy` 为 `public` 或 `private`。私密任务无法使用 `public_only` 池。`tasks` 非空时只匹配指定任务类型。默认不允许现金支出。
- `estimate` 以池的自然单位计量。非零估计未指定单位时默认按百分点评估。货币使用相应币种名，轮次使用 `rounds`。没有汇率换算或跨池相加。仅有比率且无法换算为自然单位的池不参与预算分派。
- `recommendations` 返回按 `score` 降序排列的 `id`、`score` 和 `reasons`。冲刺窗口加 100，非滚存富余加 40，非现金池加 20，闲时加 15，任务匹配加 5。同分按 ID 排序。`blocked` 保留每个被拦截池和所有原因，包括隐私、未授权现金、余额不足、单位不符、状态偏紧、数据过期或仅作为安全阀。
- 调度前需按相应窗口和本地安全阀逐项核实。问路结果不会跨多个池提供原子保证，预留时会重新读取可用值。

## KEEP

`GET /api/reservations` 返回每笔最新状态。下面的动作均向 `/api/reservations/{action}` 提交 JSON。每次状态变化都追加一行。金额按十进制记录，建议通过字符串传入，最多 12 位小数。

| action | 输入示例 | 结果 |
| --- | --- | --- |
| `reserve` | `{"provider":"codex","reservation_id":"job-7","held":"8","unit":"%"}` | 新建 `HELD`。`reservation_id` 可省略，服务端生成。拒绝重复 ID、超额和非正数。现金另需 `cash_authorized:true` |
| `release_unsubmitted` | `{"reservation_id":"job-7","never_dispatched":true,"egress_sealed":true}` | 两项须均为布尔真。确认从未出站且出口已封存后转 `RELEASED`，全额退回 |
| `settle` | `{"reservation_id":"job-7","receipt_id":"receipt-7","actual":"5.25"}` | 可信回执只可使用一次，核销后 `SETTLED`，本例退差 2.75。超额实耗记作 `overrun` |
| `sweep_overdue` | `{}` | 达到 24 小时后转 `REVIEW_24H`，H 继续冻结，不自动释放 |

**出站状态有疑问时必须 KEEP。** 超时、断流或未收到回执不能证明未出站。预留只能选择一个终态。上表的释放和核销是两条互斥路径。`check`、完整刷新和后台轮询均会执行逾期复核。只读问路和 MCP 不推进状态。

The Python `BudgetReservationStore.settle` method assumes a trusted local caller. For HTTP settlement, a local operator must independently verify the receipt and add it to the trusted `receipts` mapping in `config.local.json`, then restart the service. A caller-supplied ID alone is insufficient. There is no REST endpoint to issue trusted receipts.

```json
{"receipts":{"receipt-7":{"reservation_id":"job-7","actual":"5.25"}}}
```

每笔 `reserve` 在文件锁内重放日志、检查容量并持久化占额。HTTP 从当前有效观测取上限。直接调用 Python 存储层时，调用方传入该池的观测余额 `limit`，以及观测时间 `observed_at`。可用量为当前观测余额减去所有在途 H，再减去该观测时刻及之后核销的实耗，最低为 0。更新的观测应已包含此前核销的实耗。使用未包含扣款的缓存读数时请保留原观测时间。请勿复用或改变已有占额的池 ID 与单位。

`data/reservations.jsonl` 是唯一占额日志。写入使用线程锁与本机跨进程文件锁，追加后刷盘。遇到截断行应停写、备份、人工对账后再恢复。锁文件可以长期存在。请勿在不同主机间通过共享盘同步写入。

## MCP stdio

启动 `python -B -m quotapilot --config config.local.json mcp`。使用 UTF-8，每行一个 JSON-RPC 2.0 消息。按顺序初始化、列举工具、调用工具。通知不返回响应。工具结果位于 `result.content[0].text`，内容为序列化的 JSON。

```jsonl
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"local-client","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"quota_recommend","arguments":{"task_type":"coding","privacy":"private","estimate":5,"unit":"%"}}}
```

| Tool | Output |
| --- | --- |
| `quota_status` | Current time, ledger totals, pool readings, ages, holds and availability |
| `quota_health` | Pool ID, health verdict, pace delta and bilingual advice |
| `quota_surge_alerts` | Upcoming urgent windows and filtered, sorted backlog |
| `quota_recommend` | Eligible pools and explicit blocking reasons |

MCP reads the current local snapshots. Run `check` or a polling `serve` process to update them. No tool sends a notification, performs a live query, places a hold or authorizes spending.
