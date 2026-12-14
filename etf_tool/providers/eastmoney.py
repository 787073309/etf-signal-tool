# -*- coding: utf-8 -*-
"""东方财富 provider（ETF 全市场清单 / 批量行情 / 日周K备源 / 基金档案 / 场外净值）。

实机口径（2026-10-13 验证）：
* clist 全市场 ETF：https://push2.eastmoney.com/api/qt/clist/get
  fs=b:MK0021,b:MK0022,b:MK0023,b:MK0024（ETF 四个板块），total=1636。
  单页最多 100 行（pz>=100 也只回 100），必须翻页；字段
  f12 代码 f13 市场(0=SZ,1=SH) f14 名称 f2 最新价 f3 涨跌幅 f5 成交量(手) f6 成交额(元)
  f21 流通市值(元) f26 **上市日期** f124 数据时间(epoch 秒)。
  f26 口径已交叉验证：159307->2024-04-25、159545->2024-04-15（与深交所 ssrq 完全一致），
  512890->2019-01-18 为**上市日**（成立日为 2018-12-19），故 f26 只能当上市日期用，
  不得当成立日期（成立日期取 fundf10 档案）。
* 行情：push2.eastmoney.com/api/qt/ulist.np/get?secids=1.513030,0.159307&fltt=2
  一次可批量取多只；**fltt=2 时数值已是原始量纲（无需 /100）**；
  secid 前缀 1=沪 0=深 2=中证指数（如 2.932000 中证2000、2.930050 中证A50）。
* K线备源：push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.513030&klt=101&fqt=1&lmt=800
  klt 101=日 102=周；fqt 0=不复权 1=前复权；klines 行 =
  date,open,close,high,low,volume(手),amount(元),振幅%,涨跌幅%,涨跌额,换手%。
* 基金档案：https://fundf10.eastmoney.com/jbgk_<code>.html（HTML，需去标签后取字段）
* 场外净值：https://fund.eastmoney.com/pingzhongdata/<code>.js 中 var Data_netWorthTrend = [...]
* 基金类型表：https://fund.eastmoney.com/js/fundcode_search.js -> var arr = [[代码,拼音,名称,类型,全拼],...]

注意：部分东方财富接口返回的文件带 UTF-8 BOM，统一用 utf-8-sig 解码。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from ..errors import ParseError, ProviderError
from ..models import Bar, Quote, validate_bars
from .base import BaseProvider
from .tencent import (MAX_WEEKLY_BARS, bar_close_time, market_of, market_tz_name, _num)

CLIST_URL = "https://push2.eastmoney.com/api/qt/clist/get"
ULIST_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
PROFILE_URL = "https://fundf10.eastmoney.com/jbgk_%s.html"
NAV_URL = "https://fund.eastmoney.com/pingzhongdata/%s.js"
FUNDCODE_URL = "https://fund.eastmoney.com/js/fundcode_search.js"

ETF_FS = "b:MK0021,b:MK0022,b:MK0023,b:MK0024"
CLIST_FIELDS = "f12,f13,f14,f2,f3,f5,f6,f21,f26,f124"
QUOTE_FIELDS = "f2,f3,f4,f5,f6,f12,f13,f14,f15,f16,f17,f18,f124"
KLINE_FIELDS1 = "f1,f2,f3,f4,f5,f6"
KLINE_FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"

PAGE_SIZE = 100            # 实机：pz>100 仍只返回 100 行
MAX_KLINE_BARS = 800       # 单次 lmt 上限（实测 800 可用）
KLT_DAILY = "101"
KLT_WEEKLY = "102"
CN_TZ = ZoneInfo("Asia/Shanghai")

_LISTING_VERIFIED = {      # 记忆化：f26 与深交所 ssrq 交叉验证过的代码
    "159307": "2024-04-25",
    "159545": "2024-04-15",
}


def secid_of(symbol: str) -> str:
    """sh513030 -> 1.513030 ; sz159307 -> 0.159307 ; sz932000 -> 2.932000。"""
    s = str(symbol or "").strip()
    if not s:
        raise ProviderError("空的证券代码", provider="eastmoney")
    if re.match(r"^\d+\.[A-Za-z0-9]+$", s):
        return s
    prefix, code = "", s
    if len(s) > 2 and s[:2].lower() in ("sh", "sz", "bj", "hk", "us"):
        prefix, code = s[:2].lower(), s[2:]
    if code.startswith("93"):          # 中证指数
        return "2." + code
    if prefix == "sh":
        return "1." + code
    if prefix == "sz":
        return "0." + code
    if code.isdigit() and len(code) == 6:
        if code[0] in "56":
            return "1." + code
        if code[0] in "013":
            return "0." + code
    return "0." + code


def symbol_from_secid(secid: str) -> str:
    market, _, code = str(secid).partition(".")
    return ("sh" if market == "1" else "sz" if market == "0" else "sz" if market == "2" else "") + code


def _epoch_to_iso(value, tz=CN_TZ) -> Optional[str]:
    epoch = _num(value)
    if epoch is None or epoch <= 0:
        return None
    try:
        return datetime.fromtimestamp(epoch, tz=tz).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _date8_to_iso(value) -> Optional[str]:
    """f26 形如 20240425 -> 2024-04-25；不可解析返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if len(text) != 8 or not text.isdigit():
        return None
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:8])).isoformat()
    except ValueError:
        return None


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "")).strip()


