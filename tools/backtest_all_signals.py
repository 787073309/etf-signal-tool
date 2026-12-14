#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全信号回测：奶员外均线买卖点 + MACD 背离 + 缠论买卖点，按标签与总体统计胜率。

覆盖的信号族
------------
1. 奶员外（均线体系）：好的买点（路径A / 路径B 分开统计）、好的卖点；
   以及状态类（牛市/熊市/股价强势/股价弱势）作为**后验参照**（状态不是事件，不产生单次交易）。
2. MACD：日线底背离、日线顶背离、周线底背离、周线顶背离。
3. 缠论（规则近似）：B1/B2/B3 买点、S1/S2 卖点。

防未来函数
----------
* 均线买卖点用 etf_tool.backtest.walk_forward **逐时点重算**（第 i 点只用前 i+1 根K线）；
* MACD 背离用已确认 pivot + 触发确认，信号日 = 确认日；
* 缠论用逐日状态机（只读当前及之前），事件日为当日收盘后确认；
* 收益一律用**信号日之后**的收盘价计算（forward_return / forward_extreme），
  不含信号当日，因此不存在用当日K线成交的偷跑。

胜率口径
--------
* 看多信号（买点/底背离）：胜率 = 信号后 N 日收益 > 0 的比例；
* 看空信号（卖点/顶背离）：胜率 = 信号后 N 日收益 < 0 的比例（即"跌了才算对"）。

用法：
    python -X utf8 tools/backtest_all_signals.py                # 全部 149 个标的
    python -X utf8 tools/backtest_all_signals.py --groups broad dividend_low_vol
    python -X utf8 tools/backtest_all_signals.py --limit 20
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from etf_tool import backtest as bt
from etf_tool.config import DEFAULT, GROUP_LABELS, UNIVERSE_PATH
from etf_tool.logging_utils import get_logger

logger = get_logger("backtest_all")
HORIZONS = (20, 60)

#: 信号族与中文标签
FAMILY = {
    "good_buy": "奶员外·好的买点",
    "good_buy_a": "奶员外·好的买点(路径A)",
    "good_buy_b": "奶员外·好的买点(路径B)",
    "good_sell": "奶员外·好的卖点",
    "daily_bottom": "MACD·日线底背离",
    "daily_top": "MACD·日线顶背离",
    "weekly_bottom": "MACD·周线底背离",
    "weekly_top": "MACD·周线顶背离",
    "B1": "缠论·第一买点(B1)",
    "B2": "缠论·第二买点(B2)",
    "B3": "缠论·第三买点(B3)",
    "S1": "缠论·第一卖点(S1)",
    "S2": "缠论·第二卖点(S2)",
}
BEARISH = {"good_sell", "daily_top", "weekly_top", "S1", "S2"}
GROUP_ORDER = ("hk", "qdii", "commodity", "dividend_low_vol", "broad")


def _detector(bars, cfg):
    from etf_tool.signals.trend import compute_trend_signals
    return compute_trend_signals(bars, cfg=cfg)


#: 回测只关心可交易的**事件**信号；bull/bear/strong/weak 是持续状态，不是单次交易
EVENT_SIGNALS = ("good_buy", "good_sell")


def _trend_event_days_series(bars):
    """单遍扫描：返回 [(signal_name, index, buy_detail), ...]，含**每一次**触发。"""
    from etf_tool.signals.trend import compute_trend_series
    out = []
    for row in compute_trend_series(bars, DEFAULT.trend):
        sig = row["signals"]
        for name in EVENT_SIGNALS:
            if sig.get(name) is True:
                detail = (row["evidence"].get("buy_detail") or {})
                out.append((name, row["index"], detail))
    return out


def _trend_event_days_walkforward(bars):
    """逐时点重算：第 i 点只喂 bars[:i+1]，记录该点是否触发事件。

    与 _trend_event_days_series 应当完全一致；不一致即说明存在未来函数。
    """
    out = []
    from etf_tool.signals.trend import compute_trend_signals
    for i in range(len(bars)):
        sig = compute_trend_signals(bars[:i + 1], bars[i].at, DEFAULT.trend)
        for name in EVENT_SIGNALS:
            s = sig.get(name)
            if s is not None and s.triggered is True:
                out.append((name, i, (s.evidence or {}).get("buy_detail") or {}))
    return out


