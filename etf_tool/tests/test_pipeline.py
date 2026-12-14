# -*- coding: utf-8 -*-
"""Pipeline 集成测试（离线）：用假 DataSource 验证编排、分组、失败隔离、取消。"""
import unittest
from datetime import datetime, timedelta, timezone

from etf_tool.config import DEFAULT
from etf_tool.errors import AllProvidersFailedError, NetworkError, StaleDataError
from etf_tool.models import Bar, FundProfile, Instrument, Quote
from etf_tool.panel import PanelResult

TZ = timezone(timedelta(hours=8))
START = datetime(2020, 1, 1, 15, tzinfo=TZ)


def make_bars(n=400, start=10.0, step=0.05):
    return [Bar(at=START + timedelta(days=i), open=start + i * step,
                high=(start + i * step) * 1.01, low=(start + i * step) * 0.99,
                close=start + i * step, volume=1000.0, amount=100000.0)
            for i in range(n)]


class FakeDataSource:
    """可配置的假数据源：按 symbol 返回成功/各类失败。"""

    def __init__(self, fail_symbols=None, error=None):
        self.fail_symbols = set(fail_symbols or [])
        self.error = error or NetworkError("模拟网络故障", category="kline", provider="fake")
        self.calls = []

    def _maybe_fail(self, symbol):
        if symbol in self.fail_symbols:
            raise self.error

    def get_quote(self, symbol):
        self.calls.append(("quote", symbol))
        self._maybe_fail(symbol)
        bars = make_bars(5)
        return Quote(code=symbol, name="测试标的", price=bars[-1].close, prev_close=bars[-2].close,
                     change=bars[-1].close - bars[-2].close, change_pct=0.5,
                     open=bars[-1].open, high=bars[-1].high, low=bars[-1].low,
                     volume=1234.0, amount=5678.0, at=START + timedelta(days=399),
                     source="fake", market="SH")

    def get_daily_bars(self, symbol, bars=800, as_of=None, force=False):
        self.calls.append(("daily", symbol))
        self._maybe_fail(symbol)
        return make_bars(400)

    def get_weekly_bars(self, symbol, bars=400, as_of=None, force=False):
        self.calls.append(("weekly", symbol))
        self._maybe_fail(symbol)
        from etf_tool.indicators import resample_weekly
        return resample_weekly(make_bars(400))

    def get_fund_profile(self, code):
        self.calls.append(("profile", code))
        return FundProfile(code=code, name="测试标的", fund_type="指数型-海外股票",
                           tracking_index="法兰克福DAX指数", company="测试基金",
                           listing_date=None, listing_date_note="沪市上市日期无可靠免费源",
                           establish_date="2014-08-08", nav=1.7, nav_date="2026-10-12",
                           nav_source="fake")

    def get_nav(self, code):
        return 1.7, "2026-10-12", ""

    def get_macro(self):
        self.calls.append(("macro", ""))
        return {"fed_cycle": {"cycle": "hold", "change_bp": 0.0, "window": 60, "source": "fake",
                              "at": START.isoformat(), "note": ""},
                "nasdaq": {"price": 27000.0, "change_pct": 0.5, "source": "fake"}, "errors": []}

    def get_prediction(self):
        self.calls.append(("prediction", ""))
        return {"event_id": "1", "title": "Fed Decision in October?",
                "probabilities": {"no_change": 0.645, "hike_25": 0.325}, "normalized": {},
                "source": "fake", "screenshot": {"available": False, "note": "截图不可用：测试环境"}}

    def status_summary(self):
        return {"attempts": 3, "ok": 3, "failed": 0, "hits": 3}


def fake_instrument(code="513030", group="qdii", market="SH"):
    return Instrument(code=code, name="测试标的", group=group, market=market,
                      quote_symbol=(market.lower() + code),
                      listing_date=None, listing_date_note="沪市上市日期无可靠免费源")


