"""CLI、HTTP 和 MCP 的共同应用层。可信连接配置与界面编辑字段分离。"""

import json
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from .collectors import REGISTRY, collect_all
from .health_engine import evaluate, overview
from .models import LEDGERS, MANUAL, amount, identifier, instant, iso, now_bj, percent, validate_reading
from .notifier import notify
from .paios_contract import BudgetReservationStore, exposure, recommend_dispatch
from .reset_radar import refresh_radar, surge_plan, upcoming
from .storage import append, locked, read_json, write_json
from .token_usage import TokenUsage

EDITABLE = {"name", "kind", "enabled", "unit", "limit", "source", "pool", "window_hours",
            "expires_at", "renewal_at", "ttl_hours", "public_only", "non_rollover", "tasks",
            "low_balance", "surge_min", "starts_at", "reset_at"}


def _point(at, row, spec):
    remaining = amount(row["remaining"]) if row.get("remaining") is not None else None
    limit = row.get("limit") or spec.get("limit")
    pct = None
    if remaining is not None and limit is not None:
        pct = min(100, float(remaining / amount(limit) * 100))
    elif row.get("used_pct") is not None:
        pct = 100 - percent(row["used_pct"])
    elif row.get("remaining_pct") is not None:
        pct = percent(row["remaining_pct"])
    elif remaining is not None and (row.get("unit") or spec.get("unit")) == "%":
        pct = percent(remaining)
    if pct is not None:
        pct = round(pct, 4)
        if remaining is None and (limit or spec.get("unit", "%") == "%"):
            remaining = amount(limit or 100) * Decimal(str(pct)) / 100
    if pct is None and remaining is None:
        raise ValueError("empty snapshot")
    return {"at": at, "remaining_pct": pct, "remaining": None if remaining is None else str(remaining)}


def _history(path, providers):
    """只读最后 2 MB，忽略截开的首行、未写完的尾行及损坏的单池观测。"""
    cap = 2_000_000
    try:
        with path.open("rb") as handle:
            offset = max(0, handle.seek(0, 2) - cap)
            handle.seek(offset)
            raw = handle.read(cap)
    except OSError:
        return {}
    groups = {}
    for line in raw.split(b"\n")[int(offset > 0):-1]:
        if not line:
            continue
        try:
            doc = json.loads(line)
            if not isinstance(doc, dict) or doc.get("version", 1) != 1 or isinstance(doc.get("at"), bool):
                continue
            at = iso(doc["at"])
            readings = doc["readings"]
            specs = doc.get("pools", {})
            if not isinstance(readings, dict) or not isinstance(specs, dict):
                continue
        except (KeyError, TypeError, ValueError, OSError, OverflowError, RecursionError):
            continue
        for key, row in readings.items():
            current = providers.get(key)
            if not current or not current.get("enabled", True) or not isinstance(row, dict) or row.get("error"):
                continue
            spec = specs.get(key, current)
            if not isinstance(spec, dict) or any(
                    k in spec and spec[k] != current.get(k) for k in ("kind", "pool", "unit")):
                continue
            if row.get("unit") and current.get("unit") and row["unit"] != current["unit"]:
                continue
            try:
                point = _point(at, row, spec)
            except (TypeError, ValueError, ArithmeticError):
                continue
            groups.setdefault(key, []).append(point)
    return {key: sorted(rows, key=lambda row: row["at"])[-24:] for key, rows in groups.items()}


def label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 96 or not value.isprintable():
        raise ValueError("invalid label")
    return value.strip()


def validate(provider, sources):
    identifier(provider["id"])
    label(provider["name"])
    if provider["kind"] not in LEDGERS:
        raise ValueError("unknown kind")
    source = provider.get("source", MANUAL)
    if source != MANUAL and source not in sources:
        raise ValueError("unknown source")
    if "pool" in provider:
        identifier(provider["pool"])
    if "unit" in provider and provider["unit"] != "%":
        identifier(provider["unit"])
    for key in ("enabled", "public_only", "non_rollover"):
        if key in provider and type(provider[key]) is not bool:
            raise ValueError("expected boolean")
    for key in ("expires_at", "renewal_at", "starts_at", "reset_at"):
        if provider.get(key):
            provider[key] = iso(provider[key])
    for key in ("window_hours", "ttl_hours", "limit", "low_balance", "surge_min"):
        if key in provider:
            value = amount(provider[key])
            if not value and key not in ("low_balance", "surge_min"):
                raise ValueError("expected positive value")
            if key.endswith("hours") and value > 876000:
                raise ValueError("invalid duration")
    if "tasks" in provider and (not isinstance(provider["tasks"], list)
                                or not all(isinstance(task, str) for task in provider["tasks"])):
        raise ValueError("invalid tasks")
    kind = sources.get(source, {}).get("type")
    if kind == "deepseek_api":
        currency, suffix = provider["pool"].split(".")
        if {"cash": "api_cash", "grant": "expiring_grant"}[suffix] != provider["kind"]:
            raise ValueError("incorrect DeepSeek ledger")
        if provider.get("unit", currency) != currency:
            raise ValueError("incorrect currency")
    if kind == "contract_gate" and provider["kind"] != "local_guardrail":
        raise ValueError("incorrect guardrail ledger")
    return provider


