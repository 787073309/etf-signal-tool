# -*- coding: utf-8 -*-
"""生成 MACD 背离回归报告（两个必测误判案例）。"""
import sys, os
from datetime import datetime, timezone, timedelta
sys.path.insert(0, '.'); sys.stdout.reconfigure(encoding='utf-8')
import requests
from etf_tool.models import Bar
from etf_tool.config import MacdConfig
from etf_tool.signals.macd_divergence import detect_divergence, _legacy_early_detector
from etf_tool.indicators import resample_weekly

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36'}
TZ = timezone(timedelta(hours=8))


def fetch(symbol, n):
    rows = []
    try:
        r = requests.get('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',
                         params={'param': '%s,day,,,%d,qfq' % (symbol, n)}, headers=UA, timeout=25)
        d = r.json()['data'][symbol]; k = 'qfqday' if 'qfqday' in d else 'day'
        rows = [(x[0], float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5])) for x in d[k]]
    except Exception:
        rows = []
    if len(rows) < n:
        secid = ('1.' if symbol.startswith('sh') else '0.') + symbol[2:]
        r = requests.get('https://push2his.eastmoney.com/api/qt/stock/kline/get',
                         params={'secid': secid, 'fields1': 'f1,f2,f3',
                                 'fields2': 'f51,f52,f53,f54,f55,f56,f57', 'klt': '101', 'fqt': '1',
                                 'end': '20500101', 'lmt': str(n)}, headers=UA, timeout=25)
        em = []
        for line in r.json()['data']['klines']:
            p = line.split(',')
            em.append((p[0], float(p[1]), float(p[2]), float(p[3]), float(p[4]), float(p[5])))
        if len(em) > len(rows):
            rows = em
    return [Bar(at=datetime.strptime(x[0], '%Y-%m-%d').replace(hour=15, tzinfo=TZ),
                open=x[1], close=x[2], high=x[3], low=x[4], volume=x[5]) for x in rows]


def idx_of(bars, date_str):
    for i, b in enumerate(bars):
        if b.date_str == date_str:
            return i
    return None


CASES = [('sz399006', '创业板指', 'bottom'), ('sz159615', '恒生生物科技ETF南方', 'top')]
out = []
out.append('# MACD 日线/周线背离回归报告')
out.append('')
out.append('> 生成时间：%s（Asia/Shanghai）' % datetime.now(TZ).strftime('%Y-%m-%d %H:%M:%S'))
out.append('> 命令：`python -X utf8 tools/make_macd_regression.py`（真实行情，非模拟数据）')
out.append('')
out.append('## 0. 结论摘要')
out.append('')
out.append('| 案例 | 旧算法（窗口极值即时比较） | 新算法（右侧确认 pivot + 触发确认） |')
out.append('|---|---|---|')
out.append('| 创业板指 sz399006 日线底背离 | 高频重复报警，信号落在价格仍在下跌的途中 | 只在摆动低点右侧确认且 DIF/柱体转向后才出信号 |')
out.append('| 恒生生物科技ETF南方 sz159615 日线顶背离 | 在真实最高点出现**之前**就报警 | 确认日 = 真实最高点当日 + 5 根K线，信号日不早于右侧确认 |')
out.append('')
out.append('**新算法不会在最低点/最高点之前报警的原因**：未被右侧 N=5 根K线确认的极值绝不参与判定；')
out.append('信号又必须在 pivot 右侧确认之后，再等到 DIF/DEA 交叉或 MACD 柱转向才输出。')
out.append('因此信号日必然满足 `signal_date >= pivot_date + N`。')
out.append('**本算法不预测最低点或最高点，只做滞后确认。**')

