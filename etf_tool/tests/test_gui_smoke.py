# -*- coding: utf-8 -*-
"""GUI 离线冒烟测试（TASK 验收 10 / 验收 5）。

覆盖：
* 真实尝试 tkinter.Tk()，无显示设备时 skip（不无条件跳过）；
* 页签顺序严格为 港股恒生 ETF → … → 数据源状态（指数页在红利低波之后、宏观之前）；
* 注入假 pipeline / 假 exporter：不联网、不写真 Excel；
* 更新走后台线程 + queue + root.after，主线程只做 Tk 更新；
* 状态栏包含 耗时 / 成功失败数 / 涨跌家数 / 失败原因 / 数据时间；
* 点列头排序、缺失值排最后、详情窗证据链。

运行：python run_tests.py gui
"""
from __future__ import annotations

import queue
import shutil
import threading
import time
import tkinter
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from etf_tool import gui as gui_mod
from etf_tool.config import DISCLAIMER, GROUP_LABELS, GROUP_ORDER
from etf_tool.models import STATUS_INSUFFICIENT, STATUS_OK, SignalResult, insufficient
from etf_tool.panel import InstrumentPanel, PanelResult

CN = timezone(timedelta(hours=8))
NOW = datetime(2026, 10, 13, 15, 0, tzinfo=CN)
DATA_TIME = NOW.isoformat()

TREND_KEYS = ("bull", "bear", "strong", "weak", "good_buy", "good_sell")
CHAN_KEYS = ("B1", "B2", "B3", "S1", "S2")

EXPECTED_TAB_LABELS = ["港股恒生 ETF", "跨境 QDII ETF", "商品 ETF", "红利低波 ETF", "宽基指数 ETF",
                       "指数跟踪", "全球指数期货", "宏观参考", "美联储观察", "预测市场",
                       "数据源状态"]


# =========================================================================== 夹具
def _signal(name, level="state", triggered=None, status=STATUS_OK, note="",
            evidence=None, trigger_date=None, invalid_date=None, confidence=None):
    return SignalResult(name=name, level=level, triggered=triggered, status=status, note=note,
                        evidence=dict(evidence or {}), trigger_date=trigger_date,
                        invalid_date=invalid_date, confidence=confidence)


def _divergence_event():
    return {
        "signal": "daily_bottom", "kind": "bottom",
        "pivot1_index": 10, "pivot1_date": "2026-08-01", "pivot1_price": 1.05, "pivot1_dif": -0.02,
        "pivot2_index": 40, "pivot2_date": "2026-09-01", "pivot2_price": 1.01, "pivot2_dif": -0.01,
        "confirm_index": 45, "confirm_date": "2026-09-08", "available_at": DATA_TIME,
        "trigger": "golden_cross", "bars_since_pivot2": 5,
        "invalid_index": 65, "invalid_date": "2026-10-05", "expired": False,
        "reason": "价格后低点更低且 DIF 后低点更高，等待 DIF/DEA 金叉确认", "timeframe": "daily",
    }


def _ok_panel(code, name, group, *, price, chg, market="SH"):
    panel = InstrumentPanel(code=code, name=name, group=group, market=market,
                            quote_symbol=market.lower() + code, ok=True)
    panel.last_price = price
    panel.change_pct = chg
    panel.volume_today = 123456.0
    panel.avg_volume_60d = 234567.0
    panel.nav = 1.20
    panel.nav_date = "2026-10-10"
    panel.premium_rate = price / 1.20 - 1.0
    panel.premium_note = "折溢价=场内价/场外净值-1"
    panel.ma20 = price * 0.99
    panel.ma250 = price * 0.95
    panel.dif = 0.0123
    panel.dea = 0.0101
    panel.data_time = DATA_TIME
    panel.quote_source = "tencent"
    panel.kline_source = "eastmoney"
    panel.sources_used = ["quote:tencent", "kline:800"]
    panel.trend = {
        "bull": _signal("bull", triggered=True, trigger_date="2026-10-13",
                        note="收盘在年线上方，且年线20日斜率达标、近期未走弱",
                        evidence={"close": price, "ma250": price * 0.95, "year_slope": 0.01}),
        "bear": _signal("bear", triggered=False),
        "strong": _signal("strong", triggered=True, evidence={"label": "股价强势"}),
        "weak": _signal("weak", triggered=False),
        "good_buy": _signal("good_buy", level="event", triggered=True, trigger_date="2026-10-13",
                            invalid_date="2026-11-10", confidence="medium",
                            note="路径A：站上MA20后回踩，收盘贴线且MA20向上",
                            evidence={"close": price, "ma20": price * 0.99,
                                      "path_a": {"breakout_date": "2026-09-20", "bars_since_breakout": 12}}),
        "good_sell": _signal("good_sell", level="event", triggered=False),
    }
    panel.macd_daily = [_divergence_event()]
    panel.macd_weekly = []
    panel.chan = {key: _signal(key, level="long", triggered=False, confidence="medium")
                  for key in CHAN_KEYS}
    return panel


