# -*- coding: utf-8 -*-
"""数据源状态记录：源、耗时、命中、失败原因、数据时间（TASK 3.2 / 验收 9）。"""
from __future__ import annotations

import json
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .config import SOURCE_STATUS_PATH
from .models import SourceAttempt


class SourceStatus:
    def __init__(self):
        self._lock = threading.Lock()
        self._rows: List[SourceAttempt] = []
        self.started_at = datetime.now().astimezone().isoformat()

    def record(self, category: str, provider: str, ok: bool, elapsed_ms: float = 0.0,
               hit: bool = False, error: Optional[BaseException] = None, data_time: str = "",
               url: str = "", note: str = "") -> SourceAttempt:
        kind = getattr(error, "kind", "") if error is not None else ""
        row = SourceAttempt(category=category, provider=provider, ok=ok,
                            elapsed_ms=round(elapsed_ms, 1), hit=hit, error_kind=kind,
                            error_message=(str(error)[:400] if error is not None else ""),
                            data_time=str(data_time or ""), url=url, note=note)
        with self._lock:
            self._rows.append(row)
        return row

    @property
    def rows(self) -> List[SourceAttempt]:
        with self._lock:
            return list(self._rows)

    def by_category(self) -> Dict[str, List[SourceAttempt]]:
        out: Dict[str, List[SourceAttempt]] = {}
        for r in self.rows:
            out.setdefault(r.category, []).append(r)
        return out

    def summary(self) -> Dict[str, int]:
        rows = self.rows
        return {"attempts": len(rows), "ok": sum(1 for r in rows if r.ok),
                "failed": sum(1 for r in rows if not r.ok),
                "hits": sum(1 for r in rows if r.hit)}

    def to_dict(self) -> Dict:
        return {"generated_at": datetime.now().astimezone().isoformat(),
                "started_at": self.started_at,
                "summary": self.summary(),
                "rows": [asdict(r) for r in self.rows]}

    def save(self, path: Optional[Path] = None) -> Path:
        p = Path(path) if path else SOURCE_STATUS_PATH
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def reset(self) -> None:
        with self._lock:
            self._rows.clear()
