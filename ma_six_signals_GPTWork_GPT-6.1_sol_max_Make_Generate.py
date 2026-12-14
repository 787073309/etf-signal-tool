#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""六个日线均线信号，Python 3.10+，标准库，无外部依赖。

依据：用户所附《说说根据20日均线买卖股票》《港股出现很好的买点》
《股票的4种实用买法(1)》。前两文提供均线拐头、年线多头区间、突破回踩
和第二波过滤思路；第三文提示指标适用环境，不额外引入MACD/KDJ等条件。
文章的主观描述没有唯一算法，下述阈值、状态机和质量定义均是工程约定。

【六信号精确定义】
设 M20/M250 为含当日收盘价的20/250根日K简单均线（不是自然日）。
 ABOVE(x,m) := x > m*(1+price_eps)，BELOW(x,m) := x < m*(1-price_eps)。
 默认price_eps=0；等于均线两者均False。均线相对单日变化d=M[t]/M[t-1]-1。
 sign(d)在d>slope_eps时+1，d<-slope_eps时-1，否则0；默认slope_eps=1e-10，
 用于控制浮点误差。均线拐头指当前非零方向与此前最近非零方向相反；
 平台不改变最近非零方向，首次获得方向不叫拐头。

 1. bull（牛市状态）：close在M250上方；年线最近5个日变化均>=-year_flat_eps，
    且今天d250>slope_eps。默认year_flat_eps=0.0002（每日0.02%）。
    “走平并向上翘”定义为最近没有明显下降且今天上升；不要求之前必有平台，
    因而持续向上的年线也符合。要验证过去5个变化需255根完整K线。
 2. bear（熊市状态）：最近pressure_days=3根收盘均在各自M250下方。
    “被压制”用连续收盘确认，不强制年线向下；允许年线上升但价格位于其下。
 3. strong（股价强势状态）：bull，且M20>M250，且close在M20上方。
 4. weak（股价弱势状态）：最近3根收盘均在各自M20下方，且今天d20<-slope_eps。
    “已经拐头向下”按当前下降状态处理，不仅保留拐头当天。
 5. good_buy（好的买点事件）：下面A或B路径成立；均需close>M250且今天M20上升，
    不强制bull的年线斜率条件：买点采用用户写的“位于年线上方”多头区间。
    A 突破回踩：前日close<=前日M20*(1+price_eps)，今日close>今日M20*(1+price_eps)
      时登记突破。突破当日不买，之后1..retest_max_bars=20根内，前日仍在线上，
      当日low<=M20*(1+touch_tol)，high>=M20*(1-touch_tol)，收盘在线上且
      close/M20-1<=near_tol，今天M20向上；默认touch_tol=0.005，near_tol=0.02。
      一次突破只发一次；收盘跌破M20*(1-touch_tol)、收盘不在年线上方、超时则失效。
      突破日必须在年线上方；跨过年线数据不足区不登记突破。
    B 优质上涨后再抬头：按过去rise_bars=20个收盘变化形成上涨窗口；
      终点收盘严格高于这20根历史收盘全部值，涨幅>=rise_return=10%，
      上涨日占比>=rise_up_fraction=60%，窗口最大收盘回撤<=rise_max_drawdown=8%。
      该终点为候选峰，不借助未来确认。以后每个收盘>=候选峰更新/清除候选峰：
      当前若仍满足质量规则则设新峰，否则清除；不跳过新峰选择旧峰。
      峰后超过adjustment_days=45个自然日（严格>，按market_tz当地日期），
      且不超过adjustment_max_bars=180根，今天M20首次由下行转上行，
      收盘在线上且贴线（距M20<=2%），在年线上方，发一次B事件。
      不要求B路径当天最低价触线；“贴着均线买入”指收盘距均线<=near_tol。
      B成功后消耗该峰；峰当日不买。45天仅为一个半月的工程约定。
      港股文提到>2个月、>15%为“中级调整”；用户本题未要求15%，故不强加。
 6. good_sell（好的卖点事件）：M20从最近非零上行方向首次转为下行。
    平台后首个下降也触发；首次可计算时已下降不触发；不预测“将要拐头”。
    不要求跌破M20或年线；它是行情事件，不表示账户实际持有仓位。

