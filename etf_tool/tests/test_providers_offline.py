# -*- coding: utf-8 -*-
"""provider 离线单测：只读 etf_tool/fixtures 下的真实响应夹具，**不联网**。

夹具由 _probe/record_fixtures.py 于 2026-10-13 从各数据源真实录制（结论见 docs/probe-findings.md）。
setUpModule 把 requests.Session.request 替换成"直接失败"，因此任何试图真正联网的实现
都会让用例报错，而不是静默通过。
"""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from etf_tool.config import DEFAULT, FIXTURE_DIR
from etf_tool.errors import ParseError, ProviderError
from etf_tool.models import validate_bars
from etf_tool.providers import eastmoney as em_mod
from etf_tool.providers import nyfed as nyfed_mod
from etf_tool.providers import polymarket as poly_mod
from etf_tool.providers import sina as sina_mod
from etf_tool.providers import szse as szse_mod
from etf_tool.providers import tencent as tc_mod
from etf_tool.providers import yahoo as yahoo_mod
from etf_tool.providers.eastmoney import EastmoneyProvider
from etf_tool.providers.nyfed import NyfedProvider
from etf_tool.providers.polymarket import PolymarketProvider
from etf_tool.providers.sina import SinaProvider
from etf_tool.providers.szse import SzseProvider
from etf_tool.providers.tencent import TencentProvider
from etf_tool.providers.yahoo import YahooProvider

_PATCHER = None


def setUpModule():
    """离线闸门：任何真实 HTTP 请求都会让用例失败。"""
    global _PATCHER

    def _forbidden(self, *args, **kwargs):
        raise AssertionError("离线用例不允许发起真实网络请求")

    _PATCHER = mock.patch.object(requests.Session, "request", _forbidden)
    _PATCHER.start()


def tearDownModule():
    if _PATCHER is not None:
        _PATCHER.stop()


# ---------------------------------------------------------------- 夹具读取
def fixture_text(name: str, encoding: str = "utf-8") -> str:
    path = FIXTURE_DIR / name
    if not path.exists():
        raise AssertionError("缺少夹具：%s（请先运行 _probe/record_fixtures.py）" % path)
    return path.read_text(encoding=encoding)


def fixture_json(name: str):
    return json.loads(fixture_text(name))


class FakeHttp:
    """最小 HttpClient 替身：记录调用，只从夹具取数。"""

    def __init__(self, cfg=None):
        self.cfg = cfg or DEFAULT.data
        self.calls = []
        self.request_count = 0

    def get_text(self, url, **kw):
        raise AssertionError("未覆盖的 URL：%s" % url)

    def get_json(self, url, **kw):
        raise AssertionError("未覆盖的 URL：%s" % url)


class TencentFakeHttp(FakeHttp):
    def __init__(self, quote_fixture="tencent_quote_batch.txt"):
        super().__init__()
        self.quote_fixture = quote_fixture

    def get_text(self, url, **kw):
        self.calls.append(("get_text", url, kw.get("encoding"), kw))
        self.request_count += 1
        if "qt.gtimg.cn" in url:
            return fixture_text(self.quote_fixture, "gbk")
        raise AssertionError("未覆盖的 URL：%s" % url)

    def get_json(self, url, **kw):
        param = str((kw.get("params") or {}).get("param") or "")
        self.calls.append(("get_json", url, param, kw))
        self.request_count += 1
        if ",week," in param:
            return fixture_json("tencent_kline_sh513030_week.json")
        return fixture_json("tencent_kline_sh513030_day.json")


class SinaFakeHttp(FakeHttp):
    def __init__(self, quote_fixture="sina_quote.txt"):
        super().__init__()
        self.quote_fixture = quote_fixture

    def get_text(self, url, **kw):
        self.calls.append(("get_text", url, kw.get("encoding"), kw))
        self.request_count += 1
        if "hf_OIL" in url:
            return fixture_text("sina_brent_hf_oil.txt", "gbk")
        if "getKLineData" in url:
            scale = str((kw.get("params") or {}).get("scale") or "")
            name = "sina_kline_sh513030_week.json" if scale == "1680" else "sina_kline_sh513030.json"
            return fixture_text(name)
        if "hq.sinajs.cn" in url:
            return fixture_text(self.quote_fixture, "gbk")
        raise AssertionError("未覆盖的 URL：%s" % url)


