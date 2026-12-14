# -*- coding: utf-8 -*-
"""红利指数长历史回撤分析（推断红利低波 ETF 的长周期风险）。

数据源：新浪 CN_MarketData.getKLineData
  * 上证红利 sh000015：2005-01 ~ 2026-10（完整 21 年，覆盖 2008/2015）
  * 中证红利 sh000922：2005-01 ~ 2019-01（**数据源截断，仅用于交叉验证早期**）

为什么要做这个：
  红利低波 ETF（512890）2019-01 才上市，只有 7 年数据，**无法覆盖 2008/2015**。
  用上证红利指数 21 年历史推断：红利类资产在系统性危机中能跌多深、多久恢复。
"""
from __future__ import annotations

import json
import os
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


def fetch(sym, datalen=6000):
    r = requests.get(
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
        params={"symbol": sym, "scale": "240", "ma": "no", "datalen": str(datalen)},
        headers={**UA, "Referer": "https://finance.sina.com.cn"},
        timeout=30, proxies=P)
    rows = json.loads(r.text)
    return [(x["day"], float(x["close"])) for x in rows]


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
                            "dd": trough / peak - 1.0, "recover_date": d,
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


def report_one(title, rows, note="", thresh=0.15):
    print("=" * 90)
    print("## %s" % title)
    print()
    if note:
        print("> %s" % note)
        print()
    if not rows:
        print("无数据")
        return None
    cur = rows[-1][1]
    hi = max(c for _, c in rows)
    print("| 项目 | 数值 |")
    print("|---|---|")
    print("| 数据区间 | %s ~ %s（%d 个交易日，约 %.1f 年） |"
          % (rows[0][0], rows[-1][0], len(rows), len(rows) / 244))
    print("| 最新点位 | %.2f |" % cur)
    print("| 历史最高 | %.2f |" % hi)
    print("| **当前回撤** | **%s** |" % pct(cur / hi - 1))
    print()

    dd = drawdowns(rows)
    big = [x for x in dd if x["dd"] <= -thresh]
    print("### 回撤 ≥%.0f%%，共 %d 次" % (thresh * 100, len(big)))
    print()
    if big:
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
    else:
        print("（无 ≥%.0f%% 回撤）" % (thresh * 100))
        print()
    return {"title": title, "range": [rows[0][0], rows[-1][0]], "bars": len(rows),
            "current_dd": cur / hi - 1, "drawdowns": big}


def main():
    print("# 红利指数长历史回撤（推断红利低波 ETF 的长周期风险）")
    print()
    print("> **为什么需要这份报告**：红利低波 ETF（512890）2019-01 才上市，只有 7 年数据，")
    print("> 无法回答「2008 年那种危机中红利低波会跌多少」。用红利指数 21 年历史推断。")
    print()

    out = {}
    # 上证红利：完整 21 年
    rows15 = fetch("sh000015", 6000)
    out["上证红利"] = report_one(
        "上证红利指数（sh000015）", rows15,
        "完整 21 年数据，覆盖 2008 金融危机、2015 股灾、2018 熊市")

    # 中证红利：仅到 2019（数据源截断）
    rows22 = fetch("sh000922", 6000)
    out["中证红利"] = report_one(
        "中证红利指数（sh000922）", rows22,
        "⚠ 数据源只到 2019-01（新浪该代码已停更），仅用于 2005-2019 早期交叉验证")

    # 关键事件
    print("=" * 90)
    print("## 关键历史事件（上证红利）")
    print()
    dd = drawdowns(rows15)
    for lo_y, hi_y, label in ((2008, 2009, "2008 金融危机"),
                              (2015, 2016, "2015 股灾"),
                              (2018, 2018, "2018 熊市"),
                              (2020, 2020, "2020 疫情"),
                              (2022, 2022, "2022 调整")):
        sub = [x for x in dd if lo_y <= int(x["peak_date"][:4]) <= hi_y]
        if not sub:
            continue
        x = min(sub, key=lambda z: z["dd"])
        print("- **%s**：%s 高点 %.2f -> %s 低点 %.2f，跌幅 **%s**，%s"
              % (label, x["peak_date"], x["peak"], x["trough_date"], x["trough"],
                 pct(x["dd"]),
                 ("到 %s 收复（%d 天 ≈ %.1f 年）"
                  % (x["recover_date"], x["total_days"], x["total_days"] / 365))
                 if x["recover_date"] else "**至今未收复**"))
    print()

    p = ROOT / "reports" / "dividend_index_drawdown.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("已写入 " + str(p))


if __name__ == "__main__":
    main()
