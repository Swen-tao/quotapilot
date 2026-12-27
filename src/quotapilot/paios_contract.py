"""只读问路与 KEEP 在途账本。数值单位跟随单池，禁止隐式币种换算。"""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from .models import amount, identifier, instant, iso, now_bj
from .storage import append, locked, records

OPEN = ("HELD", "REVIEW_24H")
TRANSITIONS = {
    None: ("HELD",),
    "HELD": ("REVIEW_24H", "RELEASED", "SETTLED"),
    "REVIEW_24H": ("RELEASED", "SETTLED"),
}
AGY_PAIR = (("antigravity", "5h", ":5h"), ("antigravity-week", "weekly", ":week"))
AGY_PAIR_IDS = {provider for provider, _, _ in AGY_PAIR}
AGY_LEG_SUFFIX = {provider: suffix for provider, _, suffix in AGY_PAIR}
PAIR_LEG_FIELDS = ("provider", "reservation_id", "held", "unit", "window", "actual", "refund", "overrun")


def _resolve_pair_id(reservation_id=None, group_id=None):
    values = []
    for value in (reservation_id, group_id):
        if value is None:
            continue
        try:
            if value == "":
                raise ValueError("conflicting reservation id")
            values.append(identifier(value))
        except ValueError as error:
            if str(error) == "conflicting reservation id":
                raise
            raise ValueError("conflicting reservation id") from None
    if len(values) == 2 and values[0] != values[1]:
        raise ValueError("conflicting reservation id")
    return values[0] if values else None


def recommend_dispatch(pools, task_type="general", privacy="public", estimate=0,
                       cash_authorized=False, unit=None):
    if privacy not in ("public", "private") or type(cash_authorized) is not bool:
        raise ValueError("invalid policy")
    cost = amount(estimate)
    if cost and not unit:
        unit = "%"
    ranked, blocked = [], []
    for pool in pools:
        reasons = []
        kind = pool["kind"]
        if privacy == "private" and pool.get("public_only"):
            reasons.append("private_data")
        if kind == "api_cash" and not cash_authorized:
            reasons.append("cash_unauthorized")
        if kind == "local_guardrail":
            reasons.append("guardrail_only")
        if pool.get("tasks") and task_type not in pool["tasks"]:
            reasons.append("unsupported_task")
        if pool["status"] in ("tight", "stale_unknown"):
            reasons.append(pool["status"])
        if unit and unit != pool["unit"]:
            reasons.append("unit_mismatch")
        available = pool.get("available", pool["remaining"])
        if available is None or amount(available) < cost or amount(available) == 0:
            reasons.append("insufficient_budget")
        if reasons:
            blocked.append({"id": pool["id"], "reasons": reasons})
            continue
        bonuses = {
            "surge_window": 100 if pool["surge_window"] else 0,
            "surplus": 40 if pool["non_rollover"] and pool["status"] == "surplus" else 0,
            "off_peak": 15 if (pool.get("off_peak") or {}).get("active") else 0,
            "non_cash": 20 if kind != "api_cash" else 0,
            "specialized": 5 if pool.get("tasks") else 0,
        }
        ranked.append({"id": pool["id"], "score": sum(bonuses.values()),
                       "reasons": [k for k, v in bonuses.items() if v]})
    return {"recommendations": sorted(ranked, key=lambda item: (-item["score"], item["id"])),
            "blocked": blocked}


def exposure(entries, provider, observed_at=None):
    """新观测前核销的实耗由该观测接管。在途 H 始终单独保留。"""
    held = spent = Decimal(0)
    for row in entries:
        if row["provider"] != provider:
            continue
        if row["status"] in OPEN:
            held += amount(row["held"])
        elif row["status"] == "SETTLED" and (
            not observed_at or instant(row["at"]) >= instant(observed_at)
        ):
            spent += amount(row["actual"])
    return held, spent


