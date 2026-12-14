# -*- coding: utf-8 -*-
"""excel_export 模块离线单测：工作表顺序、列口径、着色、缺失留空。

全部离线：临时目录里生成 xlsx，再用 openpyxl 重新打开校验。
"""
from __future__ import annotations

import itertools
import shutil
import sys
import unittest
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: 临时目录放在工作区内：本机沙箱会拒绝清理 %LOCALAPPDATA%\Temp 下的目录。
#: 注意不要用 tempfile.mkdtemp——它以 0700 建目录并写入显式 DACL（关闭继承），
#: 在受限沙箱下子目录会丢掉允许写入的 ACE，导致 PermissionError。
TMP_ROOT = ROOT / "_tmp_test"
_counter = itertools.count()


def new_tmp_dir(prefix="excel_"):
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = TMP_ROOT / ("%s%d_%s" % (prefix, next(_counter), uuid.uuid4().hex[:8]))
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def tmp_dir():
    path = new_tmp_dir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)

from openpyxl import load_workbook

from etf_tool import excel_export as ex
from etf_tool.config import DISCLAIMER
from etf_tool.models import STATUS_INSUFFICIENT, STATUS_OK, SignalResult
from etf_tool.panel import InstrumentPanel, PanelResult


# ================================================================ 伪造数据
def ok_panel(code="513030", name="德国ETF", group="qdii"):
    """正常标的：买点（应着绿）。"""
    return InstrumentPanel(
        code=code, name=name, group=group, market="SH",
        listing_date="2019-06-12", listing_date_note="",
        establish_date="2019-04-01",
        last_price=1.2345, change_pct=0.012, volume_today=123456.0,
        avg_volume_60d=98765.0, data_time="2026-10-13 15:00:00",
        nav=1.2000, nav_date="2026-10-12", premium_rate=1.2345 / 1.2 - 1,
        ma20=1.2000, ma250=1.1500, dif=0.0123, dea=0.0100,
        trend={
            "bull": SignalResult(name="bull", level="state", triggered=True, trigger_date="2026-09-01"),
            "bear": SignalResult(name="bear", level="state", triggered=False),
            "good_buy": SignalResult(name="good_buy", level="event", triggered=True,
                                     trigger_date="2026-10-13", note="回踩MA20"),
        },
        chan={"B1": SignalResult(name="B1", level="long", triggered=True, confidence="medium")},
        macd_daily=[{"kind": "bottom", "pivot1_date": "2026-08-01", "pivot2_date": "2026-09-20",
                     "confirm_date": "2026-09-25"}],
    )


def sell_panel(code="518880", name="黄金ETF", group="commodity"):
    """卖点/顶背离（应着红）。"""
    return InstrumentPanel(
        code=code, name=name, group=group, market="SH",
        listing_date=None, listing_date_note="沪市无可靠免费源：上市日期不可得，留空",
        establish_date="2013-06-20",
        last_price=5.4321, volume_today=5000.0, avg_volume_60d=4000.0,
        nav=None, nav_note="场外净值不可得：接口未返回",
        ma20=5.0, ma250=4.0, dif=-0.02, dea=-0.01,
        trend={
            "bear": SignalResult(name="bear", level="state", triggered=True),
            "good_sell": SignalResult(name="good_sell", level="event", triggered=True,
                                      trigger_date="2026-10-10"),
        },
        macd_daily=[{"kind": "top", "pivot1_date": "2026-09-01", "pivot2_date": "2026-10-01",
                     "confirm_date": "2026-10-08"}],
        macd_weekly=[{"kind": "top", "pivot1_date": "2026-07-01", "pivot2_date": "2026-09-01",
                      "confirm_date": "2026-09-10", "expired": True}],
        data_time="2026-10-13 15:00:00",
    )


def insufficient_panel(code="563020", name="红利低波ETF易方达", group="dividend_low_vol"):
    """数据不足（应着灰）。"""
    return InstrumentPanel(
        code=code, name=name, group=group, market="SH",
        listing_date=None, listing_date_note="上市日期不可得：两源均无该代码，留空（不用成立日期冒充）",
        establish_date="2024-01-15",
        last_price=None, volume_today=None, avg_volume_60d=None,
        nav=None, nav_note="场外净值不可得：新发基金暂无净值",
        trend={
            "bull": SignalResult(name="bull", level="state", triggered=None,
                                 status=STATUS_INSUFFICIENT, note="数据不足：需要至少 300 根日K（当前 120 根）"),
            "good_buy": SignalResult(name="good_buy", level="event", triggered=None,
                                     status=STATUS_INSUFFICIENT, note="数据不足：需要至少 300 根日K（当前 120 根）"),
        },
        data_time="2026-10-13 15:00:00",
    )


