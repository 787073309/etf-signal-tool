# 数据源实测勘察结论（2026-10-13 实机验证）

> 本文件是本项目**唯一**的数据源事实来源。所有 provider 必须按此处结论实现，
> 不要重新猜测参数；新结论请追加到本文件并在 ROADMAP 记录验证时间。

## 1. 可用来源（已实测返回有效数据）

| 类别 | 主源 | 实测结果 |
|---|---|---|
| A股/ETF/指数实时行情 | 腾讯 `https://qt.gtimg.cn/q=sh513030,sh000001` | OK，**GBK** 编码，字段 `~` 分隔 |
| 实时行情备源 | 新浪 `https://hq.sinajs.cn/list=sh513030` | OK，须带 `Referer: https://finance.sina.com.cn`，GBK |
| 日K（前复权） | 腾讯 `https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh513030,day,,,800,qfq` | OK，返回 `data.<sym>.qfqday`（无 qfq 时键名 `day`），单次上限约 800 根；行格式 `[date, open, close, high, low, volume]` |
| 周K | 同上 `param=sh513030,week,,,800,qfq` → 键 `qfqweek`/`week` | OK |
| 日K备源 | 新浪 `https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_x=/CN_MarketDataService.getKLineData?symbol=sh513030&scale=240&ma=no&datalen=800` | OK，含 volume（**股**，需 /100 转手） |
| 全市场 ETF 列表 | 东财 `https://push2.eastmoney.com/api/qt/clist/get`，`fs=b:MK0021,b:MK0022,b:MK0023,b:MK0024` | **实测可用**（total=1636）。字段：f12 代码, f13 市场(0=SZ,1=SH), f14 名称, f2 最新价, f3 涨跌幅, f5 成交量(手), f6 成交额(元), f21 流通市值, f26 上市日期(YYYYMMDD), f124 数据时间(epoch) |
| 东财K线备源 | `https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.513030&klt=101&fqt=1&lmt=800` | **实测可用** |
| 基金档案（类型/跟踪指数） | `https://fundf10.eastmoney.com/jbgk_513030.html` | OK，可解析「基金类型」「跟踪标的」；**必须** `re.sub(r'<[^>]+>',' ')` 去标签 |
| 场外净值 | `https://fund.eastmoney.com/pingzhongdata/513030.js` 中 `var Data_netWorthTrend = [...]` | OK，元素 `{"x": epoch_ms, "y": 净值, "equityReturn": 涨跌%}` |
| 基金搜索/分类 | `https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx?m=1&key=513030` | OK，返回 `FundBaseInfo.FUNDTYPE/FTYPE/DWJZ/FSRQ` |
| 深市上市日期 | `https://www.szse.cn/api/report/ShowReport/data?CATALOGID=1105&TABKEY=tab1&PAGENO=1&PAGESIZE=50&txtQueryKeyAndJC=159545` | OK，字段 `ssrq`；返回 JSON 数组，取 `[0]["data"]` |
| 美股指数 | 腾讯 `q=usDJI,usIXIC,usINX,usNDX` | OK；**标普必须 usINX**（usSPX 空） |
| 港股指数 | 腾讯 `q=hkHSI,hkHSCEI` | OK |
| VIX | 雅虎 `https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX` | OK；备源 `%5EFVX`(5Y)、`%5ETNX`(10Y)、`%5ETYX`(30Y)、`^IRX`(13周) |
| 30年期美债收益率 | 雅虎 `%5ETYX`(`^TYX`) | OK；实测 5.589%，与 10Y(5.274) 差值合理；备源 `%5ETNX`(10Y，期限不同，须标注) |
| 原油（布伦特） | 新浪 `https://hq.sinajs.cn/list=hf_OIL`（带 Referer，GBK） | OK，字段 `[0]=最新价, [8]=昨收, [6]=时间, [12]=日期` |
| 真实利率/加息周期 | 纽约联储 `https://markets.newyorkfed.org/api/rates/unsecured/effr/last/60.json` | OK，`refRates[].effectiveDate/percentRate` |
| 预测市场 | Polymarket Gamma `https://gamma-api.polymarket.com/events?tag_slug=fed&active=true&closed=false&limit=50` | OK；详情 `/events/770451` 返回 `markets[].groupItemTitle/outcomes/outcomePrices/volumeNum` |
| 中证2000 | 东财 `secid=2.932000`（腾讯无此代码） | OK，f43=点位×100 |
| 中证A50 | 东财 `secid=2.930050` | OK |