class EastmoneyFakeHttp(FakeHttp):
    def __init__(self, clist=None, ulist="eastmoney_ulist_quote.json"):
        super().__init__()
        self.clist = clist or ["eastmoney_clist_etf.json"]
        self.ulist = ulist
        self.clist_page = 0

    def get_text(self, url, **kw):
        self.calls.append(("get_text", url, kw.get("encoding"), kw))
        self.request_count += 1
        if "fundcode_search" in url:
            return fixture_text("eastmoney_fundcode_search.js")
        if "fundf10" in url:
            code = url.split("jbgk_")[1].split(".")[0]
            return fixture_text("eastmoney_jbgk_%s.html" % code)
        if "pingzhongdata" in url:
            code = url.split("pingzhongdata/")[1].split(".")[0]
            return fixture_text("eastmoney_pingzhongdata_%s.js" % code, "utf-8-sig")
        raise AssertionError("未覆盖的 URL：%s" % url)

    def get_json(self, url, **kw):
        params = kw.get("params") or {}
        self.calls.append(("get_json", url, params, kw))
        self.request_count += 1
        if "clist/get" in url:
            index = min(self.clist_page, len(self.clist) - 1)
            self.clist_page += 1
            return fixture_json(self.clist[index])
        if "ulist.np" in url:
            return fixture_json(self.ulist)
        if "push2his" in url:
            secid = str(params.get("secid") or "")
            if secid == "2.932000":
                return fixture_json("eastmoney_kline_2.932000.json")
            if str(params.get("klt")) == "102":
                return fixture_json("eastmoney_kline_1.513030_week.json")
            return fixture_json("eastmoney_kline_1.513030_day.json")
        raise AssertionError("未覆盖的 URL：%s" % url)


class YahooFakeHttp(FakeHttp):
    MAP = {"%5EUST2YR": "yahoo_ust2yr_null.json", "%5EVIX": "yahoo_vix_1mo.json",
           "2YY%3DF": "yahoo_2yy_1mo.json", "%5ETNX": "yahoo_tnx_1mo.json",
           "%5EFVX": "yahoo_fvx_1mo.json", "%5EIRX": "yahoo_irx_1mo.json",
           "%5ETYX": "yahoo_tyx_1mo.json"}

    def get_json(self, url, **kw):
        self.calls.append(("get_json", url, kw.get("params"), kw))
        self.request_count += 1
        for key, name in self.MAP.items():
            if key in url:
                return fixture_json(name)
        raise AssertionError("未覆盖的 URL：%s" % url)


class NyfedFakeHttp(FakeHttp):
    def get_json(self, url, **kw):
        self.calls.append(("get_json", url, kw.get("params"), kw))
        self.request_count += 1
        if "newyorkfed" in url:
            return fixture_json("nyfed_effr_last60.json")
        raise AssertionError("未覆盖的 URL：%s" % url)


class SzseFakeHttp(FakeHttp):
    def __init__(self, pages=("szse_listing_1105_page1.json", "szse_listing_1105_page2.json")):
        super().__init__()
        self.pages = list(pages)

    def get_json(self, url, **kw):
        params = kw.get("params") or {}
        self.calls.append(("get_json", url, params, kw))
        self.request_count += 1
        page = int(params.get("PAGENO") or 1)
        if page > len(self.pages):
            return [{"metadata": {"pagecount": len(self.pages)}, "data": []}]
        return fixture_json(self.pages[page - 1])


class PolymarketFakeHttp(FakeHttp):
    def __init__(self, event_id="606422"):
        super().__init__()
        self.event_id = event_id

    def get_json(self, url, **kw):
        self.calls.append(("get_json", url, kw.get("params"), kw))
        self.request_count += 1
        if "/events/" in url:
            return fixture_json("polymarket_event_%s.json" % self.event_id)
        if "gamma-api" in url:
            return fixture_json("polymarket_events_fed.json")
        raise AssertionError("未覆盖的 URL：%s" % url)


def provider(cls, http):
    return cls(DEFAULT.data, http)


