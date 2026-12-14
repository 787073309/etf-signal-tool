#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验：回测用的「单遍扫描」与「逐时点重算」得到的**事件日集合**完全一致。

若不一致，说明单遍扫描存在未来函数，回测结果不可信（脚本以退出码 1 失败）。
用法：python -X utf8 tools/verify_backtest_equivalence.py [--codes 510500 ...]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from etf_tool.config import DEFAULT, UNIVERSE_PATH
sys.path.insert(0, str(ROOT / "tools"))
from backtest_all_signals import _trend_event_days_series, _trend_event_days_walkforward  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="校验回测口径等价性（防未来函数）")
    ap.add_argument("--codes", nargs="*", default=None)
    ap.add_argument("--limit", type=int, default=6)
    ap.add_argument("--bars", type=int, default=600)
    args = ap.parse_args(argv)

    from etf_tool.datasource import DataSource
    ds = DataSource(DEFAULT)
    uni = json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))
    insts = uni.get("instruments", [])
    if args.codes:
        want = set(args.codes)
        insts = [i for i in insts if i["code"] in want]
    else:
        insts = [i for i in insts if i.get("group") in ("broad", "dividend_low_vol")][: args.limit]

    bad = 0
    for inst in insts:
        sym = inst.get("quote_symbol") or (inst.get("market", "").lower() + inst["code"])
        try:
            bars = ds.get_daily_bars(sym, bars=args.bars)
        except Exception as exc:
            print("SKIP %s 取数失败 %s" % (inst["code"], str(exc)[:60]))
            continue
        if len(bars) < 320:
            print("SKIP %s 数据不足 %d" % (inst["code"], len(bars)))
            continue
        a = sorted((n, i) for n, i, _ in _trend_event_days_series(bars))
        b = sorted((n, i) for n, i, _ in _trend_event_days_walkforward(bars))
        same = a == b
        print("%-8s %-20s 单遍=%-4d 逐时点=%-4d %s" % (
            inst["code"], inst.get("name", "")[:20], len(a), len(b),
            "一致" if same else "**不一致**"))
        if not same:
            bad += 1
            only_a = [x for x in a if x not in b][:5]
            only_b = [x for x in b if x not in a][:5]
            print("    仅单遍有:", only_a)
            print("    仅逐时点有:", only_b)
    print()
    if bad:
        print("结论：FAIL —— %d 个标的不一致，回测口径不可信" % bad)
        return 1
    print("结论：OK —— 全部标的的事件日集合完全一致（单遍扫描无未来函数）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
