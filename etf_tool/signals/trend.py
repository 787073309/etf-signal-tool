# -*- coding: utf-8 -*-
"""六类均线信号：牛市 / 熊市 / 股价强势 / 股价弱势 / 好的买点 / 好的卖点。

口径以 docs/signal-spec.md 为准，阈值全部来自 config.TrendConfig。

防未来函数：
* 第 i 根K线的判定只读取 bars[0..i]；
* `compute_trend_series` 返回逐日结果，`compute_trend_signals` 只取最后一根；
* 每个信号带 available_at（该日收盘时刻），回测最早只能在之后成交。

与参考实现 ma_six_signals_GPTWork_GPT-6.1_sol_max_Make_Generate.py 的差异：
1. 年线“走平上翘”改用 20 日斜率窗口 + 最小斜率阈值（config.year_min_slope），
   而不是只看当日单日变化，避免单日噪声；
2. 20 日线拐头增加连续确认窗口（config.turn_confirm_days=2），避免单日假拐点；
3. 数据不足（< 300 根）统一返回 DATA_INSUFFICIENT，不再逐信号散落 None；
4. 输出统一为 models.SignalResult（名称/级别/触发日/证据/失效日/备注）。
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from math import fsum
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from ..config import TrendConfig
from ..indicators import sma
from ..models import Bar, SignalResult, STATUS_INSUFFICIENT, STATUS_OK, insufficient, validate_bars

LEVEL_STATE = "state"
LEVEL_EVENT = "event"

SIGNAL_NAMES = ("bull", "bear", "strong", "weak", "good_buy", "good_sell")
SIGNAL_LABELS = {"bull": "牛市", "bear": "熊市", "strong": "股价强势", "weak": "股价弱势",
                 "good_buy": "好的买点", "good_sell": "好的卖点"}


def _np(v) -> Optional[float]:
    return None if v is None else float(v)


def _cross_above(price: float, ma: float, eps: float) -> bool:
    return price > ma * (1 + eps)


def _cross_below(price: float, ma: float, eps: float) -> bool:
    return price < ma * (1 - eps)


def compute_trend_series(bars: List[Bar], cfg: Optional[TrendConfig] = None) -> List[Dict[str, Any]]:
    """逐日计算六类信号。返回长度与 bars 相同的列表，每项含 signals 与证据。"""
    cfg = cfg or TrendConfig()
    if not bars:
        return []
    validate_bars(bars, cfg.market_tz)
    closes = [b.close for b in bars]
    lows = [b.low for b in bars]
    highs = [b.high for b in bars]
    n = len(bars)
    short = sma(closes, cfg.short_days)
    year = sma(closes, cfg.year_days)

    # 年线斜率窗口需要 year_slope_days 根；年线本身需要 year_days 根
    need_year = cfg.year_days - 1
    need_year_window = cfg.year_days - 1 + cfg.year_slope_days
    need_short = cfg.short_days  # MA20 + 前一日MA20 比较
    need_bars = max(cfg.min_bars, need_year_window + 1)

    direction = 0            # MA20 最近非零方向
    down_streak = 0          # 连续下行根数（用于 turn_confirm_days）
    up_streak = 0
    pending_turn_down = None  # 首次由上行转下行的那一天（等待连续确认后才发卖点）
    breakout: Optional[int] = None      # 路径A：突破登记索引
    anchor: Optional[tuple] = None      # 路径B：(peak_index, quality)
    out: List[Dict[str, Any]] = []

    for i, b in enumerate(bars):
        m20 = short[i]
        m250 = year[i]
        prev_m20 = short[i - 1] if i >= 1 else None
        slope20 = None if (m20 is None or prev_m20 in (None, 0)) else m20 / prev_m20 - 1.0
        prev_dir = direction
        current = 0
        if slope20 is not None:
            current = 1 if slope20 > cfg.slope_eps else (-1 if slope20 < -cfg.slope_eps else 0)
        if current:
            direction = current
        up_streak = up_streak + 1 if current == 1 else 0
        down_streak = down_streak + 1 if current == -1 else 0
        # 记录“首次由上行转为下行”的候选日；只有连续下行达到确认窗口才成为卖点
        if current == -1 and prev_dir == 1:
            pending_turn_down = i
        elif current == 1:
            pending_turn_down = None

        year_slope = None
        if i >= need_year_window and year[i - cfg.year_slope_days] not in (None, 0):
            year_slope = m250 / year[i - cfg.year_slope_days] - 1.0

        evidence: Dict[str, Any] = {
            "close": b.close, "ma20": _np(m20), "ma250": _np(m250),
            "short_slope": slope20, "year_slope": year_slope,
            "year_slope_days": cfg.year_slope_days, "direction": direction,
        }

        sig: Dict[str, Optional[bool]] = {k: None for k in SIGNAL_NAMES}
        reasons: List[str] = []
        detail: Dict[str, Any] = {}

        # ---------------------------------------------------------- 牛市
        if i >= need_year_window:
            recent = []
            ok_recent = True
            for j in range(i - cfg.year_slope_days + 1, i + 1):
                if year[j] is None or year[j - 1] in (None, 0):
                    ok_recent = False
                    break
                recent.append(year[j] / year[j - 1] - 1.0)
            flat = ok_recent and all(d >= -cfg.year_flat_eps for d in recent)
            up = year_slope is not None and year_slope >= cfg.year_min_slope
            bull = _cross_above(b.close, m250, cfg.price_eps) and flat and up
            sig["bull"] = bool(bull)
            evidence["year_flat"] = flat
            evidence["year_min_slope"] = cfg.year_min_slope
            evidence["year_slope_ok"] = up
            if bull:
                reasons.append("收盘在年线上方，且年线20日斜率达标、近期未走弱")

        # ---------------------------------------------------------- 熊市
        if i >= cfg.year_days - 1 + cfg.pressure_days - 1:
            ok = True
            for j in range(i - cfg.pressure_days + 1, i + 1):
                if year[j] is None or not _cross_below(closes[j], year[j], cfg.price_eps):
                    ok = False
                    break
            sig["bear"] = bool(ok)
            if ok:
                reasons.append(f"连续{cfg.pressure_days}日收盘位于年线下方")

        # ---------------------------------------------------------- 强势
        if sig["bull"] is not None:
            strong = bool(sig["bull"] and m20 is not None and m20 > m250
                          and _cross_above(b.close, m20, cfg.price_eps))
            sig["strong"] = strong
            evidence["ma20_above_ma250"] = bool(m20 is not None and m20 > m250)
            if strong:
                reasons.append("多头排列：收盘 > MA20 > MA250 且牛市成立")

        # ---------------------------------------------------------- 弱势
        if i >= cfg.short_days + cfg.pressure_days - 1:
            ok = True
            for j in range(i - cfg.pressure_days + 1, i + 1):
                if short[j] is None or not _cross_below(closes[j], short[j], cfg.price_eps):
                    ok = False
                    break
            weak = bool(ok and current == -1 and down_streak >= cfg.turn_confirm_days)
            sig["weak"] = weak
            evidence["down_streak"] = down_streak
            if weak:
                reasons.append(f"连续{cfg.pressure_days}日收盘低于MA20，且MA20连续{down_streak}日下行")

        # ---------------------------------------------------------- 好的买点
        buy: Optional[bool] = None
        if m20 is not None and m250 is not None and i >= need_bars - 1:
            buy = False
            # 先处理旧状态（突破/候选峰），随后才登记今天的新状态，保证登记当天不能立刻触发
            if breakout is not None:
                expired = (i - breakout) > cfg.retest_max_bars
                left_year = not _cross_above(b.close, m250, cfg.price_eps)
                broke_line = b.close < m20 * (1 - cfg.touch_tol)
                if expired or left_year or broke_line:
                    breakout = None
                    reasons.append("突破候选失效（超时/跌回年线下方/收盘跌破MA20容差）")
                elif (i > breakout and prev_m20 is not None
                      and _cross_above(closes[i - 1], prev_m20, cfg.price_eps)
                      and lows[i] <= m20 * (1 + cfg.touch_tol)
                      and highs[i] >= m20 * (1 - cfg.touch_tol)
                      and _cross_above(b.close, m20, cfg.price_eps)
                      and (b.close / m20 - 1.0) <= cfg.near_tol):
                    buy = True
                    reasons.append("路径A：站上MA20后回踩，收盘贴线且MA20向上")
                    detail["path"] = "A"
                    detail["path_a"] = {
                        "breakout_index": breakout,
                        "breakout_date": bars[breakout].date_str,
                        "bars_since_breakout": i - breakout,
                        "close_distance": b.close / m20 - 1.0,
                        "ma20": m20, "touch_tol": cfg.touch_tol, "near_tol": cfg.near_tol,
                    }
                    breakout = None
            if anchor is not None:
                k, quality = anchor
                if b.close >= closes[k] or (i - k) > cfg.adjustment_max_bars:
                    anchor = None
                else:
                    tz = ZoneInfo(cfg.market_tz)
                    elapsed_calendar = (b.at.astimezone(tz).date()
                                        - bars[k].at.astimezone(tz).date()).days
                    # 20日拐点必须经过连续窗口确认（不用单日假拐点）
                    confirmed_up = up_streak >= cfg.turn_confirm_days
                    if (_cross_above(b.close, m250, cfg.price_eps)
                            and confirmed_up
                            and _cross_above(b.close, m20, cfg.price_eps)
                            and (b.close / m20 - 1.0) <= cfg.near_tol
                            and elapsed_calendar > cfg.adjustment_days):
                        buy = True
                        reasons.append("路径B：优质上涨后充分调整（>%d个自然日），MA20重新抬头且收盘贴线"
                                       % cfg.adjustment_days)
                        if detail.get("path") == "A":
                            detail["path"] = "A+B"
                        else:
                            detail["path"] = "B"
                        detail["path_b"] = {
                            "peak_index": k, "peak_date": bars[k].date_str,
                            "calendar_days_since_peak": elapsed_calendar,
                            "bars_since_peak": i - k,
                            "close_distance": b.close / m20 - 1.0,
                            "rise_quality": quality,
                        }
                        anchor = None
            # 登记今天的新突破 / 新候选峰
            if (i >= 1 and prev_m20 is not None
                    and _cross_above(b.close, m250, cfg.price_eps)
                    and _cross_above(b.close, m20, cfg.price_eps)
                    and not _cross_above(closes[i - 1], prev_m20, cfg.price_eps)):
                breakout = i
                detail["breakout_registered"] = i
            quality = _rise_quality(closes, i, cfg)
            if quality is not None and anchor is None:
                anchor = (i, quality)
        sig["good_buy"] = buy

        # ---------------------------------------------------------- 好的卖点
        sell: Optional[bool] = None
        if i >= cfg.short_days and m20 is not None:
            # 确认窗口：拐头当天不下结论，等连续下行达到 turn_confirm_days 才发信号，
            # 信号日 = 确认日（不早于拐头日，也不使用未来数据）。
            turn_down = (pending_turn_down is not None and down_streak >= cfg.turn_confirm_days)
            sell = bool(turn_down)
            if turn_down:
                reasons.append(
                    f"MA20由此前上行转为下行（拐头日 {bars[pending_turn_down].date_str}），"
                    f"连续{down_streak}日下行确认")
                detail["turn_down_candidate_index"] = pending_turn_down
                detail["turn_down_candidate_date"] = bars[pending_turn_down].date_str
                pending_turn_down = None
        sig["good_sell"] = sell

        # 数据不足：整段返回 None
        if i < need_bars - 1:
            sig = {k: None for k in SIGNAL_NAMES}
            reasons = [f"数据不足：需要至少 {need_bars} 根日K（当前 {i + 1} 根）"]

        evidence["reasons"] = reasons
        evidence["buy_detail"] = detail
        evidence["active_breakout_index"] = breakout
        evidence["active_peak_index"] = None if anchor is None else anchor[0]
        evidence["available_at"] = b.at.isoformat()
        out.append({"index": i, "date": b.date_str, "at": b.at, "signals": sig, "evidence": evidence})
    return out


def _rise_quality(closes: List[float], i: int, cfg: TrendConfig) -> Optional[Dict[str, float]]:
    """路径B的“优质上涨”质量定义：涨幅/上涨日占比/窗口最大回撤。"""
    if i < cfg.rise_bars:
        return None
    values = closes[i - cfg.rise_bars:i + 1]
    if values[-1] <= max(values[:-1]):
        return None
    gain = values[-1] / values[0] - 1.0
    up_fraction = sum(1 for a, b in zip(values, values[1:]) if b > a) / cfg.rise_bars
    peak = values[0]
    drawdown = 0.0
    for v in values:
        peak = max(peak, v)
        drawdown = max(drawdown, 1 - v / peak)
    if (gain >= cfg.rise_return and up_fraction >= cfg.rise_up_fraction
            and drawdown <= cfg.rise_max_drawdown):
        return {"start_index": i - cfg.rise_bars, "end_index": i, "gain": gain,
                "up_fraction": up_fraction, "max_drawdown": drawdown}
    return None


def _to_result(name: str, level: str, row: Dict[str, Any], cfg: TrendConfig,
               insufficient_note: str = "") -> SignalResult:
    value = row["signals"].get(name)
    if value is None:
        return insufficient(name, level, insufficient_note or "数据不足", **{
            "bars": row["index"] + 1, "required_bars": max(cfg.min_bars, cfg.year_days + cfg.year_slope_days)})
    ev = dict(row["evidence"])
    invalid = None
    if name == "good_buy" and value:
        # 标注触发路径（A=站上MA20后回踩；B=优质上涨后充分调整再抬头）
        buy_detail = ev.get("buy_detail") or {}
        paths = [p for p in ("A", "B") if buy_detail.get("path_" + p.lower())]
        ev["path"] = buy_detail.get("path") or ("+".join(paths) if paths else "")
        ev["path_label"] = ("路径" + ev["path"]) if ev["path"] else ""
    if name == "good_sell" and value:
        invalid = None
    return SignalResult(
        name=name, level=level, triggered=bool(value), trigger_date=row["date"] if value else None,
        evidence=ev, invalid_date=invalid, status=STATUS_OK,
        note="；".join(ev.get("reasons", [])) if value else "",
    )


def compute_trend_signals(bars: List[Bar], as_of: Optional[datetime] = None,
                          cfg: Optional[TrendConfig] = None) -> Dict[str, SignalResult]:
    """返回最新一根（as_of 之前最后一根）的六类信号。"""
    cfg = cfg or TrendConfig()
    if as_of is not None:
        if as_of.tzinfo is None:
            raise ValueError("as_of 必须带时区")
        bars = [b for b in bars if b.at <= as_of]
    if not bars:
        return {k: insufficient(k, LEVEL_STATE if k in ("bull", "bear", "strong", "weak") else LEVEL_EVENT,
                                "没有可用K线") for k in SIGNAL_NAMES}
    series = compute_trend_series(bars, cfg)
    row = series[-1]
    required = max(cfg.min_bars, cfg.year_days + cfg.year_slope_days)
    note = "" if row["index"] + 1 >= required else f"数据不足：需要至少 {required} 根日K（当前 {row['index'] + 1} 根）"
    state_names = ("bull", "bear", "strong", "weak")
    out: Dict[str, SignalResult] = {}
    for name in SIGNAL_NAMES:
        level = LEVEL_STATE if name in state_names else LEVEL_EVENT
        out[name] = _to_result(name, level, row, cfg, note)
        out[name].evidence["label"] = SIGNAL_LABELS[name]
    return out


def latest_state_text(signals: Dict[str, SignalResult]) -> str:
    """给 GUI/Excel 用的中文状态串（可多选）。"""
    order = [("bull", "牛市"), ("bear", "熊市"), ("strong", "股价强势"), ("weak", "股价弱势")]
    names = [label for key, label in order if signals.get(key) and signals[key].triggered is True]
    if not names:
        if any(signals.get(k) and signals[k].triggered is None for k, _ in order):
            return "数据不足"
        return "中性"
    return "、".join(names)


def latest_trade_text(signals: Dict[str, SignalResult]) -> str:
    """交易信号文本；买点带路径标注（路径A=站上回踩，路径B=优质上涨后充分调整）。"""
    names = []
    buy = signals.get("good_buy")
    if buy is not None and buy.triggered is True:
        path = str((buy.evidence or {}).get("path") or "")
        names.append("好的买点（路径%s）" % path if path else "好的买点")
    sell = signals.get("good_sell")
    if sell is not None and sell.triggered is True:
        names.append("好的卖点")
    if names:
        return "、".join(names)
    if any(signals.get(k) and signals[k].triggered is None for k in ("good_buy", "good_sell")):
        return "数据不足"
    return ""
