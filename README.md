# 境外 ETF 牛熊信号工具

> **研究用途声明**：本工具仅用于研究与信号提示，**不构成投资建议**，不执行任何自动交易。
> 所有信号都是对历史行情的**滞后确认**，不预测点位、不保证买卖在最低/最高点。

面向 A 股账户可直接交易的**跨境/境外 ETF、商品 ETF、红利低波 ETF、10 个 A 股宽基指数及其代表 ETF** 的本地研究面板：

扫描全市场 ETF → 分类 → 多源行情/档案 → 六类均线信号 + 日/周 MACD 背离 + 缠论五类买卖点
→ 10 个指数独立页签 + 全球指数期货 + 宏观参考 + CME 美联储观察 + Polymarket 预测市场 → Excel 导出 + 回测。

---

## 0. 怎么运行（先看这一节）

### 重要：不要直接运行 `etf_tool/` 里面的单个文件

如果你执行 `python etf_tool/macro.py`（或 GUI 里任意单文件），会报：

```text
ImportError: attempted relative import with no known parent package
```

**这是预期行为，不是 bug。** `etf_tool` 是一个 **Python 包**，包内模块用相对导入
（`from .config import DISCLAIMER`），只有以「模块方式」运行时才能解析；
直接当脚本跑会失去包上下文，必然失败。包内模块是给程序内部互相调用的，**没有独立的命令行入口**。

### 正确的三种启动方式（任选其一，都必须在**项目根目录**执行）

```bash
# 方式 1（最简单，推荐）
python run_tool.py

# 方式 2：以模块方式启动（等价写法）
python -X utf8 -m etf_tool.main

# 方式 3：Windows 双击 启动工具.bat
```

项目根目录 = 本 README 所在目录（内含 `universe.json`、`etf_tool/`、`run_tool.py`）：

```text
D:\projects\dsh-our-free-model_plugin_Workbuddy_deepseek_V41_flash_20261013-to-github
```

> `run_tool.py` 会自动切到项目根目录并补好 `sys.path`，
> 因此从**任何目录**调用它都能正常启动（已实测：从 `C:\` 调用亦通过）。

### 首次使用的三步

```bash
# 第 1 步：装依赖（只有两个包）
python -m pip install -r requirements.txt

# 第 2 步：生成标的清单（首次必做；仓库里已附带生成的 universe.json，可跳过）
python -X utf8 build_universe.py
python -X utf8 tools/refresh_avg_volume.py

