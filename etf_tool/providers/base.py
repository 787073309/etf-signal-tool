# -*- coding: utf-8 -*-
"""Provider 基类与注册表。

约定：
* 每个 provider 声明 `name` 与 `categories`（它负责的数据类别）。
* 方法签名固定，便于 datasource 做 chain 编排与故障注入测试。
* provider 直接抛错误分类异常（NetworkError/ParseError/StaleDataError/ProviderError），
  由 datasource 统一记录到 SourceStatus。
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from ..config import DataConfig
from ..errors import ProviderError
from ..http_client import HttpClient


class BaseProvider:
    name = "base"
    categories = ()

    def __init__(self, cfg: Optional[DataConfig] = None, http: Optional[HttpClient] = None):
        self.cfg = cfg or DataConfig()
        self.http = http or HttpClient(self.cfg)
        self.disabled_reason = ""      # 故障注入测试用
        self.available = True

    # 故障注入：测试把某 provider 置为不可用，验证自动切备源
    def set_unavailable(self, reason: str = "injected failure") -> None:
        self.available = False
        self.disabled_reason = reason

    def set_available(self) -> None:
        self.available = True
        self.disabled_reason = ""

    def _guard(self) -> None:
        if not self.available:
            raise ProviderError(f"provider 已被故障注入禁用：{self.disabled_reason}",
                                provider=self.name)

    def timed(self):
        return _Timer()


class _Timer:
    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.elapsed_ms = (time.perf_counter() - self.t0) * 1000.0
        return False


class ProviderRegistry:
    """按数据类别维护 provider chain（主源在前）。"""

    def __init__(self):
        self._chains: Dict[str, List[BaseProvider]] = {}

    def register(self, category: str, provider: BaseProvider, primary: bool = False) -> None:
        chain = self._chains.setdefault(category, [])
        if primary:
            chain.insert(0, provider)
        else:
            chain.append(provider)

    def chain(self, category: str) -> List[BaseProvider]:
        return list(self._chains.get(category, []))

    def categories(self) -> List[str]:
        return sorted(self._chains)

    def describe(self) -> Dict[str, List[str]]:
        return {cat: [p.name for p in chain] for cat, chain in self._chains.items()}