class BudgetReservationStore:
    def __init__(self, directory, clock=now_bj):
        self.directory = Path(directory)
        self.path = self.directory / "reservations.jsonl"
        self.clock = clock

    def _check_pair(self, row):
        try:
            key = identifier(row["reservation_id"])
            if "group_id" in row and identifier(row["group_id"]) != key:
                raise ValueError("incomplete pair reservation")
        except (KeyError, TypeError, ValueError):
            raise ValueError("incomplete pair reservation") from None
        legs = row.get("legs")
        if not isinstance(legs, list) or len(legs) != 2:
            raise ValueError("incomplete pair reservation")
        seen = set()
        for leg in legs:
            if not isinstance(leg, dict):
                raise ValueError("incomplete pair reservation")
            provider = leg.get("provider")
            suffix = AGY_LEG_SUFFIX.get(provider) if isinstance(provider, str) else None
            if not suffix or provider in seen or leg.get("reservation_id") != key + suffix:
                raise ValueError("incomplete pair reservation")
            seen.add(provider)
            try:
                held = amount(leg.get("held"))
                if not held or leg.get("unit") != "%":
                    raise ValueError("incomplete pair reservation")
                for field in ("actual", "refund", "overrun"):
                    if field in leg:
                        amount(leg[field])
            except (TypeError, ValueError):
                raise ValueError("incomplete pair reservation") from None
        if seen != AGY_PAIR_IDS:
            raise ValueError("incomplete pair reservation")

    @staticmethod
    def _terms(row):
        legs = row["legs"] if row.get("kind") == "pair" else [row]
        return (row.get("kind"), row.get("group_id"), row.get("created_at"), row.get("unit"),
                {leg["provider"]: (leg["held"], leg.get("unit"), leg.get("window")) for leg in legs})

    def _index(self):
        latest, seen, receipts = {}, {}, set()
        for row in records(self.path):
            if not isinstance(row, dict) or not isinstance(row.get("status"), str):
                raise ValueError("invalid reservation event")
            key, status = identifier(row.get("reservation_id")), row["status"]
            # 完全相同的事件允许重放，即使后面已有终态。其余事件必须按顺序推进。
            if seen.get((key, status)) == row:
                continue
            previous = latest.get(key)
            if status not in TRANSITIONS.get(previous["status"] if previous else None, ()):
                raise ValueError("invalid reservation transition")
            if row.get("kind") == "pair":
                self._check_pair(row)
            else:
                identifier(row.get("provider"))
                if "kind" in row or "legs" in row or not amount(row.get("held")):
                    raise ValueError("invalid reservation")
            if previous and self._terms(previous) != self._terms(row):
                raise ValueError("changed reservation")
            if status == "SETTLED":
                receipt = identifier(row.get("receipt_id"))
                if receipt in receipts:
                    raise ValueError("duplicate receipt")
                for leg in row.get("legs", [row]):
                    amount(leg.get("actual"))
                receipts.add(receipt)
            elif status == "RELEASED":
                if row.get("never_dispatched") is not True or row.get("egress_sealed") is not True:
                    raise ValueError("invalid release")
            seen[key, status] = latest[key] = row
        return latest

    def _ids(self, index):
        taken = set()
        for row in index.values():
            taken.add(row["reservation_id"])
            if row.get("group_id"):
                taken.add(row["group_id"])
            for leg in row.get("legs") or ():
                taken.add(leg["reservation_id"])
        return taken

    def _logical(self, index):
        rows = []
        for row in index.values():
            if row.get("kind") != "pair":
                rows.append(row)
                continue
            shared = {key: value for key, value in row.items() if key != "legs"}
            for leg in row["legs"]:
                item = dict(shared)
                for field in PAIR_LEG_FIELDS:
                    if field in leg:
                        item[field] = leg[field]
                item["group_id"] = row.get("group_id") or row["reservation_id"]
                rows.append(item)
        return rows

    def _pair_row(self, index, group_id):
        key = identifier(group_id)
        row = index.get(key)
        if row and row.get("kind") == "pair":
            return row
        if any(row.get("kind") == "pair" and any(leg["reservation_id"] == key for leg in row["legs"])
               for row in index.values()):
            raise ValueError("pair reservation")
        raise KeyError(group_id)

    def _plain(self, index, reservation_id):
        row = index[reservation_id]
        if row.get("kind") == "pair":
            raise ValueError("pair reservation")
        return row

    def entries(self):
        if not self.path.exists():
            return []
        with locked(self.directory, "reservations"):
            return self._logical(self._index())

    def _record(self, row, status, *, at=None, **fields):
        event = {**row, **fields, "status": status, "at": iso(at if at is not None else self.clock())}
        append(self.path, event)
        return event

    def reserve(self, provider, held, limit, *, observed_at=None, unit="%", reservation_id=None):
        return self._reserve(provider, held, limit, observed_at=observed_at, unit=unit,
                             reservation_id=reservation_id)

    def _reserve(self, provider, held, limit, *, observed_at, unit, reservation_id, valid_at=None):
        size = amount(held)
        if not size:
            raise ValueError("empty hold")
        key = identifier(reservation_id or uuid4().hex)
        with locked(self.directory, "reservations"):
            index = self._index()
            if key in self._ids(index):
                raise ValueError("duplicate reservation")
            frozen, spent = exposure(self._logical(index), provider, observed_at)
            if frozen + spent + size > amount(limit):
                raise ValueError("insufficient budget")
            # 等锁或重放期间可能已经跨过重置点，按实际占额时间复核同一份读数。
            now = self.clock()
            if valid_at is not None and not valid_at(now):
                raise ValueError("stale observation")
            return self._record({"provider": identifier(provider), "reservation_id": key,
                                 "held": str(size), "unit": unit, "created_at": iso(now)}, "HELD", at=now)

    def reserve_agy_pair(self, held_5h, held_week, limit_5h, limit_week, *,
                         observed_at_5h=None, observed_at_week=None,
                         valid_until_5h=None, valid_until_week=None, unit="%",
                         reservation_id=None, group_id=None):
        if unit != "%":
            raise ValueError("unit mismatch")
        size_5h, size_week = amount(held_5h), amount(held_week)
        if not size_5h or not size_week:
            raise ValueError("empty hold")
        key = identifier(_resolve_pair_id(reservation_id, group_id) or uuid4().hex)
        identifier(key + ":5h")
        identifier(key + ":week")
        caps = {"antigravity": amount(limit_5h), "antigravity-week": amount(limit_week)}
        sizes = {"antigravity": size_5h, "antigravity-week": size_week}
        observed = {"antigravity": observed_at_5h, "antigravity-week": observed_at_week}
        deadline = min((instant(t) for t in (valid_until_5h, valid_until_week) if t), default=None)
        with locked(self.directory, "reservations"):
            if deadline is not None and instant(self.clock()) >= deadline:
                raise ValueError("stale observation")
            index = self._index()
            taken = self._ids(index)
            if key in taken or key + ":5h" in taken or key + ":week" in taken:
                raise ValueError("duplicate reservation")
            logical = self._logical(index)
            for provider, _, _ in AGY_PAIR:
                frozen, spent = exposure(logical, provider, observed[provider])
                if frozen + spent + sizes[provider] > caps[provider]:
                    raise ValueError("insufficient budget")
            # 重放期间任一窗口都可能到期，用实际占额时间复核两窗。
            now = instant(self.clock())
            if deadline is not None and now >= deadline:
                raise ValueError("stale observation")
            created = iso(now)
            event = {
                "kind": "pair", "reservation_id": key, "group_id": key, "unit": unit,
                "created_at": created, "status": "HELD", "at": created,
                "legs": [{"provider": provider, "reservation_id": key + suffix, "held": str(sizes[provider]),
                          "unit": unit, "window": window}
                         for provider, window, suffix in AGY_PAIR],
            }
            append(self.path, event)
            return event

    def release_unsubmitted(self, reservation_id, *, never_dispatched, egress_sealed):
        if never_dispatched is not True or egress_sealed is not True:
            raise PermissionError("KEEP")
        with locked(self.directory, "reservations"):
            index = self._index()
            if reservation_id not in index:
                self._pair_row(index, reservation_id)
            row = self._plain(index, reservation_id)
            if row["status"] not in OPEN:
                raise ValueError("closed")
            return self._record(row, "RELEASED", never_dispatched=True, egress_sealed=True,
                                refund=row["held"])

    def release_agy_pair(self, group_id, *, never_dispatched, egress_sealed):
        if never_dispatched is not True or egress_sealed is not True:
            raise PermissionError("KEEP")
        with locked(self.directory, "reservations"):
            row = self._pair_row(self._index(), group_id)
            if row["status"] not in OPEN:
                raise ValueError("closed")
            legs = [{**leg, "refund": leg["held"]} for leg in row["legs"]]
            return self._record({**row, "legs": legs}, "RELEASED",
                                never_dispatched=True, egress_sealed=True)

    def settle(self, reservation_id, actual, receipt_id):
        """仅供可信记账方调用，HTTP 边界额外对照本地回执簿。"""
        receipt_id = identifier(receipt_id)
        cost = amount(actual)
        with locked(self.directory, "reservations"):
            index = self._index()
            if reservation_id not in index:
                self._pair_row(index, reservation_id)
            row = self._plain(index, reservation_id)
            if row["status"] not in OPEN or any(r.get("receipt_id") == receipt_id for r in index.values()):
                raise ValueError("closed or duplicate receipt")
            diff = amount(row["held"]) - cost
            return self._record(row, "SETTLED", receipt_id=receipt_id, actual=str(cost),
                                refund=str(max(0, diff)), overrun=str(max(0, -diff)))

    def settle_agy_pair(self, group_id, actual_5h, actual_week, receipt_id):
        """仅供可信记账方调用，HTTP 边界额外对照本地回执簿。"""
        receipt_id = identifier(receipt_id)
        costs = {"antigravity": amount(actual_5h), "antigravity-week": amount(actual_week)}
        with locked(self.directory, "reservations"):
            index = self._index()
            row = self._pair_row(index, group_id)
            if row["status"] not in OPEN or any(r.get("receipt_id") == receipt_id for r in index.values()):
                raise ValueError("closed or duplicate receipt")
            legs = []
            for leg in row["legs"]:
                cost = costs[leg["provider"]]
                diff = amount(leg["held"]) - cost
                legs.append({**leg, "actual": str(cost),
                             "refund": str(max(0, diff)), "overrun": str(max(0, -diff))})
            return self._record({**row, "legs": legs}, "SETTLED", receipt_id=receipt_id)

    def sweep_overdue(self):
        with locked(self.directory, "reservations"):
            return [self._record(row, "REVIEW_24H") for row in self._index().values()
                    if row["status"] == "HELD" and self.clock() - instant(row["created_at"]) >= timedelta(days=1)]
