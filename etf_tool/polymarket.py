# -*- coding: utf-8 -*-
"""Polymarket 预测市场展示层 + 截图快照。

截图策略（任务 3 节 / 验收 9）：
* 优先尝试用已安装的 playwright 打开公开页面截图；
* 不可用时返回 available=False + note 说明原因，**绝不伪造图片**。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import DISCLAIMER, SNAPSHOT_DIR

SNAPSHOT_NAME = "polymarket_latest.png"

PROB_LABELS = {
    "no_change": "不变", "hike_25": "加息25bp", "hike_50plus": "加息50bp以上",
    "cut_25": "降息25bp", "cut_50plus": "降息50bp以上",
}


def build_prediction_panel(ds) -> Dict[str, Any]:
    data = ds.get_prediction()
    data["disclaimer"] = DISCLAIMER
    return data


def capture_snapshot(url: str = "https://polymarket.com/markets?_s=1",
                     out_path: Optional[Path] = None, timeout_ms: int = 30000) -> Dict[str, Any]:
    """无头浏览器截图；失败时明确返回不可用原因。"""
    out = Path(out_path) if out_path else (SNAPSHOT_DIR / SNAPSHOT_NAME)
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "path": None,
                "note": f"截图不可用：未安装 playwright（{type(exc).__name__}）"}
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 900})
                page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                page.screenshot(path=str(out), full_page=False)
            finally:
                browser.close()
        return {"available": True, "path": str(out), "note": f"截图时间 {datetime.now().astimezone().isoformat()}"}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "path": None,
                "note": f"截图不可用：{type(exc).__name__}: {str(exc)[:160]}"}


def probability_rows(prediction: Dict[str, Any]) -> List[Dict[str, Any]]:
    """GUI/Excel 表格行。概率缺失必须显示“不可用”，不得填 0。"""
    rows: List[Dict[str, Any]] = []
    prediction = prediction or {}
    probs = prediction.get("probabilities") or {}
    normalized = prediction.get("normalized") or {}
    rows.append({"项目": "事件", "内容": prediction.get("title") or "不可用",
                 "概率": "", "备注": prediction.get("note") or ""})
    rows.append({"项目": "截止时间", "内容": prediction.get("end_date") or "不可用",
                 "概率": "", "备注": ""})
    for key, label in PROB_LABELS.items():
        v = probs.get(key)
        rows.append({"项目": label, "内容": "",
                     "概率": "不可用" if v is None else f"{v * 100:.1f}%", "备注": ""})
    for key, label in (("加息", "加息"), ("降息", "降息"), ("不变", "不变")):
        v = normalized.get(key)
        rows.append({"项目": f"归一化-{label}", "内容": "",
                     "概率": "不可用" if v is None else f"{v * 100:.1f}%", "备注": ""})
    rows.append({"项目": "更新时间", "内容": prediction.get("updated_at") or "不可用",
                 "概率": "", "备注": ""})
    rows.append({"项目": "来源", "内容": prediction.get("source") or "不可用", "概率": "", "备注": ""})
    shot = prediction.get("screenshot") or {}
    rows.append({"项目": "截图快照",
                 "内容": shot.get("path") or "不可用",
                 "概率": "", "备注": shot.get("note") or "未尝试"})
    for err in prediction.get("errors") or []:
        rows.append({"项目": "错误", "内容": err.get("message", ""), "概率": "",
                     "备注": err.get("provider") or ""})
    return rows

#: 多决议时点的展示顺序（先近后远）
_MULTI_ORDER = ("no_change", "hike_25", "hike_50plus", "cut_25", "cut_50plus")


def _fmt_end(value: Any) -> str:
    """把 ISO 时间截到「YYYY-MM-DD HH:MM」，不可用返回「不可用」。"""
    if not value:
        return "不可用"
    text = str(value)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return text[:16]


def multi_event_rows(prediction: Dict[str, Any]) -> List[Dict[str, Any]]:
    """多决议时点表格行（12 月 / 次年 1 月等）。

    每个时点输出：事件名 + 截止时间 + 五档概率 + 三档归一化。
    概率缺失显示「不可用」，**绝不填 0**（项目硬约束）。
    """
    rows: List[Dict[str, Any]] = []
    prediction = prediction or {}
    events = prediction.get("multi_events") or []
    if not events:
        rows.append({"决议时点": "不可用", "事件": "未取到多个决议时点", "档位": "",
                     "概率": "不可用",
                     "备注": prediction.get("note") or "Polymarket 无返回"})
        return rows

    for ev in events:
        when = _fmt_end(ev.get("end_date"))
        title = str(ev.get("title") or "不可用")
        probs = ev.get("probabilities") or {}
        normalized = ev.get("normalized") or {}
        first = True
        for key in _MULTI_ORDER:
            v = probs.get(key)
            rows.append({
                "决议时点": when if first else "",
                "事件": title if first else "",
                "档位": PROB_LABELS.get(key, key),
                "概率": "不可用" if v is None else "%.1f%%" % (v * 100),
                "备注": "",
            })
            first = False
        for nkey in ("加息", "降息", "不变"):
            v = normalized.get(nkey)
            rows.append({"决议时点": "", "事件": "", "档位": "归一化-" + nkey,
                         "概率": "不可用" if v is None else "%.1f%%" % (v * 100),
                         "备注": ""})
        rows.append({"决议时点": "", "事件": "", "档位": "", "概率": "",
                     "备注": "event_id=%s" % (ev.get("event_id") or "不可用")})
    return rows