## 2. 不可用来源（本机实测）

| 来源 | 现象 | 处理 |
|---|---|---|
| FRED `fred.stlouisfed.org/graph/fredgraph.csv` | ReadTimeout / SSLError（多次重试仍失败） | 主源降级；美债/VIX 用雅虎 chart v8，美元利率周期用纽约联储 |
| `api.stlouisfed.org` | 400，需要 api_key | 不启用（密钥不进代码） |
| `fundmobapi.eastmoney.com/FundMNewApi/FundMNBasicInformation` | `{"Datas":null,"ErrCode":61136403,"ErrMsg":"网络繁忙"}` | 不启用；场外净值改用 pingzhongdata |
| 天天基金 `fundgz.1234567.com.cn` | 返回 404 页面 | 不启用 |
| 雅虎 `^UST2YR` | result 为 null | 2Y 美债：主源雅虎 `2YY=F`（2年期美债期货收益率）、备源 `^IRX`；**必须标注口径** |
| 雅虎 `30YY=F` | `chart.result` 为 null（无该代码） | 30Y 备源只能用 `^TNX`(10Y) 并标注期限不同 |
| 雅虎 `ZB=F`(30年美债期货) | 可返回，但单位是**期货价格**(103.25)而非收益率(%) | **不可**作为 30Y 收益率备源，会污染单位 |
| FRED `DGS30` | ReadTimeout（同其它 FRED 系列） | 不启用 |
| 腾讯 `usTYX`/`usTNX` | `v_pv_none_match="1"` | 不启用 |
| 东财 `100.US30Y` 等 | `data` 为 null | 不启用 |
| dbnomics FRED 镜像 | observations 为空 | 不启用 |
| 纳斯达克 api `assetclass=treasury` | 400 | 不启用 |
| 新浪美债 `gb_tnx` | 返回空串 | 不启用 |

## 3. 编码与请求约定（强制）

1. 所有请求带 `User-Agent`（见 `config.DataConfig.user_agent`），超时 `DataConfig.timeout`，重试 `retries`，限速 `rate_limit_per_sec`。
2. 腾讯 `qt.gtimg.cn`、新浪 `hq.sinajs.cn` 一律 `r.encoding = 'gbk'`；东财 JSON 接口用 `utf-8-sig` 解析。
3. 代理：`DataConfig.proxy`（环境变量 `ETF_TOOL_PROXY`），仅传 `proxies=` 参数，不硬编码。
4. 陈旧判定：行情时间戳距 `as_of` 超过 `max_stale_trading_days=3` 个交易日 → 抛 `StaleDataError` 并切备源。

## 4. 重要单位口径（写进列头与注释）

* 腾讯/东财 K线 volume 为**手**；新浪 K线 volume 为**股**，需 /100。
* 东财 f5 为成交量（手），f6 为成交额（元）。宽基 ETF 选样用 **f6 成交额** 更稳健；`universe.json` 同时记录两个口径。
* 指数点位：腾讯 `parts[3]` 为点位；东财 f43 为点位×100（`/100`）。

## 5. 回归验证用的真实标的

* `sz399006` 创业板指：腾讯日线 800 根可用（2023-06-21 ~ 2026-10-13）。
* `sz159615` 恒生生物科技ETF南方：腾讯日线 800 根可用。
* 两者都是 MACD 背离“过早信号”回归的必测对象。

---

## 6. 2026-10-13 二次实测修订（重要，与初始笔记不同）

### 6.1 东财 `f26` = 场内**上市日期**（不是成立日期）

任务书初始笔记写「沪市 ETF 上市日期无可靠免费源」。本次用 5 只沪市老 ETF 的公开公认上市日交叉验证，
`f26` **完全一致**：

