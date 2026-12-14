# -*- coding: utf-8 -*-
"""现货黄金（XAU）20 年完整回撤分析，用于推断黄金 ETF 的长周期风险。

数据源：新浪 GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=XAU
        2006-10-23 起，5186 根日线（覆盖 2008 金融危机、2011-2015 大熊市）
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

for _k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
    os.environ.pop(_k, None)

import requests

UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/126 Safari/537.36")}
P = {"http": None, "https": None}


def fetch_xau():
    r = requests.get(
        "https://stock.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/GlobalFuturesService.getGlobalFuturesDailyKLine",
        params={"symbol": "XAU"},
        headers={**UA, "Referer": "https://finance.sina.com.cn"},
        timeout=30, proxies=P)
    m = re.search(r"var t=\((\[.*\])\)", r.text, re.S)
    if not m:
        raise RuntimeError("解析失败")
    rows = json.loads(m.group(1))
    out = []
    for x in rows:
        try:
            out.append((x["date"], float(x["close"])))
        except Exception:
            continue
    return out


def drawdowns(rows):
    out = []
    if not rows:
        return out
    peak_i, peak = 0, rows[0][1]
    in_dd, trough_i, trough = False, 0, peak
    for i in range(1, len(rows)):
        d, c = rows[i]
        if c >= peak:
            if in_dd:
                out.append({"peak_date": rows[peak_i][0], "peak": peak,
                            "trough_date": rows[trough_i][0], "trough": trough,
                            "dd": trough / peak - 1.0,
                            "recover_date": d,
                            "total_days": _days(rows[peak_i][0], d)})
                in_dd = False
            peak, peak_i = c, i
        else:
            if not in_dd:
                in_dd, trough_i, trough = True, i, c
            elif c < trough:
                trough, trough_i = c, i
    if in_dd:
        out.append({"peak_date": rows[peak_i][0], "peak": peak,
                    "trough_date": rows[trough_i][0], "trough": trough,
                    "dd": trough / peak - 1.0, "recover_date": None,
                    "total_days": _days(rows[peak_i][0], rows[-1][0])})
    return out


def _days(a, b):
    from datetime import date
    try:
        return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days
    except Exception:
        return None


def stats(v):
    if not v:
        return None
    s = sorted(v)
    n = len(s)
    return {"n": n, "mean": sum(s) / n,
            "median": s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2,
            "min": s[0], "max": s[-1]}


def pct(v, nd=1):
    return "-" if v is None else ("%+." + str(nd) + "f%%") % (v * 100)


def main():
    rows = fetch_xau()
    cur = rows[-1][1]
    hi = max(c for _, c in rows)
    print("# 现货黄金（XAU）20 年完整回撤分析")
    print()
    print("> 数据源：新浪外盘期货日线（XAU 现货黄金）")
    print("> 区间：%s ~ %s（%d 个交易日，约 %.1f 年）"
          % (rows[0][0], rows[-1][0], len(rows), len(rows) / 244))
    print("> 用途：黄金 ETF（518880，2014 上市）只有 12 年数据，用现货黄金更长历史推断长周期风险")
    print()
    print("| 项目 | 数值 |")
    print("|---|---|")
    print("| 最新价 | %.2f 美元/盎司 |" % cur)
    print("| 历史最高 | %.2f 美元/盎司 |" % hi)
    print("| **当前回撤** | **%s** |" % pct(cur / hi - 1))
    print()

    dd = drawdowns(rows)
    # 分档统计
    for thresh, label in ((0.20, "≥20%（熊市）"), (0.15, "≥15%（大调整）"), (0.10, "≥10%（普通调整）")):
        big = [x for x in dd if x["dd"] <= -thresh]
        if not big:
            continue
        print("## %s 回撤：共 %d 次" % (label, len(big)))
        print()
        print("| 高点 | 低点 | 回撤 | 收复日期 | 总历时 |")
        print("|---|---|---|---|---|")
        for x in sorted(big, key=lambda z: z["dd"])[:10]:
            td = x["total_days"]
            print("| %s | %s | **%s** | %s | %s |" % (
                x["peak_date"], x["trough_date"], pct(x["dd"]),
                x["recover_date"] or "**未收复**",
                ("%d 天（%.1f 年）" % (td, td / 365)) if td else "-"))
        print()
        dds = [x["dd"] for x in big]
        recs = [x["total_days"] for x in big if x["recover_date"] and x["total_days"]]
        st = stats(dds)
        print("| 统计 | 数值 |")
        print("|---|---|")
        print("| 次数 | %d |" % len(big))
        print("| 平均回撤 | %s |" % pct(st["mean"]))
        print("| 中位回撤 | %s |" % pct(st["median"]))
        print("| **最深回撤** | **%s** |" % pct(st["min"]))
        if recs:
            rs = stats(recs)
            print("| 平均收复 | %.0f 天（%.1f 个月） |" % (rs["mean"], rs["mean"] / 30.4))
            print("| 中位收复 | %.0f 天（%.1f 个月） |" % (rs["median"], rs["median"] / 30.4))
            print("| **最长收复** | **%.0f 天（%.1f 年）** |" % (rs["max"], rs["max"] / 365))
        pending = [x for x in big if not x["recover_date"]]
        if pending:
            print("| 尚未收复 | %d 次 |" % len(pending))
        print()

    # 关键历史事件
    print("## 关键历史事件")
    print()
    for lo_y, hi_y, label in ((2008, 2009, "2008 金融危机"),
                              (2011, 2015, "2011-2015 黄金大熊市"),
                              (2020, 2020, "2020 疫情"),
                              (2022, 2022, "2022 加息")):
        seg = [(d, c) for d, c in rows if lo_y <= int(d[:4]) <= hi_y]
        if not seg:
            continue
        # 找区间内最大回撤
        sub_dd = [x for x in dd if lo_y <= int(x["peak_date"][:4]) <= hi_y]
        if sub_dd:
            x = min(sub_dd, key=lambda z: z["dd"])
            print("- **%s**：%s 高点 %.2f -> %s 低点 %.2f，跌幅 **%s**，%s"
                  % (label, x["peak_date"], x["peak"], x["trough_date"], x["trough"],
                     pct(x["dd"]),
                     ("到 %s 收复（%d 天 ≈ %.1f 年）" % (x["recover_date"], x["total_days"],
                                                      x["total_days"] / 365))
                     if x["recover_date"] else "**至今未收复**"))
    print()

    out = ROOT / "reports" / "xau_drawdown.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"range": [rows[0][0], rows[-1][0]],
                               "bars": len(rows),
                               "current_dd": cur / hi - 1,
                               "drawdowns": dd},
                              ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("已写入 " + str(out))


if __name__ == "__main__":
    main()
