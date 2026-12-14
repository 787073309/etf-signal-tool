# -*- coding: utf-8 -*-
"""程序入口（TASK 阶段 7）：启动 Tkinter GUI，或做无界面自检。

用法：
    python -X utf8 -m etf_tool.main                  # 启动 GUI
    python -X utf8 -m etf_tool.main --self-check     # 不开窗：构建 Pipeline，打印
                                                     # universe / 配置 / 分组数量后退出

退出码：0 成功；1 未预期异常；2 自检失败（Pipeline 无法构建或 universe 无法加载）。
控制台中文建议使用 python -X utf8；代码内也会对 stdout/stderr 做 reconfigure。
"""
from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path
from typing import List, Optional, Sequence, Tuple


def _configure_stdio() -> None:
    """控制台中文：尽量把 stdout/stderr 切成 UTF-8（Windows 建议配合 python -X utf8）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m etf_tool.main",
        description="境外 ETF 牛熊信号工具（Tkinter 本地研究面板；仅研究用途，不构成投资建议）")
    parser.add_argument("--self-check", action="store_true",
                        help="不开窗：构建 Pipeline，打印 universe/配置/分组数量后退出")
    return parser


# =========================================================================== 自检
def _read_universe_counts(pipeline) -> Tuple[Optional[dict], List[Tuple[str, int]]]:
    """读取 universe 分组数量（不联网：只读磁盘上的 universe.json 或 config 退化清单）。"""
    from .config import GROUP_ORDER

    universe = pipeline.load_universe()
    groups = universe.get("groups") or {}
    counts = [(key, len(groups.get(key) or [])) for key in list(GROUP_ORDER) + ["index"]]
    return universe, counts


def self_check() -> int:
    """构建 Pipeline 并打印诊断信息；失败时给出清晰原因与非零退出码。"""
    from . import config
    from .config import DEFAULT, DISCLAIMER, GROUP_LABELS, GROUP_ORDER, REQUIRED_EXAMPLES

    print("=== etf_tool 自检（--self-check，不开窗、不联网）===")
    print(f"Python        : {sys.version.split()[0]} ({sys.platform})")
    print(f"项目目录      : {config.PROJECT_DIR}")
    print(f"universe.json : {config.UNIVERSE_PATH}"
          f"（{'存在' if config.UNIVERSE_PATH.exists() else '不存在'}）")
    print(f"缓存目录      : {config.CACHE_DIR}")
    print(f"报告目录      : {config.REPORT_DIR}")

    # ---------------------------------------------------------------- 依赖
    deps: List[str] = []
    for name in ("requests", "openpyxl"):
        try:
            module = __import__(name)
            deps.append(f"{name}={getattr(module, '__version__', '?')}")
        except Exception as exc:
            deps.append(f"{name}=缺失（{type(exc).__name__}）")
    try:
        import tkinter
        deps.append(f"tkinter=Tk {tkinter.TkVersion}")
    except Exception as exc:
        deps.append(f"tkinter=缺失（{type(exc).__name__}）")
    print("依赖          : " + ", ".join(deps))

    # ---------------------------------------------------------------- 配置摘要
    print("\n--- 配置摘要（config.DEFAULT）---")
    print(f"数据  : timeout={DEFAULT.data.timeout}s retries={DEFAULT.data.retries} "
          f"workers={DEFAULT.data.workers} kline_bars={DEFAULT.data.kline_bars} "
          f"max_stale_trading_days={DEFAULT.data.max_stale_trading_days}")
    print(f"代理  : {'已设置（来自 ETF_TOOL_PROXY）' if DEFAULT.data.proxy else '未设置'}")
    print(f"趋势  : min_bars={DEFAULT.trend.min_bars} MA{DEFAULT.trend.short_days}/"
          f"MA{DEFAULT.trend.year_days} 年线斜率窗口={DEFAULT.trend.year_slope_days}日")
    print(f"MACD  : EMA{DEFAULT.macd.fast}/{DEFAULT.macd.slow}/DEA{DEFAULT.macd.signal} "
          f"pivot左右各{DEFAULT.macd.pivot_left}/{DEFAULT.macd.pivot_right} 有效期 日"
          f"{DEFAULT.macd.daily_expiry_bars}/周{DEFAULT.macd.weekly_expiry_bars} 根")
    print(f"缠论  : MA{DEFAULT.chan.fast}/MA{DEFAULT.chan.slow} 盘整>={DEFAULT.chan.consolidation_bars}日 "
          f"min_bars={DEFAULT.chan.min_bars}")
    print(f"页签顺序: {' → '.join(GROUP_LABELS[g] for g in GROUP_ORDER)} → 指数跟踪 → 宏观参考 → 预测市场 → 数据源状态")

    # ---------------------------------------------------------------- Pipeline
    print("\n--- Pipeline / universe ---")
    failed = False
    universe = None
    try:
        from .pipeline import Pipeline
        pipeline = Pipeline()
        universe, counts = _read_universe_counts(pipeline)
        group_names = pipeline.group_names()
    except Exception as exc:
        failed = True
        print(f"[失败] 无法构建 Pipeline：{type(exc).__name__}: {exc}")
        print("       这通常表示 etf_tool/pipeline.py 尚未就绪或其中存在错误。")
        print("       详细堆栈：")
        for line in traceback.format_exc().rstrip().splitlines():
            print("       " + line)
        print("\n结论：FAILED（Pipeline 不可用，GUI 的「更新数据」按钮会显示同样的失败原因）")
        return 2

    generated_at = universe.get("generated_at")
    degraded = bool(universe.get("degraded"))
    print(f"universe 生成时间: {generated_at or '无（未运行 build_universe.py）'}")
    if degraded:
        print(f"[警告] 已退化：{universe.get('degraded_reason', 'universe.json 缺失，使用 config 硬编码清单')}")
    print(f"Pipeline.group_names(): {', '.join(group_names) if group_names else '（空）'}")

    instruments = universe.get("instruments") or []
    print(f"\n--- 分组数量（universe.instruments 共 {len(instruments)} 个）---")
    total = 0
    for key, count in counts:
        label = GROUP_LABELS.get(key, key)
        total += count
        print(f"  {label:<14} {key:<18} {count:>4} 个")
    print(f"  {'合计':<14} {'':<18} {total:>4} 个")

    # ---------------------------------------------------------------- 覆盖检查
    print("\n--- 覆盖检查（任务书要求必须覆盖的代码）---")
    codes = {str(row.get("code")) for row in instruments}
    missing_examples = [c for c in REQUIRED_EXAMPLES if c not in codes]
    missing_dividend = [item["code"] for item in config.DIVIDEND_LOW_VOL if item["code"] not in codes]
    print(f"  境外/商品示例 {list(REQUIRED_EXAMPLES)}: "
          f"{'全部覆盖' if not missing_examples else '缺少 ' + ', '.join(missing_examples)}")
    print(f"  红利低波 8 只: "
          f"{'全部覆盖' if not missing_dividend else '缺少 ' + ', '.join(missing_dividend)}")
    try:
        from .index_tracker import index_instruments
        index_items = index_instruments()
        print(f"  10 个宽基指数: {len(index_items)} 个（"
              + "、".join(i.name for i in index_items) + "）")
    except Exception as exc:
        print(f"  [失败] index_tracker 不可用：{type(exc).__name__}: {exc}")

    print("\n--- 说明 ---")
    print("  * 自检不联网：宏观与 Polymarket 由 DataSource 在 GUI 更新时获取，此处不验证。")
    print(f"  * {DISCLAIMER}")
    print("\n结论：OK（Pipeline 可构建，universe 可加载，分组数量如上）")
    return 0


# =========================================================================== GUI
def run_gui() -> int:
    """启动 Tkinter 主窗口。"""
    try:
        import tkinter as tk
    except Exception as exc:
        print(f"无法导入 tkinter：{type(exc).__name__}: {exc}", file=sys.stderr)
        print("可改用无界面自检：python -X utf8 -m etf_tool.main --self-check", file=sys.stderr)
        return 3
    from .gui import EtfToolApp

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"无法创建 Tk 窗口（可能没有显示设备）：{exc}", file=sys.stderr)
        print("可改用无界面自检：python -X utf8 -m etf_tool.main --self-check", file=sys.stderr)
        return 3

    app = EtfToolApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        if args.self_check:
            return self_check()
        return run_gui()
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"未预期异常：{type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
