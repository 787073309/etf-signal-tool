# -*- coding: utf-8 -*-
"""DataSource 故障注入与编排测试（**完全离线**：provider 全部用桩替换）。

覆盖验收项：
* 主源失败自动切备源（chain 顺序、只对缺失项补取）；
* set_unavailable() 注入故障时 chain 跳过该 provider；
* 全源失败抛 AllProvidersFailedError，且带类别 + 逐源 attempts（源名与原因）；
* 陈旧数据（超过 3 个交易日）抛 StaleDataError 并切备源；
* K线磁盘缓存（TTL 用 config.data.cache_ttl_minutes）与 force 刷新；
* 每次尝试都写 SourceStatus（类别/源/耗时/命中/失败原因/数据时间）。
"""
from __future__ import annotations

import json
import shutil
import sys
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from etf_tool import cache as cache_mod
from etf_tool.config import DEFAULT, FIXTURE_DIR
from etf_tool.datasource import SH_LISTING_NOTE_MISSING, DataSource
from etf_tool.errors import AllProvidersFailedError, ProviderError, StaleDataError
from etf_tool.models import Bar, Quote
from etf_tool.providers.base import ProviderRegistry

CN = ZoneInfo("Asia/Shanghai")
_PATCHER = None


def setUpModule():
    global _PATCHER

    def _forbidden(self, *args, **kwargs):
        raise AssertionError("离线用例不允许发起真实网络请求")

    _PATCHER = mock.patch.object(requests.Session, "request", _forbidden)
    _PATCHER.start()


def tearDownModule():
    if _PATCHER is not None:
        _PATCHER.stop()


# ---------------------------------------------------------------- 时间工具
def trading_days_ago(n: int, base: datetime | None = None) -> datetime:
    """从基准日往前数 n 个交易日（跳过周末），返回当天 15:00（沪市收盘）。"""
    d = (base or datetime.now(CN)).astimezone(CN).date()
    step = 0
    while step < n:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            step += 1
    return datetime(d.year, d.month, d.day, 15, 0, 0, tzinfo=CN)


def make_bars(end_at: datetime, count: int = 5, close: float = 1.7) -> list:
    out = []
    for i in range(count):
        at = end_at - timedelta(days=(count - 1 - i))
        while at.weekday() >= 5:
            at -= timedelta(days=1)
        price = close + i * 0.001
        out.append(Bar(at=at, open=price - 0.005, high=price + 0.01, low=price - 0.01,
                       close=price, volume=1000.0 + i, amount=None))
    out.sort(key=lambda b: b.at)
    return out


# ---------------------------------------------------------------- provider 桩
class StubProvider:
    """可注入失败/延迟的 provider 桩；记录每次调用。"""

    def __init__(self, name, bars=None, quotes=None, delay=0.0, fail_on=None,
                 fail_symbols=(), quote_symbols=None):
        self.name = name
        self.available = True
        self.disabled_reason = ""
        self.calls = []
        self.available_categories = ()
        self._bars = bars if bars is not None else {}
        self._quotes = quotes or {}
        self._delay = delay
        self._fail_on = set(fail_on or ())
        self._fail_symbols = set(fail_symbols)
        self._quote_symbols = set(quote_symbols) if quote_symbols is not None else None
        self.last_url = "stub://%s" % name

    # -- 故障注入接口（与 BaseProvider 一致）
    def set_unavailable(self, reason="injected failure"):
        self.available = False
        self.disabled_reason = reason

    def set_available(self):
        self.available = True
        self.disabled_reason = ""

    # -- 内部
    def _enter(self, method, symbol=""):
        self.calls.append((method, symbol))
        if not self.available:
            raise ProviderError("provider 已被故障注入禁用", provider=self.name)
        if self._delay:
            time.sleep(self._delay)
        if method in self._fail_on or (symbol and (symbol, method) in self._fail_symbols):
            raise ProviderError("桩注入的 %s 失败" % method, provider=self.name)

    def _bars_for(self, symbol, bars, period):
        data = self._bars.get(symbol)
        if data is None:
            raise ProviderError("桩没有 %s 的数据" % symbol, provider=self.name)
        return list(data)[-int(bars):] if bars else list(data)

    # -- 契约方法
    def get_daily_bars(self, symbol, bars=800):
        self._enter("get_daily_bars", symbol)
        return self._bars_for(symbol, bars, "daily")

    def get_weekly_bars(self, symbol, bars=400):
        self._enter("get_weekly_bars", symbol)
        return self._bars_for(symbol, bars, "weekly")

    def get_quotes(self, symbols):
        self._enter("get_quotes")
        out = {}
        for symbol in symbols:
            if self._quote_symbols is not None and symbol not in self._quote_symbols:
                continue
            quote = self._quotes.get(symbol)
            if quote is not None:
                out[symbol] = quote
        return out

    def get_quote(self, symbol):
        quotes = self.get_quotes([symbol])
        if symbol not in quotes:
            raise ProviderError("桩没有 %s 的行情" % symbol, provider=self.name)
        return quotes[symbol]


class StubRunChain(StubProvider):
    """给 get_macro / get_prediction 用的任意方法桩。"""

    def __init__(self, name, results=None, fail_on=()):
        super().__init__(name)
        self.results = results or {}
        self._fail_on = set(fail_on)

    def __getattr__(self, item):
        if item.startswith("get_") or item in ("get_chart", "get_effr", "get_brent_oil",
                                               "find_next_fomc_event", "get_event",
                                               "get_fund_profile", "get_fund_nav",
                                               "get_listing_dates"):
            def _call(*args, **kwargs):
                self._enter(item, args[0] if args else "")
                if item in self.results:
                    value = self.results[item]
                    return value(*args, **kwargs) if callable(value) else value
                raise ProviderError("桩未实现 %s" % item, provider=self.name)
            return _call
        raise AttributeError(item)


