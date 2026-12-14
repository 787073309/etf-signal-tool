# -*- coding: utf-8 -*-
"""
naiyuanwai_score.py — 复现"奶员外"市场总体评分(4-9分)的**重建模型**。

重要声明:
  奶员外本人从未公开完整权重公式。本脚本依据其公开文章反推出的**框架**实现:
  1) 监控对象 = 9 个宽基指数(上证/深证/沪深300/中证500/中证1000/中证2000/创业板指/科创50/中证A50),
     不含中证A500(他明确只监控前9个)。
  2) 核心维度 = 各指数当前价 vs 20日均线的相对位置(乖离),这是他在文章里最常描述的判据(如"8个处于20日均线下方")。
  3) 叠加上 60日均线趋势方向(多头/空头排列)与"近期是否创新高"的动量计数。
  4) 合成为 4-9 分连续分: 4=短期超跌, 9=短期超涨; 6以下整体熊市, 8以上整体牛市。
  5) "阶段最强指数" = 近20日涨幅最高的指数(风格标签)。
  本脚本为独立可部署模块, 仅用标准库 + 免费行情(腾讯日K主源, 东财补中证2000/中证A50)。
  仅供研究参考, 不构成投资建议。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE_PATH = os.path.join(BASE, "naiyuanwai_score_cache.json")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"

# 9 个监控指数: 表示 (名称, 腾讯日K代码, 东财secid, 替代ETF代码, 替代说明, 数据源)
# 中证2000/中证A50 在腾讯/新浪均无指数代码; 东财K线接口对脚本IP频繁限流(503/"Remote end closed");
# 因此固定用它们的代表性ETF日线作代理(ETF与指数涨跌几乎一致), 明确标注替代关系, 不静默替换。
INDICES = [
    ("上证指数", "sh000001", None, None, "", "tencent"),
    ("深证成指", "sz399001", None, None, "", "tencent"),
    ("沪深300",  "sh000300", None, None, "", "tencent"),
    ("中证500",  "sh000905", None, None, "", "tencent"),
    ("中证1000", "sh000852", None, None, "", "tencent"),
    ("中证2000", None, "2.932000", "sz159532", "中证2000ETF(159532)日线近似", "etf_proxy"),
    ("创业板指", "sz399006", None, None, "", "tencent"),
    ("科创50",   "sh000688", None, None, "", "tencent"),
    ("中证A50",  None, "2.930050", "sh563080", "中证A50ETF(563080)日线近似", "etf_proxy"),
]

SCORE_MIN, SCORE_MAX = 4.0, 9.0


def fetch(url, referer=None, timeout=25, retries=3):
    last = ""
    for i in range(retries + 1):
        try:
            hdrs = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9",
                    "Accept": "application/json, text/plain, */*",
                    "Connection": "keep-alive"}
            if referer:
                hdrs["Referer"] = referer
            req = urllib.request.Request(url, headers=hdrs)
            resp = urllib.request.urlopen(req, timeout=timeout)
            return resp.read().decode("utf-8", "replace")
        except Exception as e:
            last = str(e)[:120]
            time.sleep(2.0 * (i + 1))
    raise RuntimeError(last)


def tencent_daily(code, bars=120):
    """返回 [(date, close, high, low)] 按日期升序。"""
    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq"
           % (code, bars))
    raw = fetch(url, referer="https://gu.qq.com/")
    j = json.loads(raw)
    node = (j.get("data") or {}).get(code) or {}
    rows = node.get("qfqday") or node.get("day") or []
    out = []
    for r in rows:
        if len(r) < 6:
            continue
        out.append((str(r[0]), float(r[2]), float(r[3]), float(r[4])))
    return out


def eastmoney_daily(secid, bars=120):
    """返回 [(date, close, high, low)] 按日期升序。失败时回退到磁盘缓存。"""
    params = {"secid": secid, "klt": "101", "fqt": "1", "lmt": str(bars),
              "end": "20500101", "fields1": "f1,f2,f3,f4,f5,f6",
              "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"}
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?" + urllib.parse.urlencode(params)
    try:
        raw = fetch(url, referer="https://quote.eastmoney.com/")
        j = json.loads(raw)
        klines = (j.get("data") or {}).get("klines") or []
        if klines:
            out = []
            for k in klines:
                p = k.split(",")
                if len(p) < 5:
                    continue
                # 东财字段: date,open,close,high,low,volume,amount,振幅,涨跌幅,涨跌额,换手
                out.append((p[0], float(p[2]), float(p[3]), float(p[4])))
            _em_cache_save(secid, out)
            return out
    except Exception as e:
        print("  [东财 %s 拉取失败, 尝试缓存: %s]" % (secid, str(e)[:80]), file=sys.stderr)
    cached = _em_cache_load(secid)
    if cached:
        print("  [东财 %s 使用磁盘缓存 %d 根]" % (secid, len(cached)), file=sys.stderr)
        return cached
    raise RuntimeError("东财K线获取失败(无缓存): %s" % secid)


def _em_cache_save(secid, rows):
    try:
        path = os.path.join(BASE, "_em_cache.json")
        data = {}
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        data[secid] = rows
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass


def _em_cache_load(secid):
    try:
        path = os.path.join(BASE, "_em_cache.json")
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        rows = data.get(secid)
        return rows if isinstance(rows, list) and rows else None
    except Exception:
        return None


def sma(values, n):
    """简单移动平均, 不足 n 根返回 None。"""
    out = [None] * len(values)
    for i in range(len(values)):
        if i + 1 >= n:
            out[i] = sum(values[i - n + 1:i + 1]) / n
    return out


def load_all():
    """拉取 9 个指数日线, 返回 {名称: {date[], close[], high[], ma20[], ma60[]}}。"""
    cache = {}
    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                cache = json.load(f)
        except Exception:
            cache = {}
    result = {}
    for name, tc_code, em_sec, etf_code, proxy_note, src in INDICES:
        rows = []
        used_proxy = False
        try:
            if src == "etf_proxy":
                rows = tencent_daily(etf_code)
                used_proxy = True
            elif tc_code:
                rows = tencent_daily(tc_code)
            elif em_sec:
                rows = eastmoney_daily(em_sec)
        except Exception as e:
            print("  [%s 拉取失败: %s]" % (name, e), file=sys.stderr)
            continue
        if not rows:
            print("  [%s 无数据]" % name, file=sys.stderr)
            continue
        if used_proxy and proxy_note:
            print("  [%s 使用替代源: %s]" % (name, proxy_note), file=sys.stderr)
        dates = [r[0] for r in rows]
        closes = [r[1] for r in rows]
        highs = [r[2] for r in rows]
        result[name] = {
            "dates": dates, "close": closes, "high": highs,
            "ma20": sma(closes, 20), "ma60": sma(closes, 60),
        }
    return result


def index_state(data, i):
    """单个指数在 i 时刻的状态: 返回 dict。"""
    c = data["close"][i]
    ma20 = data["ma20"][i]
    ma60 = data["ma60"][i]
    above20 = None if ma20 is None else (c >= ma20)
    above60 = None if ma60 is None else (c >= ma60)
    # 20日均线方向(用近5天ma20斜率)
    slope = None
    if i >= 5 and data["ma20"][i] is not None and data["ma20"][i - 5] is not None:
        slope = data["ma20"][i] - data["ma20"][i - 5]
    # 是否创近60日新高(收盘close同判, 避免单日高点噪声, 用近60日收盘最大值)
    lookback = 60
    hi_win = data["close"][max(0, i - lookback):i + 1]
    new_high = (c >= max(hi_win)) if hi_win else False
    return {"above20": above20, "above60": above60, "slope": slope, "new_high": new_high,
            "close": c, "ma20": ma20}


def compute_score(data_map):
    """基于最新一根K线计算 4-9 分 + 阶段最强指数。返回 dict。"""
    states = {}
    ret20 = {}
    for name, data in data_map.items():
        i = len(data["close"]) - 1
        if i < 60:
            continue
        states[name] = index_state(data, i)
        # 近20日涨幅
        c0 = data["close"][i]
        c20 = data["close"][i - 20]
        ret20[name] = (c0 / c20 - 1.0) if c20 else 0.0

    n = len(states)
    if n == 0:
        return None

    above20_cnt = sum(1 for s in states.values() if s["above20"])
    above60_cnt = sum(1 for s in states.values() if s["above60"])
    new_high_cnt = sum(1 for s in states.values() if s["new_high"])
    rising20_cnt = sum(1 for s in states.values() if s["slope"] is not None and s["slope"] > 0)

    # 基础分: 站上20日线的家数比例映射到 [4, 9] 的中间区间
    base = 4.0 + 5.0 * (above20_cnt / n)          # 0家->4, 9家->9
    # 60日线多头排列加分(整体趋势)
    base += 0.8 * (above60_cnt / n - 0.5)          # -0.4 .. +0.4
    # 创新高动量加分
    base += 0.5 * (new_high_cnt / n - 0.3)          # -0.15 .. +0.35
    # 20日线斜率(动量)微调
    base += 0.3 * (rising20_cnt / n - 0.5)          # -0.15 .. +0.15

    score = max(SCORE_MIN, min(SCORE_MAX, round(base, 1)))

    # 区间判定(完全对齐他文章里的定义)
    if score < 6.0:
        zone = "整体熊市"
    elif score >= 8.0:
        zone = "整体牛市"
    else:
        zone = "震荡区间"

    # 阶段最强指数: 近20日涨幅前2 (风格标签)
    ranked = sorted(ret20.items(), key=lambda x: -x[1])
    strongest = ranked[:2] if ranked else []

    return {
        "score": score, "zone": zone,
        "above20_cnt": above20_cnt, "n": n,
        "above60_cnt": above60_cnt, "new_high_cnt": new_high_cnt,
        "rising20_cnt": rising20_cnt,
        "ret20": {k: round(v * 100, 2) for k, v in ret20.items()},
        "strongest": [k for k, _ in strongest],
        "strongest_ret": {k: round(v * 100, 2) for k, v in strongest},
    }


def format_report(res, date_label=""):
    lines = []
    lines.append("市场总体评分：%.1f分，处于%s。" % (res["score"], res["zone"]))
    lines.append("评分区间4-9分。最低4分表明短期超跌，最高9分表明短期超涨；"
                 "6分以下整体熊市，8分以上整体牛市。")
    sj = res["strongest"]
    if sj:
        lines.append("阶段最强指数：%s。表明市场风格方向。" % "、".join(sj))
    else:
        lines.append("阶段最强指数：暂无。")
    lines.append("如果为“暂无”或者只有1个，短中线建议选择休息。")
    lines.append("")
    lines.append("[重建模型指标] 站上20日线 %d/%d | 站上60日线 %d/%d | 近60日新高 %d | 20日线向上 %d"
                 % (res["above20_cnt"], res["n"], res["above60_cnt"], res["n"],
                    res["new_high_cnt"], res["rising20_cnt"]))
    if res.get("strongest_ret"):
        lines.append("[近20日涨幅] " + ", ".join("%s %+.2f%%" % (k, v)
                                                for k, v in res["strongest_ret"].items()))
    return "\n".join(lines)


def main():
    as_json = "--json" in sys.argv
    print("拉取 9 个指数日线...")
    data_map = load_all()
    if len(data_map) < 9:
        print("\n警告: 仅拿到 %d/9 个指数(缺: %s)"
              % (len(data_map), [n for n, _, _, _, _, _ in INDICES if n not in data_map]))
    res = compute_score(data_map)
    if not res:
        print("无有效数据, 无法计算"); return
    # 日期标签
    dates0 = next(iter(data_map.values()))["dates"]
    date_label = dates0[-1] if dates0 else ""
    report = format_report(res, date_label)
    if as_json:
        out = {"date": date_label, "report": report, **res}
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print("\n===== 奶员外式评分(重建模型) @%s =====" % date_label)
        print(report)


if __name__ == "__main__":
    main()
