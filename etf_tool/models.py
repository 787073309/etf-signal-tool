# -*- coding: utf-8 -*-
"""跨模块共享的数据结构（被 datasource / signals / gui / excel 复用）。

约定：
* 所有时间必须带时区；K线时间 = 该交易日的收盘时刻。
* 缺失值用 None 表示，禁止用 0 或空字符串冒充真实值。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from math import isfinite
from typing import Any, Dict, List, Optional


def aware(dt: datetime) -> datetime:
    if not isinstance(dt, datetime) or dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("时间必须带时区")
    return dt


@dataclass(frozen=True)
class Bar:
    """单根K线。at 为该周期收盘时刻（带时区）。"""

    at: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0          # 手（部分源为股，见 provider 归一说明）
    amount: Optional[float] = None  # 成交额（元），不可得为 None

    def validate(self) -> None:
        aware(self.at)
        for v in (self.open, self.high, self.low, self.close):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) or v <= 0:
                raise ValueError(f"OHLC 必须为有限正数：{self.at}")
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high:
            raise ValueError(f"OHLC 高低价关系错误：{self.at}")

    @property
    def date_str(self) -> str:
        return self.at.strftime("%Y-%m-%d")

    def to_row(self) -> Dict[str, Any]:
        return {"at": self.at.isoformat(), "open": self.open, "high": self.high,
                "low": self.low, "close": self.close, "volume": self.volume, "amount": self.amount}

    @staticmethod
    def from_row(row: Dict[str, Any]) -> "Bar":
        amount = row.get("amount")
        return Bar(
            at=datetime.fromisoformat(str(row["at"])),
            open=float(row["open"]), high=float(row["high"]),
            low=float(row["low"]), close=float(row["close"]),
            volume=float(row.get("volume") or 0.0),
            amount=None if amount in (None, "") else float(amount),
        )


def validate_bars(bars: List[Bar], market_tz: str = "Asia/Shanghai") -> None:
    """顺序、唯一性、OHLC、重复日期校验。"""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(market_tz)
    prev = None
    seen = set()
    for b in bars:
        b.validate()
        if prev is not None and b.at <= prev:
            raise ValueError("K线时间必须严格递增且不重复")
        d = b.at.astimezone(tz).date()
        if d in seen:
            raise ValueError(f"同一交易日出现多于一根K线：{d}")
        seen.add(d)
        prev = b.at


@dataclass
class Quote:
    """实时行情快照。"""

    code: str
    name: str = ""
    price: Optional[float] = None
    prev_close: Optional[float] = None
    change: Optional[float] = None
    change_pct: Optional[float] = None
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    volume: Optional[float] = None        # 手
    amount: Optional[float] = None        # 元
    at: Optional[datetime] = None
    source: str = ""
    market: str = ""
    stale: bool = False
    note: str = ""

    def to_row(self) -> Dict[str, Any]:
        d = asdict(self)
        d["at"] = self.at.isoformat() if self.at else None
        return d


@dataclass
class FundProfile:
    """基金档案。上市日期不可得时必须为 None 并写 note（禁止用发行日冒充）。"""

    code: str
    name: str = ""
    fund_type: str = ""            # 指数型-海外股票 / 指数型-其他 ...
    tracking_index: str = ""
    company: str = ""
    listing_date: Optional[str] = None       # YYYY-MM-DD，沪市通常为 None
    listing_date_source: str = ""
    listing_date_note: str = ""
    establish_date: Optional[str] = None     # 成立日期（全量有值）
    nav: Optional[float] = None              # 场外单位净值
    nav_date: Optional[str] = None
    nav_source: str = ""
    nav_note: str = ""
    inception_scale: Optional[float] = None
    source: str = ""
    updated_at: Optional[str] = None

    def to_row(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SourceAttempt:
    """单次 provider 尝试记录（source_status.json 的一行）。"""

    category: str
    provider: str
    ok: bool
    elapsed_ms: float = 0.0
    hit: bool = False                 # 是否提供了最终采用的数据
    error_kind: str = ""
    error_message: str = ""
    data_time: str = ""
    url: str = ""
    note: str = ""

    def to_row(self) -> Dict[str, Any]:
        return asdict(self)


# 信号状态常量
STATUS_OK = "OK"
STATUS_INSUFFICIENT = "DATA_INSUFFICIENT"
STATUS_ERROR = "ERROR"


@dataclass
class SignalResult:
    """统一信号输出：名称、级别、触发日、证据值、失效日、备注。

    triggered 为 None 表示数据不足（DATA_INSUFFICIENT），而不是 False。
    """

    name: str
    level: str = "state"              # state/event/long/mid/weekly
    triggered: Optional[bool] = None
    trigger_date: Optional[str] = None
    evidence: Dict[str, Any] = field(default_factory=dict)
    invalid_date: Optional[str] = None
    note: str = ""
    status: str = STATUS_OK
    confidence: Optional[str] = None  # 缠论等主观规则给 high/medium/low

    def to_row(self) -> Dict[str, Any]:
        return {
            "name": self.name, "level": self.level, "triggered": self.triggered,
            "trigger_date": self.trigger_date, "invalid_date": self.invalid_date,
            "status": self.status, "confidence": self.confidence,
            "note": self.note, "evidence": self.evidence,
        }

    @property
    def is_active(self) -> bool:
        return self.triggered is True and self.status == STATUS_OK


def insufficient(name: str, level: str, note: str, **evidence) -> SignalResult:
    return SignalResult(name=name, level=level, triggered=None, status=STATUS_INSUFFICIENT,
                        note=note, evidence=evidence)


@dataclass
class Instrument:
    """universe.json 中的一个标的。"""

    code: str
    name: str
    group: str                       # hk/qdii/commodity/dividend_low_vol/broad/index
    market: str = ""                 # SH/SZ/HK
    quote_symbol: str = ""           # 例如 sh513030
    fund_type: str = ""
    tracking_index: str = ""
    company: str = ""
    listing_date: Optional[str] = None
    listing_date_source: str = ""
    listing_date_note: str = ""
    establish_date: Optional[str] = None
    classification_reason: str = ""
    is_required_example: bool = False
    # 宽基指数 ETF / 指数本身附加字段
    index_code: Optional[str] = None
    index_name: Optional[str] = None
    substitute_of: Optional[str] = None      # 替代关系：本标的替代哪个指数代码
    substitute_reason: str = ""
    avg_volume_60d: Optional[float] = None   # 近60日平均成交量（手）
    avg_amount_60d: Optional[float] = None   # 近60日平均成交额（元）
    amount_days: Optional[int] = None
    updated_at: Optional[str] = None
    source_notes: str = ""

    def to_row(self) -> Dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_row(row: Dict[str, Any]) -> "Instrument":
        known = {f for f in Instrument.__dataclass_fields__}
        return Instrument(**{k: v for k, v in row.items() if k in known})