def quote_of(symbol, price=1.7, at=None, name="桩行情"):
    return Quote(code=symbol, name=name, price=price, prev_close=price - 0.01,
                 change=0.01, change_pct=0.58, open=price, high=price + 0.02,
                 low=price - 0.02, volume=1234.0, amount=2100.0,
                 at=at or datetime.now(CN), source="", market="SH")


def registry_with(**chains) -> ProviderRegistry:
    reg = ProviderRegistry()
    for category, providers in chains.items():
        for index, provider in enumerate(providers):
            reg.register(category.replace("__", ":"), provider, primary=(index == 0))
    return reg


class DataSourceTestCase(unittest.TestCase):
    """缓存目录放在工作区内：本机沙箱禁止在系统临时目录创建子目录（WinError 5）。"""

    def setUp(self):
        # 注意：不能用 tempfile.mkdtemp —— 它以 0o700 建目录，在本机沙箱下会得到一个
        # 无法再写入子目录的 ACL（WinError 5）。改用普通 mkdir，并按用例名复用同一个目录
        # （目录本身删不掉，只清掉里面的缓存文件，避免每次运行都堆积新目录）。
        root = ROOT / "data" / "_test_cache"
        self.tmp_path = root / self.id().split(".")[-1]
        self.tmp_path.mkdir(parents=True, exist_ok=True)
        for stale in self.tmp_path.rglob("*.json"):
            try:
                stale.unlink()
            except OSError:
                pass
        self._cache_patch = mock.patch.object(cache_mod, "CACHE_DIR", self.tmp_path)
        self._cache_patch.start()

    def tearDown(self):
        self._cache_patch.stop()
        shutil.rmtree(self.tmp_path, ignore_errors=True)

    def make_ds(self, reg):
        return DataSource(DEFAULT, registry=reg)


# ================================================================ K线故障切换
class KlineFailoverTests(DataSourceTestCase):
    def test_failover_from_primary_to_backup(self):
        today = datetime.now(CN)
        tencent = StubProvider("tencent", bars={"sh513030": make_bars(today, 6)},
                               fail_on={"get_daily_bars"})
        sina = StubProvider("sina", bars={"sh513030": make_bars(today, 6)})
        eastmoney = StubProvider("eastmoney", bars={"sh513030": make_bars(today, 6)})
        ds = self.make_ds(registry_with(kline_daily=[tencent, sina, eastmoney]))

        bars = ds.get_daily_bars("sh513030", 5)
        self.assertEqual(len(bars), 5)
        self.assertEqual(tencent.calls, [("get_daily_bars", "sh513030")])
        self.assertEqual(sina.calls, [("get_daily_bars", "sh513030")])
        self.assertEqual(eastmoney.calls, [])            # 主源失败后由备源命中，不再继续
        rows = ds.status.rows
        self.assertEqual([r.provider for r in rows], ["tencent", "sina"])
        self.assertFalse(rows[0].ok)
        self.assertFalse(rows[0].hit)
        self.assertIn("kline_daily", rows[0].category)
        self.assertTrue(rows[1].ok and rows[1].hit)
        self.assertIn("2026", rows[1].data_time)         # 数据时间必须写进状态
        self.assertEqual(rows[1].url, "stub://sina")
        self.assertGreaterEqual(rows[1].elapsed_ms, 0.0)

    def test_unavailable_provider_is_skipped_in_chain(self):
        today = datetime.now(CN)
        tencent = StubProvider("tencent", bars={"sh513030": make_bars(today, 6)})
        sina = StubProvider("sina", bars={"sh513030": make_bars(today, 6)})
        # 故障注入：主源不可用（不抛错，而是被 chain 跳过）
        tencent.set_unavailable("模拟主源故障")
        ds = self.make_ds(registry_with(kline_daily=[tencent, sina]))

        bars = ds.get_daily_bars("sh513030", 5)
        self.assertEqual(len(bars), 5)
        self.assertEqual(tencent.calls, [])              # 根本没被调用
        self.assertEqual(sina.calls, [("get_daily_bars", "sh513030")])
        rows = ds.status.rows
        self.assertEqual(rows[0].provider, "tencent")
        self.assertFalse(rows[0].ok)
        self.assertIn("跳过", rows[0].note)
        self.assertIn("模拟主源故障", rows[0].error_message)
        self.assertTrue(rows[1].hit)

    def test_second_missing_is_covered_by_next_provider(self):
        today = datetime.now(CN)
        tencent = StubProvider("tencent", bars={"sh513030": make_bars(today, 6)},
                               fail_symbols=[("sz159307", "get_daily_bars")])
        sina = StubProvider("sina", bars={"sz159307": make_bars(today, 6)})
        ds = self.make_ds(registry_with(kline_daily=[tencent, sina]))
        self.assertEqual(len(ds.get_daily_bars("sh513030", 3)), 3)
        self.assertEqual(len(ds.get_daily_bars("sz159307", 3)), 3)
        providers = [r.provider for r in ds.status.rows]
        self.assertEqual(providers, ["tencent", "tencent", "sina"])

    def test_all_providers_failed_carries_category_and_attempts(self):
        today = datetime.now(CN)
        tencent = StubProvider("tencent", bars={"sh513030": make_bars(today, 6)},
                               fail_on={"get_daily_bars"})
        sina = StubProvider("sina", bars={"sh513030": make_bars(today, 6)},
                            fail_on={"get_daily_bars"})
        eastmoney = StubProvider("eastmoney", bars={"sh513030": make_bars(today, 6)},
                                 fail_on={"get_daily_bars"})
        ds = self.make_ds(registry_with(kline_daily=[tencent, sina, eastmoney]))
        with self.assertRaises(AllProvidersFailedError) as ctx:
            ds.get_daily_bars("sh513030", 5)
        exc = ctx.exception
        self.assertEqual(exc.category, "kline_daily")
        self.assertEqual([a.provider for a in exc.attempts], ["tencent", "sina", "eastmoney"])
        self.assertTrue(all(a.error_message for a in exc.attempts))
        self.assertIn("kline_daily", str(exc))
        for name in ("tencent", "sina", "eastmoney"):
            self.assertIn(name, str(exc))
        payload = exc.to_dict()
        self.assertEqual(payload["kind"], "all_failed")
        self.assertEqual(len(payload["attempts"]), 3)

    def test_all_providers_unavailable_raises_with_reasons(self):
        today = datetime.now(CN)
        a = StubProvider("tencent", bars={"sh513030": make_bars(today, 6)})
        b = StubProvider("sina", bars={"sh513030": make_bars(today, 6)})
        a.set_unavailable("A 挂了")
        b.set_unavailable("B 也挂了")
        ds = self.make_ds(registry_with(kline_weekly=[a, b]))
        with self.assertRaises(AllProvidersFailedError) as ctx:
            ds.get_weekly_bars("sh513030", 5)
        exc = ctx.exception
        self.assertEqual(exc.category, "kline_weekly")
        self.assertEqual([x.provider for x in exc.attempts], ["tencent", "sina"])
        self.assertIn("A 挂了", exc.attempts[0].error_message)
        self.assertIn("B 也挂了", exc.attempts[1].error_message)

    def test_empty_bars_treated_as_failure_and_failover(self):
        today = datetime.now(CN)
        empty = StubProvider("tencent", bars={"sh513030": []})
        good = StubProvider("sina", bars={"sh513030": make_bars(today, 6)})
        ds = self.make_ds(registry_with(kline_daily=[empty, good]))
        self.assertEqual(len(ds.get_daily_bars("sh513030", 5)), 5)
        self.assertEqual(ds.status.rows[0].error_kind, "insufficient")

    def test_no_provider_registered(self):
        ds = self.make_ds(ProviderRegistry())
        with self.assertRaises(AllProvidersFailedError) as ctx:
            ds.get_daily_bars("sh513030", 5)
        self.assertEqual(ctx.exception.category, "kline_daily")
        self.assertEqual(ctx.exception.attempts, [])


