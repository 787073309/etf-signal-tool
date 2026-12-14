# -*- coding: utf-8 -*-
"""indicators.py 的离线单测：均线/EMA/MACD/摆动点/周线聚合/回撤。"""
import unittest
from datetime import datetime, timedelta, timezone

from etf_tool.indicators import (ema, macd, max_drawdown, resample_weekly, sma, swing_pivots)
from etf_tool.models import Bar

TZ = timezone(timedelta(hours=8))


def bars_from(prices, start="2024-01-01", step_days=1):
    origin = datetime.fromisoformat(start + "T15:00:00+08:00")
    out = []
    for i, p in enumerate(prices):
        out.append(Bar(at=origin + timedelta(days=i * step_days), open=p, high=p + 0.5,
                       low=p - 0.5, close=p, volume=100.0))
    return out


class TestSma(unittest.TestCase):
    def test_manual_values(self):
        self.assertEqual(sma([1, 2, 3, 4], 3), [None, None, 2.0, 3.0])

    def test_not_enough_bars_returns_none(self):
        self.assertEqual(sma([1, 2], 5), [None, None])

    def test_invalid_window(self):
        with self.assertRaises(ValueError):
            sma([1, 2, 3], 0)


class TestEma(unittest.TestCase):
    def test_seed_is_first_value(self):
        self.assertEqual(ema([10, 13], 3)[0], 10)

    def test_alpha_formula(self):
        # alpha = 2/(3+1) = 0.5 → 0.5*13 + 0.5*10 = 11.5
        self.assertAlmostEqual(ema([10, 13], 3)[1], 11.5)

    def test_macd_matches_manual(self):
        dif, dea, hist = macd([10, 13], 2, 3, 2)
        self.assertAlmostEqual(dif[0], 0.0)
        self.assertAlmostEqual(dif[1], 0.5)
        self.assertAlmostEqual(hist[-1], 2 * (dif[-1] - dea[-1]))
        for a, b, c in zip(dif, dea, hist):
            self.assertAlmostEqual(c, 2 * (a - b))


class TestSwingPivots(unittest.TestCase):
    def test_only_right_confirmed_pivots(self):
        highs = [1, 2, 3, 4, 5, 4, 3, 2, 1]
        lows = [h - 1 for h in highs]
        got = swing_pivots(highs, lows, 2, 2)
        self.assertEqual([(i, k) for i, k, _ in got], [(4, "H")])
        self.assertEqual(got[0][2], 6)  # confirm_index = pivot + right

    def test_unconfirmed_extremum_never_returned(self):
        """最右侧的极值（右侧不足 N 根）绝不能出现——这是防过早的核心。"""
        highs = [1, 2, 3, 4, 5]
        lows = [h - 1 for h in highs]
        got = swing_pivots(highs, lows, 2, 2)
        self.assertEqual(got, [])

    def test_plateau_is_not_a_pivot(self):
        highs = [1, 2, 3, 3, 3, 2, 1]
        lows = [0, 1, 2, 2, 2, 1, 0]
        got = swing_pivots(highs, lows, 1, 1)
        self.assertEqual(got, [])


class TestWeeklyResample(unittest.TestCase):
    def test_ohlc_aggregation_and_confirm_time(self):
        # 2024-01-01 是周一
        days = ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
        bars = [Bar(at=datetime.fromisoformat(d + "T15:00:00+08:00"),
                    open=10 + i, high=12 + i, low=9 + i, close=11 + i, volume=100 + i)
                for i, d in enumerate(days)]
        weekly = resample_weekly(bars)
        self.assertEqual(len(weekly), 1)
        w = weekly[0]
        self.assertEqual(w.open, 10)
        self.assertEqual(w.high, 16)
        self.assertEqual(w.low, 9)
        self.assertEqual(w.close, 15)
        self.assertEqual(w.volume, 510)
        self.assertEqual(w.at, bars[-1].at)  # 周K确认时刻 = 该周最后一根日K收盘

    def test_two_weeks_split(self):
        days = [datetime(2024, 1, 1, 15, tzinfo=TZ) + timedelta(days=i) for i in range(8)]
        bars = [Bar(at=d, open=10, high=11, low=9, close=10, volume=1) for d in days]
        self.assertEqual(len(resample_weekly(bars)), 2)

    def test_missing_amount_yields_none(self):
        bars = [Bar(at=datetime(2024, 1, 1, 15, tzinfo=TZ), open=1, high=1, low=1, close=1,
                    volume=1, amount=None)]
        self.assertIsNone(resample_weekly(bars)[0].amount)


class TestMaxDrawdown(unittest.TestCase):
    def test_simple(self):
        self.assertAlmostEqual(max_drawdown([1, 2, 1]), -0.5)

    def test_monotonic_increase(self):
        self.assertAlmostEqual(max_drawdown([1, 2, 3]), 0.0)


class TestBarValidation(unittest.TestCase):
    def test_rejects_bad_ohlc(self):
        with self.assertRaises(ValueError):
            Bar(at=datetime(2024, 1, 1, 15, tzinfo=TZ), open=10, high=9, low=11, close=10).validate()

    def test_rejects_naive_datetime(self):
        with self.assertRaises(ValueError):
            Bar(at=datetime(2024, 1, 1, 15), open=10, high=11, low=9, close=10).validate()


if __name__ == "__main__":
    unittest.main()
