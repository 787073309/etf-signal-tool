# -*- coding: utf-8 -*-
"""Tkinter 主界面（TASK 阶段 7 / 验收 5、10）。

硬性约束（任务书第 7 节 + CLAUDE.md）：

1. **主线程只做 Tk 更新**：网络与计算全部在后台线程（threading.Thread），
   结果经 queue.Queue 回传，Tk 主线程用 root.after(100, self._drain_queue) 消费。
   按钮回调里没有任何网络调用。
2. 按钮：「更新数据」「导出 Excel」「取消更新」「数据源状态」+ 进度条 + 状态栏。
   更新中三个触发型按钮置灰（防重复点击），只留「取消更新」可用；
   取消按钮只置 cancel_event，Pipeline 的 cancel 回调读它。
3. 页签顺序严格为 TAB_ORDER（港股恒生 ETF → … → 数据源状态），
   指数页在红利低波之后、宏观之前（验收项 5）。
4. 表格支持点列头排序、自动列宽、涨红跌绿、信号列配色、双击行弹详情窗（证据链）。
5. 任何缺失/失败都显示原因与数据时间，禁止用 0、空串或空白冒充真实值。
6. 数据获取抽象成可注入 callable（pipeline_factory / exporter），
   无网络、无 pandas/numpy 即可构建并冒烟测试（etf_tool/tests/test_gui_smoke.py）。

**本模块只用标准库**，且 pipeline / excel_export 一律延迟导入（函数内 import），
保证它们尚未落地时 import etf_tool.gui 依然可用。
"""
from __future__ import annotations

import json
import queue
import threading
import time
import traceback
import unicodedata
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import tkinter as tk
from tkinter import filedialog, font as tkfont, ttk

from . import config
from . import themes
from .config import (DISCLAIMER, FED_COLUMNS, FED_CUM_COLUMNS, GLOBAL_COLUMNS,
                     GROUP_LABELS, GROUP_ORDER)
from .panel import InstrumentPanel, PanelResult

# --------------------------------------------------------------------------- 常量
QUEUE_POLL_MS = 100          # 主线程消费队列的间隔（毫秒）
APP_TITLE = "境外 ETF 牛熊信号工具"

#: 5 个 ETF 分组页签（顺序 = config.GROUP_ORDER）
ETF_GROUP_TABS: Tuple[str, ...] = tuple(GROUP_ORDER)
#: 9 个页签的固定顺序 —— 验收项 5：指数页在红利低波之后、宏观之前
TAB_ORDER: Tuple[str, ...] = ETF_GROUP_TABS + ("index", "global_index", "macro",
                                              "fedwatch", "prediction", "source_status")
#: 使用「标的表格」的页签（其余页签用动态列）
PANEL_TABS: Tuple[str, ...] = ETF_GROUP_TABS + ("index",)

# --------------------------------------------------------------------------- 配色
#: 当前生效的主题（由 apply_theme() 在切换时更新；默认经典浅色）
_current_theme = themes.get_theme(themes.DEFAULT_THEME)

COLOR_UP = _current_theme.up            # 涨 = 红（A 股习惯）
COLOR_DOWN = _current_theme.down        # 跌 = 绿
COLOR_FLAT = _current_theme.flat
COLOR_BUY = _current_theme.buy          # 买点 / 底背离
COLOR_SELL = _current_theme.sell        # 卖点 / 顶背离
COLOR_INSUFFICIENT = _current_theme.insufficient
BG_BUY = _current_theme.bg_buy
BG_SELL = _current_theme.bg_sell
BG_GRAY = _current_theme.bg_gray

#: 语义键 -> 颜色槽位名（供 Table 在渲染时按当前主题解析实际颜色）
#: 注意：这两个字典保持「颜色值」语义（指向当前主题的实际色），
#: 由 set_active_theme() 在换肤时重新填充，以兼容既有测试与引用。
_CHG_FG = {"up": COLOR_UP, "down": COLOR_DOWN, "flat": COLOR_FLAT, "unknown": None}
_SIG_FG = {"buy": COLOR_BUY, "sell": COLOR_SELL, "insufficient": COLOR_INSUFFICIENT,
           "error": COLOR_INSUFFICIENT, "none": None}
_SIG_BG = {"buy": BG_BUY, "sell": BG_SELL, "insufficient": BG_GRAY, "error": BG_GRAY,
           "none": None}


def set_active_theme(key: str):
    """切换全局当前主题，并同步旧式颜色常量（兼容既有引用）。"""
    global _current_theme, COLOR_UP, COLOR_DOWN, COLOR_FLAT
    global COLOR_BUY, COLOR_SELL, COLOR_INSUFFICIENT, BG_BUY, BG_SELL, BG_GRAY
    _current_theme = themes.get_theme(key)
    COLOR_UP = _current_theme.up
    COLOR_DOWN = _current_theme.down
    COLOR_FLAT = _current_theme.flat
    COLOR_BUY = _current_theme.buy
    COLOR_SELL = _current_theme.sell
    COLOR_INSUFFICIENT = _current_theme.insufficient
    BG_BUY = _current_theme.bg_buy
    BG_SELL = _current_theme.bg_sell
    BG_GRAY = _current_theme.bg_gray
    # 同步语义字典（保持「值即颜色」的既有契约）
    global _CHG_FG, _SIG_FG, _SIG_BG
    _CHG_FG = {"up": COLOR_UP, "down": COLOR_DOWN, "flat": COLOR_FLAT,
               "unknown": None}
    _SIG_FG = {"buy": COLOR_BUY, "sell": COLOR_SELL,
               "insufficient": COLOR_INSUFFICIENT,
               "error": COLOR_INSUFFICIENT, "none": None}
    _SIG_BG = {"buy": BG_BUY, "sell": BG_SELL, "insufficient": BG_GRAY,
               "error": BG_GRAY, "none": None}
    return _current_theme

TREND_LABELS = (("bull", "牛市"), ("bear", "熊市"), ("strong", "股价强势"),
                ("weak", "股价弱势"), ("good_buy", "好的买点"), ("good_sell", "好的卖点"))
CHAN_LABELS = {"B1": "缠论第一买点", "B2": "缠论第二买点", "B3": "缠论第三买点",
               "S1": "缠论第一卖点", "S2": "缠论第二卖点"}
CHAN_NOTE = "规则近似：不声称完整复原缠师 108 篇，中枢为三段连续区间价格交集的近似。"
DIV_LABELS = {"bottom": "底背离", "top": "顶背离"}

STATUS_COLUMNS = ("类别", "数据源/标的", "结果", "命中", "耗时ms", "数据时间",
                  "失败分类", "失败原因", "备注")


# =========================================================================== 工具函数
def display_width(text: str) -> int:
    """按东亚全角字符计 2 的显示宽度（用于自动列宽）。"""
    total = 0
    for ch in str(text):
        total += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return total


def fmt_num(value: Any, digits: int = 3) -> str:
    """数值格式化；缺失一律「—」（禁止用 0 冒充真实值）。"""
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return str(value)
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def fmt_pct(value: Any, digits: int = 2) -> str:
    """百分比带正负号；缺失 =「—」。"""
    if value is None or value == "":
        return "—"
    try:
        return f"{float(value) * 100:+,.{digits}f}%"
    except (TypeError, ValueError):
        return str(value)


def fmt_volume(value: Any) -> str:
    """成交量（手）：>=1 万手显示为万手。"""
    if value is None or value == "":
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(v) >= 1e8:
        return f"{v / 1e8:,.2f}亿手"
    if abs(v) >= 1e4:
        return f"{v / 1e4:,.2f}万手"
    return f"{v:,.0f}手"


def fmt_time(value: Any) -> str:
    """数据时间：ISO 串 →「YYYY-MM-DD HH:MM」；缺失 =「不可用」。"""
    if not value:
        return "不可用"
    text = str(value)
    if len(text) >= 16 and text[10] == "T":
        return text[:16].replace("T", " ")
    return text


def signal_state(sig: Any) -> str:
    """SignalResult.triggered → 中文状态（None 明确为「数据不足」）。"""
    if sig is None:
        return "数据不足"
    triggered = getattr(sig, "triggered", None)
    if triggered is True:
        return "触发"
    if triggered is False:
        return "未触发"
    return "数据不足"


def change_kind(panel: InstrumentPanel) -> str:
    """涨跌分类：up / down / flat / unknown（决定前景色）。"""
    pct = panel.change_pct
    if pct is None:
        return "unknown"
    try:
        value = float(pct)
    except (TypeError, ValueError):
        return "unknown"
    if value > 0:
        return "up"
    if value < 0:
        return "down"
    return "flat"


def _has_divergence(events: Sequence[Dict[str, Any]], kind: str) -> bool:
    for event in events or ():
        if isinstance(event, dict) and event.get("kind") == kind and not event.get("expired"):
            return True
    return False


def _active(container: Dict[str, Any], key: str) -> bool:
    sig = (container or {}).get(key)
    return getattr(sig, "triggered", None) is True


def signal_kind(panel: InstrumentPanel) -> str:
    """信号分类：buy / sell / insufficient / error / none（决定行底色）。"""
    if (any(_active(panel.trend, k) for k in ("good_buy",))
            or any(_active(panel.chan, k) for k in ("B1", "B2", "B3"))
            or _has_divergence(panel.macd_daily, "bottom")
            or _has_divergence(panel.macd_weekly, "bottom")):
        return "buy"
    if (any(_active(panel.trend, k) for k in ("good_sell",))
            or any(_active(panel.chan, k) for k in ("S1", "S2"))
            or _has_divergence(panel.macd_daily, "top")
            or _has_divergence(panel.macd_weekly, "top")):
        return "sell"
    if panel.errors:
        return "error"
    signals = list(panel.trend.values()) + list(panel.chan.values())
    if not signals or panel.insufficient():
        return "insufficient"
    if not panel.ok:
        return "error"
    return "none"