【输出/边界】
 每个已收盘日K输出一行，六个字段是bool或None；None表示该信号所需数据不足。
 状态逐日可持续True；买卖事件只在触发日True。bull/bear不会同时True；
 strong和weak不会同时True；牛市可以短期弱势，熊市可以短期卖点。
 未满足任一牛熊条件为中性；不强制把所有行情二分。
 short slope需21根；turn还需要曾观察到反向非零斜率；未观察到时事件False。
 年线不足时good_buy=None，但good_sell仍可独立计算。
 输出包含均线、斜率、拐头、突破/峰时间、买点原因和质量证据，用于复核。
 as_of必须带时区；输入at为真实日K收盘时刻且带时区，按时间严格递增。
 每市场本地日期最多一根，禁止重复、NaN、无穷、零负价、非法OHLC。
 函数主动排除at>as_of；严禁把当日未收盘的动态K线当作已收盘K线传入。
 缺失交易日需上游交易日历核验；停牌日不填充，窗口按实际日K条数。
 历史复权必须是当时可获得的口径；当前前复权数据可能重写历史，程序无法修复。
 信号available_at=该日实际收盘时刻；最早于该时刻之后下单，不能假设已按
 当天收盘价成交。不使用未来K线、中心窗口、负移位、未来确认峰或历史回填。

用法：
 python ma_six_signals.py --self-test
 python ma_six_signals.py daily.csv --as-of 2026-10-09T15:00:00+08:00 > signals.json
 CSV表头at,open,high,low,close；at例如2026-10-09T15:00:00+08:00。
 Python API：compute_signals(bars, as_of, Config())；Config参数可通过dataclasses.replace修改。
