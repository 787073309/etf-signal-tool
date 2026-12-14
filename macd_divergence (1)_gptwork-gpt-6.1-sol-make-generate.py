#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""日/周 MACD 四信号，Python 3.10+，仅使用标准库。

来源：所附《趋势第一指标：MACD》《股票的4种实用买法》的 MACD 部分，
以及《教你炒股票24：MACD对背弛的辅助判断》。下列数值边界是工程定义，
不是文章原有公式；不实现笔、线段、中枢，因此不声称识别严格缠论背驰。

定义（每个周期独立计算）：
  DIF = EMA(close,12)-EMA(close,26); DEA=EMA(DIF,9); HIST=2*(DIF-DEA)。
  EMA 从第一根收盘价初始化，alpha=2/(n+1)，前120根只作预热。
  波段是 HIST 严格同号的连续 K 线。零柱结束当前段；零柱不属任何段。
  只比较相邻的同号已完成段 A、C；必须有一个反号段 B 在中间。
  底：C.low < A.low*(1-price_margin)，C.min_DIF>A.min_DIF+dif_margin，
      C.min_DEA>A.min_DEA+dif_margin，C.area<A.area*(1-area_margin)。
  顶：C.high>A.high*(1+price_margin)，C.max_DIF<A.max_DIF-dif_margin，
      C.max_DEA<A.max_DEA-dif_margin，C.area<A.area*(1-area_margin)。
  area=sum(abs(HIST))；DIF/DEA 比较整个对应段极值，而非价格极值当天。
  默认两段底的 DIF/DEA 极值均<0，顶均>0；每段至少3根。
  B 内至少同一根满足 max(abs(DIF),abs(DEA))/close <= zero_axis_pct。
  两段起点距离 <= max_gap 根；等价/等面积/等指标均不触发。
  参数默认：price_margin=0, dif_margin=0, area_margin=0.05,
            zero_axis_pct=0.01, max_gap=120。
  C 第一次遇到异号或零柱，在该确认 K 线收盘发出一次事件。
  即使过滤失败，C也替换A；不越过最近同号段挑选历史匹配。
  4个名字：daily_bottom、daily_top、weekly_bottom、weekly_top。

防未来约束：输入均为已经收盘的单标的 OHLC，时标为实际收盘时刻，带时区；
  必须按时刻严格递增，禁止缺失、NaN、无穷、重复、非法 OHLC。
  as_of 带时区；函数主动排除 as_of 以后的行。不回填信号至价格高低点。
  所有事件 available_at 是确认K线收盘；最早只能在其后执行交易。
  价格复权必须使用当时可获得的数据；今天下载的前复权历史不保证历史可得性。

周线：为避免臆测节假日，调用者提供 WeekWindow(start,end,complete_at)。
  区间是左闭右开，按市场本地交易日期定义，每段恰7天且不重叠；
  complete_at 是日历预先确定的该周最后交易日收盘时刻，必须落在区间内。
  只有 as_of>=complete_at 才计算，且最后一根日线时刻必须等于 complete_at；
  日线需完整，缺失末日直接报错，其余缺失日需数据源/交易日历外部校验。
  日线不前向填充、空周不造K线；周EMA基于聚合后的周收盘价重新计算。
  周确认信号出现在后一周的确认周K收盘，可能比价格极值晚很多。

使用：python macd_divergence.py --self-test
      python macd_divergence.py daily.csv weeks.csv --as-of 2026-10-09T15:00:00+08:00
