# -*- coding: utf-8 -*-
"""日线 / 周线 MACD 顶底背离（重点修复“过早信号”）。

## 为什么旧算法会过早报警
参考实现 `macd_divergence (1)_gptwork-gpt-6.1-sol-make-generate.py` 用
「HIST 同号段 + 段内极值」判定：当 C 段**刚结束**（柱体第一次变号）就与 A 段比较。
问题在于：**一个“段”的结束并不等于价格极值已经出现**。价格可能只是短暂反弹，
随后继续创新低，而 C 段的 low 并不是真正的最低点。于是信号出现在价格仍在下跌的途中，
用户看到「底背离」却继续亏钱 —— 这正是任务书点名的实测误判。

## 新算法的四道闸门（docs/signal-spec.md 第二节）
1. **pivot 右侧确认**：摆动点必须左右各 N=5 根确认；未确认的极值绝不参与。
   确认日 = pivot_index + N，即价格极值出现后**至少**再过 N 根K线才知道它是极值。
2. **相邻同类 pivot 比较**，间距 10~120 根：底背离 = 后低点价格更低 + DIF 更高。
3. **触发确认**：pivot2 确认之后，必须等到 DIF/DEA 金叉（底）或死叉（顶），
   或 MACD 柱由缩转向，才输出信号；**信号日期 = 触发确认日**，不是 pivot 当日。
4. **有效期**：日线 20 根、周线 8 根，过期则 `expired=True` 且不再作为当前信号。

因此信号日必然满足：`confirm_date >= pivot2_date + N 根`，且 `trigger_date >= confirm_date`。
**本算法不预测最低点/最高点，只做滞后确认。**
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from ..config import MacdConfig
from ..indicators import macd
from ..models import Bar, validate_bars

TIMEFRAMES = ("daily", "weekly")


def _pivot_pairs(bars: Sequence[Bar], cfg: MacdConfig) -> List[Dict[str, Any]]:
    """找出全部已确认的摆动点（右侧 N 根严格极值）。"""
    n = len(bars)
    left, right = cfg.pivot_left, cfg.pivot_right
    out = []
    for j in range(n):
        if j - left < 0 or j + right > n - 1:
            continue
        hi_j = bars[j].high
        lo_j = bars[j].low
        if all(hi_j > bars[k].high for k in list(range(j - left, j)) + list(range(j + 1, j + right + 1))):
            out.append({"index": j, "kind": "H", "confirm_index": j + right, "price": hi_j,
                        "date": bars[j].date_str, "confirm_date": bars[j + right].date_str})
        elif all(lo_j < bars[k].low for k in list(range(j - left, j)) + list(range(j + 1, j + right + 1))):
            out.append({"index": j, "kind": "L", "confirm_index": j + right, "price": lo_j,
                        "date": bars[j].date_str, "confirm_date": bars[j + right].date_str})
    out.sort(key=lambda x: x["index"])
    return out


def _trend_trigger(dif: Sequence[float], dea: Sequence[float], hist: Sequence[float],
                   kind: str, start: int, cfg: MacdConfig) -> Optional[Tuple[int, str]]:
    """从 start 开始寻找触发确认：底背离要金叉/柱体由缩转向；顶背离镜像。"""
    n = len(hist)
    for i in range(max(start, 1), n):
        if kind == "bottom":
            if dif[i - 1] <= dea[i - 1] and dif[i] > dea[i]:
                return i, "golden_cross"
            if hist[i - 1] < 0 and hist[i] > hist[i - 1]:
                return i, "hist_turn"
        else:
            if dif[i - 1] >= dea[i - 1] and dif[i] < dea[i]:
                return i, "death_cross"
            if hist[i - 1] > 0 and hist[i] < hist[i - 1]:
                return i, "hist_turn"
    return None


def _legacy_early_detector(bars: Sequence[Bar], cfg: MacdConfig) -> List[Dict[str, Any]]:
    """**仅用于测试对照**的“原始过早算法”：
    把当前未确认的窗口极值与上一段极值比较，一旦价格更低（DIF 更高）立刻报警。
    该方法会把尚未确认的极值当作既成事实，因此常在最低点之前触发。
    """
    closes = [b.close for b in bars]
    dif, dea, hist = macd(closes, cfg.fast, cfg.slow, cfg.signal)
    out = []
    for i in range(cfg.warmup, len(bars)):
        window = bars[max(0, i - cfg.max_gap):i + 1]
        if len(window) < cfg.min_gap * 2:
            continue
        cur_low = min(b.low for b in window)
        cur_high = max(b.high for b in window)
        prev_window = bars[max(0, i - cfg.max_gap * 2):max(1, i - cfg.max_gap)]
        if not prev_window:
            continue
        prev_low = min(b.low for b in prev_window)
        prev_high = max(b.high for b in prev_window)
        cur_dif_low = min(dif[max(0, i - cfg.max_gap):i + 1])
        prev_dif_low = min(dif[max(0, i - cfg.max_gap * 2):max(1, i - cfg.max_gap)])
        cur_dif_high = max(dif[max(0, i - cfg.max_gap):i + 1])
        prev_dif_high = max(dif[max(0, i - cfg.max_gap * 2):max(1, i - cfg.max_gap)])
        if cur_low < prev_low and cur_dif_low > prev_dif_low:
            out.append({"signal": "daily_bottom_early", "kind": "bottom", "index": i,
                        "date": bars[i].date_str, "price": cur_low, "dif": cur_dif_low})
        if cur_high > prev_high and cur_dif_high < prev_dif_high:
            out.append({"signal": "daily_top_early", "kind": "top", "index": i,
                        "date": bars[i].date_str, "price": cur_high, "dif": cur_dif_high})
    return out


def detect_divergence(bars: List[Bar], timeframe: str = "daily",
                      cfg: Optional[MacdConfig] = None,
                      as_of: Optional[datetime] = None,
                      market_tz: str = "Asia/Shanghai") -> List[Dict[str, Any]]:
    """识别日线/周线 MACD 顶底背离。weekly 表示传入的 bars 已经是周K。"""
    cfg = cfg or MacdConfig()
    if timeframe not in TIMEFRAMES:
        raise ValueError("timeframe 必须是 daily 或 weekly")
    if as_of is not None:
        if as_of.tzinfo is None:
            raise ValueError("as_of 必须带时区")
        bars = [b for b in bars if b.at <= as_of]
    if len(bars) < cfg.warmup + 2 * cfg.pivot_right + cfg.min_gap:
        return []
    validate_bars(bars, market_tz)

    closes = [b.close for b in bars]
    dif, dea, hist = macd(closes, cfg.fast, cfg.slow, cfg.signal)
    pivots = _pivot_pairs(bars, cfg)
    expiry = cfg.daily_expiry_bars if timeframe == "daily" else cfg.weekly_expiry_bars
    last_index = len(bars) - 1

    events: List[Dict[str, Any]] = []
    used: set = set()
    for idx, p2 in enumerate(pivots):
        if p2["index"] < cfg.warmup:
            continue
        kind = "bottom" if p2["kind"] == "L" else "top"
        # 找同方向的前一个 pivot
        p1 = None
        for back in range(idx - 1, -1, -1):
            if pivots[back]["kind"] == p2["kind"]:
                p1 = pivots[back]
                break
        if p1 is None:
            continue
        gap = p2["index"] - p1["index"]
        if gap < cfg.min_gap or gap > cfg.max_gap:
            continue
        # 两点之间必须出现反向 pivot（构成一个完整波段）
        if not any(p["kind"] != p2["kind"] and p1["index"] < p["index"] < p2["index"] for p in pivots):
            continue
        p1_dif = dif[p1["index"]]
        p2_dif = dif[p2["index"]]
        p1_dea = dea[p1["index"]]
        p2_dea = dea[p2["index"]]
        if kind == "bottom":
            price_ok = p2["price"] < p1["price"] * (1 - cfg.price_margin)
            dif_ok = p2_dif > p1_dif + cfg.dif_margin
            dea_ok = p2_dea > p1_dea + cfg.dif_margin
            axis_ok = p2_dif < 0
        else:
            price_ok = p2["price"] > p1["price"] * (1 + cfg.price_margin)
            dif_ok = p2_dif < p1_dif - cfg.dif_margin
            dea_ok = p2_dea < p1_dea - cfg.dif_margin
            axis_ok = p2_dif > 0
        if not (price_ok and dif_ok and dea_ok and axis_ok):
            continue
        key = (p1["index"], p2["index"])
        if key in used:
            continue
        # 触发确认从 pivot 当日开始扫描：
        # 若触发在“右侧确认”之前就已出现，信号日取确认日（保证不早于右侧确认，
        # 这是“未被右侧确认的极值绝不能触发”的严格实现）；否则取真实触发日。
        trigger = _trend_trigger(dif, dea, hist, kind, p2["index"], cfg)
        if trigger is None:
            continue                      # 尚未触发确认：不输出（这是防过早的关键）
        t_index, t_name = trigger
        clamped = t_index < p2["confirm_index"]
        if clamped:
            t_index = p2["confirm_index"]
            t_name = t_name + "_at_confirm"
        used.add(key)
        invalid_index = t_index + expiry
        event = {
            "signal": f"{timeframe}_{kind}",
            "timeframe": timeframe,
            "kind": kind,
            "pivot1_index": p1["index"], "pivot1_date": p1["date"], "pivot1_price": p1["price"],
            "pivot1_dif": p1_dif, "pivot1_dea": p1_dea, "pivot1_confirm_date": p1["confirm_date"],
            "pivot2_index": p2["index"], "pivot2_date": p2["date"], "pivot2_price": p2["price"],
            "pivot2_dif": p2_dif, "pivot2_dea": p2_dea, "pivot2_confirm_index": p2["confirm_index"],
            "pivot2_confirm_date": p2["confirm_date"],
            "gap_bars": gap,
            "trigger": t_name, "confirm_index": t_index, "confirm_date": bars[t_index].date_str,
            "available_at": bars[t_index].at.isoformat(),
            "bars_since_pivot2": t_index - p2["index"],
            "invalid_index": invalid_index,
            "invalid_date": bars[invalid_index].date_str if invalid_index < len(bars) else None,
            "expired": bool(last_index >= invalid_index),
            "reason": (f"{timeframe} {'底' if kind == 'bottom' else '顶'}背离："
                       f"{p1['date']}→{p2['date']} 价格{'新低' if kind == 'bottom' else '新高'}"
                       f"（{p1['price']:.4f}→{p2['price']:.4f}），DIF "
                       f"{'抬升' if kind == 'bottom' else '走低'}（{p1_dif:.4f}→{p2_dif:.4f}）；"
                       f"pivot2 于 {p2['confirm_date']} 右侧确认，"
                       f"{bars[t_index].date_str} 出现{_trigger_label(t_name)}触发"
                       + ("（触发信号早于右侧确认，按确认日取信号日期）" if clamped else "")),
        }
        events.append(event)
    events.sort(key=lambda e: (e["confirm_index"], e["signal"]))
    return events


def _trigger_label(name: str) -> str:
    base = name.replace("_at_confirm", "")
    label = {"golden_cross": "DIF上穿DEA金叉", "death_cross": "DIF下穿DEA死叉",
             "hist_turn": "MACD柱由缩转向"}.get(base, base)
    return label + ("（确认日）" if name.endswith("_at_confirm") else "")


def active_divergences(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """仍处于有效期内的背离（用于 GUI/Excel 的“当前信号”）。"""
    return [e for e in events if not e.get("expired")]


def compute_macd_snapshot(bars: List[Bar], timeframe: str = "daily",
                          cfg: Optional[MacdConfig] = None,
                          as_of: Optional[datetime] = None) -> Dict[str, Any]:
    cfg = cfg or MacdConfig()
    if as_of is not None:
        bars = [b for b in bars if b.at <= as_of]
    if not bars:
        return {"dif": None, "dea": None, "hist": None, "date": None}
    closes = [b.close for b in bars]
    dif, dea, hist = macd(closes, cfg.fast, cfg.slow, cfg.signal)
    return {"dif": dif[-1], "dea": dea[-1], "hist": hist[-1], "date": bars[-1].date_str}


def latest_signal(events: List[Dict[str, Any]], kind: str, active_only: bool = True) -> Optional[Dict[str, Any]]:
    rows = [e for e in events if e["kind"] == kind and (not active_only or not e.get("expired"))]
    return rows[-1] if rows else None