def _insufficient_panel(code, name, group):
    # 与 pipeline 口径一致：日K 不足 required 根时 panel.ok=False（数据不足不等于成功）
    panel = InstrumentPanel(code=code, name=name, group=group, market="SH",
                            quote_symbol="sh" + code, ok=False)
    panel.last_price = 0.95
    panel.change_pct = None
    panel.data_time = DATA_TIME
    panel.quote_source = "sina"
    panel.sources_used = ["quote:sina"]
    panel.trend = {key: insufficient(key, "state", "数据不足：需要至少 300 根日K（当前 120 根）")
                   for key in TREND_KEYS}
    panel.chan = {key: insufficient(key, "long", "数据不足：需要年线（当前 120 根）")
                  for key in CHAN_KEYS}
    panel.notes = ["数据不足：需要至少 300 根日K（当前 120 根）"]
    return panel


def _failed_panel(code, name, group):
    panel = InstrumentPanel(code=code, name=name, group=group, market="SH",
                            quote_symbol="sh" + code, ok=False)
    panel.listing_date_note = "沪市免费源无上市日期字段，留空并注明来源限制"
    panel.nav_note = "场外净值不可用：eastmoney 返回空"
    panel.errors = [{"kind": "all_failed", "label": "全部数据源失败", "provider": "eastmoney",
                     "message": "腾讯/新浪/东财 均失败：网络错误",
                     "detail": {"category": "quote"}, "attempts": [{"provider": "tencent", "ok": False}]}]
    panel.notes = ["实时行情不可用：全部数据源失败", "日线不可用：全部数据源失败"]
    return panel


def _index_panel(code, name, price, chg):
    panel = InstrumentPanel(code=code, name=name, group="index", market="SH",
                            quote_symbol="sh" + code, ok=True, is_index=True,
                            index_code=code, index_name=name,
                            substitute_of="中证300(测试替代)", substitute_reason="测试替代说明：免费源无原始指数")
    panel.last_price = price
    panel.change_pct = chg
    panel.data_time = DATA_TIME
    panel.quote_source = "eastmoney"
    panel.sources_used = ["quote:eastmoney"]
    panel.trend = {"bull": _signal("bull", triggered=True, trigger_date="2026-10-13"),
                   "bear": _signal("bear", triggered=False),
                   "strong": _signal("strong", triggered=False),
                   "weak": _signal("weak", triggered=False),
                   "good_buy": _signal("good_buy", level="event", triggered=False),
                   "good_sell": _signal("good_sell", level="event", triggered=False)}
    panel.chan = {key: _signal(key, triggered=False) for key in CHAN_KEYS}
    return panel


