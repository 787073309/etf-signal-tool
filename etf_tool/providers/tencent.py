# -*- coding: utf-8 -*-
"""腾讯数据源 provider（A股/ETF/指数实时行情主源 + 日/周K主源）。

实机口径（见 docs/probe-findings.md，2026-10-13 验证）：
* 实时行情 https://qt.gtimg.cn/q=sh513030,sh000001 —— GBK 编码，记录以 '~' 分隔。
  字段索引：1=名称 3=最新价 4=昨收 5=今开 6=成交量(手) 30=时间 31=涨跌 32=涨跌幅
  33=最高 34=最低 35='价格/成交量(手)/成交额(元)'。
  时间格式随市场不同：A股 yyyyMMddHHmmss、美股 'yyyy-MM-dd HH:mm:ss'、港股 'yyyy/MM/dd HH:mm:ss'。
* 日K https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh513030,day,,,800,qfq
  返回 data.<sym>.qfqday（无前复权数据时键名为 day），单次上限约 800 根。
  行格式 [date, open, close, high, low, volume] —— 顺序是 开、收、高、低；volume 单位 = 手。
* 周K 同上 param=sh513030,week,,,400,qfq → 键 qfqweek/week。

禁止假成功：任一字段缺失即 None（不填 0），并在 note 说明。
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from ..errors import ParseError, ProviderError
from ..models import Bar, Quote, validate_bars
from .base import BaseProvider

QUOTE_URL = "https://qt.gtimg.cn/q="
KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
MAX_BATCH = 60          # 契约：实时行情批量 <= 60
MAX_DAILY_BARS = 800    # 腾讯单次上限
MAX_WEEKLY_BARS = 400

_RECORD_RE = re.compile(r'v_([A-Za-z0-9_]+)="([^"]*)"')

_MARKET_BY_PREFIX = {"sh": "SH", "sz": "SZ", "hk": "HK", "us": "US"}
_TZ_BY_MARKET = {"SH": "Asia/Shanghai", "SZ": "Asia/Shanghai",
                 "HK": "Asia/Hong_Kong", "US": "America/New_York"}
_CLOSE_HOUR = {"Asia/Shanghai": 15, "Asia/Hong_Kong": 16, "America/New_York": 16}
_TIME_FORMATS = ("%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S")


# ---------------------------------------------------------------- 公共小工具
def market_of(symbol: str) -> str:
    """由 symbol 前缀判断市场：sh->SH / sz->SZ / hk->HK / us->US / 纯数字->按首位猜。"""
    s = (symbol or "").strip()
    if len(s) > 2 and s[:2].lower() in _MARKET_BY_PREFIX:
        return _MARKET_BY_PREFIX[s[:2].lower()]
    if s.isdigit() and len(s) == 6:
        if s[0] == "5":
            return "SH"
        if s[0] in "013":
            return "SZ"
    return ""


def market_tz_name(market: str) -> str:
    return _TZ_BY_MARKET.get(market, "Asia/Shanghai")


def bar_close_time(day: str, market: str = "SH") -> datetime:
    """K线时间 = 该交易日收盘时刻（带时区）。"""
    d = date.fromisoformat(str(day))
    tz = ZoneInfo(market_tz_name(market))
    return datetime(d.year, d.month, d.day, _CLOSE_HOUR.get(tz.key, 15), 0, 0, tzinfo=tz)


def _num(value) -> Optional[float]:
    """宽松数值解析：空串/None/非数字 -> None（绝不返回 0 冒充）。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text or text in {"-", "--", "null", "None"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_time(raw: str, market: str) -> Optional[datetime]:
    text = (raw or "").strip()
    if not text:
        return None
    tz = ZoneInfo(market_tz_name(market))
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=tz)
        except ValueError:
            continue
    return None


def _field(parts: List[str], index: int) -> str:
    return parts[index] if len(parts) > index else ""


def _row_to_bar(row, market: str) -> Optional[Bar]:
    """腾讯 K线行：[date, open, close, high, low, volume, ...]（注意开收高低顺序）。"""
    if not isinstance(row, (list, tuple)) or len(row) < 6:
        return None
    day = str(row[0]).strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
        return None
    o, c, h, low = _num(row[1]), _num(row[2]), _num(row[3]), _num(row[4])
    vol = _num(row[5])
    if None in (o, c, h, low):
        return None
    return Bar(at=bar_close_time(day, market), open=o, high=h, low=low, close=c,
               volume=0.0 if vol is None else vol, amount=None)


