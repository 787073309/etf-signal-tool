# -*- coding: utf-8 -*-
"""宏观参考面板的展示层（数据全部来自 DataSource.get_macro，本模块只做整理与中文化）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .config import DISCLAIMER

CYCLE_LABELS = {"hike": "加息", "cut": "降息", "hold": "按兵不动"}

INDICATOR_LABELS = {
    "nasdaq": "纳斯达克指数", "sp500": "标普500", "dow": "道琼斯工业指数",
    "vix": "VIX 恐慌指数", "ust2y": "2年期美债收益率", "ust5y": "5年期美债收益率",
    "ust10y": "10年期美债收益率", "ust30y": "30年期美债收益率",
}


def _fmt(v, digits: int = 2, suffix: str = "") -> str:
    if v is None:
        return "不可用"
    try:
        return f"{float(v):,.{digits}f}{suffix}"
    except Exception:
        return str(v)


def fed_cycle_text(macro: Dict[str, Any]) -> str:
    fed = (macro or {}).get("fed_cycle") or {}
    cycle = fed.get("cycle")
    if not cycle:
        return f"美联储周期：不可用（{fed.get('note') or '数据源失败'}）"
    bp = fed.get("change_bp")
    bp_text = "不可用" if bp is None else f"{bp:+.1f} bp"
    return (f"美联储周期：{CYCLE_LABELS.get(cycle, cycle)}"
            f"（近 {fed.get('window', 60)} 个交易日变化 {bp_text}，源：{fed.get('source', '?')}）")


def build_macro_panel(ds) -> Dict[str, Any]:
    macro = ds.get_macro()
    macro["fed_text"] = fed_cycle_text(macro)
    macro["disclaimer"] = DISCLAIMER
    return macro


def macro_rows(macro: Dict[str, Any]) -> List[Dict[str, Any]]:
    """GUI/Excel 表格行：指标 / 数值 / 涨跌% / 数据时间 / 来源 / 备注。"""
    rows: List[Dict[str, Any]] = []
    macro = macro or {}
    fed = macro.get("fed_cycle") or {}
    rows.append({
        "指标": "美联储政策周期",
        "数值": CYCLE_LABELS.get(fed.get("cycle"), fed.get("cycle") or "不可用"),
        "变化": "不可用" if fed.get("change_bp") is None else f"{fed['change_bp']:+.1f} bp",
        "数据时间": fed.get("at") or "",
        "来源": fed.get("source") or "",
        "备注": fed.get("note") or "",
    })
    for key, label in INDICATOR_LABELS.items():
        q = macro.get(key) or {}
        rows.append({
            "指标": label,
            "数值": _fmt(q.get("price")),
            "变化": "不可用" if q.get("change_pct") is None else _fmt(q.get("change_pct"), 2, "%"),
            "数据时间": q.get("at") or "",
            "来源": q.get("source") or "",
            "备注": q.get("note") or "",
        })
    oil = macro.get("brent") or {}
    rows.append({
        "指标": "布伦特原油",
        "数值": _fmt(oil.get("price")),
        "变化": "不可用",
        "数据时间": oil.get("at") or "",
        "来源": oil.get("source") or "",
        "备注": oil.get("note") or "",
    })
    for err in macro.get("errors") or []:
        rows.append({"指标": f"错误：{err.get('category') or err.get('kind', '')}",
                     "数值": "不可用", "变化": "", "数据时间": "",
                     "来源": err.get("provider") or "", "备注": err.get("message", "")})
    return rows


def macro_quote_keys() -> tuple:
    return ("nasdaq", "sp500", "dow", "vix", "ust2y", "ust5y", "ust10y", "ust30y")
