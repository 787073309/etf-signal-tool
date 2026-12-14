#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测试入口（标准库 unittest，本机无 pytest）。

用法：
    python run_tests.py                # 发现并运行 etf_tool/tests 下全部用例
    python run_tests.py trend macd     # 只运行名字包含这些关键字的用例
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main(argv):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "etf_tool" / "tests"), pattern="test_*.py",
                            top_level_dir=str(ROOT))
    if argv:
        selected = unittest.TestSuite()
        for test in _iter(suite):
            name = test.id().lower()
            if any(k.lower() in name for k in argv):
                selected.addTest(test)
        suite = selected
        if suite.countTestCases() == 0:
            print(f"没有匹配的用例：{argv}")
            return 2
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def _iter(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter(item)
        else:
            yield item


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