def _signal_from_row(name: str, row: dict):
    """把 compute_trend_series 的一行包装成与 compute_trend_signals 相同的结构。"""
    from etf_tool.models import SignalResult, STATUS_OK
    ev = dict(row["evidence"])
    return SignalResult(name=name, level="event", triggered=True,
                        trigger_date=row["date"], evidence=ev, status=STATUS_OK,
                        note="；".join(ev.get("reasons", [])))


def collect_events(bars, inst, walk_forward: bool = False):
    """返回 {signal_name: [event, ...]}，每个 event 带 index/date/side。"""
    out = defaultdict(list)

    # ---- 1) 均线买卖点
    # 重要：好的买点/好的卖点是**反复出现的事件**，必须统计每一次触发。
    # （早期版本用 fired 集合去重，导致每个标的每种信号只记第一次，样本量被严重低估。）
    #
    #   walk_forward=True ：逐时点重算（第 i 点只用前 i+1 根K线），逐个时点记录事件日；
    #   walk_forward=False：一次性 compute_trend_series，取所有 signal=True 的日子。
    # 两者对"事件日集合"的等价性由 tools/verify_backtest_equivalence.py 在真实行情上校验。
    if walk_forward:
        events = _trend_event_days_walkforward(bars)
    else:
        events = _trend_event_days_series(bars)

    for name, idx, detail in events:
        date = bars[idx].date_str
        if name == "good_buy":
            # 买点计一次（good_buy），同时按触发的路径分别再记一次，
            # 便于对比「路径A vs 路径B」的胜率差异。
            out["good_buy"].append({"index": idx, "date": date, "side": "buy"})
            for p in ("A", "B"):
                if detail.get("path_" + p.lower()):
                    out["good_buy_" + p.lower()].append(
                        {"index": idx, "date": date, "side": "buy"})
        elif name == "good_sell":
            out["good_sell"].append({"index": idx, "date": date, "side": "sell"})

    # ---- 2) MACD 背离（日线 + 周线重采样）
    from etf_tool.indicators import resample_weekly
    from etf_tool.signals.macd_divergence import detect_divergence
    for tf, src in (("daily", bars), ("weekly", resample_weekly(bars))):
        if len(src) < DEFAULT.macd.warmup + 2 * DEFAULT.macd.pivot_right + DEFAULT.macd.min_gap:
            continue
        for e in detect_divergence(src, tf, DEFAULT.macd):
            name = "%s_%s" % (tf, e["kind"])
            out[name].append({"index": e["confirm_index"], "date": e["confirm_date"],
                              "side": "bottom" if e["kind"] == "bottom" else "top",
                              "detail": e.get("reason", "")})

    # ---- 3) 缠论买卖点（逐日状态机，事件日 = 确认日）
    from etf_tool.signals.chan import compute_chan_events
    try:
        for e in compute_chan_events(bars, DEFAULT.chan, market_bull=None,
                                     listing_date=inst.get("listing_date")):
            out[e["name"]].append({"index": e["index"], "date": e["date"],
                                   "side": e["side"], "detail": e.get("confidence", "")})
    except Exception as exc:  # noqa: BLE001
        logger.warning("    缠论事件失败 %s: %s", inst.get("code"), str(exc)[:80])
    return out


def _new_baseline():
    return {h: {"n": 0, "up": 0} for h in HORIZONS}


def _add_baseline(acc, bars):
    """把该标的第 300 根起的每个交易日都当作"随机买入点"累计基准。"""
    for i in range(299, len(bars)):
        for h in HORIZONS:
            r = bt.forward_return(bars, i, h)
            if r is None:
                continue
            acc[h]["n"] += 1
            if r > 0:
                acc[h]["up"] += 1


def baseline_stats(acc):
    out = {}
    for h in HORIZONS:
        n, up = acc[h]["n"], acc[h]["up"]
        out["baseline_up_%dd" % h] = (up / n) if n else None
        out["baseline_down_%dd" % h] = ((n - up) / n) if n else None
        out["baseline_n_%dd" % h] = n
    return out


