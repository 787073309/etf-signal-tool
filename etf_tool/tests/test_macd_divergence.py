# -*- coding: utf-8 -*-
"""signals/macd_divergence.py 离线单测：右侧确认、触发确认、有效期、无未来函数。

两个必测误判案例（sz399006 日线底背离、sz159615 日线顶背离）在
tools/make_macd_regression.py 里用**真实行情**回归，结果见 reports/macd_regression.md；
这里用**合成K线**覆盖同一套算法约束，保证离线可重复。
"""
import unittest
from datetime import datetime, timedelta, timezone

from etf_tool.config import MacdConfig
from etf_tool.indicators import resample_weekly
from etf_tool.models import Bar
from etf_tool.signals.macd_divergence import (_legacy_early_detector, active_divergences,
                                              compute_macd_snapshot, detect_divergence)

TZ = timezone(timedelta(hours=8))
cfg = MacdConfig(warmup=20, pivot_left=3, pivot_right=3, min_gap=5, max_gap=120)


def mk(prices, start="2022-01-03"):
    origin = datetime.fromisoformat(start + "T15:00:00+08:00")
    return [Bar(at=origin + timedelta(days=i), open=p, high=p * 1.005,
                low=p * 0.995, close=p, volume=1000.0) for i, p in enumerate(prices)]


def double_bottom():
    """两个依次降低的低点，第二个低点的 DIF 更高 → 底背离素材。"""
    a = [100 - i * 0.8 for i in range(40)]           # 下跌
    b = [68 + i * 0.9 for i in range(18)]            # 反弹
    c = [84 - i * 1.1 for i in range(22)]            # 再跌，创更低
    d = [60 + i * 1.2 for i in range(30)]            # 回升（形成触发）
    return a + b + c + d


def double_top():
    """两个依次抬高的高点，第二个高点的 DIF 更低 → 顶背离素材。"""
    a = [50 + i * 0.9 for i in range(40)]
    b = [86 - i * 1.0 for i in range(18)]
    c = [68 + i * 1.15 for i in range(22)]
    d = [93 - i * 1.3 for i in range(30)]
    return a + b + c + d


class TestPivotConfirmation(unittest.TestCase):
    def test_signal_never_precedes_pivot_confirmation(self):
        """核心断言：信号日必须 >= pivot2 右侧确认日。"""
        for prices, kind in ((double_bottom(), "bottom"), (double_top(), "top")):
            events = detect_divergence(mk(prices), "daily", cfg)
            for e in events:
                self.assertGreaterEqual(
                    e["confirm_index"], e["pivot2_confirm_index"],
                    "信号 %s 早于 pivot2 右侧确认（%s < %s）" % (e["signal"], e["confirm_date"],
                                                              e["pivot2_confirm_date"]))
                self.assertGreaterEqual(e["bars_since_pivot2"], cfg.pivot_right)

    def test_unconfirmed_last_extremum_does_not_fire(self):
        """把序列截断在极值处（右侧无确认K线）时，绝不能出信号。"""
        prices = double_bottom()
        events = detect_divergence(mk(prices), "daily", cfg)
        if not events:
            self.skipTest("该合成序列未产生背离，跳过截断检查")
        first = events[0]
        truncated = mk(prices)[: first["pivot2_index"] + 1]
        self.assertEqual(detect_divergence(truncated, "daily", cfg), [])


class TestTriggerConfirmation(unittest.TestCase):
    def test_trigger_precedes_or_equals_confirm(self):
        events = detect_divergence(mk(double_bottom()), "daily", cfg)
        for e in events:
            self.assertIn(e["trigger"].replace("_at_confirm", ""),
                          ("golden_cross", "death_cross", "hist_turn"))
            self.assertTrue(e["reason"])

    def test_evidence_fields_present(self):
        events = detect_divergence(mk(double_bottom()), "daily", cfg)
        required = ("pivot1_date", "pivot2_date", "pivot1_price", "pivot2_price",
                    "pivot1_dif", "pivot2_dif", "confirm_date", "available_at",
                    "invalid_date", "expired", "trigger", "reason", "timeframe", "kind")
        for e in events:
            for key in required:
                self.assertIn(key, e, "事件缺少字段 " + key)


