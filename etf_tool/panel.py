# -*- coding: utf-8 -*-
"""InstrumentPanel：GUI / Excel / 回测共用的「单标的完整结果」契约。

这是 datasource→signals→视图 之间的唯一数据契约。任何模块新增字段都必须在此登记，
以便 Excel 列、GUI 表格与回测三处保持一致（对应 TASK 第4节数据流）。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional

from .models import SignalResult, STATUS_OK


@dataclass
class InstrumentPanel:
    code: str
    name: str = ""
    group: str = ""
    market: str = ""
    quote_symbol: str = ""

    # --- 基本信息（缺失即 None + note，禁止填 0）
    listing_date: Optional[str] = None
    listing_date_note: str = ""
    establish_date: Optional[str] = None

    # --- 行情
    last_price: Optional[float] = None
    change_pct: Optional[float] = None
    volume_today: Optional[float] = None          # 手
    avg_volume_60d: Optional[float] = None        # 手
    avg_amount_60d: Optional[float] = None        # 元
    volume_unit: str = "手"
    amount_unit: str = "元"
    high: Optional[float] = None
    low: Optional[float] = None

    # --- 基金档案 / 折溢价
    nav: Optional[float] = None                   # 场外单位净值
    nav_date: Optional[str] = None
    nav_note: str = ""
    premium_rate: Optional[float] = None          # 场内价/场外净值 - 1
    premium_note: str = ""

    # --- 指标
    ma20: Optional[float] = None
    ma250: Optional[float] = None
    dif: Optional[float] = None
    dea: Optional[float] = None

    # --- 信号（SignalResult 统一结构，triggered=None 表示数据不足）
    trend: Dict[str, SignalResult] = field(default_factory=dict)
    macd_daily: List[Dict[str, Any]] = field(default_factory=list)
    macd_weekly: List[Dict[str, Any]] = field(default_factory=list)
    chan: Dict[str, SignalResult] = field(default_factory=dict)

    # --- 指数专有
    index_code: Optional[str] = None
    index_name: Optional[str] = None
    substitute_of: Optional[str] = None
    substitute_reason: str = ""
    is_index: bool = False

    # --- 审计
    data_time: Optional[str] = None
    quote_source: str = ""
    kline_source: str = ""
    sources_used: List[str] = field(default_factory=list)
    ok: bool = True
    errors: List[Dict[str, Any]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    # ------------------------------------------------------------ 便捷属性
    def signal(self, name: str) -> Optional[SignalResult]:
        return self.trend.get(name) or self.chan.get(name)

    def active_trend_names(self) -> List[str]:
        """状态类：牛市/熊市/股价强势/股价弱势（可多选）。"""
        order = [("bull", "牛市"), ("bear", "熊市"), ("strong", "股价强势"), ("weak", "股价弱势")]
        return [label for key, label in order if (self.trend.get(key) or SignalResult(key)).triggered is True]

    def active_trade_names(self) -> List[str]:
        """交易类：好的买点/好的卖点（**带路径标注**）。

        "好的买点" 有两条触发路径（docs/signal-spec.md）：
          * 路径A：站上 MA20 后回踩，收盘贴线且 MA20 上行；
          * 路径B：一波优质连续上涨后，回调/盘整超过 45 个自然日，
                   MA20 重新抬头往上，贴着均线买入。
        信号文本必须能区分是哪条路径触发，否则用户无法复核。
        """
        out: List[str] = []
        if (self.trend.get("good_buy") or SignalResult("good_buy")).triggered is True:
            out.append(self.good_buy_text())
        if (self.trend.get("good_sell") or SignalResult("good_sell")).triggered is True:
            out.append("好的卖点")
        return out

    def good_buy_paths(self) -> List[str]:
        """返回本次触发的路径标识，如 ["B"] 或 ["A", "B"]。"""
        sig = self.trend.get("good_buy")
        if sig is None or sig.triggered is not True:
            return []
        detail = (sig.evidence or {}).get("buy_detail") or {}
        return [p for p in ("A", "B") if detail.get("path_" + p.lower())]

    def good_buy_text(self) -> str:
        """好的买点文本；标注路径 A / B（多条路径同时成立时都标出）。"""
        paths = self.good_buy_paths()
        if not paths:
            return "好的买点"
        return "好的买点（路径%s）" % "+".join(paths)

    def active_chan_names(self) -> List[str]:
        labels = {"B1": "缠论第一买点", "B2": "缠论第二买点", "B3": "缠论第三买点",
                  "S1": "缠论第一卖点", "S2": "缠论第二卖点"}
        return [labels[k] for k in ("B1", "B2", "B3", "S1", "S2")
                if (self.chan.get(k) or SignalResult(k)).triggered is True]

    def daily_divergence_text(self) -> str:
        return _divergence_text(self.macd_daily)

    def weekly_divergence_text(self) -> str:
        return _divergence_text(self.macd_weekly)

    def insufficient(self) -> bool:
        vals = [r for r in list(self.trend.values()) + list(self.chan.values())]
        return bool(vals) and all(r.status != STATUS_OK for r in vals)

    def add_error(self, exc: BaseException) -> None:
        if hasattr(exc, "to_dict"):
            self.errors.append(exc.to_dict())
        else:
            self.errors.append({"kind": "error", "message": str(exc)})
        self.ok = False

    def to_row(self) -> Dict[str, Any]:
        d = asdict(self)
        d["trend"] = {k: v.to_row() for k, v in self.trend.items()}
        d["chan"] = {k: v.to_row() for k, v in self.chan.items()}
        return d


_LABELS = {"bottom": "底背离", "top": "顶背离"}


def _divergence_text(events: List[Dict[str, Any]]) -> str:
    if not events:
        return ""
    parts = []
    for e in events:
        kind = _LABELS.get(e.get("kind", ""), e.get("kind", ""))
        p1, p2 = e.get("pivot1_date", "?"), e.get("pivot2_date", "?")
        conf = e.get("confirm_date", "?")
        expired = e.get("expired")
        seg = f"{kind} {p1}→{p2} 确认{conf}"
        if expired:
            seg += "（已失效）"
        parts.append(seg)
    return "；".join(parts)


@dataclass
class PanelResult:
    """一次「更新数据」的完整结果。"""

    generated_at: str = ""
    elapsed_seconds: float = 0.0
    panels: Dict[str, InstrumentPanel] = field(default_factory=dict)   # code -> panel
    groups: Dict[str, List[str]] = field(default_factory=dict)          # group -> [code]
    macro: Dict[str, Any] = field(default_factory=dict)
    prediction: Dict[str, Any] = field(default_factory=dict)
    source_summary: Dict[str, Any] = field(default_factory=dict)
    failures: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def group_panels(self, group: str) -> List[InstrumentPanel]:
        return [self.panels[c] for c in self.groups.get(group, []) if c in self.panels]

    def stats(self) -> Dict[str, Any]:
        panels = list(self.panels.values())
        ups = sum(1 for p in panels if (p.change_pct or 0) > 0)
        downs = sum(1 for p in panels if (p.change_pct or 0) < 0)
        return {"total": len(panels), "ok": sum(1 for p in panels if p.ok),
                "failed": sum(1 for p in panels if not p.ok),
                "up": ups, "down": downs, "flat": len(panels) - ups - downs,
                "elapsed_seconds": round(self.elapsed_seconds, 2)}
