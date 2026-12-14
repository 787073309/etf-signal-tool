# -*- coding: utf-8 -*-
"""各分组 ETF 的年度/季度收益率统计（用本地缓存K线，离线、可复现）。"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

GROUP_LABELS = {
    "hk": "港股恒生 ETF",
    "qdii": "跨境 QDII ETF",
    "commodity": "商品 ETF",
    "dividend_low_vol": "红利低波 ETF",
    "broad": "宽基指数 ETF",
}
ORDER = ("qdii", "commodity", "dividend_low_vol", "broad")


def load_cache():
    best = {}
    for f in (ROOT / "data" / "cache" / "kline_daily").glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        key = d.get("key") or {}
        sym = key.get("symbol")
        p = d.get("payload")
        if not sym or not isinstance(p, list) or not p:
            continue
        rows = []
        for r in p:
            if not isinstance(r, dict):
                continue
            at, close = r.get("at"), r.get("close")
            if not at or close is None:
                continue
            try:
                rows.append((date.fromisoformat(str(at)[:10]), float(close)))
            except Exception:
                continue
        if len(rows) < 30:
            continue
        rows.sort()
        if sym not in best or len(rows) > len(best[sym]):
            best[sym] = rows
    return best


def year_returns(rows):
    by_year = defaultdict(list)
    for d, c in rows:
        by_year[d.year].append((d, c))
    out = []
    years = sorted(by_year)
    for i, y in enumerate(years):
        pts = sorted(by_year[y])
        first_c, last_c = pts[0][1], pts[-1][1]
        if first_c <= 0:
            continue
        partial = (i == 0 or i == len(years) - 1)
        out.append((y, last_c / first_c - 1.0, partial))
    return out


def quarter_returns(rows):
    by_q = defaultdict(list)
    for d, c in rows:
        by_q[(d.year, (d.month - 1) // 3 + 1)].append((d, c))
    out = []
    keys = sorted(by_q)
    for i, k in enumerate(keys):
        pts = sorted(by_q[k])
        if pts[0][1] <= 0:
            continue
        partial = (i == 0 or i == len(keys) - 1)
        out.append((k[0], k[1], pts[-1][1] / pts[0][1] - 1.0, partial))
    return out


def describe(vals):
    if not vals:
        return {"n": 0}
    n = len(vals)
    mean = sum(vals) / n
    s = sorted(vals)
    med = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
    var = sum((v - mean) ** 2 for v in vals) / n if n > 1 else 0.0
    return {"n": n, "mean": mean, "median": med, "std": math.sqrt(var),
            "min": min(vals), "max": max(vals),
            "win": sum(1 for v in vals if v > 0) / n}


def cagr(rows):
    if len(rows) < 2:
        return None
    d0, c0 = rows[0]
    d1, c1 = rows[-1]
    days = (d1 - d0).days
    if c0 <= 0 or days <= 0:
        return None
    return (c1 / c0) ** (365.25 / days) - 1.0


def pct(v, nd=2):
    return "-" if v is None else ("%+." + str(nd) + "f%%") % (v * 100)

def main():
    cache = load_cache()
    uni = json.loads((ROOT / "universe.json").read_text(encoding="utf-8"))
    insts = uni["instruments"]
    by_sym = {}
    for i in insts:
        sym = i.get("quote_symbol") or (i.get("market", "").lower() + i["code"])
        by_sym[sym] = i

    group_symbols = defaultdict(list)
    for sym, inst in by_sym.items():
        if sym in cache and inst.get("group") in ORDER:
            group_symbols[inst["group"]].append(sym)

    report = {"generated_at": __import__("datetime").datetime.now().astimezone().isoformat(),
              "data_source": "local cache data/cache/kline_daily (qfq daily)",
              "groups": {}}

    print("# 各分组 ETF 年度/季度收益率统计")
    print()
    print("> 数据：本地缓存前复权日线；当前网络受限，缓存区间约 2023-06 ~ 最新。")
    print("> **「上市以来」无法完整覆盖**（缺上市首日至 2023-06 的数据），按可得区间统计并标注。")
    print()

    for g in ORDER:
        syms = sorted(group_symbols.get(g, []))
        print("=" * 100)
        print("## %s（缓存内可用 %d 只）" % (GROUP_LABELS[g], len(syms)))
        print()
        yr_all, q_all, cagrs, per = [], [], [], []
        for sym in syms:
            rows = cache[sym]
            inst = by_sym[sym]
            yrs = year_returns(rows)
            qs = quarter_returns(rows)
            yr_all.extend([r for _, r, partial in yrs if not partial])
            q_all.extend([r for _, _, r, partial in qs if not partial])
            c = cagr(rows)
            if c is not None:
                cagrs.append(c)
            per.append({"symbol": sym, "code": inst["code"], "name": inst.get("name", ""),
                        "bars": len(rows), "first": rows[0][0].isoformat(),
                        "last": rows[-1][0].isoformat(),
                        "year_returns": [{"year": y, "ret": r, "partial": p} for y, r, p in yrs],
                        "cagr": c})
        ystat, qstat, cstat = describe(yr_all), describe(q_all), describe(cagrs)
        print("### 分组汇总（仅完整年度/季度，剔除首尾不完整区间）")
        print()
        print("| 指标 | 年度 | 季度 |")
        print("|---|---|---|")
        print("| 样本数 | %s | %s |" % (ystat.get("n", 0), qstat.get("n", 0)))
        print("| 平均收益 | %s | %s |" % (pct(ystat.get("mean")), pct(qstat.get("mean"))))
        print("| 中位数 | %s | %s |" % (pct(ystat.get("median")), pct(qstat.get("median"))))
        print("| 标准差 | %s | %s |" % (pct(ystat.get("std")), pct(qstat.get("std"))))
        print("| 最好 | %s | %s |" % (pct(ystat.get("max")), pct(qstat.get("max"))))
        print("| 最差 | %s | %s |" % (pct(ystat.get("min")), pct(qstat.get("min"))))
        print("| 正收益占比 | %s | %s |" % (pct(ystat.get("win")), pct(qstat.get("win"))))
        print()
        print("### 预期收益率（三种历史口径，非预测）")
        print()
        print("| 口径 | 数值 | 含义 |")
        print("|---|---|---|")
        print("| A 年度平均（算术） | %s | 各完整年度收益的简单平均 |" % pct(ystat.get("mean")))
        print("| B 年度中位数 | %s | 抗极端值 |" % pct(ystat.get("median")))
        print("| C 逐标的 CAGR 均值 | %s | 各 ETF 自身复合年化的平均 |" % pct(cstat.get("mean")))
        print()
        print("### 逐标的年度收益率")
        print()
        years = sorted({y for p in per for y in [x["year"] for x in p["year_returns"]]})
        print("| 代码 | 名称 | " + " | ".join(str(y) for y in years) + " | CAGR |")
        print("|" + "---|" * (len(years) + 3))
        for p in per:
            m = {x["year"]: x for x in p["year_returns"]}
            cells = []
            for y in years:
                x = m.get(y)
                cells.append("-" if not x else (pct(x["ret"]) + ("*" if x["partial"] else "")))
            print("| %s | %s | %s | %s |" % (p["code"], p["name"][:18], " | ".join(cells), pct(p["cagr"])))
        print()
        print("`*` = 不完整年度（首年或末年），未计入分组汇总。")
        print()
        report["groups"][g] = {"label": GROUP_LABELS[g], "symbols": len(syms),
                               "year_stat": ystat, "quarter_stat": qstat,
                               "cagr_stat": cstat, "per_symbol": per}

    out = ROOT / "reports" / "returns_by_group.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("已写入 " + str(out))


if __name__ == "__main__":
    main()
