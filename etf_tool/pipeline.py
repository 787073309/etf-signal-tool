# -*- coding: utf-8 -*-
"""编排层：把 universe.json + datasource + 三个信号引擎组装成 PanelResult。

这是 GUI / main / Excel 导出的**唯一入口**（见 docs/api-contract.md 3.5）。

设计要点
* 单个标的失败绝不中断整体：失败写进 panel.errors / PanelResult.failures。
* 每步都做数据不足与异常分类，保证“数据不足”与“真的出错”可区分。
* 所有计算携带 as_of；信号 available_at = 该周期收盘时刻（无未来函数）。
"""
from __future__ import annotations

import json
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import config as cfg_mod
from .config import AppConfig, DEFAULT, GROUP_ORDER, UNIVERSE_PATH
from .errors import DataInsufficientError, EtfToolError
from .indicators import sma
from .logging_utils import get_logger
from .models import Bar, Instrument, Quote, SignalResult, STATUS_INSUFFICIENT, insufficient
from .panel import InstrumentPanel, PanelResult

logger = get_logger("pipeline")

ProgressFn = Callable[[Dict[str, Any]], None]
CancelFn = Callable[[], bool]


def _noop_progress(_: Dict[str, Any]) -> None:
    return None


class Pipeline:
    def __init__(self, cfg: Optional[AppConfig] = None, universe_path: Optional[Path] = None,
                 datasource=None):
        self.cfg = cfg or DEFAULT
        self.universe_path = Path(universe_path) if universe_path else UNIVERSE_PATH
        self._ds = datasource
        self._universe: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------ 数据源
    @property
    def ds(self):
        if self._ds is None:
            from .datasource import DataSource
            self._ds = DataSource(self.cfg)
        return self._ds

    # ------------------------------------------------------------ 标的宇宙
    def load_universe(self) -> Dict[str, Any]:
        if self._universe is not None:
            return self._universe
        if self.universe_path.exists():
            raw = json.loads(self.universe_path.read_text(encoding="utf-8"))
            self._universe = raw
            return raw
        # 退化模式：universe.json 尚未生成时，用 config 里的硬编码清单，
        # 保证工具可用，并在 warnings 中明确说明（不假装扫描过全市场）。
        instruments: List[Dict[str, Any]] = []
        for item in cfg_mod.DIVIDEND_LOW_VOL:
            instruments.append(Instrument(
                code=item["code"], name=item["name"], group="dividend_low_vol",
                market=item["market"], quote_symbol=_sym(item["code"], item["market"]),
                company=item.get("company", ""),
                classification_reason="config 硬编码（任务 1.3 指定 8 只）").to_row())
        self._universe = {
            "generated_at": None,
            "degraded": True,
            "degraded_reason": "universe.json 不存在，使用 config 硬编码清单（未扫描全市场）",
            "instruments": instruments,
            "groups": {"dividend_low_vol": [i["code"] for i in instruments]},
        }
        return self._universe

    def group_names(self) -> List[str]:
        uni = self.load_universe()
        present = set(uni.get("groups", {}).keys())
        return [g for g in GROUP_ORDER if g in present] + [g for g in ("index",) if g in present]

    def instruments(self, groups: Optional[tuple] = None,
                    codes: Optional[List[str]] = None) -> List[Instrument]:
        rows = self.load_universe().get("instruments", [])
        out = [Instrument.from_row(r) for r in rows]
        if codes is not None:
            wanted = set(codes)
            return [i for i in out if i.code in wanted]
        if groups is not None:
            wanted = set(groups)
            return [i for i in out if i.group in wanted]
        return out

    # ------------------------------------------------------------ 主流程
    def run(self, *, groups: Optional[tuple] = None, codes: Optional[List[str]] = None,
            include_index: bool = True, include_macro: bool = True,
            include_prediction: bool = True,
            progress: Optional[ProgressFn] = None, cancel: Optional[CancelFn] = None,
            force: bool = False) -> PanelResult:
        progress = progress or _noop_progress
        started = time.perf_counter()
        result = PanelResult(generated_at=datetime.now().astimezone().isoformat())
        uni = self.load_universe()
        if uni.get("degraded"):
            result.warnings.append(uni.get("degraded_reason", "universe.json 缺失，已退化"))
        result.warnings.append(cfg_mod.DISCLAIMER)

        targets = self.instruments(groups=groups, codes=codes)
        if include_index:
            from .index_tracker import index_instruments
            targets = list(targets) + index_instruments()
        total = len(targets)
        progress({"stage": "panels", "done": 0, "total": total, "label": "准备更新", "message": ""})

        for n, inst in enumerate(targets, 1):
            if cancel is not None and cancel():
                result.warnings.append(f"用户取消：已完成 {n - 1}/{total} 个标的")
                progress({"stage": "cancelled", "done": n - 1, "total": total,
                          "label": inst.code, "message": "用户取消"})
                break
            progress({"stage": "panels", "done": n - 1, "total": total,
                      "label": f"{inst.name}({inst.code})", "message": "取值与计算中"})
            panel = self.build_panel(inst, force=force)
            result.panels[inst.code] = panel
            result.groups.setdefault(inst.group, []).append(inst.code)
            if not panel.ok:
                result.failures.append({"code": inst.code, "name": inst.name,
                                        "group": inst.group, "errors": panel.errors})
            progress({"stage": "panels", "done": n, "total": total,
                      "label": f"{inst.name}({inst.code})",
                      "message": "完成" if panel.ok else f"失败：{_first_error(panel)}"})

        if include_macro:
            progress({"stage": "macro", "done": total, "total": total, "label": "宏观参考", "message": ""})
            try:
                result.macro = self.ds.get_macro()
            except Exception as exc:  # noqa: BLE001 - 宏观失败不应影响标的
                result.macro = {"errors": [_err_dict(exc)], "generated_at": None}
                result.warnings.append(f"宏观数据失败：{exc}")
        if include_prediction:
            progress({"stage": "prediction", "done": total, "total": total, "label": "预测市场", "message": ""})
            try:
                result.prediction = self.ds.get_prediction()
            except Exception as exc:  # noqa: BLE001
                result.prediction = {"errors": [_err_dict(exc)], "note": f"预测市场获取失败：{exc}"}
                result.warnings.append(f"预测市场失败：{exc}")
            # 截图快照：可访问则保存，不可用则明确写明原因（禁止伪造图片）
            shot = result.prediction.get("screenshot") or {}
            if not shot.get("available"):
                progress({"stage": "prediction", "done": total, "total": total,
                          "label": "Polymarket 截图", "message": "尝试截图"})
                try:
                    from .polymarket import capture_snapshot
                    cap = capture_snapshot()
                    result.prediction["screenshot"] = cap
                    if not cap.get("available"):
                        result.warnings.append("Polymarket 截图不可用：" + str(cap.get("note", "")))
                except Exception as exc:  # noqa: BLE001
                    result.prediction["screenshot"] = {
                        "available": False, "path": None,
                        "note": f"截图不可用：{type(exc).__name__}: {str(exc)[:160]}"}
                    result.warnings.append("Polymarket 截图失败：" + str(exc)[:120])

        try:
            result.source_summary = self.ds.status_summary()
        except Exception:
            result.source_summary = {}
        # 每次更新后落盘 source_status.json（验收项 9 要求可直接查看逐源状态）
        try:
            from .config import SOURCE_STATUS_PATH
            import json as _json
            if isinstance(result.source_summary, dict) and "rows" in result.source_summary:
                SOURCE_STATUS_PATH.write_text(
                    _json.dumps({"generated_at": result.generated_at,
                                 **result.source_summary}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 - 状态落盘失败不影响结果
            result.warnings.append(f"数据源状态落盘失败：{exc}")
        result.elapsed_seconds = time.perf_counter() - started
        progress({"stage": "done", "done": total, "total": total, "label": "全部完成",
                  "message": f"耗时 {result.elapsed_seconds:.1f}s"})
        return result

    # ------------------------------------------------------------ 单标的
    def build_panel(self, instrument: Instrument, *, bars: Optional[List[Bar]] = None,
                    force: bool = False) -> InstrumentPanel:
        inst = instrument
        panel = InstrumentPanel(code=inst.code, name=inst.name, group=inst.group,
                                market=inst.market, quote_symbol=inst.quote_symbol,
                                listing_date=inst.listing_date, establish_date=inst.establish_date,
                                listing_date_note=inst.listing_date_note,
                                is_index=(inst.group == "index"),
                                index_code=inst.index_code, index_name=inst.index_name,
                                substitute_of=inst.substitute_of,
                                substitute_reason=inst.substitute_reason,
                                avg_volume_60d=inst.avg_volume_60d, avg_amount_60d=inst.avg_amount_60d)
        symbol = inst.quote_symbol or _sym(inst.code, inst.market)
        panel.quote_symbol = symbol

        # 1) 行情
        quote: Optional[Quote] = None
        try:
            quote = self.ds.get_quote(symbol)
            panel.last_price = quote.price
            panel.change_pct = quote.change_pct
            panel.volume_today = quote.volume
            panel.high, panel.low = quote.high, quote.low
            panel.data_time = quote.at.isoformat() if quote.at else None
            panel.quote_source = quote.source
            panel.sources_used.append(f"quote:{quote.source}")
            if quote.stale:
                panel.notes.append(f"行情可能陈旧：{quote.note}")
            if quote.note:
                panel.notes.append(quote.note)
        except Exception as exc:  # noqa: BLE001
            panel.add_error(exc)
            panel.notes.append(f"实时行情不可用：{exc}")

        # 2) 日线 / 周线
        daily: List[Bar] = []
        weekly: List[Bar] = []
        try:
            daily = bars if bars is not None else self.ds.get_daily_bars(
                symbol, bars=self.cfg.data.kline_bars, force=force)
            panel.kline_source = "daily"
            panel.sources_used.append(f"kline:{len(daily)}")
        except Exception as exc:  # noqa: BLE001
            panel.add_error(exc)
            panel.notes.append(f"日线不可用：{exc}")
        try:
            weekly = self.ds.get_weekly_bars(symbol, bars=400, force=force)
        except Exception as exc:  # noqa: BLE001
            panel.add_error(exc)
            panel.notes.append(f"周线不可用：{exc}")

        # 3) 近 60 日均量（若 universe 未提供）
        if daily and panel.avg_volume_60d is None:
            window = daily[-60:]
            vols = [b.volume for b in window if b.volume]
            if vols:
                panel.avg_volume_60d = sum(vols) / len(vols)
            amounts = [b.amount for b in window if b.amount]
            if amounts:
                panel.avg_amount_60d = sum(amounts) / len(amounts)

        # 4) 指标与信号
        required = max(self.cfg.trend.min_bars, self.cfg.trend.year_days + self.cfg.trend.year_slope_days)
        if len(daily) >= required:
            closes = [b.close for b in daily]
            panel.ma20 = sma(closes, self.cfg.trend.short_days)[-1]
            panel.ma250 = sma(closes, self.cfg.trend.year_days)[-1]
        as_of = daily[-1].at if daily else datetime.now().astimezone()

        try:
            from .signals.trend import compute_trend_signals
            panel.trend = compute_trend_signals(daily, as_of, self.cfg.trend) if daily else {
                k: insufficient(k, "state", "没有日线数据") for k in
                ("bull", "bear", "strong", "weak", "good_buy", "good_sell")}
        except Exception as exc:  # noqa: BLE001
            panel.add_error(exc)

        try:
            from .signals.macd_divergence import compute_macd_snapshot, detect_divergence
            if daily:
                snap = compute_macd_snapshot(daily, "daily", self.cfg.macd, as_of)
                panel.dif, panel.dea = snap.get("dif"), snap.get("dea")
                panel.macd_daily = detect_divergence(daily, "daily", self.cfg.macd, as_of)
            if weekly:
                panel.macd_weekly = detect_divergence(weekly, "weekly", self.cfg.macd, as_of)
        except Exception as exc:  # noqa: BLE001
            panel.add_error(exc)

        try:
            from .signals.chan import compute_chan_signals
            if daily:
                bull = panel.trend.get("bull")
                market_bull = None if bull is None or bull.triggered is None else bool(bull.triggered)
                panel.chan = compute_chan_signals(
                    daily, as_of, self.cfg.chan, market_bull=market_bull,
                    listing_date=inst.listing_date)
        except Exception as exc:  # noqa: BLE001
            panel.add_error(exc)

        # 5) 基金档案 / 净值（指数不需要）
        if inst.group != "index" and not inst.code.startswith(("000", "399", "930", "932")):
            try:
                profile = self.ds.get_fund_profile(inst.code)
                if profile.name and not panel.name:
                    panel.name = profile.name
                if profile.establish_date and not panel.establish_date:
                    panel.establish_date = profile.establish_date
                if profile.listing_date and not panel.listing_date:
                    panel.listing_date = profile.listing_date
                if not panel.listing_date_note:
                    panel.listing_date_note = profile.listing_date_note
                panel.nav = profile.nav
                panel.nav_date = profile.nav_date
                panel.nav_note = profile.nav_note
                if profile.source:
                    panel.sources_used.append(f"profile:{profile.source}")
            except Exception as exc:  # noqa: BLE001
                panel.notes.append(f"基金档案不可用：{exc}")
            if panel.nav is None:
                try:
                    nav, nav_date, nav_note = self.ds.get_nav(inst.code)
                    panel.nav, panel.nav_date, panel.nav_note = nav, nav_date, nav_note
                except Exception as exc:  # noqa: BLE001
                    panel.nav_note = f"场外净值不可用：{exc}"
            if panel.nav and panel.last_price:
                panel.premium_rate = panel.last_price / panel.nav - 1.0
                panel.premium_note = "折溢价=场内价/场外净值-1"
                if panel.nav_date and panel.data_time:
                    if panel.nav_date < panel.data_time[:10]:
                        panel.premium_note += "；场外净值与场内行情可能非同步"
            else:
                panel.premium_note = panel.nav_note or "场外净值缺失，无法计算折溢价"

        panel.ok = panel.ok and bool(daily) and len(daily) >= required
        if not panel.ok and not panel.errors:
            panel.notes.append(f"数据不足：需要至少 {required} 根日K（当前 {len(daily)} 根）")
        return panel


def _sym(code: str, market: str) -> str:
    if not market:
        return code
    m = market.upper()
    if m in ("SH", "SZ"):
        return m.lower() + code
    return market + code


def _first_error(panel: InstrumentPanel) -> str:
    if panel.errors:
        return str(panel.errors[0].get("message", ""))[:80]
    return "；".join(panel.notes)[:80] if panel.notes else "未知原因"


def _err_dict(exc: BaseException) -> Dict[str, Any]:
    if hasattr(exc, "to_dict"):
        return exc.to_dict()
    return {"kind": "error", "message": str(exc), "type": type(exc).__name__}
