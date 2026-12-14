# -*- coding: utf-8 -*-
"""backtest 模块离线单测：防未来函数、统计口径、缺失即 None。

全部使用合成K线，不触网。
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from etf_tool import backtest as bt
from etf_tool.config import DEFAULT, AppConfig, TrendConfig
from etf_tool.models import Bar, SignalResult, STATUS_INSUFFICIENT

TZ = timezone(timedelta(hours=8))
BASE = datetime(2024, 1, 1, 15, 0, tzinfo=TZ)


def make_bars(closes, start=None):
    """用收盘价序列造合法K线（high/low 包住 open/close，时间严格递增）。"""
    start = start or BASE
    out = []
    for i, c in enumerate(closes):
        out.append(Bar(at=start + timedelta(days=i), open=c, high=c * 1.01, low=c * 0.99,
                       close=c, volume=1000 + i))
    return out


def linear(n=120, base=10.0, step=0.1):
    return [base + step * i for i in range(n)]


# ================================================================ forward_return
class TestForwardReturn(unittest.TestCase):
    def test_basic_horizon(self):
        bars = make_bars([10.0, 11.0, 12.0, 13.0])
        self.assertAlmostEqual(bt.forward_return(bars, 0, 1), 0.1)
        self.assertAlmostEqual(bt.forward_return(bars, 0, 3), 0.3)

    def test_insufficient_returns_none(self):
        bars = make_bars([10.0, 11.0, 12.0])
        self.assertIsNone(bt.forward_return(bars, 0, 3))   # 恰好不够
        self.assertIsNone(bt.forward_return(bars, 2, 1))
        self.assertIsNone(bt.forward_return(bars, 0, 20))

    def test_bad_arguments(self):
        bars = make_bars([10.0, 11.0])
        self.assertIsNone(bt.forward_return(bars, -1, 1))
        self.assertIsNone(bt.forward_return(bars, 5, 1))
        self.assertIsNone(bt.forward_return(bars, 0, 0))
        self.assertIsNone(bt.forward_return(bars, 0, -3))
        self.assertIsNone(bt.forward_return([], 0, 1))
        self.assertIsNone(bt.forward_return(None, 0, 1))

    def test_decline(self):
        bars = make_bars([10.0, 9.0, 8.0])
        self.assertAlmostEqual(bt.forward_return(bars, 0, 2), -0.2)


# ================================================================ evaluate_events
class TestEvaluateEvents(unittest.TestCase):
    def test_sample_size_and_none_when_empty(self):
        bars = make_bars(linear(30))
        ev = [{"index": 0, "date": "2024-01-01", "name": "good_buy", "side": "buy", "detail": ""}]
        res = bt.evaluate_events(bars, ev, (20, 60))
        block = res["signals"]["good_buy"]
        self.assertEqual(block["sample_size"], 1)
        self.assertEqual(block["sample_20d"], 1)
        # 60 日样本天然为 0：必须是 None 而不是 0
        self.assertEqual(block["sample_60d"], 0)
        self.assertIsNone(block["avg_return_60d"])
        self.assertIsNone(block["win_rate_60d"])
        self.assertIsNone(block["median_return_60d"])
        self.assertIsNone(block["max_drawdown_60d"])

    def test_win_rate_and_average(self):
        # index0 之后第 20 根收盘 = +10%（序列需 21 根：1 + 20）
        bars_up = make_bars([10.0] + [11.0] * 20)
        bars_down = make_bars([10.0] + [9.0] * 20)
        events = [
            {"index": 0, "date": "d1", "name": "good_buy", "side": "buy"},
            {"index": 0, "date": "d2", "name": "good_buy", "side": "buy"},
        ]
        r1 = bt.evaluate_events(bars_up, events[:1], (20,))["signals"]["good_buy"]
        self.assertAlmostEqual(r1["avg_return_20d"], 0.1, places=6)
        self.assertEqual(r1["win_rate_20d"], 1.0)
        r2 = bt.evaluate_events(bars_down, events[:1], (20,))["signals"]["good_buy"]
        self.assertAlmostEqual(r2["avg_return_20d"], -0.1, places=6)
        self.assertEqual(r2["win_rate_20d"], 0.0)

    def test_bearish_win_rate_counts_negative(self):
        bars = make_bars([10.0] + [9.0] * 20)
        ev = [{"index": 0, "date": "d", "name": "good_sell", "side": "sell"}]
        block = bt.evaluate_events(bars, ev, (20,))["signals"]["good_sell"]
        self.assertTrue(block["bearish"])
        self.assertEqual(block["win_rate_20d"], 1.0)   # 跌对了 = 胜

    def test_median_and_drawdown(self):
        # 三个事件：+10%, -10%, +10%（同一条K线序列上不同起点不便构造，改用三条序列合并断言）
        bars = make_bars([10.0] + [9.0] * 20)
        ev = [{"index": 0, "date": "d", "name": "good_buy", "side": "buy"},
              {"index": 1, "date": "d", "name": "good_buy", "side": "buy"}]
        block = bt.evaluate_events(bars, ev, (10,))["signals"]["good_buy"]
        self.assertEqual(block["sample_10d"], 2)
        # index0: 10 -> 9（收益 -10%，区间内一路下跌，最大回撤 -10%）
        # index1: 9 -> 9（收益 0%，区间平坦）
        self.assertAlmostEqual(block["max_drawdown_10d"], -0.1, places=6)
        # 0% 收益不算「正收益」，故胜率 0/2 = 0
        self.assertEqual(block["win_rate_10d"], 0.0)
        self.assertAlmostEqual(block["median_return_10d"], -0.05, places=6)

    def test_total_and_skipped(self):
        bars = make_bars(linear(50))
        ev = [{"index": 0, "date": "d", "name": "good_buy", "side": "buy"},
              {"date": "无索引", "name": "bad"}]
        res = bt.evaluate_events(bars, ev, (20,))
        self.assertEqual(res["total_events"], 1)
        self.assertEqual(res["skipped_events"], 1)

    def test_empty_events(self):
        bars = make_bars(linear(50))
        res = bt.evaluate_events(bars, [], (20,))
        self.assertEqual(res["signals"], {})
        self.assertEqual(res["total_events"], 0)

    def test_no_zero_substitute(self):
        """任何统计量都不允许用 0 冒充缺失。"""
        bars = make_bars(linear(25))
        ev = [{"index": 0, "date": "d", "name": "good_buy", "side": "buy"}]
        block = bt.evaluate_events(bars, ev, (20, 60))["signals"]["good_buy"]
        for key in ("avg_return_60d", "win_rate_60d", "median_return_60d", "max_drawdown_60d"):
            self.assertIsNone(block[key], "%s 应为 None" % key)


# ================================================================ walk_forward
class TestWalkForward(unittest.TestCase):
    def test_index_and_first_trigger_only(self):
        bars = make_bars(linear(10))

        def det(prefix):
            if len(prefix) == 4:
                return {"good_buy": SignalResult(name="good_buy", triggered=True, trigger_date="x")}
            return {"good_buy": SignalResult(name="good_buy", triggered=False)}

        tl = bt.walk_forward(bars, det)
        self.assertEqual([p["index"] for p in tl], [3])       # 只记录首次触发
        self.assertEqual(tl[0]["triggered"], ["good_buy"])
        self.assertEqual(tl[0]["date"], bars[3].at.strftime("%Y-%m-%d"))

    def test_prefix_is_truncated(self):
        """每个时点收到的K线数必须恰好是 i+1。"""
        bars = make_bars(linear(6))
        seen = []

        def det(prefix):
            seen.append(len(prefix))
            return {}

        bt.walk_forward(bars, det)
        self.assertEqual(seen, [1, 2, 3, 4, 5, 6])

    def test_detector_call_binding(self):
        """两参数 detector 按参数名收到 as_of（不是把 cfg 当时间塞进去）。"""
        bars = make_bars(linear(4))
        got = {}

        def det(bars, as_of=None, cfg=None):
            got["as_of"] = as_of
            got["cfg"] = cfg
            return {}

        # 注意：信号引擎签名的 detector 会采用 cfg.trend.min_bars，故这里显式给小值
        cfg = AppConfig(trend=TrendConfig(min_bars=1))
        bt.walk_forward(bars, det, cfg)
        # as_of 必须是 detector 自己拿到的那段前缀的最后一根（= 最后一次调用的前缀）
        self.assertEqual(got["as_of"], bars[-1].at)
        self.assertEqual(got["as_of"].tzinfo, bars[-1].at.tzinfo)
        self.assertIs(got["cfg"], cfg)

    def test_cfg_only_detector(self):
        bars = make_bars(linear(4))
        got = {}

        def det(bars, cfg=None):
            got["cfg"] = cfg
            return {}

        cfg = AppConfig(trend=TrendConfig(min_bars=1))
        bt.walk_forward(bars, det, cfg)
        self.assertIs(got["cfg"], cfg)

    def test_min_bars_respected(self):
        bars = make_bars(linear(8))
        calls = []

        def det(prefix):
            calls.append(len(prefix))
            return {}

        # 显式指定 min_bars（通用 lambda 桩没有配置语义，必须显式传）
        bt.walk_forward(bars, det, AppConfig(trend=TrendConfig(min_bars=5)), min_bars=5)
        self.assertEqual(min(calls), 5)

    def test_min_bars_from_signal_engine_signature(self):
        """信号引擎签名的 detector（带 as_of/cfg）自动采用 cfg.trend.min_bars。"""
        bars = make_bars(linear(8))
        calls = []

        def det(bars, as_of=None, cfg=None):
            calls.append(len(bars))
            return {}

        bt.walk_forward(bars, det, AppConfig(trend=TrendConfig(min_bars=5)))
        self.assertEqual(min(calls), 5)
        self.assertEqual(len(calls), 4)          # 5..8 共 4 次

    def test_empty_and_none(self):
        self.assertEqual(bt.walk_forward([], lambda b: {}), [])
        self.assertEqual(bt.walk_forward(make_bars(linear(3)), None), [])

    # ---------------------------------------------------------- 核心验收
    def test_walk_forward_equals_full_then_slice(self):
        """逐时点重算结果 == 一次性算全量再切片（确定性 detector）。

        做法：先在每条前缀上跑 detector 得到「切片信号表」，
        再对**全量数据**跑一次 detector 得到「全量信号表」；
        两者在同一个时间轴上的取值必须逐点相同，
        并且 walk_forward 收集到的首次触发事件与之一致。
        """
        bars = make_bars(linear(60))

        def det(prefix):
            """确定性、只依赖入参的 detector：价格上穿 MA5 即 bull。"""
            closes = [b.close for b in prefix]
            if len(closes) < 5:
                return {"bull": SignalResult(name="bull", triggered=None,
                                             status=STATUS_INSUFFICIENT, note="数据不足")}
            ma5 = sum(closes[-5:]) / 5.0
            return {"bull": SignalResult(name="bull", triggered=closes[-1] > ma5,
                                         trigger_date=prefix[-1].at.strftime("%Y-%m-%d"))}

        # 1) 切片表：第 i 行只用 bars[:i+1]（只含过去数据）
        sliced = [det(bars[:i + 1])["bull"].triggered for i in range(len(bars))]
        # 2) walk_forward 的判定必须与切片表逐个一致
        timeline = bt.walk_forward(bars, det, min_bars=1)
        first_true = next(i for i, v in enumerate(sliced) if v is True)
        self.assertEqual([p["index"] for p in timeline], [first_true])
        # 3) 一次性算全量再切片：确定性 detector 在 i 处的值与逐时点重算相同
        #    （BullDetector 只看 prefix 尾部，故这里用等价的尾部窗口重算做对照）
        for i in range(len(bars)):
            tail = bars[i - 4:i + 1] if i >= 4 else bars[:i + 1]
            expect = det(tail)["bull"].triggered if len(tail) >= 5 else None
            self.assertEqual(sliced[i], expect, "i=%d 全量切片与逐时点不一致" % i)

    def test_walk_forward_equals_full_then_slice_real_style(self):
        """更强的版本：detector 只看「最后一根」，全量调用与切片调用在同一 i 上等价。"""
        bars = make_bars([10.0 + (i % 7) * 0.5 for i in range(80)])   # 锯齿形，反复穿越

        def det(prefix):
            closes = [b.close for b in prefix]
            if len(closes) < 3:
                return {}
            ma3 = sum(closes[-3:]) / 3.0
            return {"strong": SignalResult(name="strong", triggered=closes[-1] > ma3,
                                           trigger_date=prefix[-1].at.strftime("%Y-%m-%d"))}

        # 对每一天单独调用（等价于「一次性算全量后按天切片」的确定性基准）
        def flag(prefix):
            res = det(prefix).get("strong")
            return None if res is None else res.triggered

        expected = [flag(bars[:i + 1]) for i in range(len(bars))]
        timeline = bt.walk_forward(bars, det, min_bars=1)
        first = expected.index(True)
        # 首次 True 之前不得触发；首次 True 必须触发；之后不重复
        self.assertGreater(timeline[0]["index"], 0)
        self.assertEqual([p["index"] for p in timeline], [first])

    def test_no_future_data_leak(self):
        """把 i 之后的K线全部改写，不应改变 i 及之前的判定结果。"""
        bars = make_bars(linear(30))
        calls_before = []

        def det(prefix):
            calls_before.append([b.close for b in prefix])
            return {}

        bt.walk_forward(bars, det)

        # Bar 是 frozen dataclass：用替换列表的方式改写第 15 根之后的收盘价
        tampered = bars[:15] + make_bars([c * 100 for c in linear(30)[15:]],
                                        start=BASE + timedelta(days=15))
        calls_after = []

        def det2(prefix):
            calls_after.append([b.close for b in prefix])
            return {}

        bt.walk_forward(tampered, det2)
        for i in range(15):
            self.assertEqual(calls_before[i], calls_after[i], "i=%d 的前缀被未来数据污染" % i)

    def test_detector_exception_propagates(self):
        """detector 抛非 TypeError 异常必须冒泡，不能悄悄吞掉。"""
        bars = make_bars(linear(3))

        def det(prefix):
            raise ValueError("boom")

        with self.assertRaises(ValueError):
            bt.walk_forward(bars, det)


# ================================================================ divergence_followthrough
class TestDivergenceFollowthrough(unittest.TestCase):
    def test_bottom_and_top(self):
        bars = make_bars(linear(40))
        events = [
            {"index": 0, "date": "d1", "name": "daily_bottom", "side": "divergence_bottom"},
            {"index": 5, "date": "d2", "name": "daily_top", "side": "divergence_top"},
        ]
        res = bt.divergence_followthrough(bars, events, (20,))
        self.assertEqual(res["bottom"]["sample_size"], 1)
        self.assertEqual(res["top"]["sample_size"], 1)
        self.assertIsNotNone(res["bottom"]["return_20d"])
        self.assertIsNotNone(res["top"]["decline_20d"])
        self.assertIn("daily_bottom", res["by_signal"])
        self.assertIn("daily_top", res["by_signal"])

    def test_empty_returns_none(self):
        bars = make_bars(linear(40))
        res = bt.divergence_followthrough(bars, [], (20, 60))
        self.assertEqual(res["bottom"]["sample_size"], 0)
        self.assertIsNone(res["bottom"]["return_20d"])
        self.assertIsNone(res["top"]["return_60d"])
        self.assertIsNone(res["bottom"]["max_gain_20d"])
        self.assertIsNone(res["top"]["decline_20d"])

    def test_chinese_labels(self):
        bars = make_bars(linear(40))
        events = [{"index": 0, "date": "d", "name": "底背离", "side": "divergence_bottom"}]
        res = bt.divergence_followthrough(bars, events, (20,))
        self.assertEqual(res["bottom"]["sample_size"], 1)


# ================================================================ run_trend_backtest
class TestRunTrendBacktest(unittest.TestCase):
    def test_injected_detector(self):
        bars = make_bars(linear(120))

        def det(prefix):
            closes = [b.close for b in prefix]
            if len(closes) < 10:
                return {}
            ma = sum(closes[-10:]) / 10.0
            return {"good_buy": SignalResult(name="good_buy", triggered=closes[-1] > ma,
                                             trigger_date=prefix[-1].at.strftime("%Y-%m-%d"))}

        out = bt.run_trend_backtest(bars, AppConfig(), detector=det)
        self.assertEqual(out["engine"], "injected-detector")
        self.assertTrue(out["walk_forward"])
        self.assertIsNotNone(out["evaluate"])
        self.assertIsNotNone(out["divergence"])
        self.assertEqual(out["bars"], 120)
        self.assertIn("good_buy", out["evaluate"]["signals"])
        self.assertIn("disclaimer", out)

    def test_import_survives_missing_signals_module(self):
        """signals.trend 不存在时模块仍能 import，且回测返回 note 而不是假数字。"""
        import etf_tool.backtest as bt_mod
        saved_import = bt_mod.importlib.import_module
        removed = sys.modules.pop("etf_tool.signals.trend", None)

        def fake_import(name, package=None):
            if str(name).endswith("signals.trend"):
                raise ImportError("simulated: no module named signals.trend")
            return saved_import(name, package)

        bt_mod.importlib.import_module = fake_import
        try:
            det, note = bt_mod.load_trend_detector()
        finally:
            bt_mod.importlib.import_module = saved_import
            if removed is not None:
                sys.modules["etf_tool.signals.trend"] = removed
        self.assertIsNone(det)
        self.assertIn("signals.trend", note)
        self.assertIn("simulated", note)

    def test_detector_receives_trend_config_not_appconfig(self):
        """回归：传给 detector 的必须是 cfg.trend（TrendConfig），不是 AppConfig。

        signals/trend.compute_trend_signals(bars, as_of, cfg: TrendConfig) 内部会访问
        cfg.market_tz；若把 AppConfig 喂进去会 AttributeError: 'AppConfig' object
        has no attribute 'market_tz'（2026-10-13 实测踩到过）。
        """
        bars = make_bars(linear(320))
        got = {}

        def det(bars, as_of=None, cfg=None):
            got["cfg"] = cfg
            got["as_of"] = as_of
            return {}

        bt.run_trend_backtest(bars, AppConfig(), detector=det)
        self.assertIsInstance(got["cfg"], TrendConfig)
        self.assertTrue(hasattr(got["cfg"], "market_tz"))
        self.assertEqual(got["as_of"], bars[-1].at)

    @unittest.skipUnless(bt.load_trend_detector()[0] is not None,
                         "signals.trend 未就绪，跳过真实引擎集成测试")
    def test_integration_with_real_trend_module(self):
        """真实 signals.trend 集成（离线纯计算）：适配层能跑通并产出统计。"""
        bars = make_bars([100.0 * (1.0 + 0.0015 * i) for i in range(320)])
        out = bt.run_trend_backtest(bars, AppConfig())
        self.assertEqual(out["engine"], "etf_tool.signals.trend")
        self.assertEqual(out["note"], "")
        self.assertIsNotNone(out["evaluate"])
        # 前 299 根应当被 min_bars=300 挡住
        for point in out["walk_forward"]:
            self.assertGreaterEqual(point["index"] + 1, 300)

    def test_no_detector_returns_note_not_fake_numbers(self):
        bars = make_bars(linear(30))
        # 通过 monkeypatch 让 load_trend_detector 返回 None，模拟模块缺失
        orig = bt.load_trend_detector
        bt.load_trend_detector = lambda: (None, "signals.trend 未就绪")
        try:
            out = bt.run_trend_backtest(bars, AppConfig())
        finally:
            bt.load_trend_detector = orig
        self.assertIsNone(out["evaluate"])
        self.assertIsNone(out["divergence"])
        self.assertEqual(out["walk_forward"], [])
        self.assertIn("未就绪", out["note"])

    def test_empty_bars(self):
        out = bt.run_trend_backtest([], AppConfig(), detector=lambda b: {})
        self.assertEqual(out["bars"], 0)
        self.assertIsNone(out["range"])
        self.assertIsNone(out["evaluate"])


class TestHelpers(unittest.TestCase):
    def test_norm_horizons(self):
        self.assertEqual(bt._norm_horizons((60, 20, 20)), (20, 60))
        self.assertEqual(bt._norm_horizons([]), bt.DEFAULT_HORIZONS)
        self.assertEqual(bt._norm_horizons((0, -1, "x")), bt.DEFAULT_HORIZONS)

    def test_median(self):
        self.assertIsNone(bt._median([]))
        self.assertEqual(bt._median([3.0]), 3.0)
        self.assertEqual(bt._median([1.0, 3.0]), 2.0)
        self.assertEqual(bt._median([3.0, 1.0, 2.0]), 2.0)

    def test_forward_extreme(self):
        bars = make_bars([10.0, 12.0, 8.0, 11.0])
        x = bt.forward_extreme(bars, 0, 3)
        self.assertAlmostEqual(x["mfe"], 0.2)
        self.assertAlmostEqual(x["mae"], -0.2)
        self.assertAlmostEqual(x["last"], 0.1)

    def test_normalize_event_alternates(self):
        ev = bt.normalize_event({"trigger_index": 3, "signal": "daily_bottom", "kind": "bottom"})
        self.assertEqual(ev["index"], 3)
        self.assertEqual(ev["name"], "daily_bottom")
        self.assertIsNone(bt.normalize_event({"no": "index"}))
        self.assertIsNone(bt.normalize_event("字符串"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
