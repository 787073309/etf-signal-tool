# -*- coding: utf-8 -*-
"""五大标的完整历史回撤（含 2008 年金融危机）。

数据源：
  * 美股指数（纳指/标普/道指）：新浪美股日线，2004-01 起（含 2008）
  * 黄金：新浪 hf_XAU（现货黄金）或腾讯周线（2014 起）
  * 红利低波：腾讯周线（2019 起，上市太晚，无法补 2008）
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

SINA_US = {
    ".DJI": "道琼斯指数",
    ".IXIC": "纳斯达克综合指数",
    ".INX": "标普500指数",
}


def fetch_sina_us(sym):
    """新浪美股日线 -> [(date, close)]"""
    r = requests.get(
        "https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var%20t=/US_MinKService.getDailyK",
        params={"symbol": sym, "___qn": "3n"},
        headers={**UA, "Referer": "https://finance.sina.com.cn"},
        timeout=30, proxies=P)
    m = re.search(r"var t=\((\[.*\])\)", r.text, re.S)
    if not m:
        return []
    rows = json.loads(m.group(1))
    out = []
    for x in rows:
        try:
            out.append((x["d"], float(x["c"])))
        except Exception:
            continue
    return out


def fetch_tencent(symbol, period="week", n=640):
    r = requests.get(
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
        params={"param": "%s,%s,,,%d,qfq" % (symbol, period, n)},
        headers=UA, timeout=30, proxies=P)
    d = (r.json().get("data") or {}).get(symbol) or {}
    key = "qfq" + period if ("qfq" + period) in d else period
    return [(x[0], float(x[2])) for x in (d.get(key) or [])]


def drawdowns(rows):
    """返回全部回撤区间。"""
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
                            "recover_date": d, "down_bars": i - peak_i - (i - trough_i),
                            "total_bars": i - peak_i})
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
                    "down_bars": len(rows) - 1 - peak_i - (len(rows) - 1 - trough_i),
                    "total_bars": len(rows) - 1 - peak_i})
    return out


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
    print("# 五大标的完整历史回撤（含 2008 年金融危机）")
    print()
    print("> 美股指数数据源：新浪美股日线（2004-01 起，覆盖 2008）")
    print("> 黄金/红利低波：腾讯周线（黄金 2014 起；红利低波 2019 上市，**无法覆盖 2008**）")
    print("> 回撤 = 最低点/前高-1；收复 = 从最低点回到前高的时间")
    print()

    report = {}

    # ---------- 美股三大指数 ----------
    for sym, name in SINA_US.items():
        print("=" * 90)
        print("## %s" % name)
        print()
        rows = fetch_sina_us(sym)
        if not rows:
            print("取数失败")
            continue
        cur = rows[-1][1]
        hi = max(c for _, c in rows)
        print("| 项目 | 数值 |")
        print("|---|---|")
        print("| 数据区间 | %s ~ %s（%d 个交易日） |" % (rows[0][0], rows[-1][0], len(rows)))
        print("| 最新点位 | %.2f |" % cur)
        print("| 历史最高 | %.2f |" % hi)
        print("| **当前回撤** | **%s** |" % pct(cur / hi - 1))
        print()

        dd = drawdowns(rows)
        big = [x for x in dd if x["dd"] <= -0.20]      # 20% 以上算熊市
        big_sorted = sorted(big, key=lambda z: z["dd"])
        print("### 熊市级回撤（≥20%%），共 %d 次" % len(big))
        print()
        if big:
            print("| 高点 | 低点 | 回撤 | 收复日期 | 下跌用时 | 收复用时 |")
            print("|---|---|---|---|---|---|")
            for x in big_sorted[:12]:
                down_d = _days_between(x["peak_date"], x["trough_date"])
                rec_d = _days_between(x["trough_date"], x["recover_date"]) if x["recover_date"] else None
                print("| %s | %s | **%s** | %s | %s | %s |" % (
                    x["peak_date"], x["trough_date"], pct(x["dd"]),
                    x["recover_date"] or "**未收复**",
                    ("%d 天" % down_d) if down_d else "-",
                    ("%d 天" % rec_d) if rec_d else "-"))
            print()
            dds = [x["dd"] for x in big]
            recs = [_days_between(x["trough_date"], x["recover_date"])
                    for x in big if x["recover_date"]]
            st = stats(dds)
            print("| 统计 | 数值 |")
            print("|---|---|")
            print("| 熊市次数（≥20%%） | %d 次 |" % len(big))
            print("| 平均回撤 | %s |" % pct(st["mean"]))
            print("| 中位回撤 | %s |" % pct(st["median"]))
            print("| **最深回撤** | **%s** |" % pct(st["min"]))
            if recs:
                rs = stats(recs)
                print("| 平均收复用时 | %.0f 天（约 %.1f 个月） |" % (rs["mean"], rs["mean"] / 30.4))
                print("| 中位收复用时 | %.0f 天（约 %.1f 个月） |" % (rs["median"], rs["median"] / 30.4))
                print("| **最长收复用时** | **%.0f 天（约 %.1f 年）** |" % (rs["max"], rs["max"] / 365))
            pending = [x for x in big if not x["recover_date"]]
            if pending:
                print("| 尚未收复 | %d 次 |" % len(pending))
            print()
            # 特别标注 2008
            y2008 = [x for x in big if x["peak_date"] >= "2007-01-01" and x["trough_date"] <= "2009-12-31"]
            if y2008:
                x = min(y2008, key=lambda z: z["dd"])
                print("**2008 年金融危机**：%s 高点 %.2f -> %s 低点 %.2f，跌幅 **%s**，"
                      "直到 **%s** 才收复（历时 %d 天 ≈ %.1f 年）" % (
                          x["peak_date"], x["peak"], x["trough_date"], x["trough"],
                          pct(x["dd"]), x["recover_date"] or "未收复",
                          _days_between(x["peak_date"], x["recover_date"] or x["trough_date"]),
                          _days_between(x["peak_date"], x["recover_date"] or x["trough_date"]) / 365))
                print()
            report[name] = {"symbol": sym, "range": [rows[0][0], rows[-1][0]],
                            "current_dd": cur / hi - 1, "max_dd": st["min"],
                            "avg_dd": st["mean"], "median_dd": st["median"],
                            "bear_count": len(big),
                            "recover_mean_days": stats(recs)["mean"] if recs else None,
                            "recover_max_days": stats(recs)["max"] if recs else None,
                            "drawdowns": big}
        else:
            print("（无 ≥20% 回撤）")
            print()

    # ---------- 黄金 / 红利低波（腾讯周线） ----------
    for sym, name, note in (("sh518880", "黄金ETF华安", "2014-04 起"),
                            ("sh512890", "红利低波ETF华泰柏瑞", "2019-01 上市，无 2008 数据")):
        print("=" * 90)
        print("## %s" % name)
        print()
        print("> 数据限制：%s" % note)
        print()
        try:
            rows = fetch_tencent(sym, "week", 640)
        except Exception as e:
            print("取数失败：%s" % e)
            continue
        if not rows:
            continue
        cur = rows[-1][1]
        hi = max(c for _, c in rows)
        print("| 项目 | 数值 |")
        print("|---|---|")
        print("| 数据区间 | %s ~ %s（%d 周） |" % (rows[0][0], rows[-1][0], len(rows)))
        print("| 最新价 | %.3f |" % cur)
        print("| 历史最高 | %.3f |" % hi)
        print("| **当前回撤** | **%s** |" % pct(cur / hi - 1))
        print()
        dd = drawdowns(rows)
        big = [x for x in dd if x["dd"] <= -0.15]
        print("### 大回撤（≥15%%），共 %d 次" % len(big))
        print()
        if big:
            print("| 高点 | 低点 | 回撤 | 收复日期 | 下跌用时 | 收复用时 |")
            print("|---|---|---|---|---|---|")
            for x in sorted(big, key=lambda z: z["dd"]):
                dw = _weeks_between(x["peak_date"], x["trough_date"])
                rw = _weeks_between(x["trough_date"], x["recover_date"]) if x["recover_date"] else None
                print("| %s | %s | **%s** | %s | %s | %s |" % (
                    x["peak_date"], x["trough_date"], pct(x["dd"]),
                    x["recover_date"] or "**未收复**",
                    ("%d 周" % dw) if dw is not None else "-",
                    ("%d 周" % rw) if rw is not None else "-"))
            print()
            recs = [_weeks_between(x["trough_date"], x["recover_date"])
                    for x in big if x["recover_date"]]
            if recs:
                rs = stats(recs)
                print("| 统计 | 数值 |")
                print("|---|---|")
                print("| 平均收复 | %.0f 周（约 %.1f 个月） |" % (rs["mean"], rs["mean"] / 4.33))
                print("| 最长收复 | %.0f 周（约 %.1f 个月） |" % (rs["max"], rs["max"] / 4.33))
                print()
        report[name] = {"symbol": sym, "range": [rows[0][0], rows[-1][0]],
                        "current_dd": cur / hi - 1,
                        "drawdowns": big}

    out = ROOT / "reports" / "drawdown_full.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("已写入 " + str(out))


def _to_date(s):
    from datetime import date
    return date.fromisoformat(s[:10])


def _days_between(a, b):
    if not a or not b:
        return None
    try:
        return (_to_date(b) - _to_date(a)).days
    except Exception:
        return None


def _weeks_between(a, b):
    d = _days_between(a, b)
    return None if d is None else d // 7


if __name__ == "__main__":
    main()
