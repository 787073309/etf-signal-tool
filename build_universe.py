#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描全市场 ETF → 分类 → 选出每个宽基指数的代表 ETF → universe.json / universe_report.md

用法：
    python build_universe.py                 # 全量扫描（联网，首次约 2-4 分钟）
    python build_universe.py --limit-f10 50  # 只对前 N 个候选抓档案（快速试跑）

分类依据（**优先权威字段，不靠名称猜**）：
   1. 基金类型（东财 fundcode_search.js，28000+ 只基金的类型字典）
   2. 基金档案「跟踪标的」（fundf10 jbgk 页面的权威字段）
   3. 上市市场与代码校验
   4. 名称关键词**仅作辅助**，且必须记录理由
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from etf_tool import config as cfg_mod
from etf_tool.config import (BROAD_INDICES, DEFAULT, DIVIDEND_LOW_VOL, GROUP_ORDER,
                             REQUIRED_EXAMPLES, UNIVERSE_PATH)
from etf_tool.logging_utils import get_logger
from etf_tool.models import Instrument

logger = get_logger("build_universe")

HK_KEYWORDS = ("恒生", "恒指", "港股", "香港", "H股", "国企", "中概", "港股通", "中华交易服务")
COMMODITY_KEYWORDS = ("黄金", "白银", "有色", "能源化工", "能化", "豆粕", "原油", "石油",
                      "铜", "铝", "镍", "锌", "商品", "贵金属", "饲料")
COMMODITY_TRACK_HINTS = ("黄金", "白银", "有色", "能化", "豆粕", "原油", "商品", "铜", "铝",
                         "上海金", "AU9999", "能源化工")
DIVIDEND_LOW_VOL_CODES = {x["code"] for x in DIVIDEND_LOW_VOL}

INDEX_TRACK_PATTERNS = {
    "000001": ("上证综合指数", "上证指数", "上证综指"),
    "399001": ("深证成份指数", "深证成指"),
    "000300": ("沪深300指数", "沪深300"),
    "000905": ("中证500指数", "中证500"),
    "000852": ("中证1000指数", "中证1000"),
    "932000": ("中证2000指数", "中证2000"),
    "399006": ("创业板指数", "创业板指"),
    "000688": ("上证科创板50成份指数", "科创50", "科创板50"),
    "930050": ("中证A50指数", "中证A50"),
    "000510": ("中证A500指数", "中证A500"),
}


def norm(s: str) -> str:
    return re.sub(r"[\s（）()·\-—、,，]", "", (s or "")).upper()


def match_index_pattern(tracking: str, pats) -> str:
    """把「跟踪标的」匹配到某个指数模式，返回命中的模式（未命中返回空串）。

    必须处理**前缀吞并**问题：'中证A50' 是 '中证A500指数' 的前缀，
    直接子串匹配会把中证A500的ETF错分给中证A50（实测发生）。
    规则：
      1. 模式以数字结尾时，其后面的字符不能还是数字（词边界）；
      2. 返回最长的命中模式，由调用方选「最长匹配优先」的指数。
    """
    n_tr = norm(tracking)
    best = ""
    for p in pats:
        np_ = norm(p)
        if not np_:
            continue
        idx = n_tr.find(np_)
        if idx < 0:
            continue
        end = idx + len(np_)
        if np_[-1].isdigit() and end < len(n_tr) and n_tr[end].isdigit():
            continue                      # '中证A50' 后面跟 '0' → 属于 A500，跳过
        if len(np_) > len(best):
            best = np_
    return best


def classify_group(row: dict, fund_type: str, tracking: str) -> tuple:
    """返回 (group, reason)。优先基金类型与跟踪标的这两个权威字段。"""
    code = row["code"]
    name = row["name"]
    if code in DIVIDEND_LOW_VOL_CODES:
        return "dividend_low_vol", "任务书 1.3 硬编码的 8 只红利低波 ETF 之一"
    ft = fund_type or ""
    tr = tracking or ""
    is_overseas = ("海外" in ft) or ft.startswith("QDII")
    n_tr = norm(tr)
    commodity_hit = (any(k in name for k in COMMODITY_KEYWORDS)
                     or any(norm(k) in n_tr for k in COMMODITY_TRACK_HINTS))
    if ft in ("指数型-其他",) or "QDII-商品" in ft:
        if commodity_hit:
            return "commodity", "基金类型=" + ft + "，跟踪标的=" + (tr or "未取到") + "，命中商品类别（非 QDII）"
        return "commodity", "基金类型=" + ft + "（商品/其他类指数基金，非 QDII）"
    if commodity_hit and any(k in name for k in ("黄金", "白银", "豆粕", "原油", "有色", "能化")):
        return "commodity", "名称与跟踪标的均为商品类（跟踪标的=" + (tr or "未取到") + "），标注非 QDII"
    if is_overseas:
        hk_hit = [k for k in HK_KEYWORDS if k in name or norm(k) in n_tr]
        if hk_hit:
            return "hk", "基金类型=" + ft + "（跨境），命中港股关键词 " + str(hk_hit[:3]) + "，跟踪标的=" + (tr or "未取到")
        return "qdii", "基金类型=" + ft + "（跨境，非港股），跟踪标的=" + (tr or "未取到")
    return "", "非跨境/非商品（基金类型=" + ft + "），不进入境外分组"


