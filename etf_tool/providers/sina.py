# -*- coding: utf-8 -*-
"""新浪数据源 provider（实时行情备源 + 日/周K备源 + 布伦特原油）。

实机口径（2026-10-13 验证）：
* 实时行情 https://hq.sinajs.cn/list=sh513030
  **必须带 Referer: https://finance.sina.com.cn**，响应为 **GBK**。
  记录形如 var hq_str_sh513030="名称,今开,昨收,最新价,最高,最低,买一,卖一,成交量(股),成交额(元),...,日期,时间,状态";
  共 34 段（含尾部空段），索引 30=日期 31=时间。
* 日K https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_x=/CN_MarketDataService.getKLineData
  ?symbol=sh513030&scale=240&ma=no&datalen=800
  单次最多 1023 根（如 datalen=2000 只回 1023），超过 800 的请求由 datasource 聚合；
  **volume 单位 = 股，必须 /100 转手**。
* 周K 同一接口 scale=1680（1680 分钟 = 7 个交易小时 ≈ 1 周），已完成实机验证。
* 布伦特原油 https://hq.sinajs.cn/list=hf_OIL（带 Referer，GBK），
  字段 0=最新价 4=最高 5=最低 6=时间 7=今开 8=昨收 12=日期 13=名称；
  与新浪外盘日K交叉验证：日K 前一根 close == 昨收（[8]）。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from ..errors import ParseError, ProviderError
from ..models import Bar, Quote, validate_bars
from .base import BaseProvider
from .tencent import (MAX_WEEKLY_BARS, bar_close_time, market_of, market_tz_name, _num)

QUOTE_URL = "https://hq.sinajs.cn/list="
KLINE_URL = "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_x=/CN_MarketDataService.getKLineData"
BRENT_URL = "https://hq.sinajs.cn/list=hf_OIL"
REFERER = {"Referer": "https://finance.sina.com.cn"}

MAX_BATCH = 60          # 与腾讯一致的批量上限（新浪无硬限制，为稳妥起见相同）
MAX_KLINE_BARS = 1023   # 实机：datalen>1023 只返回 1023
DEFAULT_DAILY = 800
DEFAULT_WEEKLY = 400

SCALE_DAILY = 240       # 分钟
SCALE_WEEKLY = 1680     # 分钟（=7 交易小时，实机验证可用）

_Q_RE = re.compile(r'var hq_str_([A-Za-z0-9_]+)="([^"]*)"')
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _jsonp_array(text: str) -> list:
    """新浪 jsonp 包裹：/*<script>...</script>*/ var _x=([...]);。"""
    body = text or ""
    start = body.find("([")
    if start < 0:
        start = body.find("[")
    end = body.rfind("]")
    if start < 0 or end <= start:
        raise ParseError("新浪K线响应中未找到 JSON 数组", provider="sina",
                         detail={"head": body[:200]})
    raw = body[body.find("[", start):end + 1]
    try:
        return json.loads(raw)
    except Exception as exc:
        raise ParseError("新浪K线 JSON 解析失败：%s" % exc, provider="sina",
                         detail={"head": raw[:200]}) from exc


def parse_quote_records(text: str) -> Dict[str, Quote]:
    """解析 hq.sinajs.cn 响应为 {symbol: Quote}。空记录（无效代码）直接跳过。"""
    out: Dict[str, Quote] = {}
    for match in _Q_RE.finditer(text or ""):
        symbol, body = match.group(1), match.group(2)
        if not body.strip():
            continue
        parts = body.split(",")
        if len(parts) < 10:
            continue
        market = market_of(symbol)
        price = _num(parts[3])
        volume_share = _num(parts[8])
        note = ""
        if price is None or price == 0:
            note = "新浪返回最新价为 0/空（当日无成交或停牌），price 置 None"
            price = None
        at = None
        if len(parts) >= 32 and parts[30].strip() and parts[31].strip():
            try:
                at = datetime.strptime("%s %s" % (parts[30].strip(), parts[31].strip()),
                                       "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=ZoneInfo(market_tz_name(market)))
            except ValueError:
                at = None
        if at is None:
            note = (note + "；" if note else "") + "新浪未给出可解析的行情时间"
        out[symbol] = Quote(
            code=symbol, name=parts[0].strip(), price=price, prev_close=_num(parts[2]),
            open=_num(parts[1]), high=_num(parts[4]), low=_num(parts[5]),
            volume=None if volume_share is None else volume_share / 100.0,   # 股 -> 手
            amount=_num(parts[9]), at=at, source="sina", market=market,
            change=None, change_pct=None, note=note)
    return out


def parse_kline_array(rows: list, market: str = "SH") -> List[Bar]:
    """新浪K线行：{day, open, high, low, close, volume(股)} -> Bar(volume 手)。"""
    bars: List[Bar] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        day = str(row.get("day") or "").strip()
        if not _DATE_RE.match(day):
            continue
        o, h, low, c = (_num(row.get("open")), _num(row.get("high")),
                        _num(row.get("low")), _num(row.get("close")))
        vol = _num(row.get("volume"))
        if None in (o, h, low, c):
            continue
        bars.append(Bar(at=bar_close_time(day, market), open=o, high=h, low=low, close=c,
                        volume=0.0 if vol is None else vol / 100.0, amount=None))
    if not bars:
        raise ProviderError("新浪K线无有效行", provider="sina")
    bars.sort(key=lambda b: b.at)
    validate_bars(bars, market_tz_name(market))
    return bars


class SinaProvider(BaseProvider):
    name = "sina"
    categories = ("quote", "kline_daily", "kline_weekly", "brent")

    # ------------------------------------------------------------ 实时行情
    def get_quotes(self, symbols: List[str]) -> Dict[str, Quote]:
        self._guard()
        wanted = [s for s in dict.fromkeys(symbols or []) if s]
        if not wanted:
            return {}
        out: Dict[str, Quote] = {}
        for start in range(0, len(wanted), MAX_BATCH):
            chunk = wanted[start:start + MAX_BATCH]
            url = QUOTE_URL + ",".join(chunk)
            self.last_url = url
            text = self.http.get_text(url, headers=REFERER, encoding="gbk", provider=self.name,
                                      category="quote", timeout=self.cfg.timeout)
            parsed = parse_quote_records(text)
            for symbol in chunk:
                quote = parsed.get(symbol)
                if quote is not None:
                    out[symbol] = quote
        return out

    def get_quote(self, symbol: str) -> Quote:
        quotes = self.get_quotes([symbol])
        quote = quotes.get(symbol)
        if quote is None:
            raise ProviderError("新浪未返回该代码的行情（可能是无效代码）",
                                category="quote", provider=self.name)
        return quote

    # ------------------------------------------------------------ K线
    def get_quotes_history(self, symbol: str, scale: int, bars: int) -> List[Bar]:
        """按 scale（分钟）取K线；bars 上限 1023。"""
        self._guard()
        datalen = max(1, min(int(bars or DEFAULT_DAILY), MAX_KLINE_BARS))
        params = {"symbol": symbol, "scale": str(scale), "ma": "no", "datalen": str(datalen)}
        self.last_url = "%s?symbol=%s&scale=%s&datalen=%s" % (KLINE_URL, symbol, scale, datalen)
        text = self.http.get_text(KLINE_URL, params=params, provider=self.name,
                                  category="kline", timeout=self.cfg.timeout)
        rows = _jsonp_array(text)
        return parse_kline_array(rows, market_of(symbol))

    def get_daily_bars(self, symbol: str, bars: int = DEFAULT_DAILY) -> List[Bar]:
        return self.get_quotes_history(symbol, SCALE_DAILY, bars)

    def get_weekly_bars(self, symbol: str, bars: int = DEFAULT_WEEKLY) -> List[Bar]:
        return self.get_quotes_history(symbol, SCALE_WEEKLY, bars)

    # ------------------------------------------------------------ 布伦特原油
    def get_brent_oil(self) -> dict:
        """{"price","prev_close","at","name","source"}；不可得字段为 None。"""
        self._guard()
        self.last_url = BRENT_URL
        text = self.http.get_text(BRENT_URL, headers=REFERER, encoding="gbk",
                                  provider=self.name, category="macro", timeout=self.cfg.timeout)
        match = _Q_RE.search(text or "")
        parts = match.group(2).split(",") if match else []
        if len(parts) < 13:
            raise ProviderError("新浪布伦特原油响应为空或字段不足", category="macro",
                                provider=self.name, detail={"head": (text or "")[:120]})
        price = _num(parts[0])
        prev_close = _num(parts[8])
        at = None
        try:
            at = datetime.strptime("%s %s" % (parts[12].strip(), parts[6].strip()),
                                   "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo("Asia/Shanghai"))
        except ValueError:
            at = None
        note = ""
        if price is None:
            note = "新浪 hf_OIL 最新价为空"
        if prev_close is None:
            note = (note + "；" if note else "") + "新浪 hf_OIL 昨收为空"
        if at is None:
            note = (note + "；" if note else "") + "新浪 hf_OIL 未给出可解析时间"
        return {"price": price, "prev_close": prev_close, "at": at,
                "name": (parts[13].strip() if len(parts) > 13 and parts[13].strip() else "布伦特原油"),
                "source": "sina", "note": note}