# ================================================================ 腾讯
class TencentProviderTests(unittest.TestCase):
    def test_batch_quotes(self):
        http = TencentFakeHttp()
        prov = provider(TencentProvider, http)
        quotes = prov.get_quotes(["sh513030", "sh000001", "sz399006", "hkHSI", "usDJI"])
        self.assertEqual(len(quotes), 5)
        etf = quotes["sh513030"]
        self.assertEqual(etf.name, "德国ETF华安")
        self.assertAlmostEqual(etf.price, 1.763)
        self.assertAlmostEqual(etf.prev_close, 1.766)
        self.assertAlmostEqual(etf.open, 1.765)
        self.assertAlmostEqual(etf.volume, 345894.0)            # 手
        self.assertAlmostEqual(etf.amount, 60793788.0)          # 元（字段 35 的第三段）
        self.assertAlmostEqual(etf.change_pct, -0.17)
        self.assertEqual(etf.market, "SH")
        self.assertEqual(etf.source, "tencent")
        self.assertEqual(etf.at.isoformat(), "2026-10-13T16:14:36+08:00")
        self.assertEqual(etf.at.utcoffset(), timedelta(hours=8))
        # 美股/港股时间格式与 A 股不同，必须也能解析
        self.assertEqual(quotes["usDJI"].market, "US")
        self.assertIsNotNone(quotes["usDJI"].at)
        self.assertEqual(quotes["usDJI"].at.utcoffset(), timedelta(hours=-4))   # 纽约夏令时
        self.assertEqual(quotes["hkHSI"].at.utcoffset(), timedelta(hours=8))
        # GBK 编码必须被显式指定（否则中文名乱码）
        self.assertEqual(http.calls[0][2], "gbk")

    def test_batch_limit_is_60(self):
        http = TencentFakeHttp()
        prov = provider(TencentProvider, http)
        prov.get_quotes(["sh%06d" % i for i in range(65)])
        text_calls = [c for c in http.calls if c[0] == "get_text"]
        self.assertEqual(len(text_calls), 2)
        self.assertEqual(len(text_calls[0][1].split("=", 1)[1].split(",")), 60)
        self.assertEqual(len(text_calls[1][1].split("=", 1)[1].split(",")), 5)

    def test_daily_bars_order_and_units(self):
        prov = provider(TencentProvider, TencentFakeHttp())
        bars = prov.get_daily_bars("sh513030", 800)
        self.assertEqual(len(bars), 800)
        validate_bars(bars, "Asia/Shanghai")
        first, last = bars[0], bars[-1]
        # 夹具首行：['2023-06-20','1.248','1.245','1.253','1.244','118515.000'] 顺序=开,收,高,低
        self.assertEqual(first.date_str, "2023-06-20")
        self.assertAlmostEqual(first.open, 1.248)
        self.assertAlmostEqual(first.close, 1.245)      # 若误把第 3 列当最高价，这里失败
        self.assertAlmostEqual(first.high, 1.253)
        self.assertAlmostEqual(first.low, 1.244)
        self.assertAlmostEqual(first.volume, 118515.0)  # 手
        self.assertIsNone(first.amount)                 # 腾讯K线无成交额 -> None，不填 0
        self.assertEqual(first.at.isoformat(), "2023-06-20T15:00:00+08:00")
        self.assertEqual(last.date_str, "2026-10-13")
        self.assertAlmostEqual(last.close, 1.763)

    def test_weekly_bars_and_tail_slice(self):
        prov = provider(TencentProvider, TencentFakeHttp())
        bars = prov.get_weekly_bars("sh513030", 400)
        self.assertEqual(len(bars), 400)
        self.assertEqual(bars[0].date_str, "2018-12-28")
        self.assertEqual(bars[-1].date_str, "2026-10-13")
        self.assertEqual(len(prov.get_weekly_bars("sh513030", 100)), 100)

    def test_unknown_symbol_raises(self):
        http = TencentFakeHttp(quote_fixture="tencent_quote_none.txt")
        prov = provider(TencentProvider, http)
        self.assertEqual(prov.get_quotes(["sh999998"]), {})
        with self.assertRaises(ProviderError):
            prov.get_quote("sh999998")

    def test_kline_empty_payload_raises(self):
        with self.assertRaises(ProviderError):
            tc_mod.parse_kline_payload({"data": {"sh999998": {"day": []}}}, "sh999998", "day")
        with self.assertRaises(ProviderError):
            tc_mod.parse_kline_payload({"data": {}}, "sh999998", "day")

    def test_parser_helpers(self):
        self.assertEqual(tc_mod.market_of("usDJI"), "US")
        self.assertEqual(tc_mod.market_of("513030"), "SH")
        self.assertEqual(tc_mod.market_of("159307"), "SZ")
        self.assertIsNone(tc_mod._num(""))
        self.assertIsNone(tc_mod._num("-"))
        self.assertAlmostEqual(tc_mod._num("1,234.5"), 1234.5)

    def test_disabled_provider_raises(self):
        prov = provider(TencentProvider, TencentFakeHttp())
        prov.set_unavailable("故障注入")
        with self.assertRaises(ProviderError):
            prov.get_quote("sh513030")
        prov.set_available()
        self.assertEqual(prov.get_quote("sh513030").price, 1.763)


