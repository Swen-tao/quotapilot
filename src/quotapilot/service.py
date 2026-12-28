"""CLI、HTTP 和 MCP 的共同应用层。可信连接配置与界面编辑字段分离。"""

import hashlib
import json
import math
import os
import stat
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from . import workplan
from .collectors import REGISTRY, collect_all
from .health_engine import evaluate, overview
from .models import LEDGERS, MANUAL, amount, identifier, instant, iso, now_bj, percent, validate_reading
from .notifier import notify
from .paios_contract import BudgetReservationStore, _resolve_pair_id, exposure, recommend_dispatch
from .reset_radar import (REVIEW_CAP, public_task_card, radar_timeline, ranked_surge_cards,
                          refresh_radar, upcoming, valid_surge_card)
from .storage import append, locked, read_json, write_json
from .token_usage import TokenUsage

AGY_WINDOWS = {"antigravity": "5h", "antigravity-week": "weekly"}
AGY_HINTS = {
    "agy_disabled": "尚未开启 Antigravity 只读查询，请在本机设置 allow_agy_usage。",
    "agy_configuration": "请核对 Antigravity 设置，五小时和周额度应来自同一组 Gemini 订阅。",
    "not_found": "未找到 agy，请检查本机安装路径。",
    "timeout": "查询超时，稍后再查。本次不使用旧余额。",
    "command_failed": "请检查 agy 版本和 Google 账号登录状态。仅使用 API 密钥不能查订阅。",
    "policy_denied": "当前系统没有运行 agy 的权限。",
    "invalid_response": "未取得完整额度，请用 agy 1.5.22 或更新版本检查订阅和登录状态。",
}

EDITABLE = {"name", "kind", "enabled", "unit", "limit", "source", "pool", "window_hours",
            "expires_at", "renewal_at", "ttl_hours", "public_only", "non_rollover", "tasks",
            "low_balance", "surge_min", "starts_at", "reset_at"}
_EXTERNAL_JSON_LIMIT = 2_000_000


def _has_link(path):
    # 在 resolve 消去链接前逐级检查。Windows 目录联接也属于重解析点。
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0):
            return True
    return False


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def _review_item_hash(item):
    # 绑定完整原始记录，包含 task_id、ref、summary_path 等未展示字段。忽略外部自报的指纹。
    content = {k: v for k, v in item.items() if k != "item_hash"}
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _finite_json_number(text):
    # parse_constant 拦截非标准常量，parse_float 还需拦截 1e999 一类溢出。
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def _task_limits(doc, source, errors):
    """先逐来源校验，再按优先级取值，避免高优先级配置掩盖收件箱错误。"""
    limits = {}
    for key, maximum in (("review_cap", REVIEW_CAP), ("max_surge_dispatch", 4)):
        if key not in doc:
            continue
        value = doc[key]
        if type(value) is not int or not 1 <= value <= maximum:
            errors.append(f"{source}_{key}_invalid")
        else:
            limits[key] = value
    return limits


def _usable_task_pool(pool):
    return (pool["status"] not in ("stale_unknown", "tight") and not pool.get("dispatch_blocked")
            and pool["kind"] != "local_guardrail" and pool["available"] is not None
            and amount(pool["available"]) > 0)


def _ample_task_pool(pool):
    if not _usable_task_pool(pool) or pool["status"] not in ("surplus", "surge_alert"):
        return False
    # 重置事件可覆盖偏紧状态。按实际可用量复核健康引擎的 30% 冲刺线及 15 点超前消耗线。
    limit = pool["limit"] or (100 if pool["unit"] == "%" else None)
    if not limit:
        return False
    available_pct = amount(pool["available"]) * 100 / amount(limit)
    if pool["elapsed_pct"] is None:
        return available_pct >= 30
    pace_delta = 100 - available_pct - amount(pool["elapsed_pct"])
    return pace_delta <= -20 or (available_pct >= 30 and pace_delta < 15)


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


def _agy_reading(row, provider, source):
    return (row.get("source") == provider.get("source") and row.get("agy_sample")
            and row.get("agy_group") == source.get("group", "gemini")
            and row.get("agy_window") == provider.get("pool"))


def _agy_ttl_end(updated_at, ttl_hours):
    return instant(updated_at) + timedelta(seconds=float(ttl_hours) * 3600)


