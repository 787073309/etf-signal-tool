# -*- coding: utf-8 -*-
"""2026 走势 vs 三段历史剧本拟合：2015 / 2008 / 2021。

方法（可验证，不是"画靶"）：
  1. 每段历史找「牛市顶」，把顶部设为 100（归一化）
  2. 记录顶部之后 N 个交易日的相对点位（100 = 顶部）
  3. 把 2026 当前走势同样归一化，与三段历史**逐日对比**
  4. 计算相似度（平均绝对偏差 MAE），判断最像哪一段
  5. 按最像的那段外推后续路径

数据：
  * 2015 / 2021：创业板指 sz399006（2010-06 起）
  * 2008：创业板无数据，用**上证指数 sh000001** 代理（需说明口径差异）
  * 2026：创业板指 sz399006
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


def fetch(sym="sz399006", datalen=6000):
    r = requests.get(
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
        params={"symbol": sym, "scale": "240", "ma": "no", "datalen": str(datalen)},
        headers={**UA, "Referer": "https://finance.sina.com.cn"},
        timeout=30, proxies=P)
    rows = json.loads(r.text)
    return [(x["day"], float(x["close"]), float(x["high"]), float(x["low"])) for x in rows]


def find_top(rows, start, end):
    """区间内最高点（用 high）。"""
    seg = [r for r in rows if start <= r[0] <= end]
    if not seg:
        return None
    return max(seg, key=lambda r: r[2])


def normalize_after_top(rows, top_date, max_bars=500):
    """从顶部起，返回 [(bar_idx, rel_close)]，rel = close/top_close*100。"""
    idx = next((i for i, r in enumerate(rows) if r[0] == top_date), None)
    if idx is None:
        return []
    top_close = rows[idx][1]
    out = []
    for k in range(max_bars + 1):
        if idx + k >= len(rows):
            break
        out.append((k, rows[idx + k][1] / top_close * 100.0))
    return out


def pct(v, nd=1):
    return "-" if v is None else ("%+." + str(nd) + "f%%") % (v * 100)


def similarity(a, b):
    """两条归一化曲线的平均绝对偏差（只比共同长度）。"""
    n = min(len(a), len(b))
    if n < 20:
        return None
    diffs = [abs(a[i][1] - b[i][1]) for i in range(n)]
    return sum(diffs) / n, n


def main():
    print("# 2026 走势 vs 三段历史剧本拟合（2015 / 2008 / 2021）")
    print()
    print("> **方法论**：把所有走势归一化到「牛市顶 = 100」，然后逐日对比。")
    print("> 这不是事后画靶，而是**定量相似度计算**（平均绝对偏差，越小越像）。")
    print()

    cy = fetch("sz399006", 6000)      # 创业板
    sh = fetch("sh000001", 6000)      # 上证（2008 代理）

    # ---------- 三段历史 ----------
    scenarios = []

    # 2015 创业板
    top15 = find_top(cy, "2015-01-01", "2015-12-31")
    if top15:
        scenarios.append({
            "name": "2015 创业板", "index": "创业板指", "top": top15,
            "curve": normalize_after_top(cy, top15[0], 500),
            "note": "股灾 1.0/2.0/3.0，去杠杆",
        })

    # 2008 上证（创业板无数据）
    top08 = find_top(sh, "2007-01-01", "2007-12-31")
    if top08:
        scenarios.append({
            "name": "2008 上证", "index": "上证指数（代理）", "top": top08,
            "curve": normalize_after_top(sh, top08[0], 500),
            "note": "全球金融危机，创业板当时未发布，用上证代理",
        })

    # 2021 创业板
    top21 = find_top(cy, "2021-01-01", "2021-12-31")
    if top21:
        scenarios.append({
            "name": "2021 创业板", "index": "创业板指", "top": top21,
            "curve": normalize_after_top(cy, top21[0], 500),
            "note": "结构牛（新能源）见顶，2022 加息熊市",
        })

    # ---------- 2026 当前 ----------
    top26 = find_top(cy, "2026-01-01", "2026-12-31")
    cur26 = normalize_after_top(cy, top26[0], 500)
    print("## 一、四段走势的起点")
    print()
    print("| 剧本 | 指数 | 牛市顶 | 顶部点位 | 顶部后已有交易日 |")
    print("|---|---|---|---|---|")
    for s in scenarios:
        print("| %s | %s | %s | %.2f | %d |" % (
            s["name"], s["index"], s["top"][0], s["top"][2], len(s["curve"]) - 1))
    print("| **2026 当前** | 创业板指 | %s | %.2f | %d |" % (
        top26[0], top26[2], len(cur26) - 1))
    print()

    # ---------- 相似度 ----------
    print("## 二、相似度计算（平均绝对偏差，越小越像）")
    print()
    print("| 剧本 | 共同对比天数 | 平均偏差 | 相似度排名 |")
    print("|---|---|---|---|")
    results = []
    for s in scenarios:
        sim = similarity(cur26, s["curve"])
        if sim:
            results.append((s["name"], sim[0], sim[1]))
    results.sort(key=lambda x: x[1])
    for i, (name, mae, n) in enumerate(results, 1):
        print("| %s | %d 天 | **%.2f 点** | %d |" % (name, n, mae, i))
    print()

    # ---------- 逐日对照表 ----------
    print("## 三、逐日对照（相对牛市顶 = 100）")
    print()
    print("| 顶部后交易日 | 2026 | 2015 | 2008 | 2021 |")
    print("|---|---|---|---|---|")
    for k in (0, 20, 40, 60, 80, 100, 120, 150, 180, 220, 260, 300, 366, 420):
        row = ["%d" % k]
        for curve in (cur26, *[s["curve"] for s in scenarios]):
            if k < len(curve):
                row.append("%.1f" % curve[k][1])
            else:
                row.append("-")
        # 调整列顺序：2026, 2015, 2008, 2021
        print("| %s |" % " | ".join(row))
    print()

    # ---------- 当前进度 ----------
    print("## 四、2026 当前在历史剧本中的位置")
    print()
    cur_dd = cur26[-1][1] - 100
    print("2026 当前：顶部后第 **%d** 个交易日，相对顶部 **%.1f**（即 **%s**）"
          % (len(cur26) - 1, cur26[-1][1], pct(cur_dd / 100)))
    print()
    print("| 剧本 | 同等天数时的相对点位 | 同等天数时的跌幅 | 2026 相比 |")
    print("|---|---|---|---|")
    n26 = len(cur26) - 1
    for s in scenarios:
        c = s["curve"]
        if n26 < len(c):
            print("| %s | %.1f | %s | %s |" % (
                s["name"], c[n26][1], pct(c[n26][1] / 100 - 1),
                "2026 更抗跌" if cur26[-1][1] > c[n26][1] else "2026 更弱"))
        else:
            print("| %s | 数据不足 | - | - |" % s["name"])
    print()

    # ---------- 三段剧本分别外推 ----------
    n26 = len(cur26) - 1
    cur_pt = cur26[-1][1]
    print("## 五、三段剧本分别外推（如果 2026 重演该剧本）")
    print()
    print("> ⚠ **这只是按历史路径推演，不是预测。** 历史不会简单重复。")
    print("> 映射方法：2026 顶点 4380.41 × 该剧本第 k 天的相对点位 / 100")
    print()

    for s in scenarios:
        c = s["curve"]
        print("### 5.%d %s（%s）" % (scenarios.index(s) + 1, s["name"], s["note"]))
        print()
        if len(c) <= n26 + 1:
            print("（该剧本数据不足以覆盖当前时点之后）")
            print()
            continue
        print("| 顶部后交易日 | 该剧本相对点位 | 对应 2026 点位 | 相对当前 |")
        print("|---|---|---|---|")
        for k in range(n26 + 1, min(len(c), n26 + 261), 20):
            rel = c[k][1]
            pt = top26[2] * rel / 100
            print("| %d | %.1f | **%.0f** | %s |" % (k, rel, pt, pct(rel / cur_pt - 1)))
        print()
        # 该剧本的最终底部
        lo_k, lo_rel = min(enumerate([x[1] for x in c]), key=lambda t: t[1])
        if lo_k > n26:
            print("- 最终底部：顶部后第 **%d** 天，相对 **%.1f**（跌幅 **%s**）"
                  % (lo_k, lo_rel, pct(lo_rel / 100 - 1)))
            print("- 对应 2026 点位：**%.0f**，距当前 **%s**"
                  % (top26[2] * lo_rel / 100, pct(lo_rel / cur_pt - 1)))
        else:
            print("- 该剧本在更早（第 %d 天）已见底，相对 **%.1f**" % (lo_k, lo_rel))
        # 底部后反弹
        after = [x[1] for x in c[lo_k:]]
        if after:
            hi_rel = max(after)
            hi_k = c[lo_k + after.index(hi_rel)][0]
            print("- 底部后最高反弹：相对 **%.1f**（从底 **%s**），第 %d 天，对应 2026 点位 **%.0f**"
                  % (hi_rel, pct(hi_rel / lo_rel - 1), hi_k, top26[2] * hi_rel / 100))
        print()

    out = ROOT / "reports" / "scenario_fit.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "2026": {"top": top26[0], "top_value": top26[2],
                 "bars_since_top": len(cur26) - 1,
                 "cur_rel": cur26[-1][1]},
        "scenarios": [{"name": s["name"], "index": s["index"],
                       "top": s["top"][0], "top_value": s["top"][2],
                       "curve": s["curve"], "note": s["note"]} for s in scenarios],
        "similarity": [{"name": n, "mae": m, "bars": b} for n, m, b in results],
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("已写入 " + str(out))


if __name__ == "__main__":
    main()
