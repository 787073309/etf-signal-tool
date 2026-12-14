# -*- coding: utf-8 -*-
"""雅虎财经 chart v8 provider（VIX / 美债收益率主源或备源）。

实机口径（2026-10-13 验证）：
* https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX?range=1mo&interval=1d
  %5EVIX=^VIX（VIX）、%5EFVX=^FVX（5年期美债）、%5ETNX=^TNX（10年期美债）、
  2YY%3DF=2YY=F（2年期美债**期货**）。
* 响应结构：chart.result[0].meta 含 symbol/shortName/longName/regularMarketPrice/
  chartPreviousClose/regularMarketTime/exchangeTimezoneName；indicators.quote[0].close 与
  timestamp 按索引对齐，close 里可能有 null（休市/无成交），**必须剔除 null 并同步 timestamp**。
* ^UST2YR（现券）实测 result=null，不可用；2Y 只能用 2YY=F 并标注口径。
* meta 里没有 previousClose 字段，昨收取 chartPreviousClose。
"""
from __future__ import annotations

from datetime import datetime
from typing import List
from zoneinfo import ZoneInfo

from ..errors import ProviderError
from ..models import Quote
from .base import BaseProvider
from .tencent import _num

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/%s"
DEFAULT_TZ = "America/New_York"

YAHOO_URL_ALIASES = {
    "^VIX": "%5EVIX",
    "^FVX": "%5EFVX",
    "^TNX": "%5ETNX",
    "^IRX": "%5EIRX",
    "^TYX": "%5ETYX",
    "2YY=F": "2YY%3DF",
    "^UST2YR": "%5EUST2YR",     # 现券口径：实测 result=null，登记在案仅为 URL 正确
}


def yahoo_path(symbol: str) -> str:
    return YAHOO_URL_ALIASES.get(symbol.upper(), symbol)


def parse_chart(payload: dict, symbol: str) -> dict:
    """解析 chart v8 响应；result 为 null/空时抛 ProviderError（不伪造 0）。"""
    chart = (payload or {}).get("chart") or {}
    error = chart.get("error")
    results = chart.get("result") or []
    if not results:
        detail = {"symbol": symbol}
        if isinstance(error, dict):
            detail["error"] = error.get("description") or error.get("code")
        raise ProviderError("雅虎 chart 返回 result=null（该代码无行情或口径不可用）",
                            provider="yahoo", detail=detail)
    result = results[0]
    meta = result.get("meta") or {}
    indicators = ((result.get("indicators") or {}).get("quote") or [{}])
    quote_block = indicators[0] if indicators else {}
    closes_raw = quote_block.get("close") or []
    timestamps_raw = result.get("timestamp") or []

    closes: List[float] = []
    timestamps: List[int] = []
    for idx, value in enumerate(closes_raw):
        num = _num(value)
        if num is None:
            continue
        closes.append(num)
        if idx < len(timestamps_raw):
            ts = _num(timestamps_raw[idx])
            timestamps.append(int(ts) if ts is not None else 0)
    if not closes:
        raise ProviderError("雅虎 chart 未返回任何有效收盘价",
                            provider="yahoo", detail={"symbol": symbol})

    tz_name = meta.get("exchangeTimezoneName") or DEFAULT_TZ
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz, tz_name = ZoneInfo(DEFAULT_TZ), DEFAULT_TZ
    at_epoch = _num(meta.get("regularMarketTime"))
    at = datetime.fromtimestamp(at_epoch, tz=tz) if at_epoch else None
    return {
        "symbol": meta.get("symbol") or symbol,
        "name": meta.get("shortName") or meta.get("longName") or symbol,
        "price": _num(meta.get("regularMarketPrice")),
        "prev_close": _num(meta.get("chartPreviousClose")),
        "at": at,
        "at_epoch": int(at_epoch) if at_epoch else None,
        "closes": closes,
        "timestamps": timestamps,
        "currency": meta.get("currency") or "",
        "exchange": meta.get("fullExchangeName") or meta.get("exchangeName") or "",
        "exchange_tz": tz_name,
        "instrument_type": meta.get("instrumentType") or "",
    }


class YahooProvider(BaseProvider):
    name = "yahoo"
    categories = ("macro_chart", "quote")

    def get_chart(self, symbol: str, range_: str = "1mo", interval: str = "1d") -> dict:
        self._guard()
        url = CHART_URL % yahoo_path(symbol)
        params = {"range": range_, "interval": interval}
        self.last_url = "%s?range=%s&interval=%s" % (url, range_, interval)
        payload = self.http.get_json(url, params=params, provider=self.name,
                                     category="macro_chart", timeout=self.cfg.timeout)
        chart = parse_chart(payload, symbol)
        chart["range"] = range_
        chart["interval"] = interval
        chart["url"] = self.last_url
        return chart

    def get_quote(self, symbol: str) -> Quote:
        chart = self.get_chart(symbol, "1mo", "1d")
        price = chart.get("price")
        prev_close = chart.get("prev_close")
        change = change_pct = None
        if price is not None and prev_close not in (None, 0):
            change = price - prev_close
            change_pct = change / prev_close * 100.0
        note = ""
        if price is None:
            note = "雅虎 meta 无 regularMarketPrice，price 置 None"
        if prev_close is None:
            note = (note + "；" if note else "") + "雅虎 meta 无 chartPreviousClose，昨收为 None"
        return Quote(code=symbol, name=chart.get("name") or symbol, price=price,
                     prev_close=prev_close, change=change, change_pct=change_pct,
                     open=None, high=None, low=None, volume=None, amount=None,
                     at=chart.get("at"), source="yahoo", market="US", note=note)