| 代码 | 名称 | f26 | 公开公认上市日 | 一致 |
|---|---|---|---|---|
| 510050 | 上证50ETF华夏 | 2005-02-23 | 2005-02-23 | ✔ |
| 510300 | 沪深300ETF华泰柏瑞 | 2012-05-28 | 2012-05-28 | ✔ |
| 518880 | 黄金ETF华安 | 2013-07-29 | 2013-07-29 | ✔ |
| 513030 | 德国ETF华安 | 2014-09-05 | 2014-09-05 | ✔ |
| 512890 | 红利低波ETF华泰柏瑞 | 2019-01-18 | 2019-01-18 | ✔ |

深市同字段与深交所 `ssrq` 一致（159307→2024-04-25、159545→2024-04-15、159915→2011-12-09）。

**结论与落地**：沪市上市日期改用 `f26`，并在界面/Excel/备注中标注「来源：东财 ETF 列表 f26，
2026-10-13 与 5 只沪市老 ETF 公开上市日交叉验证一致」。仅当 `f26` 无值时留空 + 原因。
成立日期（`ESTABDATE`/`fundf10`）始终分列，**不互相冒充**。

### 6.2 东财 push2 系列在本机**可用**（与初始笔记相反）

初始笔记记录「东财 push2 / push2his 全家族不可用」。2026-10-13 实测**全部返回有效数据**：

* `push2.eastmoney.com/api/qt/clist/get`（`fs=b:MK0021,b:MK0022,b:MK0023,b:MK0024`）→ total=1636 只 ETF；
* `push2his.eastmoney.com/api/qt/stock/kline/get`（`secid=1.513030&klt=101&fqt=1`）→ 日K有效；
* `push2.eastmoney.com/api/qt/stock/get`（`secid=2.932000`/`2.930050`）→ 中证2000 / 中证A50 点位。

因此东财被保留为**行情与K线的备源**、ETF 列表与基金档案的**主源**。接口随时可能变更，
工具已做多源互备与 `source_status.json` 记录。

### 6.3 分页与上限（实测）

* 东财 clist **单页上限 100 行**（`pz=200/500/3000` 都只回 100），必须翻页；total=1636。
* 深交所 ShowReport **PAGESIZE 无效**，固定每页 20 行（pagecount=54，recordcount=1064）；
  `txtQueryKeyAndJC` 过滤也无效；全量需翻页约 120 秒，故做了会话内缓存 + 懒加载。
* 腾讯 fqkline 单次上限约 800 根；**键名因标的而异**（有时 `qfqday`，有时 `day`），两键都要试。
* 新浪 K线 `datalen` 上限约 1023（传 2000 只回 1023）；`scale=1680` 周K可用。
* Polymarket `/events?tag_slug=fed&limit=50` 实际最多返回 25 个事件。

### 6.4 其它

* **雅虎 meta 没有 `previousClose`**，昨收只能取 `chartPreviousClose`。
* 腾讯 `usSPX` 返回空，标普必须用 `usINX`（已实测复验）。
* `2YY=F` 是 2 年期美债**期货**收益率（`instrumentType=FUTURE`），界面与 Excel 已标注「非现券」；
  ^IRX 回退时标注 13 周国库券口径。
* 本机 **FRED 超时**（`fredgraph.csv` ReadTimeout / SSLError），美债改用雅虎；`api.stlouisfed.org` 需 api_key，不启用。
* `fundmobapi` 返回 `{"Datas":null,"ErrCode":61136403}`，场外净值改用 `pingzhongdata` 的 `Data_netWorthTrend`。
* 无效代码的真实形态：腾讯 `v_pv_none_match="1"`、新浪 `var hq_str_xxx="";`、
  东财 `{"rc":102,"data":null}` —— 必须返回空/抛错，**不得伪造 0**。

### 6.5 本次新增的工程陷阱（已修复）

* `中证A50` 是 `中证A500指数` 的**前缀**：直接子串匹配会把 20 只 A500 ETF 全部错分给 A50，
  导致中证A500 匹配 0 个候选。已改为「最长匹配优先 + 数字词边界」。
* 东财 K线 `f57` 才是成交额（元）；腾讯 K线不提供逐日成交额，
  故 60 日均额需回落到东财 K线（`tools/refresh_avg_volume.py` 已实现）。
