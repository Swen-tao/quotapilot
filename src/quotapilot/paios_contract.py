"""只读问路与 KEEP 在途账本。数值单位跟随单池，禁止隐式币种换算。"""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from .models import amount, identifier, instant, iso, now_bj
from .storage import append, locked, records

OPEN = ("HELD", "REVIEW_24H")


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

    def _index(self):
        return {row["reservation_id"]: row for row in records(self.path)}

    def entries(self):
        if not self.path.exists():
            return []
        with locked(self.directory, "reservations"):
            return list(self._index().values())

    def _record(self, row, status, **fields):
        event = {**row, **fields, "status": status, "at": iso(self.clock())}
        append(self.path, event)
        return event

    def reserve(self, provider, held, limit, *, observed_at=None, unit="%", reservation_id=None):
        size = amount(held)
        if not size:
            raise ValueError("empty hold")
        key = identifier(reservation_id or uuid4().hex)
        with locked(self.directory, "reservations"):
            index = self._index()
            if key in index:
                raise ValueError("duplicate reservation")
            frozen, spent = exposure(index.values(), provider, observed_at)
            if frozen + spent + size > amount(limit):
                raise ValueError("insufficient budget")
            return self._record({"provider": identifier(provider), "reservation_id": key,
                                 "held": str(size), "unit": unit, "created_at": iso(self.clock())}, "HELD")

    def release_unsubmitted(self, reservation_id, *, never_dispatched, egress_sealed):
        if never_dispatched is not True or egress_sealed is not True:
            raise PermissionError("KEEP")
        with locked(self.directory, "reservations"):
            row = self._index()[reservation_id]
            if row["status"] not in OPEN:
                raise ValueError("closed")
            return self._record(row, "RELEASED", never_dispatched=True, egress_sealed=True,
                                refund=row["held"])

    def settle(self, reservation_id, actual, receipt_id):
        """仅供可信记账方调用，HTTP 边界额外对照本地回执簿。"""
        receipt_id = identifier(receipt_id)
        cost = amount(actual)
        with locked(self.directory, "reservations"):
            index = self._index()
            row = index[reservation_id]
            if row["status"] not in OPEN or any(r.get("receipt_id") == receipt_id for r in index.values()):
                raise ValueError("closed or duplicate receipt")
            diff = amount(row["held"]) - cost
            return self._record(row, "SETTLED", receipt_id=receipt_id, actual=str(cost),
                                refund=str(max(0, diff)), overrun=str(max(0, -diff)))

    def sweep_overdue(self):
        with locked(self.directory, "reservations"):
            return [self._record(row, "REVIEW_24H") for row in self._index().values()
                    if row["status"] == "HELD" and self.clock() - instant(row["created_at"]) >= timedelta(days=1)]
