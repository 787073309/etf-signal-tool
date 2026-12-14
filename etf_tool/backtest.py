# -*- coding: utf-8 -*-
"""回测引擎：逐时点重算、防未来函数、事件后表现统计。

设计原则（对应 CLAUDE.md 第 2.3 条与 TASK 阶段 8）：

1. **决策只用 i 及之前的数据，评估只用 i 之后的数据。**
   walk_forward 在第 i 个时点只把 bars[:i+1] 交给 detector，
   绝不把未来的 K 线或未来的信号结论喂给判定逻辑。
2. **缺失即 None，不填 0。** 样本量为 0 时所有统计量返回 None。
3. **信号去重。** 同一信号名在样本内只保留**首次触发**事件（TASK 要求「收集所有首次触发事件」）。

本模块只依赖标准库 + etf_tool 内部模块，不引入 pandas/numpy。
"""
from __future__ import annotations

import importlib
from datetime import datetime
from math import fsum
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from .config import DEFAULT, BacktestConfig, TrendConfig
from .indicators import max_drawdown
from .models import Bar, SignalResult

__all__ = [
    "forward_return",
    "forward_extreme",
    "max_drawdown",
    "normalize_event",
    "normalize_events",
    "evaluate_events",
    "evaluate_signal_events",
    "walk_forward",
    "divergence_followthrough",
    "run_trend_backtest",
    "load_trend_detector",
    "extract_trend_events",
    "DEFAULT_HORIZONS",
    "SIGNAL_LABELS",
]

DEFAULT_HORIZONS: tuple = (20, 60)

#: 事件 side -> 中文标签（写入统计结果的 label 字段）
SIGNAL_LABELS: Dict[str, str] = {
    "buy": "好的买点",
    "sell": "好的卖点",
    "divergence_bottom": "底背离",
    "divergence_top": "顶背离",
    # walk_forward 也可能从 detector 里收集到状态类信号，一并给出标签
    "bull": "牛市",
    "bear": "熊市",
    "strong": "股价强势",
    "weak": "股价弱势",
    "B1": "缠论第一买点",
    "B2": "缠论第二买点",
    "B3": "缠论第三买点",
    "S1": "缠论第一卖点",
    "S2": "缠论第二卖点",
}

#: 看空方向的事件（收益为负=「跌对了」，胜率口径 = 负收益占比）
BEARISH_SIDES = frozenset({"sell", "divergence_top", "bear", "weak", "S1", "S2"})


# ================================================================ 基础工具
def _closes(bars: Sequence[Bar]) -> List[float]:
    """取收盘价序列。"""
    return [b.close for b in (bars or [])]


class _CloseBar:
    """轻量适配：只暴露 close，供 forward_return 复用（避免反复构造 Bar）。"""

    __slots__ = ("close",)

    def __init__(self, close: float) -> None:
        self.close = close


def _norm_horizons(horizons: Iterable[int]) -> tuple:
    """去重 + 升序 + 只保留正整数。"""
    out: List[int] = []
    for h in horizons or ():
        try:
            ih = int(h)
        except (TypeError, ValueError):
            continue
        if ih > 0 and ih not in out:
            out.append(ih)
    return tuple(sorted(out)) or DEFAULT_HORIZONS


def _pct(values: Sequence[float]) -> Optional[float]:
    """样本均值；空样本返回 None（禁止用 0 冒充）。"""
    vals = list(values)
    return None if not vals else fsum(vals) / len(vals)


def _median(values: Sequence[float]) -> Optional[float]:
    vals = sorted(values)
    if not vals:
        return None
    n = len(vals)
    mid = n // 2
    return vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2.0


def _win_rate(values: Sequence[float], bearish: bool = False) -> Optional[float]:
    """胜率 = 正收益占比；看空事件为负收益占比。空样本返回 None。"""
    vals = list(values)
    if not vals:
        return None
    if bearish:
        return sum(1 for v in vals if v < 0) / len(vals)
    return sum(1 for v in vals if v > 0) / len(vals)