def sample_result():
    good = ok_panel()
    sell = sell_panel()
    ins = insufficient_panel()
    panels = {p.code: p for p in (good, sell, ins)}
    groups = {
        "hk": [], "qdii": [good.code], "commodity": [sell.code],
        "dividend_low_vol": [ins.code], "broad": [], "index": [],
    }
    macro = {
        "fed_cycle": {"stance": "降息", "change_bp": -25, "data_time": "2026-09-18",
                      "source": "nyfed", "note": "9月FOMC"},
        "indices": {
            "usIXIC": {"value": 21000.5, "data_time": "2026-10-13", "source": "tencent"},
            "usINX": {"value": 6200.25, "data_time": "2026-10-13", "source": "tencent"},
            "usDJI": {"value": 44000.0, "data_time": "2026-10-13", "source": "tencent"},
        },
        "brent_oil": {"price": 78.9, "data_time": "2026-10-13", "source": "sina"},
        "vix": {"value": 18.4, "data_time": "2026-10-13", "source": "yahoo"},
        "us_treasury": {
            "2y": {"value": 3.55, "data_time": "2026-10-13", "source": "yahoo",
                   "note": "2YY=F 期货收益率口径"},
            "5y": {"value": 3.80, "data_time": "2026-10-13", "source": "yahoo"},
            "10y": {"value": 4.05, "data_time": "2026-10-13", "source": "yahoo"},
        },
    }
    prediction = {
        "events": [{
            "title": "Fed decision in October 2026",
            "end_date": "2026-10-28",
            "updated_at": "2026-10-13T12:00:00Z",
            "source": "polymarket",
            "screenshot_note": "playwright 未安装",
            "markets": [
                {"groupItemTitle": "No change", "probability": 0.80},
                {"groupItemTitle": "Cut 25bp", "probability": 0.13},
                {"groupItemTitle": "Hike 25bp", "probability": 0.07},
            ],
        }],
    }
    source_status = {
        "rows": [
            {"category": "quote", "provider": "tencent", "ok": True, "hit": True,
             "elapsed_ms": 123.4, "data_time": "2026-10-13 15:00:00", "url": "https://qt.gtimg.cn"},
            {"category": "nav", "provider": "eastmoney", "ok": False, "hit": False,
             "elapsed_ms": 800.0, "error_kind": "network", "error_message": "ReadTimeout",
             "url": "https://fund.eastmoney.com"},
        ],
    }
    return PanelResult(generated_at="2026-10-13T15:05:00+08:00", elapsed_seconds=12.3,
                       panels=panels, groups=groups, macro=macro,
                       prediction=prediction, source_summary=source_status)


def fill_rgb(cell):
    color = cell.fill.start_color
    rgb = getattr(color, "rgb", None)
    if isinstance(rgb, str) and len(rgb) >= 6:
        return rgb[-6:]
    return None


# ================================================================ 测试
class ExcelExportTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp_name = new_tmp_dir()
        cls.path = cls._tmp_name / "sample.xlsx"
        cls.result = sample_result()
        cls.out = ex.export(cls.result, cls.path)
        cls.wb = load_workbook(str(cls.path))

    @classmethod
    def tearDownClass(cls):
        cls.wb.close()
        shutil.rmtree(str(cls._tmp_name), ignore_errors=True)


class TestSheetOrder(ExcelExportTestBase):
    def test_returns_path_and_file_exists(self):
        self.assertIsInstance(self.out, Path)
        self.assertTrue(self.out.exists())
        self.assertGreater(self.out.stat().st_size, 1000)

    def test_sheet_order_exact(self):
        self.assertEqual(self.wb.sheetnames, [t for _k, t in ex.SHEET_ORDER])

    def test_nine_sheets(self):
        self.assertEqual(len(self.wb.sheetnames), 9)

    def test_no_forbidden_chars_in_names(self):
        for name in self.wb.sheetnames:
            for ch in ("/", "\\", "?", "*", "[", "]", ":"):
                self.assertNotIn(ch, name, "工作表名含非法字符 %r：%s" % (ch, name))

    def test_sanitize_helper(self):
        self.assertEqual(ex.sanitize_sheet_name("a/b\\c?d*e[f]g:h"), "a-b-c-d-e-f-g-h")
        self.assertEqual(ex.sanitize_sheet_name("x" * 40), "x" * 31)
        self.assertEqual(ex.sanitize_sheet_name(""), "Sheet")


