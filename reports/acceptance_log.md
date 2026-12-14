# 最终验收日志

> 机器：Windows / Python 3.14.5（C:\Program Files\Python314\python.exe）
> 时间：2026-10-13 22:17 ~ 23:35（Asia/Shanghai）
> 项目目录：本地项目根目录（Path omitted）

本文件逐条记录**实际执行过的命令、时间、真实结果**。未实测的一律写「待确认」，不写「已完成」。

---

## 0. 环境与前置

| # | 命令 | 结果 |
|---|---|---|
| 0.1 | `python --version` | Python 3.14.5 |
| 0.2 | 依赖检查 | requests / openpyxl / tkinter / playwright 可用；pandas、numpy 存在但按任务约束**不使用** |
| 0.3 | 工作区权限修复 | 首次 `run_code` 因 Windows 文件权限失败（WRITE_OWNER 缺失），用沙箱 ACL 诊断脚本修复后恢复正常 |
| 0.4 | 数据源勘察 | `python -X utf8 _probe/probe*.py` → 结论写入 `docs/probe-findings.md`（含 12 类来源可用性） |

---

## 1. 验收标准逐条核对

### 1.1 python build_universe.py 成功生成 universe.json 与分组数量、宽基 60 日均量报告

```
命令：python -X utf8 build_universe.py
结果：ETF 数量 1636；类型字典 28049 条；基金档案 531 份
      分组数量 qdii 43 / hk 44 / commodity 44 / dividend_low_vol 8 / broad 10
      示例覆盖：全部覆盖（513030/513080/513730/159509/520870/518880）
      标的合计 149
产物：universe.json、universe_report.md
```

60 日均量/均额：

```
命令：python -X utf8 tools/refresh_avg_volume.py
结果：18/18 成功；成交量(手)来自腾讯K线，成交额(元)来自东财K线 f57
      例：588000 科创50ETF华夏 近60日平均成交量 45,947,717 手 / 平均成交额 8,083,741,869 元
      窗口 2026-07-14 ~ 2026-10-13
```

### 1.2 GUI 更新按钮不阻塞，成功/失败/耗时可见；模拟主源失败自动切备源；全部失败显示明确错误

| 验证 | 命令 | 结果 |
|---|---|---|
| 后台线程 + 队列 | `python run_tests.py gui` | Ran 20 tests OK（含「更新走后台线程与队列」用例） |
| 主源失败切备源 | `python run_tests.py datasource` | Ran 53 tests OK（禁用腾讯 → 命中东财） |
| 全部失败报错 | 同上 | 抛 AllProvidersFailedError，含 category=kline_daily 与逐源原因 |
| 真实端到端 | `python -X utf8 _probe/e2e_real.py` | 12 个标的全部成功，耗时 38.7s，状态栏汇总「成功 12 / 失败 0」 |

### 1.3 10 个指数页都有点位、涨跌、K 线、信号、替代标注

```
命令：python -X utf8 _probe/e2e_real.py
结果：指数页 10/10 全部出数
      上证 3800.86 / 深成 12353.70 / 沪深300 4275.68 / 中证500 7085.09 / 中证1000 7023.22
      中证2000 3024.95 / 创业板指 2958.34 / 科创50 1427.18 / 中证A50 1645.78 / 中证A500 5222.87
      每个都有六类信号与日/周背离计数，0 失败
替代标注：中证2000(sz932000)、中证A50(sz930050) 腾讯无代码，改用东财 secid=2.932000 / 2.930050，
          界面、universe.json 与 Excel 均标注来源
```

### 1.4 8 只红利低波 + 全量境外/商品 ETF 均有代码、名称、成交量、数据时间

```
命令：python -X utf8 -c "import json;d=json.load(open('universe.json',encoding='utf-8'));..."
结果：dividend_low_vol 8/8（512890/563020/515450/515100/159307/159545/520890/513630）
      hk 44 / qdii 43 / commodity 44，均有 name/quote_symbol/成交量与数据时间
样本：512890 红利低波ETF华泰柏瑞 最新价 1.224 MA20 1.1982 MA250 1.1759
      513030 德国ETF华安 最新价 1.763（数据时间 2026-10-13 16:14）
```

### 1.5 Excel 可打开，工作表顺序正确

