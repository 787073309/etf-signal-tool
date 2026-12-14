# -*- coding: utf-8 -*-
"""缠论五类买卖点的可计算化近似（**规则近似，非原典完整复原**）。

来源：所附《国内最牛的炒股理论，“缠论”解读和实战应用》（上/下），作者「奶员外」，2016-09-14 / 2016-09-21。
规则逐条落在 docs/signal-spec.md 第三节与 docs/chan-spec.md。

## 声明（必须随输出一起展示）
1. 文章中的三个买点**不是**严格缠论第一/二/三类买点，本实现按文章编号命名为 B1/B2/B3。
2. 文章明确未给出笔、线段、分型算法，因此本实现**不冒充**严格缠论；
   中枢用「三段连续区间的价格交集」近似，不是递归识别的次级别走势类型。
3. 所有百分比/窗口/倍数都是工程参数（config.ChanConfig），不是原文数值。
4. 信号在**当日收盘后**确认；回测最早下一交易日执行，不以当日极值成交。

## 男上位 / 女上位
MA5 > MA10 = 女上位（多头），否则男上位（空头）。
缠师原文：「出现第一次缠绕前，5日线的走势必须是十分有力的」——本实现用
「女上位且 MA5 上行」近似“有力”。
"""
from __future__ import annotations

from datetime import datetime
from math import fsum
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from ..config import ChanConfig
from ..indicators import sma
from ..models import Bar, SignalResult, STATUS_INSUFFICIENT, STATUS_OK, insufficient, validate_bars

B_SIGNALS = ("B1", "B2", "B3")
S_SIGNALS = ("S1", "S2")
CHAN_LABELS = {"B1": "缠论第一买点(长线·次新股)", "B2": "缠论第二买点(长线·年线回踩)",
               "B3": "缠论第三买点(中线·中枢)", "S1": "缠论第一卖点(加速冲顶)",
               "S2": "缠论第二卖点(第二波背弛/巨量)"}
APPROX_NOTE = "规则近似：文章版缠论，非缠师108篇完整形式化；中枢为三段区间交集代理。"


def _evidence(**kw) -> Dict[str, Any]:
    return kw


def compute_chan_events(bars: List[Bar], cfg: Optional[ChanConfig] = None,
                        market_bull: Optional[bool] = None,
                        listing_date: Optional[str] = None,
                        market_tz: str = "Asia/Shanghai") -> List[Dict[str, Any]]:
    """返回**全部历史触发点**（用于回测），按时间升序。

    每次触发形如：{"name": "B3", "index": i, "date": "YYYY-MM-DD",
                   "side": "buy"/"sell", "confidence": ..., "evidence": {...}}。
    compute_chan_signals 只保留最后一个信号（给面板用），回测需要全部触发点，
    因此单独提供本函数；两者共用同一套逐日状态机（_scan_chan），保证口径一致。
    """
    return _scan_chan(bars, cfg=cfg, market_bull=market_bull,
                      listing_date=listing_date, market_tz=market_tz,
                      collect_events=True)["events"]


def compute_chan_signals(bars: List[Bar], as_of: Optional[datetime] = None,
                         cfg: Optional[ChanConfig] = None,
                         market_bull: Optional[bool] = None,
                         listing_date: Optional[str] = None,
                         market_tz: str = "Asia/Shanghai") -> Dict[str, SignalResult]:
    """返回 B1/B2/B3/S1/S2 的 SignalResult（含证据链与置信度）。"""
    cfg = cfg or ChanConfig()
    if as_of is not None:
        if as_of.tzinfo is None:
            raise ValueError("as_of 必须带时区")
        bars = [b for b in bars if b.at <= as_of]
    names = B_SIGNALS + S_SIGNALS
    if not bars:
        return {k: insufficient(k, _level(k), "没有可用K线") for k in names}
    validate_bars(bars, market_tz)
    if len(bars) < cfg.min_bars:
        note = f"数据不足：缠论需要至少 {cfg.min_bars} 根日K（当前 {len(bars)} 根）以计算年线"
        return {k: insufficient(k, _level(k), note) for k in names}
    # 复用逐日状态机；compute_chan_signals 只取最后一个信号
    return _scan_chan(bars, cfg=cfg, market_bull=market_bull,
                      listing_date=listing_date, market_tz=market_tz)["best"]