def sample_result() -> PanelResult:
    result = PanelResult(generated_at=DATA_TIME, elapsed_seconds=12.5)
    panels = [
        _ok_panel("513030", "德国ETF", "hk", price=1.234, chg=0.0123),
        _ok_panel("159509", "纳指科技ETF", "qdii", price=2.000, chg=-0.008),
        _ok_panel("513730", "东南亚科技ETF", "qdii", price=1.500, chg=0.02, market="SZ"),
        _ok_panel("159615", "恒生生物科技ETF南方", "qdii", price=0.900, chg=-0.03, market="SZ"),
        _ok_panel("518880", "黄金ETF", "commodity", price=7.500, chg=0.0),
        _ok_panel("512890", "红利低波ETF华泰柏瑞", "dividend_low_vol", price=1.100, chg=0.004),
        _ok_panel("510300", "沪深300ETF", "broad", price=4.200, chg=-0.002),
        _insufficient_panel("520870", "巴西ETF", "qdii"),
        _failed_panel("513080", "法国CAC40ETF", "qdii"),
        _index_panel("000300", "沪深300", 3.700, 0.005),
    ]
    for panel in panels:
        result.panels[panel.code] = panel
        result.groups.setdefault(panel.group, []).append(panel.code)
    result.macro = {"fed_text": "美联储周期：按兵不动（测试夹具）", "errors": [],
                    "nasdaq": {"price": 20000.0, "change_pct": 0.01, "at": DATA_TIME, "source": "fake"},
                    "fed_cycle": {"cycle": "hold", "change_bp": 0.0, "window": 60, "source": "fake",
                                  "at": DATA_TIME, "note": ""}}
    result.prediction = {"title": "FOMC 2026年11月决议（测试夹具）", "end_date": "2026-11-05",
                         "probabilities": {"cut_25": 0.62}, "normalized": {"降息": 0.62},
                         "source": "polymarket", "updated_at": DATA_TIME,
                         "screenshot": {"available": False, "path": None, "note": "测试夹具：截图未尝试"}}
    result.source_summary = {"summary": {"attempts": 3, "ok": 2, "failed": 1, "hits": 2,
                                         "generated_at": DATA_TIME}}
    result.failures = [
        {"code": "513080", "name": "法国CAC40ETF", "group": "qdii",
         "errors": [{"kind": "all_failed", "label": "全部数据源失败",
                     "message": "腾讯/新浪/东财 均失败", "provider": "eastmoney"}]},
        {"code": "520870", "name": "巴西ETF", "group": "qdii",
         "errors": [{"kind": "insufficient", "label": "数据不足",
                     "message": "需要至少 300 根日K（当前 120 根）"}]},
    ]
    result.warnings = [DISCLAIMER, "universe.json 缺失，已退化"]
    return result


def partial_result() -> PanelResult:
    """取消场景：只返回已完成部分 + 明确的取消提示。"""
    result = PanelResult(generated_at=DATA_TIME, elapsed_seconds=2.0)
    panel = _ok_panel("513030", "德国ETF", "hk", price=1.234, chg=0.0123)
    result.panels[panel.code] = panel
    result.groups["hk"] = [panel.code]
    result.warnings = ["用户取消：已完成 1/10 个标的"]
    return result


class FakePipeline:
    """离线假 Pipeline：签名与 api-contract 3.5 一致，不联网。"""

    def __init__(self, result, partial=None, *, delay=0.0, wait_cancel=False, max_steps=600):
        self.result = result
        self.partial = partial if partial is not None else result
        self.delay = delay
        self.wait_cancel = wait_cancel
        self.max_steps = max_steps
        self.total_steps = 3
        self.calls = []
        self.progress_messages = []
        self.cancelled = False

    def group_names(self):
        return list(GROUP_ORDER)

    def run(self, *, groups=None, codes=None, include_index=True, include_macro=True,
            include_prediction=True, progress=None, cancel=None, force=False):
        self.calls.append({"groups": groups, "codes": codes, "include_index": include_index,
                           "include_macro": include_macro, "include_prediction": include_prediction,
                           "force": force})
        steps = self.max_steps if self.wait_cancel else self.total_steps
        for n in range(1, steps + 1):
            if self.delay:
                time.sleep(self.delay)
            if cancel is not None and cancel():
                self.cancelled = True
                info = {"stage": "cancelled", "done": n - 1, "total": steps, "label": "取消",
                        "message": "用户取消：已完成 %d/%d 个标的" % (n - 1, steps)}
                self.progress_messages.append(info)
                if progress is not None:
                    progress(info)
                return self.partial
            info = {"stage": "panels", "done": n, "total": steps,
                    "label": "step%d" % n, "message": "完成"}
            self.progress_messages.append(info)
            if progress is not None:
                progress(info)
        if progress is not None:
            progress({"stage": "done", "done": steps, "total": steps, "label": "全部完成",
                      "message": "耗时 0.1s"})
        return self.result


