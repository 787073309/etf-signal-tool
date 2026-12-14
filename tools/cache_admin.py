# -*- coding: utf-8 -*-
"""缓存容量管理 CLI。

用法：
    python tools/cache_admin.py stats                 # 查看缓存占用
    python tools/cache_admin.py prune                 # 压到默认上限（512MB）
    python tools/cache_admin.py prune --max-mb 100    # 压到 100MB
    python tools/cache_admin.py prune --dry-run       # 只报告，不删除
    python tools/cache_admin.py clear                 # 全部清空（危险）
    python tools/cache_admin.py clear --category kline_weekly
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from etf_tool import cache  # noqa: E402


def _mb(n: int) -> str:
    return "%.1f MB" % (n / 1024 / 1024)


def cmd_stats(_args) -> int:
    s = cache.stats()
    print("缓存位置: %s" % cache.CACHE_DIR)
    print("总文件数: %d" % s["files"])
    print("总占用  : %s" % _mb(s["bytes"]))
    if not s["categories"]:
        print("（空）")
        return 0
    print()
    print("%-24s %8s %12s" % ("分类", "文件数", "占用"))
    print("-" * 48)
    for cat, v in sorted(s["categories"].items(), key=lambda x: -x[1]["bytes"]):
        print("%-24s %8d %12s" % (cat, v["files"], _mb(v["bytes"])))
    return 0


def cmd_prune(args) -> int:
    max_bytes = int(args.max_mb * 1024 * 1024)
    before = cache.stats()
    print("清理前: %d 个文件, %s" % (before["files"], _mb(before["bytes"])))
    print("目标上限: %s%s" % (_mb(max_bytes), "（dry-run，不实际删除）" if args.dry_run else ""))
    r = cache.prune(max_bytes=max_bytes, dry_run=args.dry_run)
    print()
    print("删除文件: %d" % r["removed"])
    print("释放空间: %s" % _mb(r["freed_bytes"]))
    print("保留最新: %d 个" % r["skipped_latest"])
    print("清理后  : %s" % _mb(r["after_bytes"]))
    return 0


def cmd_clear(args) -> int:
    if not args.yes:
        print("危险操作：将删除%s的全部缓存。" % ("「%s」" % args.category if args.category else ""))
        print("确认请加 --yes")
        return 2
    n = cache.clear(args.category)
    print("已删除 %d 个缓存文件" % n)
    return 0


def main(argv) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="缓存容量管理")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("stats", help="查看缓存占用").set_defaults(fn=cmd_stats)

    p_prune = sub.add_parser("prune", help="按容量淘汰最旧缓存")
    p_prune.add_argument("--max-mb", type=float, default=512.0, help="上限（MB），默认 512")
    p_prune.add_argument("--dry-run", action="store_true", help="只报告不删除")
    p_prune.set_defaults(fn=cmd_prune)

    p_clear = sub.add_parser("clear", help="清空缓存（需 --yes）")
    p_clear.add_argument("--category", default=None, help="只清某个分类")
    p_clear.add_argument("--yes", action="store_true", help="确认执行")
    p_clear.set_defaults(fn=cmd_clear)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