def _scan_chan(bars: List[Bar], cfg: ChanConfig,
               market_bull: Optional[bool] = None,
               listing_date: Optional[str] = None,
               market_tz: str = "Asia/Shanghai",
               collect_events: bool = False) -> Dict[str, Any]:
    """逐日状态机：返回 {"best": {name: SignalResult}, "events": [...]}。

    只读取当前及之前的K线（无未来函数）；events 为全部历史触发点（回测用），
    best 为每个信号名最后一次触发（面板用）。
    """
    names = B_SIGNALS + S_SIGNALS

    closes = [b.close for b in bars]
    opens = [b.open for b in bars]
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    volumes = [b.volume for b in bars]
    ma_fast = sma(closes, cfg.fast)
    ma_slow = sma(closes, cfg.slow)
    ma_year = sma(closes, cfg.year)
    vol_base: List[Optional[float]] = [None] * len(bars)
    for i in range(cfg.volume_window, len(bars)):
        window = volumes[i - cfg.volume_window:i]
        vol_base[i] = fsum(window) / cfg.volume_window if window else None

    # 逐日状态机（只读当日及之前）
    state: Dict[str, Any] = {"annual": None, "center": None, "s1_active": False}
    peaks: List[int] = []
    troughs: List[int] = []
    best: Dict[str, Optional[Dict[str, Any]]] = {k: None for k in names}
    events: List[Dict[str, Any]] = []
    used_wave: set = set()
    b1_peak_used: set = set()

    def _record(name: str, idx: int, ev: Dict[str, Any], conf: str) -> None:
        """登记一次触发（回测用）。side: 买点=buy，卖点=sell。"""
        if not collect_events:
            return
        events.append({"name": name, "index": idx, "date": bars[idx].date_str,
                       "side": "buy" if name in B_SIGNALS else "sell",
                       "confidence": conf, "evidence": dict(ev)})

    for i in range(len(bars)):
        close, open_, high, low = closes[i], opens[i], highs[i], lows[i]
        mf, ms, my = ma_fast[i], ma_slow[i], ma_year[i]
        vb = vol_base[i]
        expanded = vb not in (None, 0) and volumes[i] >= cfg.breakout_volume * vb
        huge = vb not in (None, 0) and volumes[i] >= cfg.huge_volume * vb
        bull = True if market_bull is None else bool(market_bull)
        female = (mf is not None and ms is not None and mf > ms)   # 女上位
        male = (mf is not None and ms is not None and mf <= ms)     # 男上位
        ma_fast_up = mf is not None and i >= 1 and ma_fast[i - 1] is not None and mf > ma_fast[i - 1]

        # ---------------------------------------------------------- B1 第一买点（次新股）
        # 收盘放量创出“上市以来最高价”之上，且距前高至少 60 个交易日（约 10-12 周）
        if listing_date is not None and 0 < i < cfg.new_stock_max_bars:
            peak_i = max(range(i), key=lambda k: highs[k])
            peak = highs[peak_i]
            if (bull and i - peak_i >= cfg.consolidation_bars and expanded
                    and close > peak and closes[i - 1] <= peak and peak_i not in b1_peak_used):
                best["B1"] = _mk(
                    "B1", i, bars, cfg,
                    evidence=_evidence(
                        candidate_date=bars[peak_i].date_str, candidate_price=peak,
                        breakout_price=close, bars_since_peak=i - peak_i,
                        weeks_since_peak=round((i - peak_i) / 5, 1),
                        volume_ratio=round(volumes[i] / vb, 2) if vb else None,
                        volume_base=vb, listing_date=listing_date),
                    confidence="high", trigger="放量收盘突破上市以来最高价")
                _record("B1", i, {"candidate_date": bars[peak_i].date_str,
                                  "breakout_price": close,
                                  "bars_since_peak": i - peak_i}, "high")
                b1_peak_used.add(peak_i)

        # ---------------------------------------------------------- B2 第二买点（年线回踩）
        if state["annual"] is not None:
            b = state["annual"]
            if i - b > cfg.annual_retest_days or (my is not None and close < my * (1 - cfg.annual_tolerance)):
                state["annual"] = None
            elif (i > b and bull and my is not None
                  and low <= my * (1 + cfg.annual_tolerance) and low >= my * (1 - cfg.annual_tolerance)
                  and close >= my and close > open_
                  and volumes[i] <= cfg.shrink_volume * volumes[b]):
                best["B2"] = _mk(
                    "B2", i, bars, cfg,
                    evidence=_evidence(
                        candidate_date=bars[b].date_str, breakout_price=closes[b],
                        ma250=my, volume_ratio=round(volumes[i] / volumes[b], 3) if volumes[b] else None,
                        retest_bars=i - b, low_distance=low / my - 1.0, close_above_year=True,
                        year_line_tolerance=cfg.annual_tolerance),
                    confidence="high", trigger="放量突破年线后缩量回踩，收盘守住年线")
                _record("B2", i, {"candidate_date": bars[b].date_str, "ma250": my,
                                  "retest_bars": i - b}, "high")
                state["annual"] = None
        need = max(cfg.year + 5, cfg.annual_down_days + 1)
        if i >= need and state["annual"] is None and my is not None:
            past_return = closes[i - 1] / closes[i - 1 - cfg.annual_down_days] - 1.0
            year_up = ma_year[i - 5] is not None and my >= ma_year[i - 5] * (1 - 0.002)
            if (expanded and close > my and closes[i - 1] <= ma_year[i - 1]
                    and year_up and past_return <= cfg.annual_down_return):
                state["annual"] = i

        # ---------------------------------------------------------- pivot 确认（右侧 radius 根）
        pivot = _confirmed_pivot(highs, lows, i, cfg.pivot_radius, peaks, troughs)

        # ---------------------------------------------------------- 中枢代理 + B3
        center = state["center"]
        if center is not None and i - center["born"] > cfg.center_expiry:
            center = None
            state["center"] = None
        if center is None and i >= 3 * cfg.center_block:
            blocks = [(i - 3 * cfg.center_block + k * cfg.center_block,
                       i - 2 * cfg.center_block + k * cfg.center_block) for k in range(3)]
            zd = max(min(lows[a:b]) for a, b in blocks)
            zg = min(max(highs[a:b]) for a, b in blocks)
            if zd < zg and (zg - zd) / zd <= cfg.center_max_width:
                center = {"born": i, "zd": zd, "zg": zg, "trap": None, "breakout": None,
                          "min_low": float("inf"), "breakout_volume": None,
                          "block_start": i - 3 * cfg.center_block}
                state["center"] = center
                best.setdefault("_center", None)
        if center is not None:
            # 空头陷阱：男上位下破下轨后 5 日内快速收回
            if center["trap"] is None and low < center["zd"] and male:
                center["trap"] = i
                center["trap_low"] = low
            if center["trap"] is not None:
                t = center["trap"]
                if i - t > cfg.trap_days:
                    center["trap"] = None
                elif close > center["zd"] and close > open_ and len(troughs) >= 2:
                    a, bb = troughs[-2], troughs[-1]
                    before = [h for h in peaks if h < a]
                    between = [h for h in peaks if a < h < bb]
                    divergent = False
                    if before and between:
                        area1 = fsum(max(0.0, ma_slow[k] - ma_fast[k])
                                     for k in range(before[-1], a + 1) if ma_slow[k] is not None)
                        area2 = fsum(max(0.0, ma_slow[k] - ma_fast[k])
                                     for k in range(between[-1], bb + 1) if ma_slow[k] is not None)
                        divergent = (lows[bb] < lows[a] and area1 > 0
                                     and area2 < cfg.divergence_ratio * area1)
                    if bull and divergent and bb >= t - cfg.pivot_radius:
                        best["B3"] = _mk(
                            "B3", i, bars, cfg,
                            evidence=_evidence(
                                variant="trap", center_zd=center["zd"], center_zg=center["zg"],
                                center_born_date=bars[center["block_start"]].date_str,
                                trap_date=bars[t].date_str, trap_low=center.get("trap_low"),
                                recover_bars=i - t, ma_area_ratio=round(area2 / area1, 3) if area1 else None,
                                consolidation_bars=i - center["block_start"]),
                            confidence="medium", trigger="男上位跌破中枢下轨后快速收回（空头陷阱）")
                        _record("B3", i, {"variant": "trap", "center_zd": center["zd"],
                                          "center_zg": center["zg"],
                                          "trap_date": bars[t].date_str}, "medium")
                        center = None
                        state["center"] = None
            if center is not None:
                if center["breakout"] is None and expanded and close > center["zg"]:
                    center["breakout"] = i
                    center["breakout_volume"] = volumes[i]
                elif center["breakout"] is not None and i > center["breakout"]:
                    center["min_low"] = min(center["min_low"], low)
                    if center["min_low"] < center["zg"]:
                        state["center"] = None
                    elif (bull and female and low <= center["zg"] * 1.02 and close > open_
                          and volumes[i] <= cfg.shrink_volume * center["breakout_volume"]):
                        best["B3"] = _mk(
                            "B3", i, bars, cfg,
                            evidence=_evidence(
                                variant="retest", center_zd=center["zd"], center_zg=center["zg"],
                                center_born_date=bars[center["block_start"]].date_str,
                                breakout_date=bars[center["breakout"]].date_str,
                                breakout_price=closes[center["breakout"]],
                                volume_ratio=round(volumes[i] / center["breakout_volume"], 3),
                                consolidation_bars=center["breakout"] - center["block_start"],
                                female_position=True),
                            confidence="high", trigger="放量突破中枢上轨后首次缩量回踩不破")
                        _record("B3", i, {"variant": "retest", "center_zd": center["zd"],
                                          "center_zg": center["zg"],
                                          "breakout_date": bars[center["breakout"]].date_str},
                                "high")
                        state["center"] = None

        # ---------------------------------------------------------- S1 第一卖点（加速冲顶）
        n_, k_ = cfg.slow_rise_days, cfg.acceleration_days
        accel = False
        if i >= n_ + k_:
            old = closes[i - k_] / closes[i - k_ - n_] - 1.0
            recent = close / closes[i - k_] - 1.0
            bodies = [closes[j] / opens[j] - 1.0 for j in range(i - 2, i + 1)]
            accel = (cfg.slow_gain_min <= old <= cfg.slow_gain_max
                     and recent >= cfg.acceleration_gain
                     and recent / k_ >= cfg.acceleration_multiple * old / n_
                     and all(bd >= cfg.long_body for bd in bodies))
        if accel and not state["s1_active"]:
            best["S1"] = _mk(
                "S1", i, bars, cfg,
                evidence=_evidence(
                    slow_rise_days=n_, slow_gain=round(old, 4), accelerate_days=k_,
                    accelerate_gain=round(recent, 4), bodies=[round(bd, 4) for bd in bodies],
                    volume_ratio=round(volumes[i] / vb, 2) if vb else None),
                confidence="medium", trigger="缓慢推升后加速，连续三根长阳（收盘确认）")
            _record("S1", i, {"slow_gain": round(old, 4),
                              "accelerate_gain": round(recent, 4)}, "medium")
        state["s1_active"] = accel

        # ---------------------------------------------------------- S2 第二卖点（第二波背弛/巨量）
        if len(troughs) >= 2:
            l0, l1 = troughs[-2], troughs[-1]
            hs = [h for h in peaks if l0 < h < l1]
            if hs:
                h1 = hs[-1]
                gain = highs[h1] / lows[l0] - 1.0
                correction = 1 - lows[l1] / highs[h1]
                wave_key = (l0, h1, l1)
                if (gain >= cfg.first_wave_gain
                        and cfg.correction_min <= correction <= cfg.correction_max
                        and wave_key not in used_wave):
                    second_peak = pivot is not None and pivot[0] == "H" and pivot[1] > l1
                    h2 = pivot[1] if second_peak else i
                    area1 = fsum(max(0.0, ma_fast[k] - ma_slow[k])
                                 for k in range(l0, h1 + 1) if ma_fast[k] is not None)
                    area2 = fsum(max(0.0, ma_fast[k] - ma_slow[k])
                                 for k in range(l1, h2 + 1) if ma_fast[k] is not None)
                    divergence = second_peak and area1 > 0 and area2 < cfg.divergence_ratio * area1
                    if highs[h2] > highs[h1] and (divergence or (huge and high > highs[h1])):
                        best["S2"] = _mk(
                            "S2", i, bars, cfg,
                            evidence=_evidence(
                                wave_low0=bars[l0].date_str, wave_high1=bars[h1].date_str,
                                wave_low1=bars[l1].date_str, second_peak_date=bars[h2].date_str,
                                first_wave_gain=round(gain, 4), correction=round(correction, 4),
                                ma_area_ratio=round(area2 / area1, 3) if area1 else None,
                                divergence=bool(divergence),
                                huge_volume=bool(huge and high > highs[h1]),
                                confirmed_second_peak=bool(second_peak)),
                            confidence="medium",
                            trigger="第一波暴涨后第二波创新高但背弛/放巨量（需确认）")
                        _record("S2", i, {"wave_high1": bars[h1].date_str,
                                          "first_wave_gain": round(gain, 4),
                                          "correction": round(correction, 4),
                                          "divergence": bool(divergence)}, "medium")
                        used_wave.add(wave_key)

        # 记录“中枢存在”证据
        if center is not None:
            best["_center"] = {"zd": center["zd"], "zg": center["zg"],
                               "born_date": bars[center["block_start"]].date_str}

    out: Dict[str, SignalResult] = {}
    for k in names:
        item = best.get(k)
        if item is None:
            out[k] = SignalResult(
                name=k, level=_level(k), triggered=False, trigger_date=None,
                evidence={"label": CHAN_LABELS[k], "approx": APPROX_NOTE,
                          "center": best.get("_center"),
                          "market_bull_filter": market_bull,
                          "note": ("牛市前提不成立，买点被过滤" if (market_bull is False and k in B_SIGNALS)
                                   else "回溯窗口内未出现该形态")},
                status=STATUS_OK, confidence=None, note=APPROX_NOTE)
        else:
            out[k] = item
            out[k].evidence["label"] = CHAN_LABELS[k]
            out[k].evidence["approx"] = APPROX_NOTE
            out[k].evidence["market_bull_filter"] = market_bull
    return {"best": out, "events": events}