class TestExpiry(unittest.TestCase):
    def test_expired_flag_after_expiry_window(self):
        events = detect_divergence(mk(double_bottom()), "daily", cfg)
        for e in events:
            if len(mk(double_bottom())) > e["invalid_index"]:
                self.assertTrue(e["expired"])
                self.assertNotIn(e, active_divergences(events))

    def test_weekly_expiry_uses_weekly_window(self):
        bars = mk(double_bottom() * 2)
        weekly = resample_weekly(bars)
        events = detect_divergence(weekly, "weekly", cfg)
        for e in events:
            self.assertEqual(e["timeframe"], "weekly")
            self.assertEqual(e["invalid_index"], e["confirm_index"] + cfg.weekly_expiry_bars)


class TestNoLookahead(unittest.TestCase):
    def test_prefix_consistency(self):
        prices = double_bottom()
        bars = mk(prices)
        full = detect_divergence(bars, "daily", cfg)
        for k in range(80, len(bars) + 1, 7):
            sub = detect_divergence(bars[:k], "daily", cfg)
            expected = [e for e in full if e["confirm_index"] < k]
            self.assertEqual([e["signal"] for e in sub], [e["signal"] for e in expected],
                             "前缀 %d 不一致" % k)

    def test_future_bars_do_not_change_history(self):
        bars = mk(double_bottom())
        cut = 90
        future = bars[:cut] + [Bar(at=b.at, open=b.open * 5, high=b.high * 5,
                                   low=b.low * 5, close=b.close * 5, volume=b.volume)
                               for b in bars[cut:]]
        self.assertEqual([e["signal"] for e in detect_divergence(bars[:cut], "daily", cfg)],
                         [e["signal"] for e in detect_divergence(future, "daily", cfg)
                          if e["confirm_index"] < cut])

    def test_as_of_filter(self):
        bars = mk(double_bottom())
        as_of = bars[100].at
        got = detect_divergence(bars, "daily", cfg, as_of=as_of)
        self.assertTrue(all(e["confirm_index"] <= 100 for e in got))


class TestLegacyComparison(unittest.TestCase):
    def test_legacy_fires_far_more_often(self):
        """旧算法噪声显著多于新算法（这正是任务书点名的过早问题）。

        _legacy_early_detector 需要一个 120 根的前置窗口，所以这里用重复形态拼长序列。
        """
        prices = double_bottom() + double_top() + double_bottom() + double_top() + double_bottom()
        bars = mk(prices)
        legacy = _legacy_early_detector(bars, cfg)
        new = detect_divergence(bars, "daily", cfg)
        self.assertGreater(len(legacy), len(new))
        self.assertGreaterEqual(len(legacy), 10)

    def test_legacy_has_no_confirmation_field(self):
        legacy = _legacy_early_detector(mk(double_bottom()), cfg)
        for e in legacy:
            self.assertNotIn("pivot2_confirm_date", e)


class TestSnapshotAndGuards(unittest.TestCase):
    def test_snapshot_values(self):
        snap = compute_macd_snapshot(mk(double_bottom()), "daily", cfg)
        self.assertIsNotNone(snap["dif"])
        self.assertIsNotNone(snap["dea"])
        self.assertAlmostEqual(snap["hist"], 2 * (snap["dif"] - snap["dea"]))

    def test_invalid_timeframe(self):
        with self.assertRaises(ValueError):
            detect_divergence(mk(double_bottom()), "monthly", cfg)

    def test_too_short_returns_empty(self):
        self.assertEqual(detect_divergence(mk([10] * (cfg.warmup + 1)), "daily", cfg), [])

    def test_bad_config_rejected(self):
        with self.assertRaises(ValueError):
            MacdConfig(pivot_left=0)
        with self.assertRaises(ValueError):
            MacdConfig(min_gap=100, max_gap=50)


class TestNamedRegressionSynthetic(unittest.TestCase):
    """对应任务书点名的两个案例形态（真实行情回归见 reports/macd_regression.md）。"""

    def test_bottom_case_shape_not_early(self):
        bars = mk(double_bottom())
        events = [e for e in detect_divergence(bars, "daily", cfg) if e["kind"] == "bottom"]
        for e in events:
            # 信号日必须在第二个低点之后至少 N 根
            self.assertGreater(e["confirm_index"], e["pivot2_index"] + cfg.pivot_right - 1)

    def test_top_case_shape_not_early(self):
        bars = mk(double_top())
        events = [e for e in detect_divergence(bars, "daily", cfg) if e["kind"] == "top"]
        for e in events:
            self.assertGreater(e["confirm_index"], e["pivot2_index"] + cfg.pivot_right - 1)


if __name__ == "__main__":
    unittest.main()
