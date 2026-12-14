# -*- coding: utf-8 -*-
"""核心分析：创业板 2015 vs 2026 逐阶段拟合 + 反弹幅度测算。

用户假设：当前（2026-10-23）走势与 2015 年创业板相似。
本脚本用真实数据验证该假设，并给出：
  1) 2015 年逐阶段（股灾1.0/2.0/3.0 + 反弹）的精确幅度与时长
  2) 2026 年当前所处的对应阶段
  3) 按 2015 剧本外推：可能的低点、反弹幅度、时间窗口
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date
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


def fetch_index(sym="sz399006", datalen=6000):
    r = requests.get(
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
        params={"symbol": sym, "scale": "240", "ma": "no", "datalen": str(datalen)},
        headers={**UA, "Referer": "https://finance.sina.com.cn"},
        timeout=30, proxies=P)
    rows = json.loads(r.text)
    return [(x["day"], float(x["close"]), float(x["high"]), float(x["low"])) for x in rows]


def pct(v, nd=1):
    return "-" if v is None else ("%+." + str(nd) + "f%%") % (v * 100)


def find_extremes(rows, start, end):
    """在区间内找最高点和之后的最低点。"""
    seg = [r for r in rows if start <= r[0] <= end]
    if not seg:
        return None
    hi = max(seg, key=lambda r: r[2])
    after = [r for r in seg if r[0] >= hi[0]]
    lo = min(after, key=lambda r: r[3]) if after else None
    return {"seg": seg, "hi": hi, "lo": lo}


def days_between(a, b):
    try:
        return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days
    except Exception:
        return None


def stage_report(rows, hi_date, lo_date, label):
    """统计一个下跌阶段。"""
    hi = next((r for r in rows if r[0] == hi_date), None)
    lo = next((r for r in rows if r[0] == lo_date), None)
    if not hi or not lo:
        return None
    return {"label": label, "hi_date": hi_date, "hi": hi[2],
            "lo_date": lo_date, "lo": lo[3],
            "dd": lo[3] / hi[2] - 1,
            "days": days_between(hi_date, lo_date)}


def main():
    rows = fetch_index("sz399006", 6000)
    print("# 创业板 2015 vs 2026 走势拟合分析")
    print()
    print("> 数据：新浪创业板指（sz399006）日线，%s ~ %s，共 %d 根"
          % (rows[0][0], rows[-1][0], len(rows)))
    print("> 目的：验证「当前走势类似 2015 年」的假设，并测算可能的反弹幅度")
    print()

    # ---------- 2015 阶段划分 ----------
    print("## 一、2015 年股灾三阶段（真实数据）")
    print()
    r2015 = find_extremes(rows, "2015-01-01", "2016-06-30")
    hi2015 = r2015["hi"]
    print("2015 牛市顶：%s  %.2f" % (hi2015[0], hi2015[2]))
    print()

    # 股灾1.0：2015-06-05 -> 2015-07-09
    s1 = stage_report(rows, "2015-06-05", "2015-07-09", "股灾1.0")
    # 反弹1：从 2015-07-09 低点往后 20 个交易日内的最高点
    def rebound_from(lo_date, max_days=90, max_bars=60):
        """从 lo_date 起，在 max_days 自然日 / max_bars 交易日内找最高点。"""
        lo_i = next((i for i, r in enumerate(rows) if r[0] == lo_date), None)
        if lo_i is None:
            return None
        lo = rows[lo_i]
        best = None
        for r in rows[lo_i + 1: lo_i + max_bars]:
            if days_between(lo_date, r[0]) > max_days:
                break
            if best is None or r[2] > best[2]:
                best = r
        if best is None:
            return None
        return {"lo": lo, "hi": best, "pct": best[2] / lo[3] - 1,
                "days": days_between(lo_date, best[0])}

    rb1 = rebound_from("2015-07-09", 30, 20)
    # 股灾2.0：2015-07-24 -> 2015-09-02
    s2 = stage_report(rows, "2015-07-24", "2015-09-02", "股灾2.0")
    # 反弹2（文章重点）：从 2015-09-02 低点起 90 天内
    rb2 = rebound_from("2015-09-02", 120, 80)
    # 股灾3.0：2015-12-23 -> 2016-01-28
    s3 = stage_report(rows, "2015-12-23", "2016-01-28", "股灾3.0")

    print("| 阶段 | 起 | 止 | 幅度 | 历时 |")
    print("|---|---|---|---|---|")
    if s1:
        print("| %s | %s %.2f | %s %.2f | **%s** | %d 天 |"
              % (s1["label"], s1["hi_date"], s1["hi"], s1["lo_date"], s1["lo"],
                 pct(s1["dd"]), s1["days"]))
    if rb1:
        print("| 反弹1 | %s %.2f | %s %.2f | **%s** | %d 天 |"
              % (rb1["lo"][0], rb1["lo"][3], rb1["hi"][0], rb1["hi"][2],
                 pct(rb1["pct"]), rb1["days"]))
    if s2:
        print("| %s | %s %.2f | %s %.2f | **%s** | %d 天 |"
              % (s2["label"], s2["hi_date"], s2["hi"], s2["lo_date"], s2["lo"],
                 pct(s2["dd"]), s2["days"]))
    if rb2:
        print("| **反弹2（文章重点）** | %s %.2f | %s %.2f | **%s** | %d 天 |"
              % (rb2["lo"][0], rb2["lo"][3], rb2["hi"][0], rb2["hi"][2],
                 pct(rb2["pct"]), rb2["days"]))
    if s3:
        print("| %s | %s %.2f | %s %.2f | **%s** | %d 天 |"
              % (s3["label"], s3["hi_date"], s3["hi"], s3["lo_date"], s3["lo"],
                 pct(s3["dd"]), s3["days"]))
    print()

    # 2015 全年：最高到最低
    print("### 2015 全景：从牛市顶到最终底部")
    print()
    r_full = find_extremes(rows, "2015-01-01", "2016-12-31")
    if r_full["hi"] and r_full["lo"]:
        h, l = r_full["hi"], r_full["lo"]
        print("| 项目 | 数值 |")
        print("|---|---|")
        print("| 牛市顶 | %s %.2f |" % (h[0], h[2]))
        print("| 最终底 | %s %.2f |" % (l[0], l[3]))
        print("| **最大跌幅** | **%s** |" % pct(l[3] / h[2] - 1))
        print("| 下跌历时 | %d 天（%.1f 个月） |" % (
            days_between(h[0], l[0]), days_between(h[0], l[0]) / 30.4))
        print()

    # ---------- 2026 当前 ----------
    print("## 二、2026 年当前状态")
    print()
    r2026 = find_extremes(rows, "2026-01-01", "2026-12-31")
    hi26, lo26 = r2026["hi"], r2026["lo"]
    print("| 项目 | 数值 |")
    print("|---|---|")
    print("| 2026 最高 | %s %.2f |" % (hi26[0], hi26[2]))
    print("| 当前（%s） | %.2f |" % (rows[-1][0], rows[-1][1]))
    print("| 当前最低 | %s %.2f |" % (lo26[0], lo26[3]))
    print("| **当前跌幅** | **%s** |" % pct(rows[-1][1] / hi26[2] - 1))
    print("| 最大跌幅（到最低） | %s |" % pct(lo26[3] / hi26[2] - 1))
    print("| 下跌历时 | %d 天 |" % days_between(hi26[0], lo26[0]))
    print()

    # 分阶段：7月杀跌 / 8月反弹 / 8月中至今
    print("### 2026 分阶段（对应文章描述）")
    print()
    july = stage_report(rows, "2026-06-25", "2026-07-17", "第一轮杀跌")
    # 2026 中间反弹：从 2026-07-17 低点起 45 天内找最高点
    def rebound_2026():
        lo_i = next((i for i, r in enumerate(rows) if r[0] == "2026-07-17"), None)
        if lo_i is None:
            return None
        lo = rows[lo_i]
        best = None
        for r in rows[lo_i + 1: lo_i + 45]:
            if best is None or r[2] > best[2]:
                best = r
        return {"lo": lo, "hi": best, "pct": best[2] / lo[3] - 1,
                "days": days_between(lo[0], best[0])} if best else None

    aug_rb = rebound_2026()
    aug2 = stage_report(rows, "2026-08-20", "2026-10-23", "第二轮杀跌")
    print("| 阶段 | 起 | 止 | 幅度 | 历时 |")
    print("|---|---|---|---|---|")
    if july:
        print("| %s | %s %.2f | %s %.2f | **%s** | %d 天 |"
              % (july["label"], july["hi_date"], july["hi"], july["lo_date"],
                 july["lo"], pct(july["dd"]), july["days"]))
    if aug_rb:
        print("| 中间反弹 | %s %.2f | %s %.2f | **%s** | %d 天 |"
              % (aug_rb["lo"][0], aug_rb["lo"][3], aug_rb["hi"][0], aug_rb["hi"][2],
                 pct(aug_rb["pct"]), aug_rb["days"]))
    if aug2:
        print("| %s | %s %.2f | %s %.2f | **%s** | %d 天 |"
              % (aug2["label"], aug2["hi_date"], aug2["hi"], aug2["lo_date"],
                 aug2["lo"], pct(aug2["dd"]), aug2["days"]))
    print()

    # ---------- 拟合对比 ----------
    print("## 三、2015 vs 2026 拟合对比")
    print()
    print("| 维度 | 2015 | 2026 | 对比 |")
    print("|---|---|---|---|")
    print("| 牛市顶 | %.2f | %.2f | - |" % (hi2015[2], hi26[2]))
    print("| 第一轮杀跌 | -28.0%%（文章） | %s | %s |" % (
        pct(july["dd"]) if july else "-",
        "更浅" if july and july["dd"] > -0.28 else "更深"))
    print("| 中间反弹 | +18.0%%（文章） | %s | %s |" % (
        pct(aug_rb["pct"]) if aug_rb else "-",
        ("更弱" if aug_rb and aug_rb["pct"] < 0.18 else "更强") if aug_rb else "-"))
    print("| 第二轮杀跌 | -23.0%%（文章） | %s | %s |" % (
        pct(aug2["dd"]) if aug2 else "-",
        "更深" if aug2 and aug2["dd"] < -0.23 else "更浅"))
    print("| 累计跌幅 | -55.9%%（到 2015-09-02） | %s（当前） | %s |" % (
        pct(rows[-1][1] / hi26[2] - 1),
        "更浅" if (rows[-1][1] / hi26[2] - 1) > -0.559 else "更深"))
    print()

    # ---------- 按 2015 剧本外推 ----------
    print("## 四、按 2015 剧本外推（大胆假设，小心求证）")
    print()
    print("### 4.1 若重演 2015：可能的目标位")
    print()
    print("| 情景 | 累计跌幅 | 对应点位 | 相对当前 |")
    print("|---|---|---|---|")
    cur = rows[-1][1]
    for dd, label in ((-0.40, "跌40%（文章）"), (-0.45, "跌45%（文章）"),
                      (-0.50, "跌50%（文章）"), (-0.559, "跌55.9%（2015实际）")):
        target = hi26[2] * (1 + dd)
        print("| %s | %d%% | **%.0f** | %s |" % (
            label, abs(dd) * 100, target, pct(target / cur - 1)))
    print()

    print("### 4.2 若重演 2015 反弹：反弹幅度测算")
    print()
    if rb2:
        rb_pct = rb2["pct"]
        print("2015 股灾 2.0 后反弹：%s %.2f -> %s %.2f = **%s**，历时 %d 天" % (
            rb2["lo"][0], rb2["lo"][3], rb2["hi"][0], rb2["hi"][2],
            pct(rb_pct), rb2["days"]))
        print()
        print("| 假设底部 | 按 2015 反弹 %s 计算的目标 | 相对当前 |" % pct(rb_pct))
        print("|---|---|---|")
        for dd in (-0.40, -0.45, -0.50, -0.559):
            bottom = hi26[2] * (1 + dd)
            target = bottom * (1 + rb_pct)
            print("| %.0f（跌%d%%） | **%.0f** | %s |" % (
                bottom, abs(dd) * 100, target, pct(target / cur - 1)))
        print()

    print("### 4.3 时间窗口")
    print()
    if r_full["hi"] and r_full["lo"]:
        print("2015 年：牛市顶（%s）到最终底（%s）= %d 天（%.1f 个月）"
              % (r_full["hi"][0], r_full["lo"][0],
                 days_between(r_full["hi"][0], r_full["lo"][0]),
                 days_between(r_full["hi"][0], r_full["lo"][0]) / 30.4))
    print("2026 年：牛市顶（%s）至今 = %d 天（%.1f 个月）"
          % (hi26[0], days_between(hi26[0], rows[-1][0]),
             days_between(hi26[0], rows[-1][0]) / 30.4))
    print()

    out = ROOT / "reports" / "chi_next_2015_vs_2026.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "data_range": [rows[0][0], rows[-1][0]],
        "2015": {"hi": hi2015[2], "hi_date": hi2015[0], "stages": [s1, s2, s3]},
        "2026": {"hi": hi26[2], "hi_date": hi26[0], "cur": cur, "cur_dd": cur / hi26[2] - 1},
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("已写入 " + str(out))


if __name__ == "__main__":
    main()
