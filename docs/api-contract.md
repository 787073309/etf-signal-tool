# 模块接口契约（冻结版）

> **本文件是跨模块调用的唯一接口定义。** 任何人不得擅自更改签名；
> 需要扩展时先在 `ROADMAP.md` 记一条，并同时改本文件与所有调用方。

## 0. 通用约定

* 所有时间参数为带时区的 `datetime`；K线时间 = 该交易日**收盘时刻**。
* symbol 统一格式：`sh513030`（沪）/`sz399006`（深）/`hkHSI`/`usIXIC`/`usDJI`/`usINX`。
* 缺失值一律 `None` + 原因字符串，禁止 0/空串冒充。
* 失败抛 `errors.py` 中的分类异常。批接口允许**部分失败**：返回成功部分，
  失败项记入 `SourceStatus`，不得整体抛错影响其它标的。

## 1. providers（`etf_tool/providers/`）

每个 provider 继承 `base.BaseProvider`（含 `self.cfg`、`self.http`、`name`、`categories`、
`set_unavailable()/set_available()` 供故障注入）。

```python
class TencentProvider(BaseProvider):
    name = "tencent"
    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]        # GBK，批量≤60
    def get_quote(self, symbol: str) -> Quote
    def get_daily_bars(self, symbol: str, bars: int = 800) -> list[Bar]  # qfq 前复权
    def get_weekly_bars(self, symbol: str, bars: int = 400) -> list[Bar]

class SinaProvider(BaseProvider):
    name = "sina"
    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]        # 需 Referer
    def get_daily_bars(self, symbol: str, bars: int = 800) -> list[Bar]  # volume 单位=股，须 /100 转手
    def get_weekly_bars(self, symbol: str, bars: int = 400) -> list[Bar]
    def get_brent_oil(self) -> dict      # {"price","prev_close","at","name","source"}

class EastmoneyProvider(BaseProvider):
    name = "eastmoney"
    def get_etf_universe(self) -> list[dict]
        # 每行: {"code","name","market"(SH/SZ),"price","change_pct","volume"(手),
        #        "amount"(元),"listing_date"(YYYY-MM-DD 或 None),"data_time"(iso)}
    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]   # 支持 sz932000 / sz930050
    def get_quote(self, symbol: str) -> Quote
    def get_daily_bars(self, symbol: str, bars: int = 800) -> list[Bar]
    def get_weekly_bars(self, symbol: str, bars: int = 400) -> list[Bar]
    def get_fund_type_map(self) -> dict[str, str]          # 基金代码 -> 基金类型
    def get_fund_profile(self, code: str) -> dict
        # {"name","fund_type","tracking_index","company","establish_date","inception_scale","source"}
    def get_fund_nav(self, code: str) -> dict              # {"nav","nav_date","source"}；无值 nav=None

class YahooProvider(BaseProvider):
    name = "yahoo"
    def get_chart(self, symbol: str, range_: str = "1mo", interval: str = "1d") -> dict
        # {"symbol","name","price","prev_close","at"(datetime),"closes":[float],"timestamps":[int]}
    def get_quote(self, symbol: str) -> Quote              # ^VIX / ^FVX / ^TNX / 2YY=F

class NyfedProvider(BaseProvider):
    name = "nyfed"
    def get_effr(self, last: int = 60) -> list[dict]       # [{"date":"YYYY-MM-DD","rate":float}]

class SzseProvider(BaseProvider):
    name = "szse"
    def get_listing_dates(self) -> dict[str, str]          # 深市 基金代码 -> 上市日期 YYYY-MM-DD

class PolymarketProvider(BaseProvider):
    name = "polymarket"
    def find_next_fomc_event(self) -> dict                 # {"event":<原始JSON>,"reason":str}
    def get_event(self, event_id: str) -> dict             # 原始事件 JSON
```

## 2. `datasource.DataSource`（编排 + 缓存 + 状态）

```python
class DataSource:
    def __init__(self, cfg: AppConfig = DEFAULT, status: SourceStatus | None = None,
                 registry: ProviderRegistry | None = None): ...
    def get_quotes(self, symbols: list[str], category: str = "quote") -> dict[str, Quote]
    def get_quote(self, symbol: str) -> Quote
    def get_daily_bars(self, symbol: str, bars: int = 800,
                       as_of: datetime | None = None, force: bool = False) -> list[Bar]
    def get_weekly_bars(self, symbol: str, bars: int = 400,
                        as_of: datetime | None = None, force: bool = False) -> list[Bar]
    def get_fund_profile(self, code: str) -> FundProfile
    def get_nav(self, code: str) -> tuple[float | None, str | None, str]   # (nav, nav_date, note)
    def get_listing_date(self, code: str) -> tuple[str | None, str]        # (date, note)
    def get_market(self, symbol: str) -> str
    def get_macro(self) -> dict
    def get_prediction(self) -> dict
    def status_summary(self) -> dict
    def close(self) -> None
```

**硬要求**：`get_*_bars` 全源失败必须抛 `AllProvidersFailedError`；
行情时间戳超过 3 个交易日 → `StaleDataError` 并切备源；每次尝试写 `SourceStatus`。