# ================================================================ 新浪
class SinaProviderTests(unittest.TestCase):
    def test_quotes_referer_and_unit_conversion(self):
        http = SinaFakeHttp()
        prov = provider(SinaProvider, http)
        quotes = prov.get_quotes(["sh513030", "sh000001"])
        etf = quotes["sh513030"]
        self.assertEqual(etf.name, "德国ETF华安")
        self.assertAlmostEqual(etf.price, 1.763)
        self.assertAlmostEqual(etf.prev_close, 1.766)
        self.assertAlmostEqual(etf.open, 1.765)
        self.assertAlmostEqual(etf.high, 1.765)
        self.assertAlmostEqual(etf.low, 1.752)
        self.assertAlmostEqual(etf.volume, 34589400 / 100.0)    # 股 -> 手
        self.assertAlmostEqual(etf.amount, 60793788.0)
        self.assertEqual(etf.at.isoformat(), "2026-10-13T15:34:59+08:00")
        self.assertEqual(etf.source, "sina")
        headers = http.calls[0][3].get("headers") or {}
        self.assertEqual(headers.get("Referer"), "https://finance.sina.com.cn")

    def test_empty_record_skipped(self):
        http = SinaFakeHttp(quote_fixture="sina_quote_none.txt")
        prov = provider(SinaProvider, http)
        self.assertEqual(prov.get_quotes(["sh999998"]), {})

    def test_daily_bars_volume_divided_by_100(self):
        prov = provider(SinaProvider, SinaFakeHttp())
        bars = prov.get_daily_bars("sh513030", 800)
        self.assertEqual(len(bars), 800)
        validate_bars(bars, "Asia/Shanghai")
        first = bars[0]
        self.assertEqual(first.date_str, "2023-06-20")
        self.assertAlmostEqual(first.open, 1.248)
        self.assertAlmostEqual(first.close, 1.245)
        self.assertAlmostEqual(first.high, 1.253)
        self.assertAlmostEqual(first.low, 1.244)
        self.assertAlmostEqual(first.volume, 11851500 / 100.0)  # 夹具 volume=11851500 股
        self.assertEqual(bars[-1].date_str, "2026-10-13")
        self.assertAlmostEqual(bars[-1].volume, 345894.0)       # 与腾讯同日同量

    def test_weekly_bars_scale_1680(self):
        http = SinaFakeHttp()
        prov = provider(SinaProvider, http)
        bars = prov.get_weekly_bars("sh513030", 400)
        self.assertEqual(len(bars), 400)
        self.assertEqual(bars[0].date_str, "2018-12-28")
        scales = [str((c[3].get("params") or {}).get("scale")) for c in http.calls
                  if c[0] == "get_text" and "getKLineData" in c[1]]
        self.assertEqual(scales, ["1680"])

    def test_brent_oil_fields(self):
        prov = provider(SinaProvider, SinaFakeHttp())
        brent = prov.get_brent_oil()
        self.assertAlmostEqual(brent["price"], 105.87)
        self.assertAlmostEqual(brent["prev_close"], 106.08)
        self.assertEqual(brent["name"], "布伦特原油")
        self.assertEqual(brent["source"], "sina")
        self.assertEqual(brent["at"].isoformat(), "2026-10-13T22:44:28+08:00")
        self.assertEqual(brent["note"], "")

    def test_jsonp_parser_rejects_garbage(self):
        with self.assertRaises(ParseError):
            sina_mod._jsonp_array("var x = null;")


