# -*- coding: utf-8 -*-
"""多源编排层：provider chain + 陈旧检测 + 磁盘缓存 + SourceStatus。

硬要求（docs/api-contract.md 第 2 节）：
* get_*_bars 全源失败必须抛 AllProvidersFailedError；
* 行情/K线时间戳距 as_of 超过 config.data.max_stale_trading_days 个交易日 → StaleDataError 并切备源；
* 每次 provider 尝试都写 SourceStatus（类别/源/耗时/命中/失败原因/数据时间）；
* 批接口允许部分失败：返回成功部分，失败项记入 SourceStatus。

禁止假成功：取不到的字段一律 None + note，绝不填 0 或空串（沪市上市日期是典型例子）。

本模块相对冻结契约的**新增**（不改任何既有签名，见交付报告）：
* __init__ 支持 registry 注入（契约已列）；
* get_daily_bars/get_weekly_bars 的返回值与签名严格按契约，但内部带缓存（cache.py）；
* 另有几个便捷方法（http_request_count / attach / chain_names / set_provider_available /
  register_listing_date），供 GUI 与故障注入使用，不替代任何契约方法。
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import cache as cache_mod
from .config import DEFAULT, AppConfig
from .errors import (AllProvidersFailedError, DataInsufficientError, EtfToolError,
                     ProviderError, StaleDataError)
from .http_client import HttpClient
from .models import Bar, FundProfile, Quote, SourceAttempt
from .providers.base import BaseProvider, ProviderRegistry
from .providers.eastmoney import EastmoneyProvider
from .providers.nyfed import NyfedProvider
from .providers.polymarket import PolymarketProvider, parse_market
from .providers.sina import SinaProvider
from .providers.szse import SzseProvider
from .providers.tencent import TencentProvider, market_of, market_tz_name
from .providers.yahoo import YahooProvider
from .source_status import SourceStatus

ADJUST = "qfq"

#: 上市日期口径说明（2026-10-13 实测修订，证据见 docs/probe-findings.md 第 6 节）
#: 任务书初始笔记曾写「沪市无可靠免费源」，但本次用 5 只沪市老 ETF 交叉验证：
#: 东财 clist 的 f26 与公开公认上市日**完全一致**
#:   （510050→2005-02-23、510300→2012-05-28、518880→2013-07-29、
#:     513030→2014-09-05、512890→2019-01-18），深市亦与深交所 ssrq 一致
#:   （159307→2024-04-25、159545→2024-04-15、159915→2011-12-09）。
#: 因此沪市改为使用 f26，并**明确标注来源与"已交叉验证"状态**，不再返回空值。
#: 若某代码确实无值，仍返回 None + 具体原因（禁止用发行日/成立日冒充）。
SH_LISTING_SOURCE = "东方财富 ETF 列表字段 f26（场内上市日，2026-10-13 与 5 只沪市老ETF公开上市日交叉验证一致）"
SH_LISTING_NOTE = ""
SH_LISTING_NOTE_MISSING = ("东方财富 ETF 列表 f26 未给出该沪市代码的上市日期；"
                           "深交所 ShowReport 只覆盖深市，故留空（不用发行日/成立日冒充）")

_FALLBACK_NOTES = {
    "^IRX": "回退来源为 13 周美国国库券收益率（^IRX），期限口径与目标不同，仅供参考",
    "^FVX": "回退来源为 5 年期美债收益率（^FVX），期限口径与目标不同，仅供参考",
    "^TNX": "回退来源为 10 年期美债收益率（^TNX），期限口径与目标不同，仅供参考",
    "^TYX": "回退来源为 30 年期美债收益率（^TYX），期限口径与目标不同，仅供参考",
}

#: 30 年期美债的取数说明（写进 note，避免与现券口径混淆）
UST30Y_NOTE = ("30年期美债收益率（^TYX，穆迪/雅虎口径的 30 年期美国国债现券收益率）；"
               "主源 ^TYX 不可用时回退 ^TNX（10 年期），届时期限口径不同，仅供参考")

US_INDEX_NAMES = {"usIXIC": "纳斯达克综合指数", "usINX": "标普500指数", "usDJI": "道琼斯工业指数"}


class _Hit:
    """provider chain 的一次命中：值 + 提供数据的 provider。"""

    __slots__ = ("value", "provider")

    def __init__(self, value, provider: Optional[BaseProvider]):
        self.value = value
        self.provider = provider

    @property
    def source(self) -> str:
        return self.provider.name if self.provider else ""


class DataSource:
    def __init__(self, cfg: AppConfig = DEFAULT, status: Optional[SourceStatus] = None,
                 registry: Optional[ProviderRegistry] = None):
        self.cfg = cfg or DEFAULT
        self.status = status if status is not None else SourceStatus()
        self.http = HttpClient(self.cfg.data)
        self.registry = registry if registry is not None else self._default_registry()
        self._szse_listing: Optional[Dict[str, str]] = None
        self._em_listing: Optional[Dict[str, str]] = None
        self._fund_type_map: Optional[Dict[str, str]] = None
        self._listing_overrides: Dict[str, Tuple[str, str]] = {}

    # ------------------------------------------------------------ 装配
    def _default_registry(self) -> ProviderRegistry:
        reg = ProviderRegistry()
        tencent = TencentProvider(self.cfg.data, self.http)
        sina = SinaProvider(self.cfg.data, self.http)
        eastmoney = EastmoneyProvider(self.cfg.data, self.http)
        yahoo = YahooProvider(self.cfg.data, self.http)
        nyfed = NyfedProvider(self.cfg.data, self.http)
        szse = SzseProvider(self.cfg.data, self.http)
        polymarket = PolymarketProvider(self.cfg.data, self.http)

        for category in ("quote", "kline_daily", "kline_weekly"):
            reg.register(category, tencent, primary=True)
            reg.register(category, sina)
            reg.register(category, eastmoney)
        reg.register("profile", eastmoney)
        reg.register("nav", eastmoney)
        reg.register("fund_type", eastmoney)
        reg.register("listing_date", szse, primary=True)
        reg.register("listing_date", eastmoney)
        reg.register("effr", nyfed)
        reg.register("brent", sina)
        for symbol in ("^VIX", "2YY=F", "^FVX", "^TNX", "^IRX", "^TYX"):
            reg.register("macro_chart:" + symbol, yahoo)
        reg.register("prediction", polymarket)
        return reg

    def chain_names(self, category: str) -> List[str]:
        return [p.name for p in self.registry.chain(category)]

    def provider(self, name: str) -> Optional[BaseProvider]:
        for category in self.registry.categories():
            for p in self.registry.chain(category):
                if p.name == name:
                    return p
        return None

    def set_provider_available(self, name: str, available: bool, reason: str = "") -> bool:
        """故障注入辅助：把某个 provider 批量置为可用/不可用。"""
        hit = False
        seen = set()
        for category in self.registry.categories():
            for p in self.registry.chain(category):
                if p.name != name or id(p) in seen:
                    continue
                seen.add(id(p))
                p.set_available() if available else p.set_unavailable(reason or "injected failure")
                hit = True
        return hit

    def register_listing_date(self, code: str, value: Optional[str], source: str,
                              note: str = "") -> None:
        """登记外部已核实的上市日期（例如全市场扫描时由深交所/东财交叉确认的结果）。

        仅作为优先取值，不改变任何抓取逻辑；未登记的代码仍走 provider chain。
        """
        self._listing_overrides[str(code)] = (value, source, note)

    @property
    def http_request_count(self) -> int:
        return getattr(self.http, "request_count", 0)

    # ------------------------------------------------------------ 公共工具
    def get_market(self, symbol: str) -> str:
        return market_of(symbol)

    def _market_tz(self, symbol: str = "sh000001"):
        return ZoneInfo(market_tz_name(market_of(symbol) or "SH"))

    @staticmethod
    def trading_days_late(at: Optional[datetime], as_of: datetime, tz: ZoneInfo) -> Optional[int]:
        """数据时间距 as_of 相隔的交易日数（周末不计；同一天或未来为 0）。"""
        if at is None:
            return None
        d1 = at.astimezone(tz).date()
        d2 = as_of.astimezone(tz).date()
        if d2 <= d1:
            return 0
        days = 0
        cur = d1
        while cur < d2:
            cur += timedelta(days=1)
            if cur.weekday() < 5:
                days += 1
        return days

    def _assert_fresh(self, at: Optional[datetime], category: str, provider: str,
                      as_of: Optional[datetime] = None, symbol: str = "") -> None:
        """陈旧检测：超过 max_stale_trading_days 个交易日即抛 StaleDataError。"""
        if at is None:
            raise StaleDataError("provider 未提供数据时间，无法确认时效",
                                 category=category, provider=provider,
                                 detail={"symbol": symbol})
        tz = self._market_tz(symbol)
        now = as_of or datetime.now(tz)
        late = self.trading_days_late(at, now, tz)
        limit = int(self.cfg.data.max_stale_trading_days)
        if late is not None and late > limit:
            raise StaleDataError(
                "数据时间 %s 距 %s 已过去 %d 个交易日，超过上限 %d" % (
                    at.isoformat(), now.astimezone(tz).isoformat(), late, limit),
                category=category, provider=provider,
                detail={"symbol": symbol, "data_time": at.isoformat(), "late_trading_days": late})

    # ------------------------------------------------------------ chain 执行器
    def _run_chain(self, category: str, method: str, args: Tuple = (), kwargs: Optional[dict] = None,
                   validator=None, as_of: Optional[datetime] = None, symbol: str = "") -> _Hit:
        kwargs = kwargs or {}
        chain = self.registry.chain(category)
        if not chain:
            raise AllProvidersFailedError(
                "类别 %s 没有注册任何 provider" % category, category=category, attempts=[])
        attempts: List[SourceAttempt] = []
        for provider in chain:
            if not getattr(provider, "available", True):
                exc = ProviderError("provider 已被故障注入禁用：%s" % (provider.disabled_reason or ""),
                                    category=category, provider=provider.name)
                attempts.append(self.status.record(
                    category, provider.name, False, 0.0, hit=False, error=exc,
                    url=getattr(provider, "last_url", ""), note="chain 跳过不可用 provider"))
                continue
            t0 = time.perf_counter()
            try:
                value = getattr(provider, method)(*args, **kwargs)
                if validator is not None:
                    validator(value, provider)
            except EtfToolError as exc:
                exc.category = exc.category or category
                exc.provider = exc.provider or provider.name
                attempts.append(self.status.record(
                    category, provider.name, False, (time.perf_counter() - t0) * 1000.0,
                    hit=False, error=exc, url=getattr(provider, "last_url", "")))
                continue
            except Exception as exc:                       # 未分类异常统一归到 provider 类别
                wrapped = ProviderError("%s: %s" % (type(exc).__name__, exc), category=category,
                                        provider=provider.name)
                attempts.append(self.status.record(
                    category, provider.name, False, (time.perf_counter() - t0) * 1000.0,
                    hit=False, error=wrapped, url=getattr(provider, "last_url", "")))
                continue
            elapsed = (time.perf_counter() - t0) * 1000.0
            data_time = self._data_time_of(value)
            attempts.append(self.status.record(
                category, provider.name, True, elapsed, hit=True, data_time=data_time,
                url=getattr(provider, "last_url", "")))
            return _Hit(value, provider)
        detail = "；".join("%s(%s)" % (a.provider, a.error_message or "失败") for a in attempts)
        raise AllProvidersFailedError(
            "类别 %s 的全部数据源均失败：%s" % (category, detail),
            category=category, attempts=attempts)

    @staticmethod
    def _data_time_of(value) -> str:
        if isinstance(value, list) and value:
            last = value[-1]
            at = getattr(last, "at", None)
            return at.isoformat() if at else ""
        at = getattr(value, "at", None)
        return at.isoformat() if at else ""

    # ------------------------------------------------------------ 实时行情
    def get_quotes(self, symbols: List[str], category: str = "quote") -> Dict[str, Quote]:
        """批量行情：逐源补齐缺失标的，允许部分失败（失败项记入 SourceStatus）。"""
        wanted = [s for s in dict.fromkeys(symbols or []) if s]
        if not wanted:
            return {}
        remaining = list(wanted)
        found: Dict[str, Quote] = {}
        for provider in self.registry.chain(category):
            if not remaining:
                break
            if not getattr(provider, "available", True):
                self.status.record(category, provider.name, False, 0.0, hit=False,
                                   error=ProviderError(
                                       "provider 已被故障注入禁用：%s" % (provider.disabled_reason or ""),
                                       category=category, provider=provider.name),
                                   note="chain 跳过不可用 provider（补取 %d 只）" % len(remaining))
                continue
            t0 = time.perf_counter()
            try:
                chunk = provider.get_quotes(list(remaining))
            except EtfToolError as exc:
                exc.category = exc.category or category
                self.status.record(category, provider.name, False,
                                   (time.perf_counter() - t0) * 1000.0, hit=False, error=exc,
                                   url=getattr(provider, "last_url", ""))
                continue
            except Exception as exc:
                self.status.record(category, provider.name, False,
                                   (time.perf_counter() - t0) * 1000.0, hit=False,
                                   error=ProviderError("%s: %s" % (type(exc).__name__, exc),
                                                       category=category, provider=provider.name),
                                   url=getattr(provider, "last_url", ""))
                continue
            elapsed = (time.perf_counter() - t0) * 1000.0
            fresh: Dict[str, Quote] = {}
            for sym, quote in (chunk or {}).items():
                try:
                    self._assert_fresh(quote.at, category, provider.name, as_of=None, symbol=sym)
                except StaleDataError as exc:
                    self.status.record(category, provider.name, False, elapsed, hit=False, error=exc,
                                       data_time=quote.at.isoformat() if quote.at else "",
                                       url=getattr(provider, "last_url", ""),
                                       note="标的 %s 行情陈旧，改用备源" % sym)
                    continue
                fresh[sym] = quote
            for sym, quote in fresh.items():
                quote.source = quote.source or provider.name
                found[sym] = quote
                self.status.record(category, provider.name, True, elapsed, hit=True,
                                   data_time=quote.at.isoformat() if quote.at else "",
                                   url=getattr(provider, "last_url", ""),
                                   note="标的 %s" % sym)
            remaining = [s for s in remaining if s not in fresh]
        if remaining:
            self.status.record(category, "chain", False, 0.0, hit=False,
                               error=ProviderError("以下标的全部数据源均未返回行情：%s"
                                                   % ",".join(remaining),
                                                   category=category),
                               note="批接口部分失败（允许）")
        return found

    def get_quote(self, symbol: str) -> Quote:
        quotes = self.get_quotes([symbol])
        quote = quotes.get(symbol)
        if quote is None:
            raise AllProvidersFailedError(
                "类别 quote 的全部数据源均失败：标的 %s 无任何可用行情" % symbol,
                category="quote", attempts=[r for r in self.status.rows if r.category == "quote"])
        return quote

    # ------------------------------------------------------------ K线（带缓存）
    def get_daily_bars(self, symbol: str, bars: int = 800, as_of: Optional[datetime] = None,
                       force: bool = False) -> List[Bar]:
        return self._get_bars(symbol, "daily", bars, as_of, force)

    def get_weekly_bars(self, symbol: str, bars: int = 400, as_of: Optional[datetime] = None,
                        force: bool = False) -> List[Bar]:
        return self._get_bars(symbol, "weekly", bars, as_of, force)

    def _cache_day(self, symbol: str, as_of: Optional[datetime]) -> str:
        """缓存键里的 last_date：以市场本地日期为准，周末回退到最近周五。"""
        tz = self._market_tz(symbol)
        ref = (as_of or datetime.now(tz)).astimezone(tz).date()
        while ref.weekday() >= 5:
            ref -= timedelta(days=1)
        return ref.isoformat()

    def _get_bars(self, symbol: str, period: str, bars: int, as_of: Optional[datetime],
                  force: bool) -> List[Bar]:
        period_key = "day" if period == "daily" else "week"
        category = "kline_" + period
        want = max(1, int(bars or self.cfg.data.kline_bars))
        day_key = self._cache_day(symbol, as_of)
        key = cache_mod.cache_key(symbol, period_key, ADJUST, day_key)
        ttl = float(self.cfg.data.cache_ttl_minutes) * 60.0
        if not force:
            entry = cache_mod.read(category, key)
            if entry is not None and entry.age_seconds <= ttl:
                cached = [Bar.from_row(r) for r in (entry.payload or [])]
                if len(cached) >= want:
                    self.status.record(category, "cache", True, 0.0, hit=True,
                                       data_time=cached[-1].at.isoformat() if cached else "",
                                       note="磁盘缓存命中（key.last_date=%s，%d 根）" % (day_key, len(cached)))
                    return cached[-want:]

        def _validate(value, provider):
            if not value:
                raise DataInsufficientError("provider 返回 0 根K线", category=category,
                                            provider=provider.name)
            if len(value) < 2:
                raise DataInsufficientError("provider 只返回 %d 根K线（至少需要 2 根）" % len(value),
                                            category=category, provider=provider.name)
            self._assert_fresh(value[-1].at, category, provider.name, as_of=as_of, symbol=symbol)

        hit = self._run_chain(category, "get_%s_bars" % period, args=(symbol, want),
                              validator=_validate, as_of=as_of, symbol=symbol)
        bars_out: List[Bar] = hit.value
        if len(bars_out) < want:
            note = "实际返回 %d 根（请求 %d 根），可能受单次上限或标的上市时间限制" % (
                len(bars_out), want)
            self.status.record(category, hit.source, True, 0.0, hit=True,
                               data_time=bars_out[-1].at.isoformat(), note=note)
        payload = [b.to_row() for b in bars_out]
        cache_mod.write(category, key, payload)
        cache_mod.write(category, cache_mod.cache_key(symbol, period_key, ADJUST,
                                                     bars_out[-1].date_str), payload)
        return bars_out

    # ------------------------------------------------------------ 基金档案 / 净值 / 上市日期
    def get_fund_profile(self, code: str) -> FundProfile:
        hit = self._run_chain("profile", "get_fund_profile", args=(code,))
        raw = hit.value or {}
        fund_type = raw.get("fund_type") or ""
        if not fund_type:
            fund_type = (self._fund_types() or {}).get(code, "")
        listing_date, listing_note = self.get_listing_date(code)
        if listing_date is None and code in (self._listing_overrides or {}):
            listing_note = self._listing_overrides[code][2] or listing_note
        return FundProfile(
            code=code,
            name=raw.get("name") or "",
            fund_type=fund_type,
            tracking_index=raw.get("tracking_index") or "",
            company=raw.get("company") or "",
            listing_date=listing_date,
            listing_date_source=(self._listing_overrides.get(code, (None, "szse", ""))[1]
                                 if listing_date else ""),
            listing_date_note=listing_note,
            establish_date=raw.get("establish_date"),
            nav=None, nav_date=None, nav_source="",
            nav_note=("场外净值不在基金档案接口内（档案页另展示了 M-DD 口径的单位净值，"
                      "因缺完整年月未采用），请调用 datasource.get_nav(code) 取 pingzhongdata 序列"),
            inception_scale=raw.get("inception_scale"),
            source=raw.get("source") or hit.source,
            updated_at=datetime.now().astimezone().isoformat(),
        )

    def get_nav(self, code: str) -> Tuple[Optional[float], Optional[str], str]:
        """(nav, nav_date, note)；失败不抛错，返回 None + 原因字符串。"""
        try:
            hit = self._run_chain("nav", "get_fund_nav", args=(code,))
        except AllProvidersFailedError as exc:
            return None, None, "场外净值全部数据源失败：%s" % exc.message
        raw = hit.value or {}
        note = raw.get("note") or ""
        if raw.get("nav") is None:
            note = note or "未取到场外净值"
        return raw.get("nav"), raw.get("nav_date"), note

    def _fund_types(self) -> Dict[str, str]:
        if self._fund_type_map is None:
            try:
                self._fund_type_map = self._run_chain("fund_type", "get_fund_type_map").value
            except AllProvidersFailedError:
                self._fund_type_map = {}
        return self._fund_type_map

    def _listing_dates(self, category: str, provider_name: str) -> Dict[str, str]:
        """按 provider 抓取并缓存「代码 -> 上市日期」全表。"""
        store = self._szse_listing if provider_name == "szse" else self._em_listing
        if store is not None:
            return store
        provider = self.provider(provider_name)
        if provider is None:
            return {}
        if not getattr(provider, "available", True):
            self.status.record(category, provider_name, False, 0.0, hit=False,
                               error=ProviderError(
                                   "provider 已被故障注入禁用：%s" % (provider.disabled_reason or ""),
                                   category=category, provider=provider_name),
                               url=getattr(provider, "last_url", ""),
                               note="chain 跳过不可用 provider")
            return {}
        t0 = time.perf_counter()
        try:
            if provider_name == "eastmoney":
                # 东方财富没有独立的上市日期接口：clist 的 f26 已交叉验证为场内上市日
                table = {row["code"]: row["listing_date"]
                         for row in provider.get_etf_universe() if row.get("listing_date")}
            else:
                table = provider.get_listing_dates()
        except EtfToolError as exc:
            self.status.record(category, provider_name, False,
                               (time.perf_counter() - t0) * 1000.0, hit=False, error=exc,
                               url=getattr(provider, "last_url", ""))
            return {}
        except Exception as exc:
            self.status.record(category, provider_name, False,
                               (time.perf_counter() - t0) * 1000.0, hit=False,
                               error=ProviderError("%s: %s" % (type(exc).__name__, exc),
                                                   category=category, provider=provider_name))
            return {}
        self.status.record(category, provider_name, True, (time.perf_counter() - t0) * 1000.0,
                           hit=True, note="上市日期全表 %d 条" % len(table),
                           url=getattr(provider, "last_url", ""))
        if provider_name == "szse":
            self._szse_listing = table
        else:
            self._em_listing = table
        return table

    def get_listing_date(self, code: str) -> Tuple[Optional[str], str]:
        """(YYYY-MM-DD, note)。取不到时返回 (None, 具体原因)，禁止用发行日/成立日冒充。

        口径（2026-10-13 实测修订）：
          * 深市：深交所 ShowReport 的 ssrq 为主源，东财 f26 为备源；
          * 沪市：使用东财 f26（已与 5 只沪市老 ETF 公开上市日交叉验证一致），
            并在 note 中标注来源与验证状态；
          * 两源都无值 → None + 原因。
        """
        code = str(code).strip()
        if code in self._listing_overrides:
            value, source, note = self._listing_overrides[code]
            return value, note
        market = market_of(code)
        if market not in ("SH", "SZ"):
            return None, "无法判断市场（代码 %s），未取上市日期" % code
        for provider_name in self.chain_names("listing_date"):
            table = self._listing_dates("listing_date", provider_name)
            value = table.get(code)
            if value:
                if market == "SH":
                    return value, SH_LISTING_SOURCE
                return value, ("深交所基金列表 ssrq" if provider_name == "szse"
                               else "东方财富 ETF 列表 f26（深交所不可用时的备源）")
        return None, SH_LISTING_NOTE_MISSING if market == "SH" else \
            "深交所与东方财富均未给出该代码的上市日期（可能尚未上市或非深市基金）"

    # ------------------------------------------------------------ 宏观
    def _us_quote(self, symbol: str, name: str, category: str = "quote") -> dict:
        """腾讯美股指数行情 -> 冻结结构里的 quote 字典。"""
        try:
            quotes = self.get_quotes([symbol], category=category)
            quote = quotes.get(symbol)
        except AllProvidersFailedError as exc:
            return {"price": None, "change_pct": None, "at": None, "source": "",
                    "name": name, "note": "全部数据源失败：%s" % exc.message}
        if quote is None:
            return {"price": None, "change_pct": None, "at": None, "source": "",
                    "name": name, "note": "全部数据源未返回该代码的行情"}
        return {"price": quote.price, "change_pct": quote.change_pct,
                "at": quote.at.isoformat() if quote.at else None,
                "source": quote.source, "name": quote.name or name,
                "note": quote.note or ""}

    def _yahoo_quote(self, symbol: str, fallbacks: Tuple[str, ...] = ()) -> dict:
        """雅虎 chart -> quote 字典；主源失败时按顺序回退并在 note 标注口径差异。"""
        tried: List[str] = []
        for candidate in (symbol,) + tuple(fallbacks):
            category = "macro_chart:" + candidate
            try:
                hit = self._run_chain(category, "get_chart", args=(candidate,))
            except AllProvidersFailedError as exc:
                tried.append("%s(%s)" % (candidate, exc.message))
                continue
            chart = hit.value
            price, prev = chart.get("price"), chart.get("prev_close")
            change_pct = None
            if price is not None and prev not in (None, 0):
                change_pct = (price - prev) / prev * 100.0
            notes = []
            if candidate != symbol:
                notes.append("主源 %s 不可用，" % symbol
                             + _FALLBACK_NOTES.get(candidate, "回退来源为 %s" % candidate))
            if price is None:
                notes.append("雅虎未给出 regularMarketPrice")
            if prev is None:
                notes.append("雅虎未给出 chartPreviousClose，昨收为 None")
            return {"price": price, "change_pct": change_pct,
                    "at": chart.get("at").isoformat() if chart.get("at") else None,
                    "source": "yahoo:%s" % candidate, "name": chart.get("name") or candidate,
                    "note": "；".join(notes)}
        return {"price": None, "change_pct": None, "at": None, "source": "", "name": symbol,
                "note": "雅虎全部口径失败：" + "；".join(tried)}

    def _fed_cycle(self, window_days: int = 60) -> dict:
        base = {"cycle": None, "change_bp": None, "window": window_days, "source": "",
                "at": None, "note": ""}
        try:
            hit = self._run_chain("effr", "get_effr", args=(window_days,))
        except AllProvidersFailedError as exc:
            base["note"] = "纽约联储 EFFR 不可用：%s" % exc.message
            return base
        rates = hit.value or []
        if len(rates) < 2:
            base["note"] = "EFFR 记录不足 2 条，无法判定周期"
            return base
        last = rates[-1]
        cutoff = (date.fromisoformat(last["date"]) - timedelta(days=window_days)).isoformat()
        earlier = [r for r in rates if r["date"] <= cutoff]
        first = earlier[-1] if earlier else rates[0]
        change_bp = round((last["rate"] - first["rate"]) * 100.0, 4)
        if change_bp > 0.5:
            cycle = "加息"
        elif change_bp < -0.5:
            cycle = "降息"
        else:
            cycle = "按兵不动"
        return {"cycle": cycle, "change_bp": change_bp, "window": window_days,
                "source": hit.source, "at": last["date"],
                "note": ("EFFR 有效联邦基金利率（纽约联储），窗口 %d 个日历日：%s(%.4f) -> %s(%.4f)，"
                         "变化 %.2f bp" % (window_days, first["date"], first["rate"],
                                          last["date"], last["rate"], change_bp))}

    def get_macro(self) -> dict:
        errors: List[dict] = []
        nasdaq = self._us_quote("usIXIC", US_INDEX_NAMES["usIXIC"])
        sp500 = self._us_quote("usINX", US_INDEX_NAMES["usINX"])
        dow = self._us_quote("usDJI", US_INDEX_NAMES["usDJI"])
        for key, item in (("nasdaq", nasdaq), ("sp500", sp500), ("dow", dow)):
            if item["price"] is None:
                errors.append({"category": key, "provider": item.get("source") or "tencent",
                               "message": item.get("note") or "无行情"})

        brent = {"price": None, "prev_close": None, "at": None, "source": "", "note": ""}
        try:
            hit = self._run_chain("brent", "get_brent_oil")
            raw = hit.value or {}
            brent = {"price": raw.get("price"), "prev_close": raw.get("prev_close"),
                     "at": raw.get("at").isoformat() if raw.get("at") else None,
                     "source": raw.get("source") or hit.source, "note": raw.get("note") or ""}
        except AllProvidersFailedError as exc:
            brent["note"] = "布伦特原油源失败：%s" % exc.message
            errors.append({"category": "brent", "provider": "sina", "message": exc.message})

        vix = self._yahoo_quote("^VIX")
        ust2y = self._yahoo_quote("2YY=F", fallbacks=("^IRX",))
        if ust2y.get("price") is not None:
            prefix = "2年期美债期货收益率，非现券"
            if "^IRX" in str(ust2y.get("source") or ""):
                prefix = ("2年期美债期货（2YY=F）主源不可用；当前为 13 周美国国库券收益率 ^IRX，"
                          "期限与口径与 2 年期现券不同")
            ust2y["note"] = (prefix + ("；" + ust2y["note"] if ust2y.get("note") else ""))
        elif not ust2y.get("note"):
            ust2y["note"] = "2年期美债期货收益率，非现券；当前不可用"
        ust5y = self._yahoo_quote("^FVX", fallbacks=("^TNX",))
        ust10y = self._yahoo_quote("^TNX", fallbacks=("^FVX",))
        # 30 年期：主源 ^TYX（30 年期现券收益率）；备源 ^TNX（10 年期，期限不同，仅作参照）
        ust30y = self._yahoo_quote("^TYX", fallbacks=("^TNX",))
        if ust30y.get("price") is not None:
            ust30y["note"] = UST30Y_NOTE + ("；" + ust30y["note"] if ust30y.get("note") else "")
        elif not ust30y.get("note"):
            ust30y["note"] = "30年期美债收益率当前不可用（主源 ^TYX 与备源 ^TNX 均失败）"
        fed_cycle = self._fed_cycle(60)
        if fed_cycle["cycle"] is None:
            errors.append({"category": "fed_cycle", "provider": "nyfed",
                           "message": fed_cycle["note"]})
        for key, item in (("vix", vix), ("ust2y", ust2y), ("ust5y", ust5y),
                          ("ust10y", ust10y), ("ust30y", ust30y)):
            if item.get("price") is None:
                errors.append({"category": key, "provider": item.get("source") or "yahoo",
                               "message": item.get("note") or "无数据"})
        return {"fed_cycle": fed_cycle, "nasdaq": nasdaq, "sp500": sp500, "dow": dow,
                "brent": brent, "vix": vix, "ust2y": ust2y, "ust5y": ust5y, "ust10y": ust10y,
                "ust30y": ust30y,
                "errors": errors,
                "generated_at": datetime.now().astimezone().isoformat()}

    # ------------------------------------------------------------ 预测市场
    @staticmethod
    def _bucket_of(title: str) -> Tuple[Optional[str], str]:
        """把 Polymarket 的 groupItemTitle 归一到固定概率桶。"""
        import re
        text = (title or "").strip().lower()
        if not text:
            return None, "市场标题为空"
        if "no change" in text or re.fullmatch(r"0\s*bps?", text):
            return "no_change", ""
        direction = None
        if any(word in text for word in ("increase", "hike", "raise")):
            direction = "hike"
        elif any(word in text for word in ("decrease", "cut", "lower", "reduce")):
            direction = "cut"
        m = re.search(r"(\d+)\s*(\+)?\s*bp", text)
        if not m:
            return None, "无法从标题 %r 识别 bp 数量" % title
        amount = int(m.group(1))
        plus = bool(m.group(2))
        if direction is None:
            return None, "无法从标题 %r 识别方向（increase/decrease）" % title
        if amount >= 50 or plus:
            size = "50plus"
        elif amount == 25:
            size = "25"
        else:
            return None, "非标准 bp 档位（%d bp），未归入固定桶" % amount
        return "%s_%s" % (direction, size), ""

    def get_prediction(self) -> dict:
        note_parts: List[str] = []
        probabilities = {"no_change": None, "hike_25": None, "hike_50plus": None,
                         "cut_25": None, "cut_50plus": None}
        raw_markets: List[dict] = []
        event_id = title = ""
        end_date = None
        try:
            found = self._run_chain("prediction", "find_next_fomc_event")
        except AllProvidersFailedError as exc:
            return {"event_id": "", "title": "", "end_date": None, "probabilities": probabilities,
                    "normalized": {"加息": None, "降息": None, "不变": None}, "raw_markets": [],
                    "source": "polymarket-gamma",
                    "updated_at": datetime.now().astimezone().isoformat(),
                    "screenshot": {"available": False, "path": None,
                                   "note": "无预测市场数据，未生成截图"},
                    "note": "Polymarket 不可用：%s" % exc.message}
        event = found.value.get("event") or {}
        note_parts.append(found.value.get("reason") or "")
        event_id = str(event.get("id") or "")
        title = str(event.get("title") or "")
        end_date = event.get("endDate")
        detail = event
        if event_id:
            try:
                detail_hit = self._run_chain("prediction", "get_event", args=(event_id,))
                detail = detail_hit.value or event
            except AllProvidersFailedError as exc:
                note_parts.append("事件详情获取失败，改用列表数据：%s" % exc.message)
        markets = detail.get("markets") or []
        for market in markets:
            if not isinstance(market, dict):
                continue
            parsed = parse_market(market)
            bucket, why = self._bucket_of(parsed["title"])
            parsed["bucket"] = bucket
            parsed["bucket_note"] = why
            parsed["yes"] = parsed.get("yes")
            raw_markets.append({
                "title": parsed["title"], "question": parsed["question"],
                "yes": parsed["yes"], "volume": parsed["volume"],
                "end_date": parsed["end_date"], "bucket": bucket, "note": why or parsed["note"],
            })
            if bucket and parsed["yes"] is not None:
                if probabilities[bucket] is not None:
                    note_parts.append("桶 %s 出现多个市场，取较新值 %.4f"
                                      % (bucket, parsed["yes"]))
                probabilities[bucket] = parsed["yes"]
        raw_markets.sort(key=lambda m: (m.get("volume") or 0.0), reverse=True)

        def _sum(*keys) -> Optional[float]:
            vals = [probabilities[k] for k in keys if probabilities[k] is not None]
            return round(sum(vals), 6) if vals else None

        normalized = {"加息": _sum("hike_25", "hike_50plus"),
                      "降息": _sum("cut_25", "cut_50plus"),
                      "不变": probabilities["no_change"]}
        missing = [k for k, v in probabilities.items() if v is None]
        if missing:
            note_parts.append("以下档位未在市场中找到对应 outcome：%s" % ",".join(missing))
        total = sum(v for v in normalized.values() if v is not None)
        if normalized["加息"] is not None and normalized["降息"] is not None:
            note_parts.append("三档归一化合计 = %.4f（原始 Yes 价格之和，非 1 属正常）" % total)
        # ---- 多决议时点（12 月 / 次年 1 月等），供「预测市场」页并列展示 ----
        multi_events: List[dict] = []
        try:
            all_hit = self._run_chain("prediction", "find_all_fomc_events")
            for ev in (all_hit.value or {}).get("events") or []:
                ev_id = str(ev.get("id") or "")
                detail_ev = ev
                if ev_id:
                    try:
                        detail_ev = self._run_chain("prediction", "get_event",
                                                    args=(ev_id,)).value or ev
                    except AllProvidersFailedError:
                        detail_ev = ev
                buckets = {"no_change": None, "hike_25": None, "hike_50plus": None,
                           "cut_25": None, "cut_50plus": None}
                for market in detail_ev.get("markets") or []:
                    if not isinstance(market, dict):
                        continue
                    parsed_m = parse_market(market)
                    b, _why = self._bucket_of(parsed_m["title"])
                    if b and parsed_m["yes"] is not None:
                        buckets[b] = parsed_m["yes"]
                multi_events.append({
                    "event_id": ev_id,
                    "title": str(ev.get("title") or ""),
                    "end_date": ev.get("endDate"),
                    "probabilities": buckets,
                    "normalized": {
                        "加息": (round(sum(v for v in (buckets["hike_25"], buckets["hike_50plus"])
                                            if v is not None), 6)
                                 if any(v is not None for v in (buckets["hike_25"],
                                                                buckets["hike_50plus"])) else None),
                        "降息": (round(sum(v for v in (buckets["cut_25"], buckets["cut_50plus"])
                                            if v is not None), 6)
                                 if any(v is not None for v in (buckets["cut_25"],
                                                                buckets["cut_50plus"])) else None),
                        "不变": buckets["no_change"],
                    },
                })
            note_parts.append("多时点：%s" % (all_hit.value or {}).get("reason", ""))
        except AllProvidersFailedError as exc:
            note_parts.append("多决议时点获取失败：%s" % exc.message)

        return {"event_id": event_id, "title": title, "end_date": end_date,
                "probabilities": probabilities, "normalized": normalized,
                "raw_markets": raw_markets, "multi_events": multi_events,
                "source": "polymarket-gamma",
                "updated_at": datetime.now().astimezone().isoformat(),
                "screenshot": {"available": False, "path": None,
                               "note": "未启用截图（playwright 未安装/未开启），no screenshot available"},
                "note": "；".join(p for p in note_parts if p)}

    # ------------------------------------------------------------ 状态 / 收尾
    def status_summary(self) -> dict:
        rows = self.status.rows
        by_category: Dict[str, dict] = {}
        for row in rows:
            slot = by_category.setdefault(row.category, {"attempts": 0, "ok": 0, "failed": 0,
                                                         "hits": 0, "providers": []})
            slot["attempts"] += 1
            slot["ok" if row.ok else "failed"] += 1
            slot["hits"] += 1 if row.hit else 0
            if row.provider not in slot["providers"]:
                slot["providers"].append(row.provider)
        return {"generated_at": datetime.now().astimezone().isoformat(),
                "summary": self.status.summary(),
                "categories": by_category,
                "chains": self.registry.describe(),
                "rows": [r.to_row() for r in rows]}

    def close(self) -> None:
        seen = set()
        for category in self.registry.categories():
            for provider in self.registry.chain(category):
                if id(provider) in seen:
                    continue
                seen.add(id(provider))
                session = getattr(getattr(provider, "http", None), "_session", None)
                if session is not None:
                    try:
                        session.close()
                    except Exception:
                        pass