class TestDisclaimer(ExcelExportTestBase):
    def test_disclaimer_on_every_sheet(self):
        for name in self.wb.sheetnames:
            ws = self.wb[name]
            self.assertEqual(ws.cell(row=1, column=1).value, DISCLAIMER,
                             "工作表 %s 首行缺少免责声明" % name)
            self.assertIn("不构成投资建议", ws.cell(row=1, column=1).value)


class TestGroupSheets(ExcelExportTestBase):
    def test_headers_exact(self):
        expected = [c[1] for c in ex.GROUP_COLUMNS]
        for title in ("港股恒生 ETF", "跨境 QDII ETF", "商品 ETF", "红利低波 ETF", "宽基指数 ETF"):
            ws = self.wb[title]
            got = [ws.cell(row=2, column=i).value for i in range(1, len(expected) + 1)]
            self.assertEqual(got, expected, "工作表 %s 列头不一致" % title)

    def test_required_columns_present(self):
        headers = [c[1] for c in ex.GROUP_COLUMNS]
        for required in ("序号", "ETF名称", "代码", "成立日期", "最新价", "场外净值",
                         "折溢价率", "MA20", "MA250", "DIF", "DEA",
                         "状态信号", "交易信号", "日线背离", "周线背离", "缠论信号",
                         "数据时间", "错误备注"):
            self.assertIn(required, headers)
        # 三个带口径说明的列头
        self.assertTrue(any("上市日期" in h for h in headers))
        self.assertTrue(any("成交量(手)" in h for h in headers))
        self.assertTrue(any("近60交易日" in h for h in headers))

    def test_volume_unit_note_in_header(self):
        ws = self.wb["跨境 QDII ETF"]
        vol_header = [ws.cell(row=2, column=i) for i in range(1, 22)]
        texts = [c.value for c in vol_header]
        idx = texts.index("当日成交量(手)")
        cell = vol_header[idx]
        self.assertIsNotNone(cell.comment, "成交量列表头必须有口径批注")
        self.assertIn("手", cell.comment.text)

    def test_listing_date_header_note(self):
        ws = self.wb["跨境 QDII ETF"]
        texts = [ws.cell(row=2, column=i).value for i in range(1, 22)]
        head = [t for t in texts if t and "上市日期" in t][0]
        self.assertIn("沪市", head)
        self.assertIn("空", head)      # 缺失时必须留空（不填 0、不用成立日期冒充）
        self.assertIn("f26", head)     # 沪市来源必须写明

    def test_out_of_order_group_absent_panels(self):
        ws = self.wb["港股恒生 ETF"]
        self.assertIsNone(ws.cell(row=3, column=1).value)   # 空组没有数据行