def _as_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _date_str(value: Any) -> str:
    """把 Bar/datetime/str 转成 YYYY-MM-DD（不可得返回空串）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if hasattr(value, "strftime"):
        try:
            return value.strftime("%Y-%m-%d")
        except Exception:
            return str(value)
    return str(value)


# ================================================================ 前瞻收益
def forward_return(bars: Sequence[Bar], index: int, horizon: int) -> Optional[float]:
    """以 index 之后第 horizon 根收盘计算的简单收益。

    * 基点 = bars[index].close（信号在 i 收盘触发，故 i 收盘价可交易）
    * 终点 = bars[index + horizon].close
    * 不足 horizon 根（index + horizon >= len(bars)）返回 None，绝不缩短窗口。
    """
    if bars is None:
        return None
    n = len(bars)
    if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index >= n:
        return None
    try:
        h = int(horizon)
    except (TypeError, ValueError):
        return None
    if h <= 0 or index + h >= n:
        return None
    base = bars[index].close
    if not base:
        return None
    return bars[index + h].close / base - 1.0


def forward_extreme(bars: Sequence[Bar], index: int, horizon: int) -> Optional[Dict[str, float]]:
    """信号后 horizon 根（不含信号当日）的极值表现。

    返回 {"mfe","mae","last"}：最大有利偏移 / 最大不利偏移 / 区间末收益；
    不足 horizon 根返回 None。用于「顶背离后跌幅」这类口径。
    """
    if bars is None:
        return None
    n = len(bars)
    if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index >= n:
        return None
    try:
        h = int(horizon)
    except (TypeError, ValueError):
        return None
    if h <= 0 or index + h >= n:
        return None
    base = bars[index].close
    if not base:
        return None
    window = list(bars[index + 1:index + h + 1])
    return {
        "mfe": max(b.close for b in window) / base - 1.0,
        "mae": min(b.close for b in window) / base - 1.0,
        "last": bars[index + h].close / base - 1.0,
    }


# ================================================================ 事件归一化
def normalize_event(event: Any) -> Optional[Dict[str, Any]]:
    """把 dict 事件归一为内部事件 dict。

    统一键: index / date / name / side / detail。
    无法识别（缺 index）返回 None。
    """
    if not isinstance(event, dict):
        return None
    idx = _as_int(event.get("index"))
    if idx is None:
        for alt in ("trigger_index", "confirm_index", "pivot2_index"):
            idx = _as_int(event.get(alt))
            if idx is not None:
                break
    if idx is None:
        return None
    date = event.get("date")
    if date in (None, ""):
        date = event.get("trigger_date") or event.get("confirm_date") or ""
    if not isinstance(date, str):
        date = _date_str(date)
    name = event.get("name") or event.get("side") or event.get("signal") or ""
    side = event.get("side") or name
    detail = event.get("detail")
    if detail in (None, ""):
        detail = event.get("reason") or ""
    return {
        "index": idx,
        "date": str(date),
        "name": str(name),
        "side": str(side),
        "detail": str(detail),
    }


def normalize_events(events: Optional[Iterable[Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for e in events or ():
        norm = normalize_event(e)
        if norm is not None:
            out.append(norm)
    out.sort(key=lambda e: e["index"])
    return out


def _is_bearish(side: str) -> bool:
    return str(side).lower() in BEARISH_SIDES


# ================================================================ 事件统计
def evaluate_events(bars: Sequence[Bar], events: Optional[Iterable[Any]],
                    horizons: Sequence[int] = DEFAULT_HORIZONS) -> Dict[str, Any]:
    """统计每个信号名的样本量、N 日平均收益、胜率、中位数、最大回撤。

    参数
    ----
    bars : 日K序列（严格递增）
    events : [{"index":int,"date":str,"name":str,"side":str,"detail":str}, ...]
    horizons : 评估窗口（交易日根数），默认 (20, 60)

    返回
    ----
    {"horizons": (..), "total_events": int, "signals": {name: 统计块}}

    统计块字段: label / side / bearish / sample_size / events /
    sample_Nd / returns_Nd / avg_return_Nd / win_rate_Nd / median_return_Nd /
    max_drawdown_Nd。

    **样本量为 0 时所有统计量返回 None（不是 0）。**
    """
    hs = _norm_horizons(horizons)
    bar_list = list(bars or [])
    n = len(bar_list)
    raw_events = list(events or [])
    norm_events = normalize_events(raw_events)
    proxies = [_CloseBar(b.close) for b in bar_list]

    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for ev in norm_events:
        buckets.setdefault(ev["name"] or ev["side"] or "unknown", []).append(ev)

    signals: Dict[str, Any] = {}
    for name, group in buckets.items():
        side = group[0]["side"]
        bearish = _is_bearish(side)
        per_h: Dict[str, Dict[str, Any]] = {}
        ev_rows: List[Dict[str, Any]] = []
        for h in hs:
            rets: List[float] = []
            mdds: List[float] = []
            for ev in group:
                i = ev["index"]
                r = forward_return(proxies, i, h)
                if r is not None:
                    rets.append(r)
                # 信号后区间净值（起点 1.0）用于最大回撤
                if 0 <= i < n and i + h < n:
                    base = bar_list[i].close
                    if base:
                        equity = [1.0] + [bar_list[j].close / base for j in range(i + 1, i + h + 1)]
                        mdds.append(max_drawdown(equity))
                ev_rows.append({
                    "index": i, "date": ev["date"], "side": side,
                    "detail": ev["detail"], "return_%dd" % h: r,
                })
            per_h[str(h)] = {
                "sample": len(rets),
                "avg": _pct(rets),
                "win_rate": _win_rate(rets, bearish),
                "median": _median(rets),
                "max_drawdown": (min(mdds) if mdds else None),
            }
        available = [v for v in per_h.values() if v["sample"] > 0]
        block: Dict[str, Any] = {
            "name": name,
            "label": SIGNAL_LABELS.get(side, name),
            "side": side,
            "bearish": bearish,
            "total": len(group),
            "sample_size": (max(v["sample"] for v in available) if available else 0),
            "events": ev_rows,
        }
        for h in hs:
            d = per_h[str(h)]
            block["sample_%dd" % h] = d["sample"]
            block["avg_return_%dd" % h] = d["avg"]
            block["win_rate_%dd" % h] = d["win_rate"]
            block["median_return_%dd" % h] = d["median"]
            block["max_drawdown_%dd" % h] = d["max_drawdown"]
        signals[name] = block

    return {"horizons": hs, "total_events": len(norm_events),
            "skipped_events": len(raw_events) - len(norm_events), "signals": signals}


def evaluate_signal_events(timeline_events: Sequence[Dict[str, Any]],
                           name_filter: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """把 walk_forward 的时间线展开成 evaluate_events 能吃的扁平事件列表。

    walk_forward 输出里一个时点可能同时触发多个信号名（例如 bull + strong），
    这里展开成一行一个信号名，并保留触发日与索引。
    """
    wanted = set(name_filter) if name_filter else None
    out: List[Dict[str, Any]] = []
    for point in timeline_events or []:
        idx = _as_int(point.get("index"))
        if idx is None:
            continue
        for nm in point.get("triggered") or []:
            if wanted is not None and nm not in wanted:
                continue
            res = (point.get("signals") or {}).get(nm)
            detail = ""
            if isinstance(res, SignalResult):
                detail = res.note or ""
            elif isinstance(res, dict):
                detail = str(res.get("note") or res.get("reason") or "")
            out.append({
                "index": idx,
                "date": point.get("date") or "",
                "name": nm,
                "side": nm,
                "detail": detail,
            })
    return out


# ================================================================ 逐时点重算
def _as_signal_map(raw: Any) -> Dict[str, SignalResult]:
    """把 detector 的返回值归一为 {name: SignalResult}。"""
    out: Dict[str, SignalResult] = {}
    if raw is None:
        return out
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, SignalResult):
                out[str(key)] = value
            elif isinstance(value, dict):
                out[str(key)] = SignalResult(
                    name=str(key),
                    level=str(value.get("level", "state")),
                    triggered=value.get("triggered"),
                    trigger_date=value.get("trigger_date"),
                    evidence=value.get("evidence") or {},
                    invalid_date=value.get("invalid_date"),
                    note=str(value.get("note") or value.get("reason") or ""),
                    status=str(value.get("status") or ("OK" if value.get("triggered") is not None
                                                       else "DATA_INSUFFICIENT")),
                    confidence=value.get("confidence"),
                )
            elif isinstance(value, bool):
                out[str(key)] = SignalResult(name=str(key), triggered=value)
        return out
    if isinstance(raw, (list, tuple)):
        for value in raw:
            if isinstance(value, SignalResult):
                out[value.name] = value
            elif isinstance(value, dict) and value.get("name"):
                name = str(value["name"])
                sub = _as_signal_map({name: value})
                if name in sub:
                    out[name] = sub[name]
    return out


_AS_OF_NAMES = ("as_of", "now", "end", "end_at", "at")
_CFG_NAMES = ("cfg", "config")


def _default_min_bars(detector: Callable[..., Any], cfg: Any) -> int:
    """未显式指定 min_bars 时的默认值。

    只有「信号引擎」签名的 detector（参数含 as_of / cfg）才吃 cfg.trend.min_bars；
    通用 lambda 桩没有配置语义，默认从第 1 根K线就开始调用。
    """
    import inspect
    try:
        names = {p.name.lower() for p in inspect.signature(detector).parameters.values()}
    except (TypeError, ValueError):
        names = set()
    if not (names & set(_AS_OF_NAMES) or names & set(_CFG_NAMES)):
        return 1
    trend_cfg = getattr(cfg, "trend", None)
    mb = getattr(trend_cfg, "min_bars", None)
    if mb is None:
        mb = getattr(cfg, "min_bars", None)
    return 1 if mb is None else int(mb)


def _call_detector(detector: Callable[..., Any], prefix: Sequence[Bar], cfg: Any) -> Any:
    """按**参数名**派发调用，而不是按位置硬塞。

    signals/trend.py 的签名是 compute_trend_signals(bars, as_of=None, cfg=None)——
    第二个位置参数是 as_of 而不是 cfg，若一律按位置传 cfg 会误当时间用。
    这里对 as_of 传 prefix[-1].at（最后一根K线的收盘时刻，同样只含过去数据），
    对 cfg/config 传配置对象，其余带默认值的参数交给被调用方。
    """
    import inspect
    try:
        params = [p for p in inspect.signature(detector).parameters.values()
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    except (TypeError, ValueError):
        return detector(prefix)

    args: List[Any] = [prefix]
    for p in params[1:]:
        nm = p.name.lower()
        if nm in _AS_OF_NAMES:
            args.append(prefix[-1].at if prefix else None)
        elif nm in _CFG_NAMES:
            args.append(cfg)
        else:
            break           # 语义未知：不猜，交给默认值
    return detector(*args)


def walk_forward(bars: Sequence[Bar], detector: Callable[..., Any],
                 cfg: Any = None, min_bars: Optional[int] = None) -> List[Dict[str, Any]]:
    """逐时点重算：第 i 个时点只把 bars[:i+1] 交给 detector。

    TASK 要求「逐时点防未来函数」——本函数是验收核心：
    在任一时点 i，detector 能看到的最后一条数据就是 bars[i]，
    它不可能读到 i 之后的收盘价。

    参数
    ----
    bars : 日K序列
    detector : detector(prefix_bars) -> {name: SignalResult}；
        为兼容趋势引擎，也接受 detector(prefix_bars, cfg) 两参数签名
        （调用前用 inspect 判断，只传入前缀数据）。
    cfg : 可选配置，两参数 detector 才会用到
    min_bars : 少于该根数不调用 detector（默认取 cfg.trend.min_bars，再退回 1）

    返回
    ----
    [{"index","date","triggered":[信号名...],"signals":{name:SignalResult}}]，
    只包含**首次触发**的时点，按时间升序。
    """
    bar_list = list(bars or [])
    n = len(bar_list)
    if n == 0 or detector is None:
        return []

    if min_bars is None:
        min_bars = _default_min_bars(detector, cfg)
    min_bars = max(1, int(min_bars))

    fired: set = set()
    timeline: List[Dict[str, Any]] = []
    for i in range(n):
        if i + 1 < min_bars:
            continue
        prefix = bar_list[:i + 1]           # ← 关键：绝不传入 bars[i+1:]
        raw = _call_detector(detector, prefix, cfg)
        signals = _as_signal_map(raw)
        names = [k for k, v in signals.items()
                 if v is not None and v.triggered is True and k not in fired]
        if not names:
            continue
        fired.update(names)
        timeline.append({
            "index": i,
            "date": _date_str(bar_list[i].at),
            "triggered": names,
            "signals": {k: signals[k] for k in names},
        })
    return timeline


# ================================================================ 背离后表现
def divergence_followthrough(bars: Sequence[Bar], events: Optional[Iterable[Any]],
                             horizons: Sequence[int] = DEFAULT_HORIZONS) -> Dict[str, Any]:
    """背离后的表现：底背离后收益、顶背离后跌幅。

    返回 {"horizons":(..), "bottom": {...}, "top": {...}, "by_signal": {..}}。
    样本量为 0 时字段为 None（不是 0）。
    """
    hs = _norm_horizons(horizons)
    bar_list = list(bars or [])
    proxies = [_CloseBar(b.close) for b in bar_list]
    norm_events = normalize_events(events)   # 只接受带 index 的 dict 事件

    buckets: Dict[str, List[Dict[str, Any]]] = {"bottom": [], "top": []}
    by_signal: Dict[str, List[Dict[str, Any]]] = {}
    for ev in norm_events:
        key = (str(ev["side"]) + " " + str(ev["name"])).lower()
        if "bottom" in key or "底" in key:
            buckets["bottom"].append(ev)
        elif "top" in key or "顶" in key:
            buckets["top"].append(ev)
        by_signal.setdefault(ev["name"], []).append(ev)

    def _block(group: List[Dict[str, Any]], bearish: bool) -> Dict[str, Any]:
        block: Dict[str, Any] = {
            "label": "顶背离后表现" if bearish else "底背离后表现",
            "side": "top" if bearish else "bottom",
            "bearish": bearish,
            "sample_size": len(group),
            "index_range": ([min(e["index"] for e in group), max(e["index"] for e in group)]
                            if group else None),
            "dates": [e["date"] for e in group],
        }
        for h in hs:
            rets = [r for r in (forward_return(proxies, e["index"], h) for e in group) if r is not None]
            extremes = [x for x in (forward_extreme(bar_list, e["index"], h) for e in group)
                        if x is not None]
            block["sample_%dd" % h] = len(rets)
            block["return_%dd" % h] = _pct(rets)
            block["win_rate_%dd" % h] = _win_rate(rets, bearish)
            block["median_return_%dd" % h] = _median(rets)
            block["returns_%dd" % h] = rets
            if bearish:
                # 顶背离：跌幅 = 区间最差收益（负数），另附区间内最大反弹
                block["decline_%dd" % h] = (min(x["last"] for x in extremes) if extremes else None)
                block["max_bounce_%dd" % h] = (max(x["mfe"] for x in extremes) if extremes else None)
            else:
                block["max_further_drawdown_%dd" % h] = (min(x["mae"] for x in extremes) if extremes else None)
                block["max_gain_%dd" % h] = (max(x["mfe"] for x in extremes) if extremes else None)
        return block

    result: Dict[str, Any] = {"horizons": hs,
                              "bottom": _block(buckets["bottom"], False),
                              "top": _block(buckets["top"], True),
                              "by_signal": {}}
    for nm, group in by_signal.items():
        is_top = any(k in nm.lower() for k in ("top", "卖", "顶"))
        result["by_signal"][nm] = _block(group, is_top)
    return result


# ================================================================ 趋势回测适配层
TREND_KEYS = ("bull", "bear", "strong", "weak", "good_buy", "good_sell")


def load_trend_detector():
    """延迟导入 etf_tool.signals.trend.compute_trend_signals。

    signals/trend.py 由其他人并行编写，可能尚未落地；
    本模块必须在没有该文件时也能正常 import，故用 try/except ImportError。
    返回 (detector, note)；detector 为 None 时 note 说明原因（不假装成功）。
    """
    try:
        module = importlib.import_module(".signals.trend", __package__)
    except ImportError as exc:          # 模块还没写：不假装成功
        return None, "signals.trend 未就绪，无法回测趋势信号：%s" % exc
    func = getattr(module, "compute_trend_signals", None)
    if func is None:
        return None, "signals.trend 缺少 compute_trend_signals（见 docs/api-contract.md 第3节）"
    return func, ""


def extract_trend_events(timeline_events: Sequence[Dict[str, Any]],
                         include_states: bool = False) -> List[Dict[str, Any]]:
    """把 walk_forward 时间线转成 evaluate_events 的事件列表。

    默认只保留交易类事件（good_buy / good_sell），因为 bull/bear 这类状态信号是
    可持续状态而非一次事件，混进事件收益统计会重复计数。
    """
    wanted = set(TREND_KEYS) if include_states else {"good_buy", "good_sell"}
    side_map = {"good_buy": "buy", "good_sell": "sell"}
    out: List[Dict[str, Any]] = []
    for point in timeline_events or []:
        for nm in point.get("triggered") or []:
            if nm not in wanted:
                continue
            res = (point.get("signals") or {}).get(nm)
            trigger_date = (res.trigger_date if isinstance(res, SignalResult) else None) \
                or point.get("date") or ""
            out.append({
                "index": point["index"],
                "date": trigger_date,
                "name": nm,
                "side": side_map.get(nm, nm),
                "detail": (res.note if isinstance(res, SignalResult) else "") or "",
            })
    return out


def run_trend_backtest(bars: Sequence[Bar], cfg: Any = None,
                       detector: Optional[Callable[..., Any]] = None,
                       horizons: Sequence[int] = DEFAULT_HORIZONS) -> Dict[str, Any]:
    """薄适配层：跑「六类均线信号」的逐时点回测。

    参数
    ----
    bars : 日K序列
    cfg : AppConfig（缺省用 config.DEFAULT）；只读取 cfg.trend / cfg.backtest。
        **传给 detector 的是 cfg.trend（TrendConfig）**——signals/trend.py 的
        签名是 compute_trend_signals(bars, as_of, cfg: TrendConfig)，喂 AppConfig 会炸。
    detector : 可注入的桩 detector（测试用）。为 None 时才惰性导入 signals.trend。
    horizons : 评估窗口

    返回
    ----
    {"engine","note","bars","range","walk_forward","events","evaluate","divergence",
     "generated_at","disclaimer"}；
    当 detector 不可用（模块未就绪）时统计字段为 None 并给出 note，绝不编造数字。
    """
    app_cfg = cfg if cfg is not None else DEFAULT
    bt_cfg = getattr(app_cfg, "backtest", None) or BacktestConfig()
    hs = _norm_horizons(horizons if horizons else getattr(bt_cfg, "horizons", DEFAULT_HORIZONS))
    bar_list = list(bars or [])

    note = ""
    engine = "injected-detector"
    det = detector
    if det is None:
        det, note = load_trend_detector()
        engine = "etf_tool.signals.trend"

    base: Dict[str, Any] = {
        "engine": engine,
        "note": note,
        "horizons": hs,
        "bars": len(bar_list),
        "range": ([_date_str(bar_list[0].at), _date_str(bar_list[-1].at)] if bar_list else None),
        "walk_forward": [],
        "events": [],
        "evaluate": None,
        "divergence": None,
        "generated_at": datetime.now().astimezone().isoformat(),
        "disclaimer": "研究用途，不构成投资建议；逐时点重算，不使用未来数据。",
    }
    if det is None or not bar_list:
        return base

    trend_cfg = getattr(app_cfg, "trend", None) or TrendConfig()
    timeline = walk_forward(bar_list, det, trend_cfg)
    events = extract_trend_events(timeline)
    base["walk_forward"] = timeline
    base["events"] = events
    base["evaluate"] = evaluate_events(bar_list, events, hs)
    base["divergence"] = divergence_followthrough(bar_list, events, hs)
    return base
