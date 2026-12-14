# -*- coding: utf-8 -*-
"""集中配置：所有阈值、窗口、超时、路径。

TASK 要求“将所有阈值集中在 config.py”。这里用 dataclass 表达，
可在运行时用 dataclasses.replace 覆盖，GUI/回测都读取同一份配置。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, asdict, replace
from pathlib import Path


# ---------------------------------------------------------------- 路径
APP_DIR = Path(__file__).resolve().parent
PROJECT_DIR = APP_DIR.parent
DATA_DIR = PROJECT_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
FIXTURE_DIR = APP_DIR / "fixtures"
REPORT_DIR = PROJECT_DIR / "reports"
SNAPSHOT_DIR = PROJECT_DIR / "snapshot"
DOCS_DIR = PROJECT_DIR / "docs"
UNIVERSE_PATH = PROJECT_DIR / "universe.json"
SOURCE_STATUS_PATH = PROJECT_DIR / "source_status.json"


def ensure_dirs() -> None:
    for d in (DATA_DIR, CACHE_DIR, REPORT_DIR, SNAPSHOT_DIR, DOCS_DIR, FIXTURE_DIR):
        d.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------- 数据源
def _detect_system_proxy() -> str:
    """读取 Windows 系统代理（IE/设置里的代理），失败返回空串。

    为什么需要：requests 即使 trust_env=True 也只读环境变量，
    而 Windows 的「设置 → 网络 → 代理」写在注册表里，环境变量可能没有。
    Polymarket / 境外站点在国内需要代理，缺了就会 ConnectTimeout。
    """
    if os.name != "nt":
        return ""
    try:
        import winreg
        path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enabled:
                return ""
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except Exception:  # noqa: BLE001  读不到就当没有代理，不影响主流程
        return ""
    if not server:
        return ""
    server = str(server).strip()
    # 可能是 "127.0.0.1:10808" 或 "http=...;https=..." 形式
    if "=" in server:
        parts = dict(p.split("=", 1) for p in server.split(";") if "=" in p)
        server = parts.get("https") or parts.get("http") or ""
    if not server:
        return ""
    if not server.startswith(("http://", "https://", "socks5://")):
        server = "http://" + server
    return server


@dataclass(frozen=True)
class DataConfig:
    timeout: float = 12.0                 # 单次请求超时（秒）
    retries: int = 2                      # 每个 provider 内部重试次数
    retry_backoff: float = 0.8            # 重试退避基数（秒）
    rate_limit_per_sec: float = 8.0       # 每个 provider 的限速
    max_stale_trading_days: int = 3       # 超过 3 个交易日视为陈旧
    user_agent: str = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
    # 代理优先级：ETF_TOOL_PROXY 环境变量 > 系统代理（Windows 注册表）> 空（直连）
    # 注意：requests 的 trust_env 会读 HTTP_PROXY/HTTPS_PROXY，但我们显式传 proxies，
    # 所以必须自己把系统代理解析出来，否则 Polymarket 等境外站点会直连超时。
    proxy: str = os.environ.get("ETF_TOOL_PROXY", "") or _detect_system_proxy()
    kline_bars: int = 800                 # 腾讯单次上限约 800 根
    kline_min_bars: int = 300             # 计算 MA250 至少需要 300 根
    workers: int = 8                      # 后台线程池并发
    cache_ttl_minutes: int = 30           # 行情缓存有效期
    market_tz: str = "Asia/Shanghai"
    us_tz: str = "America/New_York"

    @property
    def proxies(self):
        return {"http": self.proxy, "https": self.proxy} if self.proxy else None


# ---------------------------------------------------------------- 六类均线信号
@dataclass(frozen=True)
class TrendConfig:
    short_days: int = 20                  # MA20
    year_days: int = 250                  # MA250（年线）
    year_slope_days: int = 20             # 年线斜率窗口：MA250[i] vs MA250[i-20]
    year_min_slope: float = 0.002         # 年线最小上行斜率（20日累计 0.2%）
    year_flat_eps: float = 0.0002         # “走平”容差：单日变化 >= -0.02%
    pressure_days: int = 3                # “被压制”连续收盘天数
    turn_confirm_days: int = 2            # 20日拐点连续确认窗口
    price_eps: float = 0.0
    slope_eps: float = 1e-10
    touch_tol: float = 0.005              # 回踩触线容差 0.5%
    near_tol: float = 0.02                # 回踩收盘贴线容差 2%
    retest_max_bars: int = 20             # 突破后允许回踩的K线数
    restest_requires_ma20_up: bool = True
    rise_bars: int = 20
    rise_return: float = 0.10
    rise_up_fraction: float = 0.60
    rise_max_drawdown: float = 0.08
    adjustment_days: int = 45
    adjustment_max_bars: int = 180
    min_bars: int = 300                   # 少于该数量返回 DATA_INSUFFICIENT
    market_tz: str = "Asia/Shanghai"


# ---------------------------------------------------------------- MACD 背离
@dataclass(frozen=True)
class MacdConfig:
    fast: int = 12
    slow: int = 26
    signal: int = 9
    warmup: int = 120                     # 预热根数
    pivot_left: int = 5                   # swing pivot 左侧确认根数 N
    pivot_right: int = 5                  # 右侧确认根数 N（未被右侧确认的极值绝不触发）
    min_gap: int = 10                     # 两个同类 pivot 最小间距（根）
    max_gap: int = 120                    # 最大间距（回溯窗口）
    require_trigger: bool = True          # 必须等 DIF/DEA 金叉死叉或柱体转向
    daily_expiry_bars: int = 20           # 日线信号有效期
    weekly_expiry_bars: int = 8           # 周线信号有效期
    min_segment: int = 3
    zero_axis_pct: float = 0.01
    price_margin: float = 0.0
    dif_margin: float = 0.0
    area_margin: float = 0.05
    volume_confirm: bool = False          # 可选量能确认（默认关闭，避免过度约束）

    def __post_init__(self):
        if self.pivot_left < 1 or self.pivot_right < 1:
            raise ValueError("pivot_left/pivot_right must be >= 1")
        if self.fast >= self.slow:
            raise ValueError("fast must be < slow")
        if self.max_gap <= self.min_gap:
            raise ValueError("max_gap must be > min_gap")


# ---------------------------------------------------------------- 缠论
@dataclass(frozen=True)
class ChanConfig:
    fast: int = 5                          # 短期均线（女王）
    slow: int = 10                         # 长期均线（面首）
    year: int = 250
    volume_window: int = 20
    breakout_volume: float = 1.5           # 放量倍数
    shrink_volume: float = 0.8             # 缩量倍数
    huge_volume: float = 3.0
    consolidation_bars: int = 60           # 至少 10-12 周的盘整（约 60 个交易日）
    new_stock_max_bars: int = 500
    annual_retest_days: int = 30
    annual_tolerance: float = 0.02
    annual_down_days: int = 120
    annual_down_return: float = -0.15
    center_block: int = 20
    center_max_width: float = 0.20
    center_expiry: int = 60
    trap_days: int = 5
    pivot_radius: int = 3
    divergence_ratio: float = 0.8
    first_wave_gain: float = 0.20
    correction_min: float = 0.05
    correction_max: float = 0.30
    slow_rise_days: int = 40
    acceleration_days: int = 5
    slow_gain_min: float = 0.05
    slow_gain_max: float = 0.25
    acceleration_gain: float = 0.10
    acceleration_multiple: float = 2.0
    long_body: float = 0.025
    min_bars: int = 260                    # 缠论需要年线，数据不足则不可判定


# ---------------------------------------------------------------- 回测
@dataclass(frozen=True)
class BacktestConfig:
    horizons: tuple = (20, 60)             # 买/卖点后 20、60 个交易日
    exit_on_opposite_signal: bool = True
    risk_free: float = 0.0


# ---------------------------------------------------------------- 标的宇宙
@dataclass(frozen=True)
class UniverseConfig:
    broad_index_min_volume_days: int = 60   # 近 60 个交易日平均成交量
    broad_index_volume_metric: str = "amount"  # amount=成交额(元)，手数口径见列头
    max_etf_scan: int = 4000                # 全市场 ETF 扫描上限


# ---------------------------------------------------------------- 10 个宽基指数
BROAD_INDICES = (
    {"key": "sh000001", "name": "上证指数", "code": "000001", "market": "SH"},
    {"key": "sz399001", "name": "深证成指", "code": "399001", "market": "SZ"},
    {"key": "sh000300", "name": "沪深300", "code": "000300", "market": "SH"},
    {"key": "sh000905", "name": "中证500", "code": "000905", "market": "SH"},
    {"key": "sh000852", "name": "中证1000", "code": "000852", "market": "SH"},
    {"key": "sz932000", "name": "中证2000", "code": "932000", "market": "SZ"},
    {"key": "sz399006", "name": "创业板指", "code": "399006", "market": "SZ"},
    {"key": "sh000688", "name": "科创50", "code": "000688", "market": "SH"},
    {"key": "sz930050", "name": "中证A50", "code": "930050", "market": "SZ"},
    {"key": "sh000510", "name": "中证A500", "code": "000510", "market": "SH"},
)

# 分红低波 ETF（硬编码，Task 第1.3节）
DIVIDEND_LOW_VOL = (
    {"code": "512890", "name": "红利低波ETF华泰柏瑞", "market": "SH", "company": "华泰柏瑞"},
    {"code": "563020", "name": "红利低波ETF易方达", "market": "SH", "company": "易方达"},
    {"code": "515450", "name": "红利低波ETF南方", "market": "SH", "company": "南方"},
    {"code": "515100", "name": "红利低波ETF景顺", "market": "SH", "company": "景顺长城"},
    {"code": "159307", "name": "红利低波ETF博时", "market": "SZ", "company": "博时"},
    {"code": "159545", "name": "恒生红利低波ETF易方达", "market": "SZ", "company": "易方达"},
    {"code": "520890", "name": "港股通红利低波ETF华泰柏瑞", "market": "SH", "company": "华泰柏瑞"},
    {"code": "513630", "name": "港股红利低波ETF摩根", "market": "SH", "company": "摩根"},
)

# 任务明确要求覆盖的境外/商品示例
REQUIRED_EXAMPLES = ("513030", "513080", "513730", "159509", "520870", "518880")

GROUP_ORDER = ("hk", "qdii", "commodity", "dividend_low_vol", "broad")
GROUP_LABELS = {
    "hk": "港股恒生 ETF",
    "qdii": "跨境 QDII ETF",
    "commodity": "商品 ETF",
    "dividend_low_vol": "红利低波 ETF",
    "broad": "宽基指数 ETF",
    "index": "指数跟踪",
    "macro": "宏观参考",
    "prediction": "预测市场",
    "global_index": "全球指数期货",
    "fedwatch": "美联储观察",
    "source_status": "数据源状态",
}


# ---------------------------------------------------------------- 全球主要经济体指数
#: 按 2026 年 GDP 排序的前 10 大经济体 + 各地区主要指数。
#: provider/secid 均为**实测可用**（2026-10-26 验证），不可用的已注明原因。
#: kind: index=指数本身；future=指数期货
GLOBAL_INDICES = (
    # ---- 1. 美国 ----
    {"economy": "美国", "gdp_rank": 1, "name": "道琼斯工业指数", "kind": "index",
     "provider": "tencent", "code": "usDJI", "note": ""},
    {"economy": "美国", "gdp_rank": 1, "name": "纳斯达克综合指数", "kind": "index",
     "provider": "tencent", "code": "usIXIC", "note": ""},
    {"economy": "美国", "gdp_rank": 1, "name": "标普500指数", "kind": "index",
     "provider": "tencent", "code": "usINX", "note": ""},
    {"economy": "美国", "gdp_rank": 1, "name": "纳斯达克100指数", "kind": "index",
     "provider": "tencent", "code": "usNDX", "note": ""},
    {"economy": "美国", "gdp_rank": 1, "name": "标普500期货(ES)", "kind": "future",
     "provider": "sina_hf", "code": "hf_ES", "note": "CME 标普500指数期货"},
    {"economy": "美国", "gdp_rank": 1, "name": "纳指期货(NQ)", "kind": "future",
     "provider": "sina_hf", "code": "hf_NQ", "note": "CME 纳斯达克100期货"},
    {"economy": "美国", "gdp_rank": 1, "name": "道指期货(YM)", "kind": "future",
     "provider": "sina_hf", "code": "hf_YM", "note": "CBOT 道琼斯期货"},
    # ---- 2. 中国 ----
    {"economy": "中国", "gdp_rank": 2, "name": "上证指数", "kind": "index",
     "provider": "tencent", "code": "sh000001", "note": ""},
    {"economy": "中国", "gdp_rank": 2, "name": "深证成指", "kind": "index",
     "provider": "tencent", "code": "sz399001", "note": ""},
    {"economy": "中国", "gdp_rank": 2, "name": "沪深300", "kind": "index",
     "provider": "tencent", "code": "sh000300", "note": ""},
    {"economy": "中国香港", "gdp_rank": 2, "name": "恒生指数", "kind": "index",
     "provider": "tencent", "code": "hkHSI", "note": "中国香港特别行政区"},
    {"economy": "中国香港", "gdp_rank": 2, "name": "恒生指数期货", "kind": "future",
     "provider": "sina_hf", "code": "hf_HSI", "note": "HKFE 恒生指数期货"},
    # ---- 3. 德国 ----
    {"economy": "德国", "gdp_rank": 3, "name": "德国DAX30", "kind": "index",
     "provider": "sina_int", "code": "int_dax30", "note": ""},
    # ---- 4. 日本 ----
    {"economy": "日本", "gdp_rank": 4, "name": "日经225", "kind": "index",
     "provider": "sina_int", "code": "int_nikkei", "note": ""},
    # ---- 5. 印度 ----
    {"economy": "印度", "gdp_rank": 5, "name": "印度孟买SENSEX", "kind": "index",
     "provider": "", "code": "",
     "note": "暂缺：东财 push2 API 已不可用；新浪/腾讯无 SENSEX 代码"},
    # ---- 6. 英国 ----
    {"economy": "英国", "gdp_rank": 6, "name": "英国富时100", "kind": "index",
     "provider": "sina_int", "code": "int_ftse", "note": ""},
    # ---- 7. 法国 ----
    {"economy": "法国", "gdp_rank": 7, "name": "法国CAC40", "kind": "index",
     "provider": "", "code": "",
     "note": "暂缺：腾讯/新浪/东财均无可用 CAC40 指数代码"},
    # ---- 8. 意大利 ----
    {"economy": "意大利", "gdp_rank": 8, "name": "富时意大利MIB", "kind": "index",
     "provider": "", "code": "",
     "note": "暂缺：东财 push2 API 已不可用；新浪/腾讯无 MIB 代码"},
    # ---- 9. 加拿大 ----
    {"economy": "加拿大", "gdp_rank": 9, "name": "加拿大S&P/TSX", "kind": "index",
     "provider": "", "code": "",
     "note": "暂缺：东财 push2 API 已不可用；新浪/腾讯无 TSX 代码"},
    # ---- 10. 巴西 ----
    {"economy": "巴西", "gdp_rank": 10, "name": "巴西IBOVESPA", "kind": "index",
     "provider": "sina_int", "code": "int_bovespa", "note": ""},
    # ---- 补充：韩国 / 俄罗斯（GDP 排名 11/12）----
    {"economy": "韩国", "gdp_rank": 12, "name": "韩国KOSPI", "kind": "index",
     "provider": "", "code": "",
     "note": "暂缺：东财 push2 API 已不可用；新浪/腾讯无 KOSPI 代码"},
    {"economy": "俄罗斯", "gdp_rank": 11, "name": "俄罗斯RTS", "kind": "index",
     "provider": "", "code": "",
     "note": "暂缺：东财 push2 API 已不可用；新浪 gb_rts 为 2013 年停更数据"},
)

#: 全球指数页的列顺序
GLOBAL_COLUMNS = ("经济体", "名称", "类型", "最新", "涨跌", "涨跌幅", "数据时间", "来源", "备注")

#: 美联储观察页：单次口径列顺序（每次会议独立）
FED_COLUMNS = ("会议日期", "加息", "降息", "不变", "最可能", "来源", "备注")

#: 美联储观察页：累计口径列顺序（CME FedWatch 官网口径）
FED_CUM_COLUMNS = ("会议日期", "累计不变", "累计加息25bp", "累计加息50bp+",
                   "累计降息25bp", "累计降息50bp+", "合计校验", "备注")


@dataclass(frozen=True)
class AppConfig:
    data: DataConfig = field(default_factory=DataConfig)
    trend: TrendConfig = field(default_factory=TrendConfig)
    macd: MacdConfig = field(default_factory=MacdConfig)
    chan: ChanConfig = field(default_factory=ChanConfig)
    backtest: BacktestConfig = field(default_factory=BacktestConfig)
    universe: UniverseConfig = field(default_factory=UniverseConfig)

    def to_dict(self):
        return {
            "data": asdict(self.data), "trend": asdict(self.trend), "macd": asdict(self.macd),
            "chan": asdict(self.chan), "backtest": asdict(self.backtest), "universe": asdict(self.universe),
        }

    def with_overrides(self, **kw):
        return replace(self, **kw)


DEFAULT = AppConfig()

DISCLAIMER = "本工具仅用于研究与信号提示，不构成投资建议，不执行任何自动交易。"
