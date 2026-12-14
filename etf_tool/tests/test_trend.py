# -*- coding: utf-8 -*-
"""signals/trend.py 离线单测：六类信号语义、无未来函数、数据不足。"""
import unittest
from datetime import datetime, timedelta, timezone

from etf_tool.config import TrendConfig
from etf_tool.models import Bar, STATUS_INSUFFICIENT
from etf_tool.signals.trend import (compute_trend_series, compute_trend_signals,
                                    latest_state_text, latest_trade_text)

TZ = timezone(timedelta(hours=8))


def mk(prices, start="2020-01-01"):
    origin = datetime.fromisoformat(start + "T15:00:00+08:00")
    out = []
    for i, p in enumerate(prices):
        out.append(Bar(at=origin + timedelta(days=i), open=p, high=p * 1.01,
                       low=p * 0.99, close=p, volume=1000.0))
    return out


def up_trend(n=400, start=10.0, step=0.05):
    return [start + i * step for i in range(n)]


def down_trend(n=400, start=30.0, step=0.05):
    return [max(1.0, start - i * step) for i in range(n)]


class TestDataInsufficient(unittest.TestCase):
    def test_short_history_returns_insufficient(self):
        bars = mk(up_trend(100))
        sig = compute_trend_signals(bars, bars[-1].at)
        for name in ("bull", "bear", "strong", "weak", "good_buy", "good_sell"):
            self.assertIsNone(sig[name].triggered, name)
            self.assertEqual(sig[name].status, STATUS_INSUFFICIENT, name)

    def test_empty_bars(self):
        sig = compute_trend_signals([], None)
        self.assertIsNone(sig["bull"].triggered)


class TestBullBear(unittest.TestCase):
    def test_uptrend_is_bull_not_bear(self):
        bars = mk(up_trend())
        sig = compute_trend_signals(bars, bars[-1].at)
        self.assertTrue(sig["bull"].triggered)
        self.assertFalse(sig["bear"].triggered)
        self.assertNotEqual(sig["bull"].triggered, sig["bear"].triggered)

    def test_downtrend_is_bear(self):
        bars = mk(down_trend())
        sig = compute_trend_signals(bars, bars[-1].at)
        self.assertTrue(sig["bear"].triggered)
        self.assertFalse(sig["bull"].triggered)

    def test_flat_market_is_neither(self):
        bars = mk([10.0] * 400)
        sig = compute_trend_signals(bars, bars[-1].at)
        self.assertFalse(sig["bull"].triggered)
        self.assertFalse(sig["bear"].triggered)

    def test_bull_requires_ma250_slope_not_single_day(self):
        """年线必须“走平上翘”达到 20 日斜率阈值，单日抖动不算。"""
        # 长期下跌后突然一天暴涨：年线仍是下行 → 不能报牛市
        prices = down_trend(320, start=40.0, step=0.06)
        prices[-1] = prices[-2] * 1.5
        bars = mk(prices)
        sig = compute_trend_signals(bars, bars[-1].at)
        self.assertFalse(sig["bull"].triggered)
        self.assertFalse(sig["bull"].evidence["year_slope_ok"])


class TestStrongWeak(unittest.TestCase):
    def test_strong_in_healthy_uptrend(self):
        bars = mk(up_trend())
        sig = compute_trend_signals(bars, bars[-1].at)
        self.assertTrue(sig["strong"].triggered)
        self.assertFalse(sig["weak"].triggered)

    def test_weak_needs_confirmed_down_slope(self):
        """弱势要求 MA20 连续确认下行，不是单日。"""
        bars = mk(down_trend())
        sig = compute_trend_signals(bars, bars[-1].at)
        self.assertTrue(sig["weak"].triggered)
        self.assertGreaterEqual(sig["weak"].evidence["down_streak"], 2)