def fake_exporter(result, path):
    """假导出器：写一个占位文件并返回路径（不依赖 openpyxl）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("fake-xlsx " + str(len(result.panels)) + " panels", encoding="utf-8")
    return target


def failing_exporter(result, path):
    raise RuntimeError("excel_export 未提供可用导出入口（测试用）")


class _Event:
    """最小事件对象（模拟 Tk 事件，用于直接驱动双击回调）。"""

    def __init__(self, row_index: int = 0):
        self.y = row_index


# =========================================================================== 基类
#: DSH 沙箱只允许写工作区，系统临时目录会被拒绝；测试产物统一放这里
TMP_ROOT = Path(__file__).resolve().parents[2] / "reports" / "_gui_tmp"


def tmp_dir(name: str) -> Path:
    """创建（并清空）工作区内的测试临时目录，返回 Path。"""
    path = TMP_ROOT / name
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
    return path


class GuiTestCase(unittest.TestCase):
    def setUp(self):
        # 先真实尝试创建 Tk；无显示设备才 skip（任务书要求，不无条件跳过）
        try:
            self.root = tkinter.Tk()
        except tkinter.TclError as exc:
            raise unittest.SkipTest("当前环境没有可用的显示设备/Tk：%s: %s" % (type(exc).__name__, exc))
        self.root.withdraw()
        self.app = None
        self.addCleanup(self._cleanup)
        self.addCleanup(lambda: shutil.rmtree(TMP_ROOT, ignore_errors=True))

    def _cleanup(self):
        if self.app is not None:
            try:
                self.app.destroy()
            except Exception:
                pass
        else:
            try:
                self.root.destroy()
            except tkinter.TclError:
                pass

    def make_app(self, **kwargs):
        self.app = gui_mod.EtfToolApp(self.root, **kwargs)
        return self.app

    def pump(self, predicate=None, timeout=20.0):
        """驱动 Tk 事件循环（含 root.after 队列消费），直到条件成立。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                self.root.update()
            except tkinter.TclError:
                return False
            if predicate is None:
                if not self.app.busy:
                    return True
            elif predicate():
                return True
            time.sleep(0.005)
        return False

    def run_update(self, pipeline, **app_kwargs):
        kwargs = {"pipeline_factory": lambda: pipeline, "exporter": fake_exporter}
        kwargs.update(app_kwargs)
        app = self.make_app(**kwargs)
        app.on_update()
        self.assertTrue(self.pump(lambda: not app.busy, 30.0), "后台更新未在超时内完成")
        return app


