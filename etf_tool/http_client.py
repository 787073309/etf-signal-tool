# -*- coding: utf-8 -*-
"""统一 HTTP 客户端：超时、重试、限速、UA、编码、代理、结构化错误。

所有 provider 必须通过它发请求，禁止各自 requests.get（保证 3.2 节的硬要求可审计）。
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import requests

from .config import DataConfig
from .errors import NetworkError, ParseError


class _RateLimiter:
    """按 provider 名字令牌桶限速（跨线程安全）。"""

    def __init__(self, rate_per_sec: float):
        self.min_interval = 0.0 if rate_per_sec <= 0 else 1.0 / rate_per_sec
        self._last: Dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            last = self._last.get(key, 0.0)
            delta = now - last
            if delta < self.min_interval:
                time.sleep(self.min_interval - delta)
            self._last[key] = time.monotonic()


class HttpClient:
    def __init__(self, cfg: Optional[DataConfig] = None):
        self.cfg = cfg or DataConfig()
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": self.cfg.user_agent,
                                      "Accept": "*/*",
                                      "Connection": "keep-alive"})
        self._limiter = _RateLimiter(self.cfg.rate_limit_per_sec)
        self.request_count = 0
        self._count_lock = threading.Lock()

    # ------------------------------------------------------------ 核心
    def request(self, url: str, *, params=None, headers=None, timeout=None,
                encoding=None, provider: str = "generic", category: str = "generic",
                method: str = "GET", data=None) -> requests.Response:
        last_exc: Optional[Exception] = None
        attempts = max(1, self.cfg.retries + 1)
        for attempt in range(attempts):
            self._limiter.wait(provider)
            try:
                with self._count_lock:
                    self.request_count += 1
                resp = self._session.request(
                    method, url, params=params, data=data, headers=headers,
                    timeout=timeout or self.cfg.timeout, proxies=self.cfg.proxies)
                if resp.status_code >= 500 and attempt < attempts - 1:
                    last_exc = NetworkError(f"HTTP {resp.status_code}", category=category,
                                            provider=provider, url=resp.url)
                    time.sleep(self.cfg.retry_backoff * (attempt + 1))
                    continue
                if encoding:
                    resp.encoding = encoding
                return resp
            except requests.RequestException as exc:
                last_exc = NetworkError(f"{type(exc).__name__}: {exc}", category=category,
                                        provider=provider, url=url)
                if attempt < attempts - 1:
                    time.sleep(self.cfg.retry_backoff * (attempt + 1))
        raise last_exc or NetworkError("未知网络错误", category=category, provider=provider, url=url)

    # ------------------------------------------------------------ 便捷方法
    def get_text(self, url: str, *, params=None, headers=None, encoding=None,
                 provider="generic", category="generic", timeout=None, ok_codes=(200,)) -> str:
        resp = self.request(url, params=params, headers=headers, encoding=encoding,
                            provider=provider, category=category, timeout=timeout)
        if resp.status_code not in ok_codes:
            raise NetworkError(f"HTTP {resp.status_code}", category=category,
                               provider=provider, url=resp.url,
                               detail={"body": resp.text[:200]})
        return resp.text

    def get_json(self, url: str, *, params=None, headers=None, encoding=None,
                 provider="generic", category="generic", timeout=None) -> Any:
        text = self.get_text(url, params=params, headers=headers, encoding=encoding,
                             provider=provider, category=category, timeout=timeout)
        try:
            return json.loads(text)
        except Exception as exc:
            raise ParseError(f"JSON 解析失败：{exc}", category=category, provider=provider,
                             url=url, detail={"head": text[:200]}) from exc

    def get_jsonp(self, url: str, *, params=None, headers=None, encoding=None,
                  provider="generic", category="generic", timeout=None,
                  strip=(r"^[^(]*\(", r"\)[^)]*$")) -> Any:
        text = self.get_text(url, params=params, headers=headers, encoding=encoding,
                             provider=provider, category=category, timeout=timeout)
        import re
        body = text.strip()
        for i, pattern in enumerate(strip):
            if i == 0:
                m = re.search(pattern, body, re.S)
                if m:
                    body = body[m.end():]
                    continue
            m = re.search(pattern, body, re.S)
            if m:
                body = body[:m.start()]
        try:
            return json.loads(body)
        except Exception as exc:
            raise ParseError(f"JSONP 解析失败：{exc}", category=category, provider=provider,
                             url=url, detail={"head": text[:200]}) from exc

    @staticmethod
    def build_url(base: str, **kw) -> str:
        return base + ("?" + urlencode(kw) if kw else "")
