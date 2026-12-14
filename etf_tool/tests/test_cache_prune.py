# -*- coding: utf-8 -*-
"""缓存容量治理（prune / stats）离线单测。

背景：cache 按「标的 × 周期 × 复权 × 最后日期」键控，标的变多会无限膨胀
（实测曾达 275MB / 4925 个文件）。prune() 提供按容量淘汰的能力。

注意：本机沙箱禁止写系统临时目录，故测试目录放在工作区内。
"""
from __future__ import annotations

import os
import shutil
import unittest
from pathlib import Path

from etf_tool import cache

#: 测试根目录（工作区内，避免系统 Temp 的写限制）
_TMP_ROOT = Path(__file__).resolve().parent / "_tmp_cache_prune"


class _CacheCase(unittest.TestCase):
    def setUp(self):
        if _TMP_ROOT.exists():
            shutil.rmtree(_TMP_ROOT, ignore_errors=True)
        _TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = _TMP_ROOT
        self._orig = cache.CACHE_DIR
        cache.CACHE_DIR = self.tmp

    def tearDown(self):
        cache.CACHE_DIR = self._orig
        shutil.rmtree(_TMP_ROOT, ignore_errors=True)

    def _mk(self, cat: str, n: int, size: int = 1024):
        d = self.tmp / cat
        d.mkdir(parents=True, exist_ok=True)
        out = []
        for i in range(n):
            p = d / ("f%03d.json" % i)
            p.write_text("x" * size, encoding="utf-8")
            os.utime(p, (1000 + i, 1000 + i))   # i 越小越旧
            out.append(p)
        return out


class StatsTest(_CacheCase):
    def test_counts_files_and_bytes(self):
        self._mk("a", 3, 100)
        self._mk("b", 2, 200)
        s = cache.stats()
        self.assertEqual(s["files"], 5)
        self.assertEqual(s["bytes"], 700)
        self.assertEqual(s["categories"]["a"]["files"], 3)

    def test_empty_cache(self):
        s = cache.stats()
        self.assertEqual(s["files"], 0)
        self.assertEqual(s["bytes"], 0)


class PruneTest(_CacheCase):
    def test_noop_when_under_limit(self):
        self._mk("a", 3, 100)
        r = cache.prune(max_bytes=10 * 1024 * 1024)
        self.assertEqual(r["removed"], 0)
        self.assertEqual(r["freed_bytes"], 0)

    def test_removes_oldest_first(self):
        self._mk("a", 10, 1000)
        r = cache.prune(max_bytes=3000)
        self.assertGreater(r["removed"], 0)
        self.assertLessEqual(r["after_bytes"], 3000)
        remaining = sorted(p.name for p in (self.tmp / "a").glob("*.json"))
        self.assertIn("f009.json", remaining)

    def test_keeps_latest_20_percent(self):
        self._mk("a", 20, 100)
        r = cache.prune(max_bytes=1)
        self.assertGreaterEqual(r["skipped_latest"], 4)

    def test_dry_run_does_not_delete(self):
        self._mk("a", 10, 1000)
        before = set(p.name for p in (self.tmp / "a").glob("*.json"))
        r = cache.prune(max_bytes=1000, dry_run=True)
        after = set(p.name for p in (self.tmp / "a").glob("*.json"))
        self.assertEqual(before, after)
        self.assertGreater(r["removed"], 0)

    def test_empty_cache_is_safe(self):
        r = cache.prune(max_bytes=1024)
        self.assertEqual(r["removed"], 0)
        self.assertEqual(r["before_bytes"], 0)

    def test_specific_category_only(self):
        self._mk("a", 10, 1000)
        self._mk("b", 5, 1000)
        r = cache.prune(max_bytes=2000, category="a")
        self.assertGreater(r["removed"], 0)
        self.assertEqual(len(list((self.tmp / "b").glob("*.json"))), 5)


class ReadWriteTest(_CacheCase):
    def test_write_then_read(self):
        key = cache.cache_key("sh510300", "day", "qfq", "2026-11-12")
        cache.write("kline_daily", key, {"bars": [1, 2, 3]})
        got = cache.read("kline_daily", key)
        self.assertIsNotNone(got)
        self.assertEqual(got.payload, {"bars": [1, 2, 3]})

    def test_read_missing_returns_none(self):
        self.assertIsNone(cache.read("kline_daily", cache.cache_key("nope", "day")))

    def test_key_mismatch_returns_none(self):
        cache.write("c", cache.cache_key("a", "day"), {"v": 1})
        self.assertIsNone(cache.read("c", cache.cache_key("b", "day")))

    def test_get_or_fetch_uses_cache(self):
        calls = []
        def fetcher():
            calls.append(1)
            return {"v": 42}
        key = cache.cache_key("x", "day")
        v1, from1 = cache.get_or_fetch("c", key, fetcher)
        v2, from2 = cache.get_or_fetch("c", key, fetcher)
        self.assertEqual(v1, {"v": 42})
        self.assertFalse(from1)
        self.assertTrue(from2)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