def _trend_text(panel: InstrumentPanel) -> str:
    sigs = panel.trend or {}
    if not sigs:
        return "不可用（见备注）"
    active = panel.active_trend_names()
    if active:
        return "、".join(active)
    if all(getattr(s, "triggered", None) is None for s in sigs.values()):
        return "数据不足"
    return "中性"


def _trade_text(panel: InstrumentPanel) -> str:
    """交易信号文本。买点带路径标注（路径A=站上回踩，路径B=优质上涨后充分调整）。"""
    sigs = panel.trend or {}
    active = panel.active_trade_names()
    if active:
        return "、".join(active)
    if not sigs:
        return "不可用（见备注）"
    picked = [sigs.get("good_buy"), sigs.get("good_sell")]
    if all(s is not None and s.triggered is None for s in picked):
        return "数据不足"
    return "无"


def _chan_text(panel: InstrumentPanel) -> str:
    active = panel.active_chan_names()
    if active:
        return "、".join(active)
    if not panel.chan:
        return "不可用（见备注）"
    if all(getattr(s, "triggered", None) is None for s in panel.chan.values()):
        return "数据不足"
    return "无"


def _divergence_text(events: Sequence[Dict[str, Any]], ok: bool) -> str:
    if not events:
        return "无" if ok else "不可用（见备注）"
    parts: List[str] = []
    for event in events:
        if not isinstance(event, dict):
            parts.append(str(event))
            continue
        kind = DIV_LABELS.get(event.get("kind", ""), event.get("kind", "?"))
        seg = f"{kind} {event.get('pivot1_date', '?')}→{event.get('pivot2_date', '?')}"
        seg += f" 确认{event.get('confirm_date', '?')}"
        if event.get("expired"):
            seg += "（已失效）"
        parts.append(seg)
    return "；".join(parts)


def panel_note(panel: InstrumentPanel) -> str:
    """失败/缺失原因摘要（错误分类 + 备注 + 上市日期/净值说明）。"""
    parts: List[str] = []
    for err in panel.errors or []:
        if isinstance(err, dict):
            label = err.get("label") or err.get("kind") or "错误"
            provider = f"[{err['provider']}]" if err.get("provider") else ""
            parts.append(f"{label}{provider}：{err.get('message', '')}")
        else:
            parts.append(str(err))
    parts.extend(str(n) for n in (panel.notes or []))
    if panel.listing_date is None and panel.listing_date_note:
        parts.append(f"上市日期：{panel.listing_date_note}")
    if panel.nav is None and panel.nav_note:
        parts.append(f"场外净值：{panel.nav_note}")
    if panel.premium_rate is None and panel.premium_note and panel.premium_note != panel.nav_note:
        parts.append(f"折溢价：{panel.premium_note}")
    if panel.is_index and panel.substitute_reason:
        parts.append(f"替代说明：{panel.substitute_reason}")
    seen: List[str] = []
    for item in parts:
        item = item.strip().replace(chr(10), " ")
        if item and item not in seen:
            seen.append(item)
    text = "；".join(seen)
    return text[:200] + "…" if len(text) > 200 else text


def panel_cells(panel: InstrumentPanel) -> Dict[str, str]:
    """表格一行（列 key → 显示文本）。缺失值一律显式标注，不留空白。"""
    ops = panel.sources_used or []
    return {
        "name": panel.name or "（无名称）",
        "code": panel.code,
        "market": panel.market or "—",
        "listing_date": panel.listing_date or "—",
        "establish_date": panel.establish_date or "—",
        "last_price": fmt_num(panel.last_price, 3),
        "change_pct": fmt_pct(panel.change_pct),
        "volume_today": fmt_volume(panel.volume_today),
        "avg_volume_60d": fmt_volume(panel.avg_volume_60d),
        "nav": fmt_num(panel.nav, 4),
        "premium_rate": fmt_pct(panel.premium_rate),
        "ma20": fmt_num(panel.ma20, 3),
        "ma250": fmt_num(panel.ma250, 3),
        "macd": "—" if (panel.dif is None and panel.dea is None)
                else f"{fmt_num(panel.dif, 4)} / {fmt_num(panel.dea, 4)}",
        "trend": _trend_text(panel),
        "trade": _trade_text(panel),
        "div_daily": _divergence_text(panel.macd_daily, panel.ok),
        "div_weekly": _divergence_text(panel.macd_weekly, panel.ok),
        "chan": _chan_text(panel),
        "data_time": fmt_time(panel.data_time),
        "source": "／".join(str(s) for s in ops) if ops else "不可用",
        "note": panel_note(panel) or ("正常" if panel.ok else "失败：未提供原因"),
        "substitute": ("替代 " + panel.substitute_of) if panel.substitute_of else "无替代",
    }


def panel_sort_values(panel: InstrumentPanel) -> Dict[str, Any]:
    """每列的排序键（数值列用真实数值，缺失为 None → 排在最后）。"""
    return {
        "name": panel.name, "code": panel.code, "market": panel.market,
        "listing_date": panel.listing_date, "establish_date": panel.establish_date,
        "last_price": panel.last_price, "change_pct": panel.change_pct,
        "volume_today": panel.volume_today, "avg_volume_60d": panel.avg_volume_60d,
        "nav": panel.nav, "premium_rate": panel.premium_rate,
        "ma20": panel.ma20, "ma250": panel.ma250, "dif": panel.dif, "dea": panel.dea,
        "macd": panel.dif, "trend": _trend_text(panel), "trade": _trade_text(panel),
        "div_daily": len(panel.macd_daily or ()), "div_weekly": len(panel.macd_weekly or ()),
        "chan": _chan_text(panel), "data_time": panel.data_time,
        "source": "／".join(panel.sources_used or ()), "note": panel_note(panel),
        "substitute": panel.substitute_of or "",
    }


def panel_row(panel: InstrumentPanel, index: int, group: str) -> Dict[str, Any]:
    """构造 Table.set_rows 需要的行结构。"""
    return {
        "id": f"{group}:{panel.code}",
        "cells": dict(panel_cells(panel), idx=str(index)),
        "sort": dict(panel_sort_values(panel), idx=index),
        "tag": (change_kind(panel), signal_kind(panel)),
        "payload": panel,
    }


def panel_columns(with_substitute: bool = False) -> Tuple[Tuple[str, str, str], ...]:
    """标的表格列定义：(key, 列头, 对齐)。口径与 Excel 导出一致，缺失列显式标注。"""
    cols: List[Tuple[str, str, str]] = [
        ("idx", "序号", "center"),
        ("name", "名称", "w"),
        ("code", "代码", "center"),
        ("market", "市场", "center"),
        ("listing_date", "上市日期", "center"),
        ("establish_date", "成立日期", "center"),
        ("last_price", "最新价", "e"),
        ("change_pct", "涨跌幅%", "e"),
        ("volume_today", "当日成交量", "e"),
        ("avg_volume_60d", "近60日均量", "e"),
        ("nav", "场外净值", "e"),
        ("premium_rate", "折溢价%", "e"),
        ("ma20", "MA20", "e"),
        ("ma250", "MA250", "e"),
        ("macd", "DIF / DEA", "e"),
        ("trend", "趋势信号", "w"),
        ("trade", "交易信号", "w"),
        ("div_daily", "日线背离", "w"),
        ("div_weekly", "周线背离", "w"),
        ("chan", "缠论信号", "w"),
        ("data_time", "数据时间", "center"),
        ("source", "来源", "w"),
        ("note", "备注/失败原因", "w"),
    ]
    if with_substitute:
        cols.append(("substitute", "替代说明", "w"))
    return tuple(cols)


# =========================================================================== 详情窗文本
def _fmt_evidence_value(value: Any) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return f"{value:,.4f}"
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def _evidence_line(evidence: Dict[str, Any], limit: int = 10) -> str:
    if not evidence:
        return "    证据：无"
    items = [(k, v) for k, v in evidence.items() if k not in ("reasons", "label")]
    text = "，".join(f"{k}={_fmt_evidence_value(v)}" for k, v in items[:limit])
    return f"    证据：{text}" if text else "    证据：无"


def _signal_block(title: str, sig: Any) -> List[str]:
    if sig is None:
        return [f"[{title}] 数据不足：本次未产出该信号", "", ""]
    lines = [f"[{title}] {signal_state(sig)}"
             f"　触发日：{getattr(sig, 'trigger_date', None) or '—'}"
             f"　失效日：{getattr(sig, 'invalid_date', None) or '—'}"
             f"　置信度：{getattr(sig, 'confidence', None) or '—'}"
             f"　状态：{getattr(sig, 'status', '') or '—'}"]
    lines.append(_evidence_line(getattr(sig, "evidence", {}) or {}))
    note = (getattr(sig, "note", "") or "").replace(chr(10), " ")
    if note:
        lines.append(f"    备注：{note}")
    return lines