# ================================================================ 东方财富
class EastmoneyProviderTests(unittest.TestCase):
    def test_secid_mapping(self):
        self.assertEqual(em_mod.secid_of("sh513030"), "1.513030")
        self.assertEqual(em_mod.secid_of("sz159307"), "0.159307")
        self.assertEqual(em_mod.secid_of("sz932000"), "2.932000")
        self.assertEqual(em_mod.secid_of("sz930050"), "2.930050")
        self.assertEqual(em_mod.secid_of("sh000001"), "1.000001")

    def test_universe_rows(self):
        http = EastmoneyFakeHttp(clist=["eastmoney_clist_etf.json",
                                        "eastmoney_clist_etf_page2.json",
                                        "eastmoney_clist_etf_stop.json"])
        prov = provider(EastmoneyProvider, http)
        rows = prov.get_etf_universe()
        self.assertEqual(len(rows), 200)         # 100 + 100，第三页空数组触发停止
        first = rows[0]
        self.assertEqual(first["code"], "511880")
        self.assertEqual(first["market"], "SH")
        self.assertEqual(first["name"], "银华日利ETF")
        self.assertAlmostEqual(first["price"], 100.88)
        self.assertAlmostEqual(first["volume"], 2953208.0)      # 手
        self.assertAlmostEqual(first["amount"], 29791877133.0)  # 元
        self.assertEqual(first["listing_date"], "2013-04-18")   # f26 已交叉验证为上市日
        self.assertTrue(first["data_time"].startswith("2026-10-13"))
        for row in rows:
            self.assertTrue(row["listing_date"] is None or len(row["listing_date"]) == 10)
        clist_calls = [c for c in http.calls if c[0] == "get_json" and "clist" in c[1]]
        self.assertEqual(len(clist_calls), 3)
        self.assertTrue(all(c[2].get("fltt") == "2" for c in clist_calls))
        self.assertEqual([c[2].get("pn") for c in clist_calls], ["1", "2", "3"])

    def test_universe_stops_when_short_page(self):
        http = EastmoneyFakeHttp(clist=["eastmoney_clist_meta.json"])   # 只有 5 行
        prov = provider(EastmoneyProvider, http)
        rows = prov.get_etf_universe()
        self.assertEqual(len(rows), 5)
        self.assertEqual(len([c for c in http.calls if "clist" in c[1]]), 1)

    def test_quotes_batch(self):
        prov = provider(EastmoneyProvider, EastmoneyFakeHttp())
        quotes = prov.get_quotes(["sh513030", "sz159307", "sz932000", "sz930050"])
        self.assertEqual(len(quotes), 4)
        etf = quotes["sh513030"]
        self.assertAlmostEqual(etf.price, 1.763)         # fltt=2 -> 原始价，不再 /100
        self.assertAlmostEqual(etf.change_pct, -0.17)
        self.assertAlmostEqual(etf.volume, 345894.0)     # 手
        self.assertAlmostEqual(etf.amount, 60793788.0)   # 元
        self.assertEqual(etf.market, "SH")
        index = quotes["sz932000"]
        self.assertAlmostEqual(index.price, 3024.95)     # 指数点位
        self.assertEqual(index.name, "中证2000")

    def test_quotes_unknown_symbol(self):
        http = EastmoneyFakeHttp(ulist="eastmoney_ulist_none.json")
        prov = provider(EastmoneyProvider, http)
        self.assertEqual(prov.get_quotes(["sh999998"]), {})
        with self.assertRaises(ProviderError):
            prov.get_quote("sh999998")

    def test_daily_and_weekly_bars(self):
        prov = provider(EastmoneyProvider, EastmoneyFakeHttp())
        bars = prov.get_daily_bars("sh513030", 800)
        self.assertEqual(len(bars), 800)
        validate_bars(bars, "Asia/Shanghai")
        first = bars[0]
        self.assertEqual(first.date_str, "2023-06-20")
        self.assertAlmostEqual(first.open, 1.248)
        self.assertAlmostEqual(first.close, 1.245)
        self.assertAlmostEqual(first.high, 1.253)
        self.assertAlmostEqual(first.volume, 118515.0)
        self.assertAlmostEqual(first.amount, 14784377.0)   # 东财K线带成交额
        week = prov.get_weekly_bars("sh513030", 400)
        self.assertEqual(len(week), 400)
        self.assertEqual(week[0].date_str, "2018-12-28")

    def test_index_kline_secid_2(self):
        prov = provider(EastmoneyProvider, EastmoneyFakeHttp())
        bars = prov.get_daily_bars("sz932000", 120)
        self.assertEqual(len(bars), 120)
        self.assertAlmostEqual(bars[-1].close, 3024.95)

    def test_kline_empty_raises(self):
        http = EastmoneyFakeHttp()
        http.get_json = lambda url, **kw: fixture_json("eastmoney_kline_none.json")
        prov = provider(EastmoneyProvider, http)
        with self.assertRaises(ProviderError):
            prov.get_daily_bars("sh999998", 10)

    def test_fund_profile(self):
        prov = provider(EastmoneyProvider, EastmoneyFakeHttp())
        profile = prov.get_fund_profile("513030")
        self.assertEqual(profile["name"], "德国ETF华安")
        self.assertEqual(profile["fund_type"], "指数型-海外股票")
        self.assertEqual(profile["tracking_index"], "法兰克福DAX指数")
        self.assertEqual(profile["company"], "华安基金")
        self.assertEqual(profile["establish_date"], "2014-08-08")
        self.assertAlmostEqual(profile["inception_scale"], 3.378)
        self.assertEqual(profile["inception_scale_unit"], "亿份")
        self.assertEqual(profile["note"], "")

    def test_fund_profile_unparsable_raises(self):
        with self.assertRaises(ProviderError):
            em_mod.parse_fund_profile("<html><body>无字段</body></html>", "000000")

    def test_fund_nav(self):
        prov = provider(EastmoneyProvider, EastmoneyFakeHttp())
        nav = prov.get_fund_nav("512890")
        self.assertAlmostEqual(nav["nav"], 1.2236)
        self.assertEqual(nav["nav_date"], "2026-10-13")
        self.assertEqual(nav["source"], "eastmoney")
        nav2 = prov.get_fund_nav("513030")
        self.assertAlmostEqual(nav2["nav"], 1.7344)

    def test_nav_missing_returns_none_with_note(self):
        result = em_mod.parse_nav_js("var arr = [];", "999999")
        self.assertIsNone(result["nav"])
        self.assertIsNone(result["nav_date"])
        self.assertIn("未找到", result["note"])

    def test_fund_type_map(self):
        prov = provider(EastmoneyProvider, EastmoneyFakeHttp())
        types = prov.get_fund_type_map()
        self.assertEqual(types["159509"], "指数型-海外股票")
        self.assertEqual(types["512890"], "指数型-股票")
        self.assertEqual(types["518880"], "指数型-其他")   # 黄金ETF 在东财类型表里的原文

    def test_date_helpers(self):
        self.assertEqual(em_mod._date8_to_iso(20130418), "2013-04-18")
        self.assertIsNone(em_mod._date8_to_iso(None))
        self.assertIsNone(em_mod._date8_to_iso("-"))
        self.assertIsNone(em_mod._date8_to_iso("20241332"))


