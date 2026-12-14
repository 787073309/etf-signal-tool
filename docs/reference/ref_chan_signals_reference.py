#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""两篇《缠论解读和实战应用》的文章版信号，Python >= 3.10。
安装：pip install pandas numpy
运行：python chan_signals.py stock.csv --output signals.csv
验证：python chan_signals.py --self-test
输入：单只股票日线 CSV，date,open,high,low,close,volume。
可选 market_bull 列：外部基准指数给出的牛市标记（0/1）；缺省不判断牛市。
可选 --listing-date：真实上市日期；第一买点要求数据从上市首日开始。
价格必须采用一致复权口径；不要混用复权价格和未复权价格。

关键口径：文章中的三个买点不是严格缠论第一/第二/第三类买点。
本文按文章排列编号：B1 次新股创新高；B2 年线回踩；B3 中线。
S1 缓慢推升后加速；S2 强劲第一波后的第二波背驰/巨量。
文章明确没有给出笔、线段、分型算法。因此这里没有冒充严格缠论实现。
B3 的中枢用三个连续、互不重叠的日线区间价格范围的交集近似，
这些区间不是经过递归识别的次级别走势类型，只是可复现的量化代理。
所有百分比、窗口、倍数都是工程参数，不是文章原文中的固定数值。
信号在当日收盘后确认；回测最早下一交易日执行，不以当日极值成交。
未做实盘收益验证，也未加入手续费、滑点、停牌、涨跌停和交易制度。
"""
from dataclasses import dataclass
import argparse
import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Config:
    fast: int = 5
    slow: int = 10
    year: int = 250
    volume_window: int = 20
    breakout_volume: float = 1.5
    shrink_volume: float = 0.8
    huge_volume: float = 3.0
    consolidation: int = 60  # 约12交易周；不保证等于12个自然周
    new_stock_max_days: int = 500
    annual_retest_days: int = 30
    annual_tolerance: float = 0.02
    annual_down_days: int = 120
    annual_down_return: float = -0.15
    center_block: int = 20  # 三块共60日，冻结后跟踪突破/回踩
    center_max_width: float = 0.20
    center_expiry: int = 60
    trap_days: int = 5
    pivot_radius: int = 3  # 极值发生后3日才能确认，不回填信号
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


def prepare(data: pd.DataFrame, p: Config) -> pd.DataFrame:
    cols = ['date', 'open', 'high', 'low', 'close', 'volume']
    missing = set(cols) - set(data.columns)
    if missing:
        raise ValueError(f'缺少列：{sorted(missing)}')
    d = data.copy().reset_index(drop=True)
    d['date'] = pd.to_datetime(d['date'], errors='raise')
    if d.date.isna().any() or d.date.duplicated().any() or not d.date.is_monotonic_increasing:
        raise ValueError('date 必须有效、严格递增且不重复；请先按日期排序')
    for col in cols[1:]:
        d[col] = pd.to_numeric(d[col], errors='raise')
    a = d[cols[1:]].to_numpy(dtype=float)
    if not np.isfinite(a).all() or (d[cols[1:5]] <= 0).any().any() or (d.volume < 0).any():
        raise ValueError('价格须为正数，成交量非负，且不能有缺失值/无穷值')
    if ((d.high < d[['open', 'close', 'low']].max(axis=1)) |
        (d.low > d[['open', 'close', 'high']].min(axis=1))).any():
        raise ValueError('OHLC 高低价关系错误')
    if 'market_bull' in d:
        if not d.market_bull.isin([0, 1, True, False]).all():
            raise ValueError('market_bull 必须为完整的0/1列')
        d['market_bull'] = d.market_bull.astype(bool)
    else:
        d['market_bull'] = True  # 表示不启用过滤，不能解释成已经识别出牛市
    d['ma_fast'] = d.close.rolling(p.fast).mean()
    d['ma_slow'] = d.close.rolling(p.slow).mean()
    d['ma_year'] = d.close.rolling(p.year).mean()
    d['volume_base'] = d.volume.shift(1).rolling(p.volume_window).mean()
    d['gap'] = d.ma_fast - d.ma_slow
    return d


def detect_signals(data: pd.DataFrame, p: Config = Config(),
                   listing_date: str | None = None) -> pd.DataFrame:
    """返回每个交易日的信号布尔列及依据。逐日只读取当日及之前的数据。"""
    if min(p.fast, p.slow, p.year, p.volume_window, p.center_block,
           p.pivot_radius, p.consolidation) < 1:
        raise ValueError('窗口参数必须为正整数')
    d = prepare(data, p)
    if listing_date is not None and (d.empty or d.date.iloc[0].normalize() != pd.Timestamp(listing_date).normalize()):
        raise ValueError('第一买点需要从真实上市首日开始的完整日线')
    names = ['B1', 'B2', 'B3_trap', 'B3_retest', 'B3', 'S1', 'S2']
    out = d[['date', 'close']].copy()
    for name in names:
        out[name] = False
    out['reason'] = ''
    annual = None
    center = None
    peaks, troughs = [], []
    used_wave = set()
    b1_peak_used = set()
    s1_active = False

    for i in range(len(d)):
        row = d.iloc[i]
        reasons = []
        def mark(name, reason):
            out.at[i, name] = True
            reasons.append(reason)
        vbase = row.volume_base
        expanded = pd.notna(vbase) and vbase > 0 and row.volume >= p.breakout_volume * vbase
        huge = pd.notna(vbase) and vbase > 0 and row.volume >= p.huge_volume * vbase
        bull = row.market_bull

        # 伪代码：已知真实上市日，找截至昨天的历史最高价及首次出现日期。
        # 若距该高点至少60日、仍属次新股，今天首次收盘突破且放量 -> B1。
        # 这是文章次新股买点的代理，未额外识别首轮连续涨停结束。
        if listing_date is not None and 0 < i < p.new_stock_max_days:
            peak_i = int(d.high.iloc[:i].idxmax())
            peak = d.high.iloc[peak_i]
            if (bull and i - peak_i >= p.consolidation and expanded and
                row.close > peak and d.close.iloc[i-1] <= peak and peak_i not in b1_peak_used):
                mark('B1', '次新股充分调整后放量突破此前历史最高价')
                b1_peak_used.add(peak_i)

        # 伪代码：长期下跌后，放量上穿年线且年线走平/向上，保存突破。
        # 接下来30日内价格回踩年线，缩量、不明显跌破，收阳且重新收于年线上 -> B2。
        # 若明显跌破或超时，取消这次候选；一次突破最多输出一次信号。
        if annual is not None:
            b = annual
            if i-b > p.annual_retest_days or row.close < row.ma_year*(1-p.annual_tolerance):
                annual = None
            elif (i > b and bull and row.low <= row.ma_year*(1+p.annual_tolerance)
                  and row.low >= row.ma_year*(1-p.annual_tolerance)
                  and row.close >= row.ma_year and row.close > row.open
                  and row.volume <= p.shrink_volume*d.volume.iloc[b]):
                mark('B2', '突破年线后缩量回踩，收盘守住年线')
                annual = None
        need = max(p.year+5, p.annual_down_days+1)
        if i >= need and annual is None:
            past_return = d.close.iloc[i-1]/d.close.iloc[i-1-p.annual_down_days]-1
            if (expanded and row.close > row.ma_year and d.close.iloc[i-1] <= d.ma_year.iloc[i-1]
                and row.ma_year >= d.ma_year.iloc[i-5]*(1-0.002)
                and past_return <= p.annual_down_return):
                annual = i

        # 伪代码：只在今天确认 i-radius 日的局部高/低点，不回写过去。
        # 连续同类极值保留更极端者，构造已确认交替波段。
        r = p.pivot_radius
        pivot = None
        if i >= 2*r:
            j = i-r
            w = d.iloc[j-r:i+1]
            is_low = d.low.iloc[j] == w.low.min() and (w.low == w.low.min()).sum() == 1
            is_high = d.high.iloc[j] == w.high.max() and (w.high == w.high.max()).sum() == 1
            if is_low != is_high:
                pivot = ('L' if is_low else 'H', j)
                target = troughs if is_low else peaks
                other = peaks if is_low else troughs
                if target and (not other or target[-1] > other[-1]):
                    better = d.low.iloc[j] < d.low.iloc[target[-1]] if is_low else d.high.iloc[j] > d.high.iloc[target[-1]]
                    if better:
                        target[-1] = j
                    else:
                        pivot = None
                else:
                    target.append(j)

        # 伪代码：将之前60日分成三段，各取[最低价,最高价]，求交集。
        # 交集非空且宽度不过大 -> 冻结代理中枢上下轨；不随突破行情移动。
        # 空头排列时破下轨，5日内快速收回 + 最近两次下跌均线负面积减弱 -> B3_trap。
        # 放量收盘突破上轨，之后首次缩量回踩始终守住上轨、收阳 -> B3_retest。
        # 注意：这里的背驰为近似均线面积比较，不是严格走势级别的趋势背驰。
        if center is not None and i-center['born'] > p.center_expiry:
            center = None
        if center is None and i >= 3*p.center_block:
            blocks = [d.iloc[i-3*p.center_block+k*p.center_block:i-2*p.center_block+k*p.center_block] for k in range(3)]
            zd = max(x.low.min() for x in blocks)
            zg = min(x.high.max() for x in blocks)
            if zd < zg and (zg-zd)/zd <= p.center_max_width:
                center = dict(born=i, zd=zd, zg=zg, trap=None, breakout=None, min_low=np.inf)
        if center is not None:
            c = center
            if c['trap'] is None and row.low < c['zd'] and row.ma_fast < row.ma_slow:
                c['trap'] = i
            if c['trap'] is not None:
                t = c['trap']
                if i-t > p.trap_days:
                    c['trap'] = None
                elif row.close > c['zd'] and row.close > row.open and len(troughs) >= 2:
                    a, b = troughs[-2:]
                    before = [h for h in peaks if h < a]
                    between = [h for h in peaks if a < h < b]
                    divergent = False
                    if before and between:
                        area1 = (-d.gap.iloc[before[-1]:a+1].clip(upper=0)).sum()
                        area2 = (-d.gap.iloc[between[-1]:b+1].clip(upper=0)).sum()
                        divergent = d.low.iloc[b] < d.low.iloc[a] and area1 > 0 and area2 < p.divergence_ratio*area1
                    if bull and divergent and b >= t-r:
                        mark('B3_trap', '中线：跌破代理中枢后快速收回，已确认下跌波段力度减弱')
                        center = None
            if center is not None:
                if c['breakout'] is None and expanded and row.close > c['zg']:
                    c['breakout'] = i
                    c['breakout_volume'] = row.volume
                elif c['breakout'] is not None and i > c['breakout']:
                    c['min_low'] = min(c['min_low'], row.low)
                    if c['min_low'] < c['zg']:
                        center = None  # 回踩进入中枢，失效；不把穿越后收回当成三买
                    elif (bull and row.low <= c['zg']*1.02 and row.close > row.open
                          and row.ma_fast > row.ma_slow
                          and row.volume <= p.shrink_volume*c['breakout_volume']):
                        mark('B3_retest', '中线：放量突破代理中枢后首次缩量回踩，上轨未失守')
                        center = None

        # 伪代码：此前40日缓慢上涨5%-25%，近5日上涨>=10%，
        # 日均上涨速度至少为前期2倍，且连续3根实体>=2.5%的阳线 -> S1。
        # 连续满足的冲顶过程只输出第一次；这是文章“三根长阳”的量化选择。
        n, k = p.slow_rise_days, p.acceleration_days
        accel = False
        if i >= n+k:
            old = d.close.iloc[i-k]/d.close.iloc[i-k-n]-1
            recent = row.close/d.close.iloc[i-k]-1
            bodies = d.close.iloc[i-2:i+1]/d.open.iloc[i-2:i+1]-1
            accel = (p.slow_gain_min <= old <= p.slow_gain_max and recent >= p.acceleration_gain
                     and recent/k >= p.acceleration_multiple*old/n and (bodies >= p.long_body).all())
        if accel and not s1_active:
            mark('S1', '缓慢推升后加速，连续三根长阳')
        s1_active = accel

        # 伪代码：已确认低点L0 -> 高点H1 -> 回调低点L1。
        # 第一波涨幅>=20%，回调5%-30%，第二波创新高；
        # 若今天放巨量，或确认H2且第二波均线正面积<第一波80% -> S2。
        # 第二波背驰必须等高点确认；信号日期为确认日，不能填在H2当天。
        if len(troughs) >= 2:
            l0, l1 = troughs[-2:]
            hs = [h for h in peaks if l0 < h < l1]
            if hs:
                h1 = hs[-1]
                gain = d.high.iloc[h1]/d.low.iloc[l0]-1
                correction = 1-d.low.iloc[l1]/d.high.iloc[h1]
                wave_key = (l0, h1, l1)
                if (gain >= p.first_wave_gain and p.correction_min <= correction <= p.correction_max
                    and wave_key not in used_wave):
                    second_peak = pivot is not None and pivot[0] == 'H' and pivot[1] > l1
                    h2 = pivot[1] if second_peak else i
                    area1 = d.gap.iloc[l0:h1+1].clip(lower=0).sum()
                    area2 = d.gap.iloc[l1:h2+1].clip(lower=0).sum()
                    divergence = second_peak and area1 > 0 and area2 < p.divergence_ratio*area1
                    if d.high.iloc[h2] > d.high.iloc[h1] and (divergence or (huge and row.high > d.high.iloc[h1])):
                        mark('S2', '强劲第一波后的第二波创新高，' + ('确认顶部力度背驰' if divergence else '当日放巨量'))
                        used_wave.add(wave_key)
        out.at[i, 'B3'] = bool(out.at[i, 'B3_trap'] or out.at[i, 'B3_retest'])
        out.at[i, 'reason'] = '；'.join(reasons)
    return out


def self_test():
    # 回归检查：历史前缀与完整序列逐行一致，防止使用未来K线和回填信号。
    rng = np.random.default_rng(42)
    close = 20*np.exp(np.cumsum(rng.normal(0.0005, 0.02, 620)))
    data = pd.DataFrame(dict(date=pd.bdate_range('2020-01-01', periods=len(close)),
        open=close*0.995, high=close*1.025, low=close*0.975,
        close=close, volume=rng.integers(100, 1000, len(close))))
    full = detect_signals(data)
    for n in [60, 150, 300, 500]:
        pd.testing.assert_frame_equal(full.iloc[:n].reset_index(drop=True), detect_signals(data.iloc[:n]))
    # 构造加速上涨，确保S1不仅能运行，还能识别正例。
    c = np.r_[np.linspace(10, 11, 45), 11.33, 11.67, 12.02, 12.38, 12.75]
    s = pd.DataFrame(dict(date=pd.bdate_range('2021-01-01', periods=len(c)),
        open=c/1.03, high=c*1.01, low=c/1.04, close=c, volume=100))
    assert detect_signals(s).S1.any()
    # 牛市过滤只影响买点；无上市日时不输出B1。
    assert not full.B1.any()
    data['market_bull'] = 0
    assert not detect_signals(data)[['B1', 'B2', 'B3']].any().any()
    try:
        detect_signals(data.assign(low=data.high*2))
    except ValueError:
        pass
    else:
        raise AssertionError('非法OHLC未被拒绝')
    print('基础验证通过：前缀一致性、S1正例、买点过滤、上市数据约束、输入校验。')
    print('这些检查不是策略收益回测；B1/B2/B3/S2尚需真实行情标注验证。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', nargs='?')
    parser.add_argument('--output', default='signals.csv')
    parser.add_argument('--listing-date', help='真实上市日YYYY-MM-DD；输入必须从该日开始')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
    elif args.csv:
        result = detect_signals(pd.read_csv(args.csv), listing_date=args.listing_date)
        result.to_csv(args.output, index=False, encoding='utf-8-sig')
        selected = result[['B1', 'B2', 'B3', 'S1', 'S2']].any(axis=1)
        print(result.loc[selected].to_string(index=False))
        print(f'已写入 {args.output}')
    else:
        parser.error('请提供日线CSV或使用 --self-test')