```
命令：python -X utf8 _probe/e2e_real.py（真实 Pipeline 数据导出）
产物：reports/sample_export_real.xlsx（36,055 字节）
结果：openpyxl 重新打开成功
      工作表(9)：港股恒生 ETF / 跨境 QDII ETF / 商品 ETF / 红利低波 ETF / 宽基指数 ETF /
                 指数跟踪 / 宏观参考 / 预测市场 / 数据源状态  —— 与要求顺序完全一致
      表头：序号 / ETF名称 / 代码 / 上市日期（沪市 f26 已交叉验证；缺失留空）/ 成立日期 / 最新价 / 当日成交量(手) ...
      行3：513030 | 上市日期 2014-09-05 | 成立日期 2014-08-08 | 最新价 1.763 | 折溢价 1.65%
另：离线冒烟 python -X utf8 _probe/excel_smoke.py → 全部断言 PASS（着色 C6EFCE 绿 / D9D9D9 灰 / FFC7CE 红）
```

### 1.6 数据不足、上市日期不可得、场外净值不可得均为空值加备注，不填 0

| 场景 | 实测行为 | 证据 |
|---|---|---|
| K线不足 300 根 | 六类信号与缠论均返回 DATA_INSUFFICIENT（triggered=None），界面标灰 | run_tests.py trend chan |
| 场外净值缺失 | 折溢价率留空（None，不是 0）+ 写明原因 | test_premium_blank_when_all_nav_sources_fail |
| 上市日期缺失 | 留空 + 原因；成立日期分列不冒充 | test_shanghai_listing_date_missing_returns_none_with_reason |
| 样本量为 0 | 统计字段返回 None（表格显示 —） | 回测报告第 4 节多行为 — |

### 1.7 MACD 两个误判案例回归通过，信号晚于 pivot 右侧确认且有触发日

```
命令：python -X utf8 tools/make_macd_regression.py
产物：reports/macd_regression.md（真实行情，非模拟）

创业板指 sz399006（2000 根日K，2018-07-12 ~ 2026-10-13）：
  旧算法：224 次报警，其中 173 次（77%）在报警后 60 个交易日内价格继续创出新低
  新算法：8 次日线信号 + 1 次周线信号，全部带触发确认（golden_cross / hist_turn / death_cross）
  例：pivot2 2024-08-29(1512.17) → 右侧确认 2024-09-05 → 信号日 2024-09-05

恒生生物科技ETF南方 sz159615（1040 根日K，2022-06-28 ~ 2026-10-13）：
  旧算法：106 次报警，其中 79 次（75%）发生在真实最高点之前（价格仍在上涨途中）
  新算法：5 次日线信号；真实最高点 2025-09-08(1.4380) → 右侧确认 2025-09-15 → 信号日 2025-09-15
  最新信号：pivot1 2025-08-19 → pivot2 2025-09-08 → 确认 2025-09-15（hist_turn_at_confirm）

断言：全部新信号满足「信号日 >= pivot2 右侧确认日」→ 通过
```

### 1.8 缠论 5 类信号均有证据链，且回测不使用未来数据

```
命令：python run_tests.py chan
结果：Ran 19 tests OK —— 覆盖五类信号、牛市前提过滤、证据字典非空、置信度、
      前缀一致性、as_of 截断、未来数据扰动
实测（真实数据）：创业板指 2026-08-04 触发缠论第三买点（空头陷阱变体），置信度 medium；
                  2026-05-19 触发缠论第二卖点；科创50 亦触发第二卖点
规格：docs/chan-spec.md（明确「规则近似」、不可机械化部分、已知局限）
```

### 1.9 宏观面板与 Polymarket 概率带更新时间、原始来源、失败状态

```
命令：python -X utf8 _probe/datalayer_smoke_lead.py
结果：fed_cycle = 加息，+25.0 bp（纽约联储 EFFR，60 日窗口，2026-08-10 3.63% → 2026-10-09 3.88%）
      纳指 27,188.65 / 标普500 7,797.96 / 道指 51,797.96 / VIX 15.26 / 布伦特 105.90
      美债 2Y 4.75（标注「2年期美债期货收益率，非现券」）/ 5Y 5.08 / 10Y 5.27 / **30Y 5.59（^TYX）**
      Polymarket：Fed Decision in October?（end 2026-10-29）
                  不变 79.5% / 加息25bp 19.5% / 加息50bp以上 0.35% / 降息25bp 0.55% / 降息50bp以上 0.15%
                  归一化：不变 0.795 / 加息 0.1985 / 降息 0.007
      数据源尝试 21/21 命中，errors=0
失败状态：截图不可用（本机沙箱禁止 playwright 启动浏览器子进程，WinError 5），
          已按要求返回 available=False + 原因，未伪造图片
```

### 1.10 单元测试、集成测试、接口故障测试、Excel 打开测试、GUI 冒烟测试全部通过