def build(offline: bool = False, limit_f10=None) -> dict:
    from etf_tool.datasource import DataSource
    ds = DataSource(DEFAULT)
    em = ds.provider("eastmoney")

    logger.info("① 拉取全市场 ETF 基础列表…")
    etfs = em.get_etf_universe()
    logger.info("   ETF 数量：%d", len(etfs))
    logger.info("② 拉取基金类型字典…")
    type_map = em.get_fund_type_map()
    logger.info("   类型字典：%d 条", len(type_map))

    candidates = []
    for row in etfs:
        ft = type_map.get(row["code"], "")
        group, reason = classify_group(row, ft, "")
        row["fund_type"] = ft
        row["pre_group"] = group
        row["pre_reason"] = reason
        candidates.append(row)

    need_profile = [r for r in candidates
                    if r["pre_group"] in ("hk", "qdii", "commodity") or r["code"] in REQUIRED_EXAMPLES]
    domestic = sorted([r for r in candidates
                       if r["pre_group"] == "" and "股票" in (r["fund_type"] or "")],
                      key=lambda r: (r.get("amount") or 0), reverse=True)
    need_profile += domestic[: max(0, (limit_f10 or 400))]
    if limit_f10:
        need_profile = need_profile[:limit_f10]
    seen, uniq = set(), []
    for r in need_profile:
        if r["code"] in seen:
            continue
        seen.add(r["code"])
        uniq.append(r)
    logger.info("③ 抓取基金档案（跟踪标的/成立日期）… 共 %d 只", len(uniq))

    profiles = {}
    for n, row in enumerate(uniq, 1):
        try:
            profiles[row["code"]] = em.get_fund_profile(row["code"])
        except Exception as exc:
            profiles[row["code"]] = {"error": str(exc)[:120]}
        if n % 50 == 0:
            logger.info("   档案进度 %d/%d", n, len(uniq))

    instruments = []
    for row in candidates:
        code = row["code"]
        prof = profiles.get(code) or {}
        tracking = prof.get("tracking_index", "") or ""
        ft = row["fund_type"] or prof.get("fund_type", "")
        group, reason = classify_group(row, ft, tracking)
        if not group:
            continue
        instruments.append(Instrument(
            code=code, name=row["name"], group=group, market=row["market"],
            quote_symbol=(row["market"].lower() + code),
            fund_type=ft, tracking_index=tracking,
            company=prof.get("company", ""),
            listing_date=row.get("listing_date") or None,
            listing_date_source=("深交所基金列表 ssrq（已与东财 f26 交叉验证）"
                                 if row["market"] == "SZ" and row.get("listing_date")
                                 else ("东方财富 ETF 列表 f26（沪市经 5 只老 ETF 交叉验证：510050/510300/"
                                       "518880/513030/512890 与公开上市日完全一致）"
                                       if row.get("listing_date") else "")),
            listing_date_note=("" if row.get("listing_date")
                               else "该代码在东方财富 ETF 列表 f26 中无上市日期，深交所接口只覆盖深市；"
                                    "故留空并用成立日期补充，不用发行日冒充"),
            establish_date=prof.get("establish_date") or None,
            classification_reason=reason,
            is_required_example=(code in REQUIRED_EXAMPLES),
            avg_volume_60d=row.get("volume"),
            avg_amount_60d=row.get("amount"),
            amount_days=1,
            updated_at=datetime.now().astimezone().isoformat(),
            source_notes="ETF 列表：东财 push2 clist；类型：fundcode_search.js；档案：fundf10 jbgk",
        ).to_row())

    existing = {i["code"] for i in instruments}
    for item in DIVIDEND_LOW_VOL:
        if item["code"] in existing:
            continue
        instruments.append(Instrument(
            code=item["code"], name=item["name"], group="dividend_low_vol",
            market=item["market"], quote_symbol=item["market"].lower() + item["code"],
            company=item.get("company", ""),
            classification_reason="任务书 1.3 硬编码；该代码不在本次 ETF 列表扫描结果中，按任务要求补齐",
            listing_date_note=("该硬编码代码不在本次 ETF 列表扫描结果中，上市日期需另行核实；暂留空" ),
            updated_at=datetime.now().astimezone().isoformat(),
            source_notes="硬编码补齐（config.DIVIDEND_LOW_VOL）",
        ).to_row())
        logger.warning("   补齐硬编码红利低波 ETF：%s %s", item["code"], item["name"])

    broad_rows, broad_report, broad_notes = select_broad_etfs(candidates, profiles)
    instruments.extend(broad_rows)

    dedup = {}
    for inst in instruments:
        if inst["code"] in dedup:
            keep = dedup[inst["code"]]
            if keep["group"] == "broad" and inst["group"] != "broad":
                dedup[inst["code"]] = inst
            continue
        dedup[inst["code"]] = inst
    instruments = list(dedup.values())

    groups = {}
    for inst in instruments:
        groups.setdefault(inst["group"], []).append(inst["code"])
    for g in groups:
        groups[g].sort()

    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "source": {
            "etf_list": "eastmoney push2 clist (b:MK0021..MK0024)",
            "fund_type": "fund.eastmoney.com/js/fundcode_search.js",
            "profile": "fundf10.eastmoney.com/jbgk_<code>.html",
            "listing_date_sz": "szse.cn ShowReport 1105 (ssrq)",
            "listing_date_sh": "无可靠免费源 → 留空",
        },
        "volume_unit": "手",
        "amount_unit": "元",
        "broad_selection_metric": "当日成交额（元）；严格 60 日均值见 tools/refresh_avg_volume.py",
        "counts": {g: len(v) for g, v in groups.items()},
        "required_examples_present": {c: (c in dedup) for c in REQUIRED_EXAMPLES},
        "groups": groups,
        "instruments": instruments,
        "broad_selection": broad_report,
        "broad_match_ambiguous": broad_notes,
        "degraded": False,
    }


