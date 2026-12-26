"""重置公告的离线换算和雷达兼容性。"""

import unittest
from calendar import isleap

from quotapilot.reset_radar import convert_reset_time_to_bj, parse_radar, parse_resets


class ResetTimeTests(unittest.TestCase):
    def test_beijing_midnight_over_a_gregorian_cycle(self):
        # 400 年覆盖世纪平年、世纪闰年以及它们前后的跨年。
        for year in range(2000, 2400):
            with self.subTest(year=year):
                next_day = "02-29" if isleap(year) else "03-01"
                stamp = convert_reset_time_to_bj(f"{year}-02-28T16:00:00Z")
                self.assertEqual(stamp["bj_iso"], f"{year}-{next_day}T00:00:00+08:00")
                if isleap(year):
                    self.assertEqual(convert_reset_time_to_bj(f"{year}-02-29 08:00 PT")["bj_text"],
                                     f"{year}-03-01 00:00:00")
                else:
                    with self.assertRaises(ValueError):
                        convert_reset_time_to_bj(f"{year}-02-29 08:00 PT")
                self.assertEqual(convert_reset_time_to_bj(f"{year}-12-31 08:00 PST")["bj_text"],
                                 f"{year + 1}-01-01 00:00:00")

    def test_fixed_pacific_offsets_are_independent_of_season(self):
        for date in ("2026-12-26", "2026-07-04"):
            for zone, hour in (("PST", 18), ("PDT", 17)):
                with self.subTest(date=date, zone=zone):
                    result = convert_reset_time_to_bj(f"{date} 10:00 {zone}")
                    self.assertEqual(result["utc_iso"], f"{date}T{hour}:00:00+00:00")
                    self.assertEqual(result["source_tz"], zone)
        self.assertEqual(convert_reset_time_to_bj("2026-07-04 10:00 PDT")["bj_iso"],
                         "2026-07-05T01:00:00+08:00")

    def test_tibo_window_comparison_and_radar_round_trip(self):
        # 用合成的 Tibo 窗口核对两个端点，不依赖真实公告或系统时钟。
        start = convert_reset_time_to_bj("2026-12-26 10:00 PST")
        end = convert_reset_time_to_bj("2026-12-26 19:00 UTC")
        self.assertEqual(start["comparison"], "2026-12-26 10:00:00 PST / 2026-12-26 11:00:00 PDT / "
                         "2026-12-26 18:00:00 UTC → 2026-12-27 02:00:00 北京时间")
        self.assertEqual((start["bj_text"], end["bj_text"]), ("2026-12-27 02:00:00", "2026-12-27 03:00:00"))
        feed = {"items": [{"scheduledAt": start["utc_iso"]}, {"scheduledAt": end["bj_iso"]}]}
        self.assertEqual([e["at"] for e in parse_resets(feed)], [start["bj_iso"], end["bj_iso"]])
        self.assertEqual(parse_radar(feed)["events"], parse_resets(feed))

    def test_utc_beijing_aliases_and_iso_offsets(self):
        for value, source in (("2026-12-26 18:00 UTC", "UTC"), ("2026-12-26 18:00 gmt", "GMT"),
                              ("2026-12-26T18:00:00Z", "Z"), ("2026-12-26T10:00:00-08:00", "-08:00"),
                              ("2026-12-26 23:30+0530", "+0530"), ("2026-12-27 02:00 BJ", "BJ"),
                              ("2026-12-27 02:00 BJT", "BJT"), ("2026-12-27 02:00 CST", "CST")):
            with self.subTest(value=value):
                result = convert_reset_time_to_bj(value)
                self.assertEqual(result["bj_iso"], "2026-12-27T02:00:00+08:00")
                self.assertEqual(result["source_tz"], source)

    def test_unix_seconds_milliseconds_and_fractional_precision(self):
        expected = convert_reset_time_to_bj("2026-12-26T18:00:00.125Z")
        for stamp in (1798308000.125, 1798308000125, "1798308000125"):
            with self.subTest(stamp=stamp):
                self.assertEqual(convert_reset_time_to_bj(stamp)["bj_iso"], expected["bj_iso"])
        self.assertEqual(expected["bj_iso"], "2026-12-27T02:00:00.125000+08:00")
        self.assertEqual(convert_reset_time_to_bj(0)["bj_iso"], "1970-01-01T08:00:00+08:00")

    def test_pt_switches_at_local_boundaries(self):
        for local, resolved, bj in (("03-08 01:59:59", "PST", "03-08 17:59:59"),
                                    ("03-08 03:00:00", "PDT", "03-08 18:00:00"),
                                    ("11-01 00:59:59", "PDT", "11-01 15:59:59"),
                                    ("11-01 02:00:00", "PST", "11-01 18:00:00"),
                                    ("12-26 10:00:00", "PST", "12-27 02:00:00")):
            with self.subTest(local=local):
                result = convert_reset_time_to_bj(f"2026-{local} PT")
                self.assertEqual((result["source_tz"], result["resolved_tz"]), ("PT", resolved))
                self.assertEqual(result["bj_text"], f"2026-{bj}")
        # 另一年的切换日期不同。
        self.assertEqual(convert_reset_time_to_bj("2027-03-08 10:00 PT")["resolved_tz"], "PST")
        self.assertEqual(convert_reset_time_to_bj("2027-11-01 10:00 PT")["resolved_tz"], "PDT")

    def test_pt_rejects_skipped_and_repeated_hour(self):
        for local in ("03-08 02:00", "03-08 02:59:59", "11-01 01:00", "11-01 01:59:59"):
            with self.subTest(local=local), self.assertRaisesRegex(ValueError, "PST.*PDT"):
                convert_reset_time_to_bj(f"2026-{local} PT")
        for zone, hour in (("PDT", 16), ("PST", 17)):
            self.assertEqual(convert_reset_time_to_bj(f"2026-11-01 01:30 {zone}")["bj_text"],
                             f"2026-11-01 {hour}:30:00")

    def test_invalid_and_unzoned_values_are_never_assumed_local(self):
        for value in (None, True, False, "", "invalid", "2026-02-29 10:00 PST", "2026-12-26T24:00Z",
                      "2026-12-26 10:00", "2026-12-26", "2026-12-26 10:00 EST", "2026-12-26T18:00Z PT",
                      "2026-12-26 10:00+24:00", "2026-12-26 10:00+01:60", "9999-12-31 23:59 UTC",
                      "0001-01-01 00:00 UTC", float("nan"), float("inf"), 10**30):
            with self.subTest(value=value), self.assertRaises(ValueError):
                convert_reset_time_to_bj(value)