class TestPremiumAndListing(ExcelExportTestBase):
    def _col(self, title, header_name):
        ws = self.wb[title]
        headers = [ws.cell(row=2, column=i).value for i in range(1, 22)]
        return headers.index(header_name) + 1

    def test_premium_calculated(self):
        ws = self.wb["跨境 QDII ETF"]
        col = self._col("跨境 QDII ETF", "折溢价率")
        self.assertAlmostEqual(ws.cell(row=3, column=col).value, 1.2345 / 1.2 - 1, places=9)

    def test_premium_none_when_nav_missing_column(self):
        """净值缺失的标的一列：折溢价率必须是 None（不是 0）。"""
        ws = self.wb["商品 ETF"]
        col = self._col("商品 ETF", "折溢价率")
        val = ws.cell(row=3, column=col).value
        self.assertIsNone(val, "净值缺失时折溢价率必须留空，实际 %r" % val)
        nav_col = self._col("商品 ETF", "场外净值")
        self.assertIsNone(ws.cell(row=3, column=nav_col).value)

    def test_nav_missing_reason_in_note(self):
        ws = self.wb["商品 ETF"]
        col = self._col("商品 ETF", "错误备注")
        note = ws.cell(row=3, column=col).value or ""
        self.assertIn("净值", note)

    def test_listing_date_missing_is_blank_with_note(self):
        ws = self.wb["商品 ETF"]
        col = self._col("商品 ETF", "上市日期（沪市 f26 已交叉验证；缺失留空）")
        self.assertIsNone(ws.cell(row=3, column=col).value)
        est = self._col("商品 ETF", "成立日期")
        self.assertEqual(ws.cell(row=3, column=est).value, "2013-06-20")   # 成立日期照常写
        note = ws.cell(row=3, column=self._col("商品 ETF", "错误备注")).value or ""
        self.assertIn("上市日期", note)

    def test_listing_date_not_faked_from_establish(self):
        """上市日期为空时，绝不能出现与成立日期相同的值。"""
        ws = self.wb["红利低波 ETF"]
        listing = ws.cell(row=3, column=self._col("红利低波 ETF", "上市日期（沪市 f26 已交叉验证；缺失留空）")).value
        est = ws.cell(row=3, column=self._col("红利低波 ETF", "成立日期")).value
        self.assertIsNone(listing)
        self.assertNotEqual(listing, est)
        self.assertEqual(est, "2024-01-15")

    def test_premium_none_not_zero_anywhere(self):
        """全表扫描：净值缺失的行折溢价率不得是 0。"""
        for title in ex.GROUP_SHEET_KEYS_LABELS if hasattr(ex, "GROUP_SHEET_KEYS_LABELS") else \
                ("港股恒生 ETF", "跨境 QDII ETF", "商品 ETF", "红利低波 ETF", "宽基指数 ETF", "指数跟踪"):
            ws = self.wb[title]
            headers = [ws.cell(row=2, column=i).value for i in range(1, 22)]
            pcol = headers.index("折溢价率") + 1
            ncol = headers.index("场外净值") + 1
            for row in range(3, ws.max_row + 1):
                nav = ws.cell(row=row, column=ncol).value
                prem = ws.cell(row=row, column=pcol).value
                if nav is None:
                    self.assertIsNone(prem, "%s 第%d行 净值缺失但折溢价率=%r" % (title, row, prem))


class TestRowColoring(ExcelExportTestBase):
    def _row_fill(self, title, row):
        ws = self.wb[title]
        return fill_rgb(ws.cell(row=row, column=1))

    def test_buy_row_green(self):
        self.assertEqual(self._row_fill("跨境 QDII ETF", 3), "C6EFCE")

    def test_sell_row_red(self):
        self.assertEqual(self._row_fill("商品 ETF", 3), "FFC7CE")

    def test_insufficient_row_grey(self):
        self.assertEqual(self._row_fill("红利低波 ETF", 3), "D9D9D9")

    def test_grey_row_signal_text(self):
        ws = self.wb["红利低波 ETF"]
        headers = [ws.cell(row=2, column=i).value for i in range(1, 22)]
        col = headers.index("状态信号") + 1
        self.assertEqual(ws.cell(row=3, column=col).value, "数据不足")

    def test_row_fill_helper_priority(self):
        """数据不足优先着灰；买卖同真时不着色。"""
        ins = insufficient_panel()
        self.assertEqual(ex._row_fill(ins)[1], "insufficient")
        buy = ok_panel()
        self.assertEqual(ex._row_fill(buy)[1], "buy")
        sell = sell_panel()
        self.assertEqual(ex._row_fill(sell)[1], "sell")

    def test_pattern_fill_used(self):
        ws = self.wb["跨境 QDII ETF"]
        cell = ws.cell(row=3, column=1)
        self.assertEqual(cell.fill.fill_type, "solid")


