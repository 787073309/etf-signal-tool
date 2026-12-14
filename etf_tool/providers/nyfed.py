# -*- coding: utf-8 -*-
"""纽约联储（New York Fed）provider：EFFR 有效联邦基金利率。

实机口径（2026-10-13 验证）：
* https://markets.newyorkfed.org/api/rates/unsecured/effr/last/60.json
  返回 {"refRates": [{"effectiveDate": "2026-10-09", "type": "EFFR",
                      "percentRate": 3.88, "targetRateFrom": 3.75, "targetRateTo": 4.0, ...}]}
  数组按日期**倒序**（[0] 最新），这里统一按日期升序返回，便于比较窗口内的变化。
* FRED 已实测不可用（见 docs/probe-findings.md 第2节），利率周期判定以此为唯一来源。
"""
from __future__ import annotations

from datetime import date
from typing import List

from ..errors import ParseError, ProviderError
from .base import BaseProvider
from .tencent import _num

EFFR_URL = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/%d.json"


class NyfedProvider(BaseProvider):
    name = "nyfed"
    categories = ("effr",)

    def get_effr(self, last: int = 60) -> List[dict]:
        """返回 [{"date","rate","target_from","target_to","percentile_25",
                 "percentile_75","volume_billions"}]，按日期升序。"""
        self._guard()
        count = max(1, min(int(last or 60), 1000))
        url = EFFR_URL % count
        self.last_url = url
        payload = self.http.get_json(url, provider=self.name, category="effr",
                                     timeout=self.cfg.timeout)
        rows = (payload or {}).get("refRates")
        if rows is None:
            raise ParseError("纽约联储响应缺少 refRates", category="effr",
                             provider=self.name, url=url)
        out: List[dict] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_date = str(row.get("effectiveDate") or "").strip()
            try:
                iso = date.fromisoformat(raw_date).isoformat()
            except ValueError:
                continue
            rate = _num(row.get("percentRate"))
            if rate is None:
                continue
            out.append({"date": iso, "rate": rate,
                        "target_from": _num(row.get("targetRateFrom")),
                        "target_to": _num(row.get("targetRateTo")),
                        "percentile_25": _num(row.get("percentPercentile25")),
                        "percentile_75": _num(row.get("percentPercentile75")),
                        "volume_billions": _num(row.get("volumeInBillions"))})
        if not out:
            raise ProviderError("纽约联储 refRates 无有效记录", category="effr",
                                provider=self.name, url=url)
        out.sort(key=lambda r: r["date"])
        return out