# =========================================================================== 用例
class GuiSmokeTests(GuiTestCase):
    def test_import_and_tab_order(self):
        """页签顺序为验收项：指数页在红利低波之后、宏观之前。"""
        self.assertEqual(len(gui_mod.TAB_ORDER), 11)
        self.assertEqual(gui_mod.TAB_ORDER,
                         ("hk", "qdii", "commodity", "dividend_low_vol", "broad",
                          "index", "global_index", "macro", "fedwatch", "prediction",
                          "source_status"))
        self.assertLess(gui_mod.TAB_ORDER.index("dividend_low_vol"),
                        gui_mod.TAB_ORDER.index("index"))
        self.assertLess(gui_mod.TAB_ORDER.index("index"), gui_mod.TAB_ORDER.index("macro"))
        self.assertEqual([GROUP_LABELS[k] for k in gui_mod.TAB_ORDER], EXPECTED_TAB_LABELS)
        # pipeline/excel_export 必须是延迟导入（模块级不得持有它们）
        self.assertFalse(hasattr(gui_mod, "Pipeline"))
        self.assertFalse(hasattr(gui_mod, "excel_export"))

    def test_build_without_network_and_tab_labels(self):
        """无网络即可构建窗口，9 个页签齐全。"""
        app = self.make_app()
        self.assertEqual(app.tab_labels(), EXPECTED_TAB_LABELS)
        for key in gui_mod.TAB_ORDER:
            self.assertIsNotNone(app.table_for(key))
        self.assertIn(DISCLAIMER, self.root.title())
        self.assertIn(DISCLAIMER, app.footer_disclaimer.cget("text"))
        self.assertFalse(app.busy)
        app.destroy()
        self.app = None

    def test_update_uses_background_thread_and_queue(self):
        """更新必须走后台线程 + queue + after，且主线程在更新期间可响应。"""
        pipeline = FakePipeline(sample_result(), delay=0.05)
        app = self.make_app(pipeline_factory=lambda: pipeline, exporter=fake_exporter)
        main_thread = threading.current_thread().ident
        app.on_update()
        self.assertTrue(app.busy, "更新中应处于 busy（按钮置灰的前提）")
        self.assertTrue(app.update_button.instate(["disabled"]), "更新中「更新数据」必须置灰")
        self.assertFalse(app.cancel_button.instate(["disabled"]), "更新中「取消更新」必须可用")
        self.assertTrue(self.pump(lambda: not app.busy, 20.0))
        # 结果来自后台线程，但界面更新在主线程完成
        self.assertIsNotNone(app.result)
        self.assertEqual(threading.current_thread().ident, main_thread)
        self.assertIsInstance(app.result, PanelResult)
        self.assertEqual(len(app.result.panels), 10)
        self.assertTrue(pipeline.progress_messages)
        self.assertTrue(app.update_button.instate(["!disabled"]))
        self.assertTrue(app.cancel_button.instate(["disabled"]))
        self.assertFalse(app.last_error)

    def test_tables_populated_per_group(self):
        """每个分组页签只显示该分组的标的，失败/数据不足原因必须写进备注列。"""
        app = self.run_update(FakePipeline(sample_result()))
        self.assertEqual(app.table_for("hk").values_of("name"), ["德国ETF"])
        self.assertEqual(sorted(app.table_for("qdii").values_of("code")),
                         ["159509", "159615", "513080", "513730", "520870"])
        self.assertEqual(app.table_for("broad").values_of("code"), ["510300"])
        self.assertEqual(app.table_for("dividend_low_vol").values_of("code"), ["512890"])
        self.assertEqual(app.table_for("commodity").values_of("code"), ["518880"])
        self.assertEqual(app.table_for("index").values_of("code"), ["000300"])
        qdii_notes = app.table_for("qdii").values_of("note")
        self.assertTrue(any("全部数据源失败" in note for note in qdii_notes),
                        "失败标的不显示原因：" + str(qdii_notes))
        self.assertTrue(any("上市日期" in note for note in qdii_notes),
                        "缺失上市日期必须写明来源限制")
        insufficient_trend = app.table_for("qdii").values_of("trend")
        self.assertIn("数据不足", insufficient_trend)
        # 数据时间列不留空白
        for value in app.table_for("qdii").values_of("data_time"):
            self.assertTrue(value.strip() != "", "数据时间列不得为空白")
        # 指数页存在替代标注（列 key 为 substitute）
        self.assertIn("中证300(测试替代)",
                      " ".join(app.table_for("index").values_of("substitute")))

        # 配色 tag 已实际应用到 Treeview 行（涨红/跌绿 + 信号底色）
        qdii = app.table_for("qdii")
        tags = {iid: qdii.tree.item(iid, "tags") for iid in qdii.tree.get_children()}
        self.assertEqual(tags["qdii:513730"], ("r_up_buy",))
        self.assertEqual(tags["qdii:159509"], ("r_down_buy",))
        self.assertEqual(tags["qdii:513080"], ("r_unknown_error",))
        self.assertEqual(tags["qdii:520870"], ("r_unknown_insufficient",))
        self.assertEqual(qdii.tree.tag_configure("r_up_buy")["foreground"], gui_mod.COLOR_UP)
        self.assertEqual(qdii.tree.tag_configure("r_up_buy")["background"], gui_mod.BG_BUY)
        self.assertEqual(qdii.tree.tag_configure("r_unknown_insufficient")["foreground"],
                         gui_mod.COLOR_INSUFFICIENT)
        self.assertEqual(qdii.tree.tag_configure("r_down_buy")["foreground"], gui_mod.COLOR_DOWN)
        self.assertEqual(qdii.tree.tag_configure("r_down_buy")["background"], gui_mod.BG_BUY)
        self.assertEqual(qdii.tree.tag_configure("r_unknown_error")["background"], gui_mod.BG_GRAY)
        self.assertEqual(qdii.tree.tag_configure("r_unknown_insufficient")["background"],
                         gui_mod.BG_GRAY)
        # 宏观 / 预测市场 / 数据源状态页有内容
        self.assertGreater(app.table_for("macro").row_count(), 0)
        self.assertGreater(app.table_for("prediction").row_count(), 0)
        status_rows = app.table_for("source_status").values_of("结果")
        self.assertTrue(any("失败" in value for value in status_rows))

    def test_status_bar_summary(self):
        """状态栏：耗时 + 成功/失败数 + 涨跌家数 + 失败原因 + 数据时间。"""
        app = self.run_update(FakePipeline(sample_result()))
        status = app.status_var.get()
        self.assertIn("本次耗时 12.5s", status)
        self.assertIn("成功 8 / 失败 2", status)
        self.assertIn("共 10 个标的", status)
        self.assertIn("涨 4 跌 3 平 1", status)
        self.assertIn("无行情 2", status)
        self.assertIn("失败原因：法国CAC40ETF(513080)", status)
        self.assertIn("全部数据源失败", status)
        self.assertIn("巴西ETF(520870)", status)
        self.assertIn("数据不足", status)
        self.assertIn("数据时间：2026-10-13 15:00", status)

    def test_cancel_sets_event_and_returns_partial(self):
        """取消按钮只置 cancel_event；Pipeline 读它并返回已完成部分。"""
        pipeline = FakePipeline(sample_result(), partial=partial_result(),
                                delay=0.02, wait_cancel=True)
        app = self.make_app(pipeline_factory=lambda: pipeline, exporter=fake_exporter)
        app.on_update()
        self.assertTrue(self.pump(lambda: bool(pipeline.progress_messages), 10.0),
                        "后台线程未开始上报进度")
        app.on_cancel()
        self.assertTrue(app.cancel_event.is_set(), "取消按钮必须置 cancel_event")
        self.assertTrue(self.pump(lambda: not app.busy, 20.0), "取消后未返回结果")
        self.assertTrue(pipeline.cancelled, "Pipeline 未观察到取消请求")
        self.assertIsNotNone(app.result)
        self.assertEqual(len(app.result.panels), 1, "取消后应只返回已完成部分")
        self.assertIn("本次耗时", app.status_var.get())

    def test_sorting_by_column_header(self):
        """点列头排序：数值列按数值、缺失值始终排最后、再点一次反向。"""
        app = self.run_update(FakePipeline(sample_result()))
        table = app.table_for("qdii")
        codes = table.values_of("code")
        self.assertEqual(len(codes), 5)

        table.sort_by("code")
        self.assertEqual(table.values_of("code"),
                         ["159509", "159615", "513080", "513730", "520870"])
        table.sort_by("code")
        self.assertEqual(table.values_of("code"),
                         ["520870", "513730", "513080", "159615", "159509"])

        table.sort_by("change_pct")
        pct = table.values_of("change_pct")
        self.assertEqual(pct[0], "-3.00%")
        self.assertEqual(pct[-1], "—", "缺失值必须排在最后")
        self.assertEqual(pct[-2], "—")
        table.sort_by("change_pct")
        pct = table.values_of("change_pct")
        self.assertEqual(pct[0], "+2.00%")
        self.assertEqual(pct[1], "-0.80%")
        self.assertEqual(pct[2], "-3.00%")
        self.assertEqual(pct[-1], "—", "反向排序时缺失值仍在最后")
        self.assertEqual(pct[-2], "—")
        # 序号列显示的是当前顺序
        self.assertEqual(table.values_of("idx"), ["1", "2", "3", "4", "5"])

    def test_detail_window_shows_evidence_chain(self):
        """双击行 → 详情窗：信号触发日、证据值、失效日、备注。"""
        app = self.run_update(FakePipeline(sample_result()))
        table = app.table_for("hk")
        self.assertTrue(table.tree.bind("<Double-1>"), "表格未绑定双击事件")
        window = app.show_detail("513030")
        self.assertIsNotNone(window)
        self.assertEqual(window.winfo_exists(), 1)
        text = app.detail_text_for("513030")
        self.assertIn("触发日：2026-10-13", text)
        self.assertIn("失效日：2026-11-10", text)
        self.assertIn("证据：", text)
        self.assertIn("path_a", text)
        self.assertIn("pivot1 2026-08-01", text)
        self.assertIn("触发日（确认）：2026-09-08", text)
        self.assertIn("规则近似", text)
        self.assertIn(DISCLAIMER, text)
        # 直接驱动双击回调（若控件尚未布局，bbox 为空则跳过坐标模拟）
        first = table.tree.get_children()[0]
        bbox = table.tree.bbox(first)
        if bbox:
            table._on_double(_Event(bbox[1] + 1))
            self.assertIsNotNone(app.detail_text_for("513030"))
        # 双击回调本身能把行 payload 接到详情窗（不依赖控件几何）
        app._open_detail_row(gui_mod.panel_row(sample_result().panels["513080"], 9, "qdii"))
        failed_in_window = app.detail_text_for("513080")
        self.assertIn("全部数据源失败", failed_in_window)
        # 失败标的的详情必须写出原因
        failed_text = gui_mod.build_detail_text(sample_result().panels["513080"])
        self.assertIn("全部数据源失败", failed_text)
        self.assertIn("腾讯/新浪/东财 均失败", failed_text)

    def test_export_with_injected_exporter(self):
        """导出走注入的假 exporter（不写真 Excel，不需要 openpyxl）。"""
        app = self.run_update(FakePipeline(sample_result()))
        target = tmp_dir("export_ok") / "out.xlsx"
        app.export_to(target)
        self.assertTrue(app.busy)
        self.assertTrue(self.pump(lambda: app.last_export_path is not None, 20.0),
                        "导出未完成：" + app.status_var.get())
        self.assertEqual(Path(app.last_export_path), target)
        self.assertTrue(target.exists(), "假 exporter 应写出占位文件")
        self.assertIn("已导出", app.status_var.get())
        self.assertFalse(app.busy)

    def test_export_failure_is_reported(self):
        """导出失败必须显示原因，不能静默。"""
        app = self.run_update(FakePipeline(sample_result()), exporter=failing_exporter)
        app.export_to(tmp_dir("export_bad") / "bad.xlsx")
        self.assertTrue(self.pump(lambda: "导出失败" in app.status_var.get(), 20.0),
                        "导出失败未显示：" + app.status_var.get())
        self.assertIn("excel_export", app.last_error)

    def test_export_before_update_is_explicit(self):
        """未更新就导出：必须提示，不留空白。"""
        app = self.make_app()
        app.export_to(tmp_dir("export_empty") / "empty.xlsx")
        self.assertIn("尚未更新数据", app.status_var.get())
        self.assertIsNone(app.last_export_path)
        self.assertFalse(app.busy)

    def test_pipeline_failure_is_shown(self):
        """Pipeline 构建失败（例如尚未落地）必须在状态栏与日志显示原因。"""
        def broken_factory():
            raise RuntimeError("pipeline.py 尚未就绪（测试用）")

        app = self.make_app(pipeline_factory=broken_factory, exporter=fake_exporter)
        app.on_update()
        self.assertTrue(self.pump(lambda: bool(app.last_error), 20.0), "未收到失败信息")
        self.assertIn("RuntimeError", app.last_error)
        self.assertIn("pipeline.py 尚未就绪", app.status_var.get())
        self.assertFalse(app.busy)
        self.assertTrue(app.update_button.instate(["!disabled"]), "失败后按钮必须恢复可用")
        log = app.log_text.get("1.0", "end")
        self.assertIn("更新失败", log)


