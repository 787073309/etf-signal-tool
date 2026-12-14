# -*- coding: utf-8 -*-
"""10 个大盘宽基指数跟踪（指数本身，不是 ETF）。

指数页与 ETF 页使用**完全相同的信号引擎**，但输入是指数点位。
若某指数在免费行情源没有独立代码，必须显式标注替代关系（config.BROAD_INDICES 中
sz932000 中证2000 走东财 secid=2.932000、sz930050 中证A50 走东财 secid=2.930050），
禁止静默替换。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from .config import BROAD_INDICES, AppConfig, DEFAULT
from .logging_utils import get_logger
from .models import Instrument

logger = get_logger("index_tracker")

# 免费源可用的替代关系（已实测，见 docs/probe-findings.md）
SUBSTITUTES: Dict[str, Dict[str, str]] = {
    # key: 指数 key -> {substitute_of, reason}
}


def index_instruments() -> List[Instrument]:
    out: List[Instrument] = []
    for item in BROAD_INDICES:
        key = item["key"]
        sub = SUBSTITUTES.get(key)
        out.append(Instrument(
            code=item["code"],
            name=item["name"],
            group="index",
            market=item["market"],
            quote_symbol=key,
            index_code=item["code"],
            index_name=item["name"],
            substitute_of=(sub or {}).get("substitute_of"),
            substitute_reason=(sub or {}).get("reason", ""),
            classification_reason="config.BROAD_INDICES 指定的 10 个宽基指数",
        ))
    return out


def substitute_note(instrument: Instrument) -> str:
    """替代指数必须返回非空说明（验收项 3）。"""
    if instrument.substitute_of:
        return f"替代关系：{instrument.name}({instrument.code}) 替代 {instrument.substitute_of}。{instrument.substitute_reason}"
    return ""


def compute_index_panel(ds, instrument: Instrument, cfg: Optional[AppConfig] = None,
                        progress=None) -> Dict[str, Any]:
    """取指数行情 + 日/周线，返回原始素材供 Pipeline 复用同一套信号引擎。"""
    cfg = cfg or DEFAULT
    symbol = instrument.quote_symbol
    out: Dict[str, Any] = {"symbol": symbol, "errors": []}
    try:
        out["quote"] = ds.get_quote(symbol)
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(str(exc))
        out["quote"] = None
    try:
        out["daily"] = ds.get_daily_bars(symbol, bars=cfg.data.kline_bars)
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(str(exc))
        out["daily"] = []
    try:
        out["weekly"] = ds.get_weekly_bars(symbol, bars=400)
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(str(exc))
        out["weekly"] = []
    return out
