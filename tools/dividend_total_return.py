# -*- coding: utf-8 -*-
"""红利资产长周期风险推断（关键：区分价格指数与全收益）。

核心结论：
  上证红利是**价格指数**（不含分红再投资），2007 年高点 5211 至今未回本。
  但红利类资产年化分红约 4.9%，把分红加回去后真实回报完全不同。
  本脚本用「价格指数 + 分红率」重构全收益序列，再算真实回撤与恢复时间。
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

#: 实测：红利低波ETF(含分红) 相对 上证红利价格指数 的超额年化 ≈ 4.9%
#: 计算方式：2023-07~2026-10 同期，ETF 年化 8.34% vs 指数 3.43%
DIVIDEND_YIELD_ANNUAL = 0.049


def fetch_index(sym="sh000015", datalen=6000):
    r = requests.get(
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
        params={"symbol": sym, "scale": "240", "ma": "no", "datalen": str(datalen)},
        headers={**UA, "Referer": "https://finance.sina.com.cn"},
        timeout=30, proxies=P)
    rows = json.loads(r.text)
    return [(x["day"], float(x["close"])) for x in rows]


def to_total_return(rows, annual_yield=DIVIDEND_YIELD_ANNUAL):
    """把价格指数近似重构为全收益指数（按日复利加回分红）。"""
    from datetime import date
    out = []
    base = rows[0][1]
    d0 = date.fromisoformat(rows[0][0][:10])
    for d, c in rows:
        days = (date.fromisoformat(d[:10]) - d0).days
        factor = (1 + annual_yield) ** (days / 365.25)
        out.append((d, c * factor))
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


def pct(v, nd=1):
    return "-" if v is None else ("%+." + str(nd) + "f%%") % (v * 100)


def stats(v):
    if not v:
        return None
    s = sorted(v)
    n = len(s)
    return {"n": n, "mean": sum(s) / n,
            "median": s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2,
            "min": s[0], "max": s[-1]}


def show(title, rows, thresh=0.15, note=""):
    print("=" * 90)
    print("## %s" % title)
    print()
    if note:
        print("> %s" % note)
        print()
    cur = rows[-1][1]
    hi = max(c for _, c in rows)
    print("| 项目 | 数值 |")
    print("|---|---|")
    print("| 区间 | %s ~ %s（%d 天，约 %.1f 年） |"
          % (rows[0][0], rows[-1][0], len(rows), len(rows) / 244))
    print("| 最新 | %.2f |" % cur)
    print("| 历史最高 | %.2f |" % hi)
    print("| **当前回撤** | **%s** |" % pct(cur / hi - 1))
    print()
    dd = drawdowns(rows)
    big = [x for x in dd if x["dd"] <= -thresh]
    if not big:
        print("（无 ≥%.0f%% 回撤）" % (thresh * 100))
        print()
        return
    print("### 回撤 ≥%.0f%%，共 %d 次" % (thresh * 100, len(big)))
    print()
    print("| 高点 | 低点 | 回撤 | 收复 | 总历时 |")
    print("|---|---|---|---|---|")
    for x in sorted(big, key=lambda z: z["dd"])[:8]:
        td = x["total_days"]
        print("| %s | %s | **%s** | %s | %s |" % (
            x["peak_date"], x["trough_date"], pct(x["dd"]),
            x["recover_date"] or "**未收复**",
            ("%d 天（%.1f 年）" % (td, td / 365)) if td else "-"))
    print()
    recs = [x["total_days"] for x in big if x["recover_date"] and x["total_days"]]
    dds = [x["dd"] for x in big]
    st, rs = stats(dds), stats(recs)
    print("| 统计 | 数值 |")
    print("|---|---|")
    print("| 次数 | %d |" % len(big))
    print("| 平均回撤 | %s |" % pct(st["mean"]))
    print("| **最深回撤** | **%s** |" % pct(st["min"]))
    if rs:
        print("| 平均收复 | %.0f 天（%.1f 个月） |" % (rs["mean"], rs["mean"] / 30.4))
        print("| **最长收复** | **%.0f 天（%.1f 年）** |" % (rs["max"], rs["max"] / 365))
    print()


def main():
    print("# 红利资产长周期风险推断（修正版：区分价格指数与全收益）")
    print()
    print("## 关键认知：上证红利是「价格指数」，不含分红")
    print()
    print("上证红利指数（000015）2007-10-15 高点 **5211.38**，2026-10-23 收 **3209.40**，")
    print("**21 年过去仍差 -38.4%**。这看起来像「红利资产长期不赚钱」。")
    print()
    print("但这是**价格指数**——它不包含分红再投资。实测同期红利低波ETF（含分红）：")
    print()
    print("| 对比项 | 年化 |")
    print("|---|---|")
    print("| 上证红利价格指数（不含分红） | +3.43% |")
    print("| 红利低波ETF（前复权=含分红再投资） | +8.34% |")
    print("| **分红贡献** | **约 +4.9 个百分点/年** |")
    print()
    print("所以判断红利资产的风险，必须用**全收益**口径，否则会严重高估风险。")
    print()

    rows = fetch_index("sh000015", 6000)
    show("上证红利 · 价格指数（不含分红，仅供参考）", rows, 0.15,
         "⚠ 这是价格指数，未含分红。21 年未回本是口径问题，不代表真实亏损。")

    tr = to_total_return(rows)
    show("上证红利 · 全收益近似（含约 4.9%/年分红再投资）", tr, 0.15,
         "用「价格指数 × (1+4.9%)^(t/365)」近似重构全收益序列，反映真实持有体验。")

    # 关键事件对比
    print("=" * 90)
    print("## 2008 年金融危机：价格指数 vs 全收益")
    print()
    dd_price = [x for x in drawdowns(rows) if "2007" <= x["peak_date"][:4] <= "2009"]
    dd_tr = [x for x in drawdowns(tr) if "2007" <= x["peak_date"][:4] <= "2009"]
    if dd_price:
        x = min(dd_price, key=lambda z: z["dd"])
        print("- **价格指数**：%s %.2f -> %s %.2f，跌幅 **%s**"
              % (x["peak_date"], x["peak"], x["trough_date"], x["trough"], pct(x["dd"])))
    if dd_tr:
        x = min(dd_tr, key=lambda z: z["dd"])
        print("- **全收益**：%s %.2f -> %s %.2f，跌幅 **%s**，%s"
              % (x["peak_date"], x["peak"], x["trough_date"], x["trough"], pct(x["dd"]),
                 ("到 %s 收复（%.1f 年）" % (x["recover_date"], x["total_days"] / 365))
                 if x["recover_date"] else "**至今未收复**"))
    print()

    out = ROOT / "reports" / "dividend_total_return.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "note": "上证红利价格指数 + 分红率近似重构全收益",
        "dividend_yield_annual": DIVIDEND_YIELD_ANNUAL,
        "price_index_drawdowns": drawdowns(rows),
        "total_return_drawdowns": drawdowns(tr),
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("已写入 " + str(out))


if __name__ == "__main__":
    main()
