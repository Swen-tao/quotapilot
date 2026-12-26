# QuotaPilot

[简体中文](README.zh-CN.md) · [Adapters](docs/adapters.md) · [PAIOS contract](docs/paios-contract.md) · [MIT](LICENSE)

QuotaPilot is a local dashboard for AI subscriptions, prepaid balances, expiring grants and daily automation limits. It highlights both overspending and unused capacity. Python 3.12+ runs the CLI, HTTP server, collectors, notifications, MCP and tests. The browser loads native HTML, CSS and JavaScript directly from the package.

## First run

From the repository root in PowerShell:

```powershell
$env:PYTHONPATH = "src"
python -B -m quotapilot serve
```

Open [the local dashboard](http://127.0.0.1:8765). Select **EN** at the top right. Choose **Demo** for a guided look at a time-sensitive reset, usage history and the radar. The sandbox runs in browser memory and pauses this page's API requests. Exit it before editing real pools. Independent server collectors keep their own schedule. Only language and theme preferences persist in the browser.

Try **Calibrate** on a card, or import `62% remaining, resets in 2h 30m`. Each orbit shows how many readings are current in its ledger. On each card the outer arc shows remaining capacity and the inner marker tracks elapsed time. An uncapped balance shows the amount alone. Select a pool in **Remaining trend** and hover or use the arrow keys to read up to 24 observations. Open **Ctrl+K** or **⌘K** to find a tool, switch views or copy the digest.

On macOS or Linux use `PYTHONPATH=src python3 -B -m quotapilot serve`. To install into an existing Python environment, run `python -m pip install --no-index --no-build-isolation .` and use `quotapilot`. The included PEP 517 backend builds a pure-Python wheel offline.

## What is counted

| Ledger | Pool kinds | How the overview works |
| --- | --- | --- |
| Subscriptions | `subscription` | Independent windows. Counts of current and total observations. |
| Balances | `api_cash`, `expiring_grant` | Separate cash and grant subtotals for each currency. |
| Guardrails | `local_guardrail` | Independent daily round limits. No contribution to spendable funds. |

A stale or failed observation gives `stale_unknown` with null measurements. A known cash balance can have an unknown percentage until a capacity is supplied. The advisor withholds stale, tight, unavailable or ineligible pools and does not spend money. Reset announcements and expiring credits can raise a surge alert. Verify eligibility before using a suggested backlog item.

For an offline time check, import `convert_reset_time_to_bj` from `quotapilot.reset_radar`. For example, `convert_reset_time_to_bj("2026-12-26 10:00 PST")["bj_iso"]` returns `2026-12-27T02:00:00+08:00`. Use `comparison` to see that instant in PST, PDT, UTC and Beijing time. `CST` means China Standard Time. For skipped or repeated hours under current US Pacific rules, `PT` raises `ValueError`. Check the announcement for an explicit offset.

## Local data and permissions

The fallback `config.example.json` is read-only. The bundled example starts with external access disabled and no invented readings. To configure private sources, copy it to `config.local.json` once, edit that file and restart. An explicit `--config path/to/config.local.json` works before or after a subcommand. Each configuration directory shares its own `data/`. Use separate directories to isolate profiles.

- Keep credentials in environment variables. Keep local files, reports and unencrypted journals private. The UI edits pool metadata in `data/state.json`. Overrides take precedence over matching pool IDs in the file. Only the trusted configuration file can define commands, paths, endpoint URLs or environment variable names.
- Review the enabled sources before setting `external` to `true`. This permits CLI and network reads and enables explicitly requested delivery. Local JSON summaries remain readable offline. No chat databases or stored OAuth credentials are needed.
- The server binds only to IPv4 loopback and checks Host and Origin. It trusts local processes. Do not expose it through a public proxy. With a local configuration, `serve` refreshes on startup and every 600 seconds. `--interval 0` disables polling. The example fallback waits for manual refresh.
- `data/snapshots.jsonl` records normalized observations. `reservations.jsonl` records holds and settlements. `events.jsonl` records delivery outcomes. Raw assistant reports and command output are discarded. Keep the directory on a local filesystem. Back it up together with the configuration while writers are stopped.

## Commands

```powershell
python -B -m quotapilot ingest codex "62% remaining, resets in 2h 30m"
python -B -m quotapilot check
python -B -m quotapilot recommend --task-type coding --privacy private --estimate 5 --unit "%"
python -B -m quotapilot radar --dry-run
python -B -m quotapilot digest --lang en --dry-run
python -B -m quotapilot digest --urgent --dry-run
python -B -m quotapilot mcp
```

`check` refreshes sources and archives observations. `radar` revalidates the public feed if enabled and renders urgent alerts. `digest` reads current state unless `--refresh` is supplied. `--dry-run` applies to delivery. Collection may still contact enabled read-only endpoints. A pool failure is represented in the dashboard, so automated consumers must inspect each `status`. Delivery failure returns exit code 1. Invalid configuration or denied operations return 2.

**Live delivery is opt-in.** Choose `lark_cli` or `webhook` under `notifications`. Set the referenced recipient or webhook environment variables and preview first. `digest --send` sends the daily report. `radar --send` sends current alerts. `serve --send-urgent` sends alerts on background refresh. Successful deliveries are deduplicated by Beijing date or event ID. Confirm the remote result before retrying an ambiguous network failure.

On Windows, preview task registration with `.\scripts\install-nightly-task.ps1 -DryRun`. Running the script without switches registers a daily 21:30 **host-local** check and preview. Registration with `-Send` opts into actual delivery. Preview removal with `-Uninstall -DryRun`, then use `-Uninstall` to remove the task. The task uses the repository's local configuration and the environment of its Windows account.

## Windows tray Mini HUD & standalone window

For quick glance access without keeping a browser tab open, launch the zero-dependency PowerShell 5.1 tray companion:

```powershell
powershell.exe -STA -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File .\scripts\tray.ps1 -Port 8765
```

- The **tray icon** uses teal for healthy or surplus, amber for surge, indigo for renewal due, red for tight or offline, and gray for other states. Hover for a compact quota summary.
- **Left-click Mini HUD**: Opens a frameless rounded dark WPF popup anchored above the taskbar with any upcoming radar reset notice, per-pool progress bars and countdowns, local guardrail summary, an async **Refresh** button, and an **Open Dashboard** button. Click outside or press `Esc` to dismiss.
- **Standalone app window**: Right-clicking the tray icon (or clicking **Open Dashboard**) opens Chrome or Edge in `--app=http://127.0.0.1:8765 --window-size=1360,880` mode with no address bar or tabs. You can also install the site as an app from the browser menu or pin a desktop shortcut using the same flags.
- **Autostart**: When the server is already managed by Task Scheduler or another service, pass `-NoSpawnServer` so the tray attaches without starting or stopping the server. Pass `-STA` whenever launching from Task Scheduler.

## Offline verification

```powershell
$env:PYTHONPATH = "src"
python -B -m unittest discover -s tests -p "test_*.py" -v
```

Tests run actual subprocesses, loopback HTTP, MCP framing and concurrent file operations against isolated fixtures. They need Git for the repository hygiene check. They do not require a model account, a running agent or a Lark recipient. Live provider compatibility and billing terms must be verified separately.
