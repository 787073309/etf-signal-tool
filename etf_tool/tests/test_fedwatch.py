# -*- coding: utf-8 -*-
"""美联储观察（CME FedWatch 等价）模块离线单测。

全部无网络：用构造数据验证解析、归类、降级行为。
"""
from __future__ import annotations

import unittest

from etf_tool.fedwatch import (rows_for_table, summarize_meeting,
                               _parse_meeting_time)


def _poly_meeting(date: str, buckets: dict) -> dict:
    """构造一个 Polymarket 风格的会议记录。"""
    return {
        "meeting_date": date,
        "source": "polymarket",
        "event_title": "Fed Decision test?",
        "buckets": [{"label": k, "prob": v, "kind": kind}
                    for k, (v, kind) in buckets.items()],
    }


class ParseMeetingTimeTest(unittest.TestCase):
    def test_standard_format(self):
        self.assertEqual(_parse_meeting_time("Dec 09, 2026 02:00PM ET"), "2026-12-09")

    def test_january_format(self):
        self.assertEqual(_parse_meeting_time("Jan 27, 2027 01:00PM ET"), "2027-01-27")

    def test_single_digit_day_padded(self):
        self.assertEqual(_parse_meeting_time("Mar 07, 2027 02:00PM ET"), "2027-03-07")

    def test_invalid_returns_none(self):
        self.assertIsNone(_parse_meeting_time("no date here"))


class SummarizeTest(unittest.TestCase):
    def test_three_bucket_aggregation(self):
        m = _poly_meeting("2026-12-10", {
            "No change": (21.5, "不变"),
            "25 bps increase": (76.5, "加息"),
            "50+ bps increase": (0.65, "加息"),
            "25 bps decrease": (0.65, "降息"),
            "50+ bps decrease": (0.75, "降息"),
        })
        s = summarize_meeting(m)
        self.assertAlmostEqual(s["不变"], 21.5, places=2)
        self.assertAlmostEqual(s["加息"], 77.15, places=2)
        self.assertAlmostEqual(s["降息"], 1.40, places=2)
        self.assertEqual(s["最可能档位"], "25 bps increase")
        self.assertAlmostEqual(s["最可能概率"], 76.5, places=2)

    def test_sums_to_hundred(self):
        m = _poly_meeting("2027-01-28", {
            "No change": (73.5, "不变"),
            "25 bps increase": (18.5, "加息"),
            "50+ bps increase": (0.75, "加息"),
            "25 bps decrease": (3.95, "降息"),
            "50+ bps decrease": (1.40, "降息"),
        })
        s = summarize_meeting(m)
        total = s["加息"] + s["降息"] + s["不变"]
        self.assertAlmostEqual(total, 98.1, places=1)

    def test_empty_buckets_does_not_crash(self):
        s = summarize_meeting({"meeting_date": "2027-01-01", "buckets": []})
        self.assertEqual(s["加息"], 0.0)
        self.assertEqual(s["降息"], 0.0)
        self.assertEqual(s["不变"], 0.0)


class RowsTest(unittest.TestCase):
    def test_rows_have_all_columns(self):
        fed = {"meetings": [summarize_meeting(_poly_meeting("2026-12-10", {
            "No change": (21.5, "不变"),
            "25 bps increase": (76.5, "加息"),
        }))], "source": "polymarket", "note": "ok"}
        rows = rows_for_table(fed, 6)
        self.assertEqual(len(rows), 1)
        for col in ("会议日期", "加息", "降息", "不变", "最可能", "来源", "备注"):
            self.assertIn(col, rows[0])
        self.assertEqual(rows[0]["会议日期"], "2026-12-10")
        self.assertEqual(rows[0]["加息"], "76.5%")
        self.assertIn("链上", rows[0]["来源"])

    def test_no_data_shows_unavailable_not_zero(self):
        """无数据必须显示「不可用」，不能填 0（项目硬约束）。"""
        rows = rows_for_table({"meetings": [], "source": "", "note": "全部失败"}, 6)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["会议日期"], "不可用")
        self.assertIn("全部失败", rows[0]["备注"])

    def test_max_meetings_limits_rows(self):
        ms = [summarize_meeting(_poly_meeting("2027-0%d-10" % (i + 1), {
            "No change": (100.0, "不变")})) for i in range(9)]
        rows = rows_for_table({"meetings": ms, "source": "polymarket", "note": ""}, 3)
        self.assertEqual(len(rows), 3)