class TestMacroSheet(ExcelExportTestBase):
    def test_headers(self):
        ws = self.wb["宏观参考"]
        self.assertEqual([ws.cell(row=2, column=i).value for i in range(1, 7)],
                         list(ex.MACRO_COLUMNS))

    def test_required_rows(self):
        ws = self.wb["宏观参考"]
        labels = [ws.cell(row=r, column=1).value or "" for r in range(3, ws.max_row + 1)]
        text = " ".join(labels)
        for key in ("美联储周期", "纳指", "标普500", "道指", "布伦特原油", "VIX", "2Y", "5Y", "10Y",
                    "30Y"):
            self.assertIn(key, text, "宏观表缺少 %s" % key)

    def test_flat_treasury_shape_is_not_blank(self):
        """真实 datasource 给的是扁平结构（price 字段），四个期限都必须写出数值。

        这是回归用例：曾因只认嵌套结构 + "value"/"rate" 键，导致 2Y/5Y/10Y(/30Y)
        在真实数据下永远是空值。
        """
        flat = {
            "fed_cycle": {"cycle": "加息", "change_bp": 25.0, "source": "nyfed"},
            "ust2y": {"price": 4.75, "change_pct": 0.0, "at": "2026-10-14T02:15:51-04:00",
                      "source": "yahoo:2YY=F", "name": "2YY=F", "note": "期货口径"},
            "ust5y": {"price": 5.079, "change_pct": 0.5, "at": "2026-10-14", "source": "yahoo:^FVX",
                      "name": "^FVX", "note": ""},
            "ust10y": {"price": 5.27, "change_pct": 0.6, "at": "2026-10-14", "source": "yahoo:^TNX",
                       "name": "^TNX", "note": ""},
            "ust30y": {"price": 5.588, "change_pct": 0.4, "at": "2026-10-14", "source": "yahoo:^TYX",
                       "name": "^TYX", "note": "30年期现券"},
        }
        with tmp_dir() as td:
            out = ex.export(self.result, Path(td) / "flat_macro.xlsx", macro=flat)
            wb = load_workbook(str(out))
            try:
                ws = wb["宏观参考"]
                got = {}
                for row in range(2, ws.max_row + 1):
                    label = str(ws.cell(row=row, column=1).value or "")
                    if "美债收益率" in label:
                        got[label.split()[0]] = (ws.cell(row=row, column=2).value,
                                                 ws.cell(row=row, column=5).value)
                for tenor, expected in (("2Y", 4.75), ("5Y", 5.079), ("10Y", 5.27), ("30Y", 5.588)):
                    self.assertIn(tenor, got, "宏观表缺少 %s 行" % tenor)
                    self.assertAlmostEqual(got[tenor][0], expected, places=3,
                                           msg="%s 行数值为空/错误：%r" % (tenor, got[tenor]))
                self.assertIsNotNone(got["30Y"][1])       # 30Y 必须有来源
                self.assertIn("TYX", str(got["30Y"][1]))
            finally:
                wb.close()

    def test_fed_cycle_value_and_bp(self):
        ws = self.wb["宏观参考"]
        self.assertEqual(ws.cell(row=3, column=1).value, "美联储周期（加息/降息/按兵不动）")
        self.assertEqual(ws.cell(row=3, column=2).value, "降息")
        self.assertEqual(ws.cell(row=3, column=3).value, -25)

    def test_missing_macro_is_blank_not_zero(self):
        with tmp_dir() as td:
            out = ex.export(self.result, Path(td) / "empty_macro.xlsx", macro={})
            wb = load_workbook(str(out))
            try:
                ws = wb["宏观参考"]
                for r in range(3, 11):
                    self.assertIsNone(ws.cell(row=r, column=2).value,
                                      "宏观缺数据必须留空，不得填 0")
                    note = ws.cell(row=r, column=6).value or ""
                    self.assertIn("未获取", note)
            finally:
                wb.close()