class TestPipelineWithFakeDataSource(unittest.TestCase):
    def _pipeline(self, ds, instruments):
        from etf_tool.pipeline import Pipeline
        p = Pipeline(DEFAULT, datasource=ds)
        p._universe = {"generated_at": None, "degraded": False,
                       "instruments": [i.to_row() for i in instruments],
                       "groups": {}}
        return p

    def test_panel_populated_with_signals(self):
        inst = fake_instrument()
        p = self._pipeline(FakeDataSource(), [inst])
        panel = p.build_panel(inst)
        self.assertTrue(panel.ok, panel.errors)
        self.assertIsNotNone(panel.ma20)
        self.assertIsNotNone(panel.ma250)
        self.assertIsNotNone(panel.dif)
        self.assertIsNotNone(panel.dea)
        self.assertTrue(panel.trend)
        self.assertTrue(panel.trend["bull"].triggered)
        self.assertAlmostEqual(panel.avg_volume_60d, 1000.0)

    def test_failure_is_isolated(self):
        """单个标的失败不得中断整体，且必须记录原因。"""
        good, bad = fake_instrument("513030"), fake_instrument("513080")
        ds = FakeDataSource(fail_symbols={"sh513080"})
        p = self._pipeline(ds, [good, bad])
        result = p.run(include_index=False, include_macro=False, include_prediction=False)
        self.assertEqual(len(result.panels), 2)
        self.assertTrue(result.panels["513030"].ok)
        self.assertFalse(result.panels["513080"].ok)
        self.assertTrue(result.panels["513080"].errors)
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(result.failures[0]["code"], "513080")

    def test_all_providers_failed_error_is_recorded(self):
        inst = fake_instrument("513730")
        err = AllProvidersFailedError("全部数据源失败", category="kline",
                                      attempts=[{"provider": "tencent", "message": "timeout"}])
        ds = FakeDataSource(fail_symbols={"sh513730"}, error=err)
        p = self._pipeline(ds, [inst])
        panel = p.build_panel(inst)
        self.assertFalse(panel.ok)
        kinds = [e.get("kind") for e in panel.errors]
        self.assertIn("all_failed", kinds)

    def test_stale_error_kind_preserved(self):
        inst = fake_instrument("159509", market="SZ")
        ds = FakeDataSource(fail_symbols={"sz159509"},
                            error=StaleDataError("数据陈旧 5 个交易日", category="quote",
                                                 provider="tencent"))
        p = self._pipeline(ds, [inst])
        panel = p.build_panel(inst)
        self.assertIn("stale", [e.get("kind") for e in panel.errors])

    def test_cancel_stops_early(self):
        instruments = [fake_instrument("513%03d" % i) for i in range(10)]
        ds = FakeDataSource()
        p = self._pipeline(ds, instruments)
        state = {"n": 0}

        def cancel():
            state["n"] += 1
            return state["n"] > 3

        result = p.run(include_index=False, include_macro=False, include_prediction=False,
                       cancel=cancel)
        self.assertLess(len(result.panels), 10)
        self.assertTrue(any("取消" in w for w in result.warnings))

    def test_progress_callback_reports_stages(self):
        inst = fake_instrument()
        p = self._pipeline(FakeDataSource(), [inst])
        seen = []
        p.run(include_index=False, include_macro=False, include_prediction=False,
              progress=lambda d: seen.append(d.get("stage")))
        self.assertIn("panels", seen)
        self.assertIn("done", seen)

    def test_groups_recorded_in_order(self):
        a = fake_instrument("513030", group="qdii")
        b = fake_instrument("512890", group="dividend_low_vol")
        p = self._pipeline(FakeDataSource(), [a, b])
        result = p.run(include_index=False, include_macro=False, include_prediction=False)
        self.assertEqual(result.groups["qdii"], ["513030"])
        self.assertEqual(result.groups["dividend_low_vol"], ["512890"])

    def test_premium_blank_when_all_nav_sources_fail(self):
        """净值缺失时折溢价必须为空（不是 0），并带原因；主源失败会切备源。"""
        inst = fake_instrument()
        ds = FakeDataSource()
        ds.get_fund_profile = lambda code: FundProfile(code=code, nav=None, nav_date=None,
                                                       nav_note="净业主源失败")
        ds.get_nav = lambda code: (None, None, "场外净值不可用：主备源均无数据")
        p = self._pipeline(ds, [inst])
        panel = p.build_panel(inst)
        self.assertIsNone(panel.premium_rate, "净值缺失时折溢价必须留空，不能填 0")
        self.assertIn("场外净值", panel.premium_note)

    def test_premium_from_fallback_nav_source(self):
        """主源净值缺失时，用备源 get_nav 的净值计算折溢价。"""
        inst = fake_instrument()
        ds = FakeDataSource()
        ds.get_fund_profile = lambda code: FundProfile(code=code, nav=None, nav_date=None,
                                                       nav_note="净业主源失败")
        p = self._pipeline(ds, [inst])
        panel = p.build_panel(inst)
        self.assertIsNotNone(panel.nav)
        self.assertIsNotNone(panel.premium_rate)
        self.assertAlmostEqual(panel.premium_rate, panel.last_price / panel.nav - 1.0)

    def test_macro_and_prediction_failure_does_not_break_run(self):
        inst = fake_instrument()
        ds = FakeDataSource()

        def boom():
            raise NetworkError("宏观源全部失败", category="macro", provider="fred")

        ds.get_macro = boom
        p = self._pipeline(ds, [inst])
        result = p.run(include_index=False, include_macro=True, include_prediction=True)
        self.assertEqual(len(result.panels), 1)
        self.assertTrue(result.panels["513030"].ok)
        self.assertTrue(result.macro.get("errors"))
        self.assertTrue(any("宏观" in w for w in result.warnings))

    def test_degraded_universe_warning(self):
        from etf_tool.pipeline import Pipeline
        p = Pipeline(DEFAULT, datasource=FakeDataSource(),
                     universe_path=__import__("pathlib").Path("不存在的universe.json"))
        uni = p.load_universe()
        self.assertTrue(uni["degraded"])
        self.assertIn("universe.json", uni["degraded_reason"])


if __name__ == "__main__":
    unittest.main()