# 第 3 步：启动 GUI，点「更新数据」即可
python run_tool.py
```

### 启动后怎么用

1. 点 **「更新数据」** → 后台线程取数，按钮置灰并显示进度；完成后 11 个页签自动填充
   （首次约 30–60 秒）。
2. 点 **「导出 Excel」** → 生成 9 个工作表的 xlsx 到 `reports/`。
3. 点 **「取消更新」** → 停止后续标的（已完成部分保留）。
4. 点 **「数据源状态」** → 查看逐源命中/耗时/失败原因。

### 不想开界面？用命令行

```bash
python run_tool.py --self-check      # 不开窗，打印 universe 分组与覆盖情况
python run_tests.py                  # 跑 299 个离线测试
```

### 常见报错速查

| 报错 | 原因 | 解决 |
|---|---|---|
| `attempted relative import with no known parent package` | 直接跑了包内单文件 | 改用 `python run_tool.py`，并在项目根目录执行 |
| `Relative module names not supported` | 用了 `python -m .\macro.py` 这类写法 | 同上；`-m` 后面要写完整包路径 `etf_tool.main` |
| `ModuleNotFoundError: No module named 'etf_tool'` | 不在项目根目录 | `cd` 到项目根目录，或用 `run_tool.py` |
| `No module named 'requests'` / `'openpyxl'` | 未装依赖 | `python -m pip install -r requirements.txt` |
| `No module named 'tkinter'` | Python 精简版缺 GUI 库 | 改装 python.org 官方 Windows 安装包（自带 tkinter） |
| 界面能开但全是空白 | 还没点「更新数据」 | 点「更新数据」；若失败，看状态栏原因与「数据源状态」页 |

---

## 1. 快速开始（细节）

### 1.1 环境要求

* Windows（也在其它平台可用），**Python 3.11+**（本机实测 3.14.5）
* 依赖仅 2 个第三方包：

```bash
python -m pip install -r requirements.txt      # requests + openpyxl
```

> GUI 使用标准库 `tkinter`，无需额外安装。
> **不依赖** pandas / numpy / akshare / tushare / PyQt / Web 前端。

### 1.2 生成标的清单（首次必做，仓库已附带生成结果）

```bash
python -X utf8 build_universe.py            # 扫描全市场 ETF（联网，约 6 分钟）
python -X utf8 tools/refresh_avg_volume.py  # 把 60 日均量/均额写实（验收项 1 要求）
```

产出 `universe.json`（机器可读）与 `universe_report.md`（分组数量、宽基选样依据、数据缺口）。

### 1.3 启动 GUI

```bash
python run_tool.py                    # 一键启动（推荐）
python -X utf8 -m etf_tool.main       # 等价写法
python run_tool.py --self-check       # 不开窗，自检 universe/分组/覆盖情况
```

窗口中：

1. 点 **「更新数据」** → 后台线程取数，按钮置灰并显示进度，完成后各页签自动填充。
2. 点 **「导出 Excel」** → 生成 9 个工作表的 xlsx。
3. 点 **「取消更新」** → 立即停止后续标的（已完成部分保留）。
4. 点 **「数据源状态」** → 跳到逐源尝试记录页签（命中/耗时/失败原因/数据时间）。

页签顺序与 Excel 工作表顺序一致：

港股恒生 ETF → 跨境 QDII ETF → 商品 ETF → 红利低波 ETF → **宽基指数 ETF → 指数跟踪** → **全球指数期货** → 宏观参考 → **美联储观察** → 预测市场 → 数据源状态

### 1.4 命令行运行信号

```bash
python -m etf_tool.main --self-check         # 自检
python run_tests.py                          # 全部单元/集成测试（299 个用例，离线）
python run_tests.py macd                     # 只跑 MACD 相关
python tools/make_macd_regression.py         # 生成 MACD 两案例回归报告（联网，真实行情）
python tools/run_backtest.py                 # 生成回测报告（联网）
```

---

## 2. 目录结构

```text
etf_tool/
  config.py            全部阈值/窗口/超时/路径（唯一配置源）
  errors.py            错误分类：network/parse/stale/insufficient/provider/all_failed
  models.py            Bar / Quote / FundProfile / SignalResult / Instrument / SourceAttempt
  panel.py             InstrumentPanel / PanelResult（GUI/Excel/回测共用视图契约）
  indicators.py        纯标准库指标：sma/ema/macd/swing_pivots/resample_weekly/max_drawdown
  http_client.py       统一 HTTP：超时/重试/限速/UA/编码/代理
  cache.py             按「标的、周期、复权、最后日期」键控的磁盘缓存
  source_status.py     逐源尝试记录 → source_status.json
  datasource.py        多源编排（provider chain + 陈旧检测 + 缓存）
  providers/           tencent / sina / eastmoney / yahoo / nyfed / szse / polymarket
  build_universe.py    全市场 ETF 扫描分类 → universe.json
  index_tracker.py     10 个宽基指数
  pipeline.py          编排层：universe + 数据 + 信号 → PanelResult（GUI/Excel 唯一入口）
  signals/trend.py     六类均线信号
  signals/macd_divergence.py  日/周 MACD 背离（右侧确认 pivot + 触发确认）
  signals/chan.py      缠论五类买卖点（规则近似）
  macro.py             宏观面板展示层
  polymarket.py        预测市场展示层 + 截图快照
  excel_export.py      Excel 导出（11 个工作表）
  backtest.py          逐时点回测（防未来函数）
  gui.py / main.py     Tkinter 界面与入口
  tests/               299 个离线测试
  fixtures/            真实响应录制的测试夹具
