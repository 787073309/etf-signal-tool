#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 universe.json 中每个标的的 avg_volume_60d / avg_amount_60d 刷新为真实 60 日均值。

背景：build_universe.py 只用 ETF 列表接口的**当日**成交额作为选样指标
（universe_report.md 已如实标注）。本脚本拉取每只标的的日K，计算严格的
「近 60 个交易日平均成交量（手）」与「近 60 个交易日平均成交额（元）」，
并把口径写回 universe.json，使验收项 1 的“60 日均量报告”成立。

用法：
    python tools/refresh_avg_volume.py                # 只刷新宽基 + 红利低波（快）
    python tools/refresh_avg_volume.py --all          # 刷新全部标的
    python tools/refresh_avg_volume.py --limit 20
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from etf_tool.config import DEFAULT, UNIVERSE_PATH
from etf_tool.logging_utils import get_logger

logger = get_logger("refresh_avg_volume")
WINDOW = 60


def refresh(universe_path: Path, only_groups=None, limit=None, workers: int = 8) -> dict:
    from concurrent.futures import ThreadPoolExecutor
    from etf_tool.datasource import DataSource

    data = json.loads(universe_path.read_text(encoding="utf-8"))
    instruments = data.get("instruments", [])
    targets = [i for i in instruments if (only_groups is None or i.get("group") in only_groups)]
    if limit:
        targets = targets[:limit]
    logger.info("刷新 %d 个标的的 60 日均量/均额…", len(targets))

    ds = DataSource(DEFAULT)

    def one(inst):
        symbol = inst.get("quote_symbol") or (inst.get("market", "").lower() + inst["code"])
        try:
            bars = ds.get_daily_bars(symbol, bars=200)
        except Exception as exc:
            return inst["code"], {"error": str(exc)[:160]}
        window = bars[-WINDOW:]
        vols = [b.volume for b in window if b.volume is not None]
        out = {"days": len(window)}
        out["avg_volume_60d"] = (sum(vols) / len(vols)) if vols else None
        # 成交额：主源（腾讯K线）不提供逐日成交额，回落到东财 kline 的 f57 字段。
        # 拿不到就留 None（不填 0 冒充）。
        amts = [b.amount for b in window if b.amount is not None]
        if amts:
            out["avg_amount_60d"] = sum(amts) / len(amts)
            out["amount_source"] = "primary"
        else:
            out["avg_amount_60d"] = None
            out["amount_source"] = ""
            try:
                em = ds.provider("eastmoney")
                em_bars = em.get_daily_bars(symbol, bars=200)
            except Exception as exc:
                em_bars = []
                out["amount_error"] = str(exc)[:120]
            em_window = em_bars[-WINDOW:]
            em_amts = [b.amount for b in em_window if b.amount is not None]
            if len(em_amts) >= min(20, len(em_window)) and em_amts:
                out["avg_amount_60d"] = sum(em_amts) / len(em_amts)
                out["amount_source"] = "eastmoney kline (f57=成交额, 元)"
        if window:
            out["window_start"] = window[0].date_str
            out["window_end"] = window[-1].date_str
        return inst["code"], out

    results = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, (code, res) in enumerate(pool.map(one, targets), 1):
            results[code] = res
            if n % 25 == 0:
                logger.info("  进度 %d/%d", n, len(targets))

    by_code = {i["code"]: i for i in instruments}
    for code, res in results.items():
        inst = by_code.get(code)
        if inst is None or "error" in res:
            continue
        inst["avg_volume_60d"] = res.get("avg_volume_60d")
        inst["avg_amount_60d"] = res.get("avg_amount_60d")
        inst["amount_days"] = res.get("days")
        inst["volume_window"] = "近%d个交易日（%s ~ %s）" % (
            res.get("days", 0), res.get("window_start", "?"), res.get("window_end", "?"))
        if res.get("amount_source"):
            inst["amount_source"] = res["amount_source"]
        inst["updated_at"] = datetime.now().astimezone().isoformat()

    # 同步宽基选样报告里的数值，避免报告与 universe 不一致
    for rep in data.get("broad_selection") or []:
        inst = by_code.get(rep.get("selected") or "")
        if inst is not None:
            rep["avg_volume_60d"] = inst.get("avg_volume_60d")
            rep["avg_amount_60d"] = inst.get("avg_amount_60d")
            rep["metric"] = "近60个交易日平均成交额（元）"
            rep["amount_source"] = inst.get("amount_source", "")

    data["avg_volume_refreshed_at"] = datetime.now().astimezone().isoformat()
    data["volume_unit"] = "手"
    data["amount_unit"] = "元"
    data["broad_selection_metric"] = "近60个交易日平均成交额（元）"
    data["avg_volume_errors"] = {c: r["error"] for c, r in results.items() if "error" in r}
    universe_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    ok = sum(1 for r in results.values() if "error" not in r)
    print("已刷新 %s：成功 %d / 失败 %d" % (universe_path, ok, len(results) - ok))
    return data


def main(argv=None):
    ap = argparse.ArgumentParser(description="刷新 60 日均量与均额")
    ap.add_argument("--universe", default=str(UNIVERSE_PATH))
    ap.add_argument("--all", action="store_true", help="刷新全部标的（默认只刷 broad + dividend_low_vol）")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args(argv)
    groups = None if args.all else ("broad", "dividend_low_vol")
    refresh(Path(args.universe), only_groups=groups, limit=args.limit, workers=args.workers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