# ================================================================ 雅虎
class YahooProviderTests(unittest.TestCase):
    def test_vix_chart(self):
        prov = provider(YahooProvider, YahooFakeHttp())
        chart = prov.get_chart("^VIX", "1mo", "1d")
        self.assertEqual(chart["symbol"], "^VIX")
        self.assertAlmostEqual(chart["price"], 15.21)
        self.assertAlmostEqual(chart["prev_close"], 15.84)
        self.assertEqual(len(chart["closes"]), 22)
        self.assertEqual(len(chart["timestamps"]), 22)
        self.assertEqual(chart["exchange_tz"], "America/Chicago")   # ^VIX 挂牌在 CBOE（芝加哥）
        self.assertEqual(chart["instrument_type"], "INDEX")
        self.assertIsNotNone(chart["at"])

    def test_quote_2yy_is_future(self):
        prov = provider(YahooProvider, YahooFakeHttp())
        quote = prov.get_quote("2YY=F")
        self.assertAlmostEqual(quote.price, 4.82)
        self.assertAlmostEqual(quote.prev_close, 4.382)
        self.assertIn("Yield Futures", quote.name)       # 口径：期货，不是现券
        self.assertEqual(quote.source, "yahoo")
        self.assertAlmostEqual(quote.change_pct, (4.82 - 4.382) / 4.382 * 100, places=4)

    def test_tyx_30y_chart(self):
        """30 年期美债主源 ^TYX（现券收益率口径）。"""
        prov = provider(YahooProvider, YahooFakeHttp())
        chart = prov.get_chart("^TYX", "1mo", "1d")
        self.assertEqual(chart["symbol"], "^TYX")
        self.assertAlmostEqual(chart["price"], 5.589, places=3)
        self.assertAlmostEqual(chart["prev_close"], 5.329, places=3)
        self.assertEqual(chart["currency"], "USD")
        self.assertGreater(len(chart["closes"]), 15)
        self.assertIsNotNone(chart["at"])
        # 必须显著高于 10 年期，避免误配到别的期限
        tnx = prov.get_chart("^TNX", "1mo", "1d")
        self.assertGreater(chart["price"], tnx["price"])

    def test_null_result_raises(self):
        prov = provider(YahooProvider, YahooFakeHttp())
        with self.assertRaises(ProviderError):
            prov.get_chart("^UST2YR")

    def test_aliases(self):
        self.assertEqual(yahoo_mod.yahoo_path("^VIX"), "%5EVIX")
        self.assertEqual(yahoo_mod.yahoo_path("2YY=F"), "2YY%3DF")
        self.assertEqual(yahoo_mod.yahoo_path("^TYX"), "%5ETYX")

    def test_closes_drop_null_and_keep_alignment(self):
        payload = {"chart": {"result": [{
            "meta": {"symbol": "X", "shortName": "X", "regularMarketPrice": 3.0,
                     "regularMarketTime": 1700000000, "exchangeTimezoneName": "America/New_York"},
            "timestamp": [1, 2, 3],
            "indicators": {"quote": [{"close": [1.0, None, 3.0]}]}}]}}
        chart = yahoo_mod.parse_chart(payload, "X")
        self.assertEqual(chart["closes"], [1.0, 3.0])
        self.assertEqual(chart["timestamps"], [1, 3])


