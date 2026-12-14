# -*- coding: utf-8 -*-
"""signals/chan.py 离线单测：五类信号、牛市前提过滤、证据链、无未来函数。

缠论是“规则近似”（见 docs/chan-spec.md），测试只断言**规则本身被正确执行**，
不宣称复原原典。
"""
import unittest
from datetime import datetime, timedelta, timezone

from etf_tool.config import ChanConfig
from etf_tool.models import Bar, STATUS_INSUFFICIENT
from etf_tool.signals.chan import (APPROX_NOTE, CHAN_LABELS, compute_chan_signals,
                                   male_female_position)

TZ = timezone(timedelta(hours=8))
cfg = ChanConfig()
START = datetime(2020, 1, 1, 15, tzinfo=TZ)


def bars_from_prices(prices, opens=None, volumes=None):
    """统一按顺序生成递增日期的K线（避免拼接导致日期重复）。"""
    out = []
    for i, p in enumerate(prices):
        o = p if opens is None else opens[i]
        v = 1000.0 if volumes is None else volumes[i]
        out.append(Bar(at=START + timedelta(days=i), open=o, high=max(o, p) * 1.01,
                       low=min(o, p) * 0.99, close=p, volume=v))
    return out


def flat_rise():
    return [10.0 + i * 0.02 for i in range(300)]


ACCEL_DAYS = 5


def accelerating_top():
    """230 根横盘 + 40 根慢涨(+10%) + 5 根加速长阳(+5%/日)，总 275 根（>= min_bars=260）。

    对应 docs/signal-spec.md 的 S1 口径：slow_rise_days=40 内涨幅落在 5%~25%，
    随后 acceleration_days=5 内涨幅 >= 10% 且速度为前期 2 倍以上。
    """
    prices = [10.0] * 230
    for j in range(1, 41):
        prices.append(10.0 * (1 + 0.10 * j / 40))      # 40 日 +10%
    base = prices[-1]                                  # = 11.0，加速起点
    for _ in range(ACCEL_DAYS):
        base = base * 1.05                              # 每日 +5%
        prices.append(base)
    return prices


def accel_start_index():
    return len(accelerating_top()) - ACCEL_DAYS


def accelerating_bars():
    prices = accelerating_top()
    opens = list(prices)
    for i in range(len(prices) - 5, len(prices)):
        opens[i] = prices[i] / 1.03                     # 最后 5 根实体 3% > 2.5%
    return bars_from_prices(prices, opens)


class TestDataInsufficient(unittest.TestCase):
    def test_short_history(self):
        bars = bars_from_prices([10 + i * 0.01 for i in range(100)])
        got = compute_chan_signals(bars, bars[-1].at, cfg)
        for name in ("B1", "B2", "B3", "S1", "S2"):
            self.assertIsNone(got[name].triggered)
            self.assertEqual(got[name].status, STATUS_INSUFFICIENT)

    def test_empty(self):
        got = compute_chan_signals([], None, cfg)
        self.assertIsNone(got["B1"].triggered)


class TestBullPrecondition(unittest.TestCase):
    def test_bull_false_blocks_all_buy_points(self):
        """熊市/中性时买点必须被过滤（文章强调的“牛市前提”）。"""
        prices = accelerating_top() + [x * 0.6 for x in reversed(accelerating_top())]
        bars = bars_from_prices(prices)
        got = compute_chan_signals(bars, bars[-1].at, cfg, market_bull=False)
        for name in ("B1", "B2", "B3"):
            self.assertIs(got[name].triggered, False, name + " 不应在非牛市触发")

    def test_bull_flag_recorded_in_evidence(self):
        bars = bars_from_prices(flat_rise())
        got = compute_chan_signals(bars, bars[-1].at, cfg, market_bull=True)
        for name in ("B1", "B2", "B3", "S1", "S2"):
            self.assertIn("market_bull_filter", got[name].evidence)


class TestS1Acceleration(unittest.TestCase):
    def test_s1_fires_on_accelerating_top(self):
        bars = accelerating_bars()
        got = compute_chan_signals(bars, bars[-1].at, cfg)
        self.assertTrue(got["S1"].triggered, "加速冲顶应触发第一卖点")
        # 连续三根长阳：第 3 根加速日才确认（不是第 1 根）
        self.assertEqual(got["S1"].trigger_date, bars[accel_start_index() + 2].date_str)
        self.assertIn("volume_ratio", got["S1"].evidence)
        self.assertIn("accelerate_gain", got["S1"].evidence)
        self.assertGreaterEqual(got["S1"].evidence["accelerate_gain"], 0.10)

    def test_s1_not_fired_without_acceleration(self):
        bars = bars_from_prices(flat_rise())
        got = compute_chan_signals(bars, bars[-1].at, cfg)
        self.assertFalse(got["S1"].triggered)


