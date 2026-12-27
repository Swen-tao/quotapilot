"""本地 Token 用量。只有刷新入口接触采集源，查询仅使用脱敏缓存。"""

import hashlib
import json
import os
import re
import subprocess
from datetime import date, timedelta

from .models import instant, iso
from .storage import locked, read_json, write_json
from .transport import command, diagnostic

VENDORS = {
    "codex": ("Codex", "codex_sessions"),
    "antigravity": ("Antigravity", "antigravity_archive"),
    "grok": ("Grok", "grok_cli"),
    "dsh": ("DSH", "dsh_projcache"),
}
ORIGINS = ("desktop", "cli", "unknown")
METRICS = ("total", "input", "cached_input", "cache_write", "output", "reasoning")
RANGES = ("today", "7d", "30d", "all")
SOURCES = ("all", "desktop", "cli")

# JSONL 和 projcache 中可能混有正文。按字节跳过未选中的值（含转义引号和嵌套容器），
# 只解码白名单路径下的标量。* 表示动态键，空键表示该字段也可以直接是字符串。
_TOKEN = re.compile(rb'"[^"\\]*+(?:\\.[^"\\]*+)*+"|[\w.+-]+|[^\s]')
_TIMESTAMP = (str, int, float)
_SOURCE_LABEL = {"": str, "*": str}


def _metadata(raw, schema):
    stream = _TOKEN.finditer(raw.removeprefix(b"\xef\xbb\xbf"))

    def read(token, spec):
        char = token[0] if token.end() - token.start() == 1 else None
        if char in (b"{", b"["):
            obj = char == b"{"
            if not isinstance(spec, dict if obj else list):
                depth = 1
                while depth:
                    part = next(stream)
                    if part.end() - part.start() == 1:
                        depth += (part[0] in (b"{", b"[")) - (part[0] in (b"}", b"]"))
                return None
            result = {} if obj else []
            end = b"}" if obj else b"]"
            part = next(stream)
            if part[0] == end:
                return result
            while True:
                if obj:
                    name = part[0]
                    if not name.startswith(b'"') or next(stream)[0] != b":":
                        raise ValueError("invalid object")
                    key = json.loads(name) if b"\\" in name else name[1:-1].decode("utf-8")
                    field = spec.get(key, spec.get("*"))
                    value = read(next(stream), field)
                    # Codex 也可能用键名表示来源，例如 {"desktop": {...}}。不展开嵌套内容。
                    if spec is _SOURCE_LABEL and key.lower() in ("cli", "desktop", "vscode", "app"):
                        value = key
                    if field is not None and value is not None:
                        result[key] = value
                else:
                    value = read(part, spec[0])
                    if value is not None:
                        result.append(value)
                sep = next(stream)[0]
                if sep == end:
                    return result
                if sep != b",":
                    raise ValueError("invalid separator")
                part = next(stream)
        if spec is None or token.end() - token.start() > 1024:
            return None
        if spec is int and token[0].isdigit() and len(token[0]) <= 16:
            return int(token[0])
        if spec is str or spec is _TIMESTAMP or isinstance(spec, dict) and "" in spec:
            if token[0].startswith(b'"') or spec is _TIMESTAMP and token[0][:1].isdigit():
                return json.loads(token[0])
        return None

    try:
        doc = read(next(stream), schema)
        if not isinstance(doc, dict) or next(stream, None) is not None:
            raise ValueError("invalid document")
        return doc
    except StopIteration:
        raise ValueError("incomplete document") from None
    finally:
        # 递归闭包不应延长原始字节的生命周期。
        stream = None


