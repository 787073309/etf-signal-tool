#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成回测报告：对真实行情做**逐时点防未来函数**的信号后验统计。

用法：
    python -X utf8 tools/run_backtest.py                 # 默认 10 个宽基 + 8 只红利低波
    python -X utf8 tools/run_backtest.py --codes 513030 512890
    python -X utf8 tools/run_backtest.py --limit 5

输出：reports/backtest_report.md 与 reports/backtest_report.json

声明：回测**不含手续费/滑点/停牌/涨跌停/交易制度**，仅是形态后验，不构成收益承诺。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from etf_tool import backtest as bt
from etf_tool.config import DEFAULT, UNIVERSE_PATH
from etf_tool.logging_utils import get_logger

logger = get_logger("run_backtest")


def detector(bars, cfg):
    """逐时点 detector：只吃前缀K线（backtest.walk_forward 保证不越界）。"""
    from etf_tool.signals.trend import compute_trend_signals
    return compute_trend_signals(bars, cfg=cfg)


def _stats_of(name, evs):
    horizons = list(bt.DEFAULT_HORIZONS)
    side = evs[0].get("side", "") if evs else ""
    bearish = bt._is_bearish(side)
    res = {"name": name, "side": side, "events": len(evs)}
    for h in horizons:
        rets, maes = [], []
        for ev in evs:
            r = bt.forward_return(ev["bars"], ev["index"], h)
            if r is not None:
                rets.append(r)
            ext = bt.forward_extreme(ev["bars"], ev["index"], h)
            if ext is not None:
                maes.append(ext["mae"])
        res["sample_%dd" % h] = len(rets)
        res["avg_return_%dd" % h] = bt._pct(rets)
        res["median_return_%dd" % h] = bt._median(rets)
        res["win_rate_%dd" % h] = bt._win_rate(rets, bearish=bearish)
        # 最大回撤（信号后区间内最深的不利偏移，已含 TASK 验收要求的“最大回撤”）
        res["max_drawdown_%dd" % h] = min(maes) if maes else None
    return res


def _aggregate(events):
    buckets = {}
    for ev in events:
        buckets.setdefault(ev["name"], []).append(ev)
    return {name: _stats_of(name, evs) for name, evs in buckets.items()}


def _fmt(v):
    if v is None:
        return "—"
    if isinstance(v, float):
        return "%.2f%%" % (v * 100)
    return str(v)