def build_detail_text(panel: InstrumentPanel) -> str:
    """详情窗文本：证据链（信号触发日 / 证据值 / 失效日 / 备注）。"""
    group_label = GROUP_LABELS.get(panel.group, panel.group or "—")
    lines: List[str] = [
        f"标的：{panel.name or '（无名称）'}（{panel.code}）　分组：{group_label}",
        f"市场：{panel.market or '—'}　行情代码：{panel.quote_symbol or '—'}　"
        f"面板状态：{'成功' if panel.ok else '失败/数据不足'}",
        f"最新价：{fmt_num(panel.last_price, 3)}　涨跌幅：{fmt_pct(panel.change_pct)}　"
        f"当日成交量：{fmt_volume(panel.volume_today)}　近60日均量：{fmt_volume(panel.avg_volume_60d)}",
        f"MA20：{fmt_num(panel.ma20, 3)}　MA250：{fmt_num(panel.ma250, 3)}　"
        f"DIF：{fmt_num(panel.dif, 4)}　DEA：{fmt_num(panel.dea, 4)}",
        f"数据时间：{fmt_time(panel.data_time)}　行情源：{panel.quote_source or '不可用'}　"
        f"K线源：{panel.kline_source or '不可用'}　来源链：{'／'.join(panel.sources_used) or '不可用'}",
        f"上市日期：{panel.listing_date or '不可用'}"
        f"（{panel.listing_date_note or '无补充说明'}）　成立日期：{panel.establish_date or '不可用'}",
        f"场外净值：{fmt_num(panel.nav, 4)}（{panel.nav_date or '日期不可用'}）　"
        f"折溢价率：{fmt_pct(panel.premium_rate)}　说明：{panel.premium_note or panel.nav_note or '—'}",
    ]
    if panel.is_index:
        lines.append(f"指数代码：{panel.index_code or panel.code}　"
                     f"指数名称：{panel.index_name or panel.name or '—'}　"
                     f"替代关系：{panel.substitute_of or '无替代（使用原指数代码）'}"
                     f"{'；' + panel.substitute_reason if panel.substitute_reason else ''}")
    lines += ["", "--- 六类均线信号（趋势 / 交易）---"]
    for key, label in TREND_LABELS:
        lines += _signal_block(label, panel.trend.get(key))
    lines += ["", f"--- 缠论买卖点（{CHAN_NOTE}）---"]
    for key, label in CHAN_LABELS.items():
        lines += _signal_block(label, panel.chan.get(key))
    for title, events in (("日线 MACD 背离", panel.macd_daily), ("周线 MACD 背离", panel.macd_weekly)):
        lines += ["", f"--- {title} ---"]
        if not events:
            lines.append("无事件" if panel.ok else "不可用（数据不足或计算失败，见下方备注/错误）")
            continue
        for i, event in enumerate(events, 1):
            if not isinstance(event, dict):
                lines.append(f"{i}. {event}")
                continue
            lines.append(
                f"{i}. {DIV_LABELS.get(event.get('kind', ''), event.get('kind', '?'))}"
                f"（{event.get('signal', '?')}，周期 {event.get('timeframe', '?')}）"
                f"　pivot1 {event.get('pivot1_date', '?')} 价{_fmt_evidence_value(event.get('pivot1_price'))}"
                f"/DIF {_fmt_evidence_value(event.get('pivot1_dif'))}"
                f"　pivot2 {event.get('pivot2_date', '?')} 价{_fmt_evidence_value(event.get('pivot2_price'))}"
                f"/DIF {_fmt_evidence_value(event.get('pivot2_dif'))}")
            lines.append(
                f"    触发日（确认）：{event.get('confirm_date', '?')}"
                f"　触发方式：{event.get('trigger', '?')}"
                f"　失效日：{event.get('invalid_date') or '—'}"
                f"　已失效：{'是' if event.get('expired') else '否'}"
                f"　距 pivot2：{event.get('bars_since_pivot2', '?')} 根")
            lines.append(f"    原因：{event.get('reason', '—')}")
    lines += ["", "--- 备注 ---"]
    lines += [f"· {n}" for n in (panel.notes or [])] or ["· 无"]
    lines += ["", "--- 错误明细（失败必须给出原因）---"]
    if panel.errors:
        for err in panel.errors:
            if isinstance(err, dict):
                provider = f"[{err['provider']}]" if err.get("provider") else ""
                lines.append(f"· [{err.get('label') or err.get('kind') or '错误'}]{provider} "
                             f"{err.get('message', '')}")
                if err.get("detail"):
                    lines.append(f"    细节：{_fmt_evidence_value(err['detail'])}")
                for att in err.get("attempts") or ():
                    lines.append(f"    源尝试：{_fmt_evidence_value(att)}")
            else:
                lines.append(f"· {err}")
    else:
        lines.append("· 无")
    lines += ["", DISCLAIMER]
    return chr(10).join(lines)


# =========================================================================== 状态栏摘要
def _failure_brief(failures: Sequence[Dict[str, Any]], limit: int = 3) -> str:
    parts: List[str] = []
    for item in list(failures)[:limit]:
        code = item.get("code", "?")
        name = item.get("name", "")
        errors = item.get("errors") or []
        reason = ""
        if errors and isinstance(errors[0], dict):
            first = errors[0]
            reason = f"{first.get('label') or first.get('kind') or '错误'}：{first.get('message', '')}"
        if not reason:
            reason = "未提供原因"
        parts.append(f"{name}({code}) {reason}".strip())
    more = len(failures) - len(parts)
    text = "；".join(parts)
    if more > 0:
        text += f"；另有 {more} 个（见「数据源状态」页）"
    return text


def data_time_span(panels: Sequence[InstrumentPanel]) -> str:
    """本次结果中所有标的的数据时间范围（失败时也要能说出数据时间）。"""
    times = sorted(str(p.data_time) for p in panels if p.data_time)
    if not times:
        return "数据时间：不可用（无任何标的返回时间戳）"
    return f"数据时间：{fmt_time(times[0])} ~ {fmt_time(times[-1])}"


def summarize_result(result: PanelResult) -> str:
    """状态栏文案：本次耗时 / 成功与失败标的数 / 涨跌家数 / 失败原因摘要。"""
    panels = list((result.panels or {}).values())
    ok = sum(1 for p in panels if p.ok)
    failed = len(panels) - ok
    up = sum(1 for p in panels if p.change_pct is not None and p.change_pct > 0)
    down = sum(1 for p in panels if p.change_pct is not None and p.change_pct < 0)
    flat = sum(1 for p in panels if p.change_pct is not None and p.change_pct == 0)
    unknown = len(panels) - up - down - flat
    parts = [
        f"本次耗时 {result.elapsed_seconds:.1f}s",
        f"成功 {ok} / 失败 {failed}（共 {len(panels)} 个标的）",
        f"涨 {up} 跌 {down} 平 {flat}" + (f" 无行情 {unknown}" if unknown else ""),
        data_time_span(panels),
    ]
    if result.failures:
        parts.append("失败原因：" + _failure_brief(result.failures))
    else:
        parts.append("失败原因：无")
    if result.warnings:
        parts.append(f"提示 {len(result.warnings)} 条（见「数据源状态」页）")
    if not panels:
        parts.append("未返回任何标的：请检查 universe.json 与数据源可用性")
    return " ｜ ".join(parts)


def group_info_text(group: str, panels: Sequence[InstrumentPanel]) -> str:
    """每个页签顶部的说明（空分组也要说清原因）。"""
    label = GROUP_LABELS.get(group, group)
    legend = "颜色：涨红/跌绿；底色 买点·底背离=浅绿、卖点·顶背离=浅红、数据不足/失败=浅灰。"
    if not panels:
        return (f"{label}：本次更新没有该分组的标的。"
                f"可能原因：universe.json 缺少该分组，或该分组标的全部未返回。{legend}")
    failed = sum(1 for p in panels if not p.ok)
    return (f"{label}：{len(panels)} 个标的（失败/数据不足 {failed} 个）。双击任意行查看证据链。{legend}")


def status_rows(result: PanelResult) -> List[Dict[str, str]]:
    """「数据源状态」页的行：逐源记录 + 失败标的 + 提示。"""
    rows: List[Dict[str, str]] = []
    summary = result.source_summary or {}
    attempts = summary.get("rows") if isinstance(summary, dict) else None
    if isinstance(attempts, list) and attempts:
        for att in attempts:
            if not isinstance(att, dict):
                continue
            rows.append({
                "类别": str(att.get("category", "")),
                "数据源/标的": str(att.get("provider", "")),
                "结果": "成功" if att.get("ok") else "失败",
                "命中": "是" if att.get("hit") else "否",
                "耗时ms": str(att.get("elapsed_ms", "")),
                "数据时间": str(att.get("data_time", "") or "不可用"),
                "失败分类": str(att.get("error_kind", "")),
                "失败原因": str(att.get("error_message", "")),
                "备注": str(att.get("note", "")),
            })
    elif isinstance(summary, dict) and summary:
        rows.append({
            "类别": "汇总",
            "数据源/标的": f"{summary.get('attempts', '?')} 次尝试",
            "结果": f"成功 {summary.get('ok', '?')} / 失败 {summary.get('failed', '?')}",
            "命中": str(summary.get("hits", "")), "耗时ms": "",
            "数据时间": str(summary.get("generated_at", "") or "不可用"),
            "失败分类": "", "失败原因": "",
            "备注": "source_summary 未提供逐条记录（datasource.status_summary 形态见 api-contract 第 2 节）",
        })
    else:
        rows.append({"类别": "汇总", "数据源/标的": "—", "结果": "无记录", "命中": "",
                     "耗时ms": "", "数据时间": "不可用", "失败分类": "", "失败原因": "",
                     "备注": "本次更新没有数据源状态记录"})
    for fail in result.failures or ():
        errors = fail.get("errors") or []
        first = errors[0] if errors and isinstance(errors[0], dict) else {}
        rows.append({
            "类别": f"标的失败（{GROUP_LABELS.get(fail.get('group', ''), fail.get('group', '—'))}）",
            "数据源/标的": f"{fail.get('name', '')}({fail.get('code', '?')})",
            "结果": "失败", "命中": "否", "耗时ms": "",
            "数据时间": str(fail.get("data_time", "") or "不可用"),
            "失败分类": str(first.get("label") or first.get("kind") or "未分类"),
            "失败原因": str(first.get("message") or "未提供原因"),
            "备注": "详见该标的详情窗",
        })
    for warning in result.warnings or ():
        rows.append({"类别": "提示", "数据源/标的": "—", "结果": "—", "命中": "",
                     "耗时ms": "", "数据时间": "不可用", "失败分类": "", "失败原因": "",
                     "备注": str(warning)})
    return rows


