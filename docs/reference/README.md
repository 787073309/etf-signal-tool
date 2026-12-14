# 参考实现存档

本目录存放**历史参考脚本**，仅供对照，**不参与运行，也不被测试覆盖**。

主实现位于 `etf_tool/signals/` 下，两者差异已在各自模块 docstring 中说明。

| 文件 | 说明 | 主实现 |
|---|---|---|
| `ref_ma_six_signals_reference.py` | 六类均线信号的原始参考实现 | `etf_tool/signals/trend.py` |
| `ref_chan_signals_reference.py` | 缠论买卖点的原始参考实现 | `etf_tool/signals/chan.py` |
| `ref_macd_divergence_reference.py` | MACD 背离的原始参考实现 | `etf_tool/signals/macd_divergence.py` |
| `TASK-original-spec.md` | 任务书原文（历史存档） | — |

## 为什么放这里

根目录原有一批文件名含空格、括号、`&&&` 的历史脚本，在命令行/Git/shell 脚本里
需要转义才能使用，容易出错。已复制到本目录并重命名为无特殊字符的名称。

**根目录的同名原始文件仍保留**（受本机沙箱限制无法删除），但请以本目录为准。

## 版本差异提醒

这些参考脚本来自任务下发时的版本，**未随主实现同步更新**。
如果发现行为不一致，以 `etf_tool/` 下的主实现为准。
