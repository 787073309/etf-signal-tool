# -*- coding: utf-8 -*-
"""纯标准库技术指标。不使用 pandas/numpy（符合任务依赖约束）。

所有函数只使用「当前及过去」的数据，天然无未来函数：
第 i 个输出只依赖输入序列的 0..i 元素。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from math import fsum, isfinite
from typing import Iterable, List, Optional, Sequence

from .models import Bar


# ---------------------------------------------------------------- 均线
def sma(values: Sequence[float], n: int) -> List[Optional[float]]:
    """简单移动平均；不足 n 根返回 None（不缩窗口）。"""
    if n < 1:
        raise ValueError("n 必须为正整数")
    out: List[Optional[float]] = [None] * len(values)
    for i in range(len(values)):
        if i + 1 >= n:
            out[i] = fsum(values[i - n + 1:i + 1]) / n
    return out


def ema(values: Sequence[float], n: int) -> List[float]:
    """指数移动平均；alpha = 2/(n+1)，以第一根为种子（与主流软件一致）。"""
    if n < 1:
        raise ValueError("n 必须为正整数")
    if not values:
        return []
    alpha = 2.0 / (n + 1.0)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(alpha * float(v) + (1 - alpha) * out[-1])
    return out


def macd(closes: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9):
    """返回 (dif, dea, hist)，hist = 2*(dif-dea)。"""
    ef, es = ema(closes, fast), ema(closes, slow)
    dif = [a - b for a, b in zip(ef, es)]
    dea = ema(dif, signal)
    hist = [2 * (a - b) for a, b in zip(dif, dea)]
    return dif, dea, hist


def diff_series(values: Sequence[Optional[float]]) -> List[Optional[float]]:
    """相邻差；任一端为 None 则输出 None。"""
    out: List[Optional[float]] = [None] * len(values)
    for i in range(1, len(values)):
        a, b = values[i], values[i - 1]
        out[i] = None if (a is None or b is None) else a - b
    return out


def pct_change(values: Sequence[Optional[float]], lag: int = 1) -> List[Optional[float]]:
    """相对 lag 期前的百分比变化。"""
    out: List[Optional[float]] = [None] * len(values)
    for i in range(lag, len(values)):
        a, b = values[i], values[i - lag]
        if a is None or b is None or b == 0:
            continue
        out[i] = a / b - 1.0
    return out


def rolling_max(values: Sequence[Optional[float]], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    for i in range(len(values)):
        window = [v for v in values[max(0, i - n + 1):i + 1] if v is not None]
        out[i] = max(window) if window else None
    return out


def rolling_min(values: Sequence[Optional[float]], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    for i in range(len(values)):
        window = [v for v in values[max(0, i - n + 1):i + 1] if v is not None]
        out[i] = min(window) if window else None
    return out


# ---------------------------------------------------------------- 摆动点
def swing_pivots(highs: Sequence[float], lows: Sequence[float], left: int, right: int,
                 confirmed_only: bool = True):
    """找出已确认的 swing pivot。

    索引 j 是高点枢轴当且仅当 high[j] 严格大于左右各 left/right 根的 high
    （相等视为未确认，避免平台误判）。返回 [(index, 'H'|'L', confirm_index), ...]，
    confirm_index = j + right，即“右侧确认完成”的那根K线：
    任何未被右侧确认的极值都不会出现在结果里（这是修复“过早信号”的核心）。
    """
    n = len(highs)
    assert len(lows) == n
    out = []
    for j in range(n):
        lo = max(0, j - left)
        hi = min(n - 1, j + right)
        if j - lo < left or hi - j < right:
            continue
        left_h = highs[lo:j]
        right_h = highs[j + 1:hi + 1]
        left_l = lows[lo:j]
        right_l = lows[j + 1:hi + 1]
        is_high = all(highs[j] > v for v in list(left_h) + list(right_h))
        is_low = all(lows[j] < v for v in list(left_l) + list(right_l))
        if is_high and not is_low:
            out.append((j, "H", j + right))
        elif is_low and not is_high:
            out.append((j, "L", j + right))
    if not confirmed_only:
        # 也返回尚未确认的极值（仅供测试比较“旧算法”）
        for j in range(n):
            lo, hi = max(0, j - left), n - 1
            if hi - j >= right or j - lo < left:
                continue
            left_h = highs[lo:j]
            right_h = highs[j + 1:n]
            if left_h and right_h:
                is_high = all(highs[j] > v for v in list(left_h) + list(right_h))
                is_low = all(lows[j] < v for v in list(left_l) + list(right_l))
                if is_high and not is_low:
                    out.append((j, "H", None))
                elif is_low and not is_high:
                    out.append((j, "L", None))
    out.sort(key=lambda x: (x[0], x[1]))
    return out


# ---------------------------------------------------------------- 周线
def resample_weekly(bars: Sequence[Bar], market_tz: str = "Asia/Shanghai") -> List[Bar]:
    """把日K聚合为周K（ISO 周，周一至周日，按市场本地日期）。

    口径：open=首根开盘，high=区间最高，low=区间最低，close=末根收盘，
    volume=区间求和，amount=区间求和（缺省为 None 则整周为 None），
    at=该周最后一根日K的收盘时刻（= 周K确认时刻）。
    节假日周不造K线；不足一周的当前周也会输出，调用方须自行按 as_of 判定是否已收盘。
    """
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(market_tz)
    buckets: dict = {}
    order: List[tuple] = []
    for b in bars:
        d = b.at.astimezone(tz).date()
        iso = d.isocalendar()
        key = (iso[0], iso[1])
        if key not in buckets:
            buckets[key] = []
            order.append(key)
    for b in bars:
        iso = b.at.astimezone(tz).date().isocalendar()
        buckets[(iso[0], iso[1])].append(b)
    out: List[Bar] = []
    for key in order:
        rows = buckets[key]
        if not rows:
            continue
        amounts = [r.amount for r in rows]
        out.append(Bar(
            at=rows[-1].at,
            open=rows[0].open,
            high=max(r.high for r in rows),
            low=min(r.low for r in rows),
            close=rows[-1].close,
            volume=fsum(r.volume for r in rows),
            amount=None if any(a is None for a in amounts) else fsum(amounts),
        ))
    out.sort(key=lambda b: b.at)
    return out


def week_key(dt: datetime, market_tz: str = "Asia/Shanghai") -> tuple:
    from zoneinfo import ZoneInfo
    iso = dt.astimezone(ZoneInfo(market_tz)).date().isocalendar()
    return (iso[0], iso[1])


# ---------------------------------------------------------------- 统计
def max_drawdown(equity: Sequence[float]) -> float:
    peak = equity[0]
    mdd = 0.0
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            mdd = min(mdd, v / peak - 1.0)
    return mdd


def realized_volatility(closes: Sequence[float], window: int = 20) -> Optional[float]:
    if len(closes) < window + 1:
        return None
    rets = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - window, len(closes))]
    mean = fsum(rets) / len(rets)
    var = fsum((r - mean) ** 2 for r in rets) / max(1, len(rets) - 1)
    return var ** 0.5


def mean(values: Iterable[float]) -> Optional[float]:
    vals = [v for v in values if v is not None and isfinite(v)]
    return None if not vals else fsum(vals) / len(vals)


def trading_days_between(a: date, b: date, calendar: Optional[set] = None) -> int:
    """两个日期之间的交易日数；提供 calendar（交易日集合）时精确计算，否则按工作日估算。"""
    if calendar:
        return sum(1 for d in sorted(calendar) if a < d <= b)
    n, cur = 0, a
    while cur < b:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            n += 1
    return n