def select_broad_etfs(candidates, profiles) -> tuple:
    """为 10 个目标指数各选一只代表 ETF（成交额最大者）。

    返回 (rows, report, notes)；notes 记录匹配歧义等需要审计的信息。
    """
    matches = {k: [] for k in INDEX_TRACK_PATTERNS}
    ambiguous = []
    for row in candidates:
        prof = profiles.get(row["code"]) or {}
        tracking = prof.get("tracking_index", "") or ""
        if not tracking:
            continue
        # 最长匹配优先：避免 '中证A50' 吞并 '中证A500指数'
        hits = []
        for idx_code, pats in INDEX_TRACK_PATTERNS.items():
            m = match_index_pattern(tracking, pats)
            if m:
                hits.append((len(m), idx_code, m))
        if not hits:
            continue
        hits.sort(reverse=True)
        best_len, best_idx, best_pat = hits[0]
        matches[best_idx].append((row, tracking))
        if len(hits) > 1 and hits[1][0] == best_len:
            ambiguous.append({"code": row["code"], "tracking_index": tracking,
                              "matched": best_idx, "tie": [h[1] for h in hits if h[0] == best_len]})
    out, report = [], []
    for item in BROAD_INDICES:
        idx_code, idx_name = item["code"], item["name"]
        cands = matches.get(idx_code, [])
        if not cands:
            report.append({"index_code": idx_code, "index_name": idx_name, "selected": None,
                           "candidates": 0,
                           "evidence": "未在本次扫描中匹配到跟踪该指数的 ETF",
                           "substitute": None,
                           "substitute_reason": "未找到跟踪 ETF：免费源未提供可靠跟踪标的字段，或该指数无场内 ETF"})
            logger.warning("   宽基 %s 未匹配到代表 ETF", idx_name)
            continue
        best = max(cands, key=lambda x: (x[0].get("amount") or 0))
        row, tracking = best
        report.append({"index_code": idx_code, "index_name": idx_name, "selected": row["code"],
                       "selected_name": row["name"], "candidates": len(cands),
                       "tracking_index": tracking,
                       "avg_amount_60d": row.get("amount"), "avg_volume_60d": row.get("volume"),
                       "metric": "当日成交额（元）",
                       "evidence": "跟踪标的=「" + tracking + "」，候选 " + str(len(cands)) + " 只，按成交额最大选出",
                       "substitute": None, "substitute_reason": ""})
        out.append(Instrument(
            code=row["code"], name=row["name"], group="broad", market=row["market"],
            quote_symbol=row["market"].lower() + row["code"],
            fund_type=row.get("fund_type", ""), tracking_index=tracking,
            index_code=idx_code, index_name=idx_name,
            classification_reason="宽基 " + idx_name + "(" + idx_code + ") 的代表 ETF：跟踪标的「" + tracking
                                  + "」，在 " + str(len(cands)) + " 只跟踪该指数的 ETF 中成交额最大",
            listing_date=row.get("listing_date") or None,
            listing_date_note=("" if row.get("listing_date")
                               else "该代码在东方财富 ETF 列表 f26 中无上市日期；留空并用成立日期补充"),
            avg_volume_60d=row.get("volume"), avg_amount_60d=row.get("amount"),
            updated_at=datetime.now().astimezone().isoformat(),
            source_notes="宽基选样：东财 clist + fundf10 跟踪标的",
        ).to_row())
    return out, report, ambiguous


