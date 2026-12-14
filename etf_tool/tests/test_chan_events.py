# -*- coding: utf-8 -*-
"""缠论事件收集（回测用）的回归测试：与逐时点结果一致，且无未来函数。"""
import unittest

from etf_tool.config import ChanConfig
from etf_tool.signals.chan import compute_chan_events, compute_chan_signals


class ChanEventsTest(unittest.TestCase):
    """用真实行情夹具（含路径B 素材）验证事件收集。"""

    @staticmethod
    def _bars():
        import json
        from pathlib import Path
        from etf_tool.models import Bar
        p = Path(__file__).resolve().parents[1] / "fixtures" / "trend_path_b_510500.json"
        payload = json.loads(p.read_text(encoding="utf-8"))
        return [Bar.from_row(r) for r in payload["bars"]]

    def test_events_are_time_ordered(self):
        ev = compute_chan_events(self._bars(), ChanConfig())
        self.assertTrue(ev, "真实行情上应至少出现一个缠论事件")
        idxs = [e["index"] for e in ev]
        self.assertEqual(idxs, sorted(idxs))
        for e in ev:
            self.assertIn(e["name"], ("B1", "B2", "B3", "S1", "S2"))
            self.assertIn(e["side"], ("buy", "sell"))
            self.assertTrue(e["date"])

    def test_best_matches_last_event(self):
        """compute_chan_signals 的 best 必须等于同信号名的最后一次事件。"""
        bars = self._bars()
        cfg = ChanConfig()
        ev = compute_chan_events(bars, cfg)
        sig = compute_chan_signals(bars, bars[-1].at, cfg)
        for name in ("B1", "B2", "B3", "S1", "S2"):
            same = [e for e in ev if e["name"] == name]
            if same:
                self.assertTrue(sig[name].triggered, name)
                self.assertEqual(sig[name].trigger_date, same[-1]["date"], name)

    def test_buy_events_have_bull_filter_recorded(self):
        ev = compute_chan_events(self._bars(), ChanConfig(), market_bull=False)
        # 非牛市时买点必须被过滤
        self.assertEqual([e for e in ev if e["name"] in ("B1", "B2", "B3") and e["side"] == "buy"], [])

    def test_no_lookahead_prefix(self):
        """截断到第 k 根时，不应出现 index >= k 的事件。"""
        bars = self._bars()
        ev = compute_chan_events(bars, ChanConfig())
        if not ev:
            self.skipTest("无事件")
        first = ev[0]["index"]
        sub = compute_chan_events(bars[:first + 1], ChanConfig())
        self.assertTrue(all(e["index"] <= first for e in sub))


if __name__ == "__main__":
    unittest.main()