# ================================================================ 陈旧检测
class StaleDetectionTests(DataSourceTestCase):
    def test_stale_primary_triggers_backup_and_stale_error_kind(self):
        fresh = datetime.now(CN)
        stale_end = trading_days_ago(10)
        stale = StubProvider("tencent", bars={"sh513030": make_bars(stale_end, 6)})
        good = StubProvider("sina", bars={"sh513030": make_bars(fresh, 6)})
        ds = self.make_ds(registry_with(kline_daily=[stale, good]))
        bars = ds.get_daily_bars("sh513030", 5)
        self.assertEqual(bars[-1].at.date(), good._bars["sh513030"][-1].at.date())
        rows = ds.status.rows
        self.assertEqual(rows[0].provider, "tencent")
        self.assertEqual(rows[0].error_kind, "stale")
        self.assertIn("交易日", rows[0].error_message)
        self.assertTrue(rows[1].hit)

    def test_stale_limit_is_three_trading_days(self):
        # 3 个交易日内不算陈旧（边界内直接命中主源）
        ok_provider = StubProvider("tencent", bars={"sh513030": make_bars(trading_days_ago(3), 6)})
        backup = StubProvider("sina", bars={"sh513030": make_bars(datetime.now(CN), 6)})
        ds = self.make_ds(registry_with(kline_daily=[ok_provider, backup]))
        ds.get_daily_bars("sh513030", 5)
        self.assertEqual(backup.calls, [])
        self.assertTrue(ds.status.rows[0].hit)
        # 第 4 个交易日即为陈旧
        self.assertEqual(ds.trading_days_late(trading_days_ago(4), datetime.now(CN), CN), 4)

    def test_stale_all_sources_raises_all_failed(self):
        stale = StubProvider("tencent", bars={"sh513030": make_bars(trading_days_ago(20), 6)})
        stale2 = StubProvider("sina", bars={"sh513030": make_bars(trading_days_ago(20), 6)})
        ds = self.make_ds(registry_with(kline_daily=[stale, stale2]))
        with self.assertRaises(AllProvidersFailedError) as ctx:
            ds.get_daily_bars("sh513030", 5)
        self.assertEqual([a.error_kind for a in ctx.exception.attempts], ["stale", "stale"])

    def test_historical_as_of_is_not_stale(self):
        as_of = datetime(2026, 1, 5, 16, 0, tzinfo=CN)
        end = datetime(2026, 1, 5, 15, 0, tzinfo=CN)
        provider = StubProvider("tencent", bars={"sh513030": make_bars(end, 4)})
        ds = self.make_ds(registry_with(kline_daily=[provider]))
        bars = ds.get_daily_bars("sh513030", 4, as_of=as_of)
        self.assertEqual(len(bars), 4)

    def test_missing_timestamp_is_stale(self):
        bars = [Bar(at=datetime(2026, 1, 5, 15, 0, tzinfo=CN), open=1.0, high=1.1, low=0.9, close=1.0)]
        with self.assertRaises(StaleDataError):
            DataSource(DEFAULT, registry=ProviderRegistry())._assert_fresh(
                None, "quote", "stub", as_of=datetime(2026, 1, 6, tzinfo=CN))

    def test_trading_days_late_skips_weekends(self):
        friday = datetime(2026, 1, 9, 15, 0, tzinfo=CN)
        monday = datetime(2026, 1, 12, 10, 0, tzinfo=CN)
        self.assertEqual(DataSource.trading_days_late(friday, monday, CN), 1)
        self.assertEqual(DataSource.trading_days_late(monday, friday, CN), 0)   # 未来数据不算陈旧