class OfflineHelperTests(unittest.TestCase):
    """不依赖 Tk 的纯逻辑（无显示设备时仍会运行）。"""

    def test_columns_cover_excel_parity(self):
        keys = [key for key, _heading, _anchor in gui_mod.panel_columns()]
        for key in ("idx", "name", "code", "listing_date", "establish_date", "last_price",
                    "volume_today", "avg_volume_60d", "nav", "premium_rate", "ma20", "ma250",
                    "macd", "trend", "trade", "div_daily", "div_weekly", "chan",
                    "data_time", "note"):
            self.assertIn(key, keys)
        self.assertIn("substitute", [k for k, _h, _a in gui_mod.panel_columns(True)])

    def test_missing_values_render_as_explicit_text(self):
        self.assertEqual(gui_mod.fmt_num(None), "—")
        self.assertEqual(gui_mod.fmt_pct(None), "—")
        self.assertEqual(gui_mod.fmt_volume(None), "—")
        self.assertEqual(gui_mod.fmt_time(None), "不可用")
        self.assertEqual(gui_mod.fmt_time(""), "不可用")
        self.assertEqual(gui_mod.fmt_time("2026-10-13T15:00:00+08:00"), "2026-10-13 15:00")
        self.assertEqual(gui_mod.fmt_pct(0.0123), "+1.23%")
        self.assertEqual(gui_mod.fmt_volume(234567.0), "23.46万手")

    def test_signal_kind_classification(self):
        result = sample_result()
        self.assertEqual(gui_mod.signal_kind(result.panels["513030"]), "buy")
        self.assertEqual(gui_mod.signal_kind(result.panels["513080"]), "error")
        self.assertEqual(gui_mod.signal_kind(result.panels["520870"]), "insufficient")
        self.assertEqual(gui_mod.change_kind(result.panels["513030"]), "up")
        self.assertEqual(gui_mod.change_kind(result.panels["159509"]), "down")
        self.assertEqual(gui_mod.change_kind(result.panels["518880"]), "flat")
        self.assertEqual(gui_mod.change_kind(result.panels["520870"]), "unknown")

    def test_signal_labels_are_red_green_gray(self):
        """涨=红、跌=绿；买点/底背离=绿、卖点/顶背离=红、数据不足/失败=灰。"""
        self.assertEqual(gui_mod.COLOR_UP, "#c62828")
        self.assertEqual(gui_mod.COLOR_DOWN, "#1b7f3b")
        self.assertEqual(gui_mod.COLOR_BUY, "#1b5e20")
        self.assertEqual(gui_mod.COLOR_SELL, "#b71c1c")
        self.assertEqual(gui_mod.COLOR_INSUFFICIENT, "#8d8d8d")
        self.assertEqual(gui_mod._SIG_FG["buy"], gui_mod.COLOR_BUY)
        self.assertEqual(gui_mod._SIG_FG["sell"], gui_mod.COLOR_SELL)
        self.assertEqual(gui_mod._SIG_FG["insufficient"], gui_mod.COLOR_INSUFFICIENT)
        self.assertEqual(gui_mod._SIG_FG["error"], gui_mod.COLOR_INSUFFICIENT)
        self.assertEqual(gui_mod._SIG_BG["buy"], gui_mod.BG_BUY)
        self.assertEqual(gui_mod._SIG_BG["sell"], gui_mod.BG_SELL)
        self.assertEqual(gui_mod._SIG_BG["insufficient"], gui_mod.BG_GRAY)
        self.assertIsNone(gui_mod._SIG_BG["none"])

    def test_status_rows_never_blank(self):
        rows = gui_mod.status_rows(PanelResult())
        self.assertTrue(rows)
        self.assertIn("无记录", rows[0]["结果"])
        rows = gui_mod.status_rows(sample_result())
        self.assertTrue(any(row["失败原因"] for row in rows if row["结果"] == "失败"))
        self.assertTrue(any("提示" == row["类别"] for row in rows))

    def test_detail_text_written_for_failed_panel(self):
        panel = _failed_panel("513080", "法国CAC40ETF", "qdii")
        text = gui_mod.build_detail_text(panel)
        self.assertIn("全部数据源失败", text)
        self.assertIn("失败必须给出原因", text)
        self.assertIn("上市日期：不可用", text)
        self.assertIn(DISCLAIMER, text)

    def test_summarize_result_counts(self):
        summary = gui_mod.summarize_result(sample_result())
        self.assertIn("成功 8 / 失败 2", summary)
        self.assertIn("涨 4 跌 3 平 1", summary)
        self.assertIn("数据时间：2026-10-13 15:00", summary)