def stats_of(events, bars, side_hint=""):
    """按事件列表统计胜率等。看空信号的胜率 = 下跌占比。"""
    res = {"events": len(events)}
    if not events:
        for h in HORIZONS:
            res.update({"sample_%dd" % h: 0, "avg_return_%dd" % h: None,
                        "win_rate_%dd" % h: None, "median_return_%dd" % h: None,
                        "max_drawdown_%dd" % h: None, "max_gain_%dd" % h: None})
        return res
    side = side_hint or events[0].get("side", "")
    bearish = side in BEARISH or side in ("top", "sell")
    for h in HORIZONS:
        rets, maes, mfes = [], [], []
        for ev in events:
            b = ev.get("bars") or bars
            r = bt.forward_return(b, ev["index"], h)
            if r is not None:
                rets.append(r)
            ext = bt.forward_extreme(b, ev["index"], h)
            if ext is not None:
                maes.append(ext["mae"])
                mfes.append(ext["mfe"])
        n = len(rets)
        res["sample_%dd" % h] = n
        res["avg_return_%dd" % h] = bt._pct(rets)
        res["median_return_%dd" % h] = bt._median(rets)
        wins = sum(1 for r in rets if (r < 0 if bearish else r > 0))
        res["win_rate_%dd" % h] = (wins / n) if n else None
        res["max_drawdown_%dd" % h] = min(maes) if maes else None
        res["max_gain_%dd" % h] = max(mfes) if mfes else None
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description="全信号回测（均线 + MACD + 缠论）")
    ap.add_argument("--groups", nargs="*", default=None,
                    help="默认全部（hk qdii commodity dividend_low_vol broad）")
    ap.add_argument("--codes", nargs="*", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--bars", type=int, default=800)
    ap.add_argument("--walk-forward", action="store_true",
                    help="均线买卖点用逐时点重算（最稳妥，约 13 秒/标的）。"
                         "默认用等价的单遍算法，见 collect_events 注释")
    ap.add_argument("--out", default=str(ROOT / "reports" / "backtest_all_signals.md"))
    args = ap.parse_args(argv)

    from etf_tool.datasource import DataSource
    ds = DataSource(DEFAULT)
    uni = json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))
    insts = uni.get("instruments", [])
    if args.codes:
        want = set(args.codes)
        insts = [i for i in insts if i["code"] in want]
    elif args.groups:
        g = set(args.groups)
        insts = [i for i in insts if i.get("group") in g]
    if args.limit:
        insts = insts[: args.limit]
    logger.info("回测标的：%d 个", len(insts))

    # 汇总容器：overall[name] / by_group[group][name] / by_symbol[code][name]
    overall = defaultdict(list)
    by_group = defaultdict(lambda: defaultdict(list))
    by_symbol = defaultdict(lambda: defaultdict(list))
    symbol_meta, skipped = {}, []
    # 基准：任意一天买入并持有 N 日的涨跌概率（信号胜率必须与之比较才有意义）
    baseline = {"overall": _new_baseline(), "by_group": defaultdict(_new_baseline)}

    for n, inst in enumerate(insts, 1):
        symbol = inst.get("quote_symbol") or (inst.get("market", "").lower() + inst["code"])
        code, group = inst["code"], inst.get("group", "?")
        try:
            bars = ds.get_daily_bars(symbol, bars=args.bars)
        except Exception as exc:
            skipped.append({"code": code, "group": group, "reason": str(exc)[:150]})
            continue
        if len(bars) < 300:
            skipped.append({"code": code, "group": group,
                            "reason": "数据不足：%d 根 < 300" % len(bars)})
            continue
        logger.info("  [%d/%d] %s %s n=%d", n, len(insts), code, inst.get("name", ""), len(bars))
        _add_baseline(baseline["overall"], bars)
        _add_baseline(baseline["by_group"][group], bars)
        ev = collect_events(bars, inst, walk_forward=args.walk_forward)
        symbol_meta[code] = {"name": inst.get("name", ""), "group": group,
                             "bars": len(bars), "first": bars[0].date_str,
                             "last": bars[-1].date_str}
        for name, evs in ev.items():
            for e in evs:
                e["bars"] = bars
            overall[name].extend(evs)
            by_group[group][name].extend(evs)
            by_symbol[code][name].extend(evs)

    # ---- 统计
    overall_stats = {k: stats_of(v, None) for k, v in overall.items()}
    group_stats = {g: {k: stats_of(v, None) for k, v in d.items()}
                   for g, d in by_group.items()}
    symbol_stats = {c: {k: stats_of(v, None) for k, v in d.items()}
                    for c, d in by_symbol.items()}

    result = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "horizons": list(HORIZONS),
        "walk_forward": bool(args.walk_forward),
        "note": ("均线买卖点%s；背离用确认pivot；缠论用逐日状态机。"
                 "收益自信号日之后计算；不含手续费/滑点/停牌/涨跌停。"
                 % ("逐时点重算" if args.walk_forward
                    else "单遍扫描（与逐时点重算等价，见 test_trend.py 前缀一致性用例）")),
        "symbols": len(symbol_meta),
        "symbol_meta": symbol_meta,
        "baseline": {"overall": baseline_stats(baseline["overall"]),
                     "by_group": {g: baseline_stats(v) for g, v in baseline["by_group"].items()}},
        "overall": overall_stats,
        "by_group": group_stats,
        "by_symbol": symbol_stats,
        "skipped": skipped,
    }
    (ROOT / "reports").mkdir(parents=True, exist_ok=True)
    (ROOT / "reports" / "backtest_all_signals.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md = render(result)
    Path(args.out).write_text(md, encoding="utf-8")
    print("已写入 " + args.out)
    print("已写入 " + str(ROOT / "reports" / "backtest_all_signals.json"))
    print("回测标的 %d 个，跳过 %d 个" % (len(symbol_meta), len(skipped)))
    return 0


def _pct(v):
    return "—" if v is None else "%.2f%%" % (v * 100)


def _n(v):
    return "—" if v is None else str(v)


def _row(label, st):
    return ("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
        label, st["events"],
        _n(st.get("sample_20d")), _pct(st.get("avg_return_20d")),
        _pct(st.get("win_rate_20d")), _pct(st.get("median_return_20d")),
        _n(st.get("sample_60d")), _pct(st.get("avg_return_60d")),
        _pct(st.get("win_rate_60d")), _pct(st.get("median_return_60d"))))