日线CSV：at,open,high,low,close（at为带时区ISO时间）。
周历CSV：start,end,complete_at（start/end为YYYY-MM-DD）。
stdout 为事件JSON；没有事件返回[]。可直接导入 detect_four。
"""

# =========================== 先写伪代码 ===========================
# 1. 校验日线、as_of和预先已知的周交易日历；只保留已收盘日线。
# 2. 对日线按时间递推EMA12、EMA26、DEA9；计算DIF及2倍柱值。
# 3. 从预热结束以后开始维护同号柱段；累积面积、价格极值和线极值。
# 4. 柱变号或等于0时，结束当前C段；在当前确认时刻比较最近同号A段：
#    a. 必须有一个反向B段，且B有黄白线同时接近零轴的K线。
#    b. 检查段长度、段距离、价格新极值、DIF/DEA弱化、面积缩小和轴位置。
#    c. 满足则发出底/顶事件，记录A/B/C边界、确认时刻及全部判定证据。
#    d. 无论是否触发，都把当前段设为新的最近同号段。
# 5. 日历中完成时间<=as_of的周，聚合日OHLC；核验最后日线收盘时间。
# 6. 对周K重新递推MACD并执行同一检测算法，产生周底/顶事件。
# 7. 合并四信号；按确认时刻排序。未完成波段与未完成周一律不输出。
# 8. 验证手工正反例、严格边界、递推MACD以及所有历史前缀结果一致性。
# =========================== 真正实现 =============================

from dataclasses import dataclass, asdict
from datetime import datetime, date, timedelta
from math import isfinite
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
class WeekWindow:
    start: date
    end: date
    complete_at: datetime


@dataclass(frozen=True)
class Config:
    fast: int = 12
    slow: int = 26
    signal: int = 9
    warmup: int = 120
    min_segment: int = 3
    max_gap: int = 120
    price_margin: float = 0.0
    dif_margin: float = 0.0
    area_margin: float = 0.05
    zero_axis_pct: float = 0.01

    def __post_init__(self):
        for name in ('fast', 'slow', 'signal', 'warmup', 'min_segment', 'max_gap'):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f'{name} must be a positive integer')
        if self.fast >= self.slow or self.warmup < self.slow + self.signal:
            raise ValueError('require fast<slow and warmup>=slow+signal')
        for name in ('price_margin', 'dif_margin', 'area_margin', 'zero_axis_pct'):
            if not isfinite(getattr(self, name)) or getattr(self, name) < 0:
                raise ValueError(f'invalid {name}')
        if self.price_margin >= 1 or self.area_margin >= 1:
            raise ValueError('price_margin and area_margin must be <1')


def aware(t):
    if not isinstance(t, datetime) or t.tzinfo is None or t.utcoffset() is None:
        raise ValueError('timestamps must be timezone-aware')


def validate(bars):
    prev = None
    for b in bars:
        aware(b.at)
        if prev is not None and b.at <= prev:
            raise ValueError('bars must be strictly increasing; duplicates forbidden')
        vals = (b.open, b.high, b.low, b.close)
        if not all(isfinite(x) and x > 0 for x in vals):
            raise ValueError('OHLC must be finite and positive')
        if not b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high:
            raise ValueError('invalid OHLC range')
        prev = b.at


def macd(bars, cfg=Config()):
    """返回[(DIF,DEA,HIST)]；EMA递推只用当前和过去，不使用居中窗口。"""
    validate(bars)
    out = []
    ef = es = dea = None
    for b in bars:
        if ef is None:
            ef = es = b.close
            dea = 0.0
        else:
            ef += 2 / (cfg.fast + 1) * (b.close - ef)
            es += 2 / (cfg.slow + 1) * (b.close - es)
        dif = ef - es
        if out:
            dea += 2 / (cfg.signal + 1) * (dif - dea)
        out.append((dif, dea, 2 * (dif - dea)))
    return out


@dataclass
class Segment:
    sign: int
    start: int
    end: int
    low: float
    high: float
    min_dif: float
    max_dif: float
    min_dea: float
    max_dea: float
    area: float
    near_zero: bool

    @property
    def length(self):
        return self.end - self.start + 1


def _scan(bars, values, timeframe, cfg):
    """内部纯扫描器；生产调用只由detect()提供自身计算的MACD。"""
    if len(bars) != len(values):
        raise ValueError('length mismatch')
    active = None
    last = {}
    completed = []
    events = []
    ready = False
    for i, (bar, (dif, dea, hist)) in enumerate(zip(bars, values)):
        # 忽略整个预热区；不允许起始于预热区的半段参与比较。
        if i < cfg.warmup:
            continue
        sign = (hist > 0) - (hist < 0)
        if not ready:
            prev_hist = values[i - 1][2]
            prev_sign = (prev_hist > 0) - (prev_hist < 0)
            if sign != 0 and sign == prev_sign:
                continue  # 预热结束时正处在段内：等下一个完整段开始。
            ready = True
        if active is not None and active.sign != sign:
            c = active
            a = last.get(c.sign)
            # A/C必须是最近同号段，中间恰一个反号段；零柱可作为间隔。
            middle = [s for s in completed if a is not None and s.start > a.end]
            if a is not None and len(middle) == 1 and middle[0].sign == -c.sign:
                b = middle[0]
                common = (a.length >= cfg.min_segment and c.length >= cfg.min_segment
                          and c.start - a.start <= cfg.max_gap and b.near_zero
                          and c.area < a.area * (1 - cfg.area_margin))
                if c.sign < 0:
                    price = c.low < a.low * (1 - cfg.price_margin)
                    lines = (a.min_dif < c.min_dif < 0 and a.min_dea < c.min_dea < 0
                             and c.min_dif - a.min_dif > cfg.dif_margin
                             and c.min_dea - a.min_dea > cfg.dif_margin)
                    kind = 'bottom'
                else:
                    price = c.high > a.high * (1 + cfg.price_margin)
                    lines = (0 < c.max_dif < a.max_dif and 0 < c.max_dea < a.max_dea
                             and a.max_dif - c.max_dif > cfg.dif_margin
                             and a.max_dea - c.max_dea > cfg.dif_margin)
                    kind = 'top'
                if common and price and lines:
                    def evidence(s):
                        result = asdict(s)
                        result['start_at'] = bars[s.start].at.isoformat()
                        result['end_at'] = bars[s.end].at.isoformat()
                        return result
                    events.append(dict(signal=f'{timeframe}_{kind}',
                                       available_at=bar.at.isoformat(),
                                       confirmation_index=i,
                                       A=evidence(a), B=evidence(b), C=evidence(c)))
            last[c.sign] = c
            completed.append(c)
            # 只保留最近两种方向的段，避免历史无限增长。
            earliest = min(s.start for s in last.values())
            completed = [s for s in completed if s.start >= earliest]
            active = None
        if sign == 0:
            continue
        near = max(abs(dif), abs(dea)) / bar.close <= cfg.zero_axis_pct
        if active is None:
            active = Segment(sign, i, i, bar.low, bar.high, dif, dif, dea, dea,
                             abs(hist), near)
        else:
            active.end = i
            active.low = min(active.low, bar.low)
            active.high = max(active.high, bar.high)
            active.min_dif = min(active.min_dif, dif)
            active.max_dif = max(active.max_dif, dif)
            active.min_dea = min(active.min_dea, dea)
            active.max_dea = max(active.max_dea, dea)
            active.area += abs(hist)
            active.near_zero |= near
    # 尾段尚未结束：不推测面积，不发出信号。
    return events


def detect(bars, timeframe='daily', cfg=Config()):
    if timeframe not in ('daily', 'weekly'):
        raise ValueError('timeframe must be daily or weekly')
    return _scan(bars, macd(bars, cfg), timeframe, cfg)


def aggregate_weeks(daily, windows, as_of):
    aware(as_of)
    validate(daily)
    previous_end = None
    previous_complete = None
    out = []
    for w in windows:
        aware(w.complete_at)
        if w.end - w.start != timedelta(days=7):
            raise ValueError('weekly windows must span exactly 7 local calendar days')
        if previous_end is not None and w.start < previous_end:
            raise ValueError('weekly windows must be ordered and non-overlapping')
        if not w.start <= w.complete_at.date() < w.end:
            raise ValueError('complete_at must lie within its week')
        if previous_complete is not None and w.complete_at <= previous_complete:
            raise ValueError('weekly completion times must increase')
        previous_end, previous_complete = w.end, w.complete_at
        if w.complete_at > as_of:
            continue
        # 周日期以该日历complete_at的市场时区转换后确定。
        rows = [b for b in daily if w.start <= b.at.astimezone(w.complete_at.tzinfo).date() < w.end
                and b.at <= as_of]
        if not rows:
            continue  # 无交易周不造K线
        if rows[-1].at != w.complete_at:
            raise ValueError('completed week missing final daily bar or calendar mismatch')
        out.append(Bar(w.complete_at, rows[0].open, max(b.high for b in rows),
                       min(b.low for b in rows), rows[-1].close))
    return out


def detect_four(daily, windows, as_of, daily_cfg=Config(), weekly_cfg=Config()):
    """返回稀疏事件表；各确认时刻对应信号=True，其余时刻=False。"""
    aware(as_of)
    validate(daily)
    closed = [b for b in daily if b.at <= as_of]
    weekly = aggregate_weeks(closed, windows, as_of)
    return sorted(detect(closed, 'daily', daily_cfg) + detect(weekly, 'weekly', weekly_cfg),
                  key=lambda e: (datetime.fromisoformat(e['available_at']), e['signal']))


def self_test():
    import unittest
    from datetime import timezone
    from random import Random
    class Tests(unittest.TestCase):
        def bars(self, prices):
            origin = datetime(2020, 1, 1, 15, tzinfo=timezone(timedelta(hours=8)))
            return [Bar(origin + timedelta(days=i), p, p + 1, p - 1, p)
                    for i, p in enumerate(prices)]

        def fixture(self, top=False):
            cfg = Config(fast=2, slow=3, signal=2, warmup=5, min_segment=2)
            prices = [100.] * 5 + [90, 89, 100, 101, 88, 87, 100]
            vals = [(0., 0., 0.)] * 5 + [(-4,-3,-2),(-3,-2,-2),
                    (-.1,-.2,.2),(.1,0,.2),(-2,-1.5,-1),(-1,-.5,-1),(0,0,0)]
            if top:
                prices = [200 - p for p in prices]
                vals = [tuple(-x for x in v) for v in vals]
            return self.bars(prices), vals, cfg

        def test_four_names_and_confirm(self):
            for top in (False, True):
                bars, vals, cfg = self.fixture(top)
                for tf in ('daily', 'weekly'):
                    events = _scan(bars, vals, tf, cfg)
                    self.assertEqual(len(events), 1)
                    self.assertEqual(events[0]['signal'], tf + ('_top' if top else '_bottom'))
                    self.assertEqual(events[0]['available_at'], bars[-1].at.isoformat())
                    self.assertEqual(_scan(bars[:-1], vals[:-1], tf, cfg), [])

        def test_boundaries(self):
            bars, vals, cfg = self.fixture()
            from dataclasses import replace
            self.assertEqual(_scan(bars, vals, 'daily', replace(cfg, area_margin=.5)), [])
            self.assertEqual(_scan(bars, vals, 'daily', replace(cfg, max_gap=3)), [])
            self.assertEqual(_scan(bars, vals, 'daily', replace(cfg, min_segment=3)), [])
            self.assertEqual(_scan(bars, vals, 'daily', replace(cfg, zero_axis_pct=0)), [])
            same = list(bars)
            same[9] = replace(same[9], low=88)
            same[10] = Bar(same[10].at,89,90,88,89)
            self.assertEqual(_scan(same, vals, 'daily', cfg), [])
            equal_lines = list(vals)
            equal_lines[9] = (-4,-3,-1)
            self.assertEqual(_scan(bars, equal_lines, 'daily', cfg), [])
            for k in range(1,len(bars)+1):
                full = _scan(bars, vals, 'daily', cfg)
                self.assertEqual(_scan(bars[:k], vals[:k], 'daily', cfg),
                                 [e for e in full if e['confirmation_index'] < k])

        def test_macd_recursion(self):
            cfg = Config(fast=2, slow=3, signal=2, warmup=5)
            vals = macd(self.bars([10,13]), cfg)
            self.assertEqual(vals[0], (0,0,0))
            self.assertAlmostEqual(vals[1][0], .5)
            self.assertAlmostEqual(vals[1][1], 1/3)
            self.assertAlmostEqual(vals[1][2], 1/3)

        def test_week_completion(self):
            bars = self.bars([10,11,12,13,14,15,16])
            w = WeekWindow(date(2020,1,1),date(2020,1,8),bars[4].at)
            self.assertEqual(aggregate_weeks(bars[:4], [w], bars[3].at), [])
            result = aggregate_weeks(bars[:5], [w], bars[4].at)
            self.assertEqual(result[0], Bar(bars[4].at,10,15,9,14))
            with self.assertRaises(ValueError):
                aggregate_weeks(bars[:4], [w], bars[4].at)

        def test_invalid_and_empty(self):
            bars=self.bars([10,11])
            with self.assertRaises(ValueError): macd([bars[0],bars[0]])
            with self.assertRaises(ValueError): macd([Bar(bars[0].at,10,9,11,10)])
            with self.assertRaises(ValueError): detect_four(bars,[],datetime(2020,1,1))
            self.assertEqual(detect([], 'daily'), [])
            self.assertEqual(detect(self.bars([10]*200)), [])

        def test_real_macd_all_prefixes_daily_weekly(self):
            # 150周：周线也跨过120周预热；人为波动只作算法验证，不作收益验证。
            rng = Random(42)
            prices = [100.]
            for _ in range(749):
                prices.append(max(5, prices[-1] + rng.uniform(-3,3)))
            daily = []
            windows = []
            tz = timezone(timedelta(hours=8))
            for week in range(150):
                monday = date(2020,1,6) + timedelta(days=7*week)
                for day in range(5):
                    p=prices[5*week+day]
                    at=datetime.combine(monday+timedelta(days=day),datetime.min.time(),tz)+timedelta(hours=15)
                    daily.append(Bar(at,p,p+1,p-1,p))
                windows.append(WeekWindow(monday,monday+timedelta(days=7),daily[-1].at))
            full = detect_four(daily,windows,daily[-1].at)
            for k in range(1,len(daily)+1):
                at=daily[k-1].at
                expected=[e for e in full if datetime.fromisoformat(e['available_at'])<=at]
                self.assertEqual(detect_four(daily[:k],windows,at),expected)
            # 未来行即使已提供，也不能影响当前结果。
            at=daily[502].at
            self.assertEqual(detect_four(daily,windows,at),detect_four(daily[:503],windows,at))
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(Tests)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)


def main():
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('daily_csv',nargs='?')
    parser.add_argument('weeks_csv',nargs='?')
    parser.add_argument('--as-of')
    parser.add_argument('--self-test',action='store_true')
    args=parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not all((args.daily_csv,args.weeks_csv,args.as_of)):
        parser.error('require daily_csv weeks_csv --as-of, or --self-test')
    with open(args.daily_csv,encoding='utf-8-sig',newline='') as f:
        daily=[Bar(datetime.fromisoformat(r['at']),*(float(r[c]) for c in ('open','high','low','close')))
               for r in csv.DictReader(f)]
    with open(args.weeks_csv,encoding='utf-8-sig',newline='') as f:
        weeks=[WeekWindow(date.fromisoformat(r['start']),date.fromisoformat(r['end']),
                          datetime.fromisoformat(r['complete_at'])) for r in csv.DictReader(f)]
    print(json.dumps(detect_four(daily,weeks,datetime.fromisoformat(args.as_of)),ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