## 3. 信号引擎

```python
# signals/trend.py
def compute_trend_signals(bars: list[Bar], as_of: datetime,
                          cfg: TrendConfig = TrendConfig()) -> dict[str, SignalResult]
# 键固定为: bull / bear / strong / weak / good_buy / good_sell

# signals/macd_divergence.py
def detect_divergence(bars: list[Bar], timeframe: str = "daily",
                      cfg: MacdConfig = MacdConfig(), as_of: datetime | None = None,
                      market_tz: str = "Asia/Shanghai") -> list[dict]
# timeframe: "daily" | "weekly"（weekly 传入的就是周K，重采样由调用方完成）
# 每个事件的键固定为:
#   signal("daily_bottom"/"daily_top"/"weekly_bottom"/"weekly_top"), kind("bottom"/"top"),
#   pivot1_index, pivot1_date, pivot1_price, pivot1_dif, pivot2_index, pivot2_date,
#   pivot2_price, pivot2_dif, confirm_index, confirm_date, available_at,
#   trigger("golden_cross"/"death_cross"/"hist_turn"), bars_since_pivot2,
#   invalid_index, invalid_date, expired(bool), reason(str), timeframe
def compute_macd_snapshot(bars, timeframe="daily", cfg=MacdConfig(), as_of=None) -> dict
# {"dif":float,"dea":float,"hist":float,"date":str}

# signals/chan.py
def compute_chan_signals(bars: list[Bar], as_of: datetime, cfg: ChanConfig = ChanConfig(),
                         market_bull: bool | None = None,
                         listing_date: str | None = None) -> dict[str, SignalResult]
# 键固定为: B1 / B2 / B3 / S1 / S2  (+ 可选 "context": SignalResult)
```

## 3.5 编排层 `etf_tool/pipeline.py`（GUI / main / Excel 的唯一入口）

```python
ProgressFn = Callable[[dict], None]   # {"stage":str,"done":int,"total":int,"label":str,"message":str}
CancelFn   = Callable[[], bool]       # 返回 True 表示请求取消

class Pipeline:
    def __init__(self, cfg: AppConfig = DEFAULT, universe_path: Path | None = None,
                 datasource: "DataSource | None" = None): ...
    def run(self, *, groups: tuple[str, ...] | None = None,
            codes: list[str] | None = None,
            include_index: bool = True, include_macro: bool = True,
            include_prediction: bool = True,
            progress: ProgressFn | None = None, cancel: CancelFn | None = None,
            force: bool = False) -> PanelResult: ...
    def build_panel(self, instrument: Instrument, *, bars: list[Bar] | None = None,
                    force: bool = False) -> InstrumentPanel: ...
    def group_names(self) -> list[str]: ...   # config.GROUP_ORDER 顺序
```

* `run()` **必须可被后台线程调用**；`progress` 在每个标的开始/结束时回调；
  `cancel()` 为真时尽快返回已完成部分（`PanelResult.warnings` 记「用户取消」）。
* 单个标的失败**不得**中断整体：失败项 `panel.ok=False` + `errors`，并计入 `PanelResult.failures`。
* `PanelResult.groups` 的键用 `config.GROUP_ORDER`，值是该组的 code 列表（顺序即展示顺序）。

## 3.6 `index_tracker.py`

```python
def index_instruments() -> list[Instrument]        # config.BROAD_INDICES → group="index"
def compute_index_panel(ds, instrument: Instrument, cfg: AppConfig = DEFAULT,
                        progress=None) -> InstrumentPanel   # 复用与 ETF 相同的信号引擎
def substitute_note(instrument: Instrument) -> str  # 替代指数时必须返回非空说明
```

## 3.7 `macro.py` / `polymarket.py`（展示层，数据来自 DataSource）

```python
# macro.py
def build_macro_panel(ds) -> dict          # 直接返回 ds.get_macro()，并补齐展示用 label
def fed_cycle_text(macro: dict) -> str
def macro_rows(macro: dict) -> list[dict]  # GUI/Excel 表格行：指标/数值/涨跌/时间/来源/备注

# polymarket.py
def build_prediction_panel(ds) -> dict     # 返回 ds.get_prediction()
def capture_snapshot(url: str = "https://polymarket.com/markets?_s=1",
                     out_path: Path | None = None, timeout_ms: int = 30000) -> dict
# 返回 {"available":bool,"path":str|None,"note":str}；不可用时必须 note 说明，禁止伪造图片。
def probability_rows(prediction: dict) -> list[dict]
```

## 4. 视图契约

* `panel.InstrumentPanel` / `panel.PanelResult`：GUI、Excel、回测共用（字段见源码）。
* 任何新增字段必须同时更新：`panel.py`、`excel_export.py` 列、`gui.py` 表头。

## 5. 测试

标准库 `unittest`（**不用 pytest**，本机未安装）：
```bash
python run_tests.py            # 全部
python run_tests.py trend      # 只跑匹配的用例
```