# ================================================================ 缓存
class KlineCacheTests(DataSourceTestCase):
    def test_cache_hit_and_force(self):
        today = datetime.now(CN)
        provider = StubProvider("tencent", bars={"sh513030": make_bars(today, 8)})
        ds = self.make_ds(registry_with(kline_daily=[provider]))
        first = ds.get_daily_bars("sh513030", 5)
        self.assertEqual(len(provider.calls), 1)
        second = ds.get_daily_bars("sh513030", 5)
        self.assertEqual(len(provider.calls), 1)                 # 命中缓存，未再取数
        self.assertEqual([b.at for b in second], [b.at for b in first])
        cache_rows = [r for r in ds.status.rows if r.provider == "cache"]
        self.assertEqual(len(cache_rows), 1)
        self.assertTrue(cache_rows[0].hit)
        self.assertEqual(cache_rows[0].category, "kline_daily")
        self.assertIn("缓存命中", cache_rows[0].note)
        forced = ds.get_daily_bars("sh513030", 5, force=True)
        self.assertEqual(len(provider.calls), 2)                 # force 必须重新抓取
        self.assertEqual(len(forced), 5)

    def _cache_keys(self):
        return [json.loads(p.read_text(encoding="utf-8"))["key"]
                for p in self.tmp_path.rglob("*.json")]

    def test_cache_key_uses_symbol_period_adjust_and_last_date(self):
        today = datetime.now(CN)
        old_end = trading_days_ago(2)          # 仍在 3 个交易日的新鲜度内
        provider = StubProvider("tencent", bars={"sh513030": make_bars(old_end, 8)})
        ds = self.make_ds(registry_with(kline_daily=[provider]))
        ds.get_daily_bars("sh513030", 5)
        keys = self._cache_keys()
        for key in keys:
            self.assertEqual(key["symbol"], "sh513030")
            self.assertEqual(key["period"], "day")
            self.assertEqual(key["adjust"], "qfq")
            self.assertTrue(key["last_date"])
        # 两个键：请求日 + 实际最后交易日（供 build_universe 之类按真实最后日期取用）
        self.assertEqual({k["last_date"] for k in keys},
                         {DataSource(DEFAULT, registry=ProviderRegistry())._cache_day("sh513030", None),
                          old_end.date().isoformat()})

    def test_cache_key_single_when_last_bar_is_today(self):
        today = datetime.now(CN)
        provider = StubProvider("tencent", bars={"sh513030": make_bars(today, 8)})
        ds = self.make_ds(registry_with(kline_daily=[provider]))
        ds.get_daily_bars("sh513030", 5)
        keys = self._cache_keys()
        self.assertEqual(len(keys), 1)          # 请求日 == 最后一根K线日 -> 同一个键

    def test_cache_ttl_respects_config(self):
        today = datetime.now(CN)
        provider = StubProvider("tencent", bars={"sh513030": make_bars(today, 8)})
        ds = self.make_ds(registry_with(kline_daily=[provider]))
        ds.get_daily_bars("sh513030", 5)
        self.assertEqual(len(provider.calls), 1)
        # 手工把缓存时间改成 2 小时前（TTL 默认 30 分钟）-> 必须重新抓取
        for path in self.tmp_path.rglob("*.json"):
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw["saved_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
            path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        ds.get_daily_bars("sh513030", 5)
        self.assertEqual(len(provider.calls), 2)

    def test_cache_miss_when_cached_count_is_insufficient(self):
        today = datetime.now(CN)
        small = StubProvider("tencent", bars={"sh513030": make_bars(today, 3)})
        ds = self.make_ds(registry_with(kline_daily=[small]))
        ds.get_daily_bars("sh513030", 3)
        ds.get_daily_bars("sh513030", 6)          # 缓存只有 3 根，需要重新抓
        self.assertEqual(len(small.calls), 2)


# ================================================================ 实时行情
class QuoteFailoverTests(DataSourceTestCase):
    def test_partial_failure_keeps_successes_and_fills_from_backup(self):
        now = datetime.now(CN)
        primary = StubProvider("tencent", quotes={"sh513030": quote_of("sh513030", 1.7, now)},
                               quote_symbols={"sh513030"})
        backup = StubProvider("sina", quotes={"sh000001": quote_of("sh000001", 3800.0, now),
                                              "sh513030": quote_of("sh513030", 1.7, now)})
        ds = self.make_ds(registry_with(quote=[primary, backup]))
        quotes = ds.get_quotes(["sh513030", "sh000001"])
        self.assertEqual(set(quotes), {"sh513030", "sh000001"})
        self.assertEqual(quotes["sh513030"].source, "tencent")
        self.assertEqual(quotes["sh000001"].source, "sina")
        self.assertEqual(primary.calls, [("get_quotes", "")])
        self.assertEqual(backup.calls, [("get_quotes", "")])      # 只对缺失项补取
        rows = ds.status.rows
        hit_rows = [r for r in rows if r.hit]
        self.assertEqual({r.provider for r in hit_rows}, {"tencent", "sina"})
        self.assertTrue(all(r.data_time for r in hit_rows))
        self.assertEqual(len(rows), 2)

    def test_stale_quote_from_primary_falls_back_to_backup(self):
        fresh = datetime.now(CN)
        old = quote_of("sh513030", 1.7, trading_days_ago(8))
        primary = StubProvider("tencent", quotes={"sh513030": old})
        backup = StubProvider("sina", quotes={"sh513030": quote_of("sh513030", 1.71, fresh)})
        ds = self.make_ds(registry_with(quote=[primary, backup]))
        quote = ds.get_quote("sh513030")
        self.assertEqual(quote.source, "sina")
        self.assertAlmostEqual(quote.price, 1.71)
        stale_rows = [r for r in ds.status.rows if r.error_kind == "stale"]
        self.assertEqual(len(stale_rows), 1)
        self.assertEqual(stale_rows[0].provider, "tencent")
        self.assertIn("陈旧", stale_rows[0].note)

    def test_all_sources_missing_symbol_raises_all_failed(self):
        primary = StubProvider("tencent", quotes={})
        backup = StubProvider("sina", quotes={})
        ds = self.make_ds(registry_with(quote=[primary, backup]))
        self.assertEqual(ds.get_quotes(["sh513030"]), {})          # 批接口允许部分失败
        partial = [r for r in ds.status.rows if r.provider == "chain"]
        self.assertEqual(len(partial), 1)
        self.assertIn("sh513030", partial[0].error_message)
        with self.assertRaises(AllProvidersFailedError) as ctx:
            ds.get_quote("sh513030")
        self.assertEqual(ctx.exception.category, "quote")

    def test_unsupported_symbol_leaves_others_intact(self):
        now = datetime.now(CN)
        primary = StubProvider("tencent", quotes={"sh513030": quote_of("sh513030", 1.7, now)})
        ds = self.make_ds(registry_with(quote=[primary]))
        quotes = ds.get_quotes(["sh513030", "sz999999"])
        self.assertEqual(set(quotes), {"sh513030"})


# ================================================================ 档案 / 净值 / 上市日期
class ProfileAndListingTests(DataSourceTestCase):
    def test_shanghai_listing_date_uses_verified_eastmoney_f26(self):
        """沪市口径（2026-10-13 实测修订）：使用东财 f26，并标注来源与交叉验证状态。

        证据：510050→2005-02-23、510300→2012-05-28、518880→2013-07-29、
              513030→2014-09-05、512890→2019-01-18 与公开公认上市日完全一致。
        """
        em = StubProvider("eastmoney")
        em.get_etf_universe = lambda: [{"code": "513030", "listing_date": "2014-09-05"}]
        ds = self.make_ds(registry_with(listing_date=[StubProvider("szse"), em]))
        value, note = ds.get_listing_date("513030")
        self.assertEqual(value, "2014-09-05")
        self.assertIn("交叉验证", note)
        self.assertIn("f26", note)

    def test_shanghai_listing_date_missing_returns_none_with_reason(self):
        """两源都无该沪市代码时，必须 None + 原因，禁止用发行日/成立日冒充。"""
        szse = StubProvider("szse")
        szse.get_listing_dates = lambda: {}
        em = StubProvider("eastmoney")
        em.get_etf_universe = lambda: [{"code": "513030", "listing_date": None}]
        ds = self.make_ds(registry_with(listing_date=[szse, em]))
        value, note = ds.get_listing_date("513030")
        self.assertIsNone(value)
        self.assertIn("沪市", note)
        self.assertIn("不用发行日/成立日冒充", note)

    def test_shenzhen_listing_date_from_szse_then_fallback(self):
        szse = StubProvider("szse")
        szse.get_listing_dates = lambda: {"159307": "2024-04-25"}
        em = StubProvider("eastmoney")
        # 东财没有独立上市日期接口：datasource 用 clist 的 f26（已交叉验证）
        em.get_etf_universe = lambda: [{"code": "159999", "listing_date": "2020-01-01"}]
        ds = self.make_ds(registry_with(listing_date=[szse, em]))
        value, note = ds.get_listing_date("159307")
        self.assertEqual(value, "2024-04-25")
        self.assertIn("ssrq", note)          # 深市标注来源
        value2, note2 = ds.get_listing_date("159999")
        self.assertEqual(value2, "2020-01-01")
        self.assertIn("f26", note2)          # 备源也要标注口径
        value3, note3 = ds.get_listing_date("159888")
        self.assertIsNone(value3)
        self.assertIn("均未给出", note3)

    def test_szse_unavailable_falls_back_to_eastmoney_clist(self):
        szse = StubProvider("szse")
        szse.set_unavailable("深交所接口挂了")
        em = StubProvider("eastmoney")
        em.get_etf_universe = lambda: [{"code": "159307", "listing_date": "2024-04-25"},
                                       {"code": "159308", "listing_date": None}]
        ds = self.make_ds(registry_with(listing_date=[szse, em]))
        value, note = ds.get_listing_date("159307")
        self.assertEqual(value, "2024-04-25")
        self.assertIn("f26", note)
        rows = [r for r in ds.status.rows if r.category == "listing_date"]
        self.assertEqual([r.provider for r in rows], ["szse", "eastmoney"])
        self.assertFalse(rows[0].ok)
        self.assertIn("跳过", rows[0].note)
        self.assertTrue(rows[1].hit)

    def test_register_listing_date_override(self):
        ds = self.make_ds(registry_with(listing_date=[StubProvider("szse")]))
        ds.register_listing_date("159307", "2024-04-25", "szse", "已用深交所交叉验证")
        self.assertEqual(ds.get_listing_date("159307"), ("2024-04-25", "已用深交所交叉验证"))
        # 未登记时仍走 chain（沪市无值时 -> None + note）
        ds.register_listing_date("513030", None, "n/a", SH_LISTING_NOTE_MISSING)
        self.assertEqual(ds.get_listing_date("513030"), (None, SH_LISTING_NOTE_MISSING))

    def test_get_nav_missing_returns_none_with_note(self):
        em = StubProvider("eastmoney")
        em.get_fund_nav = lambda code: (_ for _ in ()).throw(ProviderError("接口挂了"))
        ds = self.make_ds(registry_with(nav=[em]))
        nav, date, note = ds.get_nav("513030")
        self.assertIsNone(nav)
        self.assertIsNone(date)
        self.assertTrue(note)
        all_failed = [r for r in ds.status.rows if r.category == "nav"]
        self.assertFalse(all_failed[0].ok)

    def test_get_nav_success(self):
        em = StubProvider("eastmoney")
        em.get_fund_nav = lambda code: {"nav": 1.7344, "nav_date": "2026-10-06",
                                        "source": "eastmoney", "note": ""}
        ds = self.make_ds(registry_with(nav=[em]))
        self.assertEqual(ds.get_nav("513030"), (1.7344, "2026-10-06", ""))

    def test_get_fund_profile_composes_listing_date(self):
        em = StubProvider("eastmoney")
        em.get_fund_profile = lambda code: {"name": "德国ETF华安", "fund_type": "指数型-海外股票",
                                            "tracking_index": "法兰克福DAX指数", "company": "华安基金",
                                            "establish_date": "2014-08-08", "inception_scale": 3.378,
                                            "source": "eastmoney"}
        ds = self.make_ds(registry_with(profile=[em]))
        profile = ds.get_fund_profile("513030")
        self.assertEqual(profile.code, "513030")
        self.assertEqual(profile.establish_date, "2014-08-08")
        # 该 stub 未提供 clist 上市日期 -> 沪市取不到值时必须是 None + 原因（不冒充）
        self.assertIsNone(profile.listing_date)
        self.assertIn("沪市", profile.listing_date_note)
        self.assertIn("get_nav", profile.nav_note)

    def test_get_fund_profile_uses_fund_type_map_when_missing(self):
        em = StubProvider("eastmoney")
        em.get_fund_profile = lambda code: {"name": "X", "fund_type": "", "source": "eastmoney"}
        em.get_fund_type_map = lambda: {"513030": "指数型-海外股票"}
        ds = self.make_ds(registry_with(profile=[em], fund_type=[em]))
        self.assertEqual(ds.get_fund_profile("513030").fund_type, "指数型-海外股票")


# ================================================================ 宏观 / 预测
def _fixture(name):
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def effr_rates() -> list:
    """把 nyfed 夹具转成 NyfedProvider.get_effr 的归一输出（date/rate/...）。"""
    rows = _fixture("nyfed_effr_last60.json")["refRates"]
    return sorted(({"date": r["effectiveDate"], "rate": r["percentRate"],
                    "target_from": r.get("targetRateFrom"), "target_to": r.get("targetRateTo"),
                    "percentile_25": r.get("percentPercentile25"),
                    "percentile_75": r.get("percentPercentile75"),
                    "volume_billions": r.get("volumeInBillions")} for r in rows),
                  key=lambda r: r["date"])


class MacroAndPredictionTests(DataSourceTestCase):
    def _macro_ds(self, fail_chart=()):
        now = datetime.now(CN)
        quotes = StubProvider("tencent", quotes={
            "usIXIC": quote_of("usIXIC", 27227.77, now, "纳斯达克"),
            "usINX": quote_of("usINX", 7804.06, now, "标普500"),
            "usDJI": quote_of("usDJI", 51847.31, now, "道琼斯")})
        brent = StubRunChain("sina", {"get_brent_oil": {
            "price": 105.87, "prev_close": 106.08, "at": now, "name": "布伦特原油",
            "source": "sina", "note": ""}})
        effr = StubRunChain("nyfed", {"get_effr": effr_rates()})
        charts = {symbol: _fixture(name) for symbol, name in
                  (("^VIX", "yahoo_vix_1mo.json"), ("2YY=F", "yahoo_2yy_1mo.json"),
                   ("^FVX", "yahoo_fvx_1mo.json"), ("^TNX", "yahoo_tnx_1mo.json"),
                   ("^IRX", "yahoo_irx_1mo.json"), ("^TYX", "yahoo_tyx_1mo.json"))}

        def chart(symbol, range_="1mo", interval="1d"):
            if symbol in fail_chart:
                raise ProviderError("桩注入的 chart 失败", provider="yahoo")
            from etf_tool.providers.yahoo import parse_chart
            parsed = parse_chart(charts[symbol], symbol)
            parsed["at"] = now
            return parsed

        yahoo = StubRunChain("yahoo", {"get_chart": chart})
        reg = registry_with(quote=[quotes], brent=[brent], effr=[effr])
        for symbol in charts:
            reg.register("macro_chart:" + symbol, yahoo)
        return self.make_ds(reg)

    def test_macro_structure(self):
        ds = self._macro_ds()
        macro = ds.get_macro()
        self.assertEqual(set(macro), {"fed_cycle", "nasdaq", "sp500", "dow", "brent", "vix",
                                      "ust2y", "ust5y", "ust10y", "ust30y", "errors",
                                      "generated_at"})
        for key in ("nasdaq", "sp500", "dow", "vix", "ust2y", "ust5y", "ust10y", "ust30y"):
            self.assertEqual(set(macro[key]), {"price", "change_pct", "at", "source", "name", "note"})
            self.assertIsNotNone(macro[key]["price"], key)
        self.assertEqual(macro["brent"], {"price": 105.87, "prev_close": 106.08,
                                          "at": macro["brent"]["at"], "source": "sina", "note": ""})
        self.assertEqual(macro["fed_cycle"]["cycle"], "加息")
        self.assertAlmostEqual(macro["fed_cycle"]["change_bp"], 25.0)
        self.assertEqual(macro["fed_cycle"]["window"], 60)
        self.assertEqual(macro["fed_cycle"]["source"], "nyfed")
        self.assertIn("2年期美债期货收益率，非现券", macro["ust2y"]["note"])
        # 30 年期：主源 ^TYX，且必须标注期限口径
        self.assertEqual(macro["ust30y"]["source"], "yahoo:^TYX")
        self.assertIn("30年期美债收益率", macro["ust30y"]["note"])
        self.assertEqual(macro["errors"], [])
        self.assertIn("T", macro["generated_at"])

    def test_macro_failure_keeps_keys_and_fills_note(self):
        ds = self._macro_ds(fail_chart=("^VIX",))
        macro = ds.get_macro()
        self.assertIsNone(macro["vix"]["price"])
        self.assertTrue(macro["vix"]["note"])
        self.assertEqual([e["category"] for e in macro["errors"]], ["vix"])
        self.assertIn("全部数据源均失败", macro["errors"][0]["message"])
        self.assertIn("yahoo", macro["errors"][0]["message"])
        self.assertIsNotNone(macro["ust2y"]["price"])      # 其它指标不受影响

    def test_ust2y_falls_back_to_irx_with_caveat(self):
        now = datetime.now(CN)
        from etf_tool.providers.yahoo import parse_chart
        charts = {symbol: _fixture(name) for symbol, name in
                  (("^VIX", "yahoo_vix_1mo.json"), ("^FVX", "yahoo_fvx_1mo.json"),
                   ("^TNX", "yahoo_tnx_1mo.json"), ("^IRX", "yahoo_irx_1mo.json"))}

        def chart(symbol, range_="1mo", interval="1d"):
            if symbol == "2YY=F":
                raise ProviderError("2YY=F 挂了", provider="yahoo")
            parsed = parse_chart(charts[symbol], symbol)
            parsed["at"] = now
            return parsed

        yahoo = StubRunChain("yahoo", {"get_chart": chart})
        quotes = StubProvider("tencent", quotes={
            "usIXIC": quote_of("usIXIC"), "usINX": quote_of("usINX"), "usDJI": quote_of("usDJI")})
        brent = StubRunChain("sina", {"get_brent_oil": {"price": 105.0, "prev_close": 106.0,
                                                        "at": now, "source": "sina", "note": ""}})
        effr = StubRunChain("nyfed", {"get_effr": effr_rates()})
        reg = registry_with(quote=[quotes], brent=[brent], effr=[effr])
        for symbol in charts:
            reg.register("macro_chart:" + symbol, yahoo)
        macro = self.make_ds(reg).get_macro()
        self.assertIsNotNone(macro["ust2y"]["price"])
        self.assertIn("^IRX", macro["ust2y"]["source"])
        self.assertIn("2年期美债期货（2YY=F）主源不可用", macro["ust2y"]["note"])
        self.assertIn("口径", macro["ust2y"]["note"])

    def test_ust30y_falls_back_to_tnx_with_caveat(self):
        """^TYX 不可用时回退 ^TNX（10 年期），必须标注期限口径不同。"""
        now = datetime.now(CN)
        from etf_tool.providers.yahoo import parse_chart
        charts = {symbol: _fixture(name) for symbol, name in
                  (("^VIX", "yahoo_vix_1mo.json"), ("^FVX", "yahoo_fvx_1mo.json"),
                   ("^TNX", "yahoo_tnx_1mo.json"), ("^IRX", "yahoo_irx_1mo.json"))}

        def chart(symbol, range_="1mo", interval="1d"):
            if symbol == "^TYX":
                raise ProviderError("^TYX 挂了", provider="yahoo")
            parsed = parse_chart(charts[symbol], symbol)
            parsed["at"] = now
            return parsed

        yahoo = StubRunChain("yahoo", {"get_chart": chart})
        quotes = StubProvider("tencent", quotes={
            "usIXIC": quote_of("usIXIC"), "usINX": quote_of("usINX"), "usDJI": quote_of("usDJI")})
        brent = StubRunChain("sina", {"get_brent_oil": {"price": 105.0, "prev_close": 106.0,
                                                        "at": now, "source": "sina", "note": ""}})
        effr = StubRunChain("nyfed", {"get_effr": effr_rates()})
        reg = registry_with(quote=[quotes], brent=[brent], effr=[effr])
        for symbol in charts:
            reg.register("macro_chart:" + symbol, yahoo)
        macro = self.make_ds(reg).get_macro()
        self.assertIsNotNone(macro["ust30y"]["price"])
        self.assertIn("^TNX", macro["ust30y"]["source"])
        self.assertIn("主源 ^TYX 不可用", macro["ust30y"]["note"])
        self.assertIn("期限", macro["ust30y"]["note"])
        # 失败信息不得冒充 30Y 本身
        self.assertNotIn("UST30Y_NOTE", macro["ust30y"]["note"])

    def test_prediction_structure_from_real_fixture(self):
        events = _fixture("polymarket_events_fed.json")
        detail = _fixture("polymarket_event_606422.json")
        provider = StubRunChain("polymarket", {
            "find_next_fomc_event": {"event": detail, "reason": "按 endDate 升序取第一个未来事件"},
            "get_event": detail})
        ds = self.make_ds(registry_with(prediction=[provider]))
        prediction = ds.get_prediction()
        self.assertEqual(prediction["event_id"], "606422")
        self.assertEqual(prediction["title"], "Fed Decision in October?")
        self.assertEqual(prediction["source"], "polymarket-gamma")
        self.assertEqual(set(prediction["probabilities"]),
                         {"no_change", "hike_25", "hike_50plus", "cut_25", "cut_50plus"})
        self.assertAlmostEqual(prediction["probabilities"]["no_change"], 0.795)
        self.assertAlmostEqual(prediction["probabilities"]["hike_25"], 0.195)
        self.assertAlmostEqual(prediction["probabilities"]["hike_50plus"], 0.0035)
        self.assertAlmostEqual(prediction["probabilities"]["cut_25"], 0.0055)
        self.assertAlmostEqual(prediction["probabilities"]["cut_50plus"], 0.0015)
        normalized = prediction["normalized"]
        self.assertAlmostEqual(normalized["加息"], 0.195 + 0.0035)
        self.assertAlmostEqual(normalized["降息"], 0.0055 + 0.0015)
        self.assertAlmostEqual(normalized["不变"], 0.795)
        self.assertTrue(prediction["raw_markets"])
        volumes = [m["volume"] for m in prediction["raw_markets"]]
        self.assertEqual(volumes, sorted(volumes, reverse=True))     # 变化大的（成交额高）在前
        self.assertIn("screenshot", prediction)
        self.assertIn("available", prediction["screenshot"])
        for key in ("event_id", "title", "end_date", "probabilities", "normalized", "raw_markets",
                    "source", "updated_at", "screenshot", "note"):
            self.assertIn(key, prediction)

    def test_prediction_all_failed_returns_none_probabilities(self):
        provider = StubRunChain("polymarket", {}, fail_on=("find_next_fomc_event",))
        ds = self.make_ds(registry_with(prediction=[provider]))
        prediction = ds.get_prediction()
        self.assertIsNone(prediction["probabilities"]["no_change"])
        self.assertEqual(prediction["raw_markets"], [])
        self.assertIn("Polymarket 不可用", prediction["note"])
        self.assertFalse(prediction["screenshot"]["available"])

    def test_bucket_mapping(self):
        ds = self.make_ds(ProviderRegistry())
        cases = {"No change": "no_change", "25 bps increase": "hike_25",
                 "50+ bps increase": "hike_50plus", "25 bps decrease": "cut_25",
                 "50+ bps decrease": "cut_50plus", "0 bps": "no_change"}
        for title, expected in cases.items():
            self.assertEqual(ds._bucket_of(title)[0], expected, title)
        self.assertIsNone(ds._bucket_of("Who wins the 2028 election?")[0])
        self.assertIsNone(ds._bucket_of("")[0])


# ================================================================ 杂项
class MiscTests(DataSourceTestCase):
    def test_default_registry_chains(self):
        ds = DataSource(DEFAULT)          # 只构造，不发请求
        self.assertEqual(ds.chain_names("quote"), ["tencent", "sina", "eastmoney"])
        self.assertEqual(ds.chain_names("kline_daily"), ["tencent", "sina", "eastmoney"])
        self.assertEqual(ds.chain_names("listing_date"), ["szse", "eastmoney"])
        self.assertEqual(ds.chain_names("prediction"), ["polymarket"])
        self.assertEqual(ds.chain_names("effr"), ["nyfed"])
        self.assertEqual(ds.http_request_count, 0)

    def test_get_market(self):
        ds = self.make_ds(ProviderRegistry())
        self.assertEqual(ds.get_market("sh513030"), "SH")
        self.assertEqual(ds.get_market("sz159307"), "SZ")
        self.assertEqual(ds.get_market("513030"), "SH")

    def test_set_provider_available_toggle(self):
        ds = self.make_ds(ProviderRegistry())
        tencent = StubProvider("tencent")
        ds.registry.register("quote", tencent, primary=True)
        self.assertTrue(ds.set_provider_available("tencent", False, "测试"))
        self.assertFalse(tencent.available)
        self.assertEqual(tencent.disabled_reason, "测试")
        self.assertTrue(ds.set_provider_available("tencent", True))
        self.assertTrue(tencent.available)

    def test_status_summary_shape(self):
        now = datetime.now(CN)
        provider = StubProvider("tencent", quotes={"sh513030": quote_of("sh513030", 1.7, now)})
        ds = self.make_ds(registry_with(quote=[provider]))
        ds.get_quotes(["sh513030"])
        summary = ds.status_summary()
        self.assertEqual(summary["summary"]["attempts"], 1)
        self.assertEqual(summary["summary"]["hits"], 1)
        self.assertEqual(summary["categories"]["quote"]["providers"], ["tencent"])
        self.assertEqual(summary["chains"]["quote"], ["tencent"])
        self.assertTrue(summary["rows"][0]["data_time"])

    def test_close_does_not_raise(self):
        DataSource(DEFAULT).close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
