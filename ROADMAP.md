# ROADMAP — 真实进度源

> 规则：**只有已实现且已实测验证**的条目才能进入「已完成」，并附命令与结果摘要；未确认的写「待确认」。
> 最后更新：2026-10-13 23:30（Asia/Shanghai）

## 阶段 0：勘察与方案

- [x] 读取 `TASK-use gpt-6.1-sol-make-generate-.md` 与 `upload/` 下三份参考 Markdown（2026-10-13）
- [x] 环境勘察：Python 3.14.5 / requests / openpyxl / tkinter / playwright 可用；pandas、numpy 存在但**禁止使用**
- [x] 数据源实机勘察 → `docs/probe-findings.md`（含可用/不可用清单与编码约定）
- [x] `CLAUDE.md`、`ROADMAP.md`、`docs/signal-spec.md`、`docs/api-contract.md` 建立
- [x] `docs/chan-spec.md`（缠论近似规则与不可机械化部分）

## 阶段 1：标的宇宙

- [x] `python build_universe.py` → `universe.json` + `universe_report.md`
      实测：1636 只 ETF 扫描，531 份基金档案；分组 qdii 43 / hk 44 / commodity 44 / dividend_low_vol 8 / broad 10，合计 149
- [x] 5 个分组数量 + 宽基代表 ETF 报告（宽基 10/10 全部选出，含中证A50、中证A500）
      修复记录：'中证A50' 曾是 '中证A500指数' 的前缀导致 A500 全部被错分给 A50，已改为最长匹配 + 数字词边界；中证A500 从 0 候选恢复为 20 候选
- [x] `python tools/refresh_avg_volume.py` → 60 日均量/均额写实（18/18 成功）

## 阶段 2：多源数据层

- [x] `datasource.py` + `providers/`（tencent / sina / eastmoney / yahoo / nyfed / szse / polymarket），主备切换与陈旧检测
      实测：`python -X utf8 _probe/datalayer_smoke_lead.py` → 行情/日线/周线/指数/档案/净值/上市日期/宏观/Polymarket 全部成功，provider 尝试 21/21 命中
      故障注入：禁用腾讯（+新浪）→ 自动切东财；三源全禁 → `AllProvidersFailedError`（含 category 与逐源原因）
- [x] `source_status.json` 示例（每次更新后写出，含源/耗时/命中/失败原因/数据时间）
- [x] 陈旧数据检测：行情时间戳超过 3 个交易日 → `StaleDataError` 并切备源

## 阶段 3-5：信号引擎

- [x] 六类均线信号（牛/熊/强势/弱势/好买点/好卖点）→ `signals/trend.py`
      好的买点两条路径均已落地并在信号中标注：**路径A**（站上MA20后回踩）与
      **路径B**（优质上涨 + 调整 > 45 自然日 + MA20 抬头贴线）；真实数据 18 个标的共 12 次路径B 触发
      修复记录：good_sell 在 turn_confirm_days>=2 时永远不触发（prev_dir 被提前覆盖），已改为候选拐头日 + 连续确认；路径B 的 20 日拐点改为强制连续确认
- [x] 日/周 MACD 背离 + 两个误判案例回归 → `signals/macd_divergence.py` 与 `reports/macd_regression.md`
      实测（真实行情）：创业板指 sz399006 旧算法 224 次报警（77% 在报警后 60 日内继续创新低）→ 新算法 8 次有触发确认的信号；
      恒生生物科技ETF南方 sz159615 旧算法 79/106 次报警发生在真实最高点之前 → 新算法在真实最高点 2025-09-08 右侧确认后于 2025-09-15 发出
- [x] 缠论五类买卖点 + 证据链 → `signals/chan.py` 与 `docs/chan-spec.md`（标注「规则近似」）

## 阶段 6-8：宏观 / GUI / Excel / 回测

- [x] 宏观面板 + Polymarket：实测 fed_cycle=加息 +25.0bp（纽约联储 EFFR，60 日窗口）；美债 2Y/5Y/10Y、VIX、布伦特、纳指/标普/道指均出数；
      Polymarket 事件 606422「Fed Decision in October?」不变 0.795 / 加息 0.1985 / 降息 0.007