# ================================================================ 纽约联储
class NyfedProviderTests(unittest.TestCase):
    def test_effr_sorted_and_parsed(self):
        prov = provider(NyfedProvider, NyfedFakeHttp())
        rates = prov.get_effr(60)
        self.assertEqual(len(rates), 60)
        dates = [r["date"] for r in rates]
        self.assertEqual(dates, sorted(dates))          # 统一升序
        self.assertEqual(rates[-1]["date"], "2026-10-09")
        self.assertAlmostEqual(rates[-1]["rate"], 3.88)
        self.assertEqual(rates[0]["date"], "2026-07-17")
        self.assertAlmostEqual(rates[0]["rate"], 3.63)
        self.assertAlmostEqual(rates[-1]["target_from"], 3.75)
        self.assertAlmostEqual(rates[-1]["target_to"], 4.0)

    def test_cycle_window_60d(self):
        rates = provider(NyfedProvider, NyfedFakeHttp()).get_effr(60)
        last = rates[-1]
        cutoff = (datetime.fromisoformat(last["date"]) - timedelta(days=60)).date().isoformat()
        earlier = [r for r in rates if r["date"] <= cutoff]
        change_bp = (last["rate"] - earlier[-1]["rate"]) * 100.0
        self.assertAlmostEqual(change_bp, 25.0)         # 3.63 -> 3.88

    def test_empty_and_missing_key_raise(self):
        http = NyfedFakeHttp()
        http.get_json = lambda url, **kw: {"refRates": []}
        with self.assertRaises(ProviderError):
            provider(NyfedProvider, http).get_effr(60)
        http.get_json = lambda url, **kw: {}
        with self.assertRaises(ParseError):
            provider(NyfedProvider, http).get_effr(60)