def _key(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _source_key(spec):
    # 变更目录或 CLI 后不可把另一个来源的旧读数当作本来源的缓存。
    fields = ("type", "paths", "path", "ledger_path", "archive_path", "command")
    return _key(json.dumps([spec.get(k) for k in fields], sort_keys=True))


def _model(value, fallback="unknown"):
    if isinstance(value, str) and ":/" not in value and re.fullmatch(r"[\w][\w ./()+:-]{0,95}", value):
        return value
    return fallback


def _row(at, origin, model, *, inputs=0, cached=0, write=0, output=0, reasoning=0, total=None):
    """input 含缓存命中，output 含推理。子项绝不重复累加到供应商总数。"""
    stamp = instant(at)
    return {"date": stamp.date().isoformat(), "hour": f"{stamp.hour:02}",
            "source": origin if origin in ORIGINS else "unknown", "model": _model(model),
            "input": inputs, "cached_input": cached, "cache_write": write, "output": output,
            "reasoning": reasoning, "total": inputs + output if total is None else total}


def _add(target, row):
    for key in METRICS:
        target[key] += row[key]


def _buckets(rows):
    grouped = {}
    for row in rows:
        if not row["total"]:
            continue
        key = row["date"], row["hour"], row["source"], row["model"]
        if key in grouped:
            _add(grouped[key], row)
        else:
            grouped[key] = row
    return list(grouped.values())


_CODEX = {"type": str, "timestamp": _TIMESTAMP, "payload": {
    "type": str, "source": _SOURCE_LABEL, "originator": str, "model": str,
    "info": {"last_token_usage": {"*": int}, "total_token_usage": {"*": int}}}}


def _origin(payload):
    source = payload.get("source", "")
    if isinstance(source, dict):
        source = " ".join(source.values())
    for value in (source, payload.get("originator", "")):
        label = value.lower()
        if "cli" in label:
            return "cli"
        if any(word in label for word in ("desktop", "vscode", "app")):
            return "desktop"
    return "unknown"


def _codex_file(path):
    origin, model, previous = "unknown", "unknown", None
    checked = damaged = has_usage = False
    with path.open("rb") as handle:
        for line in handle:
            # 首个非空行也要检查，避免把整个文件损坏当成正常的零用量。
            if checked and b'"token_count"' not in line and b'"turn_context"' not in line and b'"session_meta"' not in line:
                continue
            if line.isspace():
                continue
            checked = True
            try:
                doc = _metadata(line, _CODEX)
                payload = doc.get("payload", {})
                if doc.get("type") == "session_meta":
                    origin = _origin(payload)
                elif doc.get("type") == "turn_context":
                    model = payload.get("model", model)
                elif doc.get("type") == "event_msg" and payload.get("type") == "token_count":
                    info = payload.get("info", {})
                    last, cumulative = info.get("last_token_usage"), info.get("total_token_usage")
                    if not last or cumulative is not None and cumulative == previous:
                        continue
                    row = _row(doc["timestamp"], origin, model, inputs=last.get("input_tokens", 0),
                               cached=last.get("cached_input_tokens", 0), write=last.get("cache_write_input_tokens", 0),
                               output=last.get("output_tokens", 0), reasoning=last.get("reasoning_output_tokens", 0),
                               total=last.get("total_tokens"))
                    previous = cumulative
                    has_usage = True
                    yield row
            except (ValueError, KeyError, OverflowError, OSError, RecursionError):
                # 单条损坏或仍在追加的尾行不影响此前已经完成的记录。
                damaged = True
    if damaged and not has_usage:
        raise ValueError("invalid session metadata")


_DSH = {"record": {"identity": {"createdAt": _TIMESTAMP}, "rows": {
    "modelSelection": {"val": {"lastUsed": {"": str, "model": str, "id": str, "name": str}}},
    "tokenUsage": {"val": {"totals": {"*": int}}}}}}


def _dsh_file(path):
    record = _metadata(path.read_bytes(), _DSH)["record"]
    rows = record["rows"]
    nums = rows["tokenUsage"]["val"]["totals"]
    model = rows.get("modelSelection", {}).get("val", {}).get("lastUsed")
    if isinstance(model, dict):
        model = model.get("model") or model.get("id") or model.get("name")
    cached, write = nums.get("cacheReadTokens", 0), nums.get("cacheWriteTokens", 0)
    yield _row(record["identity"]["createdAt"], "unknown", _model(model, "deepseek"),
               inputs=nums.get("uncachedInputTokens", 0) + cached + write,
               cached=cached, write=write, output=nums.get("outputTokens", 0))


def _source_file(root, path):
    if path.is_symlink() or not path.is_file():
        return False
    if path.stem.lower() == "config.local" or re.search(
            r"(?i)(^|[._-])(auth|oauth|credentials?|secrets?|cookies?|api[_-]?keys?)([._-]|$)", path.stem):
        return False
    return not path.is_relative_to(root / "data")


def _files(root, spec, previous, codex):
    paths = spec["paths"] if codex else [spec["path"]]
    if not isinstance(paths, list):
        raise ValueError("invalid paths")
    folders = [root / p for p in paths if p and (root / p).is_dir()]
    if not folders:
        raise FileNotFoundError
    entries, error = {}, None
    for folder in folders:
        for path in (folder.rglob("*.jsonl") if codex else folder.glob("*.json")):
            if not _source_file(root, path):
                continue
            key = _key(os.path.normcase(str(path.resolve())))
            if key in entries:
                continue
            old = previous.get(key, {})
            try:
                stat = path.stat()
                stamp = [stat.st_mtime_ns, stat.st_size]
                if old.get("stamp") == stamp:
                    entries[key] = old
                else:
                    rows = _codex_file(path) if codex else _dsh_file(path)
                    entries[key] = {"stamp": stamp, "rows": _buckets(rows)}
            except (OSError, ValueError, KeyError, OverflowError, RecursionError) as exc:
                error = diagnostic(exc)
                if old:
                    entries[key] = old
    return entries, error


_CALL = {"source": str, "model": str, "modelKey": str, "modelLabel": str, "timestamp": _TIMESTAMP,
         "date": str, "inputTokens": int, "cacheTokens": int, "cacheReadTokens": int,
         "outputTokens": int, "thinkingTokens": int, "responseTokens": int, "totalTokens": int}
_DAILY = {"input": int, "cache": int, "output": int, "total": int}
_ARCHIVE = {"dailyMapBySource": {"*": {"*": _DAILY}},
            "dailyModelMapBySource": {"*": {"*": {"*": _DAILY}}}}


def _archive_rows(doc, covered):
    daily, models = doc.get("dailyMapBySource", {}), doc.get("dailyModelMapBySource", {})
    detailed = set()
    for origin in ("desktop", "cli", "all"):
        by_day, by_model = daily.get(origin, {}), models.get(origin, {})
        for day in (by_day.keys() | by_model.keys()) - covered:
            if origin == "all" and day in detailed:
                continue
            try:
                date.fromisoformat(day)
            except ValueError:
                continue
            for model, stats in (by_model.get(day) or {"unknown": by_day.get(day, {})}).items():
                cached = stats.get("cache", 0)
                row = _row(day, origin, model, inputs=stats.get("input", 0) + cached, cached=cached,
                           output=stats.get("output", 0), total=stats.get("total"))
                if row["total"]:
                    detailed.add(day)
                    row["hour"] = None
                    yield row


def _antigravity(root, spec):
    rows, covered = [], set()
    found, error = False, None
    for field in ("ledger_path", "archive_path"):
        if not spec.get(field):
            continue
        path = root / spec[field]
        if not _source_file(root, path):
            continue
        try:
            if path.suffix.lower() != ".json":
                raise ValueError("expected JSON")
            if field == "ledger_path":
                calls = _metadata(path.read_bytes(), {"calls": {"*": _CALL}})["calls"]
                for item in calls.values():
                    try:
                        cached = item.get("cacheReadTokens", item.get("cacheTokens", 0))
                        row = _row(item.get("timestamp", item.get("date")), item.get("source"),
                                   item.get("modelKey") or item.get("model") or item.get("modelLabel"),
                                   inputs=item.get("inputTokens", 0) + cached,
                                   cached=cached,
                                   output=item.get("outputTokens", item.get("responseTokens", 0)),
                                   reasoning=item.get("thinkingTokens", 0), total=item.get("totalTokens"))
                    except (ValueError, OSError, OverflowError):
                        error = "invalid_response"
                        continue
                    if "timestamp" not in item:
                        row["hour"] = None
                    if row["total"]:
                        covered.add(row["date"])
                        rows.append(row)
            else:
                archive = _metadata(path.read_bytes(), _ARCHIVE)
                if not archive:
                    raise ValueError("missing daily data")
                rows.extend(_archive_rows(archive, covered))
            found = True
        except (OSError, KeyError, ValueError, OverflowError, RecursionError) as exc:
            error = diagnostic(exc)
    if not found and not error:
        raise FileNotFoundError
    return {"archive": {"rows": _buckets(rows)}}, error


_ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
_GROK = {"inputTokens": int, "outputTokens": int, "cachedReadTokens": int, "cacheCreationTokens": int,
         "reasoningTokens": int, "totalTokens": int, "primaryModelId": str}


def _sessions(raw):
    """按表头定位三列。标题可能包含空格，不能用固定的单词下标。"""
    columns = []
    result = {}
    for line in _ANSI.sub(b"", raw).splitlines():
        line = line.replace("│".encode(), b"|").strip(b" \t|")
        if not line:
            continue
        if not columns:
            header = re.sub(rb"SESSION[ _-]+ID", b"ID", line.upper())
            header = re.sub(rb"(?:LAST[ _-]+)?UPDATED(?:[ _-]+AT)?", b"UPDATED", header)
            names = re.split(rb"[\s|]+", header)
            if b"SESSION" in names and b"ID" not in names:
                names[names.index(b"SESSION")] = b"ID"
            if {b"ID", b"SOURCE", b"UPDATED"}.issubset(names):
                columns = names
            continue
        fields = re.split(rb"\s*\|\s*|\t+| {2,}", line)
        if len(fields) != len(columns):
            line = re.sub(rb"(\d{4}-\d{2}-\d{2}) +(\d{2}:\d{2})", rb"\1T\2", line)
            fields = line.split()
        if len(fields) < len(columns):
            continue

        def column(name):
            i = columns.index(name)
            # 有自由文本列时，从另一侧定位其右边的列。
            if any(k in columns[:i] for k in (b"TITLE", b"NAME", b"SUMMARY")):
                i -= len(columns)
            return fields[i]

        key = column(b"ID")
        if not re.fullmatch(rb"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", key):
            continue
        source = column(b"SOURCE").lower()
        origin = {b"agent-host": "desktop", b"desktop": "desktop", b"cli": "cli"}.get(source, "unknown")
        updated = column(b"UPDATED").decode("utf-8")
        try:
            order = instant(updated).timestamp()
        except (ValueError, OSError, OverflowError):
            order = -len(result)  # 相对日期沿用 CLI 的新到旧顺序。
        result[key.decode("ascii")] = (order, updated, origin)
    if not columns and raw.strip() and b"no sessions" not in raw.lower():
        raise ValueError("invalid session list")
    return sorted(result.items(), key=lambda item: item[1][0], reverse=True)


def _grok_rows(raw, origin):
    doc = _metadata(raw, {"updatedAt": _TIMESTAMP, "turns": [{**_GROK, "endedAt": _TIMESTAMP}],
                          "session": {**_GROK, "modelUsage": {"*": {}}}})
    session = doc.get("session", {})
    models = session.get("modelUsage", {})
    primary = session.get("primaryModelId") or (next(iter(models)) if len(models) == 1 else "unknown")
    for item in doc.get("turns") or [session]:
        when = item["endedAt"] if item is not session else doc["updatedAt"]
        yield _row(when, origin, item.get("primaryModelId") or primary, inputs=item.get("inputTokens", 0),
                   cached=item.get("cachedReadTokens", 0), write=item.get("cacheCreationTokens", 0),
                   output=item.get("outputTokens", 0), reasoning=item.get("reasoningTokens", 0),
                   total=item.get("totalTokens"))


def _grok(spec, previous):
    timeout, limit = float(spec.get("timeout", 12)), int(spec.get("max_sessions", 40))
    if not 0 < timeout <= 60 or limit < 1:
        raise ValueError("invalid CLI limits")

    def run(*args):
        return subprocess.run(command(spec, "grok", *args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=True, timeout=timeout).stdout

    entries, error = {}, None
    sessions = _sessions(run("sessions", "list", "--all", "-n", str(limit)))
    for session_id, (_, updated, origin) in sessions[:limit]:
        key, stamp = _key(session_id), _key(updated)
        old = previous.get(key, {})
        if old.get("stamp") == stamp:
            entries[key] = {**old, "rows": [dict(row, source=origin) for row in old["rows"]]}
            continue
        try:
            rows = _grok_rows(run("usage", session_id), origin)
            entries[key] = {"stamp": stamp, "rows": _buckets(rows)}
        except subprocess.CalledProcessError as exc:
            if exc.stderr and b"no usage recorded" in exc.stderr.lower():
                entries[key] = {"stamp": stamp, "rows": []}
                continue
            error = diagnostic(exc)
            if old:
                entries[key] = old
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, OverflowError, RecursionError) as exc:
            error = diagnostic(exc)
            if old:
                entries[key] = old
            if isinstance(exc, subprocess.TimeoutExpired):
                # 某次调用已耗尽超时预算，避免后续会话重复等待。
                for sid, _ in sessions[:limit]:
                    cached = _key(sid)
                    if cached in previous:
                        entries.setdefault(cached, previous[cached])
                break
    return entries, error


def _enabled(config):
    return isinstance(config, dict) and config.get("enabled") is True


def _sources(config, external):
    sources = config.get("sources") if _enabled(config) else None
    if not isinstance(sources, dict):
        return {}
    return {key: sources[key] for key in VENDORS if _enabled(sources.get(key)) and (key != "grok" or external)}


def _rows(vendor):
    for item in vendor.get("entries", {}).values():
        yield from item["rows"]


def _collect(key, root, spec, old, now):
    previous = old.get("entries", {})
    try:
        if spec.get("type") != VENDORS[key][1]:
            raise ValueError("invalid vendor type")
        if key == "antigravity":
            entries, error = _antigravity(root, spec)
        elif key == "grok":
            entries, error = _grok(spec, previous)
        else:
            entries, error = _files(root, spec, previous, key == "codex")
        if error and old and not any(item["rows"] for item in entries.values()):
            return {**old, "status": "error", "error": error}
        days = {}
        for item in entries.values():
            for row in item["rows"]:
                day = row["date"]
                days[day] = days.get(day, 0) + row["total"]
        return {"entries": entries, "days": days, "status": "error" if error else "ok", "error": error,
                "updated_at": old.get("updated_at") if error and entries == previous else iso(now)}
    except Exception as exc:
        # 单个采集器的异常不可中断其他采集器，也不向缓存或界面传递异常原文。
        status = "missing" if isinstance(exc, FileNotFoundError) else "error"
        return {**old, "status": status, "error": diagnostic(exc), "entries": previous, "days": old.get("days", {})}


def _valid_cache(item):
    """仅拒绝损坏的来源，防止单个坏条目影响首页或其他工具。"""
    try:
        if item["status"] not in ("ok", "missing", "error") or not isinstance(item["entries"], dict):
            return False
        if item.get("updated_at") is not None:
            instant(item["updated_at"])
        days = {}
        for row in _rows(item):
            day, hour = row["date"], row["hour"]
            if date.fromisoformat(day).isoformat() != day or (hour is not None and not re.fullmatch(r"[01]\d|2[0-3]", hour)):
                return False
            if (row["source"] not in ORIGINS or _model(row["model"]) != row["model"]
                    or not all(type(row[k]) is int and row[k] >= 0 for k in METRICS)):
                return False
            days[day] = days.get(day, 0) + row["total"]
        return item["days"] == days
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError, OSError):
        return False