class CumulativeTest(unittest.TestCase):
    """累计口径（CME FedWatch 官网口径）离线单测。"""

    def _mk(self, date, buckets):
        return {"meeting_date": date, "source": "polymarket",
                "明细": [{"label": k, "prob": v, "kind": kind}
                        for k, (v, kind) in buckets.items()]}

    def test_single_meeting_cumulative_equals_once(self):
        from etf_tool.fedwatch import cumulative_distributions
        ms = [self._mk("2026-12-10", {
            "No change": (21.5, "不变"),
            "25 bps increase": (76.5, "加息"),
        })]
        cum = cumulative_distributions(ms)
        self.assertTrue(cum[0]["可用"])
        self.assertAlmostEqual(cum[0]["累计不变"], 21.5, places=1)
        self.assertAlmostEqual(cum[0]["累计加息25bp"], 76.5, places=1)

    def test_two_meetings_convolution(self):
        from etf_tool.fedwatch import cumulative_distributions
        ms = [
            self._mk("2026-12-10", {"No change": (50.0, "不变"),
                                    "25 bps increase": (50.0, "加息")}),
            self._mk("2027-01-28", {"No change": (50.0, "不变"),
                                    "25 bps increase": (50.0, "加息")}),
        ]
        cum = cumulative_distributions(ms)
        self.assertAlmostEqual(cum[1]["累计不变"], 25.0, places=1)
        self.assertAlmostEqual(cum[1]["累计加息25bp"], 50.0, places=1)
        self.assertAlmostEqual(cum[1]["累计加息50bp+"], 25.0, places=1)

    def test_cumulative_sums_to_hundred(self):
        from etf_tool.fedwatch import cumulative_distributions
        ms = [
            self._mk("2026-12-10", {"No change": (21.5, "不变"),
                                    "25 bps increase": (76.5, "加息"),
                                    "25 bps decrease": (2.0, "降息")}),
            self._mk("2027-01-28", {"No change": (73.5, "不变"),
                                    "25 bps increase": (18.5, "加息"),
                                    "25 bps decrease": (8.0, "降息")}),
        ]
        cum = cumulative_distributions(ms)
        self.assertAlmostEqual(cum[1]["合计校验"], 100.0, places=0)

    def test_unparsable_bucket_marked_unavailable(self):
        from etf_tool.fedwatch import cumulative_distributions
        ms = [{"meeting_date": "2027-01-01", "明细": []}]
        cum = cumulative_distributions(ms)
        self.assertFalse(cum[0]["可用"])

    def test_cumulative_rows_columns(self):
        from etf_tool.fedwatch import cumulative_rows
        fed = {"meetings": [self._mk("2026-12-10", {
            "No change": (21.5, "不变"),
            "25 bps increase": (76.5, "加息")})],
            "source": "polymarket", "note": ""}
        rows = cumulative_rows(fed, 6)
        for col in ("会议日期", "累计不变", "累计加息25bp", "累计加息50bp+",
                    "累计降息25bp", "累计降息50bp+", "合计校验", "备注"):
            self.assertIn(col, rows[0])

    def test_no_data_shows_unavailable(self):
        from etf_tool.fedwatch import cumulative_rows
        rows = cumulative_rows({"meetings": [], "note": "失败"}, 6)
        self.assertEqual(rows[0]["会议日期"], "不可用")


if __name__ == "__main__":
    unittest.main()