HEADER = ("| 信号 | 事件数 | 20日样本 | 20日均收益 | 20日胜率 | 20日中位数 | "
          "60日样本 | 60日均收益 | 60日胜率 | 60日中位数 |")
SEP = "|---|---|---|---|---|---|---|---|---|---|"

#: 带「超出基准」列的版本（胜率必须相对基准看才有意义）
HEADER_E = ("| 信号 | 事件数 | 20日样本 | 20日均收益 | 20日胜率 | 20日超出基准 | 20日中位数 | "
            "60日样本 | 60日均收益 | 60日胜率 | 60日超出基准 | 60日中位数 |")
SEP_E = "|---|---|---|---|---|---|---|---|---|---|---|---|"


def _is_bearish_label(label):
    return ("卖点" in label) or ("顶背离" in label)


def _edge(label, st, base):
    """信号胜率 − 基准同向概率（百分点）。看空信号与基准的下跌概率比较。"""
    if not base:
        return "—", "—"
    out = []
    for h in HORIZONS:
        w = st.get("win_rate_%dd" % h)
        key = "baseline_down_%dd" if _is_bearish_label(label) else "baseline_up_%dd"
        b = base.get(key % h)
        out.append("—" if (w is None or b is None) else "%+.1fpp" % ((w - b) * 100))
    return out[0], out[1]


def _row_with_edge(label, st, base):
    e20, e60 = _edge(label, st, base)
    return ("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
        label, st["events"],
        _n(st.get("sample_20d")), _pct(st.get("avg_return_20d")),
        _pct(st.get("win_rate_20d")), e20, _pct(st.get("median_return_20d")),
        _n(st.get("sample_60d")), _pct(st.get("avg_return_60d")),
        _pct(st.get("win_rate_60d")), e60, _pct(st.get("median_return_60d"))))


def _baseline_section(res, base, title):
    L = [title, "",
         "**没有基准的胜率没有意义**：这批 ETF 在样本区间整体偏涨，",
         "买点胜率天然容易偏高、卖点胜率天然容易偏低。下表为**任意一天**买入的平均表现：", "",
         "| 持有期 | 上涨概率 | 下跌概率 | 样本数 |", "|---|---|---|---|"]
    for h in res["horizons"]:
        L.append("| %d 日 | %s | %s | %s |" % (
            h, _pct(base.get("baseline_up_%dd" % h)),
            _pct(base.get("baseline_down_%dd" % h)), _n(base.get("baseline_n_%dd" % h))))
    return L + [""]


