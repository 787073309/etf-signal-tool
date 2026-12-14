# -*- coding: utf-8 -*-
"""统一错误分类。

要求（TASK 第4节）：网络错误、解析错误、陈旧错误、数据不足错误必须分类。
禁止把失败伪装成成功（例如返回 0 或空字符串冒充真实值）。
"""


class EtfToolError(Exception):
    """所有自定义异常的基类。"""

    kind = "error"
    label = "错误"

    def __init__(self, message, *, category=None, provider=None, url=None, detail=None):
        super().__init__(message)
        self.message = message
        self.category = category          # 数据类别：quote/kline/profile/macro/prediction...
        self.provider = provider          # 数据源名称
        self.url = url
        self.detail = detail or {}

    def to_dict(self):
        return {
            "kind": self.kind,
            "label": self.label,
            "category": self.category,
            "provider": self.provider,
            "url": self.url,
            "message": self.message,
            "detail": self.detail,
        }

    def __str__(self):
        head = f"[{self.label}]"
        if self.category:
            head += f"[{self.category}]"
        if self.provider:
            head += f"[{self.provider}]"
        return f"{head} {self.message}"


class NetworkError(EtfToolError):
    kind, label = "network", "网络错误"


class ParseError(EtfToolError):
    kind, label = "parse", "解析错误"


class StaleDataError(EtfToolError):
    """能连通但时间戳停更（超过 N 个交易日）。"""

    kind, label = "stale", "陈旧数据错误"


class DataInsufficientError(EtfToolError):
    """K线数量不足以计算（例如不足 300 根无法算 MA250）。"""

    kind, label = "insufficient", "数据不足"


class ProviderError(EtfToolError):
    """数据源返回了可解析但不满足业务要求的响应（字段缺失/空结果）。"""

    kind, label = "provider", "数据源错误"


class AllProvidersFailedError(EtfToolError):
    """provider chain 全部失败：必须带类别、源名称、逐源失败原因。"""

    kind, label = "all_failed", "全部数据源失败"

    def __init__(self, message, *, category, attempts, **kw):
        super().__init__(message, category=category, **kw)
        self.attempts = list(attempts)

    def to_dict(self):
        d = super().to_dict()
        d["attempts"] = [a.to_dict() if hasattr(a, "to_dict") else a for a in self.attempts]
        return d


ERROR_KINDS = {
    "network": NetworkError,
    "parse": ParseError,
    "stale": StaleDataError,
    "insufficient": DataInsufficientError,
    "provider": ProviderError,
    "all_failed": AllProvidersFailedError,
}