```
命令：python run_tests.py
结果：Ran 261 tests in 19.0s — OK

分解：
  test_indicators            均线/EMA/MACD/摆动点/周线聚合/回撤
  test_trend                 六类信号语义、无未来函数、数据不足
  test_macd_divergence       右侧确认、触发确认、有效期、旧算法对照
  test_chan                  五类信号、牛市前提、证据链、前缀一致性
  test_pipeline              编排、失败隔离、取消、分组、折溢价空值
  test_providers_offline     46 例（硬离线：联网即失败）
  test_datasource_failover   53 例（故障注入：切备源、全失败报错、陈旧检测）
  test_excel_export          42 例（工作表顺序、列口径、着色、缺失留空）
  test_backtest              33 例（forward_return、evaluate_events、walk_forward 防未来）
  test_gui_smoke             20 例（页签顺序、后台线程、排序、配色、导出）
```

### 1.11 更新 ROADMAP.md，只有实测完成项进入「已完成」

已完成：ROADMAP.md 已更新，每条「已完成」都附命令与结果摘要；
未确认项（Polymarket 截图、单元格级配色、FRED、实盘验证）列入「待确认 / 已知限制」。

---

## 2. 交付清单核对

| 交付物 | 状态 | 路径 |
|---|---|---|
| 可运行源码 | 完成 | etf_tool/（config、errors、models、panel、indicators、http_client、cache、source_status、datasource、providers、pipeline、signals、macro、polymarket、excel_export、backtest、gui、main） |
| requirements.txt | 完成 | requirements.txt（仅 requests + openpyxl） |
| 规范与说明文档 | 完成 | CLAUDE.md、ROADMAP.md、README.md、docs/ 四份规格 |
| universe.json | 完成 | universe.json（149 个标的）+ universe_report.md |
| 示例缓存与测试夹具 | 完成 | data/cache/、etf_tool/fixtures/（32 个真实响应夹具） |
| 可打开的示例 Excel | 完成 | reports/sample_export_real.xlsx（真实数据）、reports/sample_export.xlsx（离线冒烟） |
| 回测报告 | 完成 | reports/backtest_report.md + reports/backtest_report.json |
| MACD 回归报告 | 完成 | reports/macd_regression.md |
| source_status.json 示例 | 完成 | source_status.json（每次更新后写出） |
| Polymarket 快照或说明 | 完成 | 界面与 Excel 显示「截图不可用 + 原因」；快照目录 snapshot/ |
| Windows 启动/打包说明 | 完成 | README.md 第 8 节 |
| 最终验收日志 | 完成 | 本文件 |

---

## 3. 已知限制（诚实清单）

1. **Polymarket 截图不可用**：本机沙箱禁止 playwright 启动浏览器子进程（WinError 5）。
   按要求返回 available=False + 原因，**未伪造图片**。需在非受限会话复验。
2. **GUI 单元格级配色未实现**：Tk 8.6 的 ttk.Treeview 只支持行级 tag（cell_tag_configure 需 Tk 8.7+），
   当前实现为「行前景=涨跌色、行底色=信号色 + 图例」。
3. **沪市上市日期口径已修订**：放弃初始笔记的「留空」结论，改用东财 f26（5 只沪市老 ETF 交叉验证一致），
   证据与日期见 docs/probe-findings.md 第 6.1 节。
4. **FRED 在本机超时**，美债收益率改用雅虎；2Y 为期货口径（2YY=F），已标注「非现券」。
5. **信号是滞后确认**：新算法信号日必然晚于价格极值至少 5 根K线；
   同口径统计显示部分底背离信号在发出后 60 日内仍会见到新低（旧算法该比例 77%，新算法显著下降但非 0）。
6. **回测不含**手续费、滑点、停牌、涨跌停、T+1 与交易制度；部分信号样本仅 18 例，不具统计意义。
7. **前复权历史会被后续数据重写**，历史可得性无法从当前数据还原。
8. **B1（次新股创新高）在 ETF 上几乎不会触发**（ETF 上市首日无「炒新」高点），属形态限制而非缺陷。
9. 部分指数（中证2000、中证A50）依赖东财 secid，接口变更时需更新映射（已标注来源）。
10. **投资误用风险**：界面与每个 Excel 工作表首行均有免责声明；工具不实现任何自动交易。

---

## 4. 复现命令（按顺序）

```bash
pip install -r requirements.txt
python -X utf8 build_universe.py                 # 生成 universe.json（联网，约 6 分钟）
python -X utf8 tools/refresh_avg_volume.py       # 60 日均量/均额（约 30 秒）
python run_tests.py                              # 261 个离线测试
python -X utf8 tools/make_macd_regression.py     # MACD 两案例回归（联网）
python -X utf8 tools/run_backtest.py             # 逐时点回测（联网，约 4 分钟）
python -X utf8 -m etf_tool.main --self-check     # 无窗口自检
python -X utf8 -m etf_tool.main                  # 启动 GUI
```