# ================================================================ 深交所
class SzseProviderTests(unittest.TestCase):
    def test_paging_and_parse(self):
        http = SzseFakeHttp()
        prov = provider(SzseProvider, http)
        table = prov.get_listing_dates()
        json_calls = [c for c in http.calls if c[0] == "get_json"]
        self.assertEqual([c[2]["PAGENO"] for c in json_calls], ["1", "2", "3"])
        self.assertNotIn("txtQueryKeyAndJC", json_calls[0][2])   # 实测该参数无效，不使用
        self.assertEqual(len(table), 40)
        self.assertEqual(table["158000"], "2026-08-26")
        self.assertEqual(table["158031"], "2026-09-22")

    def test_conversion(self):
        records = [{"sys_key": "<a href='x?code=159307'><u>159307</u></a>", "ssrq": "2024-04-25"},
                   {"sys_key": "<a href='x?code=159308'><u>159308</u></a>", "ssrq": ""},
                   {"sys_key": "no-code-here", "ssrq": "2024-01-01"}]
        self.assertEqual(szse_mod.parse_szse_listing(records), {"159307": "2024-04-25"})

    def test_empty_raises(self):
        http = SzseFakeHttp(pages=())
        with self.assertRaises(ProviderError):
            provider(SzseProvider, http).get_listing_dates()

    def test_disabled_provider_raises(self):
        prov = provider(SzseProvider, SzseFakeHttp())
        prov.set_unavailable("故障注入")
        with self.assertRaises(ProviderError):
            prov.get_listing_dates()


# ================================================================ Polymarket
class PolymarketProviderTests(unittest.TestCase):
    def test_find_next_fomc_event(self):
        prov = provider(PolymarketProvider, PolymarketFakeHttp())
        found = prov.find_next_fomc_event()
        self.assertIn("reason", found)
        event = found["event"]
        self.assertTrue(event.get("id"))
        buckets = [m.get("groupItemTitle") for m in event.get("markets") or []]
        self.assertTrue(any("bps" in str(b).lower() for b in buckets))

    def test_select_prefers_future_end_date(self):
        events = [
            {"id": "1", "title": "Fed Decision in October?", "endDate": "2020-01-01T00:00:00Z",
             "markets": [{"groupItemTitle": "25 bps increase"}]},
            {"id": "2", "title": "Fed Decision in December?", "endDate": "2999-01-01T00:00:00Z",
             "markets": [{"groupItemTitle": "No change"}]},
        ]
        picked = poly_mod.select_fomc_event(events)
        self.assertEqual(picked["event"]["id"], "2")
        self.assertIn("endDate", picked["reason"])

    def test_select_falls_back_when_all_past(self):
        events = [{"id": "9", "title": "Fed Decision in June?", "endDate": "2020-06-01T00:00:00Z",
                   "markets": [{"groupItemTitle": "No change"}]}]
        picked = poly_mod.select_fomc_event(events)
        self.assertEqual(picked["event"]["id"], "9")
        self.assertIn("回退", picked["reason"])

    def test_select_raises_without_candidates(self):
        with self.assertRaises(ProviderError):
            poly_mod.select_fomc_event([{"id": "1", "title": "Who wins 2028?", "markets": []}])

    def test_get_event_and_market_parse(self):
        prov = provider(PolymarketProvider, PolymarketFakeHttp())
        event = prov.get_event("606422")
        self.assertEqual(event["id"], "606422")
        self.assertEqual(event["title"], "Fed Decision in October?")
        parsed = {m["title"]: m for m in (poly_mod.parse_market(m) for m in event["markets"])}
        self.assertAlmostEqual(parsed["No change"]["yes"], 0.795)
        self.assertAlmostEqual(parsed["25 bps increase"]["yes"], 0.195)
        self.assertAlmostEqual(parsed["50+ bps decrease"]["yes"], 0.0015)
        self.assertTrue(all(m["volume"] and m["volume"] > 0 for m in parsed.values()))

    def test_outcome_parsing_handles_string_and_list(self):
        market = {"groupItemTitle": "x", "outcomes": '["Yes","No"]', "outcomePrices": '["0.3","0.7"]'}
        self.assertAlmostEqual(poly_mod.parse_market(market)["yes"], 0.3)
        market2 = {"groupItemTitle": "x", "outcomes": ["Yes", "No"], "outcomePrices": ["0.4", "0.6"]}
        self.assertAlmostEqual(poly_mod.parse_market(market2)["yes"], 0.4)
        market3 = {"groupItemTitle": "x", "outcomes": '["Yes","No"]', "outcomePrices": "[]"}
        result = poly_mod.parse_market(market3)
        self.assertIsNone(result["yes"])
        self.assertIn("Yes", result["note"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