class Service:
    def __init__(self, config=None, clock=now_bj):
        path = Path(config or "config.local.json").resolve()
        self.root = path.parent
        self.example = not config and not path.exists()
        if self.example:
            path = self.root / "config.example.json"
            if not path.exists():
                path = Path(__file__).with_name("config.example.json")
            if not path.exists():
                path = Path(__file__).resolve().parents[2] / "config.example.json"
        self.config = read_json(path)
        self.sources = self.config.get("sources", {})
        self.external = not self.example and self.config.get("external") is True
        self.data = self.root / "data"
        self.state = self.data / "state.json"
        self.clock = clock
        self.budget = BudgetReservationStore(self.data, clock)
        self._tokens = TokenUsage(self.root, self.data)
        self.defaults = {}
        for row in self.config["providers"]:
            validate(row, self.sources)
            if row["id"] in self.defaults:
                raise ValueError("duplicate provider")
            self.defaults[row["id"]] = row

    def _read(self):
        return read_json(self.state, {})

    def _providers(self, state):
        return {**self.defaults, **state.get("overrides", {})}

    def _cards(self, state):
        deleted = state.get("deleted", [])
        return [card for card in self.config.get("reset_cards", []) + state.get("cards", [])
                if card.get("enabled", True) and card["id"] not in deleted]

    def save_provider(self, fields, key=None):
        if not isinstance(fields, dict) or set(fields) - EDITABLE - {"id"}:
            raise ValueError("unsupported field")
        with locked(self.data):
            state = self._read()
            providers = self._providers(state)
            if key is None:
                key = identifier(fields.get("id", uuid4().hex[:12]))
                if key in providers:
                    raise ValueError("duplicate provider")
                old = {}
            else:
                old = providers[key]
            item = {k: v for k, v in {**old, **fields, "id": key}.items() if v is not None}
            validate(item, self.sources)
            changed = any(old.get(k) != item.get(k) for k in ("kind", "unit", "source", "pool", "limit"))
            if changed and old:
                if exposure(self.budget.entries(), key)[0]:
                    raise ValueError("open reservation")
                state.get("readings", {}).pop(key, None)
            state.setdefault("overrides", {})[key] = item
            write_json(self.state, state)
            return item

    def card(self, fields=None, delete=None):
        with locked(self.data):
            state = self._read()
            if delete:
                if not any(card["id"] == delete for card in self._cards(state)):
                    raise KeyError(delete)
                state.setdefault("deleted", []).append(delete)
                state["cards"] = [card for card in state.get("cards", []) if card["id"] != delete]
                result = {"deleted": delete}
            else:
                provider = self._providers(state)[fields["provider"]]
                at = iso(fields["at"])
                if instant(at) <= self.clock():
                    raise ValueError("past event")
                result = {"id": uuid4().hex, "provider": provider["id"], "at": at,
                          "title": label(fields["title"]), "source": "manual"}
                state.setdefault("cards", []).append(result)
            write_json(self.state, state)
            return result

    def _persist(self, state, rows, now):
        state.setdefault("readings", {}).update(rows)
        if rows:
            providers = self._providers(state)
            pools = {key: {k: v for k, v in providers[key].items()
                           if k in ("kind", "unit", "pool", "limit", "window_hours", "expires_at")}
                     for key in rows}
            append(self.data / "snapshots.jsonl", {"version": 1, "at": iso(now), "pools": pools, "readings": rows})
        write_json(self.state, state)

    def ingest(self, provider, report, origin="assistant"):
        with locked(self.data):
            now = self.clock()
            state = self._read()
            target = self._providers(state)[provider]
            if origin not in ("manual", "assistant") or not target.get("enabled", True):
                raise ValueError("invalid origin or disabled")
            spec = {"report": report, "origin": origin}
            row = REGISTRY[MANUAL](spec, self.root, now).collect()["default"]
            validate_reading(target, row)
            self._persist(state, {provider: row}, now)
            return row

    def refresh(self, radar_only=False, radar_min_interval=None):
        with locked(self.data, "refresh"):
            now = self.clock()
            before = self._read()
            providers = self._providers(before)
            rows = {} if radar_only else collect_all(providers.values(), self.sources, self.root, now, self.external)
            radar = self.config.get("radar", {})
            cache = before.get("radar", {})
            if self.external and radar.get("enabled"):
                cache = refresh_radar(radar, cache, now, min_interval=radar_min_interval)
            with locked(self.data):
                state = self._read()
                current = self._providers(state)
                # 等待外部 I/O 期间发生的校准或编辑优先。
                for key, row in list(rows.items()):
                    previous = state.get("readings", {}).get(key, {})
                    if current[key] != providers[key] or previous != before.get("readings", {}).get(key, {}):
                        del rows[key]
                    elif row.get("error") and previous.get("updated_at"):
                        row["updated_at"] = previous["updated_at"]
                state["radar"] = cache
                if not radar_only:
                    state["refreshed_at"] = iso(now)
                self._persist(state, rows, now)
            if not radar_only:
                self.budget.sweep_overdue()
        if not radar_only:
            # 用量采集有独立的锁。CLI 等待或缓存写入失败均不影响已完成的额度和雷达刷新。
            try:
                self._tokens.refresh(self.config.get("token_usage", {}), now, self.external)
            except Exception:
                pass
        return self.dashboard()

    def token_usage(self, range_key="7d", source="all"):
        return self._tokens.summary(self.config.get("token_usage", {}), self.clock(), self.external, range_key, source)

    def dashboard(self):
        now = self.clock()
        state = self._read()
        providers = self._providers(state)
        cache = state.get("radar", {})
        cards = self._cards(state)
        enabled = self.external and self.config.get("radar", {}).get("enabled")
        feed = cache.get("events", []) if enabled else []
        fresh = not cache.get("error") and cache.get("updated_at") and (
            now - instant(cache["updated_at"])).total_seconds() <= 86400
        events = upcoming(cards + (feed if fresh else []), now)
        pools, alerts = [], []
        entries = self.budget.entries()
        for key, spec in providers.items():
            if not spec.get("enabled", True):
                continue
            row = state.get("readings", {}).get(key, {})
            source = self.sources.get(spec.get("source"), {})
            pool = evaluate(spec, row, now, events, deepseek=source.get("type") == "deepseek_api")
            held, spent = exposure(entries, key, pool["updated_at"])
            pool.update(held=str(held), unreflected_spend=str(spent), available=None)
            if pool["remaining"] is not None:
                pool["available"] = str(max(0, amount(pool["remaining"]) - held - spent))
            pools.append(pool)
            relevant = [event for event in events if event["provider"] == key]
            if pool["surge_window"] and not relevant:
                relevant = [{"provider": key, "at": pool["deadline"], "title": pool["name"],
                             "seconds": pool["countdown"], "source": "window",
                             "id": key + "@" + pool["deadline"]}]
            for event in relevant:
                plan = surge_plan(pool, self.config.get("backlog", [])) if pool["surge_window"] else []
                alerts.append({**event, "plan": plan})
        ranking = ("surge_alert", "tight", "stale_unknown", "renewal_soon", "surplus", "healthy")
        status = next((s for s in ranking if any(p["status"] == s for p in pools)), "stale_unknown")
        return {"now": iso(now), "example": self.example, "external": self.external,
                "token_usage_today": self._tokens.today(self.config.get("token_usage", {}), now, self.external),
                "refreshed_at": state.get("refreshed_at"), "status": status,
                "sources": {name: cfg["type"] for name, cfg in self.sources.items()},
                "providers": [{k: v for k, v in spec.items() if k in EDITABLE or k == "id"}
                              for spec in providers.values()],
                "pools": pools, "ledgers": overview(pools), "cards": cards,
                "alerts": sorted(alerts, key=lambda item: item["seconds"]),
                "history": _history(self.data / "snapshots.jsonl", providers),
                "radar": {"events": feed, "updated_at": cache.get("updated_at"), "error": cache.get("error"),
                          "feeds": cache.get("feeds", []) if enabled else [],
                          "monitor": cache.get("monitor") if enabled else None,
                          "outage": cache.get("outage") if enabled else None,
                          "recent": cache.get("recent", []) if enabled else [],
                          "signals": cache.get("signals", []) if enabled else []}}

    def recommend(self, **kwargs):
        return recommend_dispatch(self.dashboard()["pools"], **kwargs)

    def reservation(self, action, fields):
        if action == "reserve":
            with locked(self.data):
                pools = self.dashboard()["pools"]
                key = fields["provider"]
                pool = next((p for p in pools if p["id"] == key), None)
                if not pool or pool["remaining"] is None:
                    raise ValueError("unknown capacity")
                if pool["kind"] == "api_cash" and fields.get("cash_authorized") is not True:
                    raise PermissionError("cash denied")
                if fields.get("unit", pool["unit"]) != pool["unit"]:
                    raise ValueError("unit mismatch")
                return self.budget.reserve(key, fields["held"], pool["remaining"], unit=pool["unit"],
                                           observed_at=pool["updated_at"], reservation_id=fields.get("reservation_id"))
        if action == "release_unsubmitted":
            return self.budget.release_unsubmitted(**fields)
        if action == "settle":
            trusted = self.config.get("receipts", {}).get(fields["receipt_id"])
            if not trusted or trusted["reservation_id"] != fields["reservation_id"] or (
                amount(trusted["actual"]) != amount(fields["actual"])
            ):
                raise PermissionError("untrusted receipt")
            return self.budget.settle(**fields)
        if action == "sweep_overdue":
            return self.budget.sweep_overdue()
        raise KeyError(action)

    def digest(self, send=False, urgent=False, lang="zh"):
        if lang not in ("zh", "en") or type(send) is not bool:
            raise ValueError("invalid delivery")
        if send and not self.external:
            raise PermissionError("external disabled")
        dashboard = self.dashboard()
        return [notify(dashboard, self.data, self.config.get("notifications", {}), send=send,
                       event=event, lang=lang, now=self.clock())
                for event in (dashboard["alerts"] if urgent else [None])]
