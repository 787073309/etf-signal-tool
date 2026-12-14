# -*- coding: utf-8 -*-
"""用 ETF 实际持仓，定量计算沪深300 / 中证500 / 中证800 / 中证A500 的重叠度。

方法：抓天天基金 ETF 持仓页（季度披露前十大/全部持仓），
     对比各指数的代表 ETF 持仓，计算重叠比例。
局限：只能拿到前十大（约 20-25% 权重），是**下界估计**，真实重叠更高。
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
                     "(KHTML, like Gecko) Chrome/126 Safari/537.36"),
      "Referer": "https://fundf10.eastmoney.com/"}
P = {"http": None, "https": None}

#: 各指数的代表 ETF
ETFS = {
    "沪深300": "510300",
    "中证500": "510500",
    "中证800": "515810",   # 中证800ETF
    "中证A500": "563360",
    "中证1000": "512100",
}


def fetch_holdings(code, topline=30):
    """抓 ETF 前 N 大持仓 -> [(股票代码, 名称, 占净值比例)]"""
    url = ("https://fundf10.eastmoney.com/FundArchivesDatas.aspx"
           "?type=jjcc&code=%s&topline=%d" % (code, topline))
    r = requests.get(url, headers=UA, timeout=25, proxies=P)
    r.encoding = "utf-8"
    txt = r.text
    out = []
    # 匹配 <tr> ... 股票代码 ... 股票名称 ... 占比%
    for m in re.finditer(
            r"<tr><td>\d+</td><td><a[^>]*>(\d{6})</a></td>"
            r"<td class='tol'><a[^>]*>([^<]+)</a></td>.*?"
            r"<td class='tor'>([\d.]+)%</td>", txt, re.S):
        out.append((m.group(1), m.group(2), float(m.group(3))))
    return out


def main():
    print("# 宽基指数重叠度分析（基于 ETF 实际持仓）")
    print()
    print("> 数据：天天基金 ETF 季报持仓（2026Q2，截止 2026-06-30）")
    print("> 方法：对比各指数代表 ETF 的持仓，计算重叠股票数与权重")
    print()

    data = {}
    for name, code in ETFS.items():
        try:
            h = fetch_holdings(code, 30)
            data[name] = h
            print("## %s（%s）前 %d 大持仓" % (name, code, len(h)))
            print()
            if h:
                print("| 排名 | 代码 | 名称 | 占净值 |")
                print("|---|---|---|---|")
                for i, (c, n, w) in enumerate(h[:10], 1):
                    print("| %d | %s | %s | %.2f%% |" % (i, c, n, w))
                print("| … | | 前10合计 | **%.2f%%** |" % sum(w for _, _, w in h[:10]))
            else:
                print("（无持仓数据）")
            print()
        except Exception as e:
            print("## %s（%s）取数失败：%s" % (name, code, e))
            print()

    # ---------- 重叠分析 ----------
    print("=" * 80)
    print("## 重叠度对比（前 30 大持仓）")
    print()
    names = [n for n in ETFS if data.get(n)]
    if len(names) >= 2:
        print("| 指数 A | 指数 B | 共同持仓数 | A 中占比 | B 中占比 |")
        print("|---|---|---|---|---|")
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                a, b = names[i], names[j]
                set_a = {c for c, _, _ in data[a]}
                set_b = {c for c, _, _ in data[b]}
                common = set_a & set_b
                w_a = sum(w for c, _, w in data[a] if c in common)
                w_b = sum(w for c, _, w in data[b] if c in common)
                print("| %s | %s | %d 只 | %.2f%% | %.2f%% |" % (
                    a, b, len(common), w_a, w_b))
        print()

    # ---------- 特定个股归属 ----------
    print("## 关键个股归属（验证你的问题）")
    print()
    checks = [("300750", "宁德时代"), ("300308", "中际旭创"),
              ("600519", "贵州茅台"), ("601318", "中国平安")]
    print("| 个股 | " + " | ".join(names) + " |")
    print("|---|" + "---|" * len(names))
    for code, name in checks:
        row = ["%s（%s）" % (name, code)]
        for n in names:
            hit = next((w for c, _, w in data[n] if c == code), None)
            row.append(("%.2f%%" % hit) if hit is not None else "**不在前30**")
        print("| " + " | ".join(row) + " |")
    print()
    print("> 注：「不在前30」不等于「不在该指数」，只是权重较低未进前 30。")
    print()

    out = ROOT / "reports" / "index_overlap.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({k: [{"code": c, "name": n, "weight": w} for c, n, w in v]
                               for k, v in data.items()}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("已写入 " + str(out))


if __name__ == "__main__":
    main()