def strip_html(html: str) -> str:
    """去标签 + 空白归一（档案页字段以文本形式出现，必须先去标签）。"""
    text = re.sub(r"<script[\s\S]*?</script>", " ", html or "", flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&")
    return re.sub(r"\s+", " ", text)


def parse_fund_profile(html: str, code: str) -> dict:
    """从 fundf10 基金档案页解析字段；解析不到的字段为 None（禁止假成功）。"""
    text = strip_html(html)
    notes: List[str] = []

    def grab(pattern: str, group: int = 1) -> Optional[str]:
        m = re.search(pattern, text)
        if not m:
            return None
        value = clean_text(m.group(group))
        return value or None

    full_name = grab(r"基金全称\s*[:：=]?\s*([^=]{2,60}?)\s*基金简称", 1)
    short_name = grab(r"基金简称\s*[:：=]?\s*([^=]{2,40}?)\s*基金代码", 1)
    fund_type = grab(r"基金类型\s*[:：=]?\s*([^\s=]{1,24})")
    tracking = grab(r"跟踪标的\s*[:：=]?\s*([^\s=]{1,40})")
    company = grab(r"基金管理人\s*[:：=]?\s*([^\s=]{2,40})")
    nav_now = grab(r"单位净值（[^）]*）\s*[:：=]?\s*([\d.]+)")
    net_asset = grab(r"净资产规模\s*[:：=]?\s*([\d.]+)\s*亿元")

    if fund_type is None and tracking is None and company is None:
        raise ProviderError("基金档案页未解析出任何字段（可能是无效代码或页面改版）",
                            category="profile", provider="eastmoney",
                            detail={"code": code, "head": text[:160]})

    # 成立日期：优先「成立日期/规模 2018年12月19日 / 6.836亿份」，退化到「成立日期：2018-12-19」
    establish_date = None
    for pattern in (r"成立日期\s*/?\s*规模\s*[:：=]?\s*(\d{4})[年\-/](\d{1,2})[月\-/](\d{1,2})",
                    r"成立日期\s*[:：=]?\s*(\d{4})[年\-/](\d{1,2})[月\-/](\d{1,2})"):
        m = re.search(pattern, text)
        if not m:
            continue
        try:
            establish_date = date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            notes.append("成立日期解析到的年月日不合法（%s）" % m.group(0))
            establish_date = None
        break
    if establish_date is None:
        notes.append("基金档案页未解析出成立日期")

    # 成立规模（沿用官网原文单位，见 inception_scale_unit）
    scale, unit = None, ""
    m2 = re.search(r"成立日期\s*/?\s*规模\s*[:：=]?\s*[^\s]{6,20}\s*/\s*([\d.]+)\s*(亿份|亿元|万份|万元)", text)
    if m2:
        scale, unit = _num(m2.group(1)), m2.group(2)
    if scale is None:
        notes.append("基金档案页未解析出成立规模")

    return {
        "code": code,
        "name": short_name or full_name or "",
        "full_name": full_name or "",
        "fund_type": fund_type or "",
        "tracking_index": tracking or "",
        "company": company or "",
        "establish_date": establish_date,
        "inception_scale": scale,          # 数值沿用官网原文单位，见 inception_scale_unit
        "inception_scale_unit": unit or "",
        "net_asset_scale": _num(net_asset) if net_asset else None,   # 亿元
        "net_asset_scale_unit": "亿元" if net_asset else "",
        "unit_nav_onsite": _num(nav_now) if nav_now else None,
        "note": "；".join(notes),
        "source": "eastmoney",
    }


def parse_nav_js(text: str, code: str) -> dict:
    """解析 pingzhongdata 的 Data_netWorthTrend，取最后一根净值。"""
    m = re.search(r"var\s+Data_netWorthTrend\s*=\s*(\[.*?\])\s*;", text or "", re.S)
    if not m:
        return {"nav": None, "nav_date": None, "source": "eastmoney", "code": code,
                "note": "pingzhongdata 中未找到 Data_netWorthTrend（该代码可能无场外净值序列）"}
    try:
        rows = json.loads(m.group(1))
    except Exception as exc:
        raise ParseError("Data_netWorthTrend JSON 解析失败：%s" % exc, category="nav",
                         provider="eastmoney", detail={"code": code}) from exc
    if not rows:
        return {"nav": None, "nav_date": None, "source": "eastmoney", "code": code,
                "note": "Data_netWorthTrend 为空数组"}
    last = rows[-1]
    nav = _num(last.get("y"))
    nav_date = None
    epoch = _num(last.get("x"))
    if epoch is not None and epoch > 0:
        try:
            nav_date = datetime.fromtimestamp(epoch / 1000.0, tz=CN_TZ).date().isoformat()
        except (OverflowError, OSError, ValueError):
            nav_date = None
    note = "" if (nav is not None and nav_date) else "净值或净值日期缺失"
    return {"nav": nav, "nav_date": nav_date, "source": "eastmoney", "code": code,
            "note": note}


class EastmoneyProvider(BaseProvider):
    name = "eastmoney"
    categories = ("quote", "kline_daily", "kline_weekly", "universe", "profile", "nav", "fund_type")

    # ------------------------------------------------------------ 实时行情
    def get_quotes(self, symbols: List[str]) -> Dict[str, Quote]:
        self._guard()
        wanted = [s for s in dict.fromkeys(symbols or []) if s]
        if not wanted:
            return {}
        out: Dict[str, Quote] = {}
        for start in range(0, len(wanted), 50):
            chunk = wanted[start:start + 50]
            secids = ",".join(secid_of(s) for s in chunk)
            self.last_url = "%s?secids=%s" % (ULIST_URL, secids)
            payload = self.http.get_json(ULIST_URL, params={
                "secids": secids, "fltt": "2", "invt": "2", "fields": QUOTE_FIELDS},
                provider=self.name, category="quote", timeout=self.cfg.timeout)
            data = (payload or {}).get("data") or {}
            rows = data.get("diff") or []
            if isinstance(rows, dict):        # 个别接口返回 {"0": {...}} 结构
                rows = list(rows.values())
            by_code = {}
            for row in rows:
                if isinstance(row, dict) and row.get("f12"):
                    by_code[str(row["f12"])] = row
            for symbol in chunk:
                row = by_code.get(str(symbol)[-6:])
                if row is None:
                    continue
                out[symbol] = self._row_to_quote(row, symbol)
        return out

    def get_quote(self, symbol: str) -> Quote:
        quotes = self.get_quotes([symbol])
        quote = quotes.get(symbol)
        if quote is None:
            raise ProviderError("东方财富未返回该代码的行情（data=null，可能是无效代码）",
                                category="quote", provider=self.name)
        return quote

    @staticmethod
    def _row_to_quote(row: dict, symbol: str) -> Quote:
        price = _num(row.get("f2"))
        note = ""
        if price is None or price == 0:
            note = "东方财富返回最新价为 0/-（可能停牌），price 置 None"
            price = None
        market = "SH" if row.get("f13") == 1 else ("SZ" if row.get("f13") == 0 else
                                                   market_of(symbol))
        return Quote(code=symbol, name=str(row.get("f14") or "").strip(), price=price,
                     prev_close=_num(row.get("f18")), change=_num(row.get("f4")),
                     change_pct=_num(row.get("f3")), open=_num(row.get("f17")),
                     high=_num(row.get("f15")), low=_num(row.get("f16")),
                     volume=_num(row.get("f5")), amount=_num(row.get("f6")),
                     at=(datetime.fromtimestamp(_num(row.get("f124")), tz=CN_TZ)
                         if _num(row.get("f124")) else None),
                     source="eastmoney", market=market, note=note)

    # ------------------------------------------------------------ K线
    def get_daily_bars(self, symbol: str, bars: int = 800) -> List[Bar]:
        return self._kline(symbol, KLT_DAILY, bars)

    def get_weekly_bars(self, symbol: str, bars: int = 400) -> List[Bar]:
        return self._kline(symbol, KLT_WEEKLY, bars)

    def _kline_once(self, secid: str, klt: str, bars: int, end: str = "20500101",
                    fqt: str = "1") -> List[Bar]:
        params = {"secid": secid, "klt": klt, "fqt": fqt, "lmt": str(min(bars, MAX_KLINE_BARS)),
                  "end": end, "fields1": KLINE_FIELDS1, "fields2": KLINE_FIELDS2}
        self.last_url = "%s?secid=%s&klt=%s&lmt=%s&end=%s" % (KLINE_URL, secid, klt, params["lmt"], end)
        payload = self.http.get_json(KLINE_URL, params=params, provider=self.name,
                                     category="kline_" + ("weekly" if klt == KLT_WEEKLY else "daily"),
                                     timeout=self.cfg.timeout)
        data = (payload or {}).get("data") or {}
        rows = data.get("klines") or []
        if not rows:
            raise ProviderError("东方财富K线返回空（data=null 或 klines 为空）",
                                provider=self.name, detail={"secid": secid, "klt": klt})
        symbol = symbol_from_secid(secid)
        market = market_of(symbol)
        bars_out: List[Bar] = []
        for row in rows:
            parts = str(row).split(",")
            if len(parts) < 6:
                continue
            day = parts[0].strip()
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
                continue
            o, c, h, low = (_num(parts[1]), _num(parts[2]), _num(parts[3]), _num(parts[4]))
            vol, amount = _num(parts[5]), (_num(parts[6]) if len(parts) > 6 else None)
            if None in (o, c, h, low):
                continue
            bars_out.append(Bar(at=bar_close_time(day, market), open=o, high=h, low=low,
                                close=c, volume=0.0 if vol is None else vol, amount=amount))
        if not bars_out:
            raise ProviderError("东方财富K线无有效行", provider=self.name,
                                detail={"secid": secid})
        bars_out.sort(key=lambda b: b.at)
        validate_bars(bars_out, market_tz_name(market))
        return bars_out

    def _kline(self, symbol: str, klt: str, bars: int) -> List[Bar]:
        """必要时用 end 参数向前翻页，凑够 bars 根（单次上限 800）。"""
        self._guard()
        secid = secid_of(symbol)
        want = max(1, int(bars or MAX_KLINE_BARS))
        collected: List[Bar] = []
        end = "20500101"
        for _ in range(6):
            need = want - len(collected)
            chunk = self._kline_once(secid, klt, min(need, MAX_KLINE_BARS), end=end)
            collected = chunk + collected
            collected.sort(key=lambda b: b.at)
            if len(collected) >= want or len(chunk) < min(need, MAX_KLINE_BARS):
                break
            end = (chunk[0].at.astimezone(CN_TZ).date() - timedelta(days=1)).strftime("%Y%m%d")
            if int(end) <= 19900101:
                break
        # 去重（翻页边界可能重叠）
        seen, unique = set(), []
        for bar in collected:
            if bar.at in seen:
                continue
            seen.add(bar.at)
            unique.append(bar)
        return unique[-want:]

    # ------------------------------------------------------------ ETF 全市场
    def get_etf_universe(self) -> List[dict]:
        """全市场 ETF 清单（合同字段 + secid/float_market_cap 两个内部扩展键）。"""
        self._guard()
        rows: List[dict] = []
        total: Optional[int] = None
        pn = 1
        while pn <= 200:
            params = {"pn": str(pn), "pz": str(PAGE_SIZE), "po": "1", "np": "1",
                      "fltt": "2", "invt": "2", "fid": "f6", "fs": ETF_FS,
                      "fields": CLIST_FIELDS}
            self.last_url = "%s?pn=%d&pz=%d&fs=%s" % (CLIST_URL, pn, PAGE_SIZE, ETF_FS)
            payload = self.http.get_json(CLIST_URL, params=params, provider=self.name,
                                         category="universe", timeout=self.cfg.timeout)
            data = (payload or {}).get("data") or {}
            diff = data.get("diff") or []
            if isinstance(diff, dict):
                diff = list(diff.values())
            if total is None:
                total = int(_num(data.get("total")) or 0)
            if not diff:
                break
            for row in diff:
                code = str(row.get("f12") or "").strip()
                if not code:
                    continue
                market = "SH" if row.get("f13") == 1 else ("SZ" if row.get("f13") == 0 else "")
                rows.append({
                    "code": code,
                    "name": str(row.get("f14") or "").strip(),
                    "market": market,
                    "price": _num(row.get("f2")),
                    "change_pct": _num(row.get("f3")),
                    "volume": _num(row.get("f5")),          # 手
                    "amount": _num(row.get("f6")),          # 元
                    "listing_date": _date8_to_iso(row.get("f26")),
                    "data_time": _epoch_to_iso(row.get("f124")),
                    "secid": "1.%s" % code if market == "SH" else "0.%s" % code,
                    "float_market_cap": _num(row.get("f21")),
                })
            if len(diff) < PAGE_SIZE:
                break
            if total and len(rows) >= total:
                break
            pn += 1
        if not rows:
            raise ProviderError("东方财富 clist 未返回任何 ETF（data=null）",
                                category="universe", provider=self.name)
        return rows

    # ------------------------------------------------------------ 基金类型表
    def get_fund_type_map(self) -> Dict[str, str]:
        self._guard()
        self.last_url = FUNDCODE_URL
        text = self.http.get_text(FUNDCODE_URL, encoding="utf-8-sig", provider=self.name,
                                  category="fund_type", timeout=max(self.cfg.timeout, 30.0))
        m = re.search(r"\[\[.*\]\]", text or "", re.S)
        if not m:
            raise ParseError("fundcode_search.js 未找到 arr 数组", category="fund_type",
                             provider=self.name, detail={"head": (text or "")[:160]})
        try:
            arr = json.loads(m.group(0))
        except Exception as exc:
            raise ParseError("fundcode_search.js JSON 解析失败：%s" % exc, category="fund_type",
                             provider=self.name) from exc
        out: Dict[str, str] = {}
        for row in arr:
            if isinstance(row, list) and len(row) >= 4 and row[0]:
                out[str(row[0])] = str(row[3] or "")
        if not out:
            raise ProviderError("fundcode_search.js 解析结果为空", category="fund_type",
                                provider=self.name)
        return out

    # ------------------------------------------------------------ 基金档案
    def get_fund_profile(self, code: str) -> dict:
        self._guard()
        url = PROFILE_URL % code
        self.last_url = url
        html = self.http.get_text(url, encoding="utf-8", provider=self.name,
                                  category="profile", timeout=self.cfg.timeout)
        profile = parse_fund_profile(html, code)
        profile["url"] = url
        return profile

    # ------------------------------------------------------------ 场外净值
    def get_fund_nav(self, code: str) -> dict:
        self._guard()
        url = NAV_URL % code
        self.last_url = url
        text = self.http.get_text(url, encoding="utf-8-sig", provider=self.name,
                                  category="nav", timeout=max(self.cfg.timeout, 20.0))
        result = parse_nav_js(text, code)
        result["url"] = url
        return result
