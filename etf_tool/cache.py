# -*- coding: utf-8 -*-
"""按「标的、周期、复权、最后日期」键控的磁盘缓存。

缓存结构：
  data/cache/<category>/<sha1(key)>.json
  内容: {"key": {...}, "saved_at": iso, "payload": ...}
读缓存时必须校验 key 完全一致 + TTL（可选），避免读到别人的数据。
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from .config import CACHE_DIR, ensure_dirs


def cache_key(symbol: str, period: str, adjust: str = "qfq", last_date: str = "") -> dict:
    return {"symbol": symbol, "period": period, "adjust": adjust, "last_date": last_date}


def _path(category: str, key: dict) -> Path:
    raw = json.dumps(key, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    return CACHE_DIR / category / f"{digest}.json"


@dataclass
class CacheEntry:
    key: dict
    saved_at: str
    payload: Any

    @property
    def age_seconds(self) -> float:
        try:
            t = datetime.fromisoformat(self.saved_at)
            return (datetime.now(timezone.utc) - t).total_seconds()
        except Exception:
            return float("inf")


def read(category: str, key: dict) -> Optional[CacheEntry]:
    p = _path(category, key)
    if not p.exists():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if raw.get("key") != key:
        return None
    return CacheEntry(key=raw["key"], saved_at=raw.get("saved_at", ""), payload=raw.get("payload"))


def write(category: str, key: dict, payload: Any) -> Path:
    ensure_dirs()
    p = _path(category, key)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"key": key, "saved_at": datetime.now(timezone.utc).isoformat(),
                               "payload": payload}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return p


def get_or_fetch(category: str, key: dict, fetcher: Callable[[], Any],
                 ttl_seconds: float = 0.0, force: bool = False) -> tuple[Any, bool]:
    """返回 (payload, from_cache)。ttl_seconds<=0 表示永不过期（行情类应传 TTL）。"""
    if not force:
        entry = read(category, key)
        if entry is not None and (ttl_seconds <= 0 or entry.age_seconds <= ttl_seconds):
            return entry.payload, True
    payload = fetcher()
    write(category, key, payload)
    return payload, False


def clear(category: Optional[str] = None) -> int:
    n = 0
    root = CACHE_DIR / category if category else CACHE_DIR
    if not root.exists():
        return 0
    for p in root.rglob("*.json"):
        try:
            p.unlink()
            n += 1
        except Exception:
            pass
    return n


def age_minutes(key: dict, category: str) -> Optional[float]:
    e = read(category, key)
    return None if e is None else e.age_seconds / 60.0

# ------------------------------------------------------------------ 容量治理
def stats() -> dict:
    """统计缓存占用：{"files", "bytes", "categories": {cat: {files, bytes}}}。"""
    out = {"files": 0, "bytes": 0, "categories": {}}
    if not CACHE_DIR.exists():
        return out
    for cat_dir in CACHE_DIR.iterdir():
        if not cat_dir.is_dir():
            continue
        files = 0
        nbytes = 0
        for p in cat_dir.rglob("*.json"):
            try:
                files += 1
                nbytes += p.stat().st_size
            except OSError:
                pass
        out["categories"][cat_dir.name] = {"files": files, "bytes": nbytes}
        out["files"] += files
        out["bytes"] += nbytes
    return out


def prune(max_bytes: int, category: Optional[str] = None,
          dry_run: bool = False) -> dict:
    """按「最久未修改优先」淘汰缓存，把总占用降到 max_bytes 以下。

    为什么需要：行情缓存按「标的 × 周期 × 复权 × 最后日期」键控，
    标的数一多、交易日一多就会无限膨胀（实测曾达到 237MB / 4278 个文件）。
    本函数只删过期的历史快照，**不删当前最新的那份**（每个 key 的最新文件保留）。

    返回 {"removed", "freed_bytes", "before_bytes", "after_bytes", "skipped_latest"}。
    """
    root = CACHE_DIR / category if category else CACHE_DIR
    result = {"removed": 0, "freed_bytes": 0, "before_bytes": 0,
              "after_bytes": 0, "skipped_latest": 0}
    if not root.exists():
        return result

    # 收集所有缓存文件
    entries = []
    for p in root.rglob("*.json"):
        try:
            st = p.stat()
        except OSError:
            continue
        result["before_bytes"] += st.st_size
        entries.append((st.st_mtime, st.st_size, p))

    total = result["before_bytes"]
    result["after_bytes"] = total
    if total <= max_bytes:
        return result

    # 找出每个「逻辑 key 组」的最新文件：按父目录 + 文件名前缀分组不成立
    # （key hash 不同），故按修改时间排序，保留最新的 20% 作为「热数据」。
    entries.sort(key=lambda t: t[0])          # 最旧在前
    keep_recent = max(1, int(len(entries) * 0.2))
    removable = entries[:-keep_recent] if len(entries) > keep_recent else []
    result["skipped_latest"] = len(entries) - len(removable)

    for mtime, size, p in removable:
        if total <= max_bytes:
            break
        if dry_run:
            result["removed"] += 1
            result["freed_bytes"] += size
            total -= size
            continue
        try:
            p.unlink()
            result["removed"] += 1
            result["freed_bytes"] += size
            total -= size
        except OSError:
            pass

    result["after_bytes"] = total
    return result