def render(res):
    L = ["# 全信号回测报告（奶员外均线买卖点 + MACD 背离 + 缠论买卖点）", "",
         "> 生成时间：" + res["generated_at"],
         "> 命令：python -X utf8 tools/backtest_all_signals.py",
         "> " + res["note"], "",
         "**重要声明**：本报告只做形态后验统计，**不含**手续费、滑点、停牌、涨跌停与交易制度，",
         "**不构成任何收益承诺**；样本量小的信号不具统计意义（表中已标出样本量）。", "",
         "## 胜率口径", "",
         "* **看多信号**（买点 / 底背离）：胜率 = 信号后 N 个交易日收益 **> 0** 的比例；",
         "* **看空信号**（卖点 / 顶背离）：胜率 = 信号后 N 个交易日收益 **< 0** 的比例（跌了才算对）；",
         "* 收益一律**从信号日之后**的收盘价起算（不含信号当日），已是滞后确认口径。", "",
         ]
    base = (res.get("baseline") or {}).get("overall") or {}
    L += _baseline_section(res, base, "## 1. 基准（随机买入并持有，用于对比）")
    L += ["## 2. 总体（全部标的合并）", "",
          "回测标的：**%d** 个。`超出基准` = 信号胜率 − 基准同向概率；接近 0 表示该信号没有额外信息量。" % res["symbols"], "",
          HEADER_E, SEP_E]

    order = [k for k in FAMILY if k in res["overall"]]
    order += [k for k in sorted(res["overall"]) if k not in order]
    for k in order:
        L.append(_row_with_edge(FAMILY.get(k, k), res["overall"][k], base))

    L += ["", "## 3. 按标签（分组）统计", ""]
    group_base = (res.get("baseline") or {}).get("by_group") or {}
    for group in GROUP_ORDER:
        gs = res["by_group"].get(group)
        if not gs:
            continue
        gb = group_base.get(group) or {}
        L += ["### %s" % GROUP_LABELS.get(group, group), "",
              "该组基准：20日上涨 %s ｜ 60日上涨 %s（下跌概率为其补数）" % (
                  _pct(gb.get("baseline_up_20d")), _pct(gb.get("baseline_up_60d"))), "",
              HEADER_E, SEP_E]
        ks = [k for k in FAMILY if k in gs] + [k for k in sorted(gs) if k not in FAMILY]
        for k in ks:
            L.append(_row_with_edge(FAMILY.get(k, k), gs[k], gb))
        L.append("")

    L += ["## 4. 逐标的明细", ""]
    for group in GROUP_ORDER:
        codes = [c for c, m in res["symbol_meta"].items() if m["group"] == group]
        if not codes:
            continue
        L += ["### %s" % GROUP_LABELS.get(group, group), "",
              "| 代码 | 名称 | K线 | 区间 | 信号 | 事件数 | 20日样本 | 20日胜率 | 60日样本 | 60日胜率 |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for c in sorted(codes):
            m = res["symbol_meta"][c]
            ss = res["by_symbol"].get(c) or {}
            if not ss:
                L.append("| %s | %s | %s | %s ~ %s | — | 0 | — | — | — | — |" % (
                    c, m["name"], m["bars"], m["first"], m["last"]))
                continue
            ks = [k for k in FAMILY if k in ss] + [k for k in sorted(ss) if k not in FAMILY]
            for i, k in enumerate(ks):
                st = ss[k]
                L.append("| %s | %s | %s | %s ~ %s | %s | %d | %s | %s | %s | %s |" % (
                    c if i == 0 else "", m["name"] if i == 0 else "",
                    str(m["bars"]) if i == 0 else "",
                    m["first"] if i == 0 else "", m["last"] if i == 0 else "",
                    FAMILY.get(k, k), st["events"], _n(st.get("sample_20d")),
                    _pct(st.get("win_rate_20d")), _n(st.get("sample_60d")),
                    _pct(st.get("win_rate_60d"))))
        L.append("")

    if res["skipped"]:
        L += ["## 5. 跳过（数据不足或取数失败，未编造数字）", "",
              "| 代码 | 分组 | 原因 |", "|---|---|---|"]
        for s in res["skipped"]:
            L.append("| %s | %s | %s |" % (s["code"], s.get("group", ""), s["reason"]))
        L.append("")

    L += ["## 6. 已知限制", "",
          "0. **胜率必须相对基准看**：区间整体上涨时买点胜率天然偏高、卖点天然偏低；",
          "   「超出基准」列已扣除该偏差，接近 0 表示该信号没有额外信息量。",
          "1. 均线买卖点用单遍扫描（与逐时点重算等价，见 tools/verify_backtest_equivalence.py）。",
          "2. 统计使用前复权价；历史复权口径会被后续数据重写。",
          "3. 未建模 T+1、涨跌停、停牌、最小交易单位与冲击成本。",
          "4. 样本量 0 的字段显示为 —（不是 0）。",
          "5. 缠论为**规则近似**（见 docs/chan-spec.md），不是缠师原典的完整复原。",
          "6. 信号是滞后确认，天然错过最低/最高点；胜率不代表可实现收益。", ""]
    return "\n".join(L)


if __name__ == "__main__":
    raise SystemExit(main())
