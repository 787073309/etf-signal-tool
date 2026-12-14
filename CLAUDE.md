# CLAUDE.md — 项目规范（境外 ETF 牛熊信号工具）

> 本文件是本仓库给 AI Agent / 协作者的**强制工作规范**。任何改动前先读完本文件与 `ROADMAP.md`。

## 1. 项目定位

面向 A 股账户可交易的**跨境/境外 ETF、商品 ETF、红利低波 ETF、10 个 A 股宽基指数及其代表性 ETF** 的本地研究面板：
扫描分类 → 多源行情/档案 → 六类均线信号 + 日/周 MACD 背离 + 缠论五类买卖点 → 10 指数页签 + 宏观 + Polymarket → Excel 导出与回测。

**免责声明（必须出现在 GUI 与 Excel）**：本工具仅用于研究与信号提示，不构成投资建议，不执行任何自动交易。

## 2. 不可妥协的约束

1. **技术栈**：Python 3.11+；GUI 必须 Tkinter（标准库）；依赖只允许 标准库 + `requests` + `openpyxl`。
   *禁止引入 pandas / numpy / akshare / tushare / PyQt / Web 前端*（参考脚本里的 pandas/numpy 实现必须改写为纯标准库）。
2. **禁止假成功**：拿不到的数据必须是 `None` + 原因（`listing_date_note` / `nav_note` / `note`）。
   严禁用 0、空字符串、替代品冒充真实值。
3. **禁止未来函数**：所有信号 `available_at` = 该周期实际收盘时刻；回测逐时点重算；
   摆动点必须**右侧确认**后才可参与背离判定。
4. **多源互备**：每类数据至少主源 + 备源，按 provider chain 依次尝试；全失败抛
   `AllProvidersFailedError`（含类别、源名、逐源原因）。
5. **信号必须可解释**：输出统一用 `models.SignalResult`，含触发日、证据值、失效日、备注、置信度。
6. **走平/拐头用窗口判定**，不能用单日噪声（见 `docs/signal-spec.md`）。
7. **缠论必须标注「规则近似」**，不得声称完整复原缠师 108 篇。

## 3. 目录结构

```
etf_tool/
  config.py            全部阈值/窗口/超时/路径（唯一配置源）
  errors.py            错误分类：network / parse / stale / insufficient / provider / all_failed
  models.py            Bar / Quote / FundProfile / SignalResult / Instrument / SourceAttempt
  indicators.py        纯标准库指标：sma/ema/macd/swing_pivots/resample_weekly/max_drawdown
  cache.py             按「标的、周期、复权、最后日期」键控的磁盘缓存
  logging_utils.py     日志
  datasource.py        多源编排（provider chain + source_status）
  providers/           各数据源适配器（tencent/sina/eastmoney/szse/yahoo/nyfed/polymarket）
  build_universe.py    全市场 ETF 扫描分类 → universe.json / universe_report.md
  index_tracker.py     10 个宽基指数
  signals/trend.py     六类均线信号
  signals/macd_divergence.py  日/周 MACD 背离
  signals/chan.py      缠论五类买卖点
  macro.py / polymarket.py
  excel_export.py / backtest.py / gui.py / main.py
  tests/ fixtures/ docs/
```

## 4. 每个模块的验收口径

* 新代码必须能被 `python run_tests.py` 覆盖（标准库 unittest，本机无 pytest）；纯逻辑模块必须有无网络单测。
* 跨模块签名以 `docs/api-contract.md` 为准，不得擅自更改。
* 修改数据源前先看 `docs/probe-findings.md`，不要重复试探已判定不可用的接口。
* 任何“已完成”必须贴命令 + 实测输出；未实测的写「待确认」。

## 5. 纪律

* 不为了让程序跑起来而注释掉报错、加兜底填 0。
* 只改与需求相关的代码，不顺手重构、不顺手格式化。
* 不提交密钥/token；代理地址只从配置读取。
* 删除文件、安装全局依赖、对外发布前先停下来问。