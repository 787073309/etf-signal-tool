# -*- coding: utf-8 -*-
"""Polymarket（Gamma API）provider：Fed 利率决议预测市场。

实机口径（2026-10-13 验证）：
* 列表 https://gamma-api.polymarket.com/events?tag_slug=fed&active=true&closed=false&limit=50
  返回事件数组；事件字段含 id/title/endDate/volume/markets/updatedAt。
* 详情 https://gamma-api.polymarket.com/events/<id> 返回单个事件（含完整 markets）。
* markets[] 里：groupItemTitle 形如 "25 bps increase" / "No change" / "50+ bps decrease"，
  question 为完整问句；outcomes 与 outcomePrices **可能是 JSON 字符串也可能是数组**，
  这里两种都兼容；volumeNum 为成交额（美元）。
* 概率取 outcomePrices 中 "Yes" 对应的价格。

不做业务映射（哪个标题对应哪个概率桶由 datasource 决定），本模块只负责抓取与解析。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Dict, List, Optional

from ..errors import ParseError, ProviderError
from .base import BaseProvider
from .tencent import _num

EVENTS_URL = "https://gamma-api.polymarket.com/events"
EVENT_URL = "https://gamma-api.polymarket.com/events/%s"
FED_TAG = "fed"
DEFAULT_LIMIT = 50

# 只认「Fed 利率决议」类事件，避免把 "How many Fed rate cuts in 2026?" 当成下一次决议
_DECISION_RE = None


def _as_list(value) -> List:
    """outcomes/outcomePrices 既可能是 JSON 字符串，也可能是数组。"""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except Exception:
            return [text]
        return parsed if isinstance(parsed, list) else [parsed]
    return []


def parse_market(market: dict) -> dict:
    """把单个 market 归一为 {title, question, yes, no, volume, end_date, raw_outcomes}。"""
    outcomes = [str(x) for x in _as_list(market.get("outcomes"))]
    prices = [x for x in _as_list(market.get("outcomePrices"))]
    yes = no = None
    for name, price in zip(outcomes, prices):
        value = _num(price)
        if name.strip().lower() == "yes":
            yes = value
        elif name.strip().lower() == "no":
            no = value
    if yes is None and len(prices) == 1:
        yes = _num(prices[0])
    note = ""
    if yes is None:
        note = "该 market 的 outcomes/outcomePrices 中未找到 Yes 价格"
    return {"title": str(market.get("groupItemTitle") or market.get("title") or "").strip(),
            "question": str(market.get("question") or "").strip(),
            "yes": yes, "no": no,
            "volume": _num(market.get("volumeNum")) or _num(market.get("volume")),
            "end_date": market.get("endDate") or market.get("endDateIso") or "",
            "outcomes": outcomes,
            "prices": prices,
            "note": note}


def select_fomc_event(events: List[dict], now: Optional[datetime] = None) -> dict:
    """从 tag=fed 的事件列表里挑「下一次 Fed 利率决议」事件。

    规则（可解释，写入 reason）：
    1. 先筛利率决议市场：标题同时含 (fed|fomc) 与 (decision|rate)，且 markets 里存在
       groupItemTitle 含 "bps" 或 "no change" 的市场（即按 bp 分桶的决议市场）。
    2. 按 endDate 升序，取第一个 endDate >= now 的；若都不晚于 now，取最后一个（已结束），
       并在 reason 里注明「列表中无未来决议事件，回退为最近一次」。
    """
    now = now or datetime.now(timezone.utc)
    candidates: List[dict] = []
    for event in events or []:
        if not isinstance(event, dict):
            continue
        title = str(event.get("title") or "")
        lowered = title.lower()
        if not (("fed" in lowered or "fomc" in lowered)
                and ("decision" in lowered or "rate" in lowered)):
            continue
        markets = event.get("markets") or []
        bucket_like = 0
        for market in markets:
            if not isinstance(market, dict):
                continue
            group = str(market.get("groupItemTitle") or "").lower()
            if "bps" in group or "no change" in group:
                bucket_like += 1
        if not bucket_like:
            continue
        candidates.append({**event, "_bucket_markets": bucket_like})
    if not candidates:
        raise ProviderError("Polymarket tag=fed 事件列表中没有可识别的 Fed 利率决议事件",
                            category="prediction", provider="polymarket",
                            detail={"events": len(events or [])})

    def _end(event: dict) -> str:
        return str(event.get("endDate") or "")

    candidates.sort(key=_end)
    future = [e for e in candidates if _end(e) >= now.astimezone(timezone.utc).isoformat()]
    if future:
        picked = future[0]
        reason = ("按 endDate 升序取第一个 endDate >= now 的 Fed 利率决议事件："
                  "title=%s，endDate=%s，分桶市场 %d 个" % (picked.get("title"),
                                                        picked.get("endDate"),
                                                        picked.get("_bucket_markets", 0)))
    else:
        picked = candidates[-1]
        reason = ("列表中无 endDate 晚于 now 的决议事件，回退为最近一次："
                  "title=%s，endDate=%s" % (picked.get("title"), picked.get("endDate")))
    picked = dict(picked)
    picked.pop("_bucket_markets", None)
    return {"event": picked, "reason": reason}


def select_all_fomc_events(events: List[dict], now: Optional[datetime] = None,
                           limit: int = 8) -> dict:
    """返回**所有**未来 Fed 利率决议事件（按 endDate 升序）。

    与 select_fomc_event 的区别：那个只取最近一次（保持既有契约不变），
    这个用于「预测市场」页展示 12 月 / 次年 1 月等多个决议时点。

    返回 {"events": [...], "reason": str}；无未来事件时 events 为空并说明原因。
    """
    now = now or datetime.now(timezone.utc)
    candidates: List[dict] = []
    for event in events or []:
        if not isinstance(event, dict):
            continue
        title = str(event.get("title") or "")
        lowered = title.lower()
        if not (("fed" in lowered or "fomc" in lowered)
                and ("decision" in lowered or "rate" in lowered)):
            continue
        # 只要「单次决议」事件（Fed Decision in XXX?），
        # 排除「How many cuts/hikes in 2026?」这类次数统计事件——
        # 后者的分桶是「0次/1次/2次」，与利率档位口径不同，混在一起会误导。
        if "how many" in lowered:
            continue
        markets = event.get("markets") or []
        bucket_like = 0
        for market in markets:
            if not isinstance(market, dict):
                continue
            group = str(market.get("groupItemTitle") or "").lower()
            if "bps" in group or "no change" in group:
                bucket_like += 1
        if not bucket_like:
            continue
        candidates.append({**event, "_bucket_markets": bucket_like})

    now_iso = now.astimezone(timezone.utc).isoformat()
    future = [e for e in candidates if str(e.get("endDate") or "") >= now_iso]
    future.sort(key=lambda e: str(e.get("endDate") or ""))
    picked = []
    for e in future[:limit]:
        item = dict(e)
        item.pop("_bucket_markets", None)
        picked.append(item)
    if picked:
        reason = "取到 %d 个未来 Fed 利率决议事件（按 endDate 升序）" % len(picked)
    else:
        reason = ("tag=fed 下共 %d 个候选事件，但无 endDate 晚于 now 的决议事件"
                  % len(candidates))
    return {"events": picked, "reason": reason}


class PolymarketProvider(BaseProvider):
    name = "polymarket"
    categories = ("prediction",)

    def get_events(self, tag: str = FED_TAG, limit: int = DEFAULT_LIMIT) -> List[dict]:
        """抓取 tag 下 active 且未关闭的事件列表。"""
        self._guard()
        params = {"tag_slug": tag, "active": "true", "closed": "false", "limit": str(limit)}
        self.last_url = "%s?tag_slug=%s&active=true&closed=false&limit=%d" % (EVENTS_URL, tag, limit)
        payload = self.http.get_json(EVENTS_URL, params=params, provider=self.name,
                                     category="prediction", timeout=self.cfg.timeout)
        if not isinstance(payload, list):
            raise ParseError("Polymarket events 响应不是数组", category="prediction",
                             provider=self.name, url=self.last_url)
        return [e for e in payload if isinstance(e, dict)]

    def find_next_fomc_event(self) -> dict:
        """{"event": <原始事件 JSON>, "reason": str}。"""
        return select_fomc_event(self.get_events())

    def find_all_fomc_events(self) -> dict:
        """{"events": [<原始事件 JSON>, ...], "reason": str}，含所有未来决议时点。"""
        return select_all_fomc_events(self.get_events(limit=100))

    def get_event(self, event_id: str) -> dict:
        """按 id 取事件详情（原始 JSON）。"""
        self._guard()
        url = EVENT_URL % event_id
        self.last_url = url
        payload = self.http.get_json(url, provider=self.name, category="prediction",
                                     timeout=self.cfg.timeout)
        if not isinstance(payload, dict) or not payload.get("id"):
            raise ProviderError("Polymarket 事件详情返回空或结构异常",
                                category="prediction", provider=self.name, url=url)
        return payload