def _history(path, providers, sources):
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
            source = sources.get(current.get("source"), {})
            if source.get("type") == "agy_usage" and not _agy_reading(row, current, source):
                continue
            # 没有池标识的旧快照只能归入默认池，不能借用当前的具名窗口。
            spec = specs.get(key, current if current.get("pool", "default") == "default" else None)
            if not isinstance(spec, dict) or spec.get("pool", "default") != current.get("pool", "default"):
                continue
            if any(k in spec and spec[k] != current.get(k) for k in ("kind", "unit")):
                continue
            if row.get("unit") and current.get("unit") and row["unit"] != current["unit"]:
                continue
            try:
                point = _point(at, row, spec)
            except (TypeError, ValueError, ArithmeticError):
                continue
            # 截取最近 24 点前按池去重。同一时刻若有不同读数，按各自最后出现的顺序保留。
            points = groups.setdefault(key, {})
            # 等值金额按十进制去重，输出保留最后一次观测的精度。
            balance = Decimal(point["remaining"]) if point["remaining"] is not None else None
            identity = (at, point["remaining_pct"], balance)
            points.pop(identity, None)
            points[identity] = point
    return {key: sorted(points.values(), key=lambda row: row["at"])[-24:] for key, points in groups.items()}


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
    if kind == "agy_usage":
        hours = {"5h": 5, "weekly": 168}.get(provider.get("pool"))
        if (not hours or provider["kind"] != "subscription" or provider.get("unit", "%") != "%"
                or provider.get("window_hours", hours) != hours or "limit" in provider or "reset_at" in provider):
            raise ValueError("expected an Antigravity subscription window")
        provider.setdefault("ttl_hours", 1)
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
        self.allow_notifications = not self.example and self.config.get("allow_notifications", True) is True
        self.allow_ledger_writes = not self.example and self.config.get("allow_ledger_writes", True) is True
        self.allow_agy_usage = not self.example and self.config.get("allow_agy_usage", self.external) is True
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

    def _optional_config_path(self, key):
        if key not in self.config:
            return None, None
        value = self.config[key]
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            return None, f"{key}_invalid"
        path = Path(value)
        return (path if path.is_absolute() else self.root / path), None

    @staticmethod
    def _read_external_json(path):
        try:
            if _has_link(path):
                return None, "invalid"
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                return None, "invalid"
            if info.st_size > _EXTERNAL_JSON_LIMIT:
                return None, "too_large"
            with path.open("rb") as handle:
                if not os.path.samestat(info, os.fstat(handle.fileno())):
                    return None, "invalid"
                raw = handle.read(_EXTERNAL_JSON_LIMIT + 1)
            if len(raw) > _EXTERNAL_JSON_LIMIT:
                return None, "too_large"
            return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object,
                              parse_constant=_finite_json_number, parse_float=_finite_json_number), None
        except FileNotFoundError:
            return None, "missing"
        except PermissionError:
            return None, "permission"
        except OSError:
            return None, "io_error"
        except (ValueError, TypeError, RecursionError):
            return None, "invalid"

    def _review_writable(self, path):
        if not path.name or (os.name == "nt" and ":" in path.name):
            return False  # NTFS 命名数据流不是独立的收件箱文件。
        # 锁与目标同目录。拒绝已有锁链接，避免 locked() 跟随它在别处创建文件。
        if _has_link(path) or _has_link(path.with_name(path.name + ".lock")):
            return False
        target = path.resolve()
        if any(part.rstrip(" .").casefold() == ".git" for part in (*path.parts, *target.parts)):
            return False
        if target.is_relative_to(self.data):
            return True
        if self.config.get("allow_review_inbox_write") is not True:
            return False
        if any(not name.endswith(".local.json") or name == ".local.json" for name in (path.name, target.name)):
            return False
        directory, error = self._optional_config_path("review_inbox_writable_dir")
        if error:
            return False
        return directory is None or (not _has_link(directory) and directory.is_dir()
                                     and target.is_relative_to(directory.resolve(strict=True)))

    def _read_review_inbox(self, path):
        doc, err = self._read_external_json(path)
        if err:
            return None, [], "review_inbox_" + err
        if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
            return None, [], "review_inbox_invalid"

        opened, seen = [], set()
        invalid = duplicate = False
        for item in doc["items"]:
            if not isinstance(item, dict):
                invalid = True
                continue
            item_id = item.get("id")
            if isinstance(item_id, str) and item_id.strip():
                if item_id in seen:
                    duplicate = True
                seen.add(item_id)
            elif item.get("status") == "open":
                invalid = True
            if item.get("status") == "open":
                opened.append(item)
            elif item.get("status") not in ("approved", "discarded", "closed"):
                invalid = True
        errors = []
        if invalid:
            errors.append("review_inbox_invalid")
        if duplicate:
            errors.append("review_inbox_duplicate_id")
        return doc, opened, "; ".join(errors) or None

    def _surge_inputs(self, now, state, pools):
        errors = []
        inbox_errors = []
        opened = []
        source = "backlog"
        tasks = self.config.get("backlog", [])
        pool_doc = None
        inbox_doc = None

        pool_path, pool_path_err = self._optional_config_path("task_pool_file")
        if pool_path_err:
            errors.append(pool_path_err)
            source = "task_pool_file"
        elif pool_path is not None:
            source = "task_pool_file"
            doc, err = self._read_external_json(pool_path)
            if err:
                errors.append("task_pool_" + err)
            elif not isinstance(doc, dict) or not isinstance(doc.get("tasks"), list):
                errors.append("task_pool_invalid")
            else:
                pool_doc = doc
                tasks = []
                for row in doc["tasks"]:
                    if (not valid_surge_card(row) or "valid_until" not in row or row.get("providers") == []
                            or row.get("status") not in ("ready", "running", "awaiting_review", "done",
                                                         "parked", "expired", "needs_refresh", "discarded")):
                        if "task_pool_invalid" not in errors:
                            errors.append("task_pool_invalid")
                    elif row["status"] == "ready":
                        tasks.append(row)

        inbox_path, inbox_path_err = self._optional_config_path("review_inbox_file")
        if inbox_path_err:
            inbox_errors.append(inbox_path_err)
            source = "review_inbox_file"
        elif inbox_path is not None:
            source = "review_inbox_file"
            inbox_doc, opened, err = self._read_review_inbox(inbox_path)
            if err:
                inbox_errors.append(err)

        if not isinstance(tasks, list):
            tasks = []
        config_limits = _task_limits(self.config, "config", errors)
        pool_limits = _task_limits(pool_doc or {}, "task_pool", errors)
        inbox_limits = _task_limits(inbox_doc or {}, "review_inbox", inbox_errors)
        cap = (config_limits.get("review_cap") or inbox_limits.get("review_cap")
               or pool_limits.get("review_cap") or REVIEW_CAP)
        max_dispatch = None
        if "task_pool_file" in self.config or "max_surge_dispatch" in self.config:
            max_dispatch = config_limits.get("max_surge_dispatch") or pool_limits.get("max_surge_dispatch") or 2
        silenced = state.get("task_pool_allow_expire") == iso(now)[:10]
        # 整份池文件不可读时无法确认上限。单张坏卡仍单独过滤，不影响其他有效卡。
        unreadable_pool = "task_pool_file" in self.config and pool_doc is None
        invalid_cap = any("review_cap" in doc and "review_cap" not in valid
                          for doc, valid in ((self.config, config_limits), (pool_doc or {}, pool_limits)))
        gate = {"open_count": len(opened), "cap": cap,
                "mainline_locked": unreadable_pool or invalid_cap or bool(inbox_errors) or len(opened) >= cap,
                "allow_expire_hint": not silenced and any(_ample_task_pool(pool) for pool in pools),
                "source": source, "error": "; ".join(errors + inbox_errors) or None}
        if "task_pool_allow_expire" in state:
            gate["allow_expire_today"] = silenced
        # 不给损坏或重复的记录生成可写按钮。
        reviews = []
        if opened and not inbox_errors:
            # 已转入待审的任务可能已不在 ready 队列中。
            rows = pool_doc["tasks"] if pool_doc else tasks
            private_ids = {row["id"] for row in rows if isinstance(row, dict)
                           and isinstance(row.get("id"), str) and row.get("privacy", "public") != "public"}
            fields = ("id", "title", "status", "repo", "ref", "created_at", "privacy")
            for item in opened:
                review = {k: item[k] for k in fields if k in item}
                if isinstance(item.get("task_id"), str) and item["task_id"] in private_ids:
                    review["privacy"] = "private"
                review["item_hash"] = _review_item_hash(item)
                reviews.append(review)
        return gate, tasks, reviews, max_dispatch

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
                state.get("ledger_cutoffs", {}).pop(key, None)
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
        readings = state.setdefault("readings", {})
        providers = self._providers(state)
        cutoffs = state.get("ledger_cutoffs", {})
        for key, row in rows.items():
            previous = readings.get(key, {})
            stamp = previous.get("updated_at") or previous.get("ledger_source_at")
            fixed = previous.get("ledger_observed_at")
            # 替换读数前保存偏快样本的首次采样时间。只保留仍在 TTL 内的分界，不缓存余额。
            if fixed and stamp and fixed != stamp:
                cutoffs.setdefault(key, {}).setdefault(previous["source"], {})[stamp] = fixed
            if key in cutoffs:
                ttl = timedelta(hours=float(providers[key].get("ttl_hours", 24)))
                for source, times in cutoffs[key].items():
                    cutoffs[key][source] = {t: at for t, at in times.items() if now - instant(t) <= ttl}
            if row.get("error"):
                if fixed and stamp and fixed != stamp and previous.get("source") == row.get("source"):
                    rows[key] = {**row, "ledger_source_at": stamp, "ledger_observed_at": fixed}
            elif row.get("updated_at"):
                known = cutoffs.get(key, {}).get(row["source"], {})
                sampled = known.get(row["updated_at"]) or self._exposure_observed_at(row, row["updated_at"], now)
                if row.get("agy_sample") or sampled != row["updated_at"]:
                    rows[key] = {**row, "ledger_observed_at": sampled}
        if cutoffs:
            state["ledger_cutoffs"] = cutoffs
        readings.update(rows)
        if rows:
            pools = {key: {k: v for k, v in providers[key].items()
                           if k in ("kind", "unit", "pool", "limit", "window_hours", "expires_at")}
                     for key in rows}
            append(self.data / "snapshots.jsonl", {"version": 1, "at": iso(now), "pools": pools, "readings": rows},
                   separate_tail=True)
        write_json(self.state, state)

    def ingest(self, provider, report, origin="assistant"):
        with locked(self.data):
            now = self.clock()
            state = self._read()
            target = self._providers(state)[provider]
            if origin not in ("manual", "assistant") or not target.get("enabled", True):
                raise ValueError("invalid origin or disabled")
            if self.sources.get(target.get("source"), {}).get("type") == "agy_usage":
                raise ValueError("Antigravity 订阅只接受 agy 查询结果")
            spec = {"report": report, "origin": origin}
            row = REGISTRY[MANUAL](spec, self.root, now).collect()["default"]
            validate_reading(target, row)
            self._persist(state, {provider: row}, now)
            return row

    def _agy_source(self, providers):
        """飞书和工作建议仅使用约定的 Gemini 组，防止混用账号、手工读数或本机计数。"""
        names = set()
        for key, window in AGY_WINDOWS.items():
            target = providers.get(key, {})
            name = target.get("source")
            source = self.sources.get(name, {})
            if (not target.get("enabled", True) or target.get("pool") != window
                    or source.get("type") != "agy_usage" or source.get("group", "gemini") != "gemini"):
                return None
            names.add(name)
        return names.pop() if len(names) == 1 else None

    def _collect(self, providers, now, agy_only, sample):
        if agy_only:
            if not self._agy_source(providers):
                return {}
            targets = [providers[key] for key in AGY_WINDOWS]
            rows = {}
        else:
            targets, other = [], []
            for spec in providers.values():
                kind = self.sources.get(spec.get("source"), {}).get("type")
                (targets if kind == "agy_usage" else other).append(spec)
            rows = collect_all(other, self.sources, self.root, now, self.external)
        if self.allow_agy_usage and targets:
            # 即便单独授权，也绝不把外部访问权限传给其他采集器。
            readings = collect_all(targets, self.sources, self.root, now, True)
            for key, row in readings.items():
                source = self.sources[providers[key]["source"]]
                row.update(agy_group=source.get("group", "gemini"), agy_window=providers[key]["pool"],
                           agy_sample=sample)
            rows.update(readings)
        return rows

    def refresh(self, radar_only=False, radar_min_interval=None, *, agy_only=False):
        with locked(self.data, "refresh"):
            now = self.clock()
            before = self._read()
            providers = self._providers(before)
            sample = uuid4().hex
            rows = {} if radar_only else self._collect(providers, now, agy_only, sample)
            radar = self.config.get("radar", {})
            cache = before.get("radar", {})
            if not agy_only and self.external and radar.get("enabled"):
                cache = refresh_radar(radar, cache, now, min_interval=radar_min_interval)
            with locked(self.data):
                state = self._read()
                current = self._providers(state)
                # 等待外部 I/O 期间发生的校准或编辑优先。
                for key, row in list(rows.items()):
                    previous = state.get("readings", {}).get(key, {})
                    if current[key] != providers[key] or previous != before.get("readings", {}).get(key, {}):
                        del rows[key]
                    elif row.get("error") and not row.get("agy_sample") and previous.get("updated_at"):
                        row["updated_at"] = previous["updated_at"]
                if not agy_only:
                    state["radar"] = cache
                    if not radar_only:
                        state["refreshed_at"] = iso(now)
                if rows or not agy_only:
                    self._persist(state, rows, now)
            if agy_only or radar_only:
                # 在刷新锁内读取本次采样，定向查询只展示已有的 Token 缓存。
                return self.dashboard(agy_sample=sample if agy_only else None)
            if self.allow_ledger_writes:
                self.budget.sweep_overdue()
        # 用量采集有独立的锁。CLI 等待或缓存写入失败均不影响已完成的额度和雷达刷新。
        try:
            self._tokens.refresh(self.config.get("token_usage", {}), now, self.external)
        except Exception:
            pass
        return self.dashboard()

    def agy_usage(self):
        """单独刷新 Gemini 两个窗口。仅向调用者返回这两个窗口和工作建议。"""
        dash = self.refresh(agy_only=True)
        pools = [pool for pool in dash["pools"] if pool["id"] in AGY_WINDOWS]
        advice = workplan.advice(dash, self.config.get("workplan", {}), instant(dash["now"]))
        errors = [pool["error"] for pool in pools if pool["error"]]
        if len(pools) != len(AGY_WINDOWS):
            errors.insert(0, "agy_configuration")
        text = advice["text"]
        if errors and not any(pool["remaining_pct"] == 0 for pool in pools):
            text = AGY_HINTS.get(errors[0], "本次额度未核实，请稍后重查。") + "\n" + text
        result = {"ok": not errors, "now": dash["now"], "pools": pools, "advice": advice, "text": text}
        if errors:
            result["error"] = errors[0]
        return result

    def token_usage(self, range_key="7d", source="all"):
        return self._tokens.summary(self.config.get("token_usage", {}), self.clock(), self.external, range_key, source)

    def dashboard(self, *, agy_sample=None):
        dashboard, _, _ = self._dashboard_and_tasks(agy_sample)
        return dashboard

    def _dashboard_and_tasks(self, agy_sample=None):
        """同一时刻、同一份读数和审核队列，原始任务与待审详情不进入公开看板。"""
        now = self.clock()
        state = self._read()
        if not isinstance(state, dict):
            raise ValueError("invalid state")
        providers = self._providers(state)
        cache = state.get("radar", {})
        cards = [{**card, "at": iso(card["at"])} for card in self._cards(state)]
        enabled = self.external and self.config.get("radar", {}).get("enabled")
        feed, feeds = radar_timeline(cache, now) if enabled else ([], [])
        fresh = not cache.get("error") and cache.get("updated_at") and (
            now - instant(cache["updated_at"])).total_seconds() <= 86400
        events = upcoming(cards + (feed if fresh else []), now)
        pools, alerts = [], []
        # 旧本地摘要和手工池也可能使用这两个 ID。定向查询始终要求真实的双窗配置。
        require_agy = agy_sample is not None or any(
            self.sources.get(providers.get(key, {}).get("source"), {}).get("type") == "agy_usage"
            for key in AGY_WINDOWS)
        invalid_agy = require_agy and not self._agy_source(providers)
        agy_groups = {}
        entries = self.budget.entries()
        for key, spec in providers.items():
            if not spec.get("enabled", True):
                continue
            row = state.get("readings", {}).get(key, {})
            source = self.sources.get(spec.get("source"), {})
            is_agy = source.get("type") == "agy_usage"
            if key in AGY_WINDOWS and invalid_agy:
                row = {"error": "agy_configuration"}
            elif is_agy:
                if not self.allow_agy_usage:
                    row = {"error": "agy_disabled"}
                elif not _agy_reading(row, spec, source) or (agy_sample and row["agy_sample"] != agy_sample):
                    row = {"error": "unobserved"}
                elif (not row.get("error") and row.get("updated_at")
                      and now >= _agy_ttl_end(row["updated_at"], spec["ttl_hours"])):
                    # 双窗与存储层使用同一个排他截止点，普通单池仍允许恰好达到 TTL。
                    row = {**row, "error": "outdated"}
            pool = evaluate(spec, row, now, events, deepseek=source.get("type") == "deepseek_api")
            held, spent = exposure(entries, key, self._exposure_observed_at(row, pool["updated_at"], now))
            pool.update(held=str(held), unreflected_spend=str(spent), available=None)
            if pool["remaining"] is not None:
                pool["available"] = str(max(0, amount(pool["remaining"]) - held - spent))
            pools.append(pool)
            if is_agy:
                pool["usage_only"] = True
                agy_groups.setdefault(spec["source"], []).append((pool, row.get("agy_sample")))
        # 保留每个窗口的真实读数。推荐、预占和冲刺需要同一次查询的两个窗口都可用。
        for group in agy_groups.values():
            if (len(group) == 2 and {p["pool"] for p, _ in group} == {"5h", "weekly"}
                    and len({stamp for _, stamp in group}) == 1
                    and all(p["status"] not in ("stale_unknown", "tight")
                            and p["available"] and amount(p["available"]) > 0 for p, _ in group)):
                continue
            for pool, _ in group:
                pool.update(dispatch_blocked=True, surge_window=False,
                            advice={"zh": "五小时和周额度都可用时才能派单。",
                                    "en": "Both Antigravity windows must be available."})
                if pool["status"] == "surge_alert":
                    pool["status"] = "healthy"
        review_gate, surge_tasks, open_reviews, max_dispatch = self._surge_inputs(now, state, pools)
        silenced = review_gate.get("allow_expire_today", False)
        for pool in pools:
            key = pool["id"]
            relevant = [event for event in events if event["provider"] == key]
            if pool["surge_window"] and not relevant:
                relevant = [{"provider": key, "at": pool["deadline"], "title": pool["name"],
                             "seconds": pool["countdown"], "source": "window",
                             "id": key + "@" + pool["deadline"]}]
            for event in relevant:
                alert = {**event, "plan": []}
                if silenced:
                    alert["silenced_today"] = True
                elif pool["surge_window"] and _usable_task_pool(pool):
                    plan = ranked_surge_cards(
                        surge_tasks, pool=pool, mainline_locked=review_gate["mainline_locked"],
                        max_items=max_dispatch, now=now)
                    alert["plan"] = [public_task_card(item) for item in plan]
                alerts.append(alert)
        ranking = ("surge_alert", "tight", "stale_unknown", "renewal_soon", "surplus", "healthy")
        status = next((s for s in ranking if any(p["status"] == s for p in pools)), "stale_unknown")
        dashboard = {
            "now": iso(now), "example": self.example, "external": self.external,
            "token_usage_today": self._tokens.today(self.config.get("token_usage", {}), now, self.external),
            "allow_agy_usage": self.allow_agy_usage, "refreshed_at": state.get("refreshed_at"), "status": status,
            "sources": {name: cfg["type"] for name, cfg in self.sources.items()},
            "providers": [{k: v for k, v in spec.items() if k in EDITABLE or k == "id"}
                          for spec in providers.values()],
            "pools": pools, "ledgers": overview(pools), "cards": cards,
            "review_gate": review_gate,
            "alerts": sorted(alerts, key=lambda item: instant(item["at"])),
            "history": _history(self.data / "snapshots.jsonl", providers, self.sources),
            "radar": {"events": feed, "updated_at": cache.get("updated_at"), "error": cache.get("error"),
                      "feeds": feeds,
                      "monitor": cache.get("monitor") if enabled else None,
                      "outage": cache.get("outage") if enabled else None,
                      "recent": cache.get("recent", []) if enabled else [],
                      "signals": cache.get("signals", []) if enabled else []}
        }
        return dashboard, surge_tasks, open_reviews

    def task_pool_view(self, provider_id=None, max_items=2, *, private=False):
        """仅显式 private=True 的本机直连调用可看原文。看板、飞书与通知默认脱敏。"""
        dashboard, tasks, open_reviews = self._dashboard_and_tasks()
        gate = dashboard["review_gate"]
        silenced = gate.get("allow_expire_today", False)
        limit = max_items if type(max_items) is int and max_items > 0 else 2
        if provider_id is None:
            pools = [pool for pool in dashboard["pools"] if _usable_task_pool(pool)]
        else:
            # 显式指定来源时保留按配置预览卡片的能力。
            pools = [spec for spec in dashboard["providers"] if spec["id"] == provider_id]
        cards = [] if silenced else ranked_surge_cards(
            tasks, pools=pools, mainline_locked=gate["mainline_locked"], max_items=limit, now=dashboard["now"])
        if private is not True:
            cards = [public_task_card(item) for item in cards]
            open_reviews = [public_task_card(item) for item in open_reviews]
        hint = None if pools else "当前没有可用的额度池，请先核实额度。"
        return {"review_gate": gate, "cards": cards, "open_reviews": open_reviews,
                "silenced_today": silenced, "hint": "今日已选择放任过期，不再催促" if silenced else hint}

    def _review_target(self, path, item_id, expected_hash=None):
        if not self._review_writable(path):
            return None, None, "review_inbox_write_forbidden"
        doc, opened, error = self._read_review_inbox(path)
        if doc is None:
            return None, None, error
        matches = [item for item in opened if item.get("id") == item_id]
        if len(matches) != 1:
            return None, None, "duplicate_item_id" if matches else "unknown_item"
        limit_errors = []
        _task_limits(doc, "review_inbox", limit_errors)
        if error or limit_errors:
            return None, None, error or "; ".join(limit_errors)
        if expected_hash is not None and expected_hash != _review_item_hash(matches[0]):
            return None, None, "stale_review_item"
        return doc, matches[0], None

    def _gate_after_write(self, now, state=None):
        # 原子替换已完成。看板刷新失败时保留写入回执，不把已完成的动作引导到重试。
        try:
            return self.dashboard()["review_gate"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            gate, *_ = self._surge_inputs(now, state or {}, ())
            gate["error"] = "; ".join(filter(None, (gate["error"], "dashboard_unavailable")))
            return gate

    def close_review_item(self, item_id, resolution="approved", expected_hash=None):
        if not self.allow_ledger_writes:
            return {"ok": False, "error": "ledger_writes_disabled"}
        if resolution not in ("approved", "discarded"):
            return {"ok": False, "error": "invalid_resolution"}
        path, path_err = self._optional_config_path("review_inbox_file")
        if path_err or path is None:
            return {"ok": False, "error": path_err or "review_inbox_unconfigured"}
        if not isinstance(item_id, str) or not item_id.strip():
            return {"ok": False, "error": "unknown_item"}
        try:
            # 预检只用于无副作用地拒绝。取得共享文件锁后重新验证路径、限制、记录和指纹。
            _, _, error = self._review_target(path, item_id, expected_hash)
            if error:
                return {"ok": False, "error": error}
            with locked(path.parent, path.name):
                doc, target, error = self._review_target(path, item_id, expected_hash)
                if error:
                    return {"ok": False, "error": error}
                target["status"] = resolution
                now = self.clock()
                doc["updated_at"] = iso(now)
                write_json(path, doc)
        except PermissionError:
            return {"ok": False, "error": "review_inbox_permission"}
        except OSError:
            return {"ok": False, "error": "review_inbox_io_error"}
        except (ValueError, RecursionError):
            return {"ok": False, "error": "review_inbox_invalid"}
        return self._gate_after_write(now)

    def allow_task_expire(self):
        if not self.allow_ledger_writes:
            return {"ok": False, "error": "ledger_writes_disabled"}
        try:
            with locked(self.data):
                now = self.clock()
                today = iso(now)[:10]
                state = self._read()
                if not isinstance(state, dict):
                    return {"ok": False, "error": "state_invalid"}
                state["task_pool_allow_expire"] = today
                write_json(self.state, state)
        except PermissionError:
            return {"ok": False, "error": "state_permission"}
        except OSError:
            return {"ok": False, "error": "state_io_error"}
        except (ValueError, RecursionError):
            return {"ok": False, "error": "state_invalid"}
        return {"ok": True, "date": today, "review_gate": self._gate_after_write(now, state)}

    def recommend(self, **kwargs):
        pools = self.dashboard()["pools"]
        result = recommend_dispatch([pool for pool in pools if not pool.get("dispatch_blocked")], **kwargs)
        result["blocked"].extend({"id": pool["id"], "reasons": ["agy_pair_not_ready"]}
                                 for pool in pools if pool.get("dispatch_blocked"))
        # 两个时间窗是同一订阅的限制。仅两者均符合本次用途时推荐一次。
        if any(p["id"] in AGY_WINDOWS and p.get("usage_only") for p in pools):
            choices = result["recommendations"]
            accepted = {item["id"] for item in choices if item["id"] in AGY_WINDOWS}
            if accepted != set(AGY_WINDOWS):
                result["blocked"].extend({"id": key, "reasons": ["agy_pair_not_ready"]}
                                         for key in sorted(accepted))
                accepted.clear()
            result["recommendations"] = [item for item in choices if item["id"] not in AGY_WINDOWS
                                         or (accepted and item["id"] == "antigravity")]
        return result

    def _agy_pair_mode(self, providers=None):
        return bool(self._agy_source(providers if providers is not None else self._providers(self._read())))

    def _agy_usage_pool(self, key, providers=None):
        spec = (providers if providers is not None else self._providers(self._read())).get(key) or {}
        return self.sources.get(spec.get("source"), {}).get("type") == "agy_usage"

    def _exposure_observed_at(self, row, observed_at, now=None):
        fixed = row.get("ledger_observed_at") if isinstance(row, dict) else None
        if fixed:
            return fixed
        if not observed_at:
            return observed_at
        now = self.clock() if now is None else now
        return iso(now) if instant(observed_at) > instant(now) else observed_at

    @staticmethod
    def _pool_valid_until(pool):
        bounds = []
        ttl = pool.get("ttl_hours")
        if pool.get("updated_at") is not None and ttl is not None:
            bounds.append(_agy_ttl_end(pool["updated_at"], ttl))
        for stamp in (pool.get("reset_at"), pool.get("expires_at"), pool.get("deadline")):
            if stamp:
                bounds.append(instant(stamp))
        return iso(min(bounds)) if bounds else None

    def _pair_hold(self, fields, *names):
        for name in names:
            if name in fields and fields[name] is not None:
                size = amount(fields[name])
                if not size:
                    raise ValueError("empty hold")
                return fields[name]
        raise ValueError("empty hold")

    def _agy_windows_ready(self, pools, readings, now):
        short, week = pools.get("antigravity"), pools.get("antigravity-week")
        sample_5h = readings.get("antigravity", {}).get("agy_sample")
        sample_week = readings.get("antigravity-week", {}).get("agy_sample")
        if not short or not week or not sample_5h or sample_5h != sample_week:
            raise ValueError("unknown capacity")
        for pool in (short, week):
            if (pool.get("dispatch_blocked") or pool["remaining"] is None
                    or pool["status"] in ("tight", "stale_unknown")):
                raise ValueError("unknown capacity")
            for stamp in (pool.get("reset_at"), pool.get("expires_at"), pool.get("deadline")):
                if stamp and instant(stamp) <= instant(now):
                    raise ValueError("unknown capacity")
            ttl = pool.get("ttl_hours")
            if pool.get("updated_at") is not None and ttl is not None:
                updated = instant(pool["updated_at"])
                if (instant(now) - updated).total_seconds() < -60 or instant(now) >= _agy_ttl_end(updated, ttl):
                    raise ValueError("unknown capacity")
        return short, week

    def _pair_action_id(self, fields):
        pair_id = _resolve_pair_id(fields.get("reservation_id"), fields.get("group_id"))
        if not pair_id:
            raise KeyError("group_id")
        return pair_id

    def _reserve_agy_pair(self, fields):
        pair_id = _resolve_pair_id(fields.get("reservation_id"), fields.get("group_id"))
        with locked(self.data):
            state = self._read()
            providers = self._providers(state)
            if not self._agy_pair_mode(providers):
                raise ValueError("agy pair not configured")
            readings = state.get("readings", {})
            pools = {pool["id"]: pool for pool in self.dashboard()["pools"]}
            self._agy_windows_ready(pools, readings, self.clock())
            short, week = pools["antigravity"], pools["antigravity-week"]
            if (fields.get("unit", "%") != "%" or short["unit"] != "%" or week["unit"] != "%"):
                raise ValueError("unit mismatch")
            held_5h = self._pair_hold(fields, "held_5h", "short_held")
            held_week = self._pair_hold(fields, "held_week", "weekly_held")
            fresh = {pool["id"]: pool for pool in self.dashboard()["pools"]}
            fresh_readings = self._read().get("readings", {})
            short, week = self._agy_windows_ready(fresh, fresh_readings, self.clock())
            return self.budget.reserve_agy_pair(
                held_5h, held_week, short["remaining"], week["remaining"], unit="%",
                observed_at_5h=self._exposure_observed_at(fresh_readings.get("antigravity"), short["updated_at"]),
                observed_at_week=self._exposure_observed_at(fresh_readings.get("antigravity-week"), week["updated_at"]),
                valid_until_5h=self._pool_valid_until(short),
                valid_until_week=self._pool_valid_until(week),
                reservation_id=pair_id)

    def reservation(self, action, fields):
        if not self.allow_ledger_writes:
            raise PermissionError("ledger writes disabled")
        if action == "reserve":
            with locked(self.data):
                pools = self.dashboard()["pools"]
                key = fields["provider"]
                if self._agy_usage_pool(key):
                    raise ValueError("agy pair requires reserve_agy_pair")
                pool = next((p for p in pools if p["id"] == key), None)
                if not pool or pool.get("dispatch_blocked") or pool["remaining"] is None:
                    raise ValueError("unknown capacity")
                if pool["kind"] == "api_cash" and fields.get("cash_authorized") is not True:
                    raise PermissionError("cash denied")
                if fields.get("unit", pool["unit"]) != pool["unit"]:
                    raise ValueError("unit mismatch")
                state = self._read()
                row = state.get("readings", {}).get(key, {})
                spec = self._providers(state)[key]
                return self.budget._reserve(
                    key, fields["held"], pool["remaining"], unit=pool["unit"],
                    observed_at=self._exposure_observed_at(row, pool["updated_at"]),
                    reservation_id=fields.get("reservation_id"),
                    valid_at=lambda at: evaluate(spec, row, at)["remaining"] is not None)
        if action == "reserve_agy_pair":
            return self._reserve_agy_pair(fields)
        if action == "release_unsubmitted":
            return self.budget.release_unsubmitted(**fields)
        if action == "release_agy_pair":
            return self.budget.release_agy_pair(self._pair_action_id(fields),
                                                never_dispatched=fields["never_dispatched"],
                                                egress_sealed=fields["egress_sealed"])
        if action == "settle":
            trusted = self.config.get("receipts", {}).get(fields["receipt_id"])
            if not trusted or trusted["reservation_id"] != fields["reservation_id"] or (
                amount(trusted["actual"]) != amount(fields["actual"])
            ):
                raise PermissionError("untrusted receipt")
            return self.budget.settle(**fields)
        if action == "settle_agy_pair":
            trusted = self.config.get("receipts", {}).get(fields["receipt_id"])
            group_id = self._pair_action_id(fields)
            try:
                bound = None
                if trusted:
                    bound = _resolve_pair_id(trusted.get("reservation_id"), trusted.get("group_id"))
                matched = (trusted and bound == group_id
                           and amount(trusted["actual_5h"]) == amount(fields["actual_5h"])
                           and amount(trusted["actual_week"]) == amount(fields["actual_week"]))
            except (KeyError, TypeError, ValueError):
                matched = False
            if not matched:
                raise PermissionError("untrusted receipt")
            return self.budget.settle_agy_pair(group_id, fields["actual_5h"], fields["actual_week"],
                                               fields["receipt_id"])
        if action == "sweep_overdue":
            return self.budget.sweep_overdue()
        raise KeyError(action)

    def digest(self, send=False, urgent=False, lang="zh"):
        if send is True and not self.allow_notifications:
            raise PermissionError("notifications disabled")
        if lang not in ("zh", "en") or type(send) is not bool:
            raise ValueError("invalid delivery")
        if send and not self.external:
            raise PermissionError("external disabled")
        dashboard = self.dashboard()
        return [notify(dashboard, self.data, self.config.get("notifications", {}), send=send,
                       event=event, lang=lang, now=self.clock())
                for event in (dashboard["alerts"] if urgent else [None])]
