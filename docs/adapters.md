# 采集器与健康规则 / Adapters and health rules

以 [config.example.json](../config.example.json) 为起点。每个 `sources` 项定义一个可信连接，每个 `providers` 项定义一个独立额度池。同一来源每轮采集一次，`pool` 指定返回值中的目标池。新增手工池只需 `id`、`name`、`kind`。建议提前指定 `unit`、`limit`、`window_hours`、`ttl_hours` 和 `public_only`。时间接受 Unix 秒、毫秒或 ISO 8601。缺少时区时按北京时间解释，数据内部统一存储带偏移量的时间。

A source owns its connection settings. A provider maps one source pool to one ledger. Use unique, stable IDs and keep each source/pool pair unique to avoid duplicate observations. Relative paths resolve against the configuration directory. In the UI, **Manage** also lists disabled pools. The example fallback does not invoke external CLIs or endpoints.

## 数据来源 / Sources

| 类型 | 连接和池选择 | 读取方式 |
| --- | --- | --- |
| `codex_app_server` | `command` 默认 `codex`，`pool` 为 `5h` 或 `weekly`，可选 `limit_id` | [App Server](https://developers.openai.com/codex/app-server/) 按行读写 JSON。依次发送 `initialize`、`initialized`、`account/rateLimits/read`。优先读取指定限额桶，兼容旧的 `rateLimits`。实际窗口以 `windowDurationMins` 为准。 |
| `grok_cli` | `command` 默认 `grok`，`pool=weekly` | 调用 `usage --json`。支持 `data.usage.weekly` 等嵌套对象、百分比别名或 `used/limit`。`proxy_env` 可将 `HTTP_PROXY` 和 `HTTPS_PROXY` 映射到本机环境变量名。 |
| `deepseek_api` | `token_env` 默认 `DEEPSEEK_API_KEY`。分别声明 `CNY.cash`、`CNY.grant` 等所需币种 | GET `https://api.deepseek.com/user/balance`。现金只取 `topped_up_balance`，赠金只取 `granted_balance`，`total_balance` 仅用于核对。赠金到期日如未返回，可在工具编辑窗口登记。 |
| `contract_gate` | `path` 指向计数 JSON，默认 `limits` 为 `{"agy":4,"codex":6}` | 仅读版本 1 和当天记录，不加写锁。没有当天键按新的一天计数，已有当天键但字段不全时拒绝采信。 |
| `antigravity_local` | `path` 指向主动导出的配额摘要（或可选只读 `command` 命令输出同格式 JSON），`pool` 为 `5h`、`weekly`、`gemini-5h`、`gemini-weekly`、`3p-5h`、`3p-weekly` 等 | 只读 JSON。优先使用摘要时间，否则使用文件修改时间。无需聊天记录、SQLite 或浏览器会话。 |
| `generic_http` | `url`、`paths` 和可选 `token_env` | GET JSON，用点分路径读取对象键或数组下标，可带 `$.` 前缀。 |
| `manual_and_assistant` | 默认来源，使用校准弹窗、助手汇报或 `ingest` | 支持结构化对象和简短文本。只保存规范化字段，拒绝无法提取有效读数的报告。 |

`command` 可以是一个可执行文件路径，也可以是参数列表。适配器自行追加子命令。默认超时 8 秒，`timeout` 范围为大于 0 且不超过 60 秒。外部 HTTP 使用 HTTPS，本机回环替身允许 HTTP。不跟随重定向。失败记录仅包含类别，例如 `timeout`、`not_found`、`command_failed`、`invalid_response` 或 `http_503`。遇到供应商格式变化，先用脱敏样本补充离线回归。

Commands accept an executable path or an argument list. Credentials are resolved from environment variables at call time. Errors expose a category only. No provider database or stored OAuth token is read. Use a different local configuration directory for test fixtures.

Codex 的 `primary`、`secondary` 是原始桶名。时长不超过 600 分钟映射到 `5h`，至少 1440 分钟映射到 `weekly`。两者之间的窗口仅提供原始桶名。缺时长时，按原桶顺序回退到 5 小时和 168 小时，明确时长优先。空桶不生成读数。例如只有 10080 分钟的 `primary` 时，示例中的 `codex-week` 能取得周池，`codex` 短窗保持待机。可在「管理」停用不适用的池。公开预告按 `radar.provider` 绑定到工具 ID，使用周池作为冲刺目标时可指定 `codex-week`。

HTTP 客户端默认协商 gzip，允许调用方显式指定其他编码偏好。传输正文和解压后的正文分别限制为 2,000,000 字节，损坏及截断的 gzip 会被拒绝。

### 本地文件示例 / Local inputs

```json
{"version":1,"days":{"2026-12-16":{"agy":1,"codex":2}}}
```

```json
{
  "updated_at":"2026-12-16T10:00:00+08:00",
  "pools":{
    "5h":{"remaining_pct":54,"reset_at":"2026-12-16T13:00:00+08:00"},
    "weekly":{"used_pct":61,"reset_at":"2026-12-20T12:00:00+08:00"}
  }
}
```

### 声明式接口 / Declarative HTTP

```json
{
  "type":"generic_http",
  "url":"https://example.invalid/credits",
  "token_env":"CREDITS_TOKEN",
  "paths":{"default":{"remaining":"accounts.0.balance","unit":"accounts.0.currency","limit":"accounts.0.cap"}}
}
```

将该对象放到 `sources` 的命名项下，工具的 `source` 引用该名称，`pool` 设为 `default`。`paths` 的每个字段都必须存在。上游未提供上限时删去映射中的 `limit`，保留实际余额。不要把访问令牌拼进查询字符串。

### 助手与校准 / Manual and assistant reports

一个请求只描述一个池。文本可用「剩余 68%，3 小时后重置」「余额 12.50 元，2026-12-17 18:00 到期」或 `40% used, resets in 2h 30m`。结构化示例为 `{"remaining_pct":68,"reset_at":"2026-12-17T09:00:00+08:00"}`。无可靠日期的复杂说明建议先整理为 JSON。过期读数和互相矛盾的值不会被当作新的可用额度。自动刷新期间提交的手动校准优先保留，之后的新一轮自动采集可覆盖该池。

## 体检判据 / Health policy

`elapsed_pct` 由起止时间计算。缺少起点时，用结束时间减去 `window_hours`。`pace_delta = used_pct - elapsed_pct`，单位为百分点。没有可靠分母时保留空值。`ttl_hours` 默认 24 小时，短窗建议缩短。

按下列顺序判定状态，先命中的规则生效。

1. `stale_unknown` 表示无观测、错误、过期、超龄或读数时间异常。
2. `tight` 优先处理空池和低于或等于 `low_balance` 的池。
3. `surge_alert` 适用于 24 小时内的个人卡或公开事件，以及余量充足且即将到期的不滚存池。普通订阅重置须进入账期最后 10% 且不足一天。赠金或显式过期日使用 24 小时窗口。充足按剩余至少 30% 判断，无比例时按超过 `surge_min` 判断，默认 0。
4. 进度超前至少 15 个百分点或已用至少 90% 时判 `tight`。
5. `renewal_soon` 表示 7 天内续费，`surplus` 表示不滚存池消耗落后至少 20 个百分点。其余为 `healthy`。

DeepSeek 的半价标识采用本项目给定的北京时间策略。工作日 12:00 至 14:00、18:00 至次日 09:00 和周末全天算闲时，区间含起点不含终点。周五傍晚直接延续到周一早上。此标签是调度提示，实际价格以供应商账单为准。

Health is evaluated at read time. Unknown values are returned as JSON null. The discount indicator follows the local schedule above and is only a routing hint. It is not a price quote.

## 雷达与投递 / Radar and delivery

[AIHOT 接口说明](https://aihot.news/agent?tab=api)列出了公开重置接口和请求频率。雷达默认同时聚合四路官方重置监控（`radar.feeds`）：`/api/v1/codex-resets`（Codex）、`/api/v1/antigravity-resets`（Antigravity）、`/api/v1/claude-resets`（Claude）和 `/api/v1/grok-bot-resets`（Grok Bot），并兼容旧版单源 `radar.url` 配置。每路独立保持至少 600 秒间隔并以各自 ETag 复验；304 复用上次事件，单路失败或超时仅将该路标为异常，其余通道继续工作。失败或缓存过期时，旧预告不参与冲刺决策，个人卡仍可用。支持嵌套事件数组和 `scheduledAt`、`effective_at`、`resetsAt`、`expiresAt` 等时间字段。公开预告需自行核实适用资格。`backlog` 按 `providers`、`kinds`、`privacy` 和 `done` 过滤，按 `priority` 从高到低排列。

AIHOT 第 1 版结构只从 `events` 提取将来事件。优先取 `schedule`，其次取 `estimate`。对时间范围先看 `from`，窗口已开始则看尚未到达的 `through`。动态发布时间和监控时间不触发冲刺。仪表盘的 `radar` 还提供各通道状态 `feeds`、聚合监控摘要 `monitor`、脱敏故障摘要 `outage`、按通道打标的近期重置记录 `recent`（多源最多 12 条）和官方动态 `signals`（多源最多 8 条）。动态正文最多 240 字符，外链只保留无内嵌凭据的 HTTPS 地址，移除查询串和片段。

- `lark_cli` 通过 `im +messages-send --as bot --user-id <recipient> --idempotency-key <key> --text -` 发送。正文经 UTF-8 stdin 传递。退出码为 0 且响应 `ok` 严格为真才记成功。
- `webhook` 从 `url_env` 取地址，配置 `secret_env` 时生成时间戳和 HMAC-SHA256 签名。未启用签名的机器人应移除 `secret_env`。响应 `code` 或 `StatusCode` 为整数 0 才记成功。
- 晚报和紧急提醒共用 `events.jsonl`，并发发送在同一目录下串行去重。只有成功记录拦截后续同键投递。外部服务已收到但本机尚未落盘时，Webhook 无法保证严格的恰好一次语义。

## REST

所有写入使用同源 `application/json` 对象，最大 64 KiB。无参数 POST 传 `{}`。DELETE 不需要请求体。配置中的连接参数不经 REST 暴露。

`GET /api/dashboard` 的 `history` 按启用的工具 ID 分组，每组按时间升序返回最多 24 个点。点包含 `at`、`remaining_pct` 和 `remaining`，金额用十进制字符串表示，未知值为 `null`。只读快照文件末尾最多 2,000,000 字节，跳过损坏行、半行、失败观测及已改用其他币种或来源池的记录。无有效数据时返回空对象。曲线表示历史读数，调度仍使用当前体检结果。

| 方法和路径 | 用途 |
| --- | --- |
| `GET /api/dashboard` · `POST /api/refresh` | 当前视图、执行采集并复核逾期占额 |
| `GET /api/providers` · `POST /api/providers` | 查询含已停用的池、创建池 |
| `PATCH /api/providers/{id}` · `DELETE /api/providers/{id}` | 编辑、停用。传 `{"enabled":true}` 重新启用 |
| `POST /api/providers/{id}/calibrate` · `POST /api/ingest` | 校准对象、`{"provider":"codex","report":"62% remaining"}` |
| `GET /api/reset-cards` · `POST /api/reset-cards` · `DELETE /api/reset-cards/{id}` | 列表、按 `provider/title/at` 登记、删除 |
| `POST /api/radar` · `POST /api/digest` | 雷达刷新、晚报。`send` 和 `urgent` 默认均为 false |
| `POST /api/recommend` · `/api/reservations/*` | 见 [PAIOS 契约](paios-contract.md) |

## Antigravity 实测与工作时段建议

将示例复制为私有配置。仅开启 allow_agy_usage 时，可在保持 external 关闭的情况下运行
以下命令。登录请用受支持的 Google 账号，当前适配 Gemini 组。参考
[Google 的额度命令](https://antigravity.google/docs/cli/commands/usage/)。

    python -m quotapilot --config config.local.json agy-usage

只执行一次 agy usage --json。不会发模型消息、启动网页、刷新其他提供方或花费 API 余额。
订阅的短窗及周窗来自同一次返回。缺项、过期、次数型读数和失败一律按未知处理。请保留示例
中的 antigravity 及 antigravity-week 两项。旧文件导出适配器可另取 ID 读取，不能填充实时建议。
合约启动次数仍可用作单独的本地保护，示例不再把它放进订阅。

workplan.sessions 从周一排到周日，按 UTC+8 填同日 HH:MM-HH:MM，空串代表休息。
reserve_pct 表示预留的周额度百分点。工作建议只分配剩余时间的参考预算，不执行或预占任务。
只有周窗口的 Codex 套餐可以打开 codex_weekly_only 并停用短窗口。
DeepSeek Harness 只在可验证的余额、用途、授权和失效时间都满足条件时优先推荐。现金需额外明确许可。
飞书命令「查AG额度」「查 Antigravity 额度」「今晚建议」都使用相同的只读结果。
定时发送由宿主在工作时段内调用 Service.agy_usage()，单独运行本项目不注册定时任务。
