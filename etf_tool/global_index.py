# -*- coding: utf-8 -*-
"""全球主要经济体指数与指数期货。

数据源（全部实测可用，2026-10-26 验证）：
  * tencent   : https://qt.gtimg.cn/q=usDJI,sh000001,hkHSI   （GBK）
  * eastmoney : https://push2.eastmoney.com/api/qt/stock/get?secid=100.N225 （点位 ×100）
  * sina_hf   : https://hq.sinajs.cn/list=hf_ES,hf_HSI         （外盘期货，GBK，需 Referer）
  * sina_int  : https://hq.sinajs.cn/list=int_nikkei,int_ftse  （国际指数，GBK）

设计原则（与项目其余部分一致）：
  * 单个指数失败不影响其它：失败项带 error，不编造数字；
  * 每个值都带 source 与数据时间；
  * 不可用的指数（法国 CAC40、巴西 IBOV）显式标注「暂缺」，不静默跳过。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .config import GLOBAL_INDICES
from .logging_utils import get_logger

logger = get_logger("global_index")

TENCENT_URL = "https://qt.gtimg.cn/q="
EM_URL = "https://push2.eastmoney.com/api/qt/stock/get"
SINA_HQ_URL = "https://hq.sinajs.cn/list="


def _parse_tencent(text: str) -> Dict[str, Dict[str, Any]]:
    """解析腾讯行情：v_usDJI="200~道琼斯~.DJI~价格~昨收~...";"""
    out: Dict[str, Dict[str, Any]] = {}
    for line in text.split(";"):
        line = line.strip()
        if not line or "v_" not in line:
            continue
        m = re.match(r'v_(\w+)="(.*)"', line)
        if not m:
            continue
        sym, body = m.group(1), m.group(2)
        if not body or "none_match" in body:
            continue
        p = body.split("~")
        if len(p) < 5:
            continue
        try:
            price = float(p[3])
        except (ValueError, IndexError):
            continue
        prev = None
        try:
            prev = float(p[4]) if p[4] else None
        except (ValueError, IndexError):
            pass
        out[sym] = {
            "name": p[1] if len(p) > 1 else sym,
            "price": price,
            "prev_close": prev,
            "at": p[30] if len(p) > 30 else "",
            "raw_time": p[30] if len(p) > 30 else "",
        }
    return out


def _parse_sina(text: str) -> Dict[str, List[str]]:
    """解析新浪 hq：var hq_str_hf_ES="价格,...";"""
    out: Dict[str, List[str]] = {}
    for line in text.split("\n"):
        m = re.match(r'var hq_str_(\w+)="(.*)";', line.strip())
        if not m:
            continue
        body = m.group(2)
        if not body.strip():
            continue
        out[m.group(1)] = body.split(",")
    return out


def fetch_global_indices(http, status=None) -> List[Dict[str, Any]]:
    """抓取全部全球指数/期货，返回行列表（每行含 error 字段表示失败）。"""
    rows: List[Dict[str, Any]] = []

    # 按 provider 分组批量请求（减少请求数）
    tencent_codes = [g["code"] for g in GLOBAL_INDICES if g["provider"] == "tencent"]
    sina_hf_codes = [g["code"] for g in GLOBAL_INDICES if g["provider"] == "sina_hf"]
    sina_int_codes = [g["code"] for g in GLOBAL_INDICES if g["provider"] == "sina_int"]
    em_items = [g for g in GLOBAL_INDICES if g["provider"] == "eastmoney"]

    tencent_data: Dict[str, Dict[str, Any]] = {}
    if tencent_codes:
        try:
            text = http.get_text(TENCENT_URL + ",".join(tencent_codes), encoding="gbk",
                                 provider="tencent", category="global_index")
            tencent_data = _parse_tencent(text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("腾讯全球指数失败: %s", exc)

    sina_data: Dict[str, List[str]] = {}
    if sina_hf_codes or sina_int_codes:
        try:
            codes = sina_hf_codes + sina_int_codes
            text = http.get_text(
                SINA_HQ_URL + ",".join(codes), encoding="gbk",
                headers={"Referer": "https://finance.sina.com.cn"},
                provider="sina", category="global_index")
            sina_data = _parse_sina(text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("新浪全球指数失败: %s", exc)

    em_cache: Dict[str, Optional[Dict[str, Any]]] = {}
    for item in em_items:
        try:
            payload = http.get_json(EM_URL, params={"secid": item["code"],
                                                    "fields": "f57,f58,f43,f170,f60,f86"},
                                    provider="eastmoney", category="global_index")
            data = payload.get("data") if isinstance(payload, dict) else None
            em_cache[item["code"]] = data if data else None
        except Exception:  # noqa: BLE001
            em_cache[item["code"]] = None

    # 组装
    for item in GLOBAL_INDICES:
        row: Dict[str, Any] = {
            "economy": item["economy"], "gdp_rank": item.get("gdp_rank"),
            "name": item["name"], "kind": item["kind"],
            "provider": item["provider"], "code": item["code"],
            "note": item.get("note", ""), "price": None, "change": None,
            "change_pct": None, "at": "", "source": "", "error": "",
        }
        prov = item["provider"]
        if not prov:
            row["error"] = item.get("note") or "无可用数据源"
            rows.append(row)
            continue

        if prov == "tencent":
            d = tencent_data.get(item["code"])
            if d:
                row["price"] = d["price"]
                if d["prev_close"]:
                    row["change"] = round(d["price"] - d["prev_close"], 4)
                    row["change_pct"] = round((d["price"] / d["prev_close"] - 1) * 100, 4)
                row["at"] = d["at"]
                row["source"] = "tencent"
            else:
                row["error"] = "腾讯未返回该代码"
        elif prov == "sina_hf":
            parts = sina_data.get(item["code"])
            if parts and len(parts) > 8:
                try:
                    row["price"] = float(parts[0])
                    prev = float(parts[8]) if parts[8] else None
                    if prev:
                        row["change"] = round(row["price"] - prev, 4)
                        row["change_pct"] = round((row["price"] / prev - 1) * 100, 4)
                    row["at"] = ("%s %s" % (parts[12], parts[6])) if len(parts) > 12 else ""
                    row["source"] = "sina:hf"
                except (ValueError, IndexError):
                    row["error"] = "新浪期货字段解析失败"
            else:
                row["error"] = "新浪未返回该期货代码"
        elif prov == "sina_int":
            # 新浪 int_ 格式：[名称, 最新价, 涨跌额, 涨跌幅%]
            # 实测样例：int_nikkei="日经指数,44946.64,-408.35,-0.90"
            parts = sina_data.get(item["code"])
            if parts and len(parts) >= 4:
                try:
                    row["price"] = float(parts[1])
                    row["change"] = round(float(parts[2]), 4) if parts[2] else None
                    row["change_pct"] = round(float(parts[3]), 4) if parts[3] else None
                    row["source"] = "sina:int"
                except (ValueError, IndexError):
                    row["error"] = "新浪国际指数字段解析失败"
            else:
                row["error"] = "新浪未返回该指数代码"
        elif prov == "eastmoney":
            data = em_cache.get(item["code"])
            if data and data.get("f43") is not None:
                try:
                    row["price"] = round(float(data["f43"]) / 100.0, 4)   # 东财点位 ×100
                    if data.get("f170") is not None:
                        row["change_pct"] = round(float(data["f170"]) / 100.0, 4)
                    if data.get("f169") is not None:
                        row["change"] = round(float(data["f169"]) / 100.0, 4)
                    if data.get("f86"):
                        row["at"] = datetime.fromtimestamp(int(data["f86"])).strftime("%Y-%m-%d %H:%M")
                    row["source"] = "eastmoney"
                except (ValueError, TypeError):
                    row["error"] = "东财字段解析失败"
            else:
                row["error"] = "东财未返回该 secid"
        rows.append(row)

    if status is not None:
        ok = sum(1 for r in rows if not r["error"])
        status.record("global_index", "mixed", ok > 0, 0.0, hit=ok > 0,
                      note="%d/%d 个指数成功" % (ok, len(rows)))
    return rows


def rows_to_table(rows: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """转成 GUI/Excel 可直接展示的字符串行。"""
    out = []
    for r in rows:
        if r["error"]:
            out.append({
                "经济体": r["economy"], "名称": r["name"],
                "类型": "指数" if r["kind"] == "index" else "期货",
                "最新": "不可用", "涨跌": "", "涨跌幅": "",
                "数据时间": "", "来源": "",
                "备注": r["error"],
            })
            continue
        out.append({
            "经济体": r["economy"], "名称": r["name"],
            "类型": "指数" if r["kind"] == "index" else "期货",
            "最新": "%.2f" % r["price"] if r["price"] is not None else "不可用",
            "涨跌": ("%+.2f" % r["change"]) if r["change"] is not None else "",
            "涨跌幅": ("%+.2f%%" % r["change_pct"]) if r["change_pct"] is not None else "",
            "数据时间": r["at"], "来源": r["source"],
            "备注": r["note"],
        })
    return out


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    ok = [r for r in rows if not r["error"]]
    return {"total": len(rows), "ok": len(ok), "failed": len(rows) - len(ok),
            "economies": len({r["economy"] for r in rows})}