def _level(name: str) -> str:
    return "long" if name in ("B1", "B2") else ("mid" if name in ("B3", "S1", "S2") else "mid")


def _mk(name: str, i: int, bars: List[Bar], cfg: ChanConfig, evidence: Dict[str, Any],
        confidence: str, trigger: str) -> SignalResult:
    return SignalResult(
        name=name, level=_level(name), triggered=True, trigger_date=bars[i].date_str,
        evidence={**evidence, "trigger": trigger, "confirm_bars": cfg.pivot_radius,
                  "available_at": bars[i].at.isoformat(), "index": i},
        invalid_date=None, status=STATUS_OK, confidence=confidence,
        note=f"{APPROX_NOTE} 触发：{trigger}")


def _confirmed_pivot(highs: List[float], lows: List[float], i: int, radius: int,
                     peaks: List[int], troughs: List[int]):
    """只在今天确认 i-radius 日的极值，不回写过去（右侧确认）。"""
    if i < 2 * radius:
        return None
    j = i - radius
    win_hi = highs[j - radius:i + 1]
    win_lo = lows[j - radius:i + 1]
    is_low = lows[j] == min(win_lo) and win_lo.count(min(win_lo)) == 1
    is_high = highs[j] == max(win_hi) and win_hi.count(max(win_hi)) == 1
    if is_low == is_high:
        return None
    kind = "L" if is_low else "H"
    target, other = (troughs, peaks) if is_low else (peaks, troughs)
    if target and (not other or target[-1] > other[-1]):
        better = (lows[j] < lows[target[-1]]) if is_low else (highs[j] > highs[target[-1]])
        if better:
            target[-1] = j
        else:
            return None
    else:
        target.append(j)
    return (kind, j)


def male_female_position(bars: List[Bar], cfg: Optional[ChanConfig] = None,
                         as_of: Optional[datetime] = None) -> Dict[str, Any]:
    """男上位/女上位判定（MA5 vs MA10）。"""
    cfg = cfg or ChanConfig()
    if as_of is not None:
        bars = [b for b in bars if b.at <= as_of]
    closes = [b.close for b in bars]
    if len(closes) < cfg.slow + 1:
        return {"position": None, "note": "数据不足"}
    mf = sma(closes, cfg.fast)[-1]
    ms = sma(closes, cfg.slow)[-1]
    up = sma(closes, cfg.fast)[-1] > sma(closes, cfg.fast)[-2]
    return {"position": "女上位" if mf > ms else "男上位", "ma_fast": mf, "ma_slow": ms,
            "ma_fast_up": up, "note": ""}
