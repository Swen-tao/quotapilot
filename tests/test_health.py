import unittest
from datetime import UTC, timedelta, timezone

from quotapilot.collectors.http import off_peak
from quotapilot.health_engine import evaluate, overview
from quotapilot.models import instant, observation
from quotapilot.reset_radar import convert_reset_time_to_bj
from support import NOW


def pool(kind="subscription", data=None, **settings):
    reading = observation(data or {"used_pct": 45}, "manual", NOW)
    return evaluate({"id": "x", "name": "X", "kind": kind, **settings}, reading, NOW)


class HealthTests(unittest.TestCase):
    def test_weekly_progress_and_pace_across_pacific_clock_changes(self):
        # 当地同一钟点相隔七天可能只有 167 小时或长达 169 小时。显式起点优先于名义周长。
        spec = {"id": "week", "kind": "subscription", "window_hours": 168}
        zones = (UTC, timezone(timedelta(hours=-8)), timezone(timedelta(hours=5, minutes=45)), NOW.tzinfo)
        for start, reset, hours in (
            ("2026-03-05 12:00 PT", "2026-03-12 12:00 PT", 167),
            ("2026-10-29 12:00 PT", "2026-11-05 12:00 PT", 169),
            ("2026-12-28 12:00 PT", "2027-01-04 12:00 PT", 168),
        ):
            first = convert_reset_time_to_bj(start)["utc_iso"]
            end = convert_reset_time_to_bj(reset)["bj_iso"]
            timing = {"reset_at": end}
            if hours != 168:
                timing["starts_at"] = first
            for hour in range(hours + 1):
                now = (instant(first) + timedelta(hours=hour)).astimezone(zones[hour % len(zones)])
                used = hour * 3537 / 10000
                row = observation({**timing, "used_pct": used}, "manual", now)
                result = evaluate(spec, row, now)
                with self.subTest(hours=hours, hour=hour):
                    self.assertEqual(result["countdown"], (hours - hour) * 3600)
                    if hour == hours:
                        self.assertEqual((result["status"], result["error"]), ("stale_unknown", "expired"))
                        self.assertIsNone(result["pace_delta"])
                    else:
                        progress = 100 * hour / hours
                        self.assertEqual(result["elapsed_pct"], round(progress, 2))
                        self.assertAlmostEqual(result["pace_delta"], used - progress, delta=0.005)

    def test_weekly_status_uses_unrounded_progress(self):
        # 临界点两侧的显示进度相同，但判定要精确到实际时刻。
        for used, progress, before, exact, after in (
            (50, 90, "surplus", "surge_alert", "surge_alert"),
            (65, 50, "tight", "tight", "healthy"),
            (30, 50, "healthy", "surplus", "surplus"),
            (16.4, 1.4, "tight", "tight", "healthy"),
            (12.3, 32.3, "healthy", "surplus", "surplus"),
        ):
            for shift, expected in ((-1, before), (0, exact), (1, after)):
                with self.subTest(used=used, microseconds=shift):
                    elapsed = timedelta(days=7) * progress / 100 + timedelta(microseconds=shift)
                    result = pool(window_hours=168, reset_at=NOW + timedelta(days=7) - elapsed,
                                  data={"used_pct": used})
                    self.assertEqual(result["status"], expected)
                    self.assertEqual(result["surge_window"], expected == "surge_alert")

    def test_six_states_and_pace(self):
        timing = dict(window_hours=100, reset_at=NOW + timedelta(hours=50))
        healthy = pool(**timing)
        self.assertEqual((healthy["used_pct"], healthy["remaining_pct"], healthy["elapsed_pct"],
                          healthy["pace_delta"], healthy["countdown"], healthy["status"]),
                         (45, 55, 50, -5, 180000, "healthy"))
        self.assertEqual(pool(data={"used_pct": 70}, **timing)["status"], "tight")
        self.assertEqual(pool(data={"used_pct": 15}, **timing)["status"], "surplus")
        self.assertEqual(pool(data={"used_pct": 15}, non_rollover=False, **timing)["status"], "healthy")
        self.assertEqual(pool(renewal_at=NOW + timedelta(days=3))["status"], "renewal_soon")
        grant = pool("expiring_grant", {"remaining": 50}, limit=100, expires_at=NOW + timedelta(hours=23))
        self.assertEqual(grant["status"], "surge_alert")
        self.assertTrue(grant["advice"]["en"] and grant["advice"]["zh"])
        self.assertEqual(pool("api_cash", {"remaining": 50}, limit=100, **timing)["status"], "healthy")
        self.assertEqual(pool("expiring_grant", {"remaining": 0}, expires_at=NOW + timedelta(hours=1))["status"], "tight")
        self.assertEqual(pool(reset_at=NOW - timedelta(seconds=1))["status"], "stale_unknown")

    def test_short_window_skips_routine_surge_unless_event(self):
        # 5h routine window near reset with >30% left should not raise surge_alert
        short = pool(window_hours=5, reset_at=NOW + timedelta(minutes=10), data={"used_pct": 8})
        self.assertNotEqual(short["status"], "surge_alert")
        self.assertFalse(short["surge_window"])

        # Explicit event / reset card on a 5h pool still raises surge_alert
        reading = observation({"used_pct": 8}, "manual", NOW)
        with_event = evaluate(
            {"id": "x", "name": "X", "kind": "subscription", "window_hours": 5, "reset_at": NOW + timedelta(minutes=10)},
            reading, NOW, events=[{"provider": "x", "at": (NOW + timedelta(hours=2)).isoformat(), "source": "aihot"}],
        )
        self.assertEqual(with_event["status"], "surge_alert")
        self.assertTrue(with_event["surge_window"])

        # Weekly 168h pool in final 10% with >=30% remaining still raises surge_alert
        weekly = pool(window_hours=168, reset_at=NOW + timedelta(hours=10), data={"used_pct": 50})
        self.assertEqual(weekly["status"], "surge_alert")
        self.assertTrue(weekly["surge_window"])

    def test_stale_and_missing_are_not_measurements(self):
        for row in ({}, {"error": "timeout"}, {"updated_at": (NOW-timedelta(hours=25)).isoformat(), "used_pct": 0}):
            result = evaluate({"kind": "subscription", "id": "a"}, row, NOW)
            self.assertEqual(result["status"], "stale_unknown")
            for key in ("used_pct", "remaining_pct", "remaining", "pace_delta"):
                self.assertIsNone(result[key])
        self.assertIsNone(pool("api_cash", {"remaining": 3})["used_pct"])

    def test_three_ledgers_and_separate_currencies(self):
        rows = [pool(), pool("local_guardrail", {"remaining": 3, "limit": 4}),
                pool("api_cash", {"remaining": "2.1", "unit": "CNY"}),
                pool("api_cash", {"remaining": "0.2", "unit": "CNY"}),
                pool("api_cash", {"remaining": 7, "unit": "USD"}),
                pool("expiring_grant", {"remaining": 9, "unit": "CNY"})]
        ledgers = overview(rows)
        self.assertEqual(set(ledgers), {"subscriptions", "balances", "guardrails"})
        self.assertEqual(ledgers["subscriptions"]["count"], 1)
        self.assertEqual(ledgers["guardrails"]["count"], 1)
        self.assertEqual(ledgers["balances"]["by_kind"],
                         {"api_cash": {"CNY": "2.3", "USD": "7"}, "expiring_grant": {"CNY": "9"}})

    def test_off_peak_boundaries_and_weekend(self):
        for clock, active, seconds in (("08:59", True, 60), ("09:00", False, 10800),
                                       ("12:00", True, 7200), ("14:00", False, 14400),
                                       ("17:59", False, 60), ("18:00", True, 54000)):
            result = off_peak(instant("2026-12-16T" + clock))
            self.assertEqual((result["active"], result["seconds"]), (active, seconds))
        for day in ("18T18:00", "19T10:00", "20T17:00"):
            result = off_peak(instant("2026-12-" + day))
            self.assertTrue(result["active"])
            self.assertEqual(result["next_at"], "2026-12-21T09:00:00+08:00")
        self.assertTrue(off_peak(instant("2026-12-16T04:00:00Z"))["active"])