class TestBuySell(unittest.TestCase):
    def test_sell_fires_on_confirmed_turn_down(self):
        """MA20 由上行转为下行并连续确认后，卖点触发一次。"""
        cfg = TrendConfig()
        prices = up_trend(320, start=10.0, step=0.08) + [34.0 - i * 0.6 for i in range(1, 40)]
        bars = mk(prices)
        series = compute_trend_series(bars, cfg)
        fired = [r for r in series if r["signals"]["good_sell"]]
        self.assertTrue(fired, "应至少触发一次好的卖点")
        self.assertTrue(all(r["index"] >= 319 for r in fired))

    def test_no_buy_when_data_short(self):
        bars = mk(up_trend(200))
        sig = compute_trend_signals(bars, bars[-1].at)
        self.assertIsNone(sig["good_buy"].triggered)


class TestGoodBuyPaths(unittest.TestCase):
    """好的买点有两条路径，信号必须能区分（路径A / 路径B）。

    路径A：站上 MA20 后回踩，收盘贴线且 MA20 向上。
    路径B：一波优质连续上涨后，回调/盘整超过 45 个自然日，MA20 重新抬头，贴着均线买入。

    回归素材用**真实行情录制夹具**（etf_tool/fixtures/trend_path_b_510500.json，
    中证500ETF南方 sh510500，2026-08-19 实际触发路径B），比合成序列更可靠。
    """

    @staticmethod
    def _real_bars():
        import json
        from pathlib import Path
        from etf_tool.models import Bar
        path = Path(__file__).resolve().parents[1] / "fixtures" / "trend_path_b_510500.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        return [Bar.from_row(r) for r in payload["bars"]], payload

    def test_path_b_fires_on_real_etf_history(self):
        """真实行情回归：路径B 必须真的会触发（不是只存在于理论上）。"""
        bars, payload = self._real_bars()
        cfg = TrendConfig()
        series = compute_trend_series(bars, cfg)
        fired = [(r["index"], r["date"], r["evidence"]["buy_detail"])
                 for r in series if (r["evidence"].get("buy_detail") or {}).get("path_b")]
        self.assertTrue(fired, "真实行情上路径B 应至少触发一次")
        idx, date, detail = fired[-1]
        self.assertEqual(date, payload["trigger_date"])
        self.assertEqual(detail["path"], "B")
        pb = detail["path_b"]
        self.assertGreater(pb["calendar_days_since_peak"], cfg.adjustment_days)
        self.assertLessEqual(pb["close_distance"], cfg.near_tol)
        q = pb["rise_quality"]
        self.assertGreaterEqual(q["gain"], cfg.rise_return)
        self.assertGreaterEqual(q["up_fraction"], cfg.rise_up_fraction)
        self.assertLessEqual(q["max_drawdown"], cfg.rise_max_drawdown)

    def test_real_path_b_signal_text_and_panel(self):
        """真实行情下，信号文本与面板都必须标注「路径B」。"""
        from etf_tool.panel import InstrumentPanel
        bars, payload = self._real_bars()
        cfg = TrendConfig()
        idx = payload["trigger_index"]
        sig = compute_trend_signals(bars[:idx + 1], bars[idx].at, cfg)
        self.assertTrue(sig["good_buy"].triggered)
        self.assertEqual(sig["good_buy"].evidence.get("path"), "B")
        self.assertEqual(sig["good_buy"].evidence.get("path_label"), "路径B")
        self.assertIn("路径B", latest_trade_text(sig))
        panel = InstrumentPanel(code="510500", name="中证500ETF南方", group="broad")
        panel.trend = sig
        self.assertEqual(panel.good_buy_paths(), ["B"])
        self.assertEqual(panel.good_buy_text(), "好的买点（路径B）")
        self.assertIn("好的买点（路径B）", panel.active_trade_names())

    def test_real_path_b_no_lookahead(self):
        """路径B 触发日必须晚于候选峰，且不使用未来数据。"""
        bars, payload = self._real_bars()
        cfg = TrendConfig()
        idx = payload["trigger_index"]
        full = compute_trend_series(bars, cfg)
        detail = full[idx]["evidence"]["buy_detail"]["path_b"]
        self.assertGreater(idx, detail["peak_index"])
        self.assertTrue(full[idx]["signals"]["good_buy"])
        # 前缀一致性：截断到触发日，结果不变
        sub = compute_trend_series(bars[:idx + 1], cfg)
        self.assertTrue(sub[-1]["signals"]["good_buy"])
        self.assertEqual(sub[-1]["evidence"]["buy_detail"]["path_b"]["peak_date"],
                         detail["peak_date"])

    def test_path_b_requires_enough_adjustment(self):
        """把调整窗口调大后，同一段真实行情不应再触发路径B。"""
        from dataclasses import replace
        bars, _ = self._real_bars()
        strict = replace(TrendConfig(), adjustment_days=3650)
        series = compute_trend_series(bars, strict)
        fired = [r for r in series if (r["evidence"].get("buy_detail") or {}).get("path_b")]
        self.assertEqual(fired, [])

    def test_path_b_rejects_without_quality_rise(self):
        """没有"优质连续上涨"时不触发路径B（防止把普通震荡当成路径B）。"""
        cfg = TrendConfig()
        bars = mk([10.0 + (i % 5) * 0.01 for i in range(400)])
        series = compute_trend_series(bars, cfg)
        fired = [r for r in series if (r["evidence"].get("buy_detail") or {}).get("path_b")]
        self.assertEqual(fired, [])

