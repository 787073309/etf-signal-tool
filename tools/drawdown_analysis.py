# -*- coding: utf-8 -*-
"""五大标的的历史回撤分析：最大回撤、收复时间、平均回撤。

数据源：腾讯 fqkline 前复权日线（最多 800 根）+ 周线（最多 640 根，约 12 年）
方法：
  * 日线用于精确计算回撤（近 3 年）
  * 周线用于长历史统计（12 年，含 2015/2018/2020/2022 多次大跌）
  * 回撤 = 当前价 / 历史最高价 - 1
  * 收复 = 从最低点回到前高的交易日/周数
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import os
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
    os.environ.pop(_k, None)
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126 Safari/537.36")

TARGETS = [
    ("sh513100", "纳斯达克100ETF", "纳指100"),
    ("sh513500", "标普500ETF", "标普500"),
    ("sh513400", "道琼斯ETF", "道琼斯"),
    ("sh518880", "黄金ETF", "黄金"),
    ("sh512890", "红利低波ETF", "红利低波"),
]


def fetch(symbol, period="day", n=800):
    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,%s,,,%d,qfq"
           % (urllib.parse.quote(symbol), period, n))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", "replace")
    if not raw.strip().startswith("{"):
        raise RuntimeError("非JSON: %s" % raw[:60])
    data = (json.loads(raw).get("data") or {}).get(symbol) or {}
    key = "qfq" + period if ("qfq" + period) in data else period
    rows = data.get(key) or []
    return [(r[0], float(r[2])) for r in rows]      # (date, close)


#: 数据质量：已知的异常跳空（前复权/分红处理错误），必须剔除，否则会算出虚假回撤。
#: 实测发现：标普500ETF 在 2016-12-30 单周 -17.1%，同期纳指正常，属数据错误。
KNOWN_BAD_JUMPS = {
    "sh513500": {"2016-12-30"},     # 标普500ETF：-17.1% 单周跳空，非真实回撤
}


def clean_anomalies(symbol, rows, period="week", thresh=0.15):
    """**按等比因子修复**异常跳空，而不是删除数据点。

    为什么不能删：删掉一个点后，后一个点会跟更早的点比较，导致连锁误删
    （实测标普500ETF 一次跳空会误删 9 个正常点）。

    做法：检测相邻涨跌幅超过阈值的位置，认为该处发生了「复权断点」，
    用累积因子把断点之后的整段价格等比缩放，使序列连续。
    这样既保留了全部数据点，又消除了虚假回撤。
    返回 (修复后rows, 修复断点数)。
    """
    if not rows:
        return rows, 0
    bad_dates = KNOWN_BAD_JUMPS.get(symbol, set())
    out = []
    factor = 1.0          # 累积缩放因子
    fixed = 0
    prev_raw = None
    for d, c in rows:
        raw = c
        if prev_raw is not None and prev_raw > 0:
            chg = raw / prev_raw - 1
            if abs(chg) > thresh or d in bad_dates:
                # 认为此处是复权断点：把当前点及之后整体缩放到「衔接」前值
                # 目标：修复后涨跌幅 = 0（连续），即 new_prev * 1
                new_prev = out[-1][1] if out else raw
                factor = new_prev / raw
                fixed += 1
        out.append((d, raw * factor))
        prev_raw = raw
    return out, fixed


def drawdowns(rows):
    """返回全部回撤区间：[(peak_date, peak, trough_date, trough, dd, recover_date|None, n_bars)]"""
    out = []
    if not rows:
        return out
    peak_i = 0
    peak = rows[0][1]
    in_dd = False
    trough_i = 0
    trough = peak
    for i in range(1, len(rows)):
        d, c = rows[i]
        if c >= peak:
            if in_dd:
                out.append({"peak_date": rows[peak_i][0], "peak": peak,
                            "trough_date": rows[trough_i][0], "trough": trough,
                            "dd": trough / peak - 1.0,
                            "recover_date": d, "bars": i - trough_i,
                            "total_bars": i - peak_i})
                in_dd = False
            peak = c
            peak_i = i
        else:
            if not in_dd:
                in_dd = True
                trough_i = i
                trough = c
            elif c < trough:
                trough = c
                trough_i = i
    if in_dd:
        out.append({"peak_date": rows[peak_i][0], "peak": peak,
                    "trough_date": rows[trough_i][0], "trough": trough,
                    "dd": trough / peak - 1.0,
                    "recover_date": None, "bars": None,
                    "total_bars": len(rows) - 1 - peak_i})
    return out


def stats(vals):
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    return {
        "n": n,
        "mean": sum(s) / n,
        "median": s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2,
        "min": s[0],
        "max": s[-1],
    }


def pct(v, nd=1):
    return "-" if v is None else ("%+." + str(nd) + "f%%") % (v * 100)

def main():
    print("# 五大标的：历史最大回撤 / 收复时间 / 平均回撤")
    print()
    print("> 数据：腾讯前复权K线。日线约 3 年，周线最长 12 年（2014-04 起）。")
    print("> **回撤** = 当前价 / 历史最高价 - 1；**收复** = 从最低点回到前高所需时间。")
    print()

    report = {}
    for sym, name, short in TARGETS:
        print("=" * 90)
        print("## %s（%s）" % (name, short))
        print()
        try:
            day = fetch(sym, "day", 800)
            week = fetch(sym, "week", 640)
        except Exception as e:
            print("取数失败：%s" % e)
            print()
            continue
        if not day:
            print("无数据")
            continue
        # 数据质量清洗：修复历史复权断点（仅用于回撤区间分析，不改变当前价）
        day_raw = list(day)
        week_raw = list(week)
        week, n_bad_w = clean_anomalies(sym, week, "week", 0.15)
        day, n_bad_d = clean_anomalies(sym, day, "day", 0.12)
        if n_bad_w or n_bad_d:
            print("> ⚠ 数据质量：修复 %d 处周线复权断点、%d 处日线复权断点"
                  "（前复权/分红导致的虚假跳空，非真实行情；已按等比因子衔接，未删除数据）"
                  % (n_bad_w, n_bad_d))
            print()

        # 当前回撤用**原始**价格算（修复只针对历史断点，不改变最新价）
        cur = day_raw[-1][1]
        hi_day = max(c for _, c in day_raw)
        hi_week = max(c for _, c in week_raw) if week_raw else hi_day
        print("| 项目 | 数值 |")
        print("|---|---|")
        print("| 最新价 | %.3f（%s） |" % (cur, day[-1][0]))
        print("| 日线区间 | %s ~ %s（%d 根） |" % (day[0][0], day[-1][0], len(day)))
        print("| 周线区间 | %s ~ %s（%d 根） |" % (week[0][0], week[-1][0], len(week)) if week else "| 周线 | 无 |")
        print("| 历史最高（日线内） | %.3f |" % hi_day)
        print("| 历史最高（周线内） | %.3f |" % hi_week)
        print("| **当前回撤** | **%s** |" % pct(cur / hi_week - 1))
        print()

        # 周线回撤分析（长历史）
        wdd = drawdowns(week)
        big = [x for x in wdd if x["dd"] <= -0.10]
        recovered = [x for x in big if x["recover_date"]]
        pending = [x for x in big if not x["recover_date"]]

        print("### 长历史回撤（周线，阈值 ≥10%）")
        print()
        if big:
            print("| 起始高点 | 最低点 | 回撤幅度 | 收复日期 | 下跌用时 | 收复用时 | 合计 |")
            print("|---|---|---|---|---|---|---|")
            for x in sorted(big, key=lambda z: z["dd"])[:8]:
                print("| %s | %s | **%s** | %s | %s周 | %s周 | %s周 |" % (
                    x["peak_date"], x["trough_date"], pct(x["dd"]),
                    x["recover_date"] or "**未收复**",
                    x["bars"] if x["bars"] is not None else "-",
                    (x["total_bars"] - x["bars"]) if x["bars"] is not None else "-",
                    x["total_bars"]))
            print()
            dds = [x["dd"] for x in big]
            rec_weeks = [x["total_bars"] - x["bars"] for x in recovered if x["bars"] is not None]
            st = stats(dds)
            print("| 统计 | 数值 |")
            print("|---|---|")
            print("| ≥10%% 回撤次数 | %d 次 |" % len(big))
            print("| 平均回撤 | %s |" % pct(st["mean"]))
            print("| 中位回撤 | %s |" % pct(st["median"]))
            print("| 最深回撤 | %s |" % pct(st["min"]))
            if rec_weeks:
                rs = stats(rec_weeks)
                print("| 平均收复用时 | %.0f 周（约 %.1f 个月） |" % (rs["mean"], rs["mean"] / 4.33))
                print("| 中位收复用时 | %.0f 周（约 %.1f 个月） |" % (rs["median"], rs["median"] / 4.33))
                print("| 最长收复用时 | %.0f 周（约 %.1f 个月） |" % (rs["max"], rs["max"] / 4.33))
            if pending:
                print("| 尚未收复 | %d 次（进行中） |" % len(pending))
            print()
            report[short] = {"symbol": sym, "name": name,
                             "current_drawdown": cur / hi_week - 1,
                             "day_range": [day[0][0], day[-1][0]],
                             "week_range": [week[0][0], week[-1][0]] if week else None,
                             "big_drawdowns": big,
                             "avg_dd": st["mean"], "median_dd": st["median"],
                             "deepest_dd": st["min"],
                             "recover_weeks_mean": stats(rec_weeks)["mean"] if rec_weeks else None,
                             "recover_weeks_median": stats(rec_weeks)["median"] if rec_weeks else None}
        else:
            print("（周线区间内没有 ≥10% 的回撤）")
            print()

    out = ROOT / "reports" / "drawdown_analysis.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print()
    print("已写入 " + str(out))


if __name__ == "__main__":
    main()
