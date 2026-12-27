"""注册内置适配器，按来源合并请求。每个适配器只读一次。"""

from concurrent.futures import ThreadPoolExecutor

from . import agy, cli, http, local, manual
from .base import REGISTRY, Collector
from ..models import MANUAL, observation, validate_reading
from ..transport import diagnostic


def collect_all(providers, sources, root, now, external):
    groups = {}
    for provider in providers:
        if provider.get("enabled", True) and provider.get("source", MANUAL) != MANUAL:
            groups.setdefault(provider["source"], []).append(provider)

    def run(group):
        name, targets = group
        spec = sources.get(name, {})
        kind = spec.get("type")
        file_only = kind == "contract_gate" or (kind == "antigravity_local" and not spec.get("command"))
        if not external and not file_only:
            return {}
        try:
            result = REGISTRY[kind](spec, root, now).collect()
        except Exception as error:
            return {p["id"]: {"source": name, "error": diagnostic(error)} for p in targets}
        rows = {}
        for provider in targets:
            try:
                key = provider.get("pool", "default")
                rows[provider["id"]] = validate_reading(provider, observation(result[key], name, now))
            except Exception as error:
                rows[provider["id"]] = {"source": name, "error": diagnostic(error)}
        return rows

    with ThreadPoolExecutor(max_workers=6) as executor:
        return {key: row for batch in executor.map(run, groups.items()) for key, row in batch.items()}