def parse_quote_records(text: str) -> Dict[str, Quote]:
    """把 qt.gtimg.cn 的原始响应解析为 {symbol: Quote}（供单测与 datasource 复用）。"""
    out: Dict[str, Quote] = {}
    for match in _RECORD_RE.finditer(text or ""):
        symbol, body = match.group(1), match.group(2)
        if symbol.startswith("pv_none") or not body:
            continue
        parts = body.split("~")
        if len(parts) < 10:
            continue
        market = market_of(symbol)
        price = _num(_field(parts, 3))
        prev_close = _num(_field(parts, 4))
        volume = _num(_field(parts, 6))
        amount = None
        combo = _field(parts, 35).split("/")
        if len(combo) >= 3:
            amount = _num(combo[2])
        if amount is None:
            fallback = _num(_field(parts, 37))
            amount = None if fallback is None else fallback * 10000.0   # 万元 -> 元
        note = ""
        if price is None or price == 0:
            note = "腾讯返回最新价为空或 0（可能停牌/无成交），price 置 None"
            price = None
        change = _num(_field(parts, 31))
        change_pct = _num(_field(parts, 32))
        at = _parse_time(_field(parts, 30), market)
        if at is None:
            note = (note + "；" if note else "") + "腾讯未给出可解析的行情时间"
        out[symbol] = Quote(code=symbol, name=_field(parts, 1).strip(), price=price,
                            prev_close=prev_close, change=change, change_pct=change_pct,
                            open=_num(_field(parts, 5)), high=_num(_field(parts, 33)),
                            low=_num(_field(parts, 34)), volume=volume, amount=amount,
                            at=at, source="tencent", market=market, note=note)
    return out


def parse_kline_payload(payload: dict, symbol: str, period: str = "day") -> List[Bar]:
    """解析 fqkline 响应。period: 'day'|'week'；优先 qfq 复权键，退回不复权键。"""
    data = (payload or {}).get("data") or {}
    node = data.get(symbol)
    if node is None:
        raise ProviderError("腾讯K线响应缺少 data.%s（可能是无效代码）" % symbol,
                            provider="tencent", detail={"code": (payload or {}).get("code")})
    keys = ("qfq" + period, period) if period == "day" else ("qfqweek", "week")
    rows = None
    for key in keys:
        candidate = node.get(key)
        if isinstance(candidate, list):
            rows = candidate
            break
    if rows is None:
        raise ProviderError("腾讯K线响应缺少 %s 键（keys=%s）" % ("/".join(keys), sorted(node)),
                            provider="tencent")
    market = market_of(symbol)
    bars: List[Bar] = []
    for row in rows:
        bar = _row_to_bar(row, market)
        if bar is not None:
            bars.append(bar)
    if not bars:
        raise ProviderError("腾讯K线响应无有效行", provider="tencent", detail={"symbol": symbol})
    bars.sort(key=lambda b: b.at)
    validate_bars(bars, market_tz_name(market))
    return bars


class TencentProvider(BaseProvider):
    name = "tencent"
    categories = ("quote", "kline_daily", "kline_weekly")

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
            text = self.http.get_text(url, encoding="gbk", provider=self.name,
                                      category="quote", timeout=self.cfg.timeout)
            try:
                parsed = parse_quote_records(text)
            except Exception as exc:      # pragma: no cover - 解析函数本身不抛业务异常
                raise ParseError("腾讯行情解析失败：%s" % exc, category="quote",
                                 provider=self.name, url=url) from exc
            for symbol in chunk:
                quote = parsed.get(symbol)
                if quote is not None:
                    out[symbol] = quote
        return out

    def get_quote(self, symbol: str) -> Quote:
        quotes = self.get_quotes([symbol])
        quote = quotes.get(symbol)
        if quote is None:
            raise ProviderError("腾讯未返回该代码的行情（可能是无效代码或已停牌）",
                                category="quote", provider=self.name)
        return quote

    # ------------------------------------------------------------ K线
    def get_daily_bars(self, symbol: str, bars: int = 800) -> List[Bar]:
        return self._kline(symbol, "day", bars, MAX_DAILY_BARS)

    def get_weekly_bars(self, symbol: str, bars: int = 400) -> List[Bar]:
        return self._kline(symbol, "week", bars, MAX_WEEKLY_BARS)

    def _kline(self, symbol: str, period: str, bars: int, cap: int) -> List[Bar]:
        self._guard()
        want = max(1, min(int(bars or cap), cap))
        param = "%s,%s,,,%d,qfq" % (symbol, period, want)
        self.last_url = "%s?param=%s" % (KLINE_URL, param)
        payload = self.http.get_json(KLINE_URL, params={"param": param}, provider=self.name,
                                     category="kline_" + ("weekly" if period == "week" else "daily"),
                                     timeout=self.cfg.timeout)
        out = parse_kline_payload(payload, symbol, period)
        return out[-want:] if len(out) > want else out
