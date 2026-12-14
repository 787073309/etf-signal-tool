#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键启动入口（放在项目根目录，双击或命令行都可用）。

为什么需要它：
    etf_tool 是一个**包**，包内模块用相对导入（from .config import ...）。
    因此不能用 "python etf_tool/macro.py" 这种「直接跑某个文件」的方式启动，
    必须用 "python -m etf_tool.main" 从项目根目录以模块方式运行。
    本脚本帮你把这两件事都做好：切到项目根目录 + 补 sys.path + 调 main()。

用法：
    python run_tool.py                 启动 GUI
    python run_tool.py --self-check    不开窗自检
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _configure_stdio() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def main(argv=None) -> int:
    _configure_stdio()
    # 1) 项目根目录进 sys.path，保证无论在哪个目录调用都能 import etf_tool
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    # 2) 切到项目根目录，保证相对路径（universe.json / reports / data）都正确
    try:
        os.chdir(ROOT)
    except Exception:
        pass
    # 3) 依赖自检，缺失时给出可照抄的修复命令（不静默失败）
    missing = []
    for mod, pip_name in (("requests", "requests"), ("openpyxl", "openpyxl")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pip_name)
    if missing:
        print("缺少依赖：" + "、".join(missing), file=sys.stderr)
        print("请先执行：  python -m pip install " + " ".join(missing), file=sys.stderr)
        return 2
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("当前 Python 缺少 tkinter（GUI 必需）。", file=sys.stderr)
        print("Windows 官方安装包默认自带；若使用精简版 Python，请改装官方版本。", file=sys.stderr)
        return 2

    from etf_tool.main import main as tool_main
    return tool_main(list(argv) if argv is not None else sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
