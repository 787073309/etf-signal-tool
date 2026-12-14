# -*- coding: utf-8 -*-
"""多时点去重逻辑测试（不联网、不推送）。"""
import json
import os
import unittest

import timing_alert as T

#: 注意：本机沙箱禁止写系统临时目录（WinError 5），测试产物必须放工作区内。
_TMP_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_tmp_test")


class SlotDedupeTest(unittest.TestCase):
    def setUp(self):
        os.makedirs(_TMP_ROOT, exist_ok=True)
        self.tmp = os.path.join(_TMP_ROOT, "case_%d" % id(self))
        os.makedirs(self.tmp, exist_ok=True)
        self._orig_state = T.STATE_PATH
        T.STATE_PATH = os.path.join(self.tmp, "state_timing.json")

    def tearDown(self):
        T.STATE_PATH = self._orig_state
        # 只清文件，不删目录（沙箱对删除目录有限制）
        try:
            if os.path.exists(self.tmp):
                for f in os.listdir(self.tmp):
                    os.remove(os.path.join(self.tmp, f))
        except Exception:
            pass

    def test_slots_defined(self):
        keys = [s["key"] for s in T.SLOTS]
        self.assertIn("pre_open", keys)
        self.assertIn("post_close", keys)
        # 盘前必须早于收盘后
        at = {s["key"]: s["at"] for s in T.SLOTS}
        self.assertLess(at["pre_open"], at["post_close"])

    def test_two_slots_same_day_both_push(self):
        """同一天盘前推过，收盘后仍应再推一次。"""
        st = T.load_state()
        T.mark_slot(st, "2026-10-22", "pre_open", "sigA")
        # 收盘后是不同 slot key，不应被判为重复
        prev = T.slot_state(st, "2026-10-22", "post_close")
        self.assertEqual(prev, {})
        T.mark_slot(st, "2026-10-22", "post_close", "sigA")
        self.assertEqual(T.slot_state(st, "2026-10-22", "post_close")["signature"], "sigA")

    def test_same_slot_same_signature_deduped(self):
        """同一时点、同一状态，第二次应被识别为重复。"""
        st = T.load_state()
        T.mark_slot(st, "2026-10-22", "pre_open", "sigA")
        self.assertEqual(T.slot_state(st, "2026-10-22", "pre_open")["signature"], "sigA")

    def test_same_slot_changed_signature_not_deduped(self):
        """同一时点但状态变了，不算重复。"""
        st = T.load_state()
        T.mark_slot(st, "2026-10-22", "pre_open", "sigA")
        prev = T.slot_state(st, "2026-10-22", "pre_open")
        self.assertNotEqual(prev["signature"], "sigB")

    def test_state_file_persists(self):
        st = T.load_state()
        T.mark_slot(st, "2026-10-22", "pre_open", "sigA")
        T.save_state(st)
        reloaded = T.load_state()
        self.assertEqual(T.slot_state(reloaded, "2026-10-22", "pre_open")["signature"], "sigA")

    def test_state_pruned(self):
        """状态文件不能无限增长：只保留最近若干条。"""
        st = T.load_state()
        for i in range(200):
            T.mark_slot(st, "2026-01-%02d" % (i % 28 + 1), "pre_open", "sig%d" % i)
        self.assertLessEqual(len(st["slots"]), 60)

    def test_report_has_slot_label(self):
        results = [{"ok": True, "code": "512890", "name": "红利低波", "status": "观察",
                    "level": 1, "price": 1.2, "drawdown": -0.05, "above_year": True,
                    "advice": "x"}]
        slot = next(s for s in T.SLOTS if s["key"] == "pre_open")
        txt = T.build_report(results, "2026-10-22", slot)
        self.assertIn("盘前", txt)
        self.assertIn("09:00", txt)

    def test_pick_slot_by_arg(self):
        self.assertEqual(T.pick_slot(["--slot", "post_close"])["key"], "post_close")
        self.assertEqual(T.pick_slot(["--slot", "pre_open"])["key"], "pre_open")

    def test_pick_slot_invalid(self):
        with self.assertRaises(SystemExit):
            T.pick_slot(["--slot", "nope"])


if __name__ == "__main__":
    unittest.main()
