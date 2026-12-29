<div align="center">

<img src="src/quotapilot/web/logo.svg" width="64" height="64" alt="QuotaPilot Logo">

# QuotaPilot

**Local-first actuarial watchdesk and dispatch compass for multi-pool AI quotas**  
<sub>Not just another token counter or menu-bar strip — it answers **what is burning too fast, what expires unused, and which pool should take the next job.**</sub>

<p>
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/Dependencies-Zero-0F766E?style=flat-square" alt="Zero Dependencies">
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-475569?style=flat-square" alt="Platforms">
  <img src="https://img.shields.io/badge/Local--First-127.0.0.1-1D4ED8?style=flat-square" alt="Local-First">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-64748B?style=flat-square" alt="MIT License"></a>
</p>

<p>
  <a href="#interface-preview-built-in-demo-sandbox">Preview</a> ·
  <a href="#supported-sources">Sources</a> ·
  <a href="#how-it-compares">Compare</a> ·
  <a href="#how-it-works">How It Works</a> ·
  <a href="#privacy--permissions">Privacy</a> ·
  <a href="#30-second-zero-config-tryout">Quick Tryout</a> ·
  <a href="README.zh-CN.md">简体中文</a>
</p>

</div>

---

## Why QuotaPilot?

If you juggle Codex, Antigravity, Claude, Grok, and DeepSeek subscriptions alongside prepaid API balances, three problems show up daily:
- **Sudden 5-hour rate-limit walls** that cut off work mid-task.
- **Unused subscriptions and expiring grants** slipping away before reset.
- **Guesswork routing** between private-code safety, cash burn, and local daily guardrails.

QuotaPilot observes, models pace, and advises — **it never starts jobs, spends money, or uploads your data**.

---

## Interface Preview (Built-in Demo Sandbox)

![QuotaPilot Dashboard (Light & English)](docs/assets/dashboard-light-en.png)

> The top **triage watchdesk** surfaces the single most urgent item right now. The **quota matrix** below uses one consistent cue (**Bar = quota left · Vertical line = time left** — bar shorter than line means burning too fast; longer means surplus), paired with a 24-point trend chart and reset timeline.

<details>
<summary>More views: Dark Dashboard, Reset Radar & Tray Companion</summary>

![QuotaPilot Dashboard (Dark)](docs/assets/dashboard-dark.png)

![QuotaPilot Reset Radar](docs/assets/radar-dark.png)

> **Optional Windows Tray Mini HUD**: A zero-dependency PowerShell 5.1 companion with color-coded icon, hover summary, hover-bar Mini HUD, and a chromeless `--app` window (tray screenshot coming soon).

</details>

---

## How It Compares