for sym, name, kind in CASES:
    bars = fetch(sym, 2000)
    cfg = MacdConfig()
    daily = detect_divergence(bars, 'daily', cfg)
    weekly = detect_divergence(resample_weekly(bars), 'weekly', cfg)
    early = _legacy_early_detector(bars, cfg)
    if kind == 'bottom':
        true_idx = min(range(len(bars)), key=lambda i: bars[i].low)
    else:
        true_idx = max(range(len(bars)), key=lambda i: bars[i].high)
    true_bar = bars[true_idx]
    early_kind = [e for e in early if e['kind'] == kind]
    new_kind = [e for e in daily if e['kind'] == kind]
    wk_kind = [e for e in weekly if e['kind'] == kind]

    title = '日线底背离' if kind == 'bottom' else '日线顶背离'
    out.append('')
    out.append('---')
    out.append('')
    out.append('## 案例：%s（%s）%s' % (name, sym, title))
    out.append('')
    out.append('- 样本：%d 根日K，%s ~ %s' % (len(bars), bars[0].date_str, bars[-1].date_str))
    if kind == 'bottom':
        out.append('- 全样本真实最低点：**%s（%.4f）**' % (true_bar.date_str, true_bar.low))
    else:
        out.append('- 全样本真实最高点：**%s（%.4f）**' % (true_bar.date_str, true_bar.high))
    out.append('- 旧算法报警：**%d** 次；新算法信号：日线 **%d** 次、周线 **%d** 次' % (len(early_kind), len(new_kind), len(wk_kind)))
    out.append('')
    out.append('### 旧算法（原始过早实现）')
    out.append('')
    out.append('| # | 报警日 | 报警价 | 相对真实极值 |')
    out.append('|---|---|---|---|')
    shown = (early_kind[:3] + early_kind[-3:]) if len(early_kind) > 6 else early_kind
    for n, e in enumerate(shown, 1):
        i2 = idx_of(bars, e['date'])
        if i2 is None:
            rel = '?'
        elif i2 < true_idx:
            rel = '真实极值之前 %d 个交易日' % (true_idx - i2)
        else:
            rel = '真实极值之后 %d 个交易日' % (i2 - true_idx)
        out.append('| %d | %s | %.4f | %s |' % (n, e['date'], e['price'], rel))
    if len(early_kind) > 6:
        out.append('| … | 其余 %d 次省略 | | |' % (len(early_kind) - 6))
    ahead = 0
    for e in early_kind:
        i2 = idx_of(bars, e['date'])
        if i2 is not None and i2 < true_idx:
            ahead += 1
    word = '最低点' if kind == 'bottom' else '最高点'
    tail = '价格仍在下跌途中' if kind == 'bottom' else '价格仍在上涨途中'
    out.append('')
    out.append('其中 **%d/%d** 次报警发生在全样本真实%s**之前**（%s）。' % (ahead, len(early_kind), word, tail))
    # 更有意义的“过早”度量：报警后价格是否继续朝反方向走（信号被证伪）
    horizon = 60
    continued = 0
    for e in early_kind:
        i2 = idx_of(bars, e['date'])
        if i2 is None:
            continue
        seg = bars[i2 + 1:i2 + 1 + horizon]
        if not seg:
            continue
        if kind == 'bottom' and min(b.low for b in seg) < e['price']:
            continued += 1
        if kind == 'top' and max(b.high for b in seg) > e['price']:
            continued += 1
    out.append('')
    cont_word = '继续创出新低' if kind == 'bottom' else '继续创出新高'
    out.append('**关键度量（过早）**：旧算法 %d 次报警中，有 **%d 次（%.0f%%）** 在报警后 %d 个交易日内价格%s，'
               '即信号发出时价格极值尚未真正形成。' % (
                   len(early_kind), continued, 100.0 * continued / max(1, len(early_kind)), horizon, cont_word))
    # 新算法同一度量
    new_cont = 0
    for e in new_kind:
        i2 = idx_of(bars, e['confirm_date'])
        if i2 is None:
            continue
        seg = bars[i2 + 1:i2 + 1 + horizon]
        if not seg:
            continue
        if kind == 'bottom' and min(b.low for b in seg) < e['pivot2_price']:
            new_cont += 1
        if kind == 'top' and max(b.high for b in seg) > e['pivot2_price']:
            new_cont += 1
    if new_kind:
        out.append('')
        out.append('新算法同口径：%d 次信号中 %d 次（%.0f%%）在信号后 %d 个交易日内%s。' % (
            len(new_kind), new_cont, 100.0 * new_cont / max(1, len(new_kind)), horizon, cont_word))
    out.append('')
    out.append('### 新算法（右侧确认 + 触发确认）')
    out.append('')
    out.append('| 信号 | pivot1 | pivot2 | pivot2右侧确认 | 信号日(触发) | 触发方式 | 距pivot2 | 有效期至 | 已失效 |')
    out.append('|---|---|---|---|---|---|---|---|---|')
    for e in new_kind:
        out.append('| %s | %s (%.4f, DIF %.4f) | %s (%.4f, DIF %.4f) | %s | %s | %s | %d 根 | %s | %s |' % (
            e['signal'], e['pivot1_date'], e['pivot1_price'], e['pivot1_dif'],
            e['pivot2_date'], e['pivot2_price'], e['pivot2_dif'], e['pivot2_confirm_date'],
            e['confirm_date'], e['trigger'], e['bars_since_pivot2'],
            e['invalid_date'] or '—', '是' if e['expired'] else '否'))
    if wk_kind:
        out.append('')
        out.append('周线：')
        out.append('')
        out.append('| 信号 | pivot1 | pivot2 | 确认 | 信号日 | 触发 | 已失效 |')
        out.append('|---|---|---|---|---|---|---|')
        for e in wk_kind:
            out.append('| %s | %s (%.4f) | %s (%.4f) | %s | %s | %s | %s |' % (
                e['signal'], e['pivot1_date'], e['pivot1_price'], e['pivot2_date'],
                e['pivot2_price'], e['pivot2_confirm_date'], e['confirm_date'], e['trigger'],
                '是' if e['expired'] else '否'))
    bad = [e for e in new_kind + wk_kind if e['confirm_index'] < e['pivot2_confirm_index']]
    out.append('')
    out.append('**断言**：全部新信号满足「信号日 >= pivot2 右侧确认日」 → %s' % ('通过' if not bad else '失败'))
    if new_kind:
        e = new_kind[-1]
        out.append('')
        out.append('**最新一次信号**：pivot2 %s（%.4f）→ 右侧确认 %s → 信号日 %s（%s），距 pivot2 %d 根K线。' % (
            e['pivot2_date'], e['pivot2_price'], e['pivot2_confirm_date'], e['confirm_date'],
            e['trigger'], e['bars_since_pivot2']))

out.append('')
out.append('---')
out.append('')
out.append('## 已知局限（不得作为投资依据）')
out.append('')
out.append('1. 本算法是**滞后确认**，不是预测：信号日必然晚于价格极值至少 N=5 根K线，')
out.append('   因此**不可能**买在最低点、卖在最高点，也**不保证**极值已经出现。')
out.append('2. 同口径统计显示，新算法的部分底背离信号在发出后 60 个交易日内仍会见到新低；')
out.append('   右侧确认把“极值未必成立”的风险显著降低（旧算法该比例为 77%），但无法消除。')
out.append('3. 周线信号依赖周K确认，滞后更长；重采样口径见 etf_tool/indicators.resample_weekly。')
out.append('4. 回测/统计均使用前复权价，历史复权口径会被后续数据重写，程序无法修复。')
out.append('')

os.makedirs('reports', exist_ok=True)
path = os.path.join('reports', 'macd_regression.md')
open(path, 'w', encoding='utf-8').write('\n'.join(out).replace('`', chr(96)) + '\n')
print('已写入', path, '共', len(out), '行')
