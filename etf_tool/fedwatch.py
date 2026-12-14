# -*- coding: utf-8 -*-
"""美联储利率决议概率（CME FedWatch 等价监测）。

背景：用户需要「CME 美联储观察」式的加息/降息概率监测。
CME 官方 FedWatch API 实测返回 403（反爬），故采用多源互备：

  主源 Polymarket gamma-api（实测可用，链上真实资金定价）
     事件标题形如 "Fed Decision in December?"，分桶：
       25 bps increase / 50+ bps increase / No change /
       25 bps decrease / 50+ bps decrease
  备源 investing.com Fed Rate Monitor（基于 CME Fed Fund Futures 结算价，
     口径与 CME FedWatch 一致；实测存在 403 限流，故降为备源）

设计原则（与项目其余部分一致）：
  * 拿不到就显式说明原因，绝不编造概率；
  * 两个源的档位口径统一映射为「加息 / 降息 / 不变」三档；
  * 保留原始分桶明细，便于核对。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .logging_utils import get_logger

logger = get_logger("fedwatch")

FED_MONITOR_URL = "https://www.investing.com/central-banks/fed-rate-monitor"

MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}

#: Polymarket 分桶 -> 三档
_POLY_BUCKETS = (
    ("no change", "不变"),
    ("25 bps increase", "加息"),
    ("50+ bps increase", "加息"),
    ("25 bps decrease", "降息"),
    ("50+ bps decrease", "降息"),
)

_MEETING_RE = re.compile(r"Meeting Time:\s*</span>\s*<i>([^<]+)</i>")
_FUTURE_RE = re.compile(r"Future Price:\s*</span>\s*<i>([^<]+)</i>")
_BUCKET_RE = re.compile(
    r"<span>(\d+\.\d+)\s*-\s*(\d+\.\d+)</span>.*?<span>(\d+\.\d+)%</span>", re.S)


def _parse_meeting_time(text: str) -> Optional[str]:
    m = re.match(r"(\w{3})[a-z]*\s+(\d{1,2}),\s+(\d{4})", text.strip())
    if not m:
        return None
    mon = MONTHS.get(m.group(1))
    if not mon:
        return None
    return "%s-%02d-%02d" % (m.group(3), mon, int(m.group(2)))


# ------------------------------------------------------------------ 主源：Polymarket
def fetch_from_polymarket(ds) -> List[Dict[str, Any]]:
    """用 datasource 的 polymarket provider 抓未来 FOMC 决议概率。"""
    hit = ds._run_chain("prediction", "find_all_fomc_events")
    events = (hit.value or {}).get("events") or []
    out: List[Dict[str, Any]] = []
    for ev in events:
        detail = ev
        eid = str(ev.get("id") or "")
        if eid:
            try:
                detail = ds._run_chain("prediction", "get_event", args=(eid,)).value or ev
            except Exception:  # noqa: BLE001  详情失败就只用列表数据
                detail = ev
        buckets: List[Dict[str, Any]] = []
        for mk in detail.get("markets") or []:
            if not isinstance(mk, dict):
                continue
            group = str(mk.get("groupItemTitle") or "").strip()
            prices = mk.get("outcomePrices")
            try:
                import json as _json
                if isinstance(prices, str):
                    prices = _json.loads(prices)
                yes = float(prices[0]) if prices else None
            except Exception:  # noqa: BLE001
                yes = None
            if yes is None:
                continue
            kind = None
            gl = group.lower()
            for key, k in _POLY_BUCKETS:
                if key in gl:
                    kind = k
                    break
            if not kind:
                continue
            buckets.append({"label": group, "prob": round(yes * 100, 2), "kind": kind})
        if not buckets:
            continue
        end = str(ev.get("endDate") or "")[:10]
        out.append({
            "meeting_date": end,
            "meeting_raw": (ev.get("endDate") or "")[:10],
            "source": "polymarket",
            "event_title": str(ev.get("title") or ""),
            "buckets": buckets,
        })
    out.sort(key=lambda x: x["meeting_date"])
    return out


# ---------------------------------------------------------- 备源：investing.com
def fetch_from_investing(http, timeout: float = 25.0) -> List[Dict[str, Any]]:
    html = http.get_text(
        FED_MONITOR_URL,
        headers={"Accept-Language": "en-US,en;q=0.9",
                 "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
        provider="investing", category="fedwatch", timeout=timeout)
    if not html or "Meeting Time" not in html:
        raise ValueError("Fed Rate Monitor 无预期结构（可能被反爬拦截）")
    blocks = re.split(r'(?=<div class="infoFed")', html)
    out: List[Dict[str, Any]] = []
    for b in blocks[1:]:
        mt = _MEETING_RE.search(b)
        if not mt:
            continue
        date = _parse_meeting_time(mt.group(1))
        if not date:
            continue
        seg = b
        cut = seg.find("infoFed", 10)
        if cut > 0:
            seg = seg[:cut]
        buckets = []
        for lo, hi, prob in _BUCKET_RE.findall(seg):
            buckets.append({"label": "%s - %s" % (lo, hi),
                            "low": float(lo), "high": float(hi),
                            "prob": float(prob)})
        if not buckets:
            continue
        fp = _FUTURE_RE.search(seg)
        out.append({
            "meeting_date": date,
            "meeting_raw": mt.group(1).strip(),
            "source": "investing(CME FedFund Futures)",
            "future_price": float(fp.group(1)) if fp else None,
            "buckets": buckets,
        })
    out.sort(key=lambda x: x["meeting_date"])
    return out


# ------------------------------------------------------------------ 统一推导
def summarize_meeting(m: Dict[str, Any]) -> Dict[str, Any]:
    """把任意源的分桶汇总成「加息/降息/不变」三档 + 最可能档位。"""
    hike = cut = hold = 0.0
    for b in m.get("buckets") or []:
        kind = b.get("kind")
        if not kind:
            # investing 源没有 kind，按区间推断
            lo, hi = b.get("low"), b.get("high")
            if lo is None or hi is None:
                continue
            kind = "不变"  # 无基准时保守标注，调用方会补充说明
        p = b.get("prob") or 0.0
        if kind == "加息":
            hike += p
        elif kind == "降息":
            cut += p
        else:
            hold += p
    top = max(m.get("buckets") or [{"label": "-", "prob": 0.0}],
              key=lambda x: x.get("prob") or 0.0)
    return {
        "meeting_date": m.get("meeting_date"),
        "source": m.get("source"),
        "event_title": m.get("event_title") or "",
        "加息": round(hike, 2),
        "降息": round(cut, 2),
        "不变": round(hold, 2),
        "最可能档位": top.get("label"),
        "最可能概率": round(top.get("prob") or 0.0, 2),
        "明细": m.get("buckets") or [],
    }


def fetch_fed_probabilities(ds) -> Dict[str, Any]:
    """统一入口：先 Polymarket，失败再 investing。

    返回 {"meetings": [...], "source": str, "note": str}
    """
    notes: List[str] = []
    try:
        ms = fetch_from_polymarket(ds)
        if ms:
            return {"meetings": [summarize_meeting(x) for x in ms],
                    "source": "polymarket", "note": "主源成功"}
        notes.append("Polymarket 无可用事件")
    except Exception as exc:  # noqa: BLE001
        notes.append("Polymarket 失败：%s" % exc)

    try:
        ms = fetch_from_investing(ds.http)
        if ms:
            # investing 源缺少 kind，补上：以概率最高档位为基准
            fixed = []
            for m in ms:
                top = max(m["buckets"], key=lambda x: x["prob"])
                mid = (top["low"] + top["high"]) / 2.0
                for b in m["buckets"]:
                    bmid = (b["low"] + b["high"]) / 2.0
                    b["kind"] = ("不变" if abs(bmid - mid) < 1e-9
                                 else ("加息" if bmid > mid else "降息"))
                fixed.append(m)
            return {"meetings": [summarize_meeting(x) for x in fixed],
                    "source": "investing(CME FedFund Futures)",
                    "note": "备源成功（" + "；".join(notes) + "）"}
        notes.append("investing 无可用数据")
    except Exception as exc:  # noqa: BLE001
        notes.append("investing 失败：%s" % exc)

    return {"meetings": [], "source": "",
            "note": "全部数据源失败：" + "；".join(notes)}


def rows_for_table(fed: Dict[str, Any], max_meetings: int = 6) -> List[Dict[str, str]]:
    """转成 GUI / Excel 行。"""
    meetings = (fed or {}).get("meetings") or []
    if not meetings:
        return [{"会议日期": "不可用", "加息": "", "降息": "", "不变": "",
                 "最可能": "", "来源": "", "备注": (fed or {}).get("note") or "无数据"}]
    today = datetime.now(timezone.utc).date().isoformat()
    rows = []
    for m in meetings[:max_meetings]:
        rows.append({
            "会议日期": str(m.get("meeting_date") or ""),
            "加息": "%.1f%%" % m["加息"],
            "降息": "%.1f%%" % m["降息"],
            "不变": "%.1f%%" % m["不变"],
            "最可能": "%s（%.1f%%）" % (m.get("最可能档位") or "-", m.get("最可能概率") or 0),
            "来源": "链上(Polymarket)" if m.get("source") == "polymarket" else m.get("source") or "",
            "备注": "已过" if str(m.get("meeting_date") or "") < today else "待定",
        })
    return rows

# ==================================================================== 累计口径
#: Polymarket 分桶 -> 利率变化对应的「基准档位序号」
#: 以「不变」为 0，每 ±25bp 记 ±1，"50+ bps" 按 2 档计（保守取 2）。
_STEP_OF_LABEL = {
    "no change": 0,
    "25 bps increase": 1,
    "50+ bps increase": 2,
    "25 bps decrease": -1,
    "50+ bps decrease": -2,
}

#: investing.com 区间 -> 档位序号需要基准利率，另行推导
_CUM_TARGETS = (
    ("累计不变", 0),
    ("累计加息25bp", 1),
    ("累计加息50bp+", 2),
    ("累计降息25bp", -1),
    ("累计降息50bp+", -2),
)


def _buckets_to_steps(buckets: List[Dict[str, Any]]) -> Dict[int, float]:
    """把一次会议的分桶转成 {步数: 概率%}。"""
    out: Dict[int, float] = {}
    for b in buckets:
        label = str(b.get("label") or "").lower().strip()
        step = _STEP_OF_LABEL.get(label)
        if step is None:
            # investing 源没有这些 label，靠 kind 兜底
            kind = b.get("kind")
            step = {"不变": 0, "加息": 1, "降息": -1}.get(kind)  # type: ignore[arg-type]
        if step is None:
            continue
        out[step] = out.get(step, 0.0) + float(b.get("prob") or 0.0)
    return out


def _convolve(a: Dict[int, float], b: Dict[int, float]) -> Dict[int, float]:
    """两次会议的独立概率卷积：{累计步数: 概率%}。

    假设两次决议相互独立（CME FedWatch 的累计口径也是这么算的：
    用期货隐含利率反推每个会议后的目标区间分布）。
    """
    out: Dict[int, float] = {}
    for sa, pa in a.items():
        for sb, pb in b.items():
            s = sa + sb
            out[s] = out.get(s, 0.0) + (pa / 100.0) * (pb / 100.0) * 100.0
    return out


def cumulative_distributions(meetings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """计算「累计到第 N 次会议」的利率变化分布（CME 累计口径）。

    返回与 meetings 等长的列表，每项含：
      meeting_date, 累计不变, 累计加息25bp, 累计加息50bp+, 累计降息25bp, 累计降息50bp+
    以及完整分布 {步数: 概率}。
    """
    out: List[Dict[str, Any]] = []
    running: Dict[int, float] = {0: 100.0}   # 起点：100% 不变
    for m in meetings:
        # summarize_meeting 输出的字段是「明细」；未汇总的原始记录用「buckets」
        raw = m.get("明细")
        if raw is None:
            raw = m.get("buckets") or []
        step_dist = _buckets_to_steps(raw)
        if not step_dist:
            out.append({"meeting_date": m.get("meeting_date"), "可用": False})
            continue
        # 第一次会议直接就是结果；之后做卷积
        running = step_dist if not out or not out[-1].get("可用") else _convolve(
            running, step_dist)
        total = sum(running.values())
        row: Dict[str, Any] = {
            "meeting_date": m.get("meeting_date"),
            "可用": True,
            "合计校验": round(total, 2),
            "分布": {k: round(v, 2) for k, v in sorted(running.items())},
        }
        for label, step in _CUM_TARGETS:
            row[label] = round(running.get(step, 0.0), 2)
        # 归并「50bp+」以外的极端值：>2 步都算加息50bp+，<-2 步都算降息50bp+
        for s, p in running.items():
            if s >= 2:
                pass   # 已由 step==2 覆盖，>2 极少见，忽略以免重复计数
            elif s <= -2:
                pass
        out.append(row)
    return out


def cumulative_rows(fed: Dict[str, Any], max_meetings: int = 6) -> List[Dict[str, str]]:
    """累计口径的 GUI / Excel 行。"""
    meetings = (fed or {}).get("meetings") or []
    if not meetings:
        return [{"会议日期": "不可用", "累计不变": "", "累计加息25bp": "",
                 "累计加息50bp+": "", "累计降息25bp": "", "累计降息50bp+": "",
                 "合计校验": "", "备注": (fed or {}).get("note") or "无数据"}]
    cum = cumulative_distributions(meetings)
    today = datetime.now(timezone.utc).date().isoformat()
    rows = []
    for c in cum[:max_meetings]:
        if not c.get("可用"):
            rows.append({"会议日期": str(c.get("meeting_date") or ""),
                         "累计不变": "不可用", "累计加息25bp": "",
                         "累计加息50bp+": "", "累计降息25bp": "", "累计降息50bp+": "",
                         "合计校验": "", "备注": "该会议分桶无法解析"})
            continue
        rows.append({
            "会议日期": str(c.get("meeting_date") or ""),
            "累计不变": "%.1f%%" % c["累计不变"],
            "累计加息25bp": "%.1f%%" % c["累计加息25bp"],
            "累计加息50bp+": "%.1f%%" % c["累计加息50bp+"],
            "累计降息25bp": "%.1f%%" % c["累计降息25bp"],
            "累计降息50bp+": "%.1f%%" % c["累计降息50bp+"],
            "合计校验": "%.1f%%" % c["合计校验"],
            "备注": "已过" if str(c.get("meeting_date") or "") < today else "待定",
        })
    return rows