class DefaultExporterWiringTests(unittest.TestCase):
    """GUI 的默认导出器与真实 excel_export 的接线（不联网；写工作区临时目录）。

    守卫两点：入口名探测（excel_export 未冻结签名）与工作表顺序（验收项 5）。
    """

    def setUp(self):
        try:
            import openpyxl  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest("未安装 openpyxl：%s" % exc)
        try:
            from etf_tool import excel_export  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest("excel_export 尚不可用：%s" % exc)
        self.target = tmp_dir("default_exporter") / "probe.xlsx"
        self.addCleanup(lambda: shutil.rmtree(TMP_ROOT, ignore_errors=True))

    def test_default_exporter_writes_real_workbook(self):
        produced = Path(gui_mod.default_exporter(sample_result(), self.target))
        self.assertTrue(produced.exists(), "默认导出器未生成文件（禁止静默成功）")
        self.assertGreater(produced.stat().st_size, 0)

        import openpyxl
        workbook = openpyxl.load_workbook(produced)
        self.assertEqual(
            workbook.sheetnames,
            ["港股恒生 ETF", "跨境 QDII ETF", "商品 ETF", "红利低波 ETF", "宽基指数 ETF",
             "指数跟踪", "宏观参考", "预测市场", "数据源状态"])
        self.assertTrue(workbook[workbook.sheetnames[0]]["A1"].value, "首个工作表缺少标题/免责声明")


if __name__ == "__main__":
    unittest.main(verbosity=2)