class TestB1RequiresListing(unittest.TestCase):
    def test_b1_needs_listing_date(self):
        """第一买点要求从真实上市首日开始的数据；无上市日时不得输出 B1。"""
        prices = [10.0] * 120 + [10.0 * (1 + 0.02 * j) for j in range(1, 160)]
        bars = bars_from_prices(prices)
        got = compute_chan_signals(bars, bars[-1].at, cfg, market_bull=True, listing_date=None)
        self.assertFalse(got["B1"].triggered)

    def test_b1_not_triggered_without_sufficient_consolidation(self):
        """调整不足 10-12 周（60 个交易日）时不得触发 B1。"""
        prices = [10.0] * 120 + [10.0 * (1 + 0.01 * j) for j in range(1, 160)]
        bars = bars_from_prices(prices, volumes=[1000.0] * 120 + [3000.0] * 159)
        got = compute_chan_signals(bars, bars[-1].at, cfg, market_bull=True,
                                   listing_date=bars[0].date_str)
        self.assertFalse(got["B1"].triggered)


class TestEvidenceChain(unittest.TestCase):
    def test_all_signals_have_labels_and_approx_note(self):
        bars = bars_from_prices(accelerating_top() + [10.0] * 20)
        got = compute_chan_signals(bars, bars[-1].at, cfg, market_bull=True)
        for name in ("B1", "B2", "B3", "S1", "S2"):
            self.assertEqual(got[name].evidence["label"], CHAN_LABELS[name])
            self.assertEqual(got[name].evidence["approx"], APPROX_NOTE)

    def test_triggered_signal_has_confidence_and_date(self):
        bars = accelerating_bars()
        got = compute_chan_signals(bars, bars[-1].at, cfg)
        s1 = got["S1"]
        self.assertTrue(s1.triggered)
        self.assertIn(s1.confidence, ("high", "medium", "low"))
        self.assertTrue(s1.note.startswith(APPROX_NOTE))
        self.assertIn("trigger", s1.evidence)
        self.assertIsNotNone(s1.trigger_date)

    def test_not_a_bare_boolean(self):
        """每个信号必须有证据字典，不能只返回布尔值。"""
        bars = bars_from_prices(flat_rise())
        got = compute_chan_signals(bars, bars[-1].at, cfg, market_bull=True)
        for name, res in got.items():
            self.assertIsInstance(res.evidence, dict)
            self.assertTrue(res.evidence)


class TestNoLookahead(unittest.TestCase):
    def test_prefix_consistency(self):
        prices = accelerating_top() + [x * 0.99 for x in reversed(accelerating_top())]
        bars = bars_from_prices(prices)
        full = compute_chan_signals(bars, bars[-1].at, cfg, market_bull=True)
        for k in (260, 300, len(bars) - 1, len(bars)):
            sub = compute_chan_signals(bars[:k], bars[k - 1].at, cfg, market_bull=True)
            for name in ("B1", "B2", "B3", "S1", "S2"):
                if sub[name].triggered and full[name].triggered:
                    self.assertEqual(sub[name].trigger_date, full[name].trigger_date,
                                     "前缀 %d 的 %s 触发日与全量不一致" % (k, name))

    def test_as_of_filters_future(self):
        bars = accelerating_bars()
        as_of = bars[200].at
        got = compute_chan_signals(bars, as_of, cfg, market_bull=True)
        for name in ("B1", "B2", "B3", "S1", "S2"):
            if got[name].triggered:
                self.assertLessEqual(got[name].trigger_date, bars[200].date_str)

    def test_naive_as_of_rejected(self):
        with self.assertRaises(ValueError):
            compute_chan_signals(bars_from_prices(flat_rise()), datetime(2025, 1, 1))


class TestMaleFemalePosition(unittest.TestCase):
    def test_female_in_uptrend(self):
        bars = bars_from_prices([10 + i * 0.05 for i in range(60)])
        pos = male_female_position(bars, cfg)
        self.assertEqual(pos["position"], "女上位")
        self.assertTrue(pos["ma_fast_up"])

    def test_male_in_downtrend(self):
        bars = bars_from_prices([30 - i * 0.05 for i in range(60)])
        pos = male_female_position(bars, cfg)
        self.assertEqual(pos["position"], "男上位")

    def test_insufficient(self):
        pos = male_female_position(bars_from_prices([10] * 5), cfg)
        self.assertIsNone(pos["position"])


if __name__ == "__main__":
    unittest.main()