class TestNoLookahead(unittest.TestCase):
    def test_prefix_consistency(self):
        """逐前缀重算必须与全量结果的前缀一致（无未来函数）。"""
        prices = up_trend(320, start=10.0, step=0.05) + [26.0, 25.0, 24.0, 25.5, 27.0,
                                                         28.0, 27.0, 29.0, 31.0, 30.0]
        bars = mk(prices)
        cfg = TrendConfig()
        full = compute_trend_series(bars, cfg)
        for k in (300, 310, 320, 325, len(bars)):
            sub = compute_trend_series(bars[:k], cfg)
            self.assertEqual([r["signals"] for r in sub], [r["signals"] for r in full[:k]],
                             "前缀 %d 与全量结果不一致" % k)

    def test_future_bars_do_not_change_past(self):
        """把未来K线改成完全不同的价格，过去信号不变。"""
        bars = mk(up_trend(330))
        cfg = TrendConfig()
        cut = 320
        future = bars[:cut] + [Bar(at=b.at, open=b.open * 3, high=b.high * 3,
                                   low=b.low * 3, close=b.close * 3, volume=b.volume)
                               for b in bars[cut:]]
        a = compute_trend_series(bars, cfg)[:cut]
        b2 = compute_trend_series(future, cfg)[:cut]
        self.assertEqual([r["signals"] for r in a], [r["signals"] for r in b2])

    def test_as_of_truncates(self):
        bars = mk(up_trend())
        sig = compute_trend_signals(bars, bars[-10].at)
        full = compute_trend_signals(bars, bars[-1].at)
        self.assertIsNotNone(sig["bull"].triggered)
        self.assertIsNotNone(full["bull"].triggered)

    def test_naive_as_of_rejected(self):
        bars = mk(up_trend())
        with self.assertRaises(ValueError):
            compute_trend_signals(bars, datetime(2025, 1, 1))


class TestTextHelpers(unittest.TestCase):
    def test_state_text(self):
        bars = mk(up_trend())
        sig = compute_trend_signals(bars, bars[-1].at)
        text = latest_state_text(sig)
        self.assertIn("牛市", text)

    def test_insufficient_text(self):
        bars = mk(up_trend(80))
        sig = compute_trend_signals(bars, bars[-1].at)
        self.assertEqual(latest_state_text(sig), "数据不足")
        self.assertEqual(latest_trade_text(sig), "数据不足")


if __name__ == "__main__":
    unittest.main()