# =========================================================================== 默认依赖
def default_pipeline_factory():
    """默认 Pipeline 工厂：延迟导入（pipeline.py 由 Lead 并行开发，可能尚未落地）。"""
    from .pipeline import Pipeline  # 延迟导入：本模块 import 时不得依赖它存在
    return Pipeline()


#: excel_export 的入口名（已冻结：docs/api-contract.md 第4节 / excel_export.export）
EXPORT_ENTRYPOINTS = ("export", "export_panel", "export_workbook", "export_to_excel")


def default_exporter(result: PanelResult, path: Path) -> Path:
    """默认导出器：延迟导入 excel_export；未生成文件时明确报错，绝不静默成功。

    按冻结契约调用 excel_export.export(result, path, macro, prediction, source_status)，
    把 PanelResult 里已取到的宏观/预测/数据源状态一并写入（不丢弃已获得的数据）。
    """
    from . import excel_export  # 延迟导入
    target = Path(path)
    for name in EXPORT_ENTRYPOINTS:
        fn = getattr(excel_export, name, None)
        if callable(fn):
            out = Path(fn(result, target, getattr(result, "macro", None),
                          getattr(result, "prediction", None),
                          getattr(result, "source_summary", None)) or target)
            if not out.exists():
                raise RuntimeError(f"excel_export.{name} 未生成文件：{out}")
            return out
    raise RuntimeError("excel_export 未提供可用导出入口（尝试过：" + "、".join(EXPORT_ENTRYPOINTS) + "）")


def default_export_path() -> Path:
    config.ensure_dirs()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    return config.REPORT_DIR / f"etf_panel_{stamp}.xlsx"


# =========================================================================== 表格控件
def _sort_key(value: Any):
    """排序键：数值优先、缺失排最后、文本按字符串（三分量类型稳定）。"""
    if value is None or value == "":
        return (1, 0, 0.0)
    if isinstance(value, bool):
        return (0, 1, str(value))
    if isinstance(value, (int, float)):
        return (0, 0, float(value))
    text = str(value).strip()
    cleaned = text.replace(",", "").replace("%", "").replace("+", "")
    if cleaned not in ("", "-", "—"):
        try:
            return (0, 0, float(cleaned))
        except ValueError:
            pass
    return (0, 1, text)