def _available(vendor):
    return vendor["status"] == "ok" or bool(vendor.get("days"))


def _metrics(value=0):
    return {**dict.fromkeys(METRICS, value), "by_source": dict.fromkeys(ORIGINS, value)}


class TokenUsage:
    def __init__(self, root, data):
        self.root = root
        self.path = data / "token_usage_cache.json"
        self._snapshot = (None, {})

    def _read(self):
        # 原子替换后的文件标识会变化。不可变快照避免每次 dashboard 重新解析所有会话。
        try:
            stat = self.path.stat()
            signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
            previous, cache = self._snapshot
            if signature != previous:
                cache = read_json(self.path, {})
                if cache.get("version") != 1:
                    return {}
                instant(cache["updated_at"])
                cache["vendors"] = {k: v for k, v in cache["vendors"].items() if k in VENDORS and _valid_cache(v)}
                self._snapshot = signature, cache
            return cache
        except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError, OverflowError):
            return {}

    def refresh(self, config, now, external):
        if not _enabled(config):
            return
        with locked(self.path.parent, "token_usage"):
            cache = self._read()
            sources = _sources(config, external)
            old = {k: v for k, v in cache.get("vendors", {}).items()
                   if k in sources and v.get("source_key") == _source_key(sources[k])}
            if cache and sources.keys() == old.keys():
                elapsed = (now - instant(cache["updated_at"])).total_seconds()
                if 0 <= elapsed < float(config.get("min_interval_sec", 300)):
                    return
            vendors = {}
            for key, spec in sources.items():
                item = _collect(key, self.root, spec, old.get(key, {}), now)
                vendors[key] = {**item, "source_key": _source_key(spec)}
            write_json(self.path, {"version": 1, "updated_at": iso(now), "vendors": vendors})

    def _current(self, config, external):
        sources = _sources(config, external)
        cache = self._read() if sources else {}
        vendors = {}
        for key in VENDORS:
            item = cache.get("vendors", {}).get(key, {})
            if key not in sources:
                vendors[key] = {"status": "disabled"}
            elif item.get("source_key") == _source_key(sources[key]):
                vendors[key] = item
            else:
                vendors[key] = {"status": "missing"}
        return cache.get("updated_at"), vendors

    def today(self, config, now, external):
        _, vendors = self._current(config, external)
        day = instant(now).date().isoformat()
        values = {key: item["days"].get(day, 0) if _available(item) else None for key, item in vendors.items()}
        known = [v for v in values.values() if v is not None]
        return {"enabled": _enabled(config), "total": sum(known) if known else None, "by_vendor": values}

    def summary(self, config, now, external, range_key="7d", source="all"):
        if range_key not in RANGES or source not in SOURCES:
            raise ValueError("invalid filter")
        updated, vendors = self._current(config, external)
        today = instant(now).date()
        hourly = range_key == "today"
        if hourly:
            buckets = [f"{h:02}" for h in range(24)]
        elif range_key == "all":
            buckets = sorted({d for v in vendors.values() for d in v.get("days", {}) if d <= today.isoformat()})
        else:
            buckets = [(today - timedelta(days=i)).isoformat() for i in reversed(range(int(range_key[:-1])))]
        base = {key: 0 if _available(v) else None for key, v in vendors.items()}
        series = {b: {"bucket": b, "total": 0, "by_vendor": base.copy()} for b in buckets}
        totals, results, daily_only = dict.fromkeys(METRICS, 0), [], 0
        for key, item in vendors.items():
            vendor = {"id": key, "label": VENDORS[key][0], "status": item["status"], "error": item.get("error"),
                      "updated_at": item.get("updated_at"), **_metrics(base[key])}
            models = {}
            for row in _rows(item):
                if source != "all" and row["source"] != source:
                    continue
                if hourly and row["date"] != today.isoformat():
                    continue
                bucket = row["hour"] if hourly else row["date"]
                if hourly and bucket is None:
                    daily_only += row["total"]
                elif bucket in series:
                    point = series[bucket]
                    point["total"] += row["total"]
                    point["by_vendor"][key] += row["total"]
                else:
                    continue
                name = row["model"]
                if name not in models:
                    models[name] = {"model": name, **_metrics()}
                for target in (vendor, models[name]):
                    _add(target, row)
                    target["by_source"][row["source"]] += row["total"]
                _add(totals, row)
            vendor["models"] = sorted(models.values(), key=lambda m: (-m["total"], m["model"]))
            results.append(vendor)
        totals["active_vendors"] = sum(bool(v["total"]) for v in results)
        totals["cache_hit_pct"] = (min(100, round(100 * totals["cached_input"] / totals["input"], 2))
                                   if totals["input"] else None)
        return {"enabled": _enabled(config), "updated_at": updated, "range": range_key, "source": source,
                "granularity": "hour" if hourly else "day", "totals": totals, "daily_only": daily_only,
                "series": list(series.values()), "vendors": results}