- [x] Tkinter GUI（9 个页签，顺序与验收一致；后台线程 + queue + after，取消可用）→ `etf_tool/gui.py`、`etf_tool/main.py`
      实测：`python -X utf8 -m etf_tool.main --self-check` 通过；合成数据渲染 9 页签顺序正确
- [x] Excel 导出（9 个工作表、颜色标注、缺失留空）→ `etf_tool/excel_export.py`
      实测：`reports/sample_export_real.xlsx`（真实 Pipeline 数据，36055 字节，openpyxl 可打开，9 表顺序正确）
- [x] 回测（逐时点、20/60 日收益、胜率、样本量、最大回撤）→ `reports/backtest_report.md`
      实测：18 个标的逐时点重算，good_buy 18 样本 / 60 日胜率 72.2%；daily_bottom 20 样本 / 60 日胜率 89.5%

## 测试与验收

- [x] `python run_tests.py` → **Ran 261 tests / OK**（离线：indicators / trend / macd / chan / pipeline / providers / 故障注入 / excel / backtest / gui）
- [x] 端到端：`python -X utf8 _probe/e2e_real.py` → 12 个标的 0 失败，Excel 导出成功
- [x] 验收日志：`reports/acceptance_log.md`

## 待确认 / 已知限制

- [ ] Polymarket 截图：本机沙箱禁止 playwright 启动浏览器子进程（WinError 5），已按「禁止假成功」返回 available=False + 原因；需在非受限会话复验
- [ ] GUI 单元格级配色：Tk 8.6 的 ttk.Treeview 不支持单元格级 tag（需 Tk 8.7+），当前用「行前景=涨跌色、行底色=信号色 + 图例」
- [ ] 沪市上市日期口径已按实测证据修订为「使用东财 f26 并标注来源」，与任务书初始笔记不同，证据见 docs/probe-findings.md 第 6 节
- [ ] FRED 在本机超时，美债收益率使用雅虎；2Y 为期货口径（2YY=F），已在界面与 Excel 标注
- [ ] 全部信号未经实盘验证；回测不含手续费/滑点/停牌/涨跌停

## 全信号回测（2026-10-16）

- [x] `tools/backtest_all_signals.py`：124 个标的，覆盖奶员外买卖点（含路径A/B）、MACD 日/周背离、缠论 B1/B2/B3/S1/S2
- [x] 带**基准对比**（任意一天买入的涨跌概率），避免"区间整体上涨导致胜率虚高"的误读
- [x] 修正一个严重 bug：早期版本每个标的每种信号**只记第一次触发**，样本量被严重低估（买点 118 → 1590）
- [x] 等价性校验：`tools/verify_backtest_equivalence.py` 证明单遍扫描与逐时点重算的事件日集合完全一致

## 最近验证

| 时间 | 验证项 | 命令 | 结果 |
|---|---|---|---|
| 2026-10-13 22:27 | 环境修复 | `diagnose-windows-sandbox-acl` | workspace-write 下工具恢复正常 |
| 2026-10-13 22:35 | 数据源勘察 | `python -X utf8 _probe/probe*.py` | 12 类来源实测，结论见 probe-findings.md |
| 2026-10-13 22:44 | MACD 回归 | `python -X utf8 tools/make_macd_regression.py` | 两案例真实行情回归通过 |
| 2026-10-13 23:11 | 全市场扫描 | `python build_universe.py` | 1636 只 ETF，149 个标的入库 |
| 2026-10-13 23:18 | 宽基匹配修复 | 同上（修复后重跑） | broad 9 → 10，全部指选出代表 ETF |
| 2026-10-13 23:25 | 回测 | `python -X utf8 tools/run_backtest.py` | 18 标的逐时点，样本/胜率/回撤产出 |
| 2026-10-13 23:30 | 全量测试 | `python run_tests.py` | 261 tests OK |