class Table:
    """ttk.Treeview 封装：点列头排序、自动列宽、行配色、双击回调。

    Tk 8.6 的 ttk.Treeview 只支持**行级** tag（cell_tag_configure 需要 Tk 8.7+），
    因此配色口径为：前景色 = 涨红/跌绿（无行情时用信号色），
    底色 = 信号色（买点/底背离浅绿、卖点/顶背离浅红、数据不足/失败浅灰）。
    """

    def __init__(self, parent: tk.Misc, columns: Sequence[Tuple[str, str, str]],
                 on_row_double: Optional[Callable[[Dict[str, Any]], None]] = None,
                 height: int = 10):
        self._columns: List[Tuple[str, str, str]] = list(columns)
        self._rows: List[Dict[str, Any]] = []
        self._by_id: Dict[str, Dict[str, Any]] = {}
        self.sort_col: Optional[str] = None
        self.sort_reverse = False
        self.on_row_double = on_row_double

        self.frame = ttk.Frame(parent)
        self.frame.rowconfigure(0, weight=1)
        self.frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(self.frame, columns=[c[0] for c in self._columns],
                                 show="headings", height=height, selectmode="browse")
        self.vsb = ttk.Scrollbar(self.frame, orient="vertical", command=self.tree.yview)
        self.hsb = ttk.Scrollbar(self.frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=self.vsb.set, xscrollcommand=self.hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.vsb.grid(row=0, column=1, sticky="ns")
        self.hsb.grid(row=1, column=0, sticky="ew")
        self._apply_columns()
        self.tree.bind("<Double-1>", self._on_double)

    # ---------------------------------------------------------------- 列
    def _apply_columns(self) -> None:
        keys = [c[0] for c in self._columns]
        self.tree.configure(columns=keys)
        for key, heading, anchor in self._columns:
            mark = ""
            if key == self.sort_col:
                mark = " ▼" if self.sort_reverse else " ▲"
            self.tree.heading(key, text=heading + mark, command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=110, minwidth=48, anchor=anchor, stretch=False)

    def set_columns(self, columns: Sequence[Tuple[str, str, str]]) -> None:
        """动态列（宏观/预测市场/数据源状态的行结构来自其它模块）。"""
        self._columns = list(columns)
        self.sort_col = None
        self.sort_reverse = False
        self._apply_columns()
        self.render()

    # ---------------------------------------------------------------- 行
    def set_rows(self, rows: Sequence[Dict[str, Any]]) -> None:
        self._rows = list(rows)
        self._by_id = {row["id"]: row for row in self._rows}
        self._sort_rows()
        self.render()

    def row_count(self) -> int:
        return len(self._rows)

    def render(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for pos, row in enumerate(self._rows):
            cells = row.get("cells", {})
            values = [str(pos + 1) if key == "idx" else cells.get(key, "")
                      for key, _heading, _anchor in self._columns]
            chg, sig = row.get("tag", ("unknown", "none"))
            self.tree.insert("", "end", iid=row["id"], values=values, tags=(self._row_tag(chg, sig),))
        self.autosize()

    def autosize(self) -> None:
        """自动列宽：按东亚显示宽度估算（全角算 2），夹在 56~360 px。"""
        for key, heading, _anchor in self._columns:
            width = display_width(heading)
            if key != "idx":
                for row in self._rows:
                    width = max(width, display_width(str(row.get("cells", {}).get(key, ""))))
            self.tree.column(key, width=max(56, min(360, int(width * 7.6) + 26)))

    def _row_tag(self, chg: str, sig: str) -> str:
        """按「当前主题」生成行着色 tag。

        主题切换后需调用 refresh_tags() 让已有 tag 用新颜色重配。
        """
        th = _current_theme
        # tag 名保持稳定（不含主题前缀）：换肤只改颜色，不改 tag 标识，
        # 避免破坏既有契约与测试（test_gui_smoke 断言 tag 名为 r_<chg>_<sig>）。
        name = f"r_{chg}_{sig}"
        # 前景：涨跌优先，其次信号；背景：只用买/卖/灰
        fg_map = {"up": th.up, "down": th.down, "flat": th.flat,
                  "buy": th.buy, "sell": th.sell, "insufficient": th.insufficient}
        bg_map = {"buy": th.bg_buy, "sell": th.bg_sell, "gray": th.bg_gray}
        fg_key = chg if chg in fg_map else (sig if sig in fg_map else None)
        bg_key = {"buy": "buy", "sell": "sell"}.get(sig)
        if sig in ("insufficient", "error"):
            bg_key = "gray"
        options: Dict[str, str] = {"background": th.surface}
        if fg_key and fg_key in fg_map:
            options["foreground"] = fg_map[fg_key]
        else:
            options["foreground"] = th.text
        if bg_key and bg_key in bg_map:
            options["background"] = bg_map[bg_key]
        self.tree.tag_configure(name, **options)
        return name

    def refresh_tags(self) -> None:
        """主题切换后重建所有行的 tag 颜色（不重建数据）。"""
        if not hasattr(self, "_row_tags"):
            return
        for row, (chg, sig) in zip(self._rows, self._row_tags):
            tag = self._row_tag(chg, sig)
            iid = self._id_of_row(row) if hasattr(self, "_id_of_row") else None
            if iid:
                try:
                    self.tree.item(iid, tags=(tag,))
                except tk.TclError:
                    pass

    # ---------------------------------------------------------------- 排序
    def sort_by(self, key: str) -> None:
        if self.sort_col == key:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_col, self.sort_reverse = key, False
        self._sort_rows()
        self._apply_columns()
        self.render()

    def _sort_rows(self) -> None:
        """排序：缺失值（None/空/不可用）无论升序还是降序都排在最后。"""
        if self.sort_col is None:
            return
        column = self.sort_col
        present: List[Dict[str, Any]] = []
        missing: List[Dict[str, Any]] = []
        for row in self._rows:
            key = _sort_key(row.get("sort", {}).get(column))
            (missing if key[0] else present).append(row)
        present.sort(key=lambda row: _sort_key(row.get("sort", {}).get(column)),
                     reverse=self.sort_reverse)
        self._rows = present + missing

    def values_of(self, column: str) -> List[str]:
        """当前显示顺序下某一列的文本（测试与调试用）。"""
        index = [c[0] for c in self._columns].index(column)
        return [self.tree.item(iid, "values")[index] for iid in self.tree.get_children()]

    # ---------------------------------------------------------------- 交互
    def _on_double(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y) if hasattr(event, "y") else ""
        if not iid or self.on_row_double is None:
            return
        row = self._by_id.get(iid)
        if row is not None:
            self.on_row_double(row)


# =========================================================================== 样式
def _pick_font(root: tk.Tk) -> str:
    """选一个可用的中文界面字体。"""
    families = set(tkfont.families(root))
    if "Microsoft YaHei UI" in families:
        return "Microsoft YaHei UI"
    if "Microsoft YaHei" in families:
        return "Microsoft YaHei"
    return tkfont.nametofont("TkDefaultFont").cget("family")


def setup_style(root: tk.Tk, theme=None) -> ttk.Style:
    """建立/刷新 ttk 样式。可重复调用以切换主题（不销毁窗口）。"""
    from .themes import get_theme
    th = theme or get_theme(DEFAULT_THEME)

    style = ttk.Style(root)
    try:
        # vista 主题下 Treeview 行底色不生效，clam 保证信号配色可见
        style.theme_use("clam")
    except tk.TclError:
        pass

    family = _pick_font(root)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(family=family, size=9)
        except tk.TclError:
            continue

    # ---- 基础面 ----
    root.configure(background=th.bg)
    style.configure(".", background=th.bg, foreground=th.text,
                    fieldbackground=th.surface, bordercolor=th.border,
                    darkcolor=th.surface, lightcolor=th.surface,
                    troughcolor=th.surface_alt, focuscolor=th.accent)
    style.configure("TFrame", background=th.bg)
    style.configure("TLabel", background=th.bg, foreground=th.text)
    style.configure("TLabelframe", background=th.bg, bordercolor=th.border)
    style.configure("TLabelframe.Label", background=th.bg, foreground=th.accent)

    # ---- 按钮 ----
    style.configure("TButton", background=th.surface, foreground=th.text,
                    bordercolor=th.border, focuscolor=th.accent, padding=(10, 5))
    style.map("TButton",
              background=[("active", th.accent), ("pressed", th.accent_hover),
                          ("disabled", th.surface_alt)],
              foreground=[("active", th.select_fg), ("pressed", th.select_fg),
                          ("disabled", th.insufficient)])

    # ---- 页签 ----
    style.configure("TNotebook", background=th.bg, bordercolor=th.border)
    style.configure("TNotebook.Tab", background=th.surface_alt, foreground=th.text_muted,
                    padding=(14, 7), bordercolor=th.border)
    style.map("TNotebook.Tab",
              background=[("selected", th.surface), ("active", th.heading_bg)],
              foreground=[("selected", th.accent), ("active", th.text)])

    # ---- 表格 ----
    style.configure("Treeview", rowheight=23, font=(family, 9),
                    background=th.surface, fieldbackground=th.surface,
                    foreground=th.text, bordercolor=th.border)
    style.configure("Treeview.Heading", font=(family, 9, "bold"),
                    background=th.heading_bg, foreground=th.heading_fg,
                    relief="flat", bordercolor=th.border)
    style.map("Treeview.Heading", background=[("active", th.accent)],
              foreground=[("active", th.select_fg)])
    style.map("Treeview",
              background=[("selected", th.select_bg)],
              foreground=[("selected", th.select_fg)])

    # ---- 进度条 ----
    style.configure("Horizontal.TProgressbar", background=th.accent,
                    troughcolor=th.surface_alt, bordercolor=th.border,
                    lightcolor=th.accent, darkcolor=th.accent)

    # ---- 滚动条 ----
    style.configure("TScrollbar", background=th.surface_alt, troughcolor=th.bg,
                    bordercolor=th.border, arrowcolor=th.text_muted)

    # ---- 自定义语义样式 ----
    style.configure("Info.TLabel", background=th.bg, foreground=th.text_muted)
    style.configure("Status.TLabel", background=th.bg, foreground=th.text)
    style.configure("Disclaimer.TLabel", foreground=th.disclaimer_fg,
                    background=th.disclaimer_bg, padding=4)
    style.configure("Title.TLabel", background=th.bg, foreground=th.accent,
                    font=(family, 12, "bold"))
    return style


# =========================================================================== 主窗口
class EtfToolApp:
    """主窗口：主线程只做 Tk 更新，网络/计算在后台线程。

    参数
    ----
    root : tk.Tk
    pipeline_factory : Callable[[], Any]
        返回提供 run(progress=..., cancel=...) 与 group_names() 的对象；
        默认延迟导入 etf_tool.pipeline.Pipeline。
    exporter : Callable[[PanelResult, Path], Path]
        导出实现；默认延迟导入 etf_tool.excel_export。
    """

    def __init__(self, root: tk.Tk,
                 pipeline_factory: Optional[Callable[[], Any]] = None,
                 exporter: Optional[Callable[[PanelResult, Path], Path]] = None):
        self.root = root
        self._pipeline_factory = pipeline_factory or default_pipeline_factory
        self._exporter = exporter or default_exporter

        self.cancel_event = threading.Event()
        self.result: Optional[PanelResult] = None
        self.last_error: str = ""
        self.last_export_path: Optional[Path] = None
        self._queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._busy = False
        self._alive = True
        self._after_id: Optional[str] = None
        self._pipeline: Any = None
        self._update_started = 0.0
        self._tables: Dict[str, Table] = {}
        self._tab_frames: Dict[str, ttk.Frame] = {}
        self._info_labels: Dict[str, ttk.Label] = {}
        self._detail_windows: Dict[str, tk.Toplevel] = {}
        self._detail_texts: Dict[str, str] = {}
        #: 当前界面风格（可在 header 下拉切换）
        self._theme_key = themes.DEFAULT_THEME

        setup_style(self.root, themes.get_theme(self._theme_key))
        self.root.title(f"{APP_TITLE} — {DISCLAIMER}")
        self.root.geometry("1500x900")
        try:
            self.root.minsize(1024, 640)
        except tk.TclError:
            pass

        self.status_var = tk.StringVar(value="尚未更新数据：点击「更新数据」开始（网络与计算在后台线程执行）。")
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_text_var = tk.StringVar(value="空闲")

        self._build_header()
        self._build_toolbar()
        self._build_footer()
        self._build_notebook()
        self._set_busy(False)
        self._schedule_drain()

    # ---------------------------------------------------------------- 布局
    def _build_header(self) -> None:
        header = ttk.Frame(self.root, padding=(8, 6, 8, 0))
        header.pack(side="top", fill="x")
        ttk.Label(header, text=APP_TITLE, style="Title.TLabel").pack(side="left")
        ttk.Label(header, text=DISCLAIMER, style="Disclaimer.TLabel").pack(side="left", padx=12)

        # 主题切换（放右侧，不抢视觉焦点）
        self._theme_var = tk.StringVar(value=themes.get_theme(self._theme_key).label)
        picker = ttk.Combobox(header, textvariable=self._theme_var, state="readonly",
                              width=12, values=[themes.THEMES[k].label
                                                for k in themes.THEME_ORDER])
        picker.pack(side="right")
        ttk.Label(header, text="界面风格：", style="Info.TLabel").pack(side="right", padx=(0, 4))
        picker.bind("<<ComboboxSelected>>", self._on_theme_change)
        self._theme_picker = picker

    def _on_theme_change(self, _event=None) -> None:
        label = self._theme_var.get()
        key = next((k for k in themes.THEME_ORDER
                    if themes.THEMES[k].label == label), themes.DEFAULT_THEME)
        self.apply_theme(key)

    def apply_theme(self, key: str) -> None:
        """切换界面风格（不销毁窗口、不重跑数据）。"""
        th = themes.get_theme(key)
        self._theme_key = th.key
        set_active_theme(th.key)          # 同步旧式颜色常量
        setup_style(self.root, th)        # 重配 ttk 样式

        # 非 ttk 的原生 tk 控件需手动刷色
        try:
            self.root.configure(background=th.bg)
        except tk.TclError:
            pass
        for widget, kind in ((getattr(self, "log_text", None), "log"),
                             (None, None)):
            if widget is None:
                continue
            try:
                widget.configure(background=th.log_bg, foreground=th.log_fg,
                                 insertbackground=th.text)
            except tk.TclError:
                pass
        # 已打开的详情窗
        for win in list(getattr(self, "_detail_windows", {}).values()):
            try:
                win.configure(background=th.bg)
                txt = getattr(win, "_text_widget", None)
                if txt is not None:
                    txt.configure(background=th.detail_bg, foreground=th.text,
                                  insertbackground=th.text)
            except tk.TclError:
                pass
        # 表格行 tag 用新主题重配
        for table in self._tables.values():
            try:
                table.refresh_tags()
            except Exception:  # noqa: BLE001 换肤失败不应崩溃
                pass
        if hasattr(self, "_theme_var"):
            self._theme_var.set(th.label)
        try:
            self.status_var.set("界面风格已切换：%s —— %s" % (th.label, th.desc))
        except Exception:  # noqa: BLE001
            pass

    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self.root, padding=(8, 6))
        bar.pack(side="top", fill="x")
        self.update_button = ttk.Button(bar, text="更新数据", command=self.on_update)
        self.update_button.pack(side="left")
        self.export_button = ttk.Button(bar, text="导出 Excel", command=self.on_export)
        self.export_button.pack(side="left", padx=6)
        self.cancel_button = ttk.Button(bar, text="取消更新", command=self.on_cancel)
        self.cancel_button.pack(side="left")
        self.status_button = ttk.Button(bar, text="数据源状态", command=self.on_status)
        self.status_button.pack(side="left", padx=6)
        self.progress = ttk.Progressbar(bar, orient="horizontal", mode="determinate",
                                        maximum=100.0, variable=self.progress_var, length=320)
        self.progress.pack(side="left", padx=10)
        ttk.Label(bar, textvariable=self.progress_text_var, style="Info.TLabel").pack(side="left")

    def _build_footer(self) -> None:
        log_frame = ttk.LabelFrame(self.root, text="运行日志（含失败原因与数据时间）", padding=4)
        log_frame.pack(side="bottom", fill="x", padx=8, pady=(0, 4))
        self.log_text = tk.Text(log_frame, height=5, wrap="none", state="disabled")
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

        ttk.Label(self.root, textvariable=self.status_var, style="Status.TLabel", anchor="w",
                  justify="left", wraplength=1480).pack(side="bottom", fill="x", padx=10, pady=4)
        # 标题栏 + 底部都必须显示免责声明（任务书要求）
        self.footer_disclaimer = ttk.Label(self.root, text=DISCLAIMER, style="Disclaimer.TLabel",
                                           anchor="w")
        self.footer_disclaimer.pack(side="bottom", fill="x")

    def _build_notebook(self) -> None:
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(side="top", fill="both", expand=True, padx=8, pady=6)
        for key in TAB_ORDER:
            frame = ttk.Frame(self.notebook, padding=(4, 4))
            self.notebook.add(frame, text=GROUP_LABELS.get(key, key))
            self._tab_frames[key] = frame
            info = ttk.Label(frame, text="尚未更新数据：请点击「更新数据」。", anchor="w",
                             justify="left", style="Info.TLabel", wraplength=1400)
            info.pack(side="top", fill="x", pady=(0, 4))
            self._info_labels[key] = info
            if key in PANEL_TABS:
                table = Table(frame, panel_columns(with_substitute=(key == "index")),
                              on_row_double=self._open_detail_row)
            elif key == "global_index":
                table = Table(frame, tuple((c, c, "w") for c in GLOBAL_COLUMNS))
            elif key == "fedwatch":
                table = Table(frame, tuple((c, c, "w") for c in FED_COLUMNS))
            elif key == "macro":
                table = Table(frame, (("指标", "指标", "w"),))
            elif key == "prediction":
                table = Table(frame, (("项目", "项目", "w"),))
            else:
                table = Table(frame, tuple((c, c, "w") for c in STATUS_COLUMNS))
            table.frame.pack(side="top", fill="both", expand=True)
            self._tables[key] = table

    # ---------------------------------------------------------------- 对外（测试可用）
    def tab_labels(self) -> List[str]:
        return [self.notebook.tab(i, "text") for i in range(len(self.notebook.tabs()))]

    def table_for(self, key: str) -> Table:
        return self._tables[key]

    def select_tab(self, key: str) -> None:
        frame = self._tab_frames.get(key)
        if frame is not None:
            self.notebook.select(frame)

    @property
    def busy(self) -> bool:
        return self._busy

    def start(self) -> None:
        """启动队列轮询（__init__ 已启动，重复调用安全）。"""
        self._schedule_drain()

    # ---------------------------------------------------------------- 队列
    def _schedule_drain(self) -> None:
        if not self._alive or self._after_id is not None:
            return
        try:
            self._after_id = self.root.after(QUEUE_POLL_MS, self._drain_queue)
        except tk.TclError:
            self._alive = False

    def _drain_queue(self) -> None:
        """Tk 主线程消费后台线程的结果（只做界面更新）。"""
        self._after_id = None
        if not self._alive:
            return
        while True:
            try:
                kind, payload = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_message(kind, payload)
            except Exception:  # 界面回调异常不应终止轮询
                last = traceback.format_exc().strip().splitlines()[-1]
                self._log("界面更新异常：" + last)
            finally:
                self._queue.task_done()
        self._schedule_drain()

    def _handle_message(self, kind: str, payload: Any) -> None:
        if kind == "progress":
            self._on_progress(payload)
        elif kind == "result":
            self._on_result(payload)
        elif kind == "error":
            self._on_worker_error(payload)
        elif kind == "export_done":
            self._set_busy(False)
            self.last_export_path = Path(payload)
            self.status_var.set(f"Excel 已导出：{payload}")
            self._log(f"Excel 导出成功：{payload}")
        elif kind == "export_error":
            self._set_busy(False)
            self.last_error = str(payload)
            self.status_var.set("Excel 导出失败：" + str(payload).splitlines()[0])
            self._log("Excel 导出失败：" + str(payload))
        else:
            self._log(f"未知消息类型：{kind}")

    # ---------------------------------------------------------------- 更新
    def on_update(self) -> None:
        """「更新数据」：只启动后台线程，回调本身不阻塞。"""
        if self._busy:
            return
        self.cancel_event.clear()
        self._update_started = time.perf_counter()
        self.progress_var.set(0.0)
        self._set_busy(True, "正在启动后台更新线程…")
        self.status_var.set("正在更新：数据获取与计算在后台线程执行，界面保持可响应。")
        self._log("开始更新数据（后台线程）。")
        threading.Thread(target=self._worker_update, name="etf-update", daemon=True).start()

    def _worker_update(self) -> None:
        """后台线程：构建 Pipeline 并执行 run()；异常回传主线程。"""
        try:
            pipeline = self._make_pipeline()
            result = pipeline.run(progress=lambda info: self._queue.put(("progress", dict(info or {}))),
                                  cancel=self.cancel_event.is_set)
            # 附带数据：这两组数据源独立于 Pipeline，但同样**绝不能**在主线程请求。
            # 失败只记录原因，不影响主面板渲染（主面板仍是成功的）。
            side: Dict[str, Any] = {}
            for key, loader in (("global_index", self._load_global_index),
                                ("fedwatch", self._load_fedwatch)):
                try:
                    side[key] = loader()
                except BaseException as exc:  # noqa: BLE001 含 KeyboardInterrupt 之外的失败
                    side[key] = {"__error__": "%s: %s" % (type(exc).__name__, exc)}
            self._queue.put(("result", (result, side)))
        except BaseException as exc:  # 任何失败都要显示原因
            self._queue.put(("error", f"{type(exc).__name__}: {exc}" + chr(10) + traceback.format_exc()))

    def _load_global_index(self) -> Any:
        """后台线程：抓全球指数期货。只取数，不碰任何 Tk 对象。"""
        from .global_index import fetch_global_indices

        return fetch_global_indices(self.datasource.http, self.datasource.status)

    def _load_fedwatch(self) -> Any:
        """后台线程：抓美联储观察概率。只取数，不碰任何 Tk 对象。"""
        from .fedwatch import fetch_fed_probabilities

        return fetch_fed_probabilities(self.datasource)

    def _make_pipeline(self) -> Any:
        if self._pipeline is None:
            self._pipeline = self._pipeline_factory()
        pipeline = self._pipeline
        if pipeline is None:
            raise RuntimeError("pipeline_factory 返回了 None，无法更新数据")
        if not callable(getattr(pipeline, "run", None)):
            raise RuntimeError("Pipeline 对象缺少 run(progress=..., cancel=...) 方法："
                               + type(pipeline).__name__)
        return pipeline

    def on_cancel(self) -> None:
        """「取消更新」：只置 cancel_event，Pipeline 的 cancel 回调读取它。"""
        self.cancel_event.set()
        self._log("已请求取消：等待 Pipeline 返回已完成部分。")
        self.status_var.set("已请求取消更新：Pipeline 会在当前标的完成后尽快返回已完成部分。")
        self.progress_text_var.set("取消中…")

    def _on_progress(self, info: Dict[str, Any]) -> None:
        total = info.get("total") or 0
        done = info.get("done") or 0
        if total:
            self.progress_var.set(max(0.0, min(100.0, done / total * 100.0)))
        elapsed = time.perf_counter() - self._update_started if self._update_started else 0.0
        text = (f"[{info.get('stage', '')}] {done}/{total} {info.get('label', '')} "
                f"{info.get('message', '')}（已用 {elapsed:.1f}s）").strip()
        self.progress_text_var.set(text)
        if info.get("stage") in ("done", "cancelled"):
            self._log(text)

    def _on_result(self, payload: Any) -> None:
        """渲染后台线程回传的结果。

        payload 有两种形态：
          * PanelResult                —— 只有主面板数据
          * (PanelResult, side_dict)   —— 附带「全球指数期货」「美联储观察」原始数据
        这两种都**必须**在主线程处理；但其中的网络请求已在后台线程完成。
        """
        if isinstance(payload, tuple) and len(payload) == 2:
            result, side = payload
        else:
            result, side = payload, {}

        if not isinstance(result, PanelResult) and not hasattr(result, "panels"):
            self._on_worker_error(f"Pipeline.run() 返回了意外类型：{type(result).__name__}")
            return
        try:
            self._apply_result(result, side)
        except Exception as exc:
            self._on_worker_error(f"渲染结果失败：{type(exc).__name__}: {exc}"
                                  + chr(10) + traceback.format_exc())
            return
        self._set_busy(False)
        self.progress_var.set(100.0)
        self.progress_text_var.set(f"完成（{len(result.panels)} 个标的）")
        self.status_var.set(summarize_result(result))
        self._log("更新完成：" + summarize_result(result))
        for warning in (result.warnings or [])[:5]:
            self._log(f"提示：{warning}")
        if len(result.warnings or []) > 5:
            self._log(f"提示：其余 {len(result.warnings) - 5} 条见「数据源状态」页")

    def _on_worker_error(self, message: str) -> None:
        self._set_busy(False)
        self.last_error = message
        lines = str(message).splitlines()
        first_line = lines[0] if lines else str(message)
        self.status_var.set(f"更新失败：{first_line}（数据时间：不可用；详见运行日志）")
        self._log("更新失败：" + str(message))
        self.progress_text_var.set("更新失败")

    def _apply_result(self, result: PanelResult,
                      side: Optional[Dict[str, Any]] = None) -> None:
        """把结果画到各页签。**只做 Tk 更新，绝不在此处发网络请求**。

        side 是后台线程预取的附带数据：
          {"global_index": ..., "fedwatch": ...}，或 {key: {"__error__": 原因}}。
        """
        self.result = result
        side = side or {}
        panels = getattr(result, "panels", None)
        if not isinstance(panels, dict):
            raise TypeError("PanelResult.panels 必须是 dict")
        for group in PANEL_TABS:
            group_panels = self._panels_of_group(result, group)
            rows = [panel_row(panel, i, group) for i, panel in enumerate(group_panels, 1)]
            self._tables[group].set_rows(rows)
            self._info_labels[group].configure(text=group_info_text(group, group_panels))
        self._apply_global_index(side.get("global_index"))
        self._apply_fedwatch(side.get("fedwatch"))
        self._apply_macro(result)
        self._apply_prediction(result)
        self._apply_status(result)

    @staticmethod
    def _panels_of_group(result: PanelResult, group: str) -> List[InstrumentPanel]:
        """优先用 PanelResult.groups；契约异常时退化为按 panel.group 过滤（不编造数据）。"""
        try:
            panels = result.group_panels(group)
        except Exception:
            panels = []
        if panels:
            return panels
        return [p for p in result.panels.values() if getattr(p, "group", "") == group]

    def _apply_fedwatch(self, fed: "Optional[Any]" = None) -> None:
        """填充「美联储观察」页签（**纯渲染**，不发网络请求）。

        fed 由后台线程 _load_fedwatch() 预先取回。
        None / 含 __error__ 时显示「不可用」+ 原因，绝不编造概率。
        """
        table = self._tables["fedwatch"]
        label = self._info_labels["fedwatch"]
        if not isinstance(fed, dict) or fed.get("__error__"):
            reason = ""
            if isinstance(fed, dict):
                reason = str(fed.get("__error__") or "")
            reason = reason or "后台线程未取到数据"
            table.set_columns(tuple((k, k, "w") for k in FED_COLUMNS))
            table.set_rows([{"id": "fed-none",
                             "cells": {c: "" for c in FED_COLUMNS} | {
                                 "会议日期": "不可用",
                                 "备注": reason}}])
            label.configure(text="美联储观察：本次更新未取到数据（%s）。" % reason)
            return
        try:
            from .fedwatch import cumulative_rows, rows_for_table
            once = rows_for_table(fed, max_meetings=6)
            cum = cumulative_rows(fed, max_meetings=6)
        except Exception as exc:  # noqa: BLE001
            table.set_rows([{"id": "fed-error",
                             "cells": {c: "" for c in FED_COLUMNS} | {
                                 "会议日期": "错误",
                                 "备注": "%s: %s" % (type(exc).__name__, exc)}}])
            label.configure(text="美联储观察：渲染失败，详见运行日志。")
            self._log("美联储观察渲染失败：" + str(exc))
            return

        # 同一张表里并列两个口径：单次（每次会议独立）+ 累计（CME 官网口径）。
        # 用统一四列承载：会议日期 / 口径 / 明细 / 值，避免两套表头冲突。
        merged: List[Dict[str, str]] = []
        for row in once:
            merged.append({"会议日期": row.get("会议日期", ""),
                           "口径": "单次·加息", "值": row.get("加息", ""),
                           "说明": "每次会议独立"})
            merged.append({"会议日期": "",
                           "口径": "单次·降息", "值": row.get("降息", ""), "说明": ""})
            merged.append({"会议日期": "",
                           "口径": "单次·不变", "值": row.get("不变", ""), "说明": ""})
            merged.append({"会议日期": "",
                           "口径": "单次·最可能",
                           "值": row.get("最可能", ""), "说明": "档位（概率）"})
        if cum and "累计不变" in (cum[0] if cum else {}):
            for row in cum:
                if row.get("累计不变") in ("", "不可用"):
                    continue
                merged.append({"会议日期": row.get("会议日期", ""),
                               "口径": "累计·不变", "值": row.get("累计不变", ""),
                               "说明": "CME 官网口径（跨会议累计）"})
                merged.append({"会议日期": "",
                               "口径": "累计·加息25bp",
                               "值": row.get("累计加息25bp", ""), "说明": ""})
                merged.append({"会议日期": "",
                               "口径": "累计·加息50bp+",
                               "值": row.get("累计加息50bp+", ""), "说明": ""})
                merged.append({"会议日期": "",
                               "口径": "累计·降息25bp",
                               "值": row.get("累计降息25bp", ""), "说明": ""})
                merged.append({"会议日期": "",
                               "口径": "累计·降息50bp+",
                               "值": row.get("累计降息50bp+", ""), "说明": ""})

        keys = ["会议日期", "口径", "值", "说明"]
        table.set_columns(tuple((k, k, "w") for k in keys))
        table.set_rows([{"id": "fed-%d" % i,
                         "cells": {k: str(row.get(k, "")) for k in keys}}
                        for i, row in enumerate(merged)])
        n = len(fed.get("meetings") or [])
        src = fed.get("source") or "无"
        label.configure(
            text="美联储观察：%d 个决议时点；数据源 %s；"
                 "上半部分=单次口径（每次会议独立），下半部分=累计口径（CME 官网口径）"
                 "；缺失显示「不可用」，不填 0" % (n, src))

    def _apply_global_index(self, rows: "Optional[Any]" = None) -> None:
        """填充「全球指数期货」页签（**纯渲染**，不发网络请求）。

        rows 由后台线程 _load_global_index() 预先取回（原始行列表）。
        None / 含 __error__ 时显示「不可用」+ 原因，绝不编造数字。
        """
        table = self._tables["global_index"]
        label = self._info_labels["global_index"]
        if not isinstance(rows, list) or (rows and isinstance(rows[0], dict)
                                          and rows[0].get("__error__")):
            reason = ""
            if isinstance(rows, dict):
                reason = str(rows.get("__error__") or "")
            elif isinstance(rows, list) and rows and isinstance(rows[0], dict):
                reason = str(rows[0].get("__error__") or "")
            reason = reason or "后台线程未取到数据"
            table.set_columns(tuple((k, k, "w") for k in GLOBAL_COLUMNS))
            table.set_rows([{"id": "gi-none",
                             "cells": {c: "" for c in GLOBAL_COLUMNS} | {
                                 "经济体": "不可用", "名称": "本次更新未取到数据",
                                 "备注": reason}}])
            label.configure(text="全球指数期货：本次更新未取到数据（%s）。" % reason)
            return
        try:
            from .global_index import rows_to_table, summarize
        except Exception as exc:  # noqa: BLE001
            table.set_rows([{"id": "gi-error",
                             "cells": {c: "" for c in GLOBAL_COLUMNS} | {
                                 "经济体": "错误", "名称": "全球指数模块不可用",
                                 "备注": "%s: %s" % (type(exc).__name__, exc)}}])
            label.configure(text="全球指数期货：渲染失败，详见运行日志。")
            self._log("全球指数期货渲染失败：" + str(exc))
            return
        display = rows_to_table(rows)
        keys = list(GLOBAL_COLUMNS)
        table.set_columns(tuple((k, k, "w") for k in keys))
        table.set_rows([{"id": "gi-%d" % i,
                         "cells": {k: str(row.get(k, "")) for k in keys}}
                        for i, row in enumerate(display)])
        s = summarize(rows)
        label.configure(
            text="全球指数期货：%d 个经济体，%d/%d 项可用"
                 "（不可用项已标注具体原因；数据源：腾讯/新浪）"
                 % (s["economies"], s["ok"], s["total"]))

    def _apply_macro(self, result: PanelResult) -> None:
        table = self._tables["macro"]
        macro = result.macro or {}
        if not macro:
            table.set_columns((("提示", "提示", "w"),))
            table.set_rows([{"id": "macro-none",
                             "cells": {"提示": "本次更新未返回宏观数据（见「数据源状态」页）"}}])
            self._info_labels["macro"].configure(text="宏观参考：本次更新未返回宏观数据。")
            return
        rows = self._macro_rows(macro)
        keys = list(rows[0].keys()) if rows else ["提示"]
        table.set_columns(tuple((k, k, "w") for k in keys))
        table.set_rows([{"id": f"macro-{i}",
                         "cells": {k: str(row.get(k, "")) for k in keys},
                         "sort": {k: row.get(k) for k in keys}} for i, row in enumerate(rows)])
        errors = len(macro.get("errors") or [])
        note = f"宏观参考：{len(rows)} 行"
        if errors:
            note += f"，接口错误 {errors} 条（见表格「错误」行）"
        if macro.get("fed_text"):
            note += "；" + str(macro["fed_text"])
        self._info_labels["macro"].configure(text=note)

    @staticmethod
    def _macro_rows(macro: Dict[str, Any]) -> List[Dict[str, Any]]:
        try:
            from .macro import macro_rows  # 延迟导入
            return list(macro_rows(macro))
        except Exception as exc:
            return [{"指标": "宏观模块不可用", "数值": "不可用", "变化": "", "数据时间": "不可用",
                     "来源": "", "备注": f"{type(exc).__name__}: {exc}"}]

    def _apply_prediction(self, result: PanelResult) -> None:
        table = self._tables["prediction"]
        prediction = result.prediction or {}
        if not prediction:
            table.set_columns((("提示", "提示", "w"),))
            table.set_rows([{"id": "pred-none",
                             "cells": {"提示": "本次更新未返回预测市场数据（见「数据源状态」页）"}}])
            self._info_labels["prediction"].configure(text="预测市场：本次更新未返回数据。")
            return
        multi: List[Dict[str, Any]] = []
        try:
            from .polymarket import multi_event_rows, probability_rows  # 延迟导入
            rows = list(probability_rows(prediction))
            multi = list(multi_event_rows(prediction))
        except Exception as exc:
            rows = [{"项目": "预测市场模块不可用", "内容": "不可用", "概率": "",
                     "备注": f"{type(exc).__name__}: {exc}"}]
            multi = []
        # 主事件用「项目/内容/概率/备注」四列；多时点区块并入同一张表，
        # 把多时点行映射到这四列，避免同一页签出现两套表头。
        merged = list(rows)
        for m in multi:
            merged.append({
                "项目": "%s %s" % (m.get("决议时点") or "", m.get("档位") or ""),
                "内容": m.get("事件") or "",
                "概率": m.get("概率") or "",
                "备注": m.get("备注") or "",
            })
        keys = list(merged[0].keys()) if merged else ["提示"]
        table.set_columns(tuple((k, k, "w") for k in keys))
        table.set_rows([{"id": f"pred-{i}",
                         "cells": {k: str(row.get(k, "")) for k in keys},
                         "sort": {k: row.get(k) for k in keys}} for i, row in enumerate(merged)])
        n_multi = len(prediction.get("multi_events") or [])
        self._info_labels["prediction"].configure(
            text=f"预测市场：{len(rows)} 行主事件 + {n_multi} 个决议时点"
                 f"（12月/次年1月等）；概率缺失显示「不可用」，不填 0。")

    def _apply_status(self, result: PanelResult) -> None:
        table = self._tables["source_status"]
        rows = status_rows(result)
        table.set_columns(tuple((c, c, "w") for c in STATUS_COLUMNS))
        table.set_rows([{"id": f"src-{i}", "cells": {k: str(row.get(k, "")) for k in STATUS_COLUMNS},
                         "sort": {k: row.get(k) for k in STATUS_COLUMNS}}
                        for i, row in enumerate(rows)])
        summary = result.source_summary.get("summary") if isinstance(result.source_summary, dict) else None
        self._info_labels["source_status"].configure(
            text=(f"数据源状态：{len(rows)} 行；生成时间 {fmt_time(result.generated_at)}；"
                  f"汇总 {summary if isinstance(summary, dict) else '见表格'}；"
                  f"失败标的 {len(result.failures or [])} 个，提示 {len(result.warnings or [])} 条。"))

    # ---------------------------------------------------------------- 导出
    def on_export(self) -> None:
        if self.result is None:
            self.status_var.set("尚未更新数据：请先点击「更新数据」，再导出 Excel。")
            return
        if self._busy:
            return
        suggested = default_export_path()
        path = filedialog.asksaveasfilename(
            title="导出 Excel", defaultextension=".xlsx", initialfile=suggested.name,
            initialdir=str(suggested.parent),
            filetypes=[("Excel 工作簿", "*.xlsx"), ("所有文件", "*.*")])
        if not path:
            self.status_var.set("已取消导出（未选择文件）。")
            return
        self.export_to(path)

    def export_to(self, path: Any) -> None:
        """在后台线程导出（openpyxl 写盘不应阻塞界面）。"""
        if self._busy:
            return
        if self.result is None:
            self.status_var.set("尚未更新数据：请先点击「更新数据」，再导出 Excel。")
            return
        target = Path(path)
        self._set_busy(True, f"正在导出 Excel：{target}（后台线程）")
        self.status_var.set(f"正在导出：{target}")
        self._log(f"开始导出：{target}")
        threading.Thread(target=self._worker_export, args=(self.result, target),
                         name="etf-export", daemon=True).start()

    def _worker_export(self, result: PanelResult, target: Path) -> None:
        try:
            out = self._exporter(result, target)
            if out is None:
                raise RuntimeError("exporter 未返回文件路径（禁止静默成功）")
            self._queue.put(("export_done", str(out)))
        except BaseException as exc:
            self._queue.put(("export_error", f"{type(exc).__name__}: {exc}"
                             + chr(10) + traceback.format_exc()))

    # ---------------------------------------------------------------- 数据源状态
    def on_status(self) -> None:
        """「数据源状态」：切到对应页签并刷新（必要时读上次保存的 source_status.json）。"""
        self.select_tab("source_status")
        if self.result is not None:
            self._apply_status(self.result)
            self.status_var.set("已切换到「数据源状态」页（数据来自本次更新）。")
            return
        if self._load_persisted_status():
            self.status_var.set("已切换到「数据源状态」页（来自上次运行保存的 source_status.json）。")
        else:
            self.status_var.set("尚未更新数据，且未找到 source_status.json；请先点击「更新数据」。")

    def _load_persisted_status(self) -> bool:
        path = Path(config.SOURCE_STATUS_PATH)
        if not path.exists():
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._log(f"读取 {path} 失败：{type(exc).__name__}: {exc}")
            return False
        rows: List[Dict[str, str]] = []
        for att in (data.get("rows") or [])[:500]:
            row = {k: str(att.get(k, "") if att.get(k) is not None else "") for k in STATUS_COLUMNS}
            row["结果"] = "成功" if att.get("ok") else "失败"
            rows.append(row)
        if not rows:
            return False
        table = self._tables["source_status"]
        table.set_columns(tuple((c, c, "w") for c in STATUS_COLUMNS))
        table.set_rows([{"id": f"file-{i}", "cells": row, "sort": dict(row)}
                        for i, row in enumerate(rows)])
        self._info_labels["source_status"].configure(
            text=(f"数据源状态：来自 {path}（生成时间 {data.get('generated_at', '不可用')}，"
                  f"共 {len(rows)} 行）。这是磁盘上保存的上次运行结果，不代表本次更新。"))
        self._log(f"已加载历史数据源状态：{path}")
        return True

    # ---------------------------------------------------------------- 详情窗
    def _open_detail_row(self, row: Dict[str, Any]) -> None:
        panel = row.get("payload")
        if panel is not None:
            self.show_detail(panel)

    def show_detail(self, panel_or_code: Any) -> Optional[tk.Toplevel]:
        """双击行 → 详情窗（证据链：触发日 / 证据值 / 失效日 / 备注）。"""
        panel = self._resolve_panel(panel_or_code)
        if panel is None:
            return None
        text = build_detail_text(panel)
        self._detail_texts[panel.code] = text
        window = self._detail_windows.get(panel.code)
        if window is not None and window.winfo_exists():
            widget = getattr(window, "_text_widget", None)
            if widget is not None:
                widget.configure(state="normal")
                widget.delete("1.0", "end")
                widget.insert("1.0", text)
                widget.configure(state="disabled")
            window.deiconify()
            window.lift()
            return window
        window = tk.Toplevel(self.root)
        window.title(f"详情 — {panel.name or '（无名称）'}({panel.code})")
        window.geometry("980x640")
        frame = ttk.Frame(window, padding=6)
        frame.pack(side="top", fill="both", expand=True)
        widget = tk.Text(frame, wrap="none", background="#fffdf5")
        vsb = ttk.Scrollbar(frame, orient="vertical", command=widget.yview)
        hsb = ttk.Scrollbar(frame, orient="horizontal", command=widget.xview)
        widget.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        widget.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        ttk.Label(window, text=DISCLAIMER, style="Disclaimer.TLabel").pack(side="bottom", fill="x")
        window._text_widget = widget  # type: ignore[attr-defined]
        self._detail_windows[panel.code] = window
        return window

    def _resolve_panel(self, value: Any) -> Optional[InstrumentPanel]:
        if isinstance(value, InstrumentPanel):
            return value
        code = str(value)
        if self.result is not None and code in self.result.panels:
            return self.result.panels[code]
        for table in self._tables.values():
            for row in table._rows:
                panel = row.get("payload")
                if isinstance(panel, InstrumentPanel) and panel.code == code:
                    return panel
        self.status_var.set(f"找不到标的 {code} 的详情：请先更新数据。")
        return None

    def detail_text_for(self, code: str) -> Optional[str]:
        return self._detail_texts.get(code)

    # ---------------------------------------------------------------- 通用
    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for button in (self.update_button, self.export_button, self.status_button):
            button.configure(state=state)
        self.cancel_button.configure(state="normal" if busy else "disabled")
        if busy and message:
            self.progress_text_var.set(message)

    def _log(self, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {message}" + chr(10))
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def on_close(self) -> None:
        self.on_cancel()
        pipeline = self._pipeline
        datasource = getattr(pipeline, "_ds", None) if pipeline is not None else None
        if datasource is not None and callable(getattr(datasource, "close", None)):
            try:
                datasource.close()
            except Exception:
                pass
        self.destroy()

    def destroy(self) -> None:
        self._alive = False
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        for window in list(self._detail_windows.values()):
            try:
                window.destroy()
            except tk.TclError:
                pass
        self._detail_windows.clear()
        try:
            self.root.destroy()
        except tk.TclError:
            pass
