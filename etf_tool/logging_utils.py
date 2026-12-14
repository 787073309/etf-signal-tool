# -*- coding: utf-8 -*-
"""日志与审计：控制台 + 文件，中文输出安全。"""
from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

from .config import DATA_DIR, ensure_dirs

_LOGGER = None


def setup(level: int = logging.INFO, log_file: Path | None = None, name: str = "etf_tool") -> logging.Logger:
    global _LOGGER
    if _LOGGER is not None:
        return _LOGGER
    try:  # 控制台中文
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.propagate = False
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s | %(message)s", "%H:%M:%S")

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    if log_file is None:
        ensure_dirs()
        log_file = DATA_DIR / "logs" / f"etf_tool_{datetime.now():%Y%m%d}.log"
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except Exception:
        pass
    _LOGGER = logger
    return logger


def get_logger(name: str = "etf_tool") -> logging.Logger:
    return setup() if _LOGGER is None else _LOGGER.getChild(name) if name != "etf_tool" else _LOGGER
