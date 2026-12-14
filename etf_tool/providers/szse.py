# -*- coding: utf-8 -*-
"""深交所（SZSE）provider：深市基金上市日期。

实机口径（2026-10-13 验证）：
* https://www.szse.cn/api/report/ShowReport/data?CATALOGID=1105&TABKEY=tab1&PAGENO=1&PAGESIZE=2000
  CATALOGID=1105 为「基金列表」；响应是 JSON **数组**，取 [0]["data"]。
* **PAGESIZE 参数无效：服务端固定每页 20 行**（metadata.pagesize=20，pagecount=54，
  recordcount=1064），必须翻页；txtQueryKeyAndJC 过滤参数同样无效（只回首页）。
* 每行字段：sys_key（形如 a 标签 ...?code=159307，代码在这里）、ssrq（上市日期）、
  jjlb（基金类别）、tzlb（投资类别）、glrmc（管理人）、dqgm（当前规模，万元）。
* 实测：159307->2024-04-25、159545->2024-04-15、159509->2023-08-08、159615->2022-06-28、
  159915->2011-12-09（与东方财富 f26 完全一致）。
* 沪市代码不在此接口内（深交所仅深市），沪市上市日期须由调用方返回 None + note。
"""
from __future__ import annotations

import re
from datetime import date
from typing import Dict, List

from ..errors import ParseError, ProviderError
from .base import BaseProvider

SZSE_URL = "https://www.szse.cn/api/report/ShowReport/data"
SZSE_PARAMS = {"CATALOGID": "1105", "TABKEY": "tab1"}
SERVER_PAGE_SIZE = 20        # 实测：PAGESIZE 参数被忽略，固定 20
MAX_PAGES = 80               # 兜底上限，避免异常时无限翻页
_CODE_RE = re.compile(r"code=(\d{6})")


def parse_szse_listing(records: List[dict]) -> Dict[str, str]:
    """records -> {6位代码: YYYY-MM-DD}；ssrq 缺失/非法的记录跳过。"""
    out: Dict[str, str] = {}
    for row in records or []:
        if not isinstance(row, dict):
            continue
        m = _CODE_RE.search(str(row.get("sys_key") or ""))
        if not m:
            continue
        raw = str(row.get("ssrq") or "").strip()
        try:
            iso = date.fromisoformat(raw).isoformat()
        except ValueError:
            continue
        out[m.group(1)] = iso
    return out


class SzseProvider(BaseProvider):
    name = "szse"
    categories = ("listing_date",)

    def get_listing_dates(self) -> Dict[str, str]:
        """深市 基金代码 -> 上市日期 YYYY-MM-DD（翻页抓全量）。"""
        self._guard()
        collected: Dict[str, str] = {}
        page = 1
        seen_any = False
        while page <= MAX_PAGES:
            params = dict(SZSE_PARAMS)
            params.update({"PAGENO": str(page), "PAGESIZE": str(SERVER_PAGE_SIZE)})
            self.last_url = "%s?CATALOGID=1105&TABKEY=tab1&PAGENO=%d" % (SZSE_URL, page)
            payload = self.http.get_json(SZSE_URL, params=params, provider=self.name,
                                         category="listing_date", timeout=self.cfg.timeout)
            if isinstance(payload, list):
                block = payload[0] if payload else {}
            elif isinstance(payload, dict):
                block = payload
            else:
                raise ParseError("深交所响应结构异常（既不是数组也不是对象）",
                                 category="listing_date", provider=self.name, url=self.last_url)
            records = block.get("data") or []
            if not records:
                break
            seen_any = True
            collected.update(parse_szse_listing(records))
            metadata = block.get("metadata") or {}
            page_count = metadata.get("pagecount")
            try:
                page_count = int(page_count)
            except (TypeError, ValueError):
                page_count = None
            if page_count is not None and page >= page_count:
                break
            if len(records) < SERVER_PAGE_SIZE:
                break
            page += 1
        if not collected:
            raise ProviderError("深交所基金列表为空或未返回可用记录" if not seen_any
                                else "深交所基金列表无可用上市日期",
                                category="listing_date", provider=self.name, url=self.last_url)
        return collected