| Tool | Primary strength | Where QuotaPilot differs |
|---|---|---|
| **[CodexBar](https://github.com/steipete/CodexBar)** | Polished native macOS menu-bar app with broad provider support (plus Linux desktop) | QuotaPilot targets **Windows-first + cross-platform zero-build Web**, focusing on pace deltas, dispatch ranking, and reset sprints |
| **[ccusage](https://github.com/ryoppippi/ccusage)** | Fast CLI for daily/weekly/monthly token and cost reports from local logs | QuotaPilot adds **live rate-limit windows, cash vs. grant ledgers, and local guardrail caps** |
| **[TokenTracker](https://github.com/xiufengsun/TokenTracker)** | Wide coverage (40+ tools) with rich widgets and desktop dashboard | QuotaPilot stays **zero-dependency (Python stdlib + vanilla HTML/CSS/JS)** and includes a **PAIOS KEEP reservation journal & read-only MCP server** |
| **QuotaPilot** | **Actuarial watchdesk + privacy/cost dispatch compass** | Pick CodexBar for a native macOS bar; pick ccusage/TokenTracker for token reporting; pick QuotaPilot for **strict ledger separation, routing guardrails, reset radar, and KEEP holds** |

---

## Supported Sources

| Source | How it reads | Key fields | Network required? |
|---|---|---|---|
| **Codex CLI** | `codex app-server` JSON-RPC | `5h` / `weekly` windows & reset timers | Opt-in (`external=true`) |
| **Antigravity** | `agy usage --json` or exported JSON | `5h` / `weekly`, `gemini-*` / `3p-*` buckets | Opt-in (`allow_agy_usage`) or local file |
| **Grok CLI** | `grok usage --json` | `weekly` usage & percentage | Opt-in (`external=true`) |
| **DeepSeek API** | `GET /user/balance` (env key) | Separate cash (`topped_up`) & grant (`granted`) + off-peak hint | Opt-in (`external=true`) |
| **Local Guardrail** | `contract_gate` JSON | Per-tool daily round limits (midnight UTC+8) | No (local only) |
| **Generic HTTP** | Declarative JSON path mapping | Any self-hosted or custom balance/cap endpoint | Opt-in (`external=true`) |
| **Manual / Assistant** | Calibration modal, paste text, or `ingest` CLI | Natural text (e.g. `62% remaining, resets in 2h 30m`) | No (local only) |
| **Reset Radar (AIHOT)** | 4 public reset feeds (ETag revalidation) | Codex / Antigravity / Claude / Grok Bot notices | Opt-in (`external=true`) |

See [docs/adapters.md](docs/adapters.md) for field mappings, health rules, and error categories.

---

## How It Works

```mermaid
flowchart LR
  S["Local / Read-Only Sources<br/>CLI · API · JSON · Manual"] --> N["Normalize & Separate Ledgers<br/>Subscriptions / Cash·Grant / Guardrails"]
  N --> H["Health & Pace Engine<br/>0 / stale_unknown / uncapped"]
  H --> W["Web Watchdesk & Tray HUD<br/>Triage · Matrix · Trend · Radar"]
  H --> D["Advisor & KEEP Journal<br/>CLI · HTTP · MCP stdio"]
  H --> F["Lark Digest / Urgent Alerts<br/>(Opt-in, off by default)"]
```

- **Strict ledger separation**: `subscription` windows never sum; `api_cash` and `expiring_grant` sum only per currency/kind; `local_guardrail` counts rounds separately.
- **Honest edge states**: exhausted (`0`), `stale_unknown` (keeps last timestamp, no fake `%`), and uncapped balances (amount only, no invented cap).

---

## Privacy & Permissions

| Dimension | Guarantee |
|---|---|
| **Reads** | Only sources, local summary JSONs, and env-var API keys explicitly declared in `config.local.json` |
| **Never reads** | No private chat histories, no browser cookies, no third-party SQLite session DBs, no undeclared directories |
| **Stores** | Local plaintext JSON/JSONL inside the config's `data/` folder (`state.json`, `snapshots.jsonl`, `reservations.jsonl`, `events.jsonl`) |
| **Boundaries** | Binds to `127.0.0.1` only with Host/Origin checks; `external=false` by default; **never dispatches jobs, sends alerts, or spends cash automatically** |

---

## 30-Second Zero-Config Tryout

No real accounts or API keys needed. Start locally and click **Demo** in the top right (pure in-memory synthetic data, zero writes):

```powershell
# Windows PowerShell (macOS / Linux: PYTHONPATH=src python3 -B -m quotapilot serve)
$env:PYTHONPATH = "src"
python -B -m quotapilot serve
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) and switch to **EN** at the top right (`Ctrl+K` / `⌘K` opens the command palette).

| Surface | Best for | Guide |
|---|---|---|
| **Web Watchdesk** | Cross-platform triage, trends, radar, and calibration | Two lines above |
| **Windows Tray Mini HUD** | Always-on glance widget & chromeless `--app` window | [ops §5](docs/operations.md#5-windows-托盘-mini-hud-与独立桌面窗口) |
| **CLI / MCP / Digests** | PAIOS scheduling, opt-in notifications, and offline tests | [docs/operations.md](docs/operations.md) |

---

## Non-Goals & Known Limitations

- **Not a proxy or account-switcher**: QuotaPilot does not relay model traffic or rotate OAuth credentials.
- **UI state ≠ backend idempotency**: demo memory state and UI badges are observational; deduplication and settlement rely on real receipts and the KEEP log.
- **Upstream volatility**: provider CLI/API outputs and public reset feeds may change; actual billing and eligibility always depend on the official account.

## Docs & License

- [Design Boundaries (`DESIGN.md`)](DESIGN.md) · [Operations & CLI (`docs/operations.md`)](docs/operations.md) · [Adapters (`docs/adapters.md`)](docs/adapters.md) · [PAIOS Contract (`docs/paios-contract.md`)](docs/paios-contract.md)
- Released under the [MIT License](LICENSE).