docs/
  probe-findings.md    数据源实测结论（可用/不可用清单）
  signal-spec.md       信号权威规格
  chan-spec.md         缠论近似规则与不可机械化部分
  api-contract.md      跨模块接口契约
reports/               回归报告 / 回测报告 / 验收日志
tools/                 回归报告与批量脚本
```

---

## 3. 数据来源与互备

每类数据至少 **主源 + 备源**，按 provider chain 依次尝试；全部失败抛
`AllProvidersFailedError`（含数据类别、源名称、逐源失败原因），**绝不返回假成功**。

| 数据 | 主源 | 备源 |
|---|---|---|
| A股/ETF 实时行情 | 腾讯 qt.gtimg.cn | 新浪 hq.sinajs.cn |
| 日K/周K（前复权） | 腾讯 fqkline | 新浪 KLineData / 东财 push2his |
| 全市场 ETF 列表 | 东财 push2 clist | —（列表类） |
| 基金类型/跟踪标的 | 东财 fundcode_search.js + fundf10 | — |
| 场外净值 | 东财 pingzhongdata | （fundmob 实测不可用，已记录） |
| 深市上市日期 | 深交所 ShowReport | — |
| 美债收益率 | 雅虎 chart v8（^FVX=5Y / ^TNX=10Y / ^TYX=30Y） | （FRED 在本机实测超时）；30Y 备源 ^TNX 并标注期限不同 |
| VIX | 雅虎 ^VIX | — |
| 有效联邦基金利率 | 纽约联储 API | — |
| 原油（布伦特） | 新浪 hf_OIL | — |
| 预测市场 | Polymarket Gamma API | — |
| 全球指数期货 | 腾讯 qt.gtimg.cn（US/CN/HK 指数）+ 新浪 hq.sinajs.cn（hf_ES/hf_NQ/hf_YM/hf_HSI 期货、int_nikkei/int_ftse/int_dax30/int_bovespa） | 东财 push2 已全线不可用，故 6 个经济体标注「暂缺」 |
| 美联储观察 | Polymarket 链上定价（主源） | investing.com Fed Rate Monitor（基于 CME Fed Fund Futures，实测 403 限流时降级使用） |

**陈旧数据检测**：行情时间戳超过 3 个交易日视为失败并自动切备源。

### 3.1 两个独立数据页签（不依赖主面板流程）

这两个页签的数据源与 ETF 主面板无关，由后台线程单独抓取；**任一失败都不影响主面板**，
失败时页签显示「不可用」+ 具体原因，绝不编造数字。

**「全球指数期货」页签**

覆盖 GDP 前 10 大经济体 + 香港/韩国/俄罗斯的主要指数与指数期货。
每行字段：经济体 / 名称 / 类型（指数/期货）/ 最新 / 涨跌 / 涨跌幅 / 数据时间 / 来源 / 备注。

实测覆盖（2026-11）：**22 项中 16 项可用**。缺失 6 项的原因已写入 config.GLOBAL_INDICES 的 note 字段：

| 缺失项 | 原因 |
|---|---|
| 印度 SENSEX、意大利 MIB、加拿大 TSX、韩国 KOSPI | 东财 push2 API 已不可用；腾讯/新浪无对应代码 |
| 法国 CAC40 | 腾讯/新浪/东财均无可用指数代码 |
| 俄罗斯 RTS | 新浪 gb_rts 为 2013 年停更数据 |

**「美联储观察」页签**（CME FedWatch 等价）

监测 FOMC 各次会议的加息/降息/不变概率，**并列展示两个口径**：

| 口径 | 含义 | 与 CME 官网的对应关系 |
|---|---|---|
| **单次** | 每次会议独立的加息/降息/不变概率 | 对应 CME 的「单次会议」视图 |
| **累计** | 跨多次会议累计后的利率变化分布（卷积计算） | 对应 CME 的「累计」视图（如「累计加息25bp」） |

实现要点（见 etf_tool/fedwatch.py）：

* **累计口径算法**：把各次会议的「档位概率」按利率步数（±25bp 记 ±1，50bp+ 记 ±2）做**独立卷积**。
  例：12月加息 76.5%、1月不变 73.5% → 累计到 1 月的「加息25bp」= 0.765×0.735 + 0.215×0.185 = 60.2%。
  这与 CME FedWatch 的算法一致，**前提假设是相邻会议独立**。
* **口径差异**：本工具主源是 Polymarket 链上资金定价，CME 是 30 天联邦基金期货隐含利率，
  两者是**不同市场，存在价差属正常**（实测 12 月单次加息：本工具 77.2% vs CME 68.7%）。
* **降级行为**：Polymarket 不可用时自动切 investing.com；两者都失败则整页显示「不可用」+ 逐源失败原因。
实测结论（含**不可用**来源与原因）见 `docs/probe-findings.md`。

---

## 4. 信号说明（详见 docs/signal-spec.md、docs/chan-spec.md）

### 4.1 六类均线信号

| 信号 | 判定要点 |
|---|---|
| 牛市 | 收盘在 MA250 上方 + 年线 20 日斜率达标且近期未走弱 |
| 熊市 | 连续 3 日收盘位于年线下方 |
| 股价强势 | 牛市 + MA20 > MA250 + 收盘 > MA20 |
| 股价弱势 | 连续 3 日收盘低于 MA20 + MA20 连续确认下行 |
| 好的买点 | **路径A**：牛市中站上 MA20 后回踩贴线（容差 2%）且 MA20 上行；**路径B**：一波优质连续上涨后，回调/盘整超过 45 个自然日，MA20 重新抬头并贴着均线买入。信号文本会标注「路径A / 路径B」 |
| 好的卖点 | MA20 由上行首次转为下行，**连续 2 日确认**（避免单日假拐点） |

### 4.2 日/周 MACD 背离（重点：修复过早信号）

必须同时满足四道闸门才会出信号：

1. **pivot 右侧确认**：摆动点需左右各 5 根K线确认，未确认的极值绝不参与；
2. 相邻同类 pivot 间距 10~120 根；
3. **触发确认**：pivot 确认后需 DIF/DEA 金叉/死叉或柱体转向，**信号日 = 确认日**；
4. 有效期：日线 20 根、周线 8 根，过期标记为失效。

真实行情回归（`reports/macd_regression.md`）：

* 创业板指 sz399006：旧算法 224 次重复报警（77% 在报警后 60 日内继续创新低）→ 新算法 8 次有触发确认的信号；
* 恒生生物科技ETF南方 sz159615：旧算法 79/106 次报警发生在真实最高点**之前** → 新算法在真实最高点（2025-09-08）右侧确认后于 2025-09-15 发出信号。

### 4.3 缠论五类买卖点（**规则近似**）

B1 次新股创新高 / B2 年线回踩 / B3 中枢（空头陷阱或突破回踩）/ S1 加速冲顶 / S2 第二波背弛或巨量。
买点均需**牛市前提**；中枢为「三段区间交集」代理，**不是**递归识别的次级别走势类型。
每个信号输出类型、级别、触发日、证据链与置信度——**不是布尔值**。

---

## 5. 数据缺失的处理原则

| 情况 | 处理 |
|---|---|
| 沪市 ETF 上市日期 | **留空** + 备注「无可靠免费源」；另提供成立日期。**禁止**用发行日冒充 |
| 场外净值不可得 | 折溢价率**留空**（不填 0）+ 原因；并提示可能非同步 |
| K线不足 300 根 | 全部信号返回 `DATA_INSUFFICIENT`（界面显示「数据不足」并标灰） |
| 指数无独立代码 | 标注替代关系（界面与 Excel 均显示） |
| 宏观/预测市场失败 | 显示原因与数据时间，不留空白 |
| Polymarket 截图失败 | 明确显示「截图不可用」+ 原因，**绝不伪造图片** |

---

## 6. Excel 导出

11 个工作表，顺序固定：港股恒生 → 跨境 QDII → 商品 → 红利低波 → 宽基指数 ETF → 指数跟踪 → 全球指数期货 → 宏观参考 → 美联储观察 → 预测市场 → 数据源状态。

标的分组表列：序号、名称、代码、上市日期、成立日期、最新价、当日成交量(手)、近60日平均成交量(手)、
场外净值、折溢价率、MA20、MA250、状态信号、交易信号、DIF、DEA、日线背离、周线背离、缠论信号、数据时间、错误备注。

* 折溢价率 = 场内价 / 场外净值 − 1；净值缺失留空。
* 着色：买点/底背离 **绿**、卖点/顶背离 **红**、数据不足 **灰**。
* 每个工作表顶部含免责声明。

---

## 7. 回测

`etf_tool/backtest.py` 提供 `walk_forward()`：**逐时点重算**，第 i 时点只用前 i+1 根K线决策，
杜绝未来函数；统计买/卖点与背离信号后 20/60 日收益、胜率、样本量、最大回撤。
样本量为 0 时返回 `None` 而不是 0。

**回测不含手续费、滑点、停牌、涨跌停与交易制度，不构成收益承诺。**

---

## 8. Windows 打包与运行

### 运行

```powershell
cd <项目目录>
python -X utf8 -m etf_tool.main
```

控制台中文需要 UTF-8：程序内部已 `sys.stdout.reconfigure(encoding='utf-8')`，
手动运行脚本时建议加 `-X utf8`。

### 代理

需要代理时设置环境变量（**不要硬编码**）：

```powershell
$env:ETF_TOOL_PROXY = 'http://127.0.0.1:10809'
python -m etf_tool.main
```

### 打包为 exe（可选）

```powershell
pip install pyinstaller
pyinstaller --noconfirm --windowed --name ETF信号工具 ^
  --add-data "universe.json;." --add-data "docs;docs" -m etf_tool.main