"""

# ===================== 先写伪代码（注释） =====================
# 1. 校验参数、OHLC和收盘时刻；按as_of截断；不读取未来行参与计算。
# 2. 顺序遍历每根日K，计算只包含当前及过去的SMA20和SMA250。
# 3. 计算均线相对昨日变化；维护最近非零方向，识别上拐/下拐单次事件。
# 4. 按最近年线变化、价格位置和连续线下收盘天数计算四个持续状态。
# 5. 检查旧突破是否超时/跌破/离开年线；若有效且今天回踩，触发A买点并消耗。
# 6. 检查旧候选峰是否更新/失效；若调整>45天且均线上拐贴线，触发B并消耗。
# 7. 最后登记今天的新突破、新质量峰，保证登记当天不能立即回踩/调整买入。
# 8. 记录当天六信号和证据；数据不足输出None；卖点只在下拐当天发出。
# 9. 用手工案例、临界相等案例、完整历史逐前缀重算和未来扰动验证无未来泄漏。
# ===================== 真正的Python实现 ======================

from dataclasses import dataclass, asdict, replace
from datetime import datetime, timedelta, timezone
from math import fsum, isfinite
from zoneinfo import ZoneInfo
import argparse
import csv
import json


@dataclass(frozen=True)
class Bar:
    at: datetime
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Config:
    short_days: int = 20
    year_days: int = 250
    year_slope_days: int = 5
    pressure_days: int = 3
    price_eps: float = 0.0
    slope_eps: float = 1e-10
    year_flat_eps: float = 0.0002
    touch_tol: float = 0.005
    near_tol: float = 0.02
    retest_max_bars: int = 20
    rise_bars: int = 20
    rise_return: float = 0.10
    rise_up_fraction: float = 0.60
    rise_max_drawdown: float = 0.08
    adjustment_days: int = 45
    adjustment_max_bars: int = 180
    market_tz: str = 'Asia/Shanghai'

    def __post_init__(self):
        for name in ('short_days','year_days','year_slope_days','pressure_days',
                     'retest_max_bars','rise_bars','adjustment_max_bars'):
            v=getattr(self,name)
            if type(v) is not int or v<1:
                raise ValueError(f'{name} must be a positive integer')
        if type(self.adjustment_days) is not int or self.adjustment_days<0:
            raise ValueError('adjustment_days must be a nonnegative integer')
        if self.short_days>=self.year_days:
            raise ValueError('short_days must be < year_days')
        for name in ('price_eps','slope_eps','year_flat_eps','touch_tol','near_tol',
                     'rise_return','rise_up_fraction','rise_max_drawdown'):
            v=getattr(self,name)
            if isinstance(v,bool) or not isinstance(v,(int,float)) or not isfinite(v) or v<0:
                raise ValueError(f'invalid {name}')
        if any(getattr(self,n)>=1 for n in ('price_eps','touch_tol','near_tol','year_flat_eps','slope_eps')):
            raise ValueError('relative tolerances must be <1')
        if self.touch_tol < self.price_eps or self.near_tol <= self.price_eps:
            raise ValueError('require touch_tol>=price_eps and near_tol>price_eps')
        if not 0<=self.rise_up_fraction<=1 or not 0<=self.rise_max_drawdown<1:
            raise ValueError('invalid rise fraction/drawdown')
        ZoneInfo(self.market_tz)


def _aware(at):
    if not isinstance(at,datetime) or at.tzinfo is None or at.utcoffset() is None:
        raise ValueError('datetime must include timezone')


def _validate(bars,cfg):
    tz=ZoneInfo(cfg.market_tz)
    previous=None
    dates=set()
    for b in bars:
        _aware(b.at)
        if previous is not None and b.at<=previous:
            raise ValueError('timestamps must be strictly increasing')
        day=b.at.astimezone(tz).date()
        if day in dates:
            raise ValueError('more than one daily bar per market date')
        dates.add(day)
        vals=(b.open,b.high,b.low,b.close)
        if not all(not isinstance(v,bool) and isinstance(v,(int,float)) and isfinite(v) and v>0 for v in vals):
            raise ValueError('OHLC must be finite positive numbers')
        if not b.low<=min(b.open,b.close)<=max(b.open,b.close)<=b.high:
            raise ValueError('invalid OHLC ordering')
        previous=b.at


def _sma(closes,n):
    # fsum避免累计滚动和的漂移；明确不使用不满窗口的均值。
    return [None if i+1<n else fsum(closes[i-n+1:i+1])/n for i in range(len(closes))]


def _quality(closes,i,cfg):
    if i<cfg.rise_bars:
        return None
    values=closes[i-cfg.rise_bars:i+1]
    if values[-1]<=max(values[:-1]):
        return None
    gain=values[-1]/values[0]-1
    up_fraction=sum(b>a for a,b in zip(values,values[1:]))/cfg.rise_bars
    peak=values[0]
    drawdown=0.0
    for v in values:
        peak=max(peak,v)
        drawdown=max(drawdown,1-v/peak)
    if gain>=cfg.rise_return and up_fraction>=cfg.rise_up_fraction and drawdown<=cfg.rise_max_drawdown:
        return dict(start_index=i-cfg.rise_bars,end_index=i,gain=gain,
                    up_fraction=up_fraction,max_drawdown=drawdown)
    return None


def compute_signals(bars,as_of,cfg=Config()):
    """单标的日K -> 按收盘时刻排序的六信号及可审计证据列表。"""
    bars=list(bars)
    _aware(as_of)
    _validate(bars,cfg)
    bars=[b for b in bars if b.at<=as_of]
    closes=[b.close for b in bars]
    short=_sma(closes,cfg.short_days)
    year=_sma(closes,cfg.year_days)
    tz=ZoneInfo(cfg.market_tz)
    direction=0
    breakout=None
    anchor=None
    result=[]
    above=lambda p,m:p>m*(1+cfg.price_eps)
    below=lambda p,m:p<m*(1-cfg.price_eps)
    for i,b in enumerate(bars):
        m=short[i]
        y=year[i]
        slope=None if i==0 or short[i-1] is None else m/short[i-1]-1
        year_slope=None if i==0 or year[i-1] is None else y/year[i-1]-1
        current=0 if slope is None else (1 if slope>cfg.slope_eps else -1 if slope<-cfg.slope_eps else 0)
        turn_up=current==1 and direction==-1
        turn_down=current==-1 and direction==1
        if current:
            direction=current
        bull=None
        if i>=cfg.year_days-1+cfg.year_slope_days:
            deltas=[year[j]/year[j-1]-1 for j in range(i-cfg.year_slope_days+1,i+1)]
            bull=above(b.close,y) and all(d>=-cfg.year_flat_eps for d in deltas) and year_slope>cfg.slope_eps
        bear=None
        if i>=cfg.year_days+cfg.pressure_days-2:
            bear=all(below(closes[j],year[j]) for j in range(i-cfg.pressure_days+1,i+1))
        strong=None if bull is None else bull and m>y and above(b.close,m)
        weak=None
        if slope is not None and i>=cfg.short_days+cfg.pressure_days-2:
            weak=all(below(closes[j],short[j]) for j in range(i-cfg.pressure_days+1,i+1)) and current==-1
        buy=None if y is None or slope is None else False
        reasons=[]
        buy_evidence={}
        # 必须先处理旧状态，随后才能登记今天的新状态。
        if breakout is not None:
            if (i-breakout>cfg.retest_max_bars or y is None or not above(b.close,y)
                    or b.close<m*(1-cfg.touch_tol)):
                breakout=None
            elif (i>breakout and above(closes[i-1],short[i-1]) and current==1
                  and b.low<=m*(1+cfg.touch_tol) and b.high>=m*(1-cfg.touch_tol)
                  and above(b.close,m) and b.close/m-1<=cfg.near_tol):
                buy=True
                reasons.append('A_breakout_retest')
                buy_evidence['A']={'breakout_index':breakout,'breakout_at':bars[breakout].at.isoformat(),
                                   'bars_since_breakout':i-breakout,'close_distance':b.close/m-1,
                                   'low_distance':b.low/m-1}
                breakout=None
        if anchor is not None:
            k,quality=anchor
            # 平收旧峰也重置计时，避免把不断创新高的上涨算作长期调整。
            if b.close>=closes[k] or i-k>cfg.adjustment_max_bars:
                anchor=None
            else:
                elapsed=(b.at.astimezone(tz).date()-bars[k].at.astimezone(tz).date()).days
                if (buy is not None and above(b.close,y) and turn_up and above(b.close,m)
                        and b.close/m-1<=cfg.near_tol and elapsed>cfg.adjustment_days):
                    buy=True
                    reasons.append('B_quality_rise_adjustment')
                    buy_evidence['B']={'peak_index':k,'peak_at':bars[k].at.isoformat(),
                                      'calendar_days_since_peak':elapsed,'bars_since_peak':i-k,
                                      'close_distance':b.close/m-1,'rise_quality':quality}
                    anchor=None
        if (y is not None and slope is not None and above(b.close,y)
                and above(b.close,m) and not above(closes[i-1],short[i-1])):
            breakout=i
        quality=_quality(closes,i,cfg)
        if quality is not None and anchor is None:
            anchor=(i,quality)
        result.append(dict(index=i,available_at=b.at.isoformat(),bull=bull,bear=bear,
                           strong=strong,weak=weak,good_buy=buy,
                           good_sell=None if slope is None else turn_down,
                           evidence=dict(close=b.close,ma20=m,ma250=y,short_slope=slope,
                                         year_slope=year_slope,turn_up=turn_up,turn_down=turn_down,
                                         buy_reasons=reasons,buy=buy_evidence,
                                         active_breakout_index=breakout,
                                         active_peak_index=None if anchor is None else anchor[0])))
    return result


def self_test():
    import unittest
    from random import Random
    class Tests(unittest.TestCase):
        def bars(self,prices,step=1):
            origin=datetime(2020,1,1,15,tzinfo=timezone(timedelta(hours=8)))
            return [Bar(origin+timedelta(days=i*step),p,p+0.1,p-0.1,p) for i,p in enumerate(prices)]

        def run_prices(self,prices,cfg=Config(),step=1):
            bars=self.bars(prices,step)
            return compute_signals(bars,bars[-1].at,cfg)

        def small(self,**kw):
            return replace(Config(),short_days=2,year_days=5,year_slope_days=2,pressure_days=2,
                           rise_bars=3,**kw)

        def test_sma_against_manual(self):
            self.assertEqual(_sma([1,2,3,4],3),[None,None,2,3])
            rows=self.run_prices(list(range(10,310)))
            self.assertEqual(rows[249]['evidence']['ma250'],134.5)
            self.assertIsNone(rows[253]['bull'])
            self.assertTrue(rows[254]['bull'])
            self.assertTrue(rows[254]['strong'])
            self.assertFalse(rows[254]['bear'])

        def test_bear_weak_and_flat_equal(self):
            falling=self.run_prices(list(range(500,200,-1)))
            self.assertTrue(falling[-1]['bear'])
            self.assertTrue(falling[-1]['weak'])
            self.assertFalse(falling[-1]['bull'])
            flat=self.run_prices([100]*300)
            for name in ('bull','bear','strong','weak','good_buy','good_sell'):
                self.assertFalse(flat[-1][name])

        def test_turn_plateau_is_single_event(self):
            rows=self.run_prices([10,12,14,12,10,8],self.small())
            self.assertEqual([r['index'] for r in rows if r['good_sell']],[4])
            self.assertFalse(rows[5]['good_sell'])
            descending=self.run_prices([14,12,10,8],self.small())
            self.assertFalse(any(r['good_sell'] for r in descending))

        def test_A_retest_and_no_buy_on_breakout(self):
            prices=[10,10,10,10,10,12,10,12,12.2]
            bars=self.bars(prices)
            bars[-1]=replace(bars[-1],low=12.0)
            cfg=self.small(rise_return=10)
            rows=compute_signals(bars,bars[-1].at,cfg)
            self.assertFalse(rows[7]['good_buy'])
            self.assertTrue(rows[8]['good_buy'])
            self.assertEqual(rows[8]['evidence']['buy_reasons'],['A_breakout_retest'])
            self.assertEqual(rows[8]['evidence']['buy']['A']['breakout_index'],7)
            # 同一突破成功后不重复发出买点。
            extended=bars+[Bar(bars[-1].at+timedelta(days=1),12.3,12.4,12.1,12.3)]
            self.assertFalse(compute_signals(extended,extended[-1].at,cfg)[-1]['good_buy'])
            expired=replace(cfg,retest_max_bars=1)
            self.assertTrue(compute_signals(bars,bars[-1].at,expired)[-1]['good_buy'])
            # 回踩距突破2根时超过1根窗口。
            delayed=bars[:8]+[replace(bars[-1],low=12.15)]+[Bar(bars[-1].at+timedelta(days=1),12.21,12.3,12.1,12.21)]
            self.assertFalse(compute_signals(delayed,delayed[-1].at,expired)[-1]['good_buy'])

        def test_B_quality_adjustment(self):
            # 小周期仅用于构造手工案例；业务默认仍为20/250。
            prices=[10,10,10,11,12,13,12.8,12.7,12.6,12.8]
            cfg=self.small(adjustment_days=3,near_tol=.03)
            rows=self.run_prices(prices,cfg)
            self.assertTrue(rows[-1]['good_buy'])
            self.assertIn('B_quality_rise_adjustment',rows[-1]['evidence']['buy_reasons'])
            self.assertEqual(rows[-1]['evidence']['buy']['B']['peak_index'],5)
            boundary=self.run_prices(prices,replace(cfg,adjustment_days=4))
            self.assertNotIn('B_quality_rise_adjustment',boundary[-1]['evidence']['buy_reasons'])
            insufficient=self.run_prices(prices,replace(cfg,rise_return=.5))
            self.assertNotIn('B_quality_rise_adjustment',insufficient[-1]['evidence']['buy_reasons'])

        def test_45_calendar_day_boundary_and_peak_expiry(self):
            prices=[10,10,10,11,12,13,12.8,12.7,12.6,12.8]
            cfg=self.small(near_tol=.03)
            for elapsed,expected in ((45,False),(46,True)):
                bars=self.bars(prices)
                peak_at=bars[5].at
                for idx,days in zip(range(6,10),(10,20,30,elapsed)):
                    bars[idx]=replace(bars[idx],at=peak_at+timedelta(days=days))
                rows=compute_signals(bars,bars[-1].at,cfg)
                self.assertEqual('B_quality_rise_adjustment' in rows[-1]['evidence']['buy_reasons'],expected)
                expired=compute_signals(bars,bars[-1].at,replace(cfg,adjustment_max_bars=3))
                self.assertNotIn('B_quality_rise_adjustment',expired[-1]['evidence']['buy_reasons'])

        def test_quality_and_pressure_boundaries(self):
            cfg=self.small(rise_return=.25,rise_up_fraction=1,rise_max_drawdown=0)
            self.assertIsNotNone(_quality([8,9,9.5,10],3,cfg))
            self.assertIsNone(_quality([8,10,9,10],3,cfg))
            self.assertIsNone(_quality([8,9,9.5,9.9],3,cfg))
            rows=self.run_prices([10,10,10,10,10,9,8],cfg)
            self.assertFalse(rows[5]['bear'])
            self.assertTrue(rows[6]['bear'])

        def test_all_historical_prefixes_and_future_perturbation(self):
            rng=Random(2026)
            prices=[100.]
            for _ in range(599):prices.append(max(5,prices[-1]+rng.uniform(-2,2)))
            bars=self.bars(prices)
            full=compute_signals(bars,bars[-1].at)
            for k in range(1,len(bars)+1):
                self.assertEqual(compute_signals(bars[:k],bars[k-1].at),full[:k])
            k=350
            future=bars[:k]+[replace(b,open=b.open*2,high=b.high*2,low=b.low*2,close=b.close*2) for b in bars[k:]]
            self.assertEqual(compute_signals(future,bars[k-1].at),full[:k])
            for r in full:
                self.assertFalse(r['bull'] and r['bear'])
                self.assertFalse(r['strong'] and r['weak'])
                self.assertFalse(r['good_buy'] and r['good_sell'])

        def test_invalid_empty_and_asof(self):
            bars=self.bars([10,11])
            at=bars[-1].at
            for bad in ([bars[0],bars[0]],list(reversed(bars)),[replace(bars[0],close=float('nan'))],
                        [replace(bars[0],low=12)], [replace(bars[0],at=bars[0].at.replace(tzinfo=None))]):
                with self.assertRaises(ValueError):compute_signals(bad,at)
            with self.assertRaises(ValueError):compute_signals(bars,at.replace(tzinfo=None))
            with self.assertRaises(ValueError):Config(near_tol=0)
            self.assertEqual(compute_signals([],at),[])
            self.assertEqual(compute_signals(bars,bars[0].at),compute_signals(bars[:1],bars[0].at))
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(Tests)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():raise SystemExit(1)


def main():
    parser=argparse.ArgumentParser(description='六个日线均线信号；详见文件开头规则和伪代码。')
    parser.add_argument('csv_file',nargs='?')
    parser.add_argument('--as-of')
    parser.add_argument('--self-test',action='store_true')
    args=parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.csv_file or not args.as_of:parser.error('require csv_file --as-of, or --self-test')
    with open(args.csv_file,encoding='utf-8-sig',newline='') as f:
        bars=[Bar(datetime.fromisoformat(r['at']),*(float(r[c]) for c in ('open','high','low','close')))
              for r in csv.DictReader(f)]
    output=dict(config=asdict(Config()),rows=compute_signals(bars,datetime.fromisoformat(args.as_of)))
    print(json.dumps(output,ensure_ascii=False,indent=2,allow_nan=False))


if __name__=='__main__':main()
