# -*- coding: utf-8 -*-
"""Excel 导出（openpyxl）：9 个工作表、固定顺序、固定列口径。

硬约束（TASK 阶段 8 + gui 验收第 5 条）：

1. 工作表顺序固定：港股恒生 ETF → 跨境 QDII ETF → 商品 ETF → 红利低波 ETF →
   宽基指数 ETF → 指数跟踪 → 宏观参考 → 预测市场 → 数据源状态。
2. 折溢价率 = 场内价 / 场外净值 - 1；净值缺失时**留空**（不写 0）并在备注说明原因。
3. 上市日期缺失**留空** + 备注；**禁止拿成立日期冒充上市日期**。
4. 每个工作表首行都是 config.DISCLAIMER（研究信号，不构成投资建议）。
5. 行着色：买点/底背离=绿，卖点/顶背离=红，数据不足=灰。

依赖：标准库 + openpyxl（不引入 pandas/numpy）。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .config import DISCLAIMER
from .models import STATUS_OK, SignalResult
from .panel import InstrumentPanel, PanelResult

__all__ = [
    "export", "export_panel_result", "SHEET_ORDER", "GROUP_COLUMNS",
    "MACRO_COLUMNS", "PREDICTION_COLUMNS", "SOURCE_COLUMNS",
    "FILL_BUY", "FILL_SELL", "FILL_INSUFFICIENT", "sanitize_sheet_name",
]

# ================================================================ 常量与样式
SHEET_ORDER: Tuple[Tuple[str, str], ...] = (
    ("hk", "港股恒生 ETF"),
    ("qdii", "跨境 QDII ETF"),
    ("commodity", "商品 ETF"),
    ("dividend_low_vol", "红利低波 ETF"),
    ("broad", "宽基指数 ETF"),
    ("index", "指数跟踪"),
    ("macro", "宏观参考"),
    ("prediction", "预测市场"),
    ("source_status", "数据源状态"),
)

GROUP_SHEET_KEYS = ("hk", "qdii", "commodity", "dividend_low_vol", "broad", "index")

#: 工作表名禁止出现的字符（Excel 限制）
FORBIDDEN_SHEET_CHARS = ('/', '\\', '?', '*', '[', ']', ':')

#: 组表列定义：(字段键, 表头, 列宽, 数字格式, 表头批注)
GROUP_COLUMNS: Tuple[Tuple[str, str, float, Optional[str], str], ...] = (
    ("seq", "序号", 6, "0", ""),
    ("name", "ETF名称", 26, None, ""),
    ("code", "代码", 10, None, ""),
    ("listing_date", "上市日期（沪市 f26 已交叉验证；缺失留空）", 26, None,
     "沪市来源：东方财富 ETF 列表 f26，2026-10-13 与 5 只沪市老 ETF 公开上市日交叉验证一致；"
     "深市来源：深交所 ssrq。缺失即留空并在备注说明；禁止用成立日期冒充上市日期。"),
    ("establish_date", "成立日期", 13, None, ""),
    ("last_price", "最新价", 10, "0.000", ""),
    ("volume_today", "当日成交量(手)", 16, "#,##0",
     "单位：手（1 手 = 100 股）。新浪K线原始单位为股，已由 provider 除以 100。"),
    ("avg_volume_60d", "近60交易日平均成交量(手)", 24, "#,##0",
     "窗口：近 60 个交易日；单位：手。不足 60 根时留空，不缩窗口凑数。"),
    ("nav", "场外净值", 10, "0.0000",
     "场外单位净值；与场内价存在时区差，可能非同步。缺失留空。"),
    ("premium_rate", "折溢价率", 12, "0.00%",
     "口径：场内价 / 场外净值 - 1。净值缺失时留空（不写 0）。"),
    ("ma20", "MA20", 10, "0.000", "含当日收盘的 20 日简单均线。"),
    ("ma250", "MA250", 10, "0.000", "含当日收盘的 250 日简单均线（年线）。"),
    ("state_signal", "状态信号", 18, None, "牛市/熊市/股价强势/股价弱势，可多选；数据不足时写明。"),
    ("trade_signal", "交易信号", 18, None, "好的买点/好的卖点。"),
    ("dif", "DIF", 10, "0.0000", "EMA12 - EMA26。"),
    ("dea", "DEA", 10, "0.0000", "DIF 的 EMA9。"),
    ("daily_divergence", "日线背离", 40, None, "MACD 日线背离（已右侧确认 pivot + 触发确认）。"),
    ("weekly_divergence", "周线背离", 40, None, "MACD 周线背离。"),
    ("chan_signal", "缠论信号", 22, None, "规则近似，非完整复原缠师 108 篇。"),
    ("data_time", "数据时间", 22, None, ""),
    ("error_note", "错误备注", 46, None, "缺失原因/失败原因；留空表示无异常。"),
)

MACRO_COLUMNS: Tuple[str, ...] = ("指标", "数值", "变动(bp)", "数据时间", "来源", "备注")

PREDICTION_COLUMNS: Tuple[str, ...] = (
    "事件标题", "截止时间", "档位/结果", "概率(原始)", "概率(归一化)",
    "归一化-不变", "归一化-加息", "归一化-降息", "更新时间", "来源", "备注",
)

SOURCE_COLUMNS: Tuple[str, ...] = ("类别", "源", "是否命中", "耗时ms", "失败原因", "数据时间", "URL")

# --- 行着色（PatternFill）
FILL_BUY = PatternFill(fill_type="solid", start_color="FFC6EFCE", end_color="FFC6EFCE")           # 绿
FILL_SELL = PatternFill(fill_type="solid", start_color="FFFFC7CE", end_color="FFFFC7CE")          # 红
FILL_INSUFFICIENT = PatternFill(fill_type="solid", start_color="FFD9D9D9", end_color="FFD9D9D9")  # 灰

BUY_LABELS = ("好的买点", "底背离")
SELL_LABELS = ("好的卖点", "顶背离")
CHAN_BUY_KEYS = ("B1", "B2", "B3")
CHAN_SELL_KEYS = ("S1", "S2")

_THIN = Side(style="thin", color="FFBFBFBF")
BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
HEADER_FONT = Font(bold=True, color="FF1F3864")
HEADER_FILL = PatternFill(fill_type="solid", start_color="FFDDEBF7", end_color="FFDDEBF7")


# ================================================================ 小工具
def sanitize_sheet_name(name: str) -> str:
    """去掉 Excel 工作表名不允许的字符 / 反 ? * [ ] :，并限制 31 字符。"""
    out = str(name)
    for ch in ("/", "\\", "?", "*", "[", "]", ":"):
        out = out.replace(ch, "-")
    out = out.strip() or "Sheet"
    return out[:31]


def _safe_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _cell_value(value: Any) -> Any:
    """写入单元格前的归一：None 保持 None（禁止用 0/空串冒充）。"""
    if value is None:
        return None
    if isinstance(value, (int, float, str, datetime)):
        return value
    return str(value)


def _join_notes(parts: Iterable[Optional[str]]) -> str:
    seen: List[str] = []
    for p in parts:
        if not p:
            continue
        text = str(p).strip()
        if text and text not in seen:
            seen.append(text)
    return "；".join(seen)


# ================================================================ 面板 -> 单元格
def _signal_text(results: Dict[str, SignalResult]) -> str:
    """把 {name: SignalResult} 里 triggered=True 的名字拼成人读文本。"""
    names = [k for k, v in (results or {}).items() if isinstance(v, SignalResult) and v.triggered is True]
    return "、".join(names)


def _has_divergence(events: Sequence[Dict[str, Any]], kind: str) -> bool:
    for ev in events or ():
        if not isinstance(ev, dict):
            continue
        if str(ev.get("kind", "")).lower() == kind:
            return True
        if kind in str(ev.get("signal", "")).lower():
            return True
    return False


def _panel_is_insufficient(panel: InstrumentPanel) -> bool:
    """数据不足：panel.insufficient()，或所有信号 triggered 均为 None，或压根没有信号。"""
    results = list(panel.trend.values()) + list(panel.chan.values())
    if panel.insufficient():
        return True
    if not results:
        return True
    return not any(r.triggered is not None for r in results if isinstance(r, SignalResult))


def _insufficient_note(panel: InstrumentPanel) -> str:
    for res in list(panel.trend.values()) + list(panel.chan.values()):
        if isinstance(res, SignalResult) and res.status != STATUS_OK and res.note:
            return "%s：%s" % (res.name, res.note)
    return "数据不足：无可用信号结果"


def _error_note(panel: InstrumentPanel, insufficient: bool) -> str:
    parts: List[str] = []
    for err in panel.errors or []:
        if isinstance(err, dict):
            kind = err.get("kind") or err.get("label") or "error"
            msg = err.get("message") or ""
            parts.append("[%s] %s" % (kind, msg))
        else:
            parts.append(str(err))
    if panel.listing_date is None:
        parts.append(panel.listing_date_note or "上市日期缺失：两源均无该代码，已留空（不用成立日期冒充）")
    if panel.nav is None:
        parts.append(panel.nav_note or "场外净值缺失：折溢价率无法计算，已留空")
    if panel.premium_rate is None and panel.premium_note:
        parts.append(panel.premium_note)
    if insufficient:
        parts.append(_insufficient_note(panel))
    parts.extend(panel.notes or [])
    return _join_notes(parts)


def _state_text(panel: InstrumentPanel, insufficient: bool) -> str:
    if insufficient:
        return "数据不足"
    return _signal_text(panel.trend) or ""

def _trade_text(panel: InstrumentPanel, insufficient: bool) -> str:
    if insufficient:
        return "数据不足"
    return "、".join(panel.active_trade_names()) or "无"


def _row_fill(panel: InstrumentPanel) -> Tuple[Optional[PatternFill], str]:
    """返回 (行底色, 判定原因)。优先级：数据不足=灰 > 买/底背离=绿 > 卖/顶背离=红。"""
    if _panel_is_insufficient(panel):
        return FILL_INSUFFICIENT, "insufficient"
    # 注意：买点文本现在带路径标注（如「好的买点（路径B）」），必须用子串判断
    trade = panel.active_trade_names()
    buy = any("好的买点" in t for t in trade)
    sell = any("好的卖点" in t for t in trade)
    buy = buy or any((panel.chan.get(k) or SignalResult(k)).triggered is True for k in CHAN_BUY_KEYS)
    sell = sell or any((panel.chan.get(k) or SignalResult(k)).triggered is True for k in CHAN_SELL_KEYS)
    buy = buy or _has_divergence(panel.macd_daily, "bottom") or _has_divergence(panel.macd_weekly, "bottom")
    sell = sell or _has_divergence(panel.macd_daily, "top") or _has_divergence(panel.macd_weekly, "top")
    if buy and not sell:
        return FILL_BUY, "buy"
    if sell and not buy:
        return FILL_SELL, "sell"
    return None, "neutral"


def _panel_row(panel: InstrumentPanel, seq: int) -> List[Any]:
    insufficient = _panel_is_insufficient(panel)
    premium = panel.premium_rate
    if premium is None and panel.nav and panel.last_price:
        # panel 未算但原始数据齐全时按冻结口径补算：场内价/场外净值 - 1
        premium = panel.last_price / panel.nav - 1.0
    return [
        seq,
        panel.name or panel.code,
        panel.code,
        panel.listing_date,          # None 即留空（禁止用成立日期冒充）
        panel.establish_date,
        _safe_float(panel.last_price),
        _safe_float(panel.volume_today),
        _safe_float(panel.avg_volume_60d),
        _safe_float(panel.nav),
        _safe_float(premium) if panel.nav else None,   # 净值缺失 -> 留空
        _safe_float(panel.ma20),
        _safe_float(panel.ma250),
        _state_text(panel, insufficient),
        _trade_text(panel, insufficient),
        _safe_float(panel.dif),
        _safe_float(panel.dea),
        panel.daily_divergence_text() or ("" if not insufficient else "数据不足"),
        panel.weekly_divergence_text() or ("" if not insufficient else "数据不足"),
        "、".join(panel.active_chan_names()) or ("数据不足" if insufficient else "无"),
        panel.data_time or "",
        _error_note(panel, insufficient),
    ]


# ================================================================ 表骨架
def _write_title(ws, title: str, subtitle: str = "") -> None:
    """第 1 行免责声明 + 第 2 行表名（合并单元格）。"""
    ws.cell(row=1, column=1, value=DISCLAIMER).font = Font(bold=True, color="FF9C0006")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=8)
    ws.cell(row=1, column=1).alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 20
    if subtitle:
        ws.cell(row=1, column=9, value=subtitle)


def _write_header(ws, row: int, headers: Sequence[str],
                  notes: Optional[Sequence[str]] = None) -> None:
    for idx, head in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=idx, value=head)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.border = BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        note = notes[idx - 1] if notes and idx <= len(notes) else ""
        if note:
            cell.comment = Comment(note, "etf_tool")
    ws.row_dimensions[row].height = 30


def _sheet(ws, headers: Sequence[str], notes: Optional[Sequence[str]] = None,
           widths: Optional[Sequence[float]] = None, subtitle: str = "") -> int:
    _write_title(ws, subtitle or ws.title, subtitle)
    header_row = 2
    _write_header(ws, header_row, headers, notes)
    if widths:
        for idx, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(idx)].width = w
    ws.freeze_panes = "A3"
    return header_row


def _apply_fill(ws, row: int, ncols: int, fill: Optional[PatternFill]) -> None:
    if fill is None:
        return
    for col in range(1, ncols + 1):
        ws.cell(row=row, column=col).fill = fill


# ================================================================ 组表
def _write_group_sheet(wb: Workbook, key: str, title: str, panels: Sequence[InstrumentPanel]) -> None:
    ws = wb.create_sheet(sanitize_sheet_name(title))
    headers = [c[1] for c in GROUP_COLUMNS]
    notes = [c[4] for c in GROUP_COLUMNS]
    widths = [c[2] for c in GROUP_COLUMNS]
    _sheet(ws, headers, notes, widths, subtitle="%s（%d 只）" % (title, len(panels)))

    row = 3
    for seq, panel in enumerate(panels, start=1):
        values = _panel_row(panel, seq)
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col, value=_cell_value(value))
            cell.border = BORDER
            fmt = GROUP_COLUMNS[col - 1][3]
            if fmt and isinstance(cell.value, (int, float)):
                cell.number_format = fmt
        fill, _reason = _row_fill(panel)
        _apply_fill(ws, row, len(GROUP_COLUMNS), fill)
        row += 1
    ws.auto_filter.ref = "A2:%s%d" % (get_column_letter(len(GROUP_COLUMNS)), max(2, row - 1))


# ================================================================ 宏观
_MACRO_INDEX_ALIASES = {
    "纳指": ("nasdaq", "ixic", "usIXIC", "nasdaq_composite", "纳斯达克"),
    "标普500": ("sp500", "inx", "usINX", "gspc", "标普"),
    "道指": ("dow", "dji", "usDJI", "道琼斯"),
}
_MACRO_ROWS = (
    ("fed_cycle", "美联储周期（加息/降息/按兵不动）", True),
    ("nasdaq", "纳指(usIXIC)", False),
    ("sp500", "标普500(usINX)", False),
    ("dow", "道指(usDJI)", False),
    ("brent_oil", "布伦特原油(美元/桶)", False),
    ("vix", "VIX", False),
    ("ust_2y", "2Y 美债收益率(%)", False),
    ("ust_5y", "5Y 美债收益率(%)", False),
    ("ust_10y", "10Y 美债收益率(%)", False),
    ("ust_30y", "30Y 美债收益率(%)", False),
)


def _dig(mapping: Any, names: Sequence[str]) -> Optional[Any]:
    if not isinstance(mapping, dict):
        return None
    for n in names:
        if n in mapping and mapping[n] is not None:
            return mapping[n]
    return None


def _pick_value(container: Any, names: Sequence[str]) -> Any:
    """从 dict / 标量 / 带属性的对象里取第一个命中的键。"""
    if container is None:
        return None
    if not isinstance(container, dict):
        return container
    hit = _dig(container, names)
    if hit is None:
        return None
    if isinstance(hit, dict):
        return _dig(hit, ("value", "price", "rate", "close", "last", "percent"))
    return hit


def _pick_meta(container: Any, names: Sequence[str]) -> str:
    if not isinstance(container, dict):
        return ""
    hit = _dig(container, names)
    if isinstance(hit, dict):
        return ""
    return "" if hit is None else str(hit)


def _fed_cycle_text(fed: Any) -> Tuple[Optional[str], Optional[float], str, str, str]:
    """返回 (方向, bp, 数据时间, 来源, 备注)。"""
    if fed is None:
        return None, None, "", "", "宏观数据未获取（美联储周期）"
    if not isinstance(fed, dict):
        return str(fed), None, "", "", ""
    stance = _dig(fed, ("stance", "direction", "label", "cycle", "text", "action"))
    bp = _dig(fed, ("change_bp", "bp", "delta_bp", "change", "bps"))
    return (
        None if stance is None else str(stance),
        _safe_float(bp),
        _pick_meta(fed, ("data_time", "at", "date", "updated_at")),
        _pick_meta(fed, ("source", "provider")) or "nyfed",
        _pick_meta(fed, ("note", "reason", "message")),
    )


def _write_macro_sheet(wb: Workbook, macro: Optional[Dict[str, Any]]) -> None:
    ws = wb.create_sheet(sanitize_sheet_name("宏观参考"))
    widths = (38, 16, 12, 22, 16, 46)
    _sheet(ws, list(MACRO_COLUMNS), None, widths, subtitle="宏观参考")
    macro = macro if isinstance(macro, dict) else {}
    if not macro:
        pass

    row = 3
    for key, label, _is_fed in _MACRO_ROWS:
        value: Any = None
        bp: Any = None
        data_time = ""
        source = ""
        note = ""
        if key == "fed_cycle":
            value, bp, data_time, source, note = _fed_cycle_text(
                _dig(macro, ("fed_cycle", "fed", "fed_cycle_stance", "rate_cycle")))
        elif key in ("nasdaq", "sp500", "dow"):
            container = _dig(macro, ("indices", "index", "stock_indices"))
            node = None
            if isinstance(container, dict):
                node = _dig(container, _MACRO_INDEX_ALIASES[label.split("(")[0]])
            if node is None:
                node = _dig(macro, _MACRO_INDEX_ALIASES[label.split("(")[0]])
            value = _pick_value(node, ("value", "price", "close", "last"))
            data_time = _pick_meta(node, ("data_time", "at", "date", "updated_at"))
            source = _pick_meta(node, ("source", "provider")) or "tencent"
            note = _pick_meta(node, ("note", "reason", "message"))
        elif key == "brent_oil":
            node = _dig(macro, ("brent_oil", "brent", "oil", "crude"))
            value = _pick_value(node, ("value", "price", "close", "last"))
            data_time = _pick_meta(node, ("data_time", "at", "date", "updated_at"))
            source = _pick_meta(node, ("source", "provider")) or "sina"
            note = _pick_meta(node, ("note", "reason", "message"))
        elif key == "vix":
            node = _dig(macro, ("vix", "VIX"))
            value = _pick_value(node, ("value", "price", "close", "last"))
            data_time = _pick_meta(node, ("data_time", "at", "date", "updated_at"))
            source = _pick_meta(node, ("source", "provider")) or "yahoo"
            note = _pick_meta(node, ("note", "reason", "message"))
        elif key.startswith("ust_"):
            tenor = key[4:]
            node = _dig(macro, ("us_treasury", "treasury", "ust", "yields"))
            value = None
            if isinstance(node, dict):
                sub = _dig(node, (tenor, tenor.upper(), tenor + "_y", tenor.replace("_", "") + "y"))
                value = _pick_value(sub, ("value", "rate", "yield", "close", "last"))
                data_time = _pick_meta(sub, ("data_time", "at", "date", "updated_at")) \
                    or _pick_meta(node, ("data_time", "at", "date", "updated_at"))
                source = _pick_meta(sub, ("source", "provider")) or _pick_meta(node, ("source", "provider"))
                note = _pick_meta(sub, ("note", "reason", "message"))
            if value is None:
                # 真实数据源（datasource.get_macro）用的是**扁平**结构，且键名**没有下划线**：
                # macro["ust10y"] = {"price": 5.27, "change_pct": .., "at": .., "source": ..}
                # 而行键是 "ust_10y"。因此既要试带下划线的写法，也必须试 "ust10y" 这类写法，
                # 并把 "price" 纳入取值键；否则该行在真实数据下永远为空。
                flat = _dig(macro, (key, "ust_%s" % tenor, "ust%s" % tenor,
                                    "us_%s" % tenor, "us%s" % tenor, "%sy_yield" % tenor))
                value = _pick_value(flat, ("value", "price", "rate", "yield", "close", "last"))
                if isinstance(flat, dict):
                    data_time = _pick_meta(flat, ("data_time", "at", "date", "updated_at"))
                    source = _pick_meta(flat, ("source", "provider"))
                    note = _pick_meta(flat, ("note", "reason", "message"))
            source = source or "yahoo"
        if value is None and note:
            pass
        if value is None:
            note = _join_notes([note, "未获取到该指标（留空，不用 0 冒充）"])
        ws.cell(row=row, column=1, value=label).border = BORDER
        ws.cell(row=row, column=2, value=_cell_value(_safe_float(value) if not isinstance(value, str) else value)).border = BORDER
        ws.cell(row=row, column=3, value=_cell_value(_safe_float(bp))).border = BORDER
        ws.cell(row=row, column=4, value=data_time or None).border = BORDER
        ws.cell(row=row, column=5, value=source or None).border = BORDER
        ws.cell(row=row, column=6, value=note or None).border = BORDER
        if isinstance(value, float):
            ws.cell(row=row, column=2).number_format = "0.0000"
        if isinstance(bp, float):
            ws.cell(row=row, column=3).number_format = "+0;-0;0"
        row += 1

    # 兜底：宏观字典里没被上面映射吃掉的键，原样列出（便于排查新字段）
    known = {"fed_cycle", "fed", "fed_cycle_stance", "rate_cycle", "indices", "index",
             "stock_indices", "brent_oil", "brent", "oil", "crude", "vix", "VIX",
             "us_treasury", "treasury", "ust", "yields"}
    known |= set(_MACRO_INDEX_ALIASES["纳指"]) | set(_MACRO_INDEX_ALIASES["标普500"]) \
        | set(_MACRO_INDEX_ALIASES["道指"])
    for extra_key, extra_val in macro.items():
        if extra_key in known or extra_key.startswith("_"):
            continue
        ws.cell(row=row, column=1, value="%s（原始）" % extra_key).border = BORDER
        ws.cell(row=row, column=2, value=_cell_value(
            extra_val if isinstance(extra_val, (str, int, float)) else str(extra_val))).border = BORDER
        row += 1
    ws.auto_filter.ref = "A2:F%d" % max(2, row - 1)


# ================================================================ 预测市场
_HOLD_WORDS = ("不变", "维持", "按兵不动", "持平", "hold", "no change", "unchanged", "remain")
_CUT_WORDS = ("降息", "降", "cut", "decrease", "lower", "reduce", "reduction", "decline", "below")
_HIKE_WORDS = ("加息", "加", "升息", "升", "hike", "increase", "raise", "above", "up ")


def classify_rate_bucket(label: Any) -> Optional[str]:
    """把预测市场档位标签归到 hold / hike / cut；识别不了返回 None。"""
    text = str(label or "").strip().lower()
    if not text:
        return None
    for w in _HOLD_WORDS:
        if w in text:
            return "hold"
    for w in _CUT_WORDS:
        if w in text:
            return "cut"
    for w in _HIKE_WORDS:
        if w in text:
            return "hike"
    return None


def normalize_rate_probs(buckets: Sequence[Any]) -> Dict[str, Optional[float]]:
    """归一化后不变/加息/降息。

    buckets: [{"label": str, "prob": float|None}, ...]（也接受 (label, prob) 元组）。
    先按档位求和，再整体归一（以识别到的档位概率之和为分母），
    **不做任何补 0 处理**：全部缺失时三项均为 None。
    """
    totals: Dict[str, float] = {"hold": 0.0, "hike": 0.0, "cut": 0.0}
    seen = False
    for b in buckets or ():
        label = b.get("label") if isinstance(b, dict) else (b[0] if isinstance(b, (list, tuple)) and b else None)
        raw = b.get("prob") if isinstance(b, dict) else (b[1] if isinstance(b, (list, tuple)) and len(b) > 1 else None)
        prob = _safe_float(raw)
        if prob is None:
            continue
        kind = classify_rate_bucket(label)
        if kind is None:
            continue
        seen = True
        totals[kind] += prob
    total = totals["hold"] + totals["hike"] + totals["cut"]
    if not seen or total <= 0:
        return {"hold": None, "hike": None, "cut": None}
    return {k: totals[k] / total for k in ("hold", "hike", "cut")}


def _prediction_buckets(event: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    markets = event.get("markets")
    if isinstance(markets, list):
        for m in markets:
            if not isinstance(m, dict):
                continue
            label = m.get("groupItemTitle") or m.get("title") or m.get("question") or m.get("label")
            prob = m.get("probability")
            if prob is None:
                prices = m.get("outcomePrices") or m.get("outcome_prices")
                if isinstance(prices, str):
                    prices = [p.strip() for p in prices.strip("[]").split(",") if p.strip()]
                if isinstance(prices, list) and prices:
                    prob = _safe_float(prices[0])
            out.append({"label": label, "prob": _safe_float(prob), "detail": m})
    outcomes = event.get("outcomes")
    probs = event.get("probabilities") or event.get("probs") or event.get("outcomePrices")
    if not out and isinstance(outcomes, list):
        if isinstance(probs, str):
            probs = [p.strip() for p in probs.strip("[]").split(",") if p.strip()]
        for i, label in enumerate(outcomes):
            prob = _safe_float(probs[i]) if isinstance(probs, list) and i < len(probs) else None
            out.append({"label": label, "prob": prob, "detail": {}})
    return out


def _screenshot_note(prediction: Dict[str, Any], event: Dict[str, Any]) -> str:
    for src in (event, prediction):
        if not isinstance(src, dict):
            continue
        path = src.get("screenshot_path") or src.get("screenshot") or src.get("snapshot")
        if path:
            return "截图可用：%s" % path
        flag = src.get("screenshot_available")
        if flag is True:
            return "截图可用（未记录路径）"
        note = src.get("screenshot_note") or src.get("snapshot_note")
        if note:
            return "截图不可用：%s" % note
        if flag is False:
            return "截图不可用：未说明原因"
    return "截图不可用：未启用截图（playwright 为可选依赖，缺失时明示）"


def _write_prediction_sheet(wb: Workbook, prediction: Optional[Dict[str, Any]]) -> None:
    ws = wb.create_sheet(sanitize_sheet_name("预测市场"))
    widths = (44, 20, 22, 12, 14, 12, 12, 12, 22, 16, 46)
    _sheet(ws, list(PREDICTION_COLUMNS), None, widths, subtitle="预测市场（Polymarket）")

    prediction = prediction if isinstance(prediction, dict) else {}
    events: List[Dict[str, Any]] = []
    raw_events = prediction.get("events")
    if isinstance(raw_events, list):
        events = [e for e in raw_events if isinstance(e, dict)]
    elif isinstance(prediction.get("event"), dict):
        events = [prediction["event"]]
    elif prediction.get("event_id") or prediction.get("title") or prediction.get("question"):
        events = [prediction]

    row = 3
    if not events:
        reason = prediction.get("reason") or prediction.get("error") or \
            "预测市场数据未获取（本机不可达或未启用）"
        ws.cell(row=row, column=1, value="（无事件）").border = BORDER
        ws.cell(row=row, column=11, value="%s；%s" % (reason, _screenshot_note(prediction, {}))).border = BORDER
        ws.auto_filter.ref = "A2:K%d" % row
        return

    for event in events:
        title = event.get("title") or event.get("question") or event.get("slug") or "（无标题）"
        end_date = event.get("end_date") or event.get("endDate") or event.get("deadline") or ""
        updated = event.get("updated_at") or event.get("updatedAt") or event.get("data_time") or ""
        source = event.get("source") or event.get("url") or "polymarket"
        buckets = _prediction_buckets(event)
        norm = normalize_rate_probs(buckets)
        shot = _screenshot_note(prediction, event)
        if not buckets:
            ws.cell(row=row, column=1, value=title).border = BORDER
            ws.cell(row=row, column=2, value=str(end_date) or None).border = BORDER
            ws.cell(row=row, column=9, value=str(updated) or None).border = BORDER
            ws.cell(row=row, column=10, value=str(source)).border = BORDER
            ws.cell(row=row, column=11, value="%s；无可用档位概率（留空，不用 0 冒充）" % shot).border = BORDER
            row += 1
            continue
        for bucket in buckets:
            prob = bucket["prob"]
            kind = classify_rate_bucket(bucket["label"])
            ws.cell(row=row, column=1, value=title).border = BORDER
            ws.cell(row=row, column=2, value=str(end_date) or None).border = BORDER
            ws.cell(row=row, column=3, value=bucket["label"] or None).border = BORDER
            ws.cell(row=row, column=4, value=prob).border = BORDER
            ws.cell(row=row, column=5, value=prob).border = BORDER
            ws.cell(row=row, column=6, value=norm["hold"]).border = BORDER
            ws.cell(row=row, column=7, value=norm["hike"]).border = BORDER
            ws.cell(row=row, column=8, value=norm["cut"]).border = BORDER
            ws.cell(row=row, column=9, value=str(updated) or None).border = BORDER
            ws.cell(row=row, column=10, value=str(source)).border = BORDER
            note = shot
            if prob is None:
                note = _join_notes([note, "该档位概率缺失，留空"])
            if kind is None:
                note = _join_notes([note, "档位未识别（不参与归一化）"])
            ws.cell(row=row, column=11, value=note).border = BORDER
            for col in (4, 5, 6, 7, 8):
                if isinstance(ws.cell(row=row, column=col).value, float):
                    ws.cell(row=row, column=col).number_format = "0.00%"
            row += 1
    ws.auto_filter.ref = "A2:K%d" % max(2, row - 1)


# ================================================================ 数据源状态
def _status_rows(source_status: Any) -> List[Dict[str, Any]]:
    if source_status is None:
        return []
    if isinstance(source_status, list):
        raw = source_status
    elif isinstance(source_status, dict):
        if isinstance(source_status.get("rows"), list):
            raw = source_status["rows"]
        elif isinstance(source_status.get("by_category"), dict):
            raw = []
            for cat, rows in source_status["by_category"].items():
                for r in rows or []:
                    if isinstance(r, dict):
                        raw.append(dict(r, category=r.get("category") or cat))
        elif isinstance(source_status.get("attempts"), list):
            raw = source_status["attempts"]
        else:
            return []
    else:
        rows_attr = getattr(source_status, "rows", None)
        raw = list(rows_attr) if isinstance(rows_attr, list) else []
    out: List[Dict[str, Any]] = []
    for r in raw:
        if isinstance(r, dict):
            out.append(r)
        elif hasattr(r, "to_row"):
            out.append(r.to_row())
        elif hasattr(r, "__dict__"):
            out.append(dict(vars(r)))
    return out


def _hit_text(value: Any) -> str:
    if value is True:
        return "命中"
    if value is False:
        return "未命中"
    return ""


def _write_source_status_sheet(wb: Workbook, source_status: Any, panel_result: PanelResult) -> None:
    ws = wb.create_sheet(sanitize_sheet_name("数据源状态"))
    widths = (16, 14, 10, 12, 44, 22, 52)
    _sheet(ws, list(SOURCE_COLUMNS), None, widths, subtitle="数据源状态（逐源尝试记录）")

    # 显式传入的空列表 = 确实没有记录，不再回落到 source_summary（禁止假装有数据）
    rows = _status_rows(source_status) if source_status is not None \
        else _status_rows(panel_result.source_summary)
    row = 3
    if not rows:
        ws.cell(row=row, column=1, value="（无记录）").border = BORDER
        ws.cell(row=row, column=5, value="没有可用 source_status 记录（未执行更新或全部来源未记录）").border = BORDER
        ws.auto_filter.ref = "A2:G%d" % row
    else:
        for r in rows:
            category = r.get("category") or r.get("kind") or ""
            provider = r.get("provider") or r.get("source") or r.get("name") or ""
            hit = r.get("hit")
            if hit is None and r.get("ok") is not None:
                hit = bool(r.get("ok"))
            elapsed = r.get("elapsed_ms")
            if elapsed is None:
                elapsed = r.get("elapsed")
            failure = _join_notes([
                r.get("error_kind"), r.get("error_message"), r.get("note"),
                None if hit else (r.get("reason") or ""),
            ])
            ws.cell(row=row, column=1, value=category or None).border = BORDER
            ws.cell(row=row, column=2, value=provider or None).border = BORDER
            ws.cell(row=row, column=3, value=_hit_text(hit) or None).border = BORDER
            ws.cell(row=row, column=4, value=_safe_float(elapsed)).border = BORDER
            ws.cell(row=row, column=5, value=failure or None).border = BORDER
            ws.cell(row=row, column=6, value=r.get("data_time") or None).border = BORDER
            ws.cell(row=row, column=7, value=r.get("url") or None).border = BORDER
            row += 1
        ws.auto_filter.ref = "A2:G%d" % max(2, row - 1)


# ================================================================ 入口
def export(result: PanelResult, path: Any, macro: Optional[Dict[str, Any]] = None,
           prediction: Optional[Dict[str, Any]] = None, source_status: Any = None) -> Path:
    """把 PanelResult 导出为 xlsx，返回实际写入的路径。

    参数
    ----
    result : panel.PanelResult（GUI/Excel/回测共用视图契约）
    path : 目标文件路径；若传入已存在的目录，则在该目录下生成带时间戳的文件名
    macro : 宏观字典（缺省回落到 result.macro）
    prediction : 预测市场字典（缺省回落到 result.prediction）
    source_status : SourceStatus 对象、to_dict() 结果或行列表（缺省回落到 result.source_summary）
    """
    if not isinstance(result, PanelResult):
        raise TypeError("export 需要 panel.PanelResult，实际收到 %r" % type(result).__name__)

    macro = result.macro if macro is None else macro
    prediction = result.prediction if prediction is None else prediction
    if source_status is None:
        source_status = result.source_summary

    target = Path(path)
    if target.is_dir():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = target / ("etf_panel_%s.xlsx" % stamp)
    target.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    wb.remove(wb.active)          # 去掉默认 Sheet，保证工作表顺序与 SHEET_ORDER 完全一致

    for key, title in SHEET_ORDER:
        if key in GROUP_SHEET_KEYS:
            panels = list(result.group_panels(key))
            if not panels:
                panels = [p for p in result.panels.values() if p.group == key]
            if key == "index" and not panels:
                panels = [p for p in result.panels.values() if p.is_index]
            _write_group_sheet(wb, key, title, panels)
        elif key == "macro":
            _write_macro_sheet(wb, macro)
        elif key == "prediction":
            _write_prediction_sheet(wb, prediction)
        elif key == "source_status":
            _write_source_status_sheet(wb, source_status, result)

    wb.properties.title = "境外 ETF 牛熊信号面板"
    wb.properties.creator = "etf_tool"
    wb.properties.description = DISCLAIMER
    wb.active = 0
    wb.save(str(target))
    return target


#: 兼容别名（GUI 可能按旧名字调用）
export_panel_result = export
