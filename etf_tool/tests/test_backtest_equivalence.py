# -*- coding: utf-8 -*-
"""回测口径回归测试（离线）：单遍扫描与逐时点重算的事件日必须一致。

若不一致，说明回测存在未来函数，tools/backtest_all_signals.py 的结论不可信。
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from etf_tool.config import DEFAULT  # noqa: E402
from etf_tool.models import Bar  # noqa: E402


class TrendEventEquivalenceTest(unittest.TestCase):
    @staticmethod
    def _bars():
        p = ROOT / "etf_tool" / "fixtures" / "trend_path_b_510500.json"
        payload = json.loads(p.read_text(encoding="utf-8"))
        return [Bar.from_row(r) for r in payload["bars"]]

    def test_single_pass_equals_walkforward(self):
        """两种口径必须给出完全相同的事件日集合。"""
        from backtest_all_signals import (_trend_event_days_series,
                                          _trend_event_days_walkforward)
        bars = self._bars()
        a = sorted((n, i) for n, i, _ in _trend_event_days_series(bars))
        b = sorted((n, i) for n, i, _ in _trend_event_days_walkforward(bars))
        self.assertEqual(a, b, "单遍扫描与逐时点重算不一致：存在未来函数")
        self.assertTrue(a, "真实行情上应至少有一个买卖点事件")

    def test_events_are_not_deduplicated(self):
        """买卖点是反复出现的事件，不能每个标的只记第一次。"""
        from backtest_all_signals import _trend_event_days_series
        bars = self._bars()
        ev = _trend_event_days_series(bars)
        buys = [e for e in ev if e[0] == "good_buy"]
        self.assertGreater(len(buys), 1, "好的买点在同一标的上应多次出现（不能只记第一次）")


if __name__ == "__main__":
    unittest.main()
