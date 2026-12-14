# -*- coding: utf-8 -*-
"""择时提醒的离线单元测试（不打网络、不推送）。"""
import unittest

import timing_alert as T


class RuleTest(unittest.TestCase):
    """用构造的行情验证规则边界，避免依赖网络。"""

    def _item(self, code):
        return next(x for x in T.WATCH if x["code"] == code)

    def _analyze_with(self, code, closes):
        """把 fetch_daily 替换成构造数据后调用 analyze。"""
        orig = T.fetch_daily
        T.fetch_daily = lambda sym, bars=800: [
            ("2026-01-%02d" % (i % 28 + 1), c) for i, c in enumerate(closes)]
        try:
            return T.analyze(self._item(code))
        finally:
            T.fetch_daily = orig

    def test_dividend_buy_zone(self):
        """红利低波：回撤 10% 应命中 ★买入区间。"""
        closes = [1.0] * 300
        closes[-1] = 0.90          # 回撤 10%
        r = self._analyze_with("512890", closes)
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "★买入区间")
        self.assertEqual(r["level"], 2)

    def test_dividend_too_high(self):
        """红利低波：贴近高点应为偏高（不追）。"""
        closes = [1.0] * 300
        closes[-1] = 0.995         # 回撤 0.5%
        r = self._analyze_with("512890", closes)
        self.assertEqual(r["status"], "偏高")
        self.assertEqual(r["level"], 0)

    def test_dividend_watch_zone(self):
        """红利低波：回撤 5% 应为观察。"""
        closes = [1.0] * 300
        closes[-1] = 0.95
        r = self._analyze_with("512890", closes)
        self.assertEqual(r["status"], "观察")

    def test_gold_do_not_buy_dip(self):
        """黄金：跌破年线且回撤>15% 必须提示勿抄底。"""
        closes = [10.0] * 300
        closes[-1] = 7.0           # 回撤 30%，远低于年线
        r = self._analyze_with("518880", closes)
        self.assertEqual(r["status"], "⚠勿抄底")
        self.assertEqual(r["level"], 0)

    def test_gold_trend_hold(self):
        """黄金：贴近高点且在年线上方应为顺势持有。"""
        closes = [10.0] * 300
        closes[-1] = 10.1          # 创新高
        r = self._analyze_with("518880", closes)
        self.assertEqual(r["status"], "★顺势持有")

    def test_insufficient_data(self):
        """K线不足时不能编造结论。"""
        r = self._analyze_with("512890", [1.0] * 10)
        self.assertFalse(r["ok"])
        self.assertIn("不足", r["error"])

    def test_report_contains_all(self):
        """报告必须包含每个标的，失败项也要列出。"""
        results = [
            {"ok": True, "code": "512890", "name": "红利低波", "status": "观察",
             "level": 1, "price": 1.2, "drawdown": -0.05, "above_year": True,
             "advice": "x"},
            {"ok": False, "code": "518880", "name": "黄金", "error": "网络失败"},
        ]
        txt = T.build_report(results, "2026-10-22")
        self.assertIn("512890", txt)
        self.assertIn("518880", txt)
        self.assertIn("取数失败", txt)


if __name__ == "__main__":
    unittest.main()