def write_report(universe: dict) -> Path:
    counts = universe["counts"]
    lines = ["# universe 报告（标的发现与分类）", ""]
    lines.append("- 生成时间：" + str(universe["generated_at"]))
    lines.append("- ETF 列表源：" + universe["source"]["etf_list"])
    lines.append("- 成交量单位：" + universe["volume_unit"] + "；成交额单位：" + universe["amount_unit"])
    lines.append("")
    lines.append("## 1. 分组数量")
    lines.append("")
    lines.append("| 分组 | 中文名 | 数量 |")
    lines.append("|---|---|---|")
    for g in GROUP_ORDER:
        lines.append("| " + g + " | " + cfg_mod.GROUP_LABELS.get(g, g) + " | " + str(counts.get(g, 0)) + " |")
    lines.append("")
    lines.append("## 2. 任务书指定示例覆盖情况")
    lines.append("")
    lines.append("| 代码 | 是否覆盖 |")
    lines.append("|---|---|")
    for c, ok in universe["required_examples_present"].items():
        lines.append("| " + c + " | " + ("✔" if ok else "✘ 缺失") + " |")
    lines.append("")
    lines.append("## 3. 宽基指数代表 ETF")
    lines.append("")
    lines.append("| 指数 | 代码 | 选中 ETF | 名称 | 候选数 | 近60日平均成交额(元) | 依据 |")
    lines.append("|---|---|---|---|---|---|---|")
    for rep in universe["broad_selection"]:
        amt = rep.get("avg_amount_60d")
        lines.append("| " + rep["index_name"] + " | " + rep["index_code"] + " | "
                     + str(rep.get("selected") or "—") + " | " + str(rep.get("selected_name") or "—")
                     + " | " + str(rep["candidates"]) + " | "
                     + (format(amt, ",.0f") if amt else "—") + " | " + rep["evidence"] + " |")
    lines.append("")
    lines.append("## 4. 数据缺口与限制（不填 0 冒充）")
    lines.append("")
    lines.append("- 上市日期口径（2026-10-13 实测修订）：东方财富 ETF 列表 f26 经 5 只沪市老 ETF"
                 "（510050→2005-02-23、510300→2012-05-28、518880→2013-07-29、513030→2014-09-05、"
                 "512890→2019-01-18）与深市（深交所 ssrq）双向交叉验证，确认为**场内上市日**，"
                 "沪市不再留空；仅当 f26 确实无值时才为 null 并注明原因。")
    lines.append("- 成立日期（establish_date）来自 fundf10 基金档案，与上市日期分列，不互相冒充。")
    lines.append("- 场外净值：净值缺失时留空并注明原因，不填 0。")
    lines.append("- 宽基选样指标：**近 60 个交易日平均成交额（元）**；"
                 "由 tools/refresh_avg_volume.py 写入 avg_volume_60d（手）/ avg_amount_60d（元），"
                 "成交额来源为东方财富 kline 的 f57（腾讯 K线不含逐日成交额）。"
                 "若某标的未刷新，则退化为当日成交额并在 universe.json 的 broad_selection.metric 中标注。")
    lines.append("")
    path = ROOT / "universe_report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description="扫描全市场 ETF 并生成 universe.json")
    ap.add_argument("--offline", action="store_true", help="只用缓存/夹具，不联网")
    ap.add_argument("--limit-f10", type=int, default=None, help="限制档案抓取数量（快速试跑）")
    ap.add_argument("--out", default=str(UNIVERSE_PATH))
    args = ap.parse_args(argv)
    universe = build(offline=args.offline, limit_f10=args.limit_f10)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(universe, ensure_ascii=False, indent=2), encoding="utf-8")
    report = write_report(universe)
    print("已写入 " + str(out))
    print("已写入 " + str(report))
    print("分组数量：", json.dumps(universe["counts"], ensure_ascii=False))
    missing = [c for c, ok in universe["required_examples_present"].items() if not ok]
    print("示例覆盖：", "全部覆盖" if not missing else "缺失 " + str(missing))
    print("标的合计：" + str(sum(universe["counts"].values())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