def _render(out):
    L = ["# 回测报告（逐时点、防未来函数）", "",
         "> 生成时间：" + out["generated_at"],
         "> 命令：python -X utf8 tools/run_backtest.py",
         "> " + out["note"], "",
         "**重要声明**：本报告只做形态后验统计，**不含**手续费、滑点、停牌、涨跌停与交易制度，",
         "**不构成任何收益承诺**；样本量小的信号不具统计意义。", ""]
    L += ["## 1. 覆盖标的", "",
          "| 代码 | 名称 | 分组 | K线数 | 区间 | 逐时点触发点数 |",
          "|---|---|---|---|---|---|"]
    for s in out["symbols"]:
        L.append("| %s | %s | %s | %d | %s ~ %s | %d |" % (
            s["code"], s["name"], s["group"], s["bars"], s["first"], s["last"],
            s["walk_forward_points"]))
    if out["skipped"]:
        L += ["", "### 跳过（数据不足或取数失败，未编造数字）", "",
              "| 代码 | 原因 |", "|---|---|"]
        for s in out["skipped"]:
            L.append("| %s | %s |" % (s["code"], s["reason"]))
    L += ["", "## 2. 趋势信号汇总（跨标的合并）", "",
          "样本量 = 该信号在全部标的上的历史触发次数；胜率对买点=正收益占比、对卖点=负收益占比；",
          "最大回撤 = 各次信号后区间内最深的不利偏移（20/60 日窗口）。", "",
          "| 信号 | 事件数 | 20日样本 | 20日均收益 | 20日胜率 | 20日中位数 | 20日最大回撤 | 60日样本 | 60日均收益 | 60日胜率 | 60日中位数 | 60日最大回撤 |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, st in sorted(out["trend_aggregate"].items()):
        L.append("| %s | %d | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            name, st["events"], st.get("sample_20d"), _fmt(st.get("avg_return_20d")),
            _fmt(st.get("win_rate_20d")), _fmt(st.get("median_return_20d")),
            _fmt(st.get("max_drawdown_20d")),
            st.get("sample_60d"), _fmt(st.get("avg_return_60d")),
            _fmt(st.get("win_rate_60d")), _fmt(st.get("median_return_60d")),
            _fmt(st.get("max_drawdown_60d"))))
    L += ["", "## 3. 背离信号汇总", "",
          "| 信号 | 事件数 | 20日样本 | 20日均收益 | 20日胜率 | 20日最大回撤 | 60日样本 | 60日均收益 | 60日胜率 | 60日最大回撤 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for name, st in sorted(out["divergence_aggregate"].items()):
        L.append("| %s | %d | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            name, st["events"], st.get("sample_20d"), _fmt(st.get("avg_return_20d")),
            _fmt(st.get("win_rate_20d")), _fmt(st.get("max_drawdown_20d")),
            st.get("sample_60d"), _fmt(st.get("avg_return_60d")),
            _fmt(st.get("win_rate_60d")), _fmt(st.get("max_drawdown_60d"))))
    L += ["", "## 4. 背离后表现（逐标的）", "",
          "| 代码 | 底背离样本 | 底背离后20日最大涨幅 | 底背离后20日最大续跌 | 顶背离样本 | 顶背离后20日跌幅 |",
          "|---|---|---|---|---|---|"]
    for s in out["symbols"]:
        f = s.get("divergence_followthrough") or {}
        b = f.get("bottom") or {}
        t = f.get("top") or {}
        L.append("| %s | %s | %s | %s | %s | %s |" % (
            s["code"], b.get("sample_20d", "—"), _fmt(b.get("max_gain_20d")),
            _fmt(b.get("max_further_drawdown_20d")), t.get("sample_20d", "—"),
            _fmt(t.get("decline_20d"))))
    L += ["", "## 5. 已知限制", "",
          "1. 逐时点重算成本高（每新增一根K线重算一次），800 根日K 约 0.4 秒/标的。",
          "2. 统计使用前复权价；历史复权口径会被后续数据重写。",
          "3. 未做交易制度建模（T+1、涨跌停、停牌、最小交易单位）。",
          "4. 样本量 0 的字段返回 None（不是 0），表格显示为 —。",
          "5. 信号是滞后确认，天然错过最低/最高点；胜率不代表可实现收益。", ""]
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="逐时点回测（防未来函数）")
    ap.add_argument("--groups", nargs="*", default=["broad", "dividend_low_vol"])
    ap.add_argument("--codes", nargs="*", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--bars", type=int, default=800)
    ap.add_argument("--out", default=str(ROOT / "reports" / "backtest_report.md"))
    args = ap.parse_args(argv)

    from etf_tool.datasource import DataSource
    ds = DataSource(DEFAULT)
    uni = json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))
    insts = uni.get("instruments", [])
    if args.codes:
        want = set(args.codes)
        insts = [i for i in insts if i["code"] in want]
    else:
        groups = set(args.groups)
        insts = [i for i in insts if i.get("group") in groups]
    if args.limit:
        insts = insts[: args.limit]
    logger.info("回测标的：%d 个", len(insts))

    per_symbol, all_trend, all_div, skipped = [], [], [], []
    for n, inst in enumerate(insts, 1):
        symbol = inst.get("quote_symbol") or (inst.get("market", "").lower() + inst["code"])
        try:
            bars = ds.get_daily_bars(symbol, bars=args.bars)
        except Exception as exc:
            skipped.append({"code": inst["code"], "reason": str(exc)[:160]})
            continue
        if len(bars) < DEFAULT.trend.min_bars:
            skipped.append({"code": inst["code"],
                            "reason": "数据不足：%d 根 < %d" % (len(bars), DEFAULT.trend.min_bars)})
            continue
        logger.info("  [%d/%d] %s %s n=%d", n, len(insts), inst["code"], inst.get("name", ""), len(bars))
        timeline = bt.walk_forward(bars, detector, cfg=DEFAULT.trend)
        events = bt.extract_trend_events(timeline)
        stats = bt.evaluate_events(bars, events)

        from etf_tool.signals.macd_divergence import detect_divergence
        div = detect_divergence(bars, "daily", DEFAULT.macd)
        div_events = [{"index": e["confirm_index"], "date": e["confirm_date"], "name": e["signal"],
                       "side": "divergence_bottom" if e["kind"] == "bottom" else "divergence_top",
                       "detail": e.get("reason", "")} for e in div]
        div_stats = bt.evaluate_events(bars, div_events)
        div_follow = bt.divergence_followthrough(bars, div_events)

        per_symbol.append({"code": inst["code"], "name": inst.get("name", ""),
                           "group": inst.get("group", ""), "bars": len(bars),
                           "first": bars[0].date_str, "last": bars[-1].date_str,
                           "walk_forward_points": len(timeline),
                           "trend_stats": stats, "divergence_stats": div_stats,
                           "divergence_followthrough": div_follow})
        for e in events:
            all_trend.append({"index": e["index"], "date": e["date"], "name": e["name"],
                              "side": e.get("side", "buy"), "bars": bars})
        for e in div_events:
            all_div.append({"index": e["index"], "date": e["date"], "name": e["name"],
                            "side": e["side"], "bars": bars})

    out = {"generated_at": datetime.now().astimezone().isoformat(),
           "horizons": list(bt.DEFAULT_HORIZONS), "walk_forward": True,
           "note": "逐时点重算：第 i 时点只使用前 i+1 根K线；不含手续费/滑点/停牌/涨跌停。",
           "symbols": per_symbol,
           "trend_aggregate": _aggregate(all_trend),
           "divergence_aggregate": _aggregate(all_div),
           "skipped": skipped}
    (ROOT / "reports").mkdir(parents=True, exist_ok=True)
    (ROOT / "reports" / "backtest_report.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    Path(args.out).write_text(_render(out), encoding="utf-8")
    print("已写入 " + args.out)
    print("已写入 " + str(ROOT / "reports" / "backtest_report.json"))
    print("回测标的 %d 个，跳过 %d 个" % (len(per_symbol), len(skipped)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