```

打包后首次运行仍需能访问网络；建议随包分发已生成的 `universe.json`。

### 计划任务（可选，每日收盘后刷新）

```powershell
schtasks /create /tn ETF信号刷新 /sc daily /st 16:30 /tr "python -X utf8 -m etf_tool.main --self-check"
```

---

## 9. 已知限制

1. **沪市 ETF 上市日期**无可靠免费源，一律留空（见上）。
2. 本机实测 **FRED 超时**，美债收益率改用雅虎；2 年期主源为 `2YY=F`（期货收益率口径，已在界面与 Excel 标注）；
   30 年期主源 `^TYX`（30 年期现券收益率），备源 `^TNX`（期限不同，已在备注注明）。
   注：雅虎 `ZB=F` 是 30 年美债**期货价格**（不是收益率百分比），**不可**作为备源。
3. 本机实测东财 `push2` 系列**可用**（与任务书笔记不同，已记录在 docs/probe-findings.md），
   但接口随时可能变更，工具已做多源互备与状态记录。
4. 缠论为**规则近似**，不实现分型/笔/线段/递归中枢；B1（次新股创新高）在 ETF 上几乎不会触发。
5. 前复权历史会被后续数据重写，历史可得性无法从当前数据还原。
6. 全部信号**未经实盘收益验证**。

---

## 10. 验收与证据

| 验收项 | 证据 |
|---|---|
| 全部测试通过 | `python run_tests.py` → Ran 299 tests / OK |
| universe 生成 | `python build_universe.py` → universe.json + universe_report.md |
| MACD 两案例回归 | `reports/macd_regression.md`（真实行情、两个指定标的） |
| 回测报告 | `reports/backtest_report.md`（均线+背离） |
| 全信号回测 | `reports/backtest_all_signals.md`（奶员外买卖点 + MACD 背离 + 缠论买卖点，含基准对比） |
| 示例 Excel | `reports/sample_export.xlsx` |
| 数据源状态示例 | `source_status.json` |
| 最终验收日志 | `reports/acceptance_log.md`（命令、时间、结果、已知限制） |