class TestPredictionSheet(ExcelExportTestBase):
    def test_headers(self):
        ws = self.wb["预测市场"]
        self.assertEqual([ws.cell(row=2, column=i).value for i in range(1, 12)],
                         list(ex.PREDICTION_COLUMNS))

    def test_rows_and_normalized_probs(self):
        ws = self.wb["预测市场"]
        self.assertEqual(ws.cell(row=3, column=1).value, "Fed decision in October 2026")
        self.assertEqual(ws.cell(row=3, column=2).value, "2026-10-28")
        self.assertAlmostEqual(ws.cell(row=3, column=6).value, 0.80, places=6)   # 不变
        self.assertAlmostEqual(ws.cell(row=3, column=7).value, 0.07, places=6)   # 加息
        self.assertAlmostEqual(ws.cell(row=3, column=8).value, 0.13, places=6)   # 降息
        self.assertEqual(ws.cell(row=3, column=9).value, "2026-10-13T12:00:00Z")

    def test_screenshot_note_present(self):
        ws = self.wb["预测市场"]
        notes = " ".join(str(ws.cell(row=r, column=11).value or "") for r in range(3, ws.max_row + 1))
        self.assertIn("截图不可用", notes)

    def test_empty_prediction_blank(self):
        with tmp_dir() as td:
            out = ex.export(self.result, Path(td) / "nopred.xlsx",
                            prediction={"reason": "本机不可达"})
            wb = load_workbook(str(out))
            try:
                ws = wb["预测市场"]
                self.assertIn("（无事件）", str(ws.cell(row=3, column=1).value))
                self.assertIn("本机不可达", str(ws.cell(row=3, column=11).value))
            finally:
                wb.close()

    def test_classify_and_normalize(self):
        self.assertEqual(ex.classify_rate_bucket("No change"), "hold")
        self.assertEqual(ex.classify_rate_bucket("Cut 25bp"), "cut")
        self.assertEqual(ex.classify_rate_bucket("Hike 25bp"), "hike")
        self.assertIsNone(ex.classify_rate_bucket("无关档位"))
        norm = ex.normalize_rate_probs([{"label": "No change", "prob": 0.5},
                                        {"label": "Cut 25bp", "prob": 0.25},
                                        {"label": "Hike 25bp", "prob": 0.25}])
        self.assertAlmostEqual(norm["hold"], 0.5)
        self.assertAlmostEqual(norm["cut"], 0.25)
        self.assertAlmostEqual(norm["hike"], 0.25)

    def test_normalize_all_none_when_empty(self):
        self.assertEqual(ex.normalize_rate_probs([]),
                         {"hold": None, "hike": None, "cut": None})
        self.assertEqual(ex.normalize_rate_probs([{"label": "无关", "prob": 0.5}]),
                         {"hold": None, "hike": None, "cut": None})


class TestSourceStatusSheet(ExcelExportTestBase):
    def test_headers(self):
        ws = self.wb["数据源状态"]
        self.assertEqual([ws.cell(row=2, column=i).value for i in range(1, 8)],
                         list(ex.SOURCE_COLUMNS))

    def test_rows(self):
        ws = self.wb["数据源状态"]
        self.assertEqual(ws.cell(row=3, column=1).value, "quote")
        self.assertEqual(ws.cell(row=3, column=2).value, "tencent")
        self.assertEqual(ws.cell(row=3, column=3).value, "命中")
        self.assertEqual(ws.cell(row=4, column=3).value, "未命中")
        self.assertIn("ReadTimeout", str(ws.cell(row=4, column=5).value))

    def test_empty_status(self):
        with tmp_dir() as td:
            out = ex.export(self.result, Path(td) / "nostatus.xlsx", source_status=[])
            wb = load_workbook(str(out))
            try:
                ws = wb["数据源状态"]
                self.assertIn("（无记录）", str(ws.cell(row=3, column=1).value))
            finally:
                wb.close()


class TestExportMisc(ExcelExportTestBase):
    def test_rejects_wrong_type(self):
        with self.assertRaises(TypeError):
            ex.export({"not": "a PanelResult"}, self.path)

    def test_directory_path_generates_filename(self):
        with tmp_dir() as td:
            out = ex.export(self.result, Path(td))
            self.assertTrue(out.exists())
            self.assertEqual(out.parent, Path(td))
            self.assertTrue(out.name.startswith("etf_panel_"))

    def test_creates_parent_dirs(self):
        with tmp_dir() as td:
            out = ex.export(self.result, Path(td) / "a" / "b" / "c.xlsx")
            self.assertTrue(out.exists())

    def test_defaults_fall_back_to_result_fields(self):
        """不传 macro/prediction/source_status 时用 PanelResult 里的字段。"""
        with tmp_dir() as td:
            out = ex.export(self.result, Path(td) / "defaults.xlsx")
            wb = load_workbook(str(out))
            try:
                self.assertEqual(wb["宏观参考"].cell(row=3, column=2).value, "降息")
                self.assertEqual(wb["数据源状态"].cell(row=3, column=2).value, "tencent")
            finally:
                wb.close()

    def test_index_group_panels(self):
        p = InstrumentPanel(code="000300", name="沪深300", group="index", is_index=True,
                            listing_date="2005-04-08", establish_date="2005-04-08",
                            last_price=4000.0, trend={"bull": SignalResult(name="bull", triggered=True)})
        res = PanelResult(panels={p.code: p}, groups={"index": [p.code]})
        with tmp_dir() as td:
            out = ex.export(res, Path(td) / "index.xlsx")
            wb = load_workbook(str(out))
            try:
                ws = wb["指数跟踪"]
                self.assertEqual(ws.cell(row=3, column=3).value, "000300")
            finally:
                wb.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
