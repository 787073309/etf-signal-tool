# -*- coding: utf-8 -*-
"""每日择时提醒：红利低波 / 纳指 / 标普500 / 黄金 的「好价格」区间提醒。

规则来自实测（见 reports/timing_rules.md）：
  * 红利低波 512890：距 250 日高点回撤 8~15% 是历史最佳区间（持60日胜率 100%），
    回撤 3~8% 一般，创新高追买胜率仅 46%。
  * 纳指 513100：回撤 8~15% 胜率 96%，>15% 胜率 100%，回撤越深赔率越好。
  * 标普500 513650：同纳指逻辑（QDII 同源），回撤 8% 以上分批。
  * 黄金 518880：**反向** —— 回撤 15~30% 时买入胜率仅 20%（会继续跌），
    贴近高点（回撤<3%）胜率 91%。黄金是趋势资产，不抄底，跌破年线才减。

只做提醒，不下单；仅供研究参考，不构成投资建议。
数据源：腾讯 fqkline 日线（前复权），标准库实现，不依赖第三方包。
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE, "state_timing.json")
LOG_PATH = os.path.join(BASE, "timing.log")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126 Safari/537.36")

#: 监控标的与规则
WATCH = [
    {"code": "512890", "symbol": "sh512890", "name": "红利低波ETF华泰柏瑞", "kind": "mean_revert",
     "buy_dd": (0.08, 0.15), "warn_dd": (0.03, 0.08),
     "note": "回撤8-15%历史胜率100%；创新高追买胜率仅46%"},
    {"code": "513100", "symbol": "sh513100", "name": "纳指ETF国泰", "kind": "mean_revert",
     "buy_dd": (0.08, 0.99), "warn_dd": (0.03, 0.08),
     "note": "回撤8-15%胜率96%，>15%胜率100%；回撤越深赔率越好"},
    {"code": "513650", "symbol": "sh513650", "name": "标普500ETF南方", "kind": "mean_revert",
     "buy_dd": (0.08, 0.99), "warn_dd": (0.03, 0.08),
     "note": "同纳指逻辑，回撤8%以上分批"},
    {"code": "518880", "symbol": "sh518880", "name": "黄金ETF华安", "kind": "trend",
     "buy_dd": None, "warn_dd": None,
     "note": "趋势资产：贴近高点(回撤<3%)胜率91%；回撤>15%抄底胜率仅20%，不要抄底"},
]

LOOKBACK = 250          # 250 日高点
MA_YEAR = 250           # 年线
FETCH_BARS = 800

#: 推送时点（本地时间）。每个时点独立去重，互不影响。
#: pre_open  : 开盘前看隔夜/昨日收盘位置，给当天操作留时间
#: post_close: 收盘后看当日最终位置（A股 15:00 收盘）
SLOTS = [
    {"key": "pre_open", "label": "盘前", "at": "09:00",
     "desc": "开盘前速览：按昨日收盘价判断，给今天留出操作时间"},
    {"key": "post_close", "label": "收盘后", "at": "15:10",
     "desc": "收盘后复盘：按今日收盘价判断，为明天做准备"},
]


def log(msg):
    line = "[%s] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _http_get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def fetch_daily(symbol, bars=FETCH_BARS):
    """腾讯前复权日线 -> [(date, close)]；失败返回 []。"""
    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq"
           % (urllib.parse.quote(symbol), bars))
    raw = _http_get(url)
    if not raw.strip().startswith("{"):
        raise RuntimeError("非JSON响应: %s" % raw[:80])
    data = (json.loads(raw).get("data") or {}).get(symbol) or {}
    key = "qfqday" if "qfqday" in data else ("day" if "day" in data else None)
    if not key:
        raise RuntimeError("无K线字段: %s" % list(data.keys())[:5])
    out = []
    for row in data[key]:
        try:
            out.append((row[0], float(row[2])))
        except Exception:
            continue
    return out

def sma(vals, n):
    out = [None] * len(vals)
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def analyze(item):
    """计算单个标的的择时状态。返回 dict；取数失败时 ok=False。"""
    rows = fetch_daily(item["symbol"])
    if len(rows) < 60:
        return {"ok": False, "code": item["code"], "name": item["name"],
                "error": "K线不足（%d 根）" % len(rows)}
    dates = [r[0] for r in rows]
    closes = [r[1] for r in rows]
    last = closes[-1]
    window = closes[-LOOKBACK:] if len(closes) >= LOOKBACK else closes
    high = max(window)
    dd = last / high - 1.0 if high else None
    ma = sma(closes, MA_YEAR)
    ma_year = ma[-1] if ma and ma[-1] else None
    above_year = (last >= ma_year) if ma_year else None
    ma20 = sma(closes, 20)
    ma20_up = (ma20[-1] is not None and ma20[-2] is not None and ma20[-1] > ma20[-2]) \
        if len(ma20) >= 2 else None

    status, level, advice = "未知", 0, ""
    kind = item["kind"]
    if kind == "mean_revert":
        lo, hi = item["buy_dd"]
        wlo, whi = item["warn_dd"]
        if dd is None:
            status = "数据不足"
        elif lo <= abs(dd) <= hi:
            status = "★买入区间"
            level = 2
            advice = "已回撤 %.1f%%，落在历史最佳区间（%s）" % (abs(dd) * 100, item["note"])
        elif wlo <= abs(dd) <= whi:
            status = "观察"
            level = 1
            advice = "已回撤 %.1f%%，接近但未到最佳区间，可小仓试探" % (abs(dd) * 100)
        elif abs(dd) < wlo:
            status = "偏高"
            level = 0
            advice = "距高点仅 %.1f%%，历史此位置买入胜率偏低，建议等待" % (abs(dd) * 100)
        else:
            status = "深跌"
            level = 2
            advice = "已回撤 %.1f%%，超过常规区间，注意是否基本面变化" % (abs(dd) * 100)
    else:  # trend（黄金）
        if dd is None:
            status = "数据不足"
        elif abs(dd) <= 0.03 and above_year:
            status = "★顺势持有"
            level = 2
            advice = "贴近高点且站上年线，趋势健康（历史此位置胜率91%）"
        elif above_year:
            status = "持有"
            level = 1
            advice = "站上年线，可持有；回撤 %.1f%%" % (abs(dd) * 100)
        elif abs(dd) > 0.15:
            status = "⚠勿抄底"
            level = 0
            advice = "跌破年线且回撤 %.1f%%，历史上抄底胜率仅20%%，不要接" % (abs(dd) * 100)
        else:
            status = "观察"
            level = 0
            advice = "跌破年线，趋势转弱，建议减仓观望"

    return {"ok": True, "code": item["code"], "name": item["name"], "kind": kind,
            "date": dates[-1], "price": last, "high250": high, "drawdown": dd,
            "ma250": ma_year, "above_year": above_year, "ma20_up": ma20_up,
            "status": status, "level": level, "advice": advice,
            "rule_note": item["note"]}


def load_state():
    """状态按「日期 + 时点」分别记录，保证一天两个时点各推一次。"""
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                st = json.load(f)
            st.setdefault("slots", {})
            return st
        except Exception:
            pass
    return {"slots": {}}


def slot_state(st, date_str, slot_key):
    """取某个时点在某天的记录；不存在返回空 dict。"""
    return (st.get("slots") or {}).get("%s|%s" % (date_str, slot_key), {})


def mark_slot(st, date_str, slot_key, signature):
    st.setdefault("slots", {})["%s|%s" % (date_str, slot_key)] = {
        "signature": signature,
        "pushed_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    # 只保留最近 30 天的记录，避免文件无限增长
    keys = sorted(st["slots"].keys())
    for k in keys[:-60]:
        st["slots"].pop(k, None)


def save_state(st):
    try:
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log("保存状态失败: %s" % e)


def _send_serverchan(key, title, content):
    data = urllib.parse.urlencode({"title": title, "desp": content}).encode("utf-8")
    req = urllib.request.Request(
        "https://sctapi.ftqq.com/%s.send" % key, data=data,
        headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")[:200]


def load_sendkey():
    """复用 naiyuanwai_daily/config.json 里的 Server酱 key；缺失返回空串。"""
    p = os.path.join(BASE, "..", "naiyuanwai_daily", "config.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        ch = cfg.get("channels", {}).get("serverchan", {})
        if ch.get("enabled") and ch.get("key"):
            return ch["key"]
    except Exception:
        pass
    return ""


def build_report(results, today, slot=None):
    """生成纯文本报告（用于推送与日志）。slot 为 SLOTS 中的一项或 None。"""
    head = "【ETF择时提醒】%s" % today
    if slot:
        head += " %s（%s）" % (slot["label"], slot["at"])
    lines = [head, ""]
    if slot:
        lines.append("说明：%s" % slot["desc"])
        lines.append("")
    ok = [r for r in results if r.get("ok")]
    bad = [r for r in results if not r.get("ok")]
    # 按 level 降序
    for r in sorted(ok, key=lambda x: -x["level"]):
        dd = "%.1f%%" % (abs(r["drawdown"]) * 100) if r["drawdown"] is not None else "—"
        lines.append("%s %s（%s）" % (r["status"], r["name"], r["code"]))
        lines.append("  价格 %.3f ｜ 距250日高点回撤 %s ｜ 年线 %s" % (
            r["price"], dd, ("上方" if r["above_year"] else "下方")
            if r["above_year"] is not None else "—"))
        lines.append("  %s" % r["advice"])
        lines.append("")
    for r in bad:
        lines.append("⚠ %s（%s）取数失败：%s" % (r["name"], r["code"], r.get("error", "")))
    lines.append("——")
    lines.append("规则来自历史统计（近3年日线，牛市样本），不构成投资建议。")
    lines.append("数据源：腾讯前复权日线；仅供研究参考。")
    return "\n".join(lines)


def pick_slot(argv):
    """从命令行解析时点：--slot pre_open / --slot post_close；缺省按当前时间就近选。

    时点只影响标题与去重粒度，不影响任何计算口径（都用最新可得收盘价）。
    """
    if "--slot" in argv:
        i = argv.index("--slot")
        if i + 1 >= len(argv):
            raise SystemExit("--slot 后面要跟时点，可选：%s"
                             % [s["key"] for s in SLOTS])
        key = argv[i + 1]
        for s in SLOTS:
            if s["key"] == key:
                return s
        raise SystemExit("未知时点 %r，可选：%s" % (key, [s["key"] for s in SLOTS]))
    # 未指定时按当前时间取「已过的最晚时点」，早于第一个时点则用第一个
    now = datetime.datetime.now().strftime("%H:%M")
    chosen = SLOTS[0]
    for s in SLOTS:
        if now >= s["at"]:
            chosen = s
    return chosen


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--list-slots" in argv:
        for s in SLOTS:
            print("%-10s %s  %s" % (s["key"], s["at"], s["desc"]))
        return 0
    dry = "--dry-run" in argv
    force = "--force" in argv
    slot = pick_slot(argv)

    log("开始择时检查（时点=%s, dry_run=%s, force=%s）" % (slot["label"], dry, force))
    results = []
    for item in WATCH:
        try:
            r = analyze(item)
        except Exception as e:
            r = {"ok": False, "code": item["code"], "name": item["name"],
                 "error": "%s: %s" % (type(e).__name__, str(e)[:80])}
        results.append(r)
        log("  %s %s -> %s" % (item["code"], item["name"],
                               r.get("status", r.get("error", "?"))))

    ok = [r for r in results if r.get("ok")]
    if not ok:
        log("全部标的取数失败，不推送（避免发空消息）")
        return 2

    today = datetime.date.today().isoformat()
    report = build_report(results, today, slot)
    st = load_state()

    # 签名 = 各标的状态组合
    signature = "|".join("%s:%s" % (r["code"], r["status"]) for r in ok)
    prev = slot_state(st, today, slot["key"])
    # 去重粒度是「日期 + 时点」：盘前推过不影响收盘后再推一次。
    # 同一天同一时点内，只有状态完全没变才跳过（避免重复点击/重试刷屏）。
    if not force and prev.get("signature") == signature:
        log("%s %s 状态未变化且已推送过，跳过" % (today, slot["label"]))
        print(report)
        return 0

    hot = [r for r in ok if r["level"] >= 2]
    title = "ETF择时 %s %s" % (today, slot["label"])
    if hot:
        title += " ★" + "、".join(r["code"] for r in hot[:3])

    if dry:
        log("dry-run：不发送，仅打印")
        print(report)
        return 0

    key = load_sendkey()
    if not key:
        log("未找到 Server酱 key（naiyuanwai_daily/config.json），仅打印不推送")
        print(report)
        return 3

    try:
        status, body = _send_serverchan(key, title, report)
        log("推送 status=%s body=%s" % (status, body))
        if status == 200:
            mark_slot(st, today, slot["key"], signature)
            save_state(st)
            return 0
        return 1
    except Exception as e:
        log("推送失败: %s: %s" % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
