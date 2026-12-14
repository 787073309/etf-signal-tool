# ETF 择时每日提醒

基于实测规律，每天检查 4 只 ETF 是否进入「历史好价格区间」，通过 Server酱 推送到微信。

## 规则来源（全部来自实测，见 reports/timing_rules.md）

| 标的 | 类型 | 规则 | 实测依据 |
|---|---|---|---|
| 512890 红利低波ETF华泰柏瑞 | 均值回归 | 距250日高点回撤 **8~15%** → ★买入区间 | 7 次触发，持60日胜率 **100%**，均值 +9.3% |
| 513100 纳指ETF国泰 | 均值回归 | 回撤 **8%以上** → ★买入区间 | 回撤8-15%胜率96%，>15%胜率100% |
| 513650 标普500ETF南方 | 均值回归 | 回撤 **8%以上** → ★买入区间 | 同 QDII 逻辑 |
| 518880 黄金ETF华安 | **趋势**（反向） | 贴近高点且站上年线 → 持有；跌破年线+回撤>15% → ⚠勿抄底 | 回撤>15%抄底胜率仅 **20%**；贴近高点胜率 91% |

**黄金是唯一「反着来」的标的**：它不适合抄底，适合顺势。这是数据结论，不是偏好。

## 状态含义

| 状态 | 含义 | 建议动作 |
|---|---|---|
| ★买入区间 | 回撤落在历史最佳档 | 可按计划加仓 |
| ★顺势持有 | 黄金趋势健康 | 持有，不追加 |
| 观察 | 接近但未到最佳档 | 小仓试探或等待 |
| 偏高 | 距高点太近 | 等待，不追高 |
| 深跌 | 回撤超常规区间 | 检查基本面后再决定 |
| ⚠勿抄底 | 黄金跌破年线且深跌 | 不要接，等趋势修复 |

## 每天两个时点

| 时点 | 时间 | 用途 |
|---|---|---|
| `pre_open` 盘前 | **09:00** | 开盘前速览：按昨日收盘价判断，给今天留出操作时间 |
| `post_close` 收盘后 | **15:10** | 收盘后复盘：按今日收盘价判断，为明天做准备 |

两个时点**独立去重**：盘前推过，收盘后仍会再推一次。

## 用法

```bash
# 查看可用时点
python -X utf8 timing_alert/timing_alert.py --list-slots

# 指定时点（计划任务用）
python -X utf8 timing_alert/timing_alert.py --slot pre_open
python -X utf8 timing_alert/timing_alert.py --slot post_close

# 不指定时点：按当前时间自动选（09:00 前算盘前，之后算收盘后）
python -X utf8 timing_alert/timing_alert.py

# 只看结果不推送（调试用）
python -X utf8 timing_alert/timing_alert.py --slot pre_open --dry-run

# 强制推送（忽略去重）
python -X utf8 timing_alert/timing_alert.py --slot pre_open --force

# 一次跑两个时点
timing_alert\run_timing.bat --all
```

## 去重逻辑

去重粒度 = **日期 + 时点**：

- 盘前推过 → 收盘后**仍会推**（不同时点）；
- 同一时点内，状态完全没变 → **跳过**（避免重复点击/重试刷屏）；
- 同一时点内，状态变了（如「偏高」→「★买入区间」）→ **立即推送**。

状态文件 `state_timing.json` 只保留最近 60 条记录，不会无限增长。

## 推送通道

复用 `naiyuanwai_daily/config.json` 里的 Server酱 key（`channels.serverchan.key`）。
未配置时只打印、不推送（返回码 3）。

## 计划任务（Windows）

**推荐**：右键 `安装计划任务.ps1` → 使用 PowerShell 运行（自动注册两个时点）。

手动注册（两个时点）：

```powershell
schtasks /create /tn "ETF择时-盘前" /sc weekly /d MON,TUE,WED,THU,FRI /st 09:00 ^
  /tr "D:\...\timing_alert\run_timing.bat --slot pre_open"

schtasks /create /tn "ETF择时-收盘" /sc weekly /d MON,TUE,WED,THU,FRI /st 15:10 ^
  /tr "D:\...\timing_alert\run_timing.bat --slot post_close"
```

## 文件

- `timing_alert.py` — 主程序（纯标准库）
- `run_timing.bat` — 计划任务启动器
- `state_timing.json` — 去重状态（按日期+时点）
- `test_timing_alert.py` / `test_slots.py` — 16 个离线测试
- `timing.log` — 运行日志

## 重要限制

1. **样本只有近 3 年日线，且是牛市**。回撤 8-15% 胜率 100% 是因为样本期内每次下跌都很快涨回。
   遇到 2008/2015 那种级别，规则会失效。
2. **未考虑**手续费、滑点、QDII 溢价、汇率。
3. 提醒只是「历史统计位置」，**不预测未来**，不构成投资建议。