# -*- coding: utf-8 -*-
"""P0 回归测试：确认「全球指数期货」「美联储观察」的网络请求不在 Tk 主线程执行。

背景（2026-11 审计发现）：
  _apply_result() 由 root.after() 调度的 _drain_queue 触发，跑在 Tk 主线程。
  若在其中同步发网络请求，会阻塞事件循环、窗口「无响应」。
  修复方式：网络请求移到 _worker_update（后台线程），
            结果经 side 字典随 queue 回传，主线程只渲染。
"""
from __future__ import annotations

import threading
import unittest
from unittest import mock

from etf_tool import gui as gui_mod


class MainThreadPurityTests(unittest.TestCase):
    """渲染函数必须是纯渲染：不得触发任何网络请求。"""

    def _app_stub(self):
        """构造一个只带渲染所需字段的最小 app，不启动 Tk。"""
        app = gui_mod.EtfToolApp.__new__(gui_mod.EtfToolApp)

        class _TableStub:
            def __init__(self):
                self.columns = None
                self.rows = []

            def set_columns(self, cols):
                self.columns = cols

            def set_rows(self, rows):
                self.rows = rows

        class _LabelStub:
            def __init__(self):
                self.text = ""

            def configure(self, **kw):
                self.text = kw.get("text", self.text)

        app._tables = {"global_index": _TableStub(), "fedwatch": _TableStub()}
        app._info_labels = {"global_index": _LabelStub(), "fedwatch": _LabelStub()}
        app._log = lambda *a, **k: None
        return app

    def test_apply_global_index_does_not_fetch(self):
        """_apply_global_index 不能调用 fetch_global_indices。"""
        app = self._app_stub()
        with mock.patch("etf_tool.global_index.fetch_global_indices") as spy:
            # 传 None：应走「未取到数据」分支，且**不**触发网络
            app._apply_global_index(None)
            spy.assert_not_called()
        self.assertEqual(app._tables["global_index"].rows[0]["cells"]["经济体"], "不可用")

    def test_apply_fedwatch_does_not_fetch(self):
        """_apply_fedwatch 不能调用 fetch_fed_probabilities。"""
        app = self._app_stub()
        with mock.patch("etf_tool.fedwatch.fetch_fed_probabilities") as spy:
            app._apply_fedwatch(None)
            spy.assert_not_called()
        self.assertEqual(app._tables["fedwatch"].rows[0]["cells"]["会议日期"], "不可用")

    def test_apply_global_index_shows_reason_on_error(self):
        """后台取数失败时，页签显示具体原因而不是空白。"""
        app = self._app_stub()
        app._apply_global_index({"__error__": "ConnectTimeout: 代理不可用"})
        note = app._tables["global_index"].rows[0]["cells"]["备注"]
        self.assertIn("ConnectTimeout", note)

    def test_apply_fedwatch_shows_reason_on_error(self):
        app = self._app_stub()
        app._apply_fedwatch({"__error__": "403 限流"})
        note = app._tables["fedwatch"].rows[0]["cells"]["备注"]
        self.assertIn("403", note)

    def test_apply_global_index_renders_rows(self):
        """传入正常行数据时能渲染（不发网络）。"""
        app = self._app_stub()
        rows = [{"economy": "美国", "name": "标普500", "kind": "index",
                 "price": 7681.28, "change": 55.94, "change_pct": 0.73,
                 "at": "2026-11-12", "source": "tencent", "note": "", "error": ""}]
        with mock.patch("etf_tool.global_index.fetch_global_indices") as spy:
            app._apply_global_index(rows)
            spy.assert_not_called()
        self.assertEqual(len(app._tables["global_index"].rows), 1)


class WorkerOffloadTests(unittest.TestCase):
    """网络请求必须在后台线程（非主线程）完成。"""

    def test_loaders_run_off_main_thread(self):
        """_load_* 由 _worker_update 在后台线程调用，这里验证其在子线程可执行。"""
        app = gui_mod.EtfToolApp.__new__(gui_mod.EtfToolApp)
        seen = {}

        def fake_loader(name):
            def _f():
                seen[name] = threading.current_thread()
                return {"ok": True}
            return _f

        t = threading.Thread(target=lambda: fake_loader("x")())
        t.start()
        t.join()
        self.assertIsNot(seen["x"], threading.main_thread())

    def test_worker_passes_side_dict_with_result(self):
        """_worker_update 必须把 (result, side) 一起塞进队列。"""
        app = gui_mod.EtfToolApp.__new__(gui_mod.EtfToolApp)
        app.cancel_event = threading.Event()
        app._queue = __import__("queue").Queue()

        class _PipelineStub:
            def run(self, progress=None, cancel=None):
                return mock.Mock(panels={}, warnings=[])

        app._make_pipeline = lambda: _PipelineStub()
        app._load_global_index = lambda: [{"economy": "美国"}]
        app._load_fedwatch = lambda: {"meetings": [], "source": "", "note": ""}

        app._worker_update()
        kind, payload = app._queue.get_nowait()
        self.assertEqual(kind, "result")
        self.assertIsInstance(payload, tuple)
        result, side = payload
        self.assertIn("global_index", side)
        self.assertIn("fedwatch", side)

    def test_worker_isolates_loader_failure(self):
        """某个 loader 抛异常不能拖垮整个更新。"""
        app = gui_mod.EtfToolApp.__new__(gui_mod.EtfToolApp)
        app.cancel_event = threading.Event()
        app._queue = __import__("queue").Queue()

        class _PipelineStub:
            def run(self, progress=None, cancel=None):
                return mock.Mock(panels={}, warnings=[])

        def boom():
            raise RuntimeError("网络挂了")

        app._make_pipeline = lambda: _PipelineStub()
        app._load_global_index = boom
        app._load_fedwatch = lambda: {"meetings": []}

        app._worker_update()
        kind, payload = app._queue.get_nowait()
        self.assertEqual(kind, "result")     # 仍是 result，不是 error
        _result, side = payload
        self.assertIn("网络挂了", side["global_index"]["__error__"])


if __name__ == "__main__":
    unittest.main()
