"""The indicator layer (L2): every chart indicator computed ON THE SERVER, per candle, at any resolution.

[[server-computes-client-renders]]: the browser asks /indicators for the same (ticker | group, res,
window) it asked /candles for, plus a spec list, and receives one value per candle — arrays aligned to
the candle index. It draws them; it computes nothing.

AN INDICATOR IS FED HOW MANY CANDLES, AND OF WHAT SIZE (replacing the unit contract): its period is a count
of candles of the size it is computed on - the chart's, or a set size on a source (~s, below: SPY's weeks, the stock's hours) read at
the chart's candles by the one rule (candles.known_index: each chart candle carries what the source had COMPLETED by its end). There is
no unit: the day is one candle size among the others (the 'days' unit, whose daily value moved inside the day on an intraday chart, is
gone - a candle is a fact once it has closed, the door's law). Every indicator is a streaming STATE MACHINE (step(bar) -> value) run over
the candles it is fed.

Spec grammar: `name:params` (or `name` alone) - "ema:20", "rsi:14", "atr:14", "macd:12,26,9". Output column names are the specs (macd fans out to spec+":line|sig|hist";
spectrum — the EMA spectrum, its param = the MAX period — fans to spec+":<period>" for every
period in its geometric ladder, so the column SET follows the param, not the name; align:126b —
the same ladder collapsed to the aligned-pair FRACTION — fans to spec+":v|hi|lo", hi/lo being the
value only above / at-or-below the 0.5 majority, so the pane paints the state without client math).
The whole-series swing family (the swings chip, the swing readers) lives in swings.py and readers.py; the registry below composes
their grammars. Formulas replicate the browser's (emaSeries/smaSeries/rsiSeries/atrSeries/macdSeries — the parity
targets): EMA seeded by the SMA of the first p values; Wilder RSI seeded on
the first change; Wilder ATR seeded by the mean of the first p true ranges; MACD = EMA(f)-EMA(s),
signal = EMA(sig) of the line, hist = line - signal.
"""

import collections
import functools
import math
import re

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
import lines as _sl
import readers as _rd
import said as _said
import selection as _sel
import swings as _sw



# ---------------------------------------------------------------- the state machines --------------
class EMA:
    """Seeded by the SMA of the first `p` values (null while warming); stepped on the line's values alone (Over)."""
    def __init__(self, p):
        self.p, self.k, self.e, self.run, self.n = p, 2.0 / (p + 1), None, 0.0, 0

    def copy(self):
        o = EMA(self.p); o.e, o.run, o.n = self.e, self.run, self.n; return o

    def step(self, v):
        if self.e is None:
            self.run += v; self.n += 1
            if self.n == self.p:
                self.e = self.run / self.p
            return self.e
        self.e = v * self.k + self.e * (1 - self.k)
        return self.e


def spectrum_periods(n, k=20):
    """The family `spectrum:N` fans into: ~k periods from 2 to N, geometrically spaced (dense at the
    short end where neighbouring EMAs actually differ, sparse at the long end where they barely do),
    deduplicated, ending exactly at N. The ladder is the SERVER's decision — the client asks for a
    max and draws what comes back."""
    n = int(n)
    if n <= 2:
        return [max(1, n)]
    out = {2, n}
    r = (n / 2.0) ** (1.0 / (k - 1))
    v = 2.0
    for _ in range(k - 2):
        v *= r
        out.add(int(round(v)))
    return sorted(out)


class SPECTRUM:
    """The EMA spectrum: one EMA per period in the geometric ladder up to the spec's max, stepped in
    lockstep — the value is a dict keyed by period (the fan columns). ONE machine, so the b/d units,
    warm-up and the intraday partial-session path treat the whole family exactly like any single EMA."""
    def __init__(self, periods):
        self.ms = [(p, EMA(p)) for p in periods]

    def copy(self):
        o = SPECTRUM([]); o.ms = [(p, m.copy()) for p, m in self.ms]; return o

    def step(self, v):
        return {"ema%d" % p: m.step(v) for p, m in self.ms}


class ALIGN:
    """Spectrum ALIGNMENT: the fraction of the ladder's C(n,2) EMA pairs with the faster above the
    slower — 1.0 = perfectly stacked uptrend, 0.0 = fully inverted, ~0.5 = braided/no trend. Ties
    count as NOT aligned (strict >). None until EVERY EMA in the ladder is seeded (unknown is never
    zero). Fans to v (the fraction), hi (only when > 0.5), lo (only when <= 0.5) so the pane can
    paint the majority state without the client computing anything."""
    def __init__(self, periods):
        self.ms = [(p, EMA(p)) for p in periods]
        self.tot = max(1, len(periods) * (len(periods) - 1) // 2)

    def copy(self):
        o = ALIGN([]); o.ms = [(p, m.copy()) for p, m in self.ms]; o.tot = self.tot; return o

    def step(self, v):
        vals = [m.step(v) for _, m in self.ms]
        if any(x is None for x in vals):
            return {"v": None, "hi": None, "lo": None}
        c = 0
        for i in range(len(vals)):
            for j in range(i + 1, len(vals)):
                if vals[i] > vals[j]:
                    c += 1
        f = c / self.tot
        return {"v": f, "hi": f if f > 0.5 else None, "lo": f if f <= 0.5 else None}


class SMA:
    """THE MEAN OF A LINE'S LAST p VALUES; none before it has p (a step is a value: Over)."""
    def __init__(self, p):
        self.p, self.buf = p, []

    def copy(self):
        o = SMA(self.p); o.buf = list(self.buf); return o

    def step(self, v):
        self.buf.append(v)
        if len(self.buf) > self.p:
            self.buf.pop(0)
        if len(self.buf) < self.p:
            return None
        return sum(self.buf) / len(self.buf)


class BOLL:
    """BOLLINGER BANDS: mid = the mean of the line's last `p` values, up / lo = mid +- k POPULATION standard
    deviations of those same values (Bollinger's own definition: divisor N); none before it has p of them, and none over one value.
    Fan {mid, up, lo}."""
    def __init__(self, p, k):
        self.p, self.k, self.buf = p, k, []

    def copy(self):
        o = BOLL(self.p, self.k); o.buf = list(self.buf); return o

    def step(self, v):
        self.buf.append(v)
        if len(self.buf) > self.p:
            self.buf.pop(0)
        vals = self.buf
        if len(vals) < max(self.p, 2):
            return {"mid": None, "up": None, "lo": None}
        m = sum(vals) / len(vals)
        sd = (sum((x - m) ** 2 for x in vals) / len(vals)) ** 0.5
        return {"mid": m, "up": m + self.k * sd, "lo": m - self.k * sd}


class RSI:
    """Wilder RSI: average gain/loss seeded on the first change, then (avg*(p-1)+x)/p; a value once p changes are in (p + 1 values), as every machine waits for its n."""
    def __init__(self, p):
        self.p, self.prev, self.ag, self.al, self.last, self.k = p, None, None, None, None, 0

    def copy(self):
        o = RSI(self.p); o.prev, o.ag, o.al, o.last, o.k = self.prev, self.ag, self.al, self.last, self.k; return o

    def step(self, v):
        if self.prev is None:
            self.prev = v
            return None                                          # the line's first value: no change yet
        ch = v - self.prev
        g, l = max(0.0, ch), max(0.0, -ch)
        self.ag = g if self.ag is None else (self.ag * (self.p - 1) + g) / self.p
        self.al = l if self.al is None else (self.al * (self.p - 1) + l) / self.p
        self.last = 100.0 if self.al == 0 else 100.0 - 100.0 / (1.0 + self.ag / self.al)
        self.prev = v
        self.k += 1
        return self.last if self.k >= self.p else None                # N CANDLES ARE N CANDLES: none until its p changes are in


class CRSI:
    """CONNORS RSI (Larry Connors, 2012): at each close the mean of three readings - Wilder's RSI of the close over
    p1 candles, the RSI over p2 candles of the STREAK (consecutive closes up: +n, down: -n, an unchanged close: 0), and the PERCENT RANK
    of the close's one-candle return among the `look` returns before it (the share of them below it, x 100). None until all three exist
    (the rank needs `look` earlier returns). Connors' own parameters are 3, 2, 100."""
    def __init__(self, p1=3, p2=2, look=100):
        self.p1, self.p2, self.look = p1, p2, look
        self.r1, self.r2, self.prev, self.streak, self.rets, self.last = RSI(p1), RSI(p2), None, 0, [], None

    def copy(self):
        o = CRSI(self.p1, self.p2, self.look)
        o.r1, o.r2, o.prev, o.streak, o.rets, o.last = self.r1.copy(), self.r2.copy(), self.prev, self.streak, list(self.rets), self.last
        return o

    def step(self, v):
        a = self.r1.step(v)
        if self.prev is None:
            self.prev = v
            return self.last
        ch = v - self.prev
        self.streak = (self.streak + 1 if self.streak > 0 else 1) if ch > 0 else ((self.streak - 1 if self.streak < 0 else -1) if ch < 0 else 0)
        b = self.r2.step(float(self.streak))
        ret = v / self.prev - 1.0
        rank = 100.0 * sum(1 for x in self.rets if x < ret) / self.look if len(self.rets) >= self.look else None
        self.rets.append(ret)
        if len(self.rets) > self.look:
            del self.rets[0]
        self.prev = v
        if a is not None and b is not None and rank is not None:
            self.last = (a + b + rank) / 3.0
        return self.last


class WilderAvg:
    """Wilder's average over p values: None until p are in, then their mean, then (avg x (p-1) + x) / p. The ATR's and the ADX's
    smoothing (one definition)."""
    def __init__(self, p):
        self.p, self.out, self.seed = p, None, []

    def copy(self):
        o = WilderAvg(self.p); o.out, o.seed = self.out, list(self.seed); return o

    def step(self, x):
        if self.out is None:
            self.seed.append(x)
            if len(self.seed) == self.p:
                self.out = sum(self.seed) / self.p
        else:
            self.out = (self.out * (self.p - 1) + x) / self.p
        return self.out


class ATR:
    """Wilder ATR over (h, l, c): TR = max(h-l, |h-pc|, |pc-l|); Wilder's average of the TRs (seeded by the mean of the first p).
    A closes-only bar (h/l None) uses the close as its range (close-to-close), like the browser."""
    def __init__(self, p):
        self.p, self.pc, self.avg = p, None, WilderAvg(p)

    def copy(self):
        o = ATR(self.p); o.pc, o.avg = self.pc, self.avg.copy(); return o

    def step(self, bar):
        c = bar["c"]                                       # a candle that traded (Over): it has a close; a closes-only candle's range is its close
        h, l = bar.get("h"), bar.get("l")
        h = c if h is None else h
        l = c if l is None else l
        pc, self.pc = self.pc, c
        if pc is None:
            return self.avg.out
        return self.avg.step(max(h - l, abs(h - pc), abs(pc - l)))


class MACD:
    """line = EMA(f) - EMA(s); signal = EMA(sig) of the line; hist = line - signal. Three outputs."""
    def __init__(self, f, s, sig):
        self.f, self.s, self.sig = EMA(f), EMA(s), EMA(sig)

    def copy(self):
        o = MACD.__new__(MACD); o.f, o.s, o.sig = self.f.copy(), self.s.copy(), self.sig.copy(); return o

    def step(self, v):
        ef, es = self.f.step(v), self.s.step(v)
        line = (ef - es) if (ef is not None and es is not None) else None
        sg = self.sig.step(line) if line is not None else None            # the signal is a machine over the line: stepped on its values
        hist = (line - sg) if (line is not None and sg is not None) else None
        return {"line": line, "sig": sg, "hist": hist}


class FMACD:
    """MACD of the stock's dollar FLOW (the browser's flowMacdSeries / flowMacdRateSeries): flow per bar =
    mfm·v·c with mfm = ((c-l)-(h-c))/(h-l) (0 when any part is missing — the browser's adLine/dailyFlow);
    `cum` = the A/D line (cumulative flow, fMACD) else the daily rate (fRATE). Fan {line, sig, hist}."""
    def __init__(self, f, s, sig, cum):
        self.m, self.cum, self.acc = MACD(f, s, sig), cum, 0.0

    def copy(self):
        o = FMACD.__new__(FMACD); o.m, o.cum, o.acc = self.m.copy(), self.cum, self.acc; return o

    def step(self, bar):
        h, l, c, v = bar.get("h"), bar.get("l"), bar.get("c"), bar.get("v")
        flow = 0.0
        if h is not None and l is not None and c is not None and v is not None and h > l:
            flow = _c.mfm(h, l, c) * v * c
        if self.cum:
            self.acc += flow
            return self.m.step(self.acc)
        return self.m.step(flow)


class WMA:
    """Linearly-weighted MA of the line's last p values (newest weighs most): none before it has p (the browser's wmaSeries)."""
    def __init__(self, p):
        self.p, self.buf = max(1, p), []

    def copy(self):
        o = WMA(self.p); o.buf = list(self.buf); return o

    def step(self, v):
        self.buf.append(v)
        if len(self.buf) > self.p:
            self.buf.pop(0)
        if len(self.buf) < self.p:
            return None
        num = sum(x * (k + 1) for k, x in enumerate(self.buf))       # oldest weight 1 … newest weight p
        den = self.p * (self.p + 1) / 2
        return num / den


def _jsround(x):
    """Math.round: halves round UP (Python's round() is banker's — 24.5 -> 24, JS -> 25)."""
    return int(math.floor(x + 0.5))


class HULL:
    """Hull MA: WMA(2·WMA(n/2) − WMA(n), √n) — the browser's hullSeries composition, as three WMA machines."""
    def __init__(self, n):
        n = max(2, n)
        self.fast, self.slow, self.out = WMA(max(1, _jsround(n / 2))), WMA(n), WMA(max(1, _jsround(n ** 0.5)))   # half-UP rounding like Math.round: an odd n (49 -> 25) must not banker's-round to 24

    def copy(self):
        o = HULL.__new__(HULL); o.fast, o.slow, o.out = self.fast.copy(), self.slow.copy(), self.out.copy(); return o

    def step(self, v):
        f, s = self.fast.step(v), self.slow.step(v)
        if f is None or s is None:
            return None
        return self.out.step(2 * f - s)                                # the outer average is a machine over the difference: stepped on its values


class KAMA:
    """Kaufman adaptive MA (the browser's kamaSeries): efficiency ratio = |net move| / path over `p` bars
    gates the speed between the 2-bar and 30-bar EMA constants; seeded at the line's (p+1)-th value."""
    def __init__(self, p):
        self.p, self.hist, self.k = p, [], None                       # hist: the last p+1 values

    def copy(self):
        o = KAMA(self.p); o.hist, o.k = list(self.hist), self.k; return o

    def step(self, v):
        self.hist.append(v)
        if len(self.hist) > self.p + 1:
            self.hist.pop(0)
        if self.k is None:
            if len(self.hist) == self.p + 1:
                self.k = v
            return self.k
        path = sum(abs(self.hist[j] - self.hist[j - 1]) for j in range(1, len(self.hist)))
        er = abs(v - self.hist[0]) / path if path > 0 else 0.0
        fast, slow = 2 / 3, 2 / 31
        sc = (er * (fast - slow) + slow) ** 2
        self.k = self.k + sc * (v - self.k)
        return self.k


class RVWAP:
    """Range VWAP: ONE number for the whole series fed — Σ(vw·v)/Σ(v) over every bar (per-bar VWAP,
    close fallback), i.e. the average cost basis of everything that traded in the requested window.
    Streams a running value; the client asks for the VISIBLE window and takes the last (= whole-window)
    value as a horizontal line. Requires volume: null throughout when no bar has any."""
    def __init__(self):
        self.sw, self.sd = 0.0, 0.0

    def copy(self):
        o = RVWAP(); o.sw, o.sd = self.sw, self.sd; return o

    def step(self, bar):
        v = bar.get("v")
        if v is None or v <= 0:
            return (self.sd / self.sw) if self.sw > 0 else None
        p = _c.vwap_of(bar.get("vw"), v, "the VWAP line")
        self.sw += v; self.sd += p * v
        return self.sd / self.sw


class RANGEPCT:
    """THE TYPICAL DAY'S RANGE over the last n bars, in percent of the price: the mean of true range / close - the x ATR swing
    unit's own arithmetic (swings.trail_atr_pct, the same numbers bar for bar - a rig holds them equal) with the window a parameter
    (the unit itself is 63). The building block of the ratio that separated the swing turn's trades."""
    def __init__(self, n):
        self.n, self.prev, self.q, self.sm = n, None, [], 0.0

    def copy(self):
        o = RANGEPCT(self.n); o.prev, o.q, o.sm = self.prev, list(self.q), self.sm; return o

    def step(self, bar):
        c = bar["c"]; h = bar.get("h"); l = bar.get("l")              # a candle that traded (Over)
        h = c if h is None else h; l = c if l is None else l
        tr = (max(h, self.prev) - min(l, self.prev)) if self.prev is not None else h - l
        self.prev = c
        if c > 0:
            r = tr / c; self.q.append(r); self.sm += r
        while len(self.q) > self.n:
            self.sm -= self.q.pop(0)
        return (100.0 * self.sm / len(self.q)) if len(self.q) >= self.n else None   # N CANDLES ARE N CANDLES: none until its n are in


class WIGGLE:
    """THE STOCK'S OWN WIGGLE as a chip, in percent of the price: the running median of true range / close over the whole history
    so far - the x wiggle swing unit (swings.wiggle_pct, the same numbers bar for bar - a rig holds them equal). Its one field: its first
    candle, the traded candles it waits for (usual swings.WIG_MIN, the swing machines' own - one place for its meaning)."""
    def __init__(self, first=None):
        self.first = _sw.WIG_MIN if first is None else int(first)
        self.prev, self.trs, self.out = None, [], None

    def copy(self):
        o = WIGGLE(self.first); o.prev, o.trs, o.out = self.prev, list(self.trs), self.out; return o

    def step(self, bar):
        import bisect
        c = bar["c"]; h = bar.get("h"); l = bar.get("l")              # a candle that traded (Over): a slot with none is no step, and has no value
        h = c if h is None else h; l = c if l is None else l
        if c <= 0:
            return self.out
        tr = (max(h, self.prev) - min(l, self.prev)) if self.prev is not None else h - l
        self.prev = c
        bisect.insort(self.trs, tr / c)
        if len(self.trs) >= self.first:
            m = len(self.trs) // 2
            self.out = 100.0 * (self.trs[m] if len(self.trs) % 2 else (self.trs[m - 1] + self.trs[m]) / 2)
        return self.out


class CHOP:
    """THE CHOPPINESS INDEX (E. W. Dreiss; TradingView's built-in CHOP): over the last n bars,
    100 * log10(sum of the true ranges / (highest high - lowest low)) / log10(n). The ground covered bar by bar against the box
    the bars ended up in: 100 = all movement, no progress (a range); toward 0 = a straight line. TR = max(h-l, |h-pc|, |pc-l|),
    the first bar's TR = h-l; a closes-only bar uses its close as its range. None until n bars are in, and while the box is flat."""
    def __init__(self, n):
        self.n, self.pc, self.q = n, None, []

    def copy(self):
        o = CHOP(self.n); o.pc, o.q = self.pc, list(self.q); return o

    def step(self, bar):
        import math
        c = bar["c"]                                       # a candle that traded (Over)
        h, l = bar.get("h"), bar.get("l")
        h = c if h is None else h
        l = c if l is None else l
        pc, self.pc = self.pc, c
        tr = (h - l) if pc is None else max(h - l, abs(h - pc), abs(pc - l))
        self.q.append((tr, h, l))
        if len(self.q) > self.n:
            self.q.pop(0)
        if len(self.q) < self.n:
            return None
        box = max(v[1] for v in self.q) - min(v[2] for v in self.q); ground = sum(v[0] for v in self.q)
        if box <= 0 or ground <= 0:
            return None
        return 100.0 * math.log10(ground / box) / math.log10(self.n)


class ADX:
    """THE AVERAGE DIRECTIONAL INDEX (J. Welles Wilder, 1978; the ADX line of TradingView's DMI): how strongly
    the price trends, whichever way, 0 to 100. From the second bar: +DM = the high's rise over the previous high when it beats the
    low's fall and is above 0, else 0; -DM = the low's fall below the previous low likewise; TR = max(h-l, |h-pc|, |pc-l|). Each is
    smoothed by Wilder's average over n (WilderAvg; the TR's is the ATR); +DI = 100 x +DM / TR, -DI = 100 x -DM / TR; DX =
    100 x |+DI - -DI| / (+DI + -DI), 0 when both are 0; ADX = Wilder's average of DX over n - the first at the (2n)th bar.
    A closes-only bar uses its close as its high and low; a slot with no close is no candle (Over): no step, no value."""
    def __init__(self, n):
        self.n, self.ph, self.pl = n, None, None
        self.tr, self.pdm, self.mdm, self.adx = ATR(self.n), WilderAvg(self.n), WilderAvg(self.n), WilderAvg(self.n)

    def copy(self):
        o = ADX(self.n); o.ph, o.pl = self.ph, self.pl
        o.tr, o.pdm, o.mdm, o.adx = self.tr.copy(), self.pdm.copy(), self.mdm.copy(), self.adx.copy(); return o

    def step(self, bar):
        h, l, c = bar.get("h"), bar.get("l"), bar["c"]      # a candle that traded (Over)
        h = c if h is None else h
        l = c if l is None else l
        tr = self.tr.step({"h": h, "l": l, "c": c})
        ph, pl = self.ph, self.pl
        self.ph, self.pl = h, l
        if ph is None:
            return None
        up, dn = h - ph, pl - l
        pdm = self.pdm.step(up if (up > dn and up > 0) else 0.0)
        mdm = self.mdm.step(dn if (dn > up and dn > 0) else 0.0)
        if tr is None:
            return None
        pdi, mdi = (100.0 * pdm / tr, 100.0 * mdm / tr) if tr > 0 else (0.0, 0.0)
        return self.adx.step(0.0 if pdi + mdi == 0 else 100.0 * abs(pdi - mdi) / (pdi + mdi))


class CMF:
    """Chaikin Money Flow over N candles: Σ(mfm·v)/Σv, mfm = candles.mfm from the candle's own
    h/l/c/v (the browser's cmfSeries): only VALID bars (h>l, v>0) enter the window; the window drops
    entries older than its last N candles (a candle is one that traded: Over - a slot with no trade is no step); defined once N candles have traded, as a sum's or an average's, and Σv > 0: no count of its own beside the window's (2026-11-04; it had a 5). THE ONE
    DEFINITION: the map's CMF is this line (the saved line cmf), the List's over its window cmf_of."""
    def __init__(self, n):
        self.n, self.i, self.q = n, -1, []

    def copy(self):
        o = CMF(self.n); o.i, o.q = self.i, list(self.q); return o

    def step(self, bar):
        self.i += 1
        h, l, c, v = bar.get("h"), bar.get("l"), bar.get("c"), bar.get("v")
        if h is not None and l is not None and c is not None and v is not None and v > 0 and h > l:
            self.q.append((self.i, _c.mfm(h, l, c) * v, v))
        while self.q and self.q[0][0] <= self.i - self.n:
            self.q.pop(0)
        if not self.q or self.i + 1 < self.n:
            return None
        return sum(x[1] for x in self.q) / sum(x[2] for x in self.q)   # the window summed afresh: running totals leave a residue that reads as a value when the window empties, and drift from the same sum made anew


def cmf_of(h, l, c, v):
    """CMF OVER THESE CANDLES AT ONCE, as arrays of one name (the List's rows over its window, 2026-11-04): the CMF machine's value after stepping over them - a rig at the seam holds them
    equal. None where it would have none."""
    ok = np.isfinite(h) & np.isfinite(l) & np.isfinite(c) & np.isfinite(v) & (v > 0) & (h > l)
    if not ok.any():
        return None
    return float((_c.mfm(h[ok], l[ok], c[ok]) * v[ok]).sum() / v[ok].sum())


class CMFFINE:
    """CMF over N candles with the money flow attributed at 1-MINUTE resolution: each candle brings its
    (mfv, lit) minute sums (the accessor's flow columns: its own minutes, at any size); the window rolls
    over the last N CANDLES (a candle without minutes counts as 0 flow); defined once N candles are in,
    CMF's rule, and Σ lit > 0."""
    def __init__(self, n):
        self.n, self.q = n, []

    def copy(self):
        o = CMFFINE(self.n); o.q = list(self.q); return o

    def step(self, bar):
        m, v = bar.get("mfv") or 0.0, bar.get("lit") or 0.0
        self.q.append((m, v))
        while len(self.q) > self.n:
            self.q.pop(0)
        sv = sum(x[1] for x in self.q)
        return (sum(x[0] for x in self.q) / sv) if (sv > 0 and len(self.q) >= self.n) else None


class EFFORT:
    """Volume EFFORT (the browser's effortSeries): this bar's volume (shares, or dollars = v·vw with `dollar`)
    vs the MEDIAN of the prior n valid volumes — bar space, so it adapts to any granularity; defined once its n
    are in (median = sorted[floor(k/2)])."""
    def __init__(self, n, dollar):
        self.n, self.dollar, self.buf = n, bool(dollar), []

    def copy(self):
        o = EFFORT(self.n, self.dollar); o.buf = list(self.buf); return o

    def step(self, bar):
        v = bar.get("v")
        if self.dollar and v is not None:
            p = _c.vwap_of(bar.get("vw"), v, "dollar volume")
            v = v * p if p is not None else None
        if v is None:
            return None
        out = None
        if len(self.buf) >= self.n:                                     # N CANDLES ARE N CANDLES: none until its n prior are in
            m = sorted(self.buf)[len(self.buf) // 2]
            out = (v / m) if m > 0 else None
        self.buf.append(v)
        if len(self.buf) > self.n:
            self.buf.pop(0)
        return out


class EFFPCT:
    """Volume RARITY (the browser's effortPct): the percentile of this bar's volume among the prior ≤ n valid
    volumes (how RARE, vs EFFORT's how BIG); needs its n prior; Math.round half-up."""
    def __init__(self, n, dollar):
        self.n, self.dollar, self.buf = n, bool(dollar), []

    def copy(self):
        o = EFFPCT(self.n, self.dollar); o.buf = list(self.buf); return o

    def step(self, bar):
        v = bar.get("v")
        if self.dollar and v is not None:
            p = _c.vwap_of(bar.get("vw"), v, "dollar volume")
            v = v * p if p is not None else None
        if v is None:
            return None
        out = None
        if len(self.buf) >= self.n:                                     # N CANDLES ARE N CANDLES: none until its n prior are in
            below = sum(1 for x in self.buf if x < v)
            out = _jsround(below / len(self.buf) * 100)
        self.buf.append(v)
        if len(self.buf) > self.n:
            self.buf.pop(0)
        return out


class OFFEX:
    """The off-exchange share per candle (offExchFrac, attached from the minutes) and whether it is ELEVATED
    for this name (the browser's _offexHot): >= 1.4x its own median over the prior ≤ n valid shares AND
    >= +8pp absolute, needs its n prior (never hot before them); a macro-event day (rebalance / witching / OpEx ... the mechanical
    closing auction) is never hot. -> {frac, hot}."""
    def __init__(self, n):
        self.n, self.buf = n, []

    def copy(self):
        o = OFFEX(self.n); o.buf = list(self.buf); return o

    def step(self, bar):
        p = bar.get("offExchFrac")
        if p is None:
            return {"frac": None, "hot": False}
        hot = False
        if len(self.buf) >= self.n and not bar.get("macroDay"):        # N CANDLES ARE N CANDLES: never hot before its n prior
            m = sorted(self.buf)[len(self.buf) >> 1]
            hot = bool(p >= m * 1.4 and p - m >= 0.08)
        self.buf.append(p)
        if len(self.buf) > self.n:
            self.buf.pop(0)
        return {"frac": p, "hot": hot}


# ---------------------------------------------------------------- the swing family (whole-series) ------
# The structure (swings, sweff) lives in library/swings.py, the readers that trade it (swbreak, swturn) in library/readers.py -
# split out 2026-09-28. Their names are decided by READING them: each module's parse is the one grammar of its names, and a name
# belongs when it parses. Here the two are one registry for the evaluator and the spec check.
def _series_asof(fn, name, ps, cands, i1):
    """A whole-series structure (the swings) computed on the candles of its series ENDED by the moment the client's last VISIBLE
    candle (i1) is read through - candles.known_index, the one cut every reader on a chart reads by - its columns padded back to the
    tape's length. A STRUCTURE IS MADE OF ENDED CANDLES: its unit and its turns run through the last ended candle of what it reads,
    the chart's own candles or another series' alike; a candle under way is drawn on the chart and never read into it (a close not
    yet set is no close) - so the structure and a strategy reading the same swings say one version. The bars after the viewport are the future, and a turn only they
    confirm is not yet a turn (a scrubbed chart drew the leg to a high that only the following weeks confirmed)."""
    N = len(cands)
    k = _c.known_index(cands, [cands[N - 1 if i1 is None else max(0, min(N - 1, int(i1)))]])[0] if N else None
    k = -1 if k is None else k                                    # the last candle ended by then (-1: none)
    r = fn(name, ps, cands[:k + 1])
    if k < N - 1:
        pad = N - 1 - k
        r["cols"] = {c_: (list(v) + [None] * pad) for c_, v in r["cols"].items()}
    return r


class _SeriesNames:
    """The whole-series names: a structure name (swings.parse) or a reader name (readers.parse) - membership by parsing."""
    def __contains__(self, name):
        return _sw.is_name(name) or _rd.is_name(name)

    def __getitem__(self, name):
        if _sw.is_name(name):
            return _sw.chip
        if _rd.is_name(name):
            raise KeyError("%s is a strategy: the engine runs it (library/engine_chart.py), never a series function" % name)   # (2026-10-03: the old fold removed)
        raise KeyError(name)


SERIES_FN = _SeriesNames()                           # whole-series indicators: name -> fn(name, params, cands) -> {cols, marks, vlines, rects, meta}
SERIES_GRAMMAR = _sw.GRAMMAR + " | " + _rd.GRAMMAR


# ---------------------------------------------------------------- the tape overlays (window-relative) ---
def _tape(name, ps, cands, a, b):
    """consol | coil | setup | absorb | wallsig (v1 confirmation) | wallrev (v2 reversal) | shelves | ribbon over the VISIBLE bars a..b of the
    candle series (viz/tape.py — every one of these is scale-relative: its window is a fraction of what is
    on screen). -> {marks, shades, rays, ribbon, meta} in bar space. shelves:<net>b carries the chart's
    candle-colour rule (net for hollow/gapless), like streak."""
    import tape
    o = [c.get("o") for c in cands]; cl = [c.get("c") for c in cands]; h = [c.get("h") for c in cands]
    l = [c.get("l") for c in cands]; v = [c.get("v") for c in cands]; vw = [c.get("vw") for c in cands]
    out = {"marks": [], "shades": [], "rays": [], "ribbon": [], "meta": {}}
    if b < a or b >= len(cands):
        return out
    if name == "consol":
        out["shades"] = tape.consol_spans(cl, h, l, a, b)
    elif name == "coil":
        out["shades"] = tape.coil_spans(cl, h, l, v, a, b)
    elif name == "setup":
        r = tape.setup_signals(o, cl, h, l, v, a, b)
        out["shades"], out["marks"], out["meta"] = r["spans"], r["marks"], {"live": r["live"]}
    elif name == "absorb":
        out["shades"] = tape.absorb_spans(o, cl, h, l, v, a, b)
    elif name in ("wallsig", "wallrev"):
        r = (tape.wall_signals if name == "wallsig" else tape.wall_signals2)(o, cl, h, l, v, a, b)
        out["marks"], out["rays"] = r["marks"], r["rays"]
    elif name == "shelves":
        out["rays"] = tape.shelf_rays(o, cl, vw, v, a, b, net=bool(ps and ps[0]))
    elif name == "ribbon":
        hull = _run("hull:%d" % tape.ribbon_period(a, b), cands)
        out["ribbon"] = tape.trend_ribbon(cl, hull, a, b)
    return out


# ---------------------------------------------------------------- events (earnings markers + EPS bars, macro lines) ---
def _events(name, ps, cands, ticker, group, res, eth):
    """earn -> {earn: [t...], bars: [...]} (a group average has no filings: empty); macro -> {macro: [...]} —
    viz/events.py lands the calendar on this candle series (fractional t in gaps)."""
    import events as _ev
    if name == "macro":
        return {"macro": _ev.macro_lines(cands)}
    if group is not None or not ticker:
        return {"earn": [], "bars": []}
    return _ev.earn_events(ticker, cands)


EVENT_FN = {"earn": _events, "macro": _events}       # per-series event families: name -> fn(name, params, cands, ticker, group, res, eth) -> the events payload
EACH = "each"                                          # EACH (a line written for one name, made for every member of a group): each(<line>) - its parentheses hold the line read for each member, on the group's chart
EACH_WORDS = "for each member: %s"                     # THE WORDS OF EACH, ONE OWNER: a line read for every member, as the server says it - the preset's words, a chip's label (served with the each operator in /machines)
WORDS = {"open": "open", "high": "high", "low": "low", "close": "close", "volume": "volume", "dollars": "dollar volume",   # THE WORDS OF A MACHINE, ONE OWNER: the candle's parts by their words, every machine by its name in words - the add row's, every line said, every refusal
         "flow": "money flow", "adx": "ADX", "atr": "ATR", "beta": "beta vs SPY", "boll": "Bollinger", "cmf": "CMF", "cmffine": "CMF (fine)", "streak": "candle streak", "chop": "choppiness index",
         "crsi": "Connors RSI", "ibs": "IBS", "ema": "EMA", "impact": "impact λ", "kama": "KAMA", "macd": "MACD", "rangepct": "range %", "ret": "return", "rsi": "RSI", "secavg": "sector avg",
         "secspy": "sector vs SPY", "sma": "SMA", "std": "spread over n candles", "spectrum": "spectrum EMA", "align": "spectrum alignment", "subavg": "subsector avg", "subsec": "subsector vs sector", "sum": "sum over n candles",
         "vwema": "VWEMA", "rbeta": "vs market β", "rsec": "vs sector", "rspy": "vs SPY", "rsub": "vs subsector", "nvwap": "VWAP (net $)", "rvwap": "VWAP (range)", "wiggle": "wiggle (lifetime)",
         "lag": "the value n candles back", "ln": "ln", "wma": "WMA", "hull": "Hull MA", "kalman": "Kalman trend", "poly": "quadratic fit", "effort": "volume effort", "effpct": "volume rarity",
         "offex": "off-exchange share", "fmacd": "MACD of the accumulated money flow", "frate": "MACD of money flow"}   # EVERY MACHINE HAS WORDS: the rig refuses a machine without them, so no key is ever said in their place
MEMBER_LEAVES = {"othersgeo": "the geometric average of the others"}   # the lines a member has only as a member of a group: read inside each, bound to the group on view and that member (group_line.each)
EXTREMES = {"highest": "the highest among the group's members", "lowest": "the lowest among the group's members"}   # A GROUP READS A LINE DRAWN FOR EACH MEMBER ACROSS ITS MEMBERS: the highest or the lowest of the members' values at a close (group_facts.extreme_among, the one definition) - one fact of the group, the same for every member, written highest(L) / lowest(L) inside each(...)
MEMBER_PLACES = dict({"rank": "its rank among the group's members", "placed": "how many of the group's members are ranked"}, **EXTREMES)   # A MEMBER'S PLACE AMONG THE GROUP ON VIEW, BY A LINE (group_facts.place_among, the one definition): rank(line), placed(line) - written without a grouping, inside each(...) on a group's chart; with one (~g<grouping>) they are a name's own, among the group its grouping gives it
NO_EACH = "each member's line reads a group's members: a name's chart is one name, with no members"   # said where an each is asked of a name, and in the add row's menu (subjects)
NOT_ALONE = "%s is a member's, read against the group on view: it stands inside each(...) on a group's chart"   # a member's leaf outside each
EACH_READS = "%s reads more than a member's candles (a benchmark, the money flow or the window): each member's line reads its candles and its group alone"
LAYERS = {"members": "a group's members' own lines in the line's units, at these candles (group_line.member_lines)"}   # THE MEMBERS' LINES ARE A LAYER (2026-10-30): per-series layers asked by name beside the indicators and the events; A LAYER'S LINES ARE THE REPLY'S OWN FACT FOR THE SPEC THAT ASKED: its members named under that spec (meta[spec].members, the group's order), each member's column spec + ":" + its id. The members' lines in the line's units are not yet an each: a member's base reads the group's line at its first candle (group_line.member_base), a fact of the pair, not of the name alone
WINDOW_FN = {n: _tape for n in ("consol", "coil", "setup", "absorb", "wallsig", "wallrev", "shelves", "ribbon")}   # window-relative shape families: name -> fn(name, params, cands, i0, i1) -> {marks, shades, rays, ribbon, meta}


class CLOSE:
    """The close itself as a spec ("close:b") — the base of a derivative chain (close~d = change per bar)."""
    def copy(self): return CLOSE()
    def step(self, v): return v


class RET:
    """THE RETURN OVER THE LAST n VALUES (2026-10-21, the treemap's 'return over the window' as a line of the language): this value over
    the line's value n values before it, minus one - none before it has n + 1, None where the base is not positive. Over the member's
    own candles, like every machine."""
    def __init__(self, n):
        self.n, self.buf = n, []

    def copy(self):
        o = RET(self.n); o.buf = list(self.buf); return o

    def step(self, v):
        self.buf.append(v)
        if len(self.buf) > self.n + 1:
            self.buf.pop(0)
        if len(self.buf) < self.n + 1:
            return None
        base = self.buf[0]
        return None if base <= 0 else v / base - 1.0


class LN:
    """THE LOG OF A LINE (2026-11-04, every pair of a set): log(B/A) is minus log(A/B) and its average is minus the other's, so 'A/B above its average' and 'B/A below its average' are one condition, which on the ratio itself they are not. None where the line is not above 0."""
    def copy(self):
        return self

    def step(self, v):
        return math.log(v) if v > 0 else None


class LAG:
    """A LINE n VALUES AGO (2026-11-04, the language's own way to say 'the move excluding the last n candles': ret:231(lag:21)): the line's value n values before this one; none
    before it has n + 1."""
    def __init__(self, n):
        self.n, self.buf = n, []

    def copy(self):
        o = LAG(self.n); o.buf = list(self.buf); return o

    def step(self, v):
        self.buf.append(v)
        if len(self.buf) > self.n + 1:
            self.buf.pop(0)
        return self.buf[0] if len(self.buf) == self.n + 1 else None


class STD:
    """THE SPREAD OF A LINE OVER ITS LAST n VALUES (2026-11-04): their population standard deviation; none before it has n, and none
    over one value (one value has no spread)."""
    def __init__(self, n):
        self.n, self.buf = n, []

    def copy(self):
        o = STD(self.n); o.buf = list(self.buf); return o

    def step(self, v):
        self.buf.append(v)
        if len(self.buf) > self.n:
            self.buf.pop(0)
        vals = self.buf
        if len(vals) < max(self.n, 2):
            return None
        m = sum(vals) / len(vals)
        return (sum((x - m) ** 2 for x in vals) / len(vals)) ** 0.5


class SUM:
    """THE SUM OF A LINE'S LAST n VALUES (2026-10-21, the treemap's 'dollar volume over the window' = sum:n(dollars)); none before it
    has n."""
    def __init__(self, n):
        self.n, self.buf = n, []

    def copy(self):
        o = SUM(self.n); o.buf = list(self.buf); return o

    def step(self, v):
        self.buf.append(v)
        if len(self.buf) > self.n:
            self.buf.pop(0)
        if len(self.buf) < self.n:
            return None
        return sum(self.buf)


class STREAK:
    """Candle-streak state machine (the browser's streakSeries): +1 while long, -1 while out. `n` same-
    colour candles flip the state; up to `tol` OPPOSITE candles are skipped without resetting the count.
    `net` (mode 1) = a candle is green if close >= PREVIOUS close (hollow/gapless painting), else close >=
    open — the same rule the chart paints with, so the signal never disagrees with the candles shown."""
    def __init__(self, n, tol, net):
        self.n, self.tol, self.net = n, tol, bool(net)
        self.state, self.g, self.r, self.gs, self.rs, self.pc = -1, 0, 0, 0, 0, None

    def copy(self):
        o = STREAK(self.n, self.tol, self.net); o.state, o.g, o.r, o.gs, o.rs, o.pc = self.state, self.g, self.r, self.gs, self.rs, self.pc; return o

    def step(self, bar):
        c, o = bar.get("c"), bar.get("o")
        if c is None:
            return self.state
        if self.net:
            up = (c >= self.pc) if self.pc is not None else ((c >= o) if o is not None else None)
        else:
            up = (c >= o) if o is not None else None
        self.pc = c
        if up is None:
            return self.state
        if up:
            self.g += 1; self.rs += 1
            if self.rs > self.tol:
                self.r = 0; self.rs = 0
        else:
            self.r += 1; self.gs += 1
            if self.gs > self.tol:
                self.g = 0; self.gs = 0
        if self.g >= self.n:
            self.state = 1; self.g = self.r = self.gs = self.rs = 0
        elif self.r >= self.n:
            self.state = -1; self.g = self.r = self.gs = self.rs = 0
        return self.state


class IMPACT:
    """Per-candle price impact λ = |return| / dollar volume (Amihud illiquidity — price-level invariant),
    dollar volume = per-bar VWAP × shares (close fallback); return from the OPEN (mode 0) or from the
    previous close (mode 1 = gapless painting). Two outputs: impact (signed return / $vol, the browser's
    impactSeries) and depth = 1/|impact| (dollars absorbed per unit |return|; the ⇄ view) — both served,
    the client only chooses which to draw."""
    def __init__(self, gapless):
        self.gapless, self.pc = bool(gapless), None

    def copy(self):
        o = IMPACT(self.gapless); o.pc = self.pc; return o

    def step(self, bar):
        c, v, o, vw = bar.get("c"), bar.get("v"), bar.get("o"), bar.get("vw")
        pc = self.pc
        if c is not None:
            self.pc = c
        if c is None or v is None or v <= 0:
            return {"impact": None, "depth": None}
        base = o
        if self.gapless and pc is not None:
            base = pc
        if base is None or base <= 0:
            return {"impact": None, "depth": None}
        p = _c.vwap_of(vw, v, "impact")
        if p is None:
            return {"impact": None, "depth": None}
        dv = p * v
        if dv <= 0:
            return {"impact": None, "depth": None}
        imp = (c / base - 1) / dv
        return {"impact": imp, "depth": (1.0 / abs(imp)) if imp else None}


class BETA:
    """BETA vs the benchmark over the last n returns: cov(r, m) / var(m) with r = c / prev c - 1 and m the
    benchmark's same-bar return (bench_c, attached by _with_bench) - the slope of the least-squares line of r on m, the industry's
    number (against the S&P 500; the window and bar are the spec's). Defined once its n pairs are in, over the last n; a bar missing either side adds no pair and CARRIES the value - unknown is not zero."""
    def __init__(self, n):
        self.n = n; self.pc = self.pb = None
        self.win, self.sI, self.sM, self.sIM, self.sMM, self.out = [], 0.0, 0.0, 0.0, 0.0, None

    def copy(self):
        o = BETA(self.n); o.pc, o.pb, o.out = self.pc, self.pb, self.out
        o.win, o.sI, o.sM, o.sIM, o.sMM = list(self.win), self.sI, self.sM, self.sIM, self.sMM; return o

    def step(self, bar):
        c, bc = bar.get("c"), bar.get("bench_c")
        ri = (c / self.pc - 1) if (c is not None and self.pc not in (None, 0)) else None
        rm = (bc / self.pb - 1) if (bc is not None and self.pb not in (None, 0)) else None
        if c is not None:
            self.pc = c
        if bc is not None:
            self.pb = bc
        if ri is None or rm is None:
            return self.out
        self.win.append((ri, rm)); self.sI += ri; self.sM += rm; self.sIM += ri * rm; self.sMM += rm * rm
        while len(self.win) > self.n:
            a, b = self.win.pop(0); self.sI -= a; self.sM -= b; self.sIM -= a * b; self.sMM -= b * b
        k = len(self.win)
        if k >= self.n:                                                 # N CANDLES ARE N CANDLES: none until its n pairs are in
            var = self.sMM - self.sM * self.sM / k
            self.out = ((self.sIM - self.sI * self.sM / k) / var) if var > 0 else self.out
        return self.out


class RESID:
    """The residual index of the stock vs its benchmark (the browser's residBars): per bar ri = c/prev_c−1,
    rm = bench_c/prev_bench−1; ratio mode (n = 0, geo): idx *= (1+ri)/(1+rm)^β — telescopes to the true
    ratio; roll mode (n > 0, arithmetic): idx *= 1+(ri−β·rm), output = the ROLLING n-bar % change of idx.
    β = 1, except kind rbeta: rolling regression β over the last 252 obs (needs 60), shrunk 0.67β+0.33.
    A bar without a benchmark (composite on intraday, a gap) CARRIES the index — unknown ≠ zero."""
    def __init__(self, kind, n):
        self.kind, self.n, self.geo = kind, n, (n == 0)
        self.pc = self.pb = None; self.idx = None
        self.win, self.sI, self.sM, self.sIM, self.sMM = [], 0.0, 0.0, 0.0, 0.0
        self.hist = []                                            # idx history for the rolling %

    def copy(self):
        o = RESID(self.kind, self.n); o.pc, o.pb, o.idx = self.pc, self.pb, self.idx
        o.win, o.sI, o.sM, o.sIM, o.sMM = list(self.win), self.sI, self.sM, self.sIM, self.sMM; o.hist = list(self.hist); return o

    def _out(self):
        if self.geo:
            return self.idx
        self.hist.append(self.idx)
        if len(self.hist) > self.n + 1:
            self.hist.pop(0)
        a0 = self.hist[0] if len(self.hist) == self.n + 1 else None
        return ((self.idx / a0 - 1) * 100) if (self.idx is not None and a0 not in (None, 0)) else None

    def step(self, bar):
        c, bc = bar.get("c"), bar.get("bench_c")
        ri = (c / self.pc - 1) if (c is not None and self.pc not in (None, 0)) else None
        rm = (bc / self.pb - 1) if (bc is not None and self.pb not in (None, 0)) else None
        if c is not None:
            self.pc = c
        if bc is not None:
            self.pb = bc
        if ri is None or rm is None:
            return self._out()
        beta = 1.0
        if self.kind == "rbeta":
            if len(self.win) >= 60:
                n = len(self.win); cov = self.sIM / n - (self.sI / n) * (self.sM / n); varM = self.sMM / n - (self.sM / n) ** 2
                if varM > 1e-9:
                    beta = 0.67 * (cov / varM) + 0.33
            self.win.append((ri, rm)); self.sI += ri; self.sM += rm; self.sIM += ri * rm; self.sMM += rm * rm
            if len(self.win) > 252:
                oi, om = self.win.pop(0); self.sI -= oi; self.sM -= om; self.sIM -= oi * om; self.sMM -= om * om
        base = 1.0 if self.idx is None else self.idx
        if self.geo:
            self.idx = base * (((1 + ri) / (1 + rm) ** beta) if 1 + rm > 0 else 1.0)
        else:
            self.idx = base * (1 + (ri - beta * rm))
        return self._out()


class LEVEL:
    """A benchmark's own level per bar (secavg / subavg: the composite index, ×since the dataset start)."""
    def copy(self): return LEVEL()
    def step(self, bar): return bar.get("bench_c")


class CHAIN:
    """ratioOfRets of two benchmarks per bar (secspy = sector÷SPY, subsec = subsector÷sector): the compounded
    (1+rA)/(1+rB), gaps carry — the middle rungs of the RS cascade, ratios of COMPOSITES."""
    def __init__(self):
        self.pa = self.pb = None; self.v = None

    def copy(self):
        o = CHAIN(); o.pa, o.pb, o.v = self.pa, self.pb, self.v; return o

    def step(self, bar):
        a, b = bar.get("bench_c"), bar.get("bench2_c")
        ra = (a / self.pa - 1) if (a is not None and self.pa not in (None, 0)) else None
        rb = (b / self.pb - 1) if (b is not None and self.pb not in (None, 0)) else None
        if a is not None:
            self.pa = a
        if b is not None:
            self.pb = b
        if ra is None or rb is None or 1 + rb <= 0:
            return self.v
        self.v = (1.0 if self.v is None else self.v) * (1 + ra) / (1 + rb)
        return self.v


class KALMAN:
    """Kalman local-trend filter (level + slope), the browser's kalmanSeries: q = R/N^4 sets the bandwidth
    like an EMA of ~N values; seeded at the first value."""
    def __init__(self, n):
        q = 1.0 / max(2, n) ** 4
        self.Q00, self.Q01, self.Q11, self.R = q / 3, q / 2, q, 1.0
        self.l, self.s = None, 0.0
        self.P00, self.P01, self.P10, self.P11 = 1e6, 0.0, 0.0, 1e6

    def copy(self):
        o = KALMAN.__new__(KALMAN); o.__dict__.update(self.__dict__); return o

    def step(self, z):
        if self.l is not None:                                    # predict one bar ahead with the current slope
            self.l += self.s
            n00 = self.P00 + self.P01 + self.P10 + self.P11 + self.Q00; n01 = self.P01 + self.P11 + self.Q01
            n10 = self.P10 + self.P11 + self.Q01; n11 = self.P11 + self.Q11
            self.P00, self.P01, self.P10, self.P11 = n00, n01, n10, n11
        if self.l is None:
            self.l = z; return self.l
        S = self.P00 + self.R; k0 = self.P00 / S; k1 = self.P10 / S; resid = z - self.l
        self.l += k0 * resid; self.s += k1 * resid
        m00 = (1 - k0) * self.P00; m01 = (1 - k0) * self.P01; m10 = self.P10 - k1 * self.P00; m11 = self.P11 - k1 * self.P01
        self.P00, self.P01, self.P10, self.P11 = m00, m01, m10, m11
        return self.l


class POLY:
    """Trailing local quadratic (the browser's polySeries): each value fits ONLY the line's last n values, zero future data;
    none until its n are in, as every machine waits for its n; the fitted value at the value itself."""
    def __init__(self, n):
        self.W, self.buf = n, []

    def copy(self):
        o = POLY(self.W); o.buf = list(self.buf); return o

    @staticmethod
    def _det3(M):
        return (M[0][0] * (M[1][1] * M[2][2] - M[1][2] * M[2][1]) - M[0][1] * (M[1][0] * M[2][2] - M[1][2] * M[2][0])
                + M[0][2] * (M[1][0] * M[2][1] - M[1][1] * M[2][0]))

    def step(self, v):
        self.buf.append(v)
        if len(self.buf) > self.W:
            self.buf.pop(0)
        s0 = s1 = s2 = s3 = s4 = t0 = t1 = t2 = 0.0
        n = len(self.buf)
        for j, y in enumerate(self.buf):
            x = float(j - (n - 1)); x2 = x * x
            s0 += 1; s1 += x; s2 += x2; s3 += x2 * x; s4 += x2 * x2; t0 += y; t1 += x * y; t2 += x2 * y
        if n < self.W:                                                  # N CANDLES ARE N CANDLES: none until its n values are in
            return None
        A = [[s0, s1, s2], [s1, s2, s3], [s2, s3, s4]]; d = self._det3(A)
        if abs(d) < 1e-9:
            return None
        return self._det3([[t0, A[0][1], A[0][2]], [t1, A[1][1], A[1][2]], [t2, A[2][1], A[2][2]]]) / d


class VWEMA:
    """Volume-weighted EMA (the browser's vwemaDisplay): the ratio of two EMAs, num of vw·v and den of v, both
    seeded at the first bar; price = the bar's vw (close fallback); a volume-less bar decays the past but adds no
    vote; a null bar carries."""
    def __init__(self, n):
        self.k, self.num, self.den = 2.0 / (n + 1), None, None

    def copy(self):
        o = VWEMA.__new__(VWEMA); o.k, o.num, o.den = self.k, self.num, self.den; return o

    def step(self, bar):
        p = _c.vwap_of(bar.get("vw"), bar.get("v"), "the VWAP EMA")
        if p is None:
            return (self.num / self.den) if (self.num is not None and self.den and self.den > 0) else None
        v = bar.get("v"); v = v if (v is not None and v > 0) else 0.0
        if self.num is None:
            self.num, self.den = v * p, v
        else:
            self.num = v * p * self.k + self.num * (1 - self.k); self.den = v * self.k + self.den * (1 - self.k)
        return (self.num / self.den) if self.den > 0 else None


class NVWAP:
    """Net $VWAP anchored at BIRTH (the browser's netDollarVwapValue): Σ(p·$vol)/Σ($vol) over every bar from the
    first through this one, $vol = p·v with p = the bar's vw (close fallback). Runs from the series start; the
    client draws the value at its window's right edge as one horizontal line."""
    def __init__(self):
        self.sd, self.sw = 0.0, 0.0

    def copy(self):
        o = NVWAP(); o.sd, o.sw = self.sd, self.sw; return o

    def step(self, bar):
        v = bar.get("v"); p = _c.vwap_of(bar.get("vw"), v, "the volume-weighted VWAP")
        if v is not None and v > 0 and p is not None:
            dv = p * v; self.sd += p * dv; self.sw += dv
        return (self.sd / self.sw) if self.sw > 0 else None


# residual-family spec -> (which benchmark closes to attach as bench_c / bench2_c)
BENCH_NEEDS = {"beta": ("spy", None), "rspy": ("spy", None), "rbeta": ("spy", None), "rsec": ("sec", None), "rsub": ("sub", None),
               "secavg": ("sec", None), "subavg": ("sub", None), "secspy": ("sec", "spy"), "subsec": ("sub", "sec")}


# name -> (constructor(params) , input: "c" (close) | "bar" (o/h/l/c/v/vw dict), fan-out keys or None)
class IBS:
    """INTERNAL BAR STRENGTH: where the candle closed in its own range, (close - low) / (high - low) - 0 at its low, 1
    at its high. A candle with no range (high = low) or a missing part has none: unknown, never 0 or 0.5."""
    def copy(self):
        return IBS()

    def step(self, bar):
        h, l, c = bar.get("h"), bar.get("l"), bar.get("c")
        if h is None or l is None or c is None or h != h or l != l or c != c or h <= l:
            return None
        return (c - l) / (h - l)


class VOLUME:
    """THE CANDLE'S VOLUME, in millions of shares (the dataset's unit): the chart's own volume as a line (a rule reads it,
    an indicator takes it as its source); None for a candle with no volume."""
    def copy(self):
        return VOLUME()

    def step(self, bar):
        v = bar.get("v")
        return None if v is None or v != v else v


class PART:
    """THE CANDLE'S OWN OPEN, HIGH OR LOW as a line (a rule reads any part of the candle, an indicator takes any as
    its source); None for a candle without it."""
    def __init__(self, key):
        self.key = key

    def copy(self):
        return PART(self.key)

    def step(self, bar):
        v = bar.get(self.key)
        return None if v is None or v != v else v


class DOLLARS:
    """THE CANDLE'S DOLLAR VOLUME, in millions of dollars (candles.dollars_of): the chart's own dollar volume as a line."""
    def copy(self):
        return DOLLARS()

    def step(self, bar):
        return _c.dollars_of(bar, "dollar volume")


def flow_of(bar):
    """A CANDLE'S MONEY FLOW (2026-11-02, one definition - the treemap's net flow, the chart's line, a rule's part, the net-flow strategy):
    its dollar volume (candles.dollars_of, in millions of dollars) counted as inflow or outflow by where the close sits in its range - the
    money flow multiplier ((close - low) - (high - close)) / (high - low), +1 at the high, -1 at the low; a candle with no range counts
    nothing (0, the multiplier's convention); None for a candle with no trades or without its high, low or close. Net flow over n candles
    is sum:n(flow)."""
    d = _c.dollars_of(bar, "money flow")
    if d is None:
        return None
    h, l, c = bar.get("h"), bar.get("l"), bar.get("c")
    if h is None or l is None or c is None or h != h or l != l or c != c:
        return None
    if h <= l:
        return 0.0
    return _c.mfm(h, l, c) * d


class FLOW:
    """THE CANDLE'S MONEY FLOW, in millions of dollars (flow_of): a line of its own, and the source of net flow - sum:n(flow)."""
    def copy(self):
        return FLOW()

    def step(self, bar):
        return flow_of(bar)


class _SAME:
    """The value it is fed: what a line's change stands on when it is a machine over a value (machine('~d'))."""
    def copy(self):
        return self

    def step(self, x):
        return x


LINE = "value"                                             # THE OUTPUT OF A MACHINE OF ONE LINE: its name inside, never written (fact_text leaves a bare output out)


class One:
    """A MACHINE OF ONE OUTPUT, as the registry declares it: the line's machine, its value yielded under LINE - so every machine the builder
    makes yields {output: value}, and no reader asks how many there are."""
    def __init__(self, m):
        self.m = m

    def copy(self):
        return One(self.m.copy())

    def step(self, x):
        return {LINE: self.m.step(x)}


def _one(make):
    """A registry entry's machine of one output (One)."""
    return lambda ps: One(make(ps))


def has_value(v):
    """WHETHER A STEP HAS SOMETHING TO STEP ON: a line's value is a number (None and NaN are none); a candle is one that traded - it has a
    close. A slot a name did not trade is not a candle: it enters no calculation."""
    if isinstance(v, dict):
        c = v.get("c")
        return c is not None and c == c
    return v is not None and v == v


class Over:
    """ONE STEPPING OF A MACHINE OVER A LINE (the one owner): n candles are n candles that traded, and a window of n is n values. A machine
    reads its line's values, or its name's candles, in order; where the line has no value (None, NaN), or the slot holds no candle (no
    trade: no close), there is no step - the machine is not stepped, nothing enters its window and nothing is carried, and every output
    there has none: no indicator has a value at a slot its name did not trade, so nothing is ranked there. machine() holds every machine
    of the registry in one - an indicator's own, of one line or of whole candles, a member's field, and the one over another line in
    OF_LINE - so no reader can step a machine over an empty slot; an output is a number or None, never NaN. THE DECLARED WORD DECIDES,
    NEVER THE MACHINE: `wait`, the number the machine declares in candles (waits_for: a window or a bandwidth alike), is the count of
    traded candles it waits for - every output none until its wait-th traded candle, whatever the machine would say before it."""
    def __init__(self, m, outs, wait=0):
        self.m, self.outs, self.wait, self.k = m, tuple(outs), int(wait), 0

    def copy(self):
        o = Over(self.m.copy(), self.outs, self.wait)
        o.k = self.k
        return o

    def step(self, v):
        if not has_value(v):
            return dict.fromkeys(self.outs)
        got = self.m.step(v)
        self.k += 1
        if self.k < self.wait:
            return dict.fromkeys(self.outs)
        return {k: (None if (x is None or x != x) else x) for k, x in got.items()}


def waits_for(name, ps):
    """THE TRADED CANDLES A MACHINE WAITS FOR, read from its declaration alone (PARAMS): the number it declares in candles - its first,
    as asked, else its usual - whatever kind of n the machine makes of it; 0 for a machine that declares no count of candles."""
    decl = PARAMS.get(name) or []
    if not decl or decl[0][0] != "candles":
        return 0
    return int(float(ps[0])) if ps else int(decl[0][1])


class DIFF:
    """A LINE'S CHANGE PER CANDLE, k times (the ~d chain - the derivative chip): each value minus the one before it, None where either is
    not known (the chart's _diff, candle by candle) - so the engine reads the change the chart draws (2026-10-16: it read the line itself).
    Every output of the machine it changes, by name."""
    def __init__(self, inner, k, outs):
        self.inner, self.k, self.outs, self.last = inner, k, tuple(outs), [None] * k

    def copy(self):
        o = DIFF(self.inner.copy(), self.k, self.outs)
        o.last = list(self.last)
        return o

    def step(self, x):
        v = self.inner.step(x)
        for j in range(self.k):
            p, self.last[j] = self.last[j], v
            v = {key: (v[key] - p[key]) if (p is not None and v[key] is not None and p[key] is not None) else None for key in self.outs}
        return v


class OF_LINE:
    """AN INDICATOR OF ANOTHER LINE (SMA 20 of ATR 14, of volume, of dollar volume): the source line's machine fed the
    closed candle, its value fed to the indicator's machine in the same step - so the value at a candle is what was known at its close,
    whatever the line measures (built by machine(), the one builder)."""
    def __init__(self, outer, inner, inner_kind, out):
        self.outer, self.inner, self.inner_kind, self.out = outer, inner, inner_kind, out

    def copy(self):
        return OF_LINE(self.outer.copy(), self.inner.copy(), self.inner_kind, self.out)

    def step(self, bar):
        return self.outer.step(_feed(self.inner, self.inner_kind, bar)[self.out])


PARAMS = {
    "ema": [("candles", 20, 1)], "sma": [("candles", 20, 1)], "wma": [("candles", 20, 1)], "hull": [("candles", 20, 2)], "kama": [("candles", 10, 1)], "vwema": [("candles", 20, 1)],   # one definition); /machines serves it to the page
    "boll": [("candles", 20, 2), ("sigmas", 2, 0.1)], "spectrum": [("max period", 200, 1)], "align": [("max period", 126, 3)],
    "rsi": [("candles", 14, 1)], "wiggle": [("candles", _sw.WIG_MIN, 1)], "atr": [("candles", 14, 1)], "adx": [("candles", 14, 1)], "chop": [("candles", 14, 2)], "rangepct": [("candles", 21, 1)],   # a choppiness divides by log10(n), a beta regresses over two returns, a quadratic fits five; a sum, a return or an average over one candle is that candle's own. parse_spec refuses below it by name, the page's box carries it as its min
    "beta": [("candles", 252, 2)], "cmf": [("candles", 20, 1)], "cmffine": [("candles", 20, 1)], "streak": [("candles", 2, 1)], "ret": [("candles", 21, 1)], "sum": [("candles", 21, 1)], "lag": [("candles", 21, 1)], "std": [("candles", 21, 2)],
    "macd": [("fast", 12, 1), ("slow", 26, 1), ("signal", 9, 1)], "fmacd": [("fast", 12, 1), ("slow", 26, 1), ("signal", 9, 1)], "frate": [("fast", 12, 1), ("slow", 26, 1), ("signal", 9, 1)],
    "kalman": [("candles", 20, 1)], "poly": [("candles", 20, 5)], "effort": [("candles", 20, 1)], "effpct": [("candles", 20, 1)], "offex": [("candles", 20, 1)],
    "rspy": [("roll bars", 21, 0)], "rbeta": [("roll bars", 21, 0)], "rsec": [("roll bars", 21, 0)], "rsub": [("roll bars", 21, 0)],   # 0 = the ratio (rspy:0), chosen by the page's mode box: its box asks at least 1
}
INPUT = "input"        # WHAT A MACHINE'S OUTPUT MEASURES - ITS ONE DECLARATION, the registry's last field (rules.measures, rules.units, rules.drawn and every comparison read it, nothing else): INPUT, the same quantity as its input, in its units and on its scale - an average, a lag, a fit, a band of a line (of the candles: their close); drawn over its input, compared with it
TOTAL = "total"        # its input totalled over its window: an amount (dollars, shares, a change) is still that amount, compared as one, but on a scale of its own; a total of anything else measures nothing
SPREAD = "spread"      # counted in its input's units but another quantity (a difference of two averages, a spread): its own pane, compared with nothing, a price's ranks no place
PRICED = "priced"      # a level of its own kind measured in its security's price (the ATR): compared on that security alone, added to its price
PARTS_MEASURE = ("price", "volume", "dollars")   # a quantity of the candle itself: its security's price, its security's shares, dollars (any security's)
# any other word: a level of its own kind, the same on every security and whatever it is of (an RSI is an RSI); None: it says nothing of what it measures - its own pane, compared with nothing


def declarations_refused(registry):
    """A MACHINE WITHOUT A DECLARATION IS REFUSED: the machines whose entry has no measure field (its fifth) or one outside the words above."""
    return sorted(k for k, v in registry.items() if len(v) != 5 or not (v[4] is None or isinstance(v[4], str) and v[4]))


def declared(name):
    """What the machine `name` declares its output measures (INPUT, TOTAL, SPREAD, PRICED, a part's quantity, its own word, or None); None for a name that is no machine."""
    entry = REGISTRY.get(name)
    return entry[4] if entry is not None else None


REGISTRY = {
    "ema":  (_one(lambda ps: EMA(int(ps[0]))), "c", (LINE,), LINE, INPUT),
    "spectrum": (lambda ps: SPECTRUM(spectrum_periods(int(ps[0]))), "c",
                 lambda ps: tuple("ema%d" % p for p in spectrum_periods(int(ps[0]))), None, INPUT),   # the EMA spectrum: param = MAX period; its outputs follow the params, each named by the EMA it is (ema<period>: a letter first, so the reader reads it back)
    "align": (lambda ps: ALIGN(spectrum_periods(int(ps[0]))), "c", ("v", "hi", "lo"), None, None),   # spectrum ALIGNMENT: the same ladder collapsed to one number per candle (aligned-pair fraction)
    "sma":   (_one(lambda ps: SMA(int(ps[0]))), "c", (LINE,), LINE, INPUT),
    "boll":  (lambda ps: BOLL(int(ps[0]), float(ps[1]) if len(ps) > 1 else 2.0), "c", ("mid", "up", "lo"), None, INPUT),   # Bollinger bands: the window, then the width in sigmas (20, 2 by convention)
    "wma":   (_one(lambda ps: WMA(int(ps[0]))), "c", (LINE,), LINE, INPUT),
    "hull":  (_one(lambda ps: HULL(int(ps[0]))), "c", (LINE,), LINE, INPUT),
    "kama":  (_one(lambda ps: KAMA(int(ps[0]))), "c", (LINE,), LINE, INPUT),
    "rsi":   (_one(lambda ps: RSI(int(ps[0]))), "c", (LINE,), LINE, "rsi"),
    "crsi":  (_one(lambda ps: CRSI(int(ps[0]) if ps else 3, int(ps[1]) if len(ps) > 1 else 2, int(ps[2]) if len(ps) > 2 else 100)), "c", (LINE,), LINE, "crsi"),   # Connors RSI: crsi (3, 2, 100) or crsi:p1,p2,look
    "atr":   (_one(lambda ps: ATR(int(ps[0]))), "bar", (LINE,), LINE, PRICED),
    "macd":  (lambda ps: MACD(int(ps[0]), int(ps[1]), int(ps[2])), "c", ("line", "sig", "hist"), None, SPREAD),
    "rvwap": (_one(lambda ps: RVWAP()), "bar", (LINE,), LINE, "price"),
    "chop":  (_one(lambda ps: CHOP(int(ps[0]))), "bar", (LINE,), LINE, "chop"),
    "adx":   (_one(lambda ps: ADX(int(ps[0]))), "bar", (LINE,), LINE, "adx"),
    "rangepct": (_one(lambda ps: RANGEPCT(int(ps[0]))), "bar", (LINE,), LINE, "rangepct"),
    "wiggle": (_one(lambda ps: WIGGLE(int(ps[0]) if ps else _sw.WIG_MIN)), "bar", (LINE,), LINE, "wiggle"),   # THE WIGGLE'S FIRST CANDLE IS A FIELD: its usual the swings' own (WIG_MIN, one place for its meaning)
    "cmf":   (_one(lambda ps: CMF(int(ps[0]))), "bar", (LINE,), LINE, "cmf"),
    "cmffine": (_one(lambda ps: CMFFINE(int(ps[0]))), "bar", (LINE,), LINE, None),
    "fmacd": (lambda ps: FMACD(int(ps[0]), int(ps[1]), int(ps[2]), True), "bar", ("line", "sig", "hist"), None, None),
    "frate": (lambda ps: FMACD(int(ps[0]), int(ps[1]), int(ps[2]), False), "bar", ("line", "sig", "hist"), None, None),
    "effort": (_one(lambda ps: EFFORT(int(ps[0]), int(ps[1]) if len(ps) > 1 else 0)), "bar", (LINE,), LINE, None),
    "effpct": (_one(lambda ps: EFFPCT(int(ps[0]), int(ps[1]) if len(ps) > 1 else 0)), "bar", (LINE,), LINE, None),
    "offex":  (lambda ps: OFFEX(int(ps[0])), "bar", ("frac", "hot"), None, None),
    "close": (_one(lambda ps: CLOSE()), "c", (LINE,), LINE, "price"),
    "ret":   (_one(lambda ps: RET(int(ps[0]))), "c", (LINE,), LINE, "return"),         # the return over the last n candles (2026-10-21)
    "sum":   (_one(lambda ps: SUM(int(ps[0]))), "c", (LINE,), LINE, TOTAL),         # the sum over the last n candles of a line (2026-10-21): sum:21(dollars)
    "lag":   (_one(lambda ps: LAG(int(ps[0]))), "c", (LINE,), LINE, INPUT),         # a line n candles ago (2026-11-04)
    "ln":    (_one(lambda ps: LN()), "c", (LINE,), LINE, "log"),                    # the log of a line (2026-11-04)
    "std":   (_one(lambda ps: STD(int(ps[0]))), "c", (LINE,), LINE, SPREAD),         # the spread of a line over its last n candles (2026-11-04)
    "open": (_one(lambda ps: PART("o")), "bar", (LINE,), LINE, "price"),            # the candle's own open, high and low as lines (2026-10-16)
    "high": (_one(lambda ps: PART("h")), "bar", (LINE,), LINE, "price"),
    "low": (_one(lambda ps: PART("l")), "bar", (LINE,), LINE, "price"),
    "volume": (_one(lambda ps: VOLUME()), "bar", (LINE,), LINE, "volume"),           # the chart's own volume as a line
    "ibs": (_one(lambda ps: IBS()), "bar", (LINE,), LINE, "ibs"),                 # internal bar strength: where each candle closed in its range
    "dollars": (_one(lambda ps: DOLLARS()), "bar", (LINE,), LINE, "dollars"),         # the chart's own dollar volume as a line
    "flow": (_one(lambda ps: FLOW()), "bar", (LINE,), LINE, "dollars"),               # the candle's money flow in dollars (2026-11-02): net flow over n candles = sum:n(flow)
    "kalman": (_one(lambda ps: KALMAN(int(ps[0]))), "c", (LINE,), LINE, INPUT),
    "poly":  (_one(lambda ps: POLY(int(ps[0]))), "c", (LINE,), LINE, INPUT),
    "vwema": (_one(lambda ps: VWEMA(int(ps[0]))), "bar", (LINE,), LINE, INPUT),
    "nvwap": (_one(lambda ps: NVWAP()), "bar", (LINE,), LINE, "price"),
    "beta":  (_one(lambda ps: BETA(int(ps[0]))), "bar", (LINE,), LINE, "beta"),
    "rspy":  (_one(lambda ps: RESID("rspy", int(ps[0]) if ps else 0)), "bar", (LINE,), LINE, None),     # rspy:0b = ratio, rspy:21b = rolling 21-bar %
    "rbeta": (_one(lambda ps: RESID("rbeta", int(ps[0]) if ps else 0)), "bar", (LINE,), LINE, None),
    "rsec":  (_one(lambda ps: RESID("rsec", int(ps[0]) if ps else 0)), "bar", (LINE,), LINE, None),
    "rsub":  (_one(lambda ps: RESID("rsub", int(ps[0]) if ps else 0)), "bar", (LINE,), LINE, None),
    "secavg": (_one(lambda ps: LEVEL()), "bar", (LINE,), LINE, None),
    "subavg": (_one(lambda ps: LEVEL()), "bar", (LINE,), LINE, None),
    "secspy": (_one(lambda ps: CHAIN()), "bar", (LINE,), LINE, None),
    "subsec": (_one(lambda ps: CHAIN()), "bar", (LINE,), LINE, None),
    "streak": (_one(lambda ps: STREAK(int(ps[0]), int(ps[1]) if len(ps) > 1 else 1, int(ps[2]) if len(ps) > 2 else 0)), "bar", (LINE,), LINE, None),   # streak:n,tol,net
    "impact": (lambda ps: IMPACT(int(ps[0]) if ps else 0), "bar", ("impact", "depth"), None, None),                                          # impact:gapless
}
if declarations_refused(REGISTRY):
    raise ValueError("a machine says what its output measures where it is defined (the registry's last field): %s do not" % ", ".join(declarations_refused(REGISTRY)))
_NAME = re.compile(r"[a-z][a-z0-9]*")                 # an indicator's name: a letter, then letters or digits (a wiggle window: swingswig63)
_SPEC = re.compile(r"^(%s)(?::([0-9.,]+))?$" % _NAME.pattern)   # name or name:params - params decimal or not (swingsatr:2.5); none at all (rvwap, wiggle)


_NAMED = re.compile(r"\$([a-z][a-z0-9_]*)(?::([0-9.]+(?:,[0-9.]+)*))?((?:~d)*)(~s(?:[A-Z][A-Za-z0-9.@\-]*|" + re.escape(_sel.GROUP_SIGN) + r"[^~/)]+)?(?:/[1-9][0-9]*[A-Za-z])?(?=~|\)|$))?")   # a saved line's name: $key:numbers, a change of it (~d) and the source tag that follows it - inside parentheses too


def resolve(spec, t=None, _through=()):
    """THE ONE RESOLVER (2026-11-04, ONE LANGUAGE): a saved line named inside a spec - $key:<numbers>, one number per open hole
    (library/lines.py) - expanded to its spec before anything parses it, recursively: a saved line may name another, the store keeps the name,
    so a changed definition changes everything built on it; a cycle is refused by name. A source tag after a name goes where the expansion
    can read it: after it, or on each side of a ratio or a distance. What is kept is kept by this expansion - the facts', the ranks' and the
    group tables' keys, a rule's runs: a changed definition can never serve a stale value. A rule's spec comes back with every line its rows
    name expanded (rules.resolved). `t`: a store's table in place of the store's (a save validating what it would write). Every string
    primitive below reads through it first."""
    if not isinstance(spec, str):
        return spec
    if spec.startswith("rule:"):
        import rules as RL
        return RL.resolved(spec)
    if "~g" in spec:                                             # a grouping's recipe is packed inside its tag, where no search of this string sees a name
        import groups as _g
        spec = _g.tags_resolved(spec)
    if "$" not in spec:
        return written(spec)
    t = _sl.table() if t is None else t

    def one(m):
        key, nums, ds, tag = m.groups()
        if key in _through:
            raise ValueError("the saved line %s names itself: %s" % (key, " -> ".join(_through + (key,))))
        out = resolve(_sl.filled(key, nums.split(",") if nums else [], t), t, _through + (key,))
        out = _tagged(out, tag) if tag else out
        beside = m.string[m.end():m.end() + 3] in RATIO_SEPS or m.string[max(0, m.start() - 3):m.start()] in RATIO_SEPS
        return ("(" + out + ")" if (beside and _cuts(out)) else out) + ds           # a saved line that is a ratio, as one side of another or with its own change: one line
    out = _NAMED.sub(one, spec)
    if "$" in out:
        raise ValueError("a saved line is named by its key and its numbers: this one is not")
    return written(out)


def _named(spec):
    """A primitive's first read: a spec that names a saved line, expanded (resolve); any other as it stands, without the parentheses that only group the whole of it."""
    if not isinstance(spec, str):
        return spec
    if "$" in spec:
        spec = resolve(spec)
    return _ungrouped(spec) if spec[:1] == "(" else spec


def _tagged(spec, tag):
    """THE LINE WHERE IT LIVES: `tag` after an expanded line, or on each side of a ratio or a distance - at any depth, under any machines over it - all read
    there (close~%~sma:50 + ~s/1D is close~s/1D~%~sma:50~s/1D); its change per candle stays the whole line's. A side that names its own security stays there and takes the candle
    size (the close over SPY's close at a set size is both at that size); a side already at another size refuses it: one line reads one size."""
    rt = split_ratio(spec)
    if rt is None:
        core, nd = split_deriv(spec)
        base, tk, res = split_source(core)
        new = _SOURCE.fullmatch(tag)
        if res and new.group(2) and res != new.group(2):
            raise ValueError("%s reads %s candles: it takes no others" % (spoken(spec), XT.words(res)))
        tk_, res_ = tk or new.group(1), res or new.group(2)
        return base + "~d" * nd + "~s" + (tk_ or "") + ("/" + res_ if res_ else "")
    sides = []
    for part in rt[1:]:
        m_ = _OPERAND.match(part)
        sides.append(_tagged(m_.group(1), tag) + ((":" + m_.group(2)) if m_.group(2) else ""))
    return join_ratio(rt[0], sides[0], sides[1], ratio_sep(spec))


def spec_name(spec):
    """THE NAME OF A SPEC - what it begins with, before its parameters (:), its source (~s), its differences (~d) and its costs (~c):
    'sma:200~sSPY@2018-01-02/1W' -> 'sma', 'wiggle' -> 'wiggle', 'swingsclwig20:4' -> 'swingsclwig20'; None when it begins with no name."""
    spec = _named(spec)
    m = _NAME.match(spec) if isinstance(spec, str) else None
    return m.group(0) if m else None


RATIO_SEP = "~/~"
DIST_SEP = "~%~"                                       # A~%~B = the distance of A above B as a share of B: A / B - 1 (2026-10-21, a value of the language: 'the close's distance above its SMA 50')
RATIO_SEPS = (RATIO_SEP, DIST_SEP)


FACT_HEADS = ("rank", "placed", "grank", "breadth")             # a universe fact (rank.py, group_facts.py, breadth.py): what sits inside its parentheses is the line it orders by, read by its own grammar
OWN_PARENS = FACT_HEADS + (EACH,)                     # the heads whose parentheses are their own: no machine reads the line inside them (each: the line every member reads)


_Line = collections.namedtuple("_Line", "sep a b head inner col nd rest tk size")
_UNCLOSED = "this line's parentheses do not close"
_THREE = "a ratio or a distance takes two lines: a third belongs inside one of them - in parentheses, under a machine, or as a saved line"
_EMPTY = "a ratio or a distance takes two lines: one side is empty"
_AFTER = "this line has something after its closing parenthesis the language does not read"
_GROUP_TAG = "a ratio's source goes on each side of it, or after a machine over it"
_NOTHING = "this line's parentheses hold no line"


def _cuts(s):
    """Where a two-line separator stands at this level of `s` (outside every parenthesis); parentheses that do not close are refused in words."""
    out, depth, i = [], 0, 0
    while i < len(s):
        ch = s[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise ValueError(_UNCLOSED)
        elif depth == 0 and s.startswith(RATIO_SEPS, i):
            out.append(i)
            i += 3
            continue
        i += 1
    if depth:
        raise ValueError(_UNCLOSED)
    return out


def _ungrouped(s):
    """`s` without the parentheses that only group the whole of it."""
    while s.startswith("(") and _closing(s, 0) == len(s) - 1:
        s = s[1:-1].strip()
    return s


def _grouped(s):
    """A LINE AS A SIDE OF A TWO-LINE VALUE, written so it reads back as that side (the one side writer - join_ratio's and written's): a two-line
    side in parentheses with its own change after them ((A~%~B)~d); any other side that ends in its own change in parentheses (A~/~B~d is the
    whole value's change, so B's own is A~/~(B~d)); the rest as they stand. Each part written one way (written's grammar)."""
    m_ = _OPERAND.match(s.strip())
    line, col = m_.group(1), m_.group(2)
    n = _parse(line)
    if n.sep is not None and col is None:
        return "(" + _grouped(n.a) + n.sep + _grouped(n.b) + ")" + "~d" * n.nd
    t = _written_line(line) + (":" + col if col else "")
    return "(" + t + ")" if t.endswith("~d") else t


@functools.lru_cache(maxsize=8192)
def _parse(spec):
    """THE LINE BY ITS STRUCTURE (2026-11-04, ONE LANGUAGE: derivations on derivations, by construction; a study's SMA 1 of (close / SPY's close) over SMA 50 of the same ratio
    was refused because the string was cut at its first separator). The grammar every primitive below reads:

        line := term | term ~/~ term | term ~%~ term | ( line )         a ~d after a whole two-line value is that line's change; a side's own change is in parentheses
        term := head [ ( line ) ] [ :column ] { ~d } [ source ]         head: name[:numbers], a universe's or a group's fact (rank~usp500, rank~g<T>, rank~l)
        source := ~s<security>[/<size>] | ~s/<size>

    -> _Line, its parts as text (what the primitives hand on): a two-line value's sep, a, b; a term's head and the line inside it (inner None: a leaf); nd its changes; rest its text
    without its own source; tk, size its own source. A pure reading of the string, memoized. What it refuses, it refuses in words."""
    _cuts(spec)                                                  # parentheses that do not close are refused before anything reads them
    s = _ungrouped(spec.strip())
    body, nd = s, 0
    while body.endswith("~d"):
        body, nd = body[:-2], nd + 1
    body = _ungrouped(body)
    cuts = _cuts(body)
    if len(cuts) > 1:
        raise ValueError(_THREE)
    if cuts:
        a, b = body[:cuts[0]].strip(), body[cuts[0] + 3:].strip()
        if not a or not b:
            raise ValueError(_EMPTY)
        return _Line(body[cuts[0]:cuts[0] + 3], a, b, None, None, None, nd, s, None, None)
    m = next((c_ for c_ in _SOURCE.finditer(s) if s.count("(", 0, c_.start()) == s.count(")", 0, c_.start())), None)   # THE SPEC'S OWN TAG IS OUTSIDE ITS PARENTHESES (2026-11-03): a tag inside belongs to the inner line - rank~l(close~s/1D~/~sma:50~s/1D)~s/1D
    tagged = m is not None and bool(m.group(1) or m.group(2))
    rest = s[:m.start()] + s[m.end():] if tagged else s
    core, nd = rest, 0
    while core.endswith("~d"):
        core, nd = core[:-2], nd + 1
    core = _ungrouped(core)
    if tagged and _cuts(core):
        raise ValueError(_GROUP_TAG)
    i = core.find("(")
    if i < 0:
        return _Line(None, None, None, core, None, None, nd, rest, m.group(1) if tagged else None, m.group(2) if tagged else None)
    j = _closing(core, i)
    col = core[j + 2:] if core[j + 1:j + 2] == ":" else None
    if j != len(core) - 1 and not (col and _OUTPUT.fullmatch(col)):
        raise ValueError(_AFTER)
    if not core[i + 1:j].strip():
        raise ValueError(_NOTHING)
    return _Line(None, None, None, core[:i], core[i + 1:j].strip(), col, nd, rest, m.group(1) if tagged else None, m.group(2) if tagged else None)


_OUTPUT = re.compile(r"[a-z][a-z0-9]*")                 # an output's name: a letter first (a machine's numbers begin with a digit), so the reader tells the two apart


def _number(x):
    """A NUMBER READ: its value, an integral one an integer - 20 and 20.0 and 020 one number, so one machine and one kept table."""
    v = float(x)
    return int(v) if v.is_integer() else v


def number_text(v):
    """A NUMBER'S ONE TEXT (the writer): an integer as itself, any other its shortest exact form - _number's inverse."""
    v = _number(v)
    return str(v) if isinstance(v, int) else repr(v)


@functools.lru_cache(maxsize=16384)
def written(spec):
    """THE WRITER WRITES EVERY FACT ONE WAY (the one reader's inverse): a line's one text, from the structure the reader reads it to (_parse) -
    each machine's name and its numbers in their one form, no space, a parenthesis only where it groups a two-line value, a term's changes
    before its source; a rule's rows each so (rules.written); a strategy's execution (~x) and costs (~c) in their writers' text. The reader may
    take a second spelling; everything kept, keyed, sent or saved is this text of what it read, never the text that came in: written(written(x))
    is written(x), and a spec read from it builds the same machine."""
    if not isinstance(spec, str):
        return spec
    s = spec.strip()
    if not s:
        return s                                                      # no text names no fact: written as itself (a run that names no line)
    if s.startswith("rule:"):
        import rules as RL
        return RL.written(s)
    s, c = tag(s, "c")
    s, x = tag(s, "x")
    tail = ""
    if x is not None:
        import execution as _ex
        tail += "~x" + _ex.parse(x).text()
    if c is not None:
        import costs as _costs
        tail += "~c" + _costs.text(_costs.parse(c))
    return _written_line(s) + tail


_EACH_BOTH = "a ratio of lines for every member takes one on each side: each member's A over each member's B is each member's A over B, and a member's line is never divided by one line of the group"
_EACH_BARE = "a line for each member inside another line stands bare: its source after the whole line, its change inside it"
_EACH_ONE = "each member's line is made of a line written for one name: a line that is already each member's is not one"
_EACH_FACT = "a rank or a breadth of a set or a grouping orders by a line of each name: a line for each member is already a line for every member - a rank among the group on view is each member's rank by the line"


def _each_of(t):
    """THE LINE AN EACH HOLDS, of a line written out (_written_line's text), or None when it is no each: an each inside another line stands bare."""
    n = _parse(t)
    if n.sep is not None or n.inner is None or spec_name(n.head) != EACH:
        return None
    if n.tk or n.size or n.col or n.nd:
        raise ValueError(_EACH_BARE)
    return n.inner


def _written_line(s):
    """A line's one text (written's grammar part): _parse's parts written back, each side and each inner line by the same writer. EACH IS
    WRITTEN OUTERMOST - one spelling for one fact: a machine over an each is the each of the machine (sma:20(each(L)) is each(sma:20(L))), a
    ratio of two eaches the each of the ratio, a change of an each the each of the change; its source stays after it."""
    n = _parse(s)
    if n.sep is not None:
        a, b = _grouped(n.a), _grouped(n.b)
        ea, eb = _each_of(a), _each_of(b)
        if (ea is None) != (eb is None):
            raise ValueError(_EACH_BOTH)
        if ea is not None:
            return _written_line(EACH + "(" + _grouped(ea) + n.sep + _grouped(eb) + "~d" * n.nd + ")")
        return a + n.sep + b + "~d" * n.nd                          # a ~d after a whole two-line value is that value's change (join_ratio's form); a side's own change sits in its parentheses
    head = _written_head(n.head)
    col = ":" + n.col if n.col else ""
    src = "~s" + (n.tk or "") + ("/" + n.size if n.size else "") if (n.tk or n.size) else ""
    if n.inner is None:
        return head + col + "~d" * n.nd + src
    inner = _written_line(n.inner)
    held = _each_of(inner)
    if spec_name(head) == EACH:
        if held is not None:
            raise ValueError(_EACH_ONE)
        if col:
            raise ValueError("each draws one line per member: it names no output of its own")
        return EACH + "(" + _written_line(inner + "~d" * n.nd) + ")" + src
    if held is not None:
        if spec_name(head) in FACT_HEADS and not (spec_name(head) in MEMBER_PLACES and "~" not in head):   # a place among the group on view is each member's: rank(each(L)) is each(rank(L))
            raise ValueError(_EACH_FACT)
        return _written_line(EACH + "(" + head + "(" + held + ")" + col + "~d" * n.nd + ")" + src)
    return head + "(" + inner + ")" + col + "~d" * n.nd + src


def _written_head(h):
    """A term's head: a machine's name and its numbers each in their one form, and the output after them; a universe's or a group's fact as its
    own grammar writes it (its tag)."""
    if not h.strip():
        return ""
    m_ = _OPERAND.match(h.strip())
    core, col = m_.group(1), m_.group(2)
    sp = _SPEC.match(core)
    if sp:
        core = sp.group(1) + (":" + ",".join(number_text(x) for x in sp.group(2).split(",") if x) if sp.group(2) else "")
    return core + (":" + col if col else "")


def _over(n):
    """Does this term's parentheses hold a line a machine reads - not a universe's or a group's fact, whose parentheses are its own?"""
    return n.inner is not None and spec_name(n.head) not in OWN_PARENS


def ratio_sep(spec):
    """The two-line separator a spec carries AS A TWO-LINE VALUE (the ratio's or the distance's) - its own or, under machines over it, theirs - or None: a separator inside a universe
    fact's parentheses is the fact's inner line, not this spec's (2026-10-30)."""
    if not isinstance(spec, str):
        return None
    n = _parse(_named(spec))
    while n.sep is None:
        if not _over(n):
            return None
        n = _parse(n.inner)
    return n.sep


def _closing(spec, i):
    """The index of the ')' closing the '(' at i, or -1."""
    depth = 0
    for j in range(i, len(spec)):
        if spec[j] == "(":
            depth += 1
        elif spec[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    return -1


def split_ratio(spec):
    """A RATIO, EACH SIDE ITS OWN LINE (2026-10-20; by its structure, 2026-11-04): 'A~/~B' -> ([], A, B); an indicator of a ratio - 'sma:50(A~/~B)', or one of that
    ('ema:9(sma:50(A~/~B))') -> (the outer specs, outside in, A, B), a change of the line among them as '~d' (a machine of the one builder, machine('~d')); a spec with no ratio -> None,
    and one whose source stands after it as a whole (sma:20(A~/~B)~s/1D): that line is read where it lives, as one. Each side is an operand (a spec, with its own source and a column
    after it: _OPERAND), any line: an indicator of a line, or a ratio of its own (sma:1(A~/~B)~/~sma:50(A~/~B))."""
    n = _parse(_named(spec))
    outers = []
    while True:
        if n.tk or n.size:
            return None
        outers += ["~d"] * n.nd
        if n.sep is not None:
            return outers, n.a, n.b
        if not _over(n):
            return None
        outers.append(n.head)
        n = _parse(n.inner)


def join_ratio(outers, a, b, sep=RATIO_SEP):
    """The spec of a ratio (or a distance, sep=DIST_SEP) under its outer chain (split_ratio's inverse)."""
    s = _grouped(a) + sep + _grouped(b)
    for o in reversed(outers):
        s = s + o if o == "~d" else o + "(" + s + ")"
    return s


class RATIO:
    """TWO LINES AS ONE VALUE, candle by candle: each side's machine fed the closed candle; the ratio a / b, or (dist) the distance of a
    above b as a share of b, a / b - 1 (2026-10-21) - where both are known and b is not 0, else None (built by machine(), the one builder)."""
    def __init__(self, a, a_kind, a_col, b, b_kind, b_col, dist=False):
        self.a, self.a_kind, self.a_col, self.b, self.b_kind, self.b_col, self.dist = a, a_kind, a_col, b, b_kind, b_col, dist

    def copy(self):
        return RATIO(self.a.copy(), self.a_kind, self.a_col, self.b.copy(), self.b_kind, self.b_col, self.dist)

    def step(self, bar):
        return {LINE: two_lines(_feed(self.a, self.a_kind, bar)[self.a_col], _feed(self.b, self.b_kind, bar)[self.b_col], self.dist)}
_OPERAND = re.compile(r"^(.+?(?:~d)*)(?::([a-z][a-z0-9]*))?$")   # an operand = a spec, and - for a chip with several columns - the column after it (macd:12,26,9:hist)


def two_lines(va, vb, dist=False):
    """TWO LINES AS ONE VALUE (the one place, 2026-10-21): a / b, or - dist - a's distance above b as a share of b, a / b - 1; None where
    either is unknown or b is 0 - never a guess. The RATIO machine, the chart's two-sided branch and the engine's pair all divide here.
    Whole columns too (numpy arrays): NaN where either is unknown or b is 0."""
    if isinstance(va, np.ndarray) or isinstance(vb, np.ndarray):
        a_, b_ = np.asarray(va, dtype=np.float64), np.asarray(vb, dtype=np.float64)
        with np.errstate(divide="ignore", invalid="ignore"):
            q_ = np.where((b_ != 0) & ~np.isnan(a_) & ~np.isnan(b_), a_ / np.where(b_ == 0, 1.0, b_), np.nan)
        return q_ - 1.0 if dist else q_
    if va is None or vb is None or vb == 0:
        return None
    return va / vb - 1.0 if dist else va / vb


def _ratio_cols(a, b, dist=False):
    """A over B (or A's distance above B) per bar, through two_lines."""
    return [two_lines(x, y, dist) for x, y in zip(a, b)]


_TAGS = {"x": re.compile(r"(?<![/%])~x([^~]*)"),                                    # a strategy's execution: ~x and its text (entry/exit/stop/unclear - no tilde in it), so it ends at the next tag
         "c": re.compile(r"(?<![/%])~c([0-9.]+/[0-9.]+/[0-9.]+/[0-9.]+)(?=~|$)")}   # its cost model: ~c and its four numbers


def tag(spec, t):
    """A STRATEGY'S TAG, READ WHEREVER IT STANDS (A STRATEGY'S EXECUTION IS A TAG): ~x its execution, ~c its cost model - each a tag like the
    source, found outside the parentheses in any order among the others (the page's line~x<execution>~s<source> and the writer's
    line~s<source>~x<execution> one strategy), never the x or c that begins a ratio's side (~/~x, ~/~close, ~%~cmf). The one reader of both for
    every caller (written, split_costs, split_execution, a rule's cost suffix) -> (the text without it, its text or None)."""
    m_ = next((c_ for c_ in _TAGS[t].finditer(spec) if spec.count("(", 0, c_.start()) == spec.count(")", 0, c_.start())), None)
    return (spec, None) if m_ is None else (spec[:m_.start()] + spec[m_.end():], m_.group(1))


def split_costs(spec):
    """'swturnwig:2,0.5~c0.005/1/100/0' -> ('swturnwig:2,0.5', the cost model); none -> (spec, None). The cost model is a tag (tag: ~c and its four
    numbers, wherever it stands outside the parentheses): a line whose side begins with c (A~/~close, ~/~cmf:20) carries no costs."""
    base, c = tag(_named(spec), "c")
    if c is None:
        return base, None
    import costs as _costs
    return base, _costs.parse(c)


def split_deriv(spec):
    """'ema:20~d~d' -> ('ema:20', 2): a spec may carry a chain of `~d` suffixes = repeated first differences
    (change per bar) of the base spec's column — the browser's derivative chip, composable server-side."""
    base, k = _named(spec).strip(), 0
    while base.endswith("~d"):
        base = base[:-2]; k += 1
    return base, k


def _diff(arr):
    out = [None] * len(arr)
    for i in range(1, len(arr)):
        if arr[i] is not None and arr[i - 1] is not None:
            out[i] = arr[i] - arr[i - 1]
    return out


def window_gain_cols(cols, t0=None, t1=None):
    """THE WINDOW'S GAIN FROM THE COLUMNS (2026-10-03 one definition; 2026-10-30 read from the accessor's columns, never from formatted
    candles - A FACT IS FORMATTED BEFORE IT IS USED was 2.3 of the gains reply's 3.7 s): over the candles begun in [t0, t1) (nanoseconds;
    None open) of the columns {start, o, c}, the first priced candle's price - its open, or its close when it has none (a line of levels
    is known at each candle's end and has no open) - to the last priced close, a fraction; None when none is priced or the first price is
    not above zero."""
    st = np.asarray(cols["start"], dtype=np.int64)
    c = np.asarray(cols["c"], dtype=np.float64)
    o = np.asarray(cols["o"], dtype=np.float64) if len(cols.get("o", ())) == len(c) else np.full(len(c), np.nan)
    keep = ~np.isnan(c)
    if t0 is not None:
        keep &= st >= int(t0)
    if t1 is not None:
        keep &= st < int(t1)
    idx = np.flatnonzero(keep)
    if not len(idx):
        return None
    p0 = o[idx[0]] if not np.isnan(o[idx[0]]) else c[idx[0]]
    return float(c[idx[-1]] / p0 - 1) if p0 > 0 else None


def _own_cols(rows):
    """The own-moves lens hands back formatted candles (comove.own_candles): the columns the gain reads, from them."""
    return {"start": [int(r["t"]) * 1_000_000 for r in rows], "o": [np.nan if r.get("o") is None else r["o"] for r in rows],
            "c": [np.nan if r.get("c") is None else r["c"] for r in rows]}


def window_gains_of(items, t0, t1):
    """THE WINDOW'S GAINS OF SEVERAL SERIES, ONE REPLY (2026-10-29, a sector stack re-sorting row by row as twelve replies landed): for
    each series (ticker, group, res, eth, own) its gain over the moments [t0, t1) - the candles begun in the window, each whole (the
    accessor hands back the candles overlapping a stretch and builds the candle holding the stretch's end as of that end, the live
    edge's rule; a window's end is a view's boundary, not a moment of knowledge, so the accessor is asked through the end of the slot
    holding b and the candles begun in [t0, t1) are kept) - SPY's gain over the same window, and the excess; one list in the order asked.
    THE GAINS READ COLUMNS (2026-10-30): the accessor's columns (candles.rows for a security, group_line.columns for a group; the
    own-moves lens's candles folded to columns), never the formatted candles - the gain is two numbers. THE BENCHMARK'S GAIN IS ONE
    FIGURE FOR THE WINDOW (2026-10-30, a read of a different "SPY" on every pane): SPY's gain over its own candles begun in the
    window, computed once per size and parts of the trading day, the same figure beside every series."""
    out = []
    cal = _c._cal()
    ds = dq._load()
    spy_id = dq.holder_of("SPY", ds)
    spy_g = {}
    for tk, group, res, eth, own in items:
        t1w = t1
        if t1 is not None:
            sp = XT.span(cal, int(t1) - 1, res)                      # the slot holding the window's last moment: its candle read whole
            if sp is not None:
                t1w = max(int(t1), int(sp[1]))
        parts, pool = _c.parts_of_eth(eth)
        if group is not None:
            import group_line as GL
            cols = GL.columns(group["recipe"], group["avg"], res, t0, t1w, parts)
        elif own is not None:
            cols = _own_cols(_c.candles(tk, res, t0, t1w, eth, own=own))
        else:
            cols = _c.rows(tk, res, t0, t1w, parts, pool)
        g = window_gain_cols(cols, t0, t1)
        k = (res, parts, t1w)
        if k not in spy_g:
            spy_g[k] = window_gain_cols(_c.rows(spy_id, res, t0, t1w, parts, pool), t0, t1)
        s = spy_g[k]
        out.append({"gain": g, "spy": s, "ex": (g - s) if (g is not None and s is not None) else None})
    return out


def ranked(rows):
    """The series in order of excess over SPY - highest first, those without one last, equals in the order asked - as indices into rows."""
    return sorted(range(len(rows)), key=lambda i: (rows[i]["ex"] is None, -(rows[i]["ex"] or 0.0)))


def split_of(spec):
    """AN INDICATOR OF ANOTHER LINE: 'sma:20(atr:14)' -> ('sma:20', 'atr:14'); 'sma:9(macd:12,26,9:hist)' -> ('sma:9', 'macd:12,26,9:hist');
    a spec with no source line, a two-line value among them -> (spec, None). The source line is what its parentheses hold - a spec itself, which
    may have its own (ema:9(sma:20(volume))), and a column after it when its indicator draws several lines (the ratio's notation)."""
    spec = _named(spec)
    n = _parse(spec)
    if n.sep is not None or n.inner is None:
        return spec, None
    if n.nd or n.tk or n.size or n.col:
        raise ValueError("an indicator of a line is its name, its numbers and the line: its change and its source are read apart")
    return n.head, n.inner


class BeyondCandles(ValueError):
    """A LINE THAT READS MORE THAN THE CANDLES (a benchmark, the money flow, the window) USED AS ANOTHER INDICATOR'S SOURCE: refused in words by machine(), the one builder; typed so a caller that asks whether a line is writable can tell this refusal from the rest."""


def machine(spec, member=False):
    """THE MACHINE OF A SPEC (2026-10-15, the one builder - every reader that feeds candles makes its machine here): (machine, what it is
    fed - 'c' the candle's close or 'bar' the candle, its columns or None). An indicator of another line is the line's machine feeding the
    indicator's (OF_LINE): only an indicator that reads one series takes a source line, and the line must have its own candle-by-candle
    machine that reads nothing beyond the candles (no benchmark, no money flow, no window). Refused by name otherwise. '~d' alone is a line's change as a machine over it (split_ratio's chain).
    member: the line is read for a member of a group (each, group_line.each) - a member's leaf (MEMBER_LEAVES) is its candle's field of that
    name, which each lays beside the member's own; read anywhere else a member's leaf is refused in words, so no reader can step it unbound."""
    if spec == "~d":
        return DIFF(One(_SAME()), 1, (LINE,)), "c", (LINE,), LINE
    spec = _named(spec)
    core, nd = split_deriv(spec)
    if nd:                                                       # a change per candle: the line's machine, differenced as it steps
        m_, kind_, outs_, bare_ = machine(core, member)
        return DIFF(m_, nd, outs_), kind_, outs_, bare_
    r = split_ratio(spec)
    if r is not None and not r[0]:                               # A RATIO OF TWO LINES (2026-10-20, one builder): each side's machine, divided as they step
        sides = []
        for part in r[1:]:
            m_ = _OPERAND.match(part)
            line, col = m_.group(1), m_.group(2)
            if split_source(line)[2] or securities(line) != {None}:
                raise ValueError("a ratio's sides live where the ratio is read: %s carries a source of its own" % spoken(line))
            sm, skind, souts, sbare = machine(line, member)
            sides += [sm, skind, _pick(line, souts, sbare, col)]
        return RATIO(*sides, dist=ratio_sep(spec) == DIST_SEP), "bar", (LINE,), LINE
    outer, inner = split_of(spec)
    if inner is not None and spec_name(outer) in MEMBER_PLACES and "~" not in outer:   # a place among the group on view: a field of the member's candle, made for every member at once (group_line.each)
        if not member:
            raise ValueError(NOT_ALONE % MEMBER_PLACES[spec_name(outer)])
        return Over(One(PART(place_key(spec))), (LINE,)), "bar", (LINE,), LINE
    name, ps = parse_spec(outer)
    if name in MEMBER_LEAVES:
        if not member:
            raise ValueError(NOT_ALONE % MEMBER_LEAVES[name])
        return Over(One(PART(name)), (LINE,)), "bar", (LINE,), LINE
    if name == EACH:
        raise ValueError("each(...) is a line for every member of a group: no machine reads it, a machine stands inside it")
    if name not in REGISTRY:
        raise ValueError("%s has no candle-by-candle machine" % spoken(outer))
    ctor, kind, outs, bare, _measure = REGISTRY[name]
    outs = outs(ps) if callable(outs) else outs
    if inner is None:
        return Over(ctor(ps), outs, waits_for(name, ps)), kind, outs, bare   # every machine steps on values and traded candles alone, and waits for the candles it declares (Over)
    if kind != "c":
        raise ValueError("%s reads whole candles (open, high, low, close): it takes no source line" % spoken(outer))
    if split_ratio(inner) is not None:                           # an indicator of a ratio: the ratio's machine feeds it
        im, ikind, _io, ibare = machine(inner, member)
        return OF_LINE(Over(ctor(ps), outs, waits_for(name, ps)), im, ikind, ibare), "bar", outs, bare
    m_ = _OPERAND.match(inner.strip())
    line, col = m_.group(1), m_.group(2)
    if split_source(line)[2] or securities(line) != {None}:
        raise ValueError("a source line lives where its indicator does: %s carries a source of its own" % spoken(inner))
    lname = spec_name(line)
    if lname not in REGISTRY and not (member and (lname in MEMBER_LEAVES or (lname in MEMBER_PLACES and "~" not in line))):
        raise ValueError("%s has no candle-by-candle machine: it cannot be a source line" % spoken(line))
    if lname in BENCH_NEEDS or lname in NEEDS_FLOW or lname in WINDOWED:
        raise BeyondCandles("%s reads more than the candles (a benchmark, the money flow or the window): it cannot be a source line" % spoken(line))
    im, ikind, iouts, ibare = machine(line, member)
    return OF_LINE(Over(ctor(ps), outs, waits_for(name, ps)), im, ikind, _pick(line, iouts, ibare, col)), "bar", outs, bare


def _pick(spec, outs, bare, named):
    """THE OUTPUT A FACT READS of a machine (its outputs, the one it declares bare): the one it names, or the bare one where it names none -
    refused by name where it names none of a machine that declares no bare one, names one the machine has not, or spells out the bare one
    (a fact has one spelling: 'sma:20', never its inner name written out)."""
    if named is None:
        if bare is None:
            raise ValueError("%s draws several lines (%s): name one" % (spoken(spec), ", ".join(outs)))
        return bare
    if named == bare or named not in outs:
        raise ValueError("%s draws no line %r" % (spoken(spec), named))
    return named


def fact(text):
    """A FACT'S TEXT -> (its machine's spec, its output): the one reader, fact_text its inverse. Inside, a fact is that pair and nothing else;
    its text exists only at the edges (the wire, a saved strategy, a kept key's text, the page)."""
    m_ = _OPERAND.match(text.strip())
    spec, named = written(m_.group(1)), m_.group(2)                    # THE WRITER WRITES EVERY FACT ONE WAY: a second spelling read is the fact, handed on as the writer's text
    _m, _k, outs, bare = machine(spec)
    out = _pick(spec, outs, bare, named)
    return spec, out


def lines_named(name):
    """WHETHER ONLY THE SERVER CAN NAME A MACHINE'S LINES: its outputs are a function of its parameters - the registry's outs a callable,
    resolved where they are read (machine) - so its reply names them under its spec (meta[spec].lines, in their order) and the page reads
    exactly those. The spectrum's ladder is one; the next machine with a ladder of its own is named by the same fact, never by its name."""
    entry = REGISTRY.get(name)
    return entry is not None and callable(entry[2])


def fact_text(spec, out):
    """A FACT'S ONE SPELLING (the writer, fact's inverse): the spec alone for the output its machine declares bare, the spec and the output
    otherwise ('sma:20', 'macd:12,26,9:sig')."""
    return spec if out == machine(spec)[3] else spec + ":" + out


def line_machine(text):
    """THE MACHINE A FACT IS READ FROM: (machine, what it is fed, the output the text reads) - every reader that steps one line."""
    spec, out = fact(text)
    m_, kind, _outs, _bare = machine(spec)
    return m_, kind, out


def outers_of(texts):
    """THE MACHINES OVER A LINE, inside out (the innermost first), from their texts: [(machine, the output read)] - each a machine of one
    line's values (Over); one that reads whole candles takes no line, refused in words."""
    chain = []
    for o in texts:
        m_, kind, out = line_machine(o)
        if kind != "c":
            raise ValueError("%s reads whole candles: it takes no line" % spoken(o))
        chain.append((m_, out))
    return chain


def over(chain, values):
    """ONE STEPPING OF MACHINES OVER A LINE (the one function every reader of a line's values calls - the chart, the engine, a group's
    facts, each member's line): `chain` = [(machine, output)] inside out (outers_of), stepped over the line's `values` in order, each value
    through every machine in turn. A step is a value (Over): where the line, or a machine inside, has no value, no machine of values after it is stepped (a change per candle, ~d, is the candle's own: the chart's _diff)
    and the result there is None - never a value carried. -> the result at every value, None where it has none. A machine keeps its state
    between calls: a reader that is fed a line candle by candle calls it with each new stretch."""
    out = []
    for v in values:
        for m_, o in chain:
            v = m_.step(v)[o]
        out.append(v)
    return out


def _names_in(spec):
    """Every machine's name a line holds, by its structure: each side of a ratio, every head and the line inside it."""
    n = _parse(_named(spec))
    if n.sep is not None:
        return _names_in(_OPERAND.match(n.a).group(1)) | _names_in(_OPERAND.match(n.b).group(1))
    own = {spec_name(n.head)} if n.head else set()
    return own | (_names_in(_OPERAND.match(n.inner).group(1)) if n.inner is not None else set())


def member_machine(text):
    """THE MACHINE OF A LINE WRITTEN FOR ONE NAME, READ FOR A MEMBER (each): (machine, what it is fed, the output the text reads) - its
    member's leaves bound (machine(member=True)); a line reading a benchmark, the money flow or the window is refused in words: a member's
    line reads its candles and its group alone."""
    m_ = _OPERAND.match(written(text).strip())
    spec, named = m_.group(1), m_.group(2)
    far = sorted(n_ for n_ in _names_in(spec) if n_ in BENCH_NEEDS or n_ in NEEDS_FLOW or n_ in WINDOWED or n_ in SERIES_FN or n_ in WINDOW_FN or n_ in EVENT_FN or n_ in LAYERS)
    if far:
        raise ValueError(EACH_READS % spoken(spec))
    mm, kind, outs, bare = machine(spec, member=True)
    return mm, kind, _pick(spec, outs, bare, named)


def _leaf_alone(spec):
    """The member's leaf a line reads outside each, by its structure, or None: inside each(...) a leaf is the member's; anywhere else nothing binds it."""
    n = _parse(_named(spec))
    if n.sep is not None:
        return _leaf_alone(_OPERAND.match(n.a).group(1)) or _leaf_alone(_OPERAND.match(n.b).group(1))
    name = spec_name(n.head) if n.head else None
    if name == EACH:
        return None
    if name in MEMBER_LEAVES and "~g" not in n.head:                  # tagged with a grouping it is that grouping's fact, read for a name (group_facts)
        return name
    if name in MEMBER_PLACES and "~" not in n.head and n.inner is not None:
        return name
    return _leaf_alone(_OPERAND.match(n.inner).group(1)) if n.inner is not None else None


def is_each(spec):
    """Is this line each(...) - a line for every member of a group - its source aside?"""
    if not isinstance(spec, str):
        return False
    n = _parse(_named(spec))
    return n.sep is None and n.inner is not None and spec_name(n.head) == EACH


def place_key(spec):
    """The one text a member's place leaf is read under (its machine's field, group_line.each's): rank(L) / placed(L) as the writer writes it."""
    return written(spec)


def member_places(spec):
    """THE PLACES AMONG THE GROUP ON VIEW A LINE READ FOR A MEMBER HOLDS, outermost first: [(its key, rank or placed, the line it orders by)]
    - a place inside another place's line is that line's own (group_line.each makes the inner first)."""
    n = _parse(_named(spec))
    if n.sep is not None:
        return member_places(_OPERAND.match(n.a).group(1)) + member_places(_OPERAND.match(n.b).group(1))
    name = spec_name(n.head) if n.head else None
    if n.inner is None:
        return []
    inner = _OPERAND.match(n.inner).group(1)
    if name in MEMBER_PLACES and "~" not in n.head:
        return [(place_key(n.head + "(" + n.inner + ")"), name, inner)]
    if name == EACH:
        return member_places(inner)
    return member_places(inner)


def extreme_of(spec):
    """A LINE THAT IS THE HIGHEST OR THE LOWEST AMONG THE MEMBERS (EXTREMES), as it stands: (highest | lowest, the line each member reads) -
    the line written for one name (inside each) or each(highest(L)) itself; None for any other line."""
    if not isinstance(spec, str):
        return None
    n = _parse(_named(spec))
    if n.sep is None and n.inner is not None and spec_name(n.head) == EACH:
        return extreme_of(_OPERAND.match(n.inner).group(1))
    if n.sep is None and n.inner is not None and spec_name(n.head) in EXTREMES and "~" not in n.head and n.col is None and not n.nd and n.tk is None and n.size is None:
        return spec_name(n.head), _OPERAND.match(n.inner).group(1)
    return None


_PRICE_AVERAGES = ("sma", "ema", "wma", "hull", "kama")   # an average of a level is a level of the same kind (rules.PRICE_LINES less the volume-weighted one, which reads a security's own trades)


def read_by_change(spec):
    """IS A LINE A LEVEL READ BY ITS CHANGE - a price, a ratio of such levels, an average of one - so its height means nothing and a pane
    draws it from the view's left edge on a logarithmic axis (the page's rebase)? By its structure; inside each, the line each member reads."""
    n = _parse(_named(spec))
    if n.sep is not None:
        return n.sep == RATIO_SEP and not n.nd and all(read_by_change(_OPERAND.match(x).group(1)) for x in (n.a, n.b))
    if n.nd or n.col:
        return False
    name = spec_name(n.head) if n.head else None
    if name == EACH:
        return read_by_change(n.inner)
    if n.inner is None:
        return name in ("close", "open", "high", "low") or name in MEMBER_LEAVES or name in _PRICE_AVERAGES
    return name in _PRICE_AVERAGES and read_by_change(_OPERAND.match(n.inner).group(1))


def parse_spec(spec):
    """'ema:20' -> ('ema', [20]); 'rvwap' -> ('rvwap', []); an indicator of another line - its own name and parameters
    ('sma:20(atr:14)' -> ('sma', [20]); machine() builds it with its source). AN INDICATOR IS FED HOW MANY CANDLES, AND OF WHAT SIZE: a
    period is a count of candles of the size the indicator is computed on - the chart's, or its source's (~s); there is no unit (the
    'days' unit and its partial-session landing are gone: a day is one candle size among the others). Loud on anything else - a
    silently-ignored spec is a lie."""
    spec, _k = split_deriv(_named(spec))
    spec = split_of(spec)[0]
    m = _SPEC.match(spec.strip())
    if not m or (m.group(1) not in REGISTRY and m.group(1) not in SERIES_FN and m.group(1) not in WINDOW_FN and m.group(1) not in EVENT_FN and m.group(1) not in LAYERS and m.group(1) not in MEMBER_LEAVES and m.group(1) != EACH):
        raise ValueError("%s is no line of the language: a machine's name and its numbers, a count of candles with no unit" % spoken(spec))
    name, ps = m.group(1), [_number(x) for x in (m.group(2) or "").split(",") if x]
    for (what, _usual, least), p in zip(PARAMS.get(name, ()), ps):   # A NUMBER STANDS OR IS REFUSED (2026-11-03): no machine reads another number than the spec names
        if p < least:
            raise ValueError("%s: its %s is at least %s, not %s" % (name, what, least, p))
    return name, ps


def _feed(machine, kind, bar):
    return machine.step(bar.get("c") if kind == "c" else bar)


def _run(text, bars):
    """One fact over a bar list -> its values, aligned to bars."""
    m, kind, out = line_machine(text)
    return [_feed(m, kind, b)[out] for b in bars]


def _runs(spec, bars):
    """Every output of a machine over a bar list -> {output: value} per bar, aligned to bars."""
    m, kind, _outs, _bare = machine(spec)
    return [_feed(m, kind, b) for b in bars]


# ---------------------------------------------------------------- benchmarks: SPY and the composites -----
# The residual family compares the stock with a BENCHMARK aligned bar-for-bar. Every bar the machine eats
# carries `bench_c` (and `bench2_c` for the chain rungs) attached HERE, on the server: SPY = its own
# /candles at the same address (aligned by bucket key); a sector / subsector composite = the equal-weight
# daily-rebalanced index over the group's members under the universe mask (the browser's sectorRets /
# groupRets rules: mean of member returns, >= 3 members for a sector, >= 2 for a curated subsector;
# compounded from 1.0 with the level CARRIED across a no-composite day). Composites are DAILY objects:
# on W/M candles their level at the bucket's last day; on intraday candles there is no composite —
# unknown, never fabricated (the machine carries).
import json as _json
from pathlib import Path as _Path
import paths as _paths
_SUBS = _paths.SUBSECTORS   # ONE curated map (library/data/ since the 2026-08-23 restructure); the browser loads the SAME file at boot via serve.py's /subsectors.json route — one home, two readers


def subsector_map(groups):
    """ticker -> (group name, members) over the curated groups. A ticker in TWO groups is a curation error, not a
    tie to break (the browser's SUBSEC_OF silently kept the LAST group; the server refuses the ambiguity)."""
    out = {}
    for name, members in groups.items():
        for t in members:
            if t in out and out[t][0] != name:
                raise ValueError(f"subsectors.json: {t} is in two groups ({out[t][0]!r} and {name!r})")
            out[t] = (name, members)
    return out


def subsector_of(ticker):
    try:
        g = _json.loads(_SUBS.read_text(encoding="utf-8")).get("groups", {})
    except Exception:
        return None, []
    return subsector_map(g).get(ticker, (None, []))


def sector_members(ds, sector, set_kind, floor):
    """The names the sector composite averages: every record with this GICS sector that is EVER in the
    universe (the browser's `stocks` = the loaded slice); the per-day mask does the rest inside the matrix."""
    out = []
    for m in ds["recs"]:
        if m.get("sector") != sector:
            continue
        if dq.umask(ds, m, set_kind, floor).any():
            out.append(m["t"])
    return out


def composite_rets(ds, tickers, set_kind, floor, min_n):
    """Per-day equal-weight mean return of the members priced on both days (universe-masked); None when
    fewer than min_n contribute — the browser's sectorRets (min 3) / groupRets (min 2)."""
    D = len(ds["dates"])
    rows = list(dq.member_closes(ds, tickers, set_kind, floor).values())
    out = [None] * D
    if not rows:
        return out
    P = np.vstack(rows); prev, cur = P[:, :-1], P[:, 1:]
    ok = (prev > 0) & (cur > 0)
    with np.errstate(invalid="ignore", divide="ignore"):
        rets = np.where(ok, cur / prev - 1.0, 0.0)
    cnt = ok.sum(axis=0); sm = rets.sum(axis=0)
    for i in range(1, D):
        if cnt[i - 1] >= min_n:
            out[i] = float(sm[i - 1] / cnt[i - 1])
    return out


def composite_index(rets):
    """Compounded from 1.0 (the browser's sectorIndex/groupIndex): a None day carries the level."""
    out = [None] * len(rets); v = None
    for i, r in enumerate(rets):
        if r is not None:
            v = (1.0 if v is None else v) * (1 + r)
        out[i] = v
    return out


def _key_of(c):
    return c.get("key") if c.get("key") is not None else c.get("date")


def bench_map(kind, ticker, group, res, t0, t1, eth, bars=False):
    """{candle key -> the benchmark's close at that candle} for `kind` in spy|sec|sub at the requested address - SPY's own candles of the
    chart's size; a sector or subsector composite as a LINE (2026-10-11, one rule at every size: its level each trading day it has one -
    none on a day too few members priced - built at the chart's size by the candle layer's one reducer, like a basket's: a line of one value
    a trading day builds no candle inside a day, so none comes out there). bars: SPY's whole candle instead of its close (a composite is a
    level - it has no open)."""
    ds = dq._load()
    if kind == "spy":
        cs = _c.candles(dq.holder_of("SPY", ds), res, t0, t1, eth)
        return {_key_of(c): (c if bars else c["c"]) for c in cs}
    if bars:
        raise ValueError("a composite (%s) is a level: it has no candle" % kind)
    m = _c._rec(ds, ticker) if ticker else None
    if kind == "sec":
        if not m or not m.get("sector"):
            return {}
        members = sector_members(ds, m["sector"], "sp500", dq.FLOOR)   # composites are built over the S&P slice, as the browser's `stocks` were
        rr = composite_rets(ds, members, "sp500", dq.FLOOR, 3)
    else:
        name, members = subsector_of(ticker)
        if not name:
            return {}
        rr = composite_rets(ds, members, "sp500", dq.FLOOR, 2)
    idx = composite_index(rr)                                     # the composite's level, compounded from its returns
    levels = [(i, v) for i, (v, r) in enumerate(zip(idx, rr)) if v is not None and r is not None]   # a day with no composite has no level: its next return spans the gap, as the return stream skipped it
    return {_key_of(c): c["c"] for c in _c.line_candles(_c.line_records(levels, ds["dates"]), res, t0=t0, t1=t1, dates=ds["dates"]) if c.get("c") is not None}




# ---------------------------------------------------------------- landing day-based on candles ------
def _with_bench(bars, keyf, b1, b2):
    """Copy of `bars` with bench_c / bench2_c - each benchmark's close at the bar (by its key; None where it has none)."""
    if b1 is None and b2 is None:
        return bars
    out = []
    for b in bars:
        k = keyf(b)
        d = dict(b)
        if b1 is not None:
            d["bench_c"] = b1.get(k)
        if b2 is not None:
            d["bench2_c"] = b2.get(k)
        out.append(d)
    return out




def basket_rects(rects, cands, members):
    """THE BASKET'S NUMBERS on a group average's trade rectangles: each rect's pct / dd / cl re-priced from
    the members - every member bought at its close on the entry bar's day, equal money, sold at its close on the exit bar's day
    (an open rect marks at the last day), the percentage the members' average move (a short mirrored), the drawdown and the
    cost read off the basket's own daily path; `members` = {ticker: close per calendar day (NaN = unpriced)}; the rect gains
    "members" = how many were priced on both days. A rect whose days no member covers is left as the line priced it."""
    out = []
    for x in rects:
        da, db = cands[x["a"]].get("di"), cands[x["b"]].get("di")
        if da is None or db is None:
            out.append(dict(x)); continue
        short = x.get("side") == "short"; sgn = -1.0 if short else 1.0
        paths = []
        for t, px in members.items():
            pa, pb = px[da], px[db]
            if not (pa == pa and pb == pb and pa > 0):            # NaN-safe: priced on both days
                continue
            seg = px[da:db + 1] / pa
            paths.append(seg)
        if len(paths) < 2:
            out.append(dict(x)); continue
        n = min(len(p_) for p_ in paths)
        basket = [float(np.nanmean([p_[j] for p_ in paths])) for j in range(n)]   # the basket's value per day, 1.0 at the entry close
        best = None; dd = 0.0; cl_ = 0.0
        for v in basket:
            if v != v:
                continue
            if not short:
                if best is None or v > best:
                    best = v
                elif best > 0:
                    dd = max(dd, 1 - v / best)
                cl_ = max(cl_, 1 - v)
            else:
                if best is None or v < best:
                    best = v
                elif best > 0:
                    dd = max(dd, v / best - 1)
                cl_ = max(cl_, v - 1)
        pct = (basket[-1] - 1) * 100 * sgn
        out.append(dict(x, pct=pct, dd=dd * 100, cl=cl_ * 100, members=len(paths)))
    return out


# ---------------------------------------------------------------- the service ---------------------
NEEDS_FLOW = {"cmffine", "offex"}   # needs the minute-attributed per-candle sums (mfv, lit): each candle's own minutes (the accessor's flow columns, at any size; cold minute months a long fetch) — so these are WINDOWED with a warm-up: computed over cands[i0-N .. i1] and delivered for that span
WINDOWED = {"rvwap"}   # window-relative indicators: ONE value over the bars the client DISPLAYS — computed over cands[i0..i1] (the client names its visible bar range; the server does the arithmetic) and returned as a constant column over that range, null elsewhere


def is_line(name):
    """A MACHINE IS A LINE: it serves one value at each candle, so a ratio's side can be it (a column of it, where it draws several; the ratio's reader,
    split_ratio / machine, takes every side the chart serves as a column). Not a line: a machine over the view's window (WINDOWED, NEEDS_FLOW: its length follows the
    view) or one whose columns follow its numbers (callable outputs: no column to name)."""
    return not callable(REGISTRY[name][2]) and name not in NEEDS_FLOW and name not in WINDOWED


def is_source(name):
    """A SECOND FACT: a line another indicator can read as its input - a line that reads nothing beyond the candles (machine() refuses a benchmark, the money flow and the window as a source line)."""
    return is_line(name) and name not in BENCH_NEEDS


def series_candles(ticker=None, group=None, res="1D", t0=None, t1=None, eth="0", own=None):
    """The candles an indicator is computed on over the moments [t0, t1) (nanoseconds; None: open): a group's line
    (group_line.candles), or a security's (its own-moves lens)."""
    if group is not None:
        import group_line as GL
        return GL.candles(group["recipe"], group["avg"], res, t0, t1, eth)
    return _c.candles(ticker, res, t0, t1, eth, own=own)


VIEW_FREE_NOT = {                                        # THE LINES WHOSE VALUE FOLLOWS THE VIEW, OR THAT THE TWO-VIEWS RIG CANNOT ASK ON HAND CANDLES - each with why
    "rvwap": "window-relative by design: one value over the candles the view displays (WINDOWED)",
    "cmffine": "fed each candle's own minutes (NEEDS_FLOW): the hand tape has none",
    "offex": "fed each candle's own minutes (NEEDS_FLOW): the hand tape has none",
    "hull": "its length follows the view by design (span/8, the page's)",
    "each": "a group's layer of every member: its reach is group_line.each's own (its rig: the SMA 2 from a later view by hand on names with holes)",
    "breadth": "a universe's line, read from the universe's own matrix from its first candle (breadth's rigs)",
    "rank": "a rank among a universe's members, read from the universe's own table from its first candle (rank's rigs)",
    **{k: "reads a benchmark's candles beside the name (BENCH_NEEDS): the hand world has none; the same history() path as every machine" for k in BENCH_NEEDS},
}


def _two_views():
    """THE TWO-VIEWS RIG (A LINE'S VALUE DOES NOT DEPEND ON THE VIEW): on a hand tape of 140 candles, every line the vocabulary offers asked
    from the series' first candle and from its 61st - (the lines that moved [(spec, first candle that differs, both values)], the lines left
    out by VIEW_FREE_NOT). A security's kept values stand in as what they are: the machine over the whole series, read at the candles asked."""
    import math
    import group_facts as GF_
    day = XT.size_named(1, "day")
    tape = {}
    for tk, ph in (("X", 0.0), ("Y", 1.3)):
        rows = []
        for k in range(140):
            c = 50.0 + 8.0 * math.sin(k / 7.0 + ph) + 0.15 * k + 2.0 * math.sin(k / 2.3)
            o = c - 0.7 * math.cos(k / 3.1 + ph)
            h, l_ = max(o, c) + 0.6 + 0.3 * math.sin(k), min(o, c) - 0.5 - 0.2 * math.cos(k)
            v = 1e6 * (1.5 + math.sin(k / 5.0 + ph))
            rows.append({"t": k * 100, "tEnd": k * 100 + 100, "label": str(k), "o": o, "h": h, "l": l_, "c": c, "v": v, "vw": (h + l_ + c) / 3.0})
        tape[tk] = rows
    import groups as GP_
    T_ = GP_.tag({"g": "sector", "set": "sp500"})          # a grouping's tag: the hand group fact below answers it
    specs = []
    for k in REGISTRY:
        if k in VIEW_FREE_NOT:
            continue
        ps = PARAMS.get(k, [])
        specs.append(k + (":" + ",".join(str(p[1]) for p in ps) if ps else ""))
    specs += ["sma:5(ema:3)", "ema:4(sma:5(close~/~sma:3))", "close~/~sma:5", "close~%~sma:10", "(close~/~sma:2)~/~sma:3", "sma:5(close~/~sma:3)",
              "close~s/" + day + "~/~sma:5~s/" + day, "sma:4(close~s/" + day + "~/~sma:5~s/" + day + ")", "close~sX/" + day + "~/~close~sY/" + day,
              "sma:5(close~sX/" + day + "~/~close~sY/" + day + ")", "othersgeo" + T_, "sma:5(othersgeo" + T_ + ")", "close~/~othersgeo" + T_, "sma:20(close~/~othersgeo" + T_ + ")"]

    def kept(spec, tk, r, e, cands):
        full = _runs(spec, tape[tk])
        at = {c_["t"]: j for j, c_ in enumerate(tape[tk])}
        return [full[at[c_["t"]]] for c_ in cands]

    def fact(spec, size, name, t0=None, t1=None, eth="0"):    # the group fact's own table, from its first candle (as group_facts reads it): Y's closes stand for it
        return [dict(c_) for c_ in tape["Y"] if (t0 is None or c_["t"] >= t0)]
    was = globals()["series_candles"], dq._load, globals()["_kept_values"], GF_.candles, GF_.read_by
    globals()["series_candles"] = lambda tk, g, r, t0, t1, e, o: [c_ for c_ in tape[tk or "X"] if t0 is None or c_["t"] >= t0]
    dq._load, globals()["_kept_values"], GF_.candles = (lambda: {}), kept, fact
    GF_.read_by = lambda base, size, name, ats, parts=None: [{"i": 0, "n": 0, "ids": []}]   # the stand-in group fact holds no group: it read no names
    moved = []
    try:
        whole = indicators(specs, ticker="X", res=day)
        late = indicators(specs, ticker="X", res=day, t0=6000)
        for s_ in specs:
            err_ = ((whole["meta"].get(s_) or {}).get("error"), (late["meta"].get(s_) or {}).get("error"))
            keys = [k_ for k_ in whole["cols"] if k_ == s_ or k_.startswith(s_ + ":")]
            if err_ != (None, None) or not keys:
                moved.append((s_, "not asked", err_))
                continue
            for k_ in keys:
                a_, b_ = whole["cols"][k_][60:], late["cols"].get(k_, [])
                bad = next((j for j in range(len(a_)) if len(b_) != len(a_) or not ((a_[j] is None and b_[j] is None) or (a_[j] is not None and b_[j] is not None and abs(a_[j] - b_[j]) <= 1e-9 * max(1.0, abs(a_[j]))))), None)
                if bad is not None:
                    moved.append((k_, bad, a_[bad] if bad < len(a_) else None, b_[bad] if bad < len(b_) else None))
    finally:
        globals()["series_candles"], dq._load, globals()["_kept_values"], GF_.candles, GF_.read_by = was
    out = [k for k in REGISTRY if k in VIEW_FREE_NOT] + [k for k in VIEW_FREE_NOT if k not in REGISTRY]
    return moved, out


def _history(cands, ticker, group, res, t0, t1, eth, own):
    """AN INDICATOR READS AS MUCH AS IT NEEDS (2026-10-11): the series from its first candle through the candles asked, and where
    the asked ones begin in it - (full, off), cands == full[off:off + len(cands)]. Its value at a candle is the one its whole history
    gives, whatever stretch of it a chart has loaded."""
    if t0 is None:
        return cands, 0
    full = series_candles(ticker, group, res, None, t1, eth, own)
    if not cands:
        return full, len(full)
    off = next((j for j, c in enumerate(full) if c["t"] == cands[0]["t"]), None)
    if off is None or len(full) < off + len(cands) or full[off + len(cands) - 1]["t"] != cands[-1]["t"]:
        raise ValueError("the candles asked (%s ..) are not a stretch of the series' whole history" % cands[0].get("label"))
    return full, off


def _kept_values(spec, ticker, res, eth, cands):
    """A STREAMING INDICATOR KEPT (2026-10-11): its machine fed a security's candles from
    its first one, kept as it stood a few trading days before the data's end (library/kept.py: the moment, what it was answered) with its values
    to there, and fed only the newer candles when it is asked again - its values on the candles asked (by their start). Computed to the
    data's end whatever stretch is asked: each value is the whole history's as of its own candle, so nothing past a candle reaches it."""
    import pickle
    import answered
    import candle_store as cs
    import kept as KP
    import timeline as TL
    m0, kind, outs0, _bare = machine(spec)                        # the one builder: an indicator of another line comes with its source
    cal = _c._cal()
    latest = XT.inst(XT.now())
    key = ("indicator", ticker, res, eth, spec)
    seq = cs.fix_seq()                                           # noted before anything is read
    at = KP.keep_moment(cal, latest)
    entry = KP.load(key)
    read = {(ticker, res)}
    before = entry if entry is not None and entry["keep_at"] <= latest and KP.answers_hold(entry, cal) and KP.reads_of(read, TL.StoreSource(), entry["keep_at"], cal) == entry["reads"] else None
    with answered.recording() as rec:                            # KEYED BY WHAT IT WAS ANSWERED (kept.answered_keys): the world's cells by its digests, the store's by its clock for those files
        if before is not None:
            m, ts, vals = pickle.loads(entry["machine"]), list(entry["ts"]), list(entry["vals"])
            pre = XT.day_parts(cal)[0]
            since = int(pre[int(np.searchsorted(pre, entry["keep_at"], side="right")) - 1])   # the start of the trading day it was kept in
            last = ts[-1] if ts else None
            tail = [c for c in series_candles(ticker, None, res, since, None, eth, None) if last is None or c["t"] > last]
        else:
            m, ts, vals = m0, [], []
            tail = series_candles(ticker, None, res, None, None, eth, None)
    snap = None
    for c in tail:
        if snap is None and c["tEnd"] * 1_000_000 > at:          # the first candle not ended by the kept moment: the machine as it stood before it
            snap = (pickle.dumps(m, protocol=pickle.HIGHEST_PROTOCOL), len(ts))
        vals.append(_feed(m, kind, c))
        ts.append(c["t"])
    if snap is None:
        snap = (pickle.dumps(m, protocol=pickle.HIGHEST_PROTOCOL), len(ts))
    if entry is None or entry["keep_at"] != at or len(entry["ts"]) != snap[1]:   # kept again only when the kept moment moved or more candles ended by it (an unchanged entry was written - and the kept folder swept - on every ask: a third of the suite's server time, 2026-10-13)
        world_ids, files = KP.answered_keys(key, rec, at, before)
        KP.put(key, {"key": key, "code": KP.run_code(), "seq": seq, "keep_at": at, "files": files, "world": world_ids, "reads": KP.reads_of(read, TL.StoreSource(), at, cal), "machine": snap[0], "ts": ts[:snap[1]], "vals": vals[:snap[1]]})
    by = dict(zip(ts, vals))
    none_ = dict.fromkeys(outs0)
    return [by.get(c["t"], none_) for c in cands]


def _shift(items, off, n):
    """Bar-space items computed on the whole history (marks and lines at `t`, boxes from `a` to `b`) moved onto the candles asked, which begin
    at `off` and are `n` long: what lies wholly before them is gone; a box that began before them begins at -1 (before the first)."""
    out = []
    for it in items:
        it = dict(it)
        if "t" in it:
            it["t"] -= off
            if not (0 <= it["t"] < n):
                continue
        if "b" in it:
            it["b"] -= off
            if it["b"] < 0:
                continue
        if "a" in it:
            it["a"] = max(-1, it["a"] - off)
        out.append(it)
    return out


_SOURCE = re.compile(r"~s([A-Z][A-Za-z0-9.@\-]*|" + re.escape(_sel.GROUP_SIGN) + r"[^~/]+)?(?:/([1-9][0-9]*[A-Za-z]))?(?=~|$)")   # or a group as an instrument (its sign and its id - a lifelong cluster, 2026-11-02)   # a source is a security's permanent id (SPY@2018-01-02, 2026-10-08) - a bare ticker is no security: the read refuses it   # the chart's sizes, the one list


def line_values(spec, closes):
    """A LINE OVER A SERIES OF CLOSES ALONE (a lifelong cluster's line, 2026-11-02): `spec` - any line that reads closes, by the one builder - stepped over `closes`; a value per close,
    None where none. Refused by name for a line that reads whole candles (a high, a low, a volume)."""
    m_ = _OPERAND.match(_named(spec))
    if reads_bars(m_.group(1)):
        raise ValueError("%s reads whole candles: a line of closes alone has none" % spoken(m_.group(1)))
    mm, kind, out = line_machine(_named(spec))
    return over([(mm, out)], closes if kind == "c" else [{"c": x} for x in closes])   # a line over a ratio or a machine over a line is fed the candle: its close


def line_sized(spec, res):
    """A LINE AS READ ON A SERIES AT ONE CANDLE SIZE (2026-11-03, the leader rule written in the editor: its rows name their candles, so the
    line a lifelong cluster is ranked by came as close~s/1D~/~sma:50~s/1D): the spec with its operands' source tags taken off - an operand at
    the series' own size, or naming none, reads the series; one at another size, or on another security, is refused by name (a lifelong
    cluster's line is at its clustering's candles, its own closes alone)."""
    base, _tk, sres = split_source(spec)
    if securities(spec) != {None}:
        raise ValueError("%s reads another security's candles: a lifelong cluster is ranked by a line of its own closes alone" % spoken(spec))
    if sres and sres != res:
        raise ValueError("a lifelong cluster's line is at its clustering's candles (%s): %s reads %s candles - write the row at %s" % (XT.words(res), spoken(spec), XT.words(sres), XT.words(res)))
    return base


LINEAGE_RANK = "rank~l("                                 # THE LIFELONG CLUSTERS' PLACE (2026-11-02): rank~l(line) - a lifelong cluster's place among its clustering's, by a line of its own (lineage.rank_table)


def universe_line(spec):
    """THE UNIVERSE'S OR THE GROUP'S LINE A SPEC READS (breadth, 2026-10-20; a group's facts, 2026-10-23): (the outer specs outside in, the
    line's spec) when `spec` - its source tag split off - is a breadth line, a rank, a group fact or an indicator of one
    (sma:20(breadth:50~usp500)); for a machine over a group's line the machines stay inside (group_facts.line_of); None otherwise."""
    import breadth as _br
    import rank as _rk
    base = split_source(spec)[0] if isinstance(spec, str) else None
    if base is not None and "~g" in base:
        import group_facts as _gf
        return _gf.line_of(spec)
    if base is not None and LINEAGE_RANK in base:                    # the lifelong clusters' place, and the machines over it
        outers = []
        while not base.startswith(LINEAGE_RANK):
            o, i = split_of(base)
            if i is None or split_ratio(base) is not None:
                return None
            outers.append(o)
            base = i
        import rules as _rl
        no = _rl.rank_refusal(base[len(LINEAGE_RANK):-1])
        if no:
            raise ValueError(no)
        return outers, base
    if base is None or "~u" not in base:
        return None
    outers = []
    while True:
        if _br.is_spec(base) or _rk.is_spec(base):                  # breadth (a universe's own line) or a rank in it (read for a security, 2026-10-21)
            return outers, base
        o, i = split_of(base)
        if i is None or split_ratio(base) is not None:
            return None
        outers.append(o)
        base = i


def split_source(spec):
    """AN INDICATOR ON ANOTHER SOURCE (2026-10-06: an indicator on SPY or QQQ, or on a set candle size, drawn on the chart):
    'sma:200~sSPY@2018-01-02/1W' -> ('sma:200', 'SPY@2018-01-02', '1W') - computed on SPY's weekly candles (the source is the security's permanent id), read at the chart's; '~s/1W' = this series at
    weekly candles; '~sQQQ' = QQQ at the chart's size; '~sSPY/1h' = SPY's hours (2026-10-07: 4h, 2h, 1h, 15m, 5m, 1m - the chart's
    sizes). No source -> (spec, None, None). A RATIO (2026-10-20), at any depth: each side its own source - the base is the bare line, by its structure; the security is the sides' when
    they all read one, None when they differ (the engine reads each side where it lives: securities); every side reads one candle size, or the line is refused. The tags inside a
    machine's parentheses are the line's (a universe's or a group's fact keeps its own)."""
    spec = _named(spec)
    n = _parse(spec)
    if n.sep is not None:
        bases, tks, sizes = [], [], []
        for part in (n.a, n.b):
            m_ = _OPERAND.match(part)
            base_, tk_, res_ = split_source(m_.group(1))
            bases.append(base_ + ((":" + m_.group(2)) if m_.group(2) else ""))
            tks.append(tk_)
            sizes.append(res_)
        if sizes[0] != sizes[1]:
            raise ValueError("every side of a ratio reads one candle size: %s reads %s, %s reads %s" % (spoken(n.a), XT.words(sizes[0]) if sizes[0] else "the chart's", spoken(n.b), XT.words(sizes[1]) if sizes[1] else "the chart's"))
        return join_ratio([], bases[0], bases[1], n.sep) + "~d" * n.nd, (tks[0] if tks[0] == tks[1] else None), sizes[0]   # the spec's own separator: a distance stays a distance (2026-10-21)
    if _over(n):
        m_ = _OPERAND.match(n.inner)
        base_, tk_, res_ = split_source(m_.group(1))
        if tk_ or res_ or securities(m_.group(1)) != {None}:
            if n.tk or n.size:
                raise ValueError("%s takes the candles of the line it is of, %s: a line over another names no candles or security of its own, and this one names %s after it" % (
                    spoken(n.head), spoken(m_.group(1)), " ".join(x for x in (n.tk, XT.words(n.size) if n.size else None) if x)))   # AN INDICATOR ON AN INDICATOR TAKES ITS SOURCE'S CANDLES
            return n.head + "(" + base_ + ((":" + m_.group(2)) if m_.group(2) else "") + ")" + "~d" * n.nd, tk_, res_
    if not (n.tk or n.size):
        return spec, None, None
    return n.rest, n.tk, n.size


def securities(spec):
    """THE SECURITIES A LINE READS, by its structure: {None} this series alone; a security's id; two or more when its sides live apart (a ratio of two sources) - what split_source's one
    security cannot say."""
    n = _parse(_named(spec))
    if n.sep is not None:
        return securities(_OPERAND.match(n.a).group(1)) | securities(_OPERAND.match(n.b).group(1))
    if _over(n) and n.tk is None:
        return securities(_OPERAND.match(n.inner).group(1))
    return {n.tk}


def bars_read(spec):
    """THE MACHINES IN A LINE THAT READ WHOLE CANDLES (a high, a low, a volume), anywhere in it - a side of a ratio, the line under a machine, the line itself; empty when it reads closes alone. By its
    structure: what the line under a machine reads is what the machine reads. Its source aside. A universe's or a group's fact is a line of its own: it reads no candle of the series it is read on."""
    if universe_line(spec) is not None:
        return set()
    n = _parse(_named(spec))
    if n.sep is not None:
        return bars_read(_OPERAND.match(n.a).group(1)) | bars_read(_OPERAND.match(n.b).group(1))
    if _over(n) or (n.inner is not None and (spec_name(n.head) == EACH or (spec_name(n.head) in MEMBER_PLACES and "~" not in n.head))):   # a place among the group on view reads what its line reads
        return bars_read(_OPERAND.match(n.inner).group(1))
    core = split_deriv(n.rest)[0]
    if spec_name(core) in MEMBER_LEAVES:
        return set()                                              # the others' average is a level of the group's: it reads no candle of the series
    return {spec_name(core)} if machine(core)[1] == "bar" else set()


def reads_bars(spec):
    """Does the line read whole candles anywhere in it (bars_read), or its closes alone?"""
    return bool(bars_read(spec))


LINE_REACH = {                                         # A LINE'S REACH IS THE MACHINE'S OWN FACT (2026-11-04, foundation of THREE SECONDS and of every kept table): how many of the series' own candles, the last its own, the value at a candle can depend on, from its numbers - candles with a value, a close and a volume, each a step to every machine of the line (Over: a slot with none is no step, so a reader reads back to the slot holding that many, past any slot without one; on a series with no such slot, as many slots). A machine not here keeps something from all its past (an EMA, a Wilder average, a running median), carries a value across a gap (a WMA), or counts only the candles it saw, so its window is no count of slots (range %, $ volume): its value is its whole history's. The rig in _selftest steps every entry against that whole history on series with gaps, and shows it catches a false one
    "ln": lambda ps: 1, "othersgeo": lambda ps: 1, "close": lambda ps: 1, "open": lambda ps: 1, "high": lambda ps: 1, "low": lambda ps: 1, "volume": lambda ps: 1, "dollars": lambda ps: 1, "flow": lambda ps: 1, "ibs": lambda ps: 1,
    "sma": lambda ps: int(ps[0]), "sum": lambda ps: int(ps[0]), "cmf": lambda ps: int(ps[0]), "ret": lambda ps: int(ps[0]) + 1, "lag": lambda ps: int(ps[0]) + 1, "std": lambda ps: int(ps[0]),
}


def reach(spec):
    """THE CANDLES A LINE CAN REACH, by its structure, or None when its value is its whole history's: its machine's (LINE_REACH: candles with a close and a volume, read back past any slot without one); a machine over a line the two together less the candle they share
    (SMA 5 of a return over 21: 26 slots - each of its five values reaches 22); a ratio or a distance the larger side; a change one more, each. A line that reads another source, a universe's or a
    group's fact, a column of several: its own reader's, None here. What every reader of a line at one candle asks instead of walking the whole history: facts.at, and a kept table continued past its reach."""
    if not isinstance(spec, str):
        return None
    n = _parse(_named(spec))
    if n.tk or n.size:
        return None
    if n.sep is not None:
        sides = [_OPERAND.match(x) for x in (n.a, n.b)]
        got = [None if m_.group(2) else reach(m_.group(1)) for m_ in sides]
        return None if None in got else max(got) + n.nd
    m_ = _SPEC.match(n.head or "")
    own = LINE_REACH.get(m_.group(1)) if m_ else None
    if own is None:
        return None
    r = own([(float(x) if "." in x else int(x)) for x in (m_.group(2) or "").split(",") if x])
    if n.inner is not None:
        inner = _OPERAND.match(n.inner)
        below = None if inner.group(2) else reach(inner.group(1))
        if below is None:
            return None
        r += below - 1
    return r + n.nd


def _same_words(head):
    """A term's head in words: a universe's or a group's fact by what it is; a machine by its name and its numbers; a candle's part by its word; a strategy by what it is."""
    if head.startswith("rule:"):
        return "this rule"
    fact = re.match(r"^(rank|placed|grank|breadth|group|gvalue|othersgeo|groupgeo)(?::([0-9]+))?~([ugl])([a-z0-9]*)", head)
    if fact:
        name, n, how, kind = fact.groups()
        among = {"u": dq.UNIVERSE_WORDS.get(kind, kind), "g": "its group", "l": "the lifelong clusters"}[how]
        return {"rank": "rank in %s" % among, "placed": "how many are ranked in %s" % among, "grank": "its group's rank among %s" % among, "breadth": "breadth %s of %s" % (n or "", among), "group": "%s's line" % among, "gvalue": "%s's value" % among,
                "othersgeo": "the geometric average of the others of %s" % among, "groupgeo": "the geometric average of %s" % among}[name]
    if head in MEMBER_LEAVES:
        return MEMBER_LEAVES[head]
    if head in MEMBER_PLACES:
        return MEMBER_PLACES[head]
    leaf = re.match(r"^([a-z][a-z0-9]*):([0-9.,]+)(?::([a-z]+))?$", head.split("~")[0])
    if leaf:
        w, nums = WORDS.get(leaf.group(1), leaf.group(1)), leaf.group(2).replace(",", ", ")   # a machine by its words (every machine has them); a name the language does not know, as it was written
        said = w.replace(" n ", " " + nums + " ") if " n " in w else w + " " + nums   # a machine with numbers: its words with its numbers ('return 1', 'spread over 21 candles', 'SMA 20'), never its key
        return said + (" " + leaf.group(3) if leaf.group(3) else "")
    bare = head.split("~")[0]
    return WORDS.get(bare, bare.replace(":", " "))   # a part of the candle or a machine taking no number: its words (WORDS), never its key


def spoken(spec):
    """A LINE IN WORDS, by its structure (2026-11-04: a refusal printed the raw spec): what a refusal says of a line, never its spec. A line equal to a saved line's
    definition wears that line's words ('net flow 21'); a machine its name and numbers, over the line it reads; a ratio its two sides; a source says where it lives. A line that cannot be
    read is 'this line'."""
    try:
        s = _named(spec)
        base, tk, res = split_source(s)
        if securities(s) in ({None}, {tk}):
            where = (tk.split("@")[0] + "'s " if tk else "")
            at = " at " + XT.words(res) + " candles" if res else ""
            core, nd = split_deriv(base)
            body = None if _sl.words_of(core) else _each_body(core, _bare_words)   # a line read for each member: the each's words around the whole line
            return EACH_WORDS % ("change of " * nd + where + body + at) if body is not None else "change of " * nd + where + _bare_words(core) + at
        n = _parse(s)
        if n.sep is not None:
            return "change of " * n.nd + "(%s %s %s)" % (spoken(n.a), "/" if n.sep == RATIO_SEP else "% above", spoken(n.b))
        if spec_name(n.head) == EACH:
            return EACH_WORDS % spoken(n.inner)
        return _over_each(n.head, n.nd, n.inner, " of ", spoken) or "change of " * n.nd + _same_words(n.head) + " of " + spoken(n.inner)
    except ValueError:
        return "this line"


def made_of(spec):
    """WHAT A LINE IS MADE OF, in words (A PRESET SHOWS ITS WORDS): its structure one level down - the line's own saved name never stands for
    itself, its parts may wear theirs. 'each(close~/~othersgeo)' -> 'for each member: (close / the geometric average of the others)'."""
    try:
        s = _named(spec)
        n = _parse(split_source(s)[0])
        if n.sep is not None:
            return "change of " * n.nd + "(%s %s %s)" % (spoken(n.a), "/" if n.sep == RATIO_SEP else "% above", spoken(n.b))
        if n.inner is not None and spec_name(n.head) == EACH:
            return EACH_WORDS % spoken(n.inner)
        if n.inner is not None:
            return _over_each(n.head, n.nd, n.inner, " of ", spoken) or "change of " * n.nd + _same_words(n.head) + " of " + spoken(n.inner)
        return "change of " * n.nd + _same_words(n.head)
    except ValueError:
        return "this line"


def _bare_words(core):
    """A line with no source, in words."""
    known = _sl.words_of(core)
    if known:
        return known
    n = _parse(core)
    if n.sep is not None:
        return "change of " * n.nd + "(%s %s %s)" % (_bare_words(n.a), "/" if n.sep == RATIO_SEP else "% above", _bare_words(n.b))
    if n.inner is not None and spec_name(n.head) == EACH:
        return EACH_WORDS % _bare_words(n.inner)
    if n.inner is not None:
        by = " by " if spec_name(n.head) in FACT_HEADS else " of "
        return _over_each(n.head, n.nd, n.inner, by, _bare_words) or "change of " * n.nd + _same_words(n.head) + by + _bare_words(_OPERAND.match(n.inner).group(1))
    return "change of " * n.nd + _same_words(n.head)


def _over_each(head, nd, inner, by, words):
    """A LINE OVER A LINE FOR EACH MEMBER IS THAT LINE OF EACH MEMBER'S, IN WORDS: 'for each member: SMA 20 of close' - the each's words
    (EACH_WORDS) around the whole line, never glued after a machine's words; None when the line it reads is no each."""
    body = _each_body(inner, words)
    return None if body is None else EACH_WORDS % ("change of " * nd + _same_words(head) + by + body)


def _each_body(operand, words):
    """The words of a line read for each member, inside the each's own words, at any depth of machines over it: 'SMA 3 of close' for
    sma:3(each(close)), 'close' for each(close); None when no each is under it."""
    m = _OPERAND.match(operand.strip())
    if m is None or m.group(2):
        return None
    try:
        n = _parse(m.group(1))
    except ValueError:
        return None
    if n.sep is not None or n.inner is None:
        return None
    if spec_name(n.head) == EACH:
        return None if (n.nd or _sl.words_of(m.group(1))) else words(n.inner)   # a saved line for each member is said by its own name: 'SMA 20 of each member ÷ the others'
    if _sl.words_of(m.group(1)):
        return None
    body = _each_body(n.inner, words)
    return None if body is None else "change of " * n.nd + _same_words(n.head) + (" by " if spec_name(n.head) in FACT_HEADS else " of ") + body


POLY_COLS = (":zig", ":tail")                     # the swings' lines from turn to turn: drawn as straight legs between their corners (_polyline)


def _polyline(arr, first, K, n):
    """A source's line from corner to corner (the swings' zigzag and its unconfirmed leg) on the chart's n candles (2026-10-08:
    the weekly swings came out as a staircase on a daily chart - every line from a larger candle is held flat until its next candle
    completes, which is right for a value like a weekly average and wrong for a drawing of straight legs): straight between its corners -
    where the line starts, ends or turns - each corner on the chart candle at which its source candle completed (first[j], where the
    turn's mark lands); a leg that began before the chart starts at the chart's first candle with the value it had there (arr[K[0]]);
    nothing past the last completed source candle. Pure."""
    m = len(arr)
    known = lambda j: 0 <= j < m and arr[j] is not None
    turns = lambda j: abs((arr[j] - arr[j - 1]) - (arr[j + 1] - arr[j])) > 1e-9 * max(1.0, abs(arr[j]))
    corners = [j for j in range(m) if known(j) and (not known(j - 1) or not known(j + 1) or turns(j))]
    k0 = K[0] if n and K[0] is not None else None
    pts = [(k0, 0)] if k0 is not None and known(k0) else []    # (source index, chart index)
    pts += [(j, first[j]) for j in corners if (k0 is None or j > k0) and j in first]
    out = [None] * n
    for (j1, x1), (j2, x2) in zip(pts, pts[1:]):
        if not all(known(j) for j in range(j1, j2 + 1)):
            continue                                              # a gap in the source line: no leg across it
        v1, v2 = arr[j1], arr[j2]
        if x2 == x1:
            out[x2] = v2
            continue
        for x in range(x1, x2 + 1):
            out[x] = v1 + (v2 - v1) * (x - x1) / (x2 - x1)
    if len(pts) == 1:
        out[pts[0][1]] = arr[pts[0][0]]
    return out


def _place_on(sub, base, spec_in, K, n, before=-1):
    """A source's outputs for `base` placed on the chart's n candles (pure): K = candles.known_index - each chart candle carries what
    the source had completed by its end; a mark, a line or a box lands on the chart candle at which its source candle completed. What
    completed before the chart began (source index <= `before`, candles.known_before) is not on the chart: its marks are left out, a box
    that began there is cut at the chart's first candle, one that ended there is left out."""
    first, nxt = {}, 0
    for i, k in enumerate(K):
        while k is not None and nxt <= k:
            first[nxt] = i
            nxt += 1
    at = lambda t: None if t <= before else first.get(t)
    out = {"cols": {}, "marks": {}, "vlines": {}, "rects": {}, "ghosts": {}}
    for key, arr in (sub.get("cols") or {}).items():
        if key == base or key.startswith(base + ":"):
            out["cols"][spec_in + key[len(base):]] = (_polyline(arr, first, K, n) if key[len(base):] in POLY_COLS
                                                      else [arr[K[i]] if K[i] is not None and K[i] < len(arr) else None for i in range(n)])
    for kind in ("marks", "vlines"):
        lst = (sub.get(kind) or {}).get(base)
        if lst is not None:
            out[kind][spec_in] = [dict(m, t=at(int(m["t"]))) for m in lst if at(int(m["t"])) is not None]
    for kind in ("rects", "ghosts"):
        lst = (sub.get(kind) or {}).get(base)
        if lst is not None:
            out[kind][spec_in] = [dict(x, a=(at(x["a"]) if x["a"] > before else 0), b=at(x["b"])) for x in lst if at(x["b"]) is not None and (x["a"] > before or n)]
    return out


def _ratio_of_sources(sides, outers, dist=False):
    """THE RATIO OF TWO SOURCES AT ITS OWN CANDLES (pure; the engine's own rule, rule_strategy.Sourced.advance): `sides` = two {candle
    end: value}; the ratio at the ends both have (a candle one side never had - it did not trade - is no ratio), each indicator of it
    stepped over its values (over), in order (inside out). -> (ends, values)."""
    ends = sorted(set(sides[0]) & set(sides[1]))
    col = _ratio_cols([sides[0][e] for e in ends], [sides[1][e] for e in ends], dist)
    return ends, over(outers, col)


def _ratio_on_source(spec_in, rt, s_res, cands, ticker, group, t1, i1, own):
    """The ratio at its own candles (_ratio_at_ends), placed on the chart's candles by the one rule (candles.known_index)."""
    ends, col = _ratio_at_ends(spec_in, rt, s_res, cands, ticker, group, t1, i1, own)
    K = _c.known_index([{"tEnd": e} for e in ends], cands)
    return [col[k] if k is not None else None for k in K]


def _ratio_at_ends(spec_in, rt, s_res, cands, ticker, group, t1, i1, own):
    """A RATIO WHOSE SIDES READ ONE CANDLE SIZE (2026-10-24: an indicator's own candle size is set from its source - the SMA
    of XLE/QQQ at 1-day candles is a 1-day line on any chart): each side computed on its own series at that size (from its first candle
    to the chart's end), the ratio and the indicators of it at those candles (_ratio_of_sources - the engine's rule) - never divided or averaged over the chart's own candles.
    -> (its candles' ends, its values)."""
    eth = "0"
    outers = outers_of(reversed(rt[0]))
    sides = []
    for part in rt[1:]:
        m_ = _OPERAND.match(part)
        rt_ = split_ratio(m_.group(1))
        if rt_ is not None:                                       # a side that is a ratio of its own, at any depth: read where its own sides live, by this rule
            ends_, col_ = _ratio_at_ends(m_.group(1), rt_, s_res, cands, ticker, group, t1, i1, own)
            sides.append(dict(zip(ends_, col_)))
            continue
        base_, tk_, _r = split_source(m_.group(1))
        src = {"ticker": tk_, "group": None, "own": None} if tk_ else {"ticker": ticker, "group": group, "own": own}
        scands = series_candles(src["ticker"], src["group"], s_res, None, t1, eth, src["own"])
        K = _c.known_index(scands, cands)
        sub = indicators([base_], ticker=src["ticker"], group=src["group"], res=s_res, t0=None, t1=t1, eth=eth, i0=None,
                         i1=(K[int(i1)] if i1 is not None and 0 <= int(i1) < len(K) else None), own=src["own"])
        err_ = ((sub.get("meta") or {}).get(base_) or {}).get("error")
        if err_:
            raise ValueError(err_)
        key_ = base_ + ((":" + m_.group(2)) if m_.group(2) else "")
        if key_ not in sub["cols"]:
            raise ValueError("a ratio reads one column: %s gives %s" % (spoken(part), sorted(sub["cols"])))
        sides.append({c["tEnd"]: v for c, v in zip(scands, sub["cols"][key_])})
    return _ratio_of_sources(sides, outers, ratio_sep(spec_in) == DIST_SEP)


def _read_on_source(spec_in, base, s_tk, s_res, cands, ticker, group, res, t0, t1, eth, i0, i1, own):
    """`base` computed on its source - another ticker (at the chart's candle size, or a set one), or this series at a set size - and
    placed on the chart's candles (candles.known_index, _place_on). A strategy, a ratio and the tape's window shapes read the chart's
    own series."""
    name = parse_spec(split_deriv(base)[0])[0] if not base.startswith("rule:") else None
    if name is None or _rd.is_name(name) or name in WINDOW_FN or name in EVENT_FN:
        raise ValueError("%s reads the chart's own series at the chart's candles" % spoken(base))
    s_res_ = s_res or res
    eth = "0"
    src = {"ticker": s_tk, "group": None, "own": None} if s_tk else {"ticker": ticker, "group": group, "own": own}
    sa, sb = None, t1
    scands = series_candles(src["ticker"], src["group"], s_res_, sa, sb, eth, src["own"])
    K = _c.known_index(scands, cands)
    pick = lambda i: (K[int(i)] if 0 <= int(i) < len(K) else None) if i is not None else None
    sub = indicators([base], ticker=src["ticker"], group=src["group"], res=s_res_, t0=sa, t1=sb, eth=eth, i0=pick(i0), i1=pick(i1), own=src["own"])
    sm = (sub.get("meta") or {}).get(base) or {}
    if sm.get("error"):
        raise ValueError(sm["error"])
    out = _place_on(sub, base, spec_in, K, len(cands), _c.known_before(scands, cands))
    out["meta"] = dict(sm, source={"ticker": s_tk, "res": s_res})
    return out


def _strategy_on_source(base, s_tk, s_res, cands, ticker, group, res, t0, t1, eth, i1):
    """A SWING STRATEGY ON ITS SOURCE (2026-10-06: the weekly swing turn on QQQ / SPY for reading the market): run on another
    ticker's candles, or deciding at a set candle size, and drawn on the chart's candles by its fills' real sessions (engine_chart: its
    position held between its decisions; a trade's path its own prices) - the buy / sell rules too (2026-10-06), at a session or longer
    or intraday (2026-10-07)."""
    import engine_chart as _ec
    pspec, cost_model = split_costs(base)
    book_ = False
    if pspec.startswith("rule:"):                                # the buy / sell rules (2026-10-06): on another ticker like a swing strategy - never at a candle size of their own (2026-10-07: they decide at their words')
        import rule_strategy as _rs
        if s_res:
            raise ValueError(_rs.NO_RULE_SIZE)
        rule_, execution_ = _ec.split_rule(pspec, res)
        what = ("rule", rule_)
        book_ = bool(rule_.get("universe"))                      # THE BOOK'S TRADES ON THIS CHART (2026-11-03): a strategy over a universe is one book - a chart shows the trades it took on its subject
        run = (lambda tk, **kw: _ec.chart_book(*_ec.book_subject(tk, None), pspec, execution_, cands, res, i1, **kw)) if book_ else (lambda tk, **kw: _ec.chart_rule(tk, rule_, execution_, cands, res, i1, **kw))
    else:
        pspec, execution_ = _ec.split_execution(pspec)
        if execution_ is None:
            raise ValueError("a strategy states its entry, exits, stop and unclear minute: %r has none" % base)
        name, ps = parse_spec(pspec)
        what = ("swing", name, tuple(ps))
        run = lambda tk, **kw: _ec.chart(tk, name, ps, execution_, cands, res, i1, run_res=s_res, **kw)
    if s_tk:
        scands = series_candles(s_tk, None, res, None, t1, eth, None)
        cl = [scands[k]["c"] if k is not None else None for k in _c.known_index(scands, cands)]   # its own closes on the chart's candles
        r = run(s_tk, cl=cl)
    elif group is not None:
        if cost_model is not None:
            raise ValueError("a cluster's trading costs are not figured yet: take the costs off this strategy")
        r = _ec.chart_book(*_ec.book_subject(None, group), pspec, execution_, cands, res, i1) if book_ else _ec.chart_basket(group, what, execution_, cands, res, i1, run_res=s_res)
    else:
        r = run(ticker)
    if cost_model is not None:
        import costs as _costs
        r = dict(r, rects=_costs.net_rects(r["rects"], cost_model))
    r["meta"] = dict(r["meta"], source={"ticker": s_tk, "res": s_res})
    return r


def lineage_place(spec, recipe, avg, starts_ns):
    """A LIFELONG CLUSTER'S PLACE AMONG ITS CLUSTERING'S by the line inside rank~l(line), under the averaging, at the candles beginning at
    `starts_ns` (the clustering's own candles: the place of the candle holding each start) - the outer machines stepped over it; refused by
    name for a group that is no lifelong cluster."""
    import lineage as _ln
    import selection as _sel
    r = _sel.check(recipe)
    if r["kind"] != "lineage":
        raise ValueError("a rank among the lifelong clusters belongs to a lifelong cluster: this group is a %s" % r["kind"])
    ul = universe_line(spec)
    if ul is None:
        raise ValueError("not a rank among the lifelong clusters: %r" % spec)
    outers, base = ul
    T = _ln.rank_table(_ln._grouping(r), avg, base[len(LINEAGE_RANK):-1])
    row = T["row"].get(r["id"])
    if row is None:
        raise ValueError("no lineage %s in its clustering's table" % r["id"])
    st = np.asarray(starts_ns, dtype=np.int64)
    k = np.searchsorted(T["starts"], st, side="right") - 1
    col = [None if (kk < 0 or T["rank"][row, kk] != T["rank"][row, kk]) else float(T["rank"][row, kk]) for kk in k.tolist()]
    return over(outers_of(reversed(outers)), col)


def _lineage_place(spec, group, cands):
    return lineage_place(spec, group["recipe"], group["avg"], [c_["t"] * 1_000_000 for c_ in cands])


def _facts_value(spec):
    """Is the spec a value line of the language (facts.value_spec: one number per candle - a machine drawing one line, a ratio, a rank),
    not a reader or a strategy."""
    import facts as _f
    return _f.value_spec(spec)


def indicators(specs, ticker=None, group=None, res="1D", t0=None, t1=None, eth="0", i0=None, i1=None, progress=None, own=None):
    """Compute `specs` for the SAME candles /candles returns for these arguments (same function, same
    inputs -> aligned by construction; `own` = the series' own-moves lens, forwarded to candles.candles so
    an indicator over an own chart is computed over the own closes). Returns {"n", "cols": {spec[:fan]:
    [values]}}. i0/i1: the client's visible bar range, for WINDOWED specs. THE CHART'S DOOR (2026-11-04): each spec is computed as what it
    resolves to, and answered under the words it was asked by: a saved line's name is read here once, a changed definition another line."""
    read, refused = {}, {}
    for s_ in specs:
        try:
            read[s_] = resolve(s_)
            split_source(read[s_])                               # its structure and its sizes read here, so what cannot be read is refused on its own chip, the chart's others drawn
            alone = _leaf_alone(read[s_])
            if alone:
                raise ValueError(NOT_ALONE % MEMBER_LEAVES[alone])
        except ValueError as ex_:
            read.pop(s_, None)
            refused[s_] = str(ex_)
    out = _lines_at(list(dict.fromkeys(read.values())), ticker, group, res, t0, t1, eth, i0, i1, progress, own)
    return _as_asked(out, read, refused)


_ANSWERS = ("cols", "marks", "vlines", "rects", "ghosts", "meta", "shades", "rays", "ribbon", "events", "stretches")


def _as_asked(out, read, refused):
    """The reply under the specs as asked: each spec's columns ('spec' or 'spec:column') and its marks, boxes and words under the name that asked
    for them - two names of one line each answered; a spec that could not be resolved says so on its own chip."""
    for asked, spec in read.items():
        if asked != spec:
            for kind in _ANSWERS:
                d = out[kind]
                for k in [k_ for k_ in d if k_ == spec or k_.startswith(spec + ":")]:
                    d[asked + k[len(spec):]] = d[k]
    for spec in set(read.values()) - set(read):
        for kind in _ANSWERS:
            d = out[kind]
            for k in [k_ for k_ in d if k_ == spec or k_.startswith(spec + ":")]:
                del d[k]
    for asked, said in refused.items():
        out["meta"][asked], out["marks"][asked], out["vlines"][asked], out["rects"][asked] = _said.refused(said), [], [], []
    return out


def _lines_at(specs, ticker, group, res, t0, t1, eth, i0, i1, progress, own):
    """indicators' work: every spec here has been resolved."""
    ds = dq._load()
    cands = series_candles(ticker, group, res, t0, t1, eth, own)
    hist = []                                                    # (full, off) once an indicator asks for it: the series from its first candle

    def history():
        if not hist:
            hist.append(_history(cands, ticker, group, res, t0, t1, eth, own))
        return hist[0]
    n_ = len(cands)
    win = lambda arr: list(arr[history()[1]:history()[1] + n_])   # a column of the whole history, on the candles asked
    cols, marks, vlines, rects, meta = {}, {}, {}, {}, {}
    ghosts = {}                                                  # a reader's WATCHED trades (sit out after a loss): followed, not taken - never mixed into rects
    shades, rays, ribbon, events, stretches = {}, {}, {}, {}, {}
    for k_spec, spec_in in enumerate(specs):
        _sw.tick(k_spec, len(specs))
        if is_each(spec_in) and split_source(spec_in)[1:] == (None, None):   # EACH (a line written for one name, made for every member): the group's layer under the spec that asked (group_line.each)
            if group is None:
                meta[spec_in] = _said.refused(NO_EACH)          # a name's chart: its words, at the pane that asked
                continue
            import group_line as GL
            try:
                if own:
                    raise ValueError("each member's line reads the members' own candles: an own-moves lens has none")
                inner_ = split_of(spec_in)[1]
                _layer(spec_in, GL.each(group["recipe"], group["avg"], res, inner_, t0, t1, eth), cols, meta)   # a source's reply carries the same under its own spec (_read_on_source)
                meta[spec_in]["change"] = read_by_change(inner_)  # its lines are levels read by their change: the page draws them from the view's left edge
            except ValueError as ex_:
                meta[spec_in] = _said.refused(str(ex_))
            continue
        if LINEAGE_RANK in spec_in and _parse(spec_in).sep is None:   # A LIFELONG CLUSTER'S PLACE AMONG ITS CLUSTERING'S (2026-11-02): its column of the rank table, at the chart's candles
            try:
                if group is None:
                    raise ValueError("a rank among the lifelong clusters belongs to a lifelong cluster: this chart is a security's")
                cols[spec_in] = _lineage_place(spec_in, group, cands)
            except (ValueError, KeyError) as ex_:
                meta[spec_in] = _said.refused(str(ex_))
            continue
        ul = universe_line(spec_in)
        if ul is not None:                                       # A UNIVERSE'S LINE (breadth, 2026-10-20): computed at its size from the universe's own matrix, an indicator of it stepped over its values, placed on the chart's candles
            try:
                import breadth as _br
                import rank as _rk
                _b0, _tk0, s_res0 = split_source(spec_in)
                sz = s_res0 or res
                if "~g" in ul[1]:                                     # A GROUP'S FACT (2026-10-23): read for a security - the tagged one, else this chart's (group_facts)
                    import group_facts as _gf
                    if not (_tk0 or ticker):
                        raise ValueError("a group's fact is read for a security: this chart has no security")
                    ucands = _gf.candles(ul[1], sz, _tk0 or ticker, None, t1, "0")
                elif _rk.is_spec(ul[1]):                              # A RANK (2026-10-21): the security's place among the universe's members - the tagged security's, else this chart's
                    if not (_tk0 or ticker):
                        raise ValueError("a rank is a security's standing in its universe: this chart has no security")
                    ucands = _rk.candles(ul[1], sz, _tk0 or ticker, None, t1, "0")
                else:
                    ucands = _br.candles(ul[1], sz, None, t1, "0")
                col_u = over(outers_of(reversed(ul[0])), [c_["c"] for c_ in ucands])   # the machines over the line stepped on its values (over): none before its first
                K = _c.known_index(ucands, cands)
                cols[spec_in] = [(col_u[K[i]] if (K[i] is not None and 0 <= K[i] < len(col_u)) else None) for i in range(len(cands))]
                meta[spec_in] = {"source": {"ticker": None, "res": s_res0}, "universe": ul[1]}
            except (ValueError, RuntimeError) as ex_:
                meta[spec_in] = _said.refused(str(ex_))
            continue
        if group is not None and split_source(spec_in)[1:] == (None, None) and _facts_value(spec_in):
            import rules as _rl
            try:
                how_ = _rl.group_take(spec_in)
                if how_ != "line":
                    import group_line as _gl
                    cols[spec_in] = _gl.of_members(group["recipe"], spec_in, res, [c_["t"] for c_ in cands], [c_["tEnd"] for c_ in cands], _c.parts_of_eth(eth)[0])
                    meta[spec_in] = {"group": how_}
                    continue
            except ValueError as ex_:
                meta[spec_in] = _said.refused(str(ex_))
                continue
        rt = split_ratio(spec_in)
        if rt is not None:
            try:
                _rb, _rtk, r_res = split_source(spec_in)         # both sides one candle size, or refused
                if r_res is not None:
                    cols[spec_in] = _ratio_on_source(spec_in, rt, r_res, cands, ticker, group, t1, i1, own)
                    continue
                sides = []
                off_ = history()[1]                              # A RATIO READS AS MUCH AS IT NEEDS: its sides from the series' first candle, its machines stepped over the whole - an SMA over it at the view's first candle is its whole history's, as a rule reads it (never warmed up at the view's edge)
                for part in rt[1:]:
                    m_ = _OPERAND.match(part)
                    key_ = m_.group(1) + ((":" + m_.group(2)) if m_.group(2) else "")
                    got = indicators([m_.group(1)], ticker=ticker, group=group, res=res, t0=None, t1=t1, eth=eth, i0=(None if i0 is None else int(i0) + off_), i1=(None if i1 is None else int(i1) + off_), own=own)
                    err_ = ((got.get("meta") or {}).get(m_.group(1)) or {}).get("error")
                    if err_:
                        raise ValueError(err_)
                    if key_ not in got["cols"]:
                        raise ValueError("a ratio reads one column: %s gives %s" % (spoken(part), sorted(got["cols"])))
                    sides.append(got["cols"][key_])
                col = over(outers_of(reversed(rt[0])), _ratio_cols(sides[0], sides[1], ratio_sep(spec_in) == DIST_SEP))   # a ratio, or a distance (2026-10-21), the machines over it on its values
                cols[spec_in] = win(col)
            except (ValueError, ZeroDivisionError) as ex_:
                meta[spec_in] = _said.refused(str(ex_))
            continue
        base_s, s_tk, s_res = split_source(spec_in)
        if base_s != spec_in:                                    # AN INDICATOR ON ANOTHER SOURCE (2026-10-06): computed there, read at the chart's candles
            if base_s.startswith("rule:") or _rd.is_name(base_s.split(":", 1)[0]):   # a strategy: run there, drawn on the chart's candles by its real fills
                import matcher as _mt
                import timeline as _tl
                try:
                    r = _strategy_on_source(base_s, s_tk, s_res, cands, ticker, group, res, t0, t1, eth, i1)
                except (ValueError, _tl.NoData, _mt.Halt) as ex_:
                    meta[spec_in], marks[spec_in], vlines[spec_in], rects[spec_in] = _said.refused(str(ex_)), [], [], []
                    continue
                for k, v in r["cols"].items():
                    cols[spec_in + ":" + k] = v
                marks[spec_in], vlines[spec_in], rects[spec_in], meta[spec_in] = r["marks"], r["vlines"], r["rects"], r["meta"]
                if r.get("stretches"):
                    stretches[spec_in] = r["stretches"]
                continue
            try:
                got = _read_on_source(spec_in, base_s, s_tk, s_res, cands, ticker, group, res, t0, t1, eth, i0, i1, own)
            except ValueError as ex_:
                meta[spec_in], marks[spec_in], vlines[spec_in], rects[spec_in] = _said.refused(str(ex_)), [], [], []
                continue
            cols.update(got["cols"])
            for dst, kind in ((marks, "marks"), (vlines, "vlines"), (rects, "rects"), (ghosts, "ghosts")):
                if spec_in in got[kind]:
                    dst[spec_in] = got[kind][spec_in]
            meta[spec_in] = got["meta"]
            continue
        if spec_in.startswith("rule:"):
            import engine_chart as _ec
            import matcher as _mt
            import rule_strategy as _rs_m
            import timeline as _tl
            try:
                if own:
                    raise ValueError("a strategy trades a security: an own-moves lens has no orders an engine can fill")
                rule_, ex_ = _ec.split_rule(spec_in, res)
                if rule_.get("universe"):                      # THE BOOK'S TRADES ON THIS CHART (2026-11-03): a strategy over a universe is one book - this chart shows the trades it took on its subject
                    r = _ec.chart_book(*_ec.book_subject(ticker, group), spec_in, ex_, cands, res, i1)
                elif group is not None and not _rs_m.member_specs(rule_):   # A CLUSTER (2026-10-06): its members bought and sold together (library/basket_strategy.py)
                    r = _ec.chart_basket(group, ("rule", rule_), ex_, cands, res, i1)
                else:                                          # a name's rule; a rule of the member, run for each member the group's chart shows
                    r = _ec.chart_rule(ticker, rule_, ex_, cands, res, i1, group=group, view=(t0, t1))
            except (ValueError, _tl.NoData, _mt.Halt) as ex2:
                meta[spec_in], marks[spec_in], vlines[spec_in], rects[spec_in] = _said.refused(str(ex2)), [], [], []
                continue
            except Exception as ex2:                            # anything else (a minute fetch that failed): said on this chip, the other chips unharmed
                meta[spec_in], marks[spec_in], vlines[spec_in], rects[spec_in] = _said.refused("%s: %s" % (type(ex2).__name__, ex2)), [], [], []
                continue
            for k, v in r["cols"].items():
                cols[spec_in + ":" + k] = v
            cost_ = split_costs(spec_in)[1]
            if cost_ is not None:                              # the boxes net of the chip's costs, as every other strategy's
                import costs as _costs
                r = dict(r, rects=_costs.net_rects(r["rects"], cost_))
            marks[spec_in], vlines[spec_in], rects[spec_in], meta[spec_in] = r["marks"], r["vlines"], r["rects"], r["meta"]
            if r.get("stretches"):
                stretches[spec_in] = r["stretches"]
            continue
        spec, nd = split_deriv(spec_in)                          # a ~d chain: compute the base, then difference nd times under the requested name
        pspec, cost_model = split_costs(spec)                    # a ~c suffix (2026-09-26): the strategy's cost model - the rectangles come out net; the key keeps the suffix
        if nd:
            base = indicators([spec], ticker=ticker, group=group, res=res, t0=t0, t1=t1, eth=eth, i0=i0, i1=i1, own=own)
            for k, arr in base["cols"].items():
                for _ in range(nd):
                    arr = _diff(arr)
                cols[spec_in + k[len(spec):]] = arr
            continue
        import engine_chart as _ec
        try:
            pspec, execution_ = _ec.split_execution(pspec)      # a ~x suffix (2026-10-01): the strategy's entry / exits / stop / unclear minute - part of what it is
        except ValueError as ex_:
            meta[spec], marks[spec], vlines[spec], rects[spec] = _said.refused(str(ex_)), [], [], []
            continue
        name, ps = parse_spec(pspec)
        if _rd.is_name(name):                                    # A SWING STRATEGY IS THE ENGINE'S RUN (library/engine_chart.py, step 3): one run per chart, cut at the visible end
            import matcher as _mt
            import timeline as _tl
            try:
                if own:
                    raise ValueError("a strategy trades a security: an own-moves lens has no orders an engine can fill")
                if execution_ is None:
                    raise ValueError("a strategy states its entry, exits, stop and unclear minute: %r has none" % spec)
                if group is not None:                          # A CLUSTER (2026-10-06): its members bought and sold together (library/basket_strategy.py)
                    if cost_model is not None:
                        raise ValueError("a cluster's trading costs are not figured yet: take the costs off this strategy")
                    r = _ec.chart_basket(group, ("swing", name, tuple(ps)), execution_, cands, res, i1)
                else:
                    r = _ec.chart(ticker, name, ps, execution_, cands, res, i1)
            except (ValueError, _tl.NoData, _mt.Halt) as ex_:
                meta[spec], marks[spec], vlines[spec], rects[spec] = _said.refused(str(ex_)), [], [], []
                continue
            except Exception as ex_:                            # anything else (a minute fetch that failed): said on this chip, the chart's other chips unharmed
                meta[spec], marks[spec], vlines[spec], rects[spec] = _said.refused("%s: %s" % (type(ex_).__name__, ex_)), [], [], []
                continue
            for k, v in r["cols"].items():
                cols[spec + ":" + k] = v
            rr = r["rects"]
            if cost_model is not None:
                import costs as _costs
                rr = _costs.net_rects(rr, cost_model)
            marks[spec], vlines[spec], rects[spec], meta[spec] = r["marks"], r["vlines"], rr, r["meta"]
            continue
        if name in SERIES_FN:                                    # whole-series indicators (the swing structure): several columns + marks/vlines/rects, bar unit
            if _sw.is_name(name) and _sw.parse(name)["basis"] == "vw" and (group is not None or own):   # THE VWAP INPUT reads a security's own trades
                meta[spec], marks[spec], vlines[spec], rects[spec] = _said.refused("the VWAP input reads a security's trades: a group average or an own-moves lens has none"), [], [], []
                continue
            full, off = history()
            r = _series_asof(SERIES_FN[name], name, ps, full, None if i1 is None else int(i1) + off)
            r = dict(r, marks=_shift(r["marks"], off, n_), vlines=_shift(r["vlines"], off, n_), rects=_shift(r["rects"], off, n_), ghosts=_shift(r.get("ghosts") or [], off, n_))
            for k, v in r["cols"].items():
                cols[spec + ":" + k] = win(v)
            rr = r["rects"]
            if cost_model is not None:
                import costs as _costs
                rr = _costs.net_rects(rr, cost_model)
            if group is not None and rr:
                rr = basket_rects(rr, cands, dq.member_closes(ds, group["tickers"], group["set"], group["floor"]))
            marks[spec], vlines[spec], rects[spec], meta[spec] = r["marks"], r["vlines"], rr, r["meta"]
            gg = r.get("ghosts") or []
            if gg:
                ghosts[spec] = basket_rects(gg, cands, dq.member_closes(ds, group["tickers"], group["set"], group["floor"])) if group is not None else gg
            continue
        if name == "members":                                    # THE MEMBERS' LINES ARE A LAYER (2026-10-30): a group's members' own lines in the line's units at these same candles (group_line.member_lines on the same arguments: aligned by construction); a security has none
            if group is not None:
                import group_line as GL
                _layer(spec, GL.member_lines(group["recipe"], group["avg"], res, t0, t1, eth), cols, meta)
            continue
        if name in EVENT_FN:                                     # earnings markers + EPS bars / macro lines landed on these candles
            events[spec] = EVENT_FN[name](name, ps, cands, ticker, group, res, eth)
            continue
        if name in WINDOW_FN:                                    # the tape overlays: shapes over the VISIBLE bars (the client names its range; the window is part of each definition)
            lo = max(0, int(i0)) if i0 is not None else 0
            hi = min(len(cands) - 1, int(i1)) if i1 is not None else len(cands) - 1
            r = WINDOW_FN[name](name, ps, cands, lo, hi)
            marks[spec], shades[spec], rays[spec], ribbon[spec], meta[spec] = r["marks"], r["shades"], r["rays"], r["ribbon"], r["meta"]
            continue
        _m_e, _k_e, outs, _bare_e = machine(spec)              # its outputs, by name (the spectrum's follow its own numbers)
        none_ = dict.fromkeys(outs)
        if name in BENCH_NEEDS:                                  # residual family: benchmark closes ride on the bars, aligned server-side
            k1, k2 = BENCH_NEEDS[name]
            b1 = bench_map(k1, ticker, group, res, None, t1, eth)
            b2 = bench_map(k2, ticker, group, res, None, t1, eth) if k2 else None
            vals = win(_runs(spec, _with_bench(history()[0], _key_of, b1, b2)))   # from the series' first candle
            for k in outs:
                cols[fact_text(spec, k)] = [v[k] for v in vals]
            continue
        if name in WINDOWED:
            lo = max(0, int(i0)) if i0 is not None else 0
            hi = min(len(cands) - 1, int(i1)) if i1 is not None else len(cands) - 1
            seg = _runs(spec, cands[lo:hi + 1]) if hi >= lo else []
            val = seg[-1] if seg else none_                       # the whole-window value (a running machine's last step)
            vals = [(val if lo <= i <= hi else none_) for i in range(len(cands))]
        elif name in NEEDS_FLOW:
            warm = int(ps[0]) if ps else 0
            hi = min(len(cands) - 1, int(i1)) if i1 is not None else len(cands) - 1
            lo = (int(i0) if i0 is not None else 0) - warm           # its warm-up: as many candles before the visible ones as it needs, from the whole history
            full, off = history()
            lo = max(-off, lo)
            seg = full[off + lo:off + hi + 1]
            if seg and group is None:                              # the money flow of exactly these candles, at any size: each its own minutes (cold minute months report progress)
                fl = _c.candles(ticker, res, seg[0]["t"] * 1_000_000, seg[-1]["tEnd"] * 1_000_000, eth, flow=True, progress=progress, own=own)
                by = {c["t"]: c for c in fl}
                seg = [dict(c, mfv=(by.get(c["t"]) or {}).get("mfv"), lit=(by.get(c["t"]) or {}).get("lit"), offExchFrac=(by.get(c["t"]) or {}).get("offExchFrac")) for c in seg]
            if name == "offex":                                   # a macro-event day is never "elevated": the mechanical closing auction, not accumulation
                import events as _ev
                ms = [e["at"] for e in _ev.macro_lines(full)]           # the macro events' moments over the stretch read, warm-up included
                seg = [dict(c, macroDay=any(c["t"] <= m < c["tEnd"] for m in ms)) for c in seg]   # a candle holding one
            vals = [none_] * len(cands)
            for i, v in zip(range(lo, hi + 1), _runs(spec, seg)):
                if i >= 0:
                    vals[i] = v
        else:
            vals = _kept_values(spec, ticker, res, eth, cands) if (group is None and own is None) else win(_runs(spec, history()[0]))   # from the series' first candle: its value the whole history's - a security's kept
        for k in outs:
            cols[fact_text(spec, k)] = [v[k] for v in vals]
        if lines_named(name):                                    # outputs that are a function of its parameters: the server's to name, under its spec, in their order; each column that spec and the line's name
            meta[spec] = {"lines": list(outs)}
    if ticker is not None and group is None:                     # A LINE AGAINST ITS GROUP SAYS THE GROUP IT READ: at each candle, the names of each group fact it reads there (group_facts.read_by), served with the line
        import group_facts as _gf
        ats = [_c.through(c_) for c_ in cands]
        for spec_in in specs:
            if (meta.get(spec_in) or {}).get("error"):
                continue
            try:
                bases = _gf.bases_in(spec_in)
                if bases:
                    _b, tk_, sz_ = split_source(spec_in)
                    read = {b_: [dict(r_, t=cands[r_["i"]]["t"]) for r_ in _gf.read_by(b_, sz_ or res, tk_ or ticker, ats)] for b_ in bases}
                    meta[spec_in] = dict(meta.get(spec_in) or {}, read=read)
            except ValueError as ex_:
                meta[spec_in] = _said.refused(str(ex_))
    return {"n": len(cands), "cols": cols, "marks": marks, "vlines": vlines, "rects": rects, "ghosts": ghosts, "meta": meta, "shades": shades, "rays": rays, "ribbon": ribbon, "events": events, "stretches": stretches}


def _layer(spec, got, cols, meta):
    """A GROUP'S LAYER UNDER THE SPEC THAT ASKED (the members' lines, each member over the others): its names in the group's order and the
    words of whoever held a name out of force (meta[spec]: members, held); per name its line (spec:id), whether it is in force at each candle
    (spec:id:in - 1, 0, None where it has no value) and, out of force, the index of those words (spec:id:by) - the group's one membership
    (group_line.in_force), so both panes draw a name solid and dotted over the same candles, and decide nothing."""
    meta[spec] = {"members": [str(mid) for mid in got["members"]], "held": list(got["held"])}
    for mid, arr, fin, fby in zip(got["members"], got["m"], got["in"], got["by"]):
        cols[spec + ":" + str(mid)] = arr
        cols[spec + ":" + str(mid) + ":in"] = fin
        cols[spec + ":" + str(mid) + ":by"] = fby


def _raises(fn):
    try:
        fn()
    except Exception:
        return True
    return False


def _raises_as(fn, kind):
    try:
        fn()
    except Exception as e:
        return isinstance(e, kind)
    return False


def _selftest():
    """Rigged cases with answers known by construction (no dataset): the machines' hand values,
    warm-ups and null-gaps; the day-unit LANDING on 1W (value as of the candle's last session) and on
    5m (state through the last completed session + the day's PARTIAL session, running high/low; never
    the day's final close). Run: python indicators.py"""
    import datetime as dt
    fails = []
    def chk(name, cond, note=""):
        fails.append(name) if not cond else None
        print(("PASS " if cond else "FAIL "), name, note)
    def bars(closes): return [{"c": c, "h": c, "l": c, "o": c} for c in closes]
    v = _run("ema:3", bars([5, 5, 5, 5, 5]));            chk("EMA null until p values, then the SMA seed", v[:2] == [None, None] and v[2] == 5 and v[4] == 5)
    wcols = {"start": [1, 2, 3, 4], "o": [np.nan, 8.0, 9.0, 14.0], "c": [np.nan, 10.0, 12.0, 15.0]}
    chk("THE WINDOW'S GAIN FROM THE COLUMNS: the first priced candle's open 8 to the last priced close 15 (+87.5 %); the window [2, 4) cuts it to 8 -> 12 (+50 %); nothing priced = none; an open of zero = none",
        abs(window_gain_cols(wcols) - (15 / 8 - 1)) < 1e-12 and abs(window_gain_cols(wcols, 2, 4) - 0.5) < 1e-12 and window_gain_cols({"start": [1], "o": [np.nan], "c": [np.nan]}) is None
        and window_gain_cols({"start": [1, 2], "o": [0.0, np.nan], "c": [1.0, 2.0]}) is None, str(window_gain_cols(wcols)))
    chk("THE WINDOW'S GAIN OF A LINE: columns without opens (a group's levels 100, 104, 110) gain from the first level - +10 %; a first level of zero = none",
        abs(window_gain_cols({"start": [1, 2, 3], "o": [np.nan] * 3, "c": [100.0, 104.0, 110.0]}) - 0.10) < 1e-12 and window_gain_cols({"start": [1, 2], "o": [np.nan, np.nan], "c": [0.0, 2.0]}) is None,
        str(window_gain_cols({"start": [1, 2], "o": [np.nan, np.nan], "c": [100.0, 110.0]})))
    rk = ranked([{"ex": 0.1}, {"ex": None}, {"ex": 0.3}, {"ex": -0.2}, {"ex": 0.1}])
    chk("THE ORDER BY EXCESS (ranked): highest first, none last, equals in the order asked - 2, 0, 4, 3, 1", rk == [2, 0, 4, 3, 1], str(rk))
    # THE RATIO OF TWO SOURCES AT ITS OWN CANDLES (2026-10-24), by hand: A's candles end at 1, 2, 3, 4 (10, 20, 30, 40), B's at 1, 2, 3, 5
    # (5, 5, 10, 10) - the ratio at the ends both have, 1..3: 2, 4, 3 (A's 4 and B's 5 are no ratio); SMA 2 of it, once per ratio: -, 3, 3.5;
    # on a chart whose candles end at 0, 2, 4, 6: nothing by 0, 3 by 2, 3.5 by 4 and by 6 (the last ratio ended by each candle's end)
    rs_ends, rs_col = _ratio_of_sources([{1: 10.0, 2: 20.0, 3: 30.0, 4: 40.0}, {1: 5.0, 2: 5.0, 3: 10.0, 5: 10.0}], [line_machine("sma:2")[0::2]])
    rs_K = _c.known_index([{"tEnd": e} for e in rs_ends], [{"tEnd": e} for e in (0, 2, 4, 6)])
    rs_chart = [rs_col[k] if k is not None else None for k in rs_K]
    rs_dist = _ratio_of_sources([{1: 10.0, 2: 20.0, 3: 30.0}, {1: 5.0, 2: 5.0, 3: 10.0}], [], True)[1]
    chk("THE RATIO OF TWO SOURCES AT ITS OWN CANDLES: at the ends both have (1, 2, 3 - A's 4 and B's 5 dropped), 2 / 4 / 3; SMA 2 once per ratio -, 3, 3.5; "
        "on the chart's candles (ending 0, 2, 4, 6) none, 3, 3.5, 3.5; the distance form 1, 3, 2",
        rs_ends == [1, 2, 3] and rs_col == [None, 3.0, 3.5] and rs_chart == [None, 3.0, 3.5, 3.5] and rs_dist == [1.0, 3.0, 2.0], str((rs_ends, rs_col, rs_chart, rs_dist)))
    gA, gS = window_gain_cols({"start": [1, 2], "o": [10.0, 10.0], "c": [10.0, 11.0]}), window_gain_cols({"start": [1, 2], "o": [100.0, 100.0], "c": [100.0, 105.0]})
    chk("THE BENCHMARK'S GAIN IS ONE FIGURE FOR THE WINDOW: a series +10 % and SPY +5 % over the window - the excess their difference, +5 points; empty columns = none",
        abs(gA - 0.1) < 1e-12 and abs(gS - 0.05) < 1e-12 and abs((gA - gS) - 0.05) < 1e-12 and window_gain_cols({"start": [], "o": [], "c": []}) is None, str((gA, gS)))
    v = _run("ema:2", bars([1, 3, 5]));                  chk("EMA hand value (seed 2, then 4.0)", v[1] == 2 and abs(v[2] - 4.0) < 1e-12, str(v))
    v = _run("ema:2", bars([1, 3, None, 5]));            chk("EMA: a candle with no value is no step - none there, nothing carried; the next value steps on the last (2, then 5 x 2/3 + 2 / 3)", v == [None, 2, None, 4], str(v))
    late_ = [None] * 4 + [1.0, 2.0, 3.0, 4.0, None, 5.0, 6.0]
    got_ = {s_: over(outers_of([s_]), late_) for s_ in ("sma:3", "sum:3", "std:3", "ret:2", "lag:2", "wma:3", "boll:3,2:mid", "rsi:2", "kalman:3")}
    chk("ONE STEPPING OF A MACHINE OVER A LINE (over, Over): over a line that begins late and has a hole, a window of 3 is 3 VALUES - an SMA 3 has none until the third value, then the mean of the last three values, the hole passed over (none there, nothing carried); every windowed machine the same: none before its window of values, none at the hole. Red where a machine counts an empty candle as a step",
        got_["sma:3"] == [None] * 6 + [2.0, 3.0, None, 4.0, 5.0] and got_["sum:3"] == [None] * 6 + [6.0, 9.0, None, 12.0, 15.0] and got_["ret:2"] == [None] * 6 + [2.0, 1.0, None, 5.0 / 3.0 - 1.0, 0.5]
        and got_["lag:2"] == [None] * 6 + [1.0, 2.0, None, 3.0, 4.0] and got_["std:3"][6] is not None and got_["std:3"][5] is None and all(v_ is None for k_, c_ in got_.items() for v_ in (c_[:4] + [c_[8]])), got_)
    # N CANDLES ARE N CANDLES THAT TRADED (the owner's rule, every machine of the registry): a tape that lists late and has two stretches
    # with no trade (every number None, as the set's cut lays a slot a name did not trade). At every slot with no trade every output of
    # every machine is none; at every candle that traded each output equals the same machine stepped over the traded candles alone - the
    # empty slot is not counted; and a machine of a window of n has no value before its nth traded candle.
    import random as _rnd_t
    _rnd_t.seed(11)
    tp_, px_ = [], 50.0
    for k_ in range(90):
        px_ *= 1 + _rnd_t.uniform(-0.03, 0.03)
        hi_, lo_ = px_ * (1 + _rnd_t.uniform(0.001, 0.02)), px_ * (1 - _rnd_t.uniform(0.001, 0.02))
        tp_.append({"o": px_ * (1 + _rnd_t.uniform(-0.01, 0.01)), "h": hi_, "l": lo_, "c": px_, "v": 1.0 + _rnd_t.random(), "vw": (hi_ + lo_ + px_) / 3, "bench_c": 100.0 * (1 + 0.002 * k_ + 0.01 * _rnd_t.uniform(-1, 1)),
                    "bench2_c": 100.0 * (1 + 0.001 * k_), "mfv": _rnd_t.uniform(-1, 1), "lit": 1.0 + _rnd_t.random(), "offExchFrac": 0.3 + 0.1 * _rnd_t.random(), "start": k_, "end": k_ + 1})
    empty_ = set(range(0, 6)) | {31, 32, 33} | {60}
    tape_ = [({f_: None for f_ in b_} | {"start": b_["start"], "end": b_["end"]}) if k_ in empty_ else b_ for k_, b_ in enumerate(tp_)]
    traded_ = [b_ for k_, b_ in enumerate(tape_) if k_ not in empty_]
    windowed_ = ("sma", "ema", "wma", "hull", "kama", "boll", "std", "sum", "ret", "lag", "atr", "chop", "adx", "cmf", "cmffine", "rangepct", "rsi", "poly", "kalman", "vwema", "wiggle")   # the machines asked at a number of 7 here
    specs_ = {n_: ("%s:7" % n_ if n_ in windowed_ else n_) for n_ in REGISTRY}
    specs_.update({"boll": "boll:7,2", "crsi": "crsi:3,2,10", "macd": "macd:3,7,2", "fmacd": "fmacd:3,7,2", "frate": "frate:3,7,2", "streak": "streak:2", "impact": "impact", "spectrum": "spectrum:7", "align": "align:7",
                   "effort": "effort:30", "effpct": "effpct:30", "offex": "offex:30", "beta": "beta:25", "rspy": "rspy:3", "rbeta": "rbeta:3", "rsec": "rsec:3", "rsub": "rsub:3", "kalman": "kalman:7", "poly": "poly:7", "rangepct": "rangepct:21", "vwema": "vwema:7", "rsi": "rsi:7"})
    owner_bad_ = {}
    for n_, s_ in specs_.items():
        got_ = _runs(s_, tape_)
        alone_ = _runs(s_, traded_)
        at_ = [got_[k_] for k_ in range(len(tape_)) if k_ not in empty_]
        bad_ = [k_ for k_ in empty_ if any(x_ is not None for x_ in got_[k_].values())]
        same_t = all(all((a_ is None and b_ is None) or (a_ is not None and b_ is not None and (a_ == b_ or abs(a_ - b_) < 1e-9 * max(1.0, abs(b_)))) for a_, b_ in ((g_[o_], w_[o_]) for o_ in w_)) for g_, w_ in zip(at_, alone_))
        wait_ = waits_for(spec_name(s_), parse_spec(s_)[1])        # THE DECLARED WORD DECIDES: what the machine declares in candles, no list of machines here
        early_ = any(x_ is not None for g_ in alone_[:max(0, wait_ - 1)] for x_ in g_.values())
        if bad_ or not same_t or early_:
            owner_bad_[s_] = (bad_[:3], same_t, early_)
    chk("N CANDLES ARE N CANDLES THAT TRADED (indicators.Over, every machine of the registry, %d): on a tape that lists late and has slots with no trade, every output is none at every such slot, equal at every candle that traded to the machine stepped over the traded candles alone (the empty slot is not counted), and a machine of a window of n has no value before its nth traded candle" % len(specs_),
        not owner_bad_ and set(specs_) == set(REGISTRY), owner_bad_)
    v = _run("sma:3", bars([1, 2, 3, 4]));               chk("SMA(3) = [None,None,2,3]", v == [None, None, 2, 3], str(v))
    v = _runs("boll:3,2", bars([1, 2, 3, 4])); sd3 = (2.0 / 3.0) ** 0.5   # the closes 1,2,3: mean 2, population variance 2/3
    chk("Bollinger(3, 2 sigma): no band until the window is full, then the mean +- 2 population sd (2 +- 1.633, 3 +- 1.633); 2.5 sigma and the default width parse",
        v[0] == {"mid": None, "up": None, "lo": None} and v[1]["mid"] is None and abs(v[2]["mid"] - 2) < 1e-12 and abs(v[2]["up"] - (2 + 2 * sd3)) < 1e-12 and abs(v[2]["lo"] - (2 - 2 * sd3)) < 1e-12
        and abs(v[3]["mid"] - 3) < 1e-12 and abs(v[3]["up"] - (3 + 2 * sd3)) < 1e-12 and abs(_runs("boll:3,2.5", bars([1, 2, 3]))[2]["up"] - (2 + 2.5 * sd3)) < 1e-12 and abs(_runs("boll:3", bars([1, 2, 3]))[2]["up"] - (2 + 2 * sd3)) < 1e-12, str(v))
    v = _run("rsi:14", bars(list(range(1, 30))));        chk("RSI of a monotone rise = 100", v[-1] == 100)
    v = _run("rsi:2", bars([10, 11, 10]));               chk("RSI hand value (Wilder, seeded on the first change; none until its 2 changes are in: +1 then -1 -> gains 0.5, losses 0.5, 50)", v[:2] == [None, None] and abs(v[2] - 50) < 1e-12, str(v))
    rise = [2.0 ** k for k in range(8)]                 # a steady doubling: every return exactly 1.0 (a 1 % rise in floating point ranks its own noise)
    v = _run("crsi:2,2,3", bars(rise))
    tape = [10.0, 11.0, 12.0, 11.0, 10.0, 10.0, 12.0, 13.0, 11.0, 14.0, 15.0, 15.5]
    hand, r1, r2, prev, streak, rets = [], RSI(2), RSI(2), None, 0, []
    for c in tape:                                           # Connors' three readings worked out beside the machine: Wilder's RSI of the close, the RSI of the streak, the rank of the return
        a = r1.step(c)
        if prev is None:
            hand.append(None); prev = c; continue
        streak = (streak + 1 if streak > 0 else 1) if c > prev else ((streak - 1 if streak < 0 else -1) if c < prev else 0)
        b = r2.step(float(streak)); ret = c / prev - 1
        rank = 100.0 * sum(1 for x in rets if x < ret) / 3 if len(rets) >= 3 else None
        rets = (rets + [ret])[-3:]; prev = c
        hand.append((a + b + rank) / 3 if a is not None and b is not None and rank is not None else (hand[-1] if hand else None))
    w = _run("crsi:2,2,3", bars(tape))
    chk("CONNORS RSI (3 readings averaged): a steady doubling reads 100 (close RSI) + 100 (streak RSI) + 0 (no earlier return below) over 3 = 66.67, none until `look` earlier returns exist; "
        "an irregular tape equals the three readings worked out by hand; the bare spec is Connors' 3, 2, 100",
        v[:4] == [None] * 4 and all(abs(x - 200.0 / 3) < 1e-9 for x in v[4:]) and all((x is None and y is None) or (x is not None and y is not None and abs(x - y) < 1e-9) for x, y in zip(w, hand))
        and w[5] is not None and (REGISTRY["crsi"][0]([]).m.p1, REGISTRY["crsi"][0]([]).m.p2, REGISTRY["crsi"][0]([]).m.look) == (3, 2, 100), (v, w, hand))
    v = _run("atr:14", [{"o": 10, "h": 11, "l": 9, "c": 10}] * 20); chk("ATR of constant 2-point ranges = 2 once seeded", v[13] is None and abs(v[14] - 2) < 1e-12 and abs(v[19] - 2) < 1e-12)
    v = _runs("macd:3,5,2", bars([7] * 12));              chk("MACD on a constant = 0/0/0 once warm", v[-1] == {"line": 0.0, "sig": 0.0, "hist": 0.0})
    v = _run("wma:3", bars([1, 2, 3, 4]));               chk("WMA(3): 14/6 then 20/6", v[:2] == [None, None] and abs(v[2] - 14 / 6) < 1e-12 and abs(v[3] - 20 / 6) < 1e-12, str(v))
    v = _run("hull:4", bars([5] * 10));                  chk("Hull of a constant = the constant once warm", v[-1] == 5 and v[0] is None)
    v = _run("kama:2", bars([1, 2, 3, 4, 5]));           chk("KAMA seeds at the first bar with p priced bars behind it, then adapts (3, 3+4/9)", v[:2] == [None, None] and v[2] == 3 and abs(v[3] - (3 + 4 / 9)) < 1e-12, str(v))
    v = _run("rvwap", [{"c": 10, "v": 1, "vw": 10}, {"c": 20, "v": 3, "vw": 20}, {"c": 30, "v": 0, "vw": 30}])
    chk("range VWAP: running Σ(vw·v)/Σv; a zero-volume bar keeps the running value", v == [10.0, 17.5, 17.5], str(v))
    b1 = {"h": 12, "l": 8, "c": 11, "v": 2}; b2 = {"h": 12, "l": 8, "c": 9, "v": 2}; bad = {"h": 10, "l": 10, "c": 10, "v": 5}   # mfm ±0.5, v 2 -> m ±1; `bad` (h==l) never enters
    import random as _rnd
    _rnd.seed(5); rt_px = [100.0]
    for _ in range(140):
        rt_px.append(rt_px[-1] * (1 + _rnd.uniform(-0.03, 0.03)))
    rtape = [{"h": x * 1.012, "l": x * 0.99, "c": x} for x in rt_px]
    rtape[30] = {"h": None, "l": None, "c": None}; rtape[31] = {"h": None, "l": None, "c": rt_px[31]}; rtape[77] = {"c": None}
    rH = [b.get("h") for b in rtape]; rL = [b.get("l") for b in rtape]; rC = [b.get("c") for b in rtape]
    def same_(got, want, n_):                       # none at a slot with no trade and before the nth traded candle; from it, the unit's own number
        seen_ = 0
        for g, w, c_ in zip(got, want, rC):
            seen_ += c_ is not None
            if c_ is None or seen_ < n_:
                if g is not None:
                    return False
            elif w is None or g is None or abs(g - 100.0 * w) > 1e-9:
                return False
        return True   # equal at every candle that traded; none at a slot with no close (a swing unit carries there, an indicator has no value)
    chk("range %: the chip is the x ATR unit's own arithmetic with the window a parameter - equal to _sw.trail_atr_pct bar for bar at 21 and at 63 on a tape with a closes-only bar, at every candle that traded; none at the slots with no trade (30, 77); in percent",
        same_(_run("rangepct:21", rtape), _sw.trail_atr_pct(rH, rL, rC, win=21), 21) and same_(_run("rangepct:63", rtape), _sw.trail_atr_pct(rH, rL, rC, win=63), 63) and _run("rangepct:21", rtape)[19] is None and _run("rangepct:21", rtape)[20] is not None
        and _run("rangepct:21", rtape)[30] is None and _run("rangepct:21", rtape)[77] is None and _run("rangepct:21", rtape)[31] is not None)
    # $ VOLUME: the mean of v x vwap over the window in $M; a bar with no volume is skipped (the value carries); a traded bar without a vwap is refused (the close never stands in); None until five are in
    dtape = [{"c": 10.0 + i, "v": 1000.0 * (i + 1), "vw": 10.0 + i + 0.5} for i in range(30)]
    dtape[7] = {"c": 17.0, "v": None, "vw": 17.5}; dtape[12] = {"c": 22.0, "v": None}
    dv_ = [(b["v"] * b["vw"]) if b.get("v") is not None else None for b in dtape]
    try:
        _run("sma:5(dollars)", dtape[:12] + [{"c": 22.0, "v": 13000.0}]); refusedV = None
    except ValueError as ex:
        refusedV = str(ex)
    chk("a traded bar without a VWAP is refused, never priced at its close", refusedV is not None and "VWAP" in refusedV, refusedV)
    def dwant(i, n):
        vals = [x for x in dv_[:i + 1] if x is not None][-n:]
        return (sum(vals) / len(vals)) if (dv_[i] is not None and len(vals) == n) else None
    got_d = _run("sma:5(dollars)", dtape); want_d = [dwant(i, 5) for i in range(30)]
    chk("THE AVERAGE DOLLAR VOLUME IS AN SMA OVER THE CANDLE'S DOLLARS: the mean of the last n traded candles' volume (millions of shares) x vwap = $M - a candle with no volume is no step: none there, the window reaching past it; None until n candles have traded",
        all(((g is None and w is None) or (g is not None and w is not None and abs(g - w) < 1e-9 * max(1.0, abs(w)))) for g, w in zip(got_d, want_d)) and got_d[3] is None and got_d[4] is not None and got_d[7] != got_d[6],
        str([None if g is None else round(g, 6) for g in got_d[:14]]))
    chk("wiggle: the chip is the x wiggle unit - equal to _sw.wiggle_pct at every candle that traded, None until 20 bars are in, none at a slot with no trade (the unit carries there, the indicator has no value); in percent",
        same_(_run("wiggle", rtape), _sw.wiggle_pct(rH, rL, rC), _sw.WIG_MIN) and _run("wiggle", rtape)[18] is None and _run("wiggle", rtape)[20] is not None and _run("wiggle", rtape)[77] is None and _run("wiggle", rtape)[76] is not None)
    w20_, w5_ = _run("wiggle:%d" % _sw.WIG_MIN, rtape), _run("wiggle:5", rtape)
    chk("THE WIGGLE'S FIRST CANDLE IS A FIELD: its usual the swings' own (WIG_MIN) - 'wiggle' and 'wiggle:%d' one series; at 5 none before the 5th traded candle and a value at it" % _sw.WIG_MIN,
        w20_ == _run("wiggle", rtape) and w5_[3] is None and w5_[4] is not None and waits_for("wiggle", []) == _sw.WIG_MIN, str(w5_[:6]))
    chk("the ratio of two chips: A / B bar by bar, None where either side is unknown or B is 0; an operand may name a column",
        _ratio_cols([2.0, None, 3.0, 1.0], [4.0, 1.0, None, 0]) == [0.5, None, None, None] and _ratio_cols([2.0, 1.0], [4.0, 0], True) == [-0.5, None] and _OPERAND.match("macd:12,26,9:hist").groups() == ("macd:12,26,9", "hist") and _OPERAND.match("ema:20~d").groups() == ("ema:20~d", None) and _OPERAND.match("wiggle").groups() == ("wiggle", None))
    cb = lambda x: {"h": x, "l": x, "c": x}
    v = _run("chop:4", [cb(x) for x in (10, 11, 10, 11, 10, 11, 12, 13, 14)])
    chk("choppiness: a pure back-and-forth reads 100 (four bars of ground 1 each inside a box of 1), half way out of it reads 50, a straight run reads 100*log10(4/3)/log10(4) = 20.8 (four steps of ground inside a box of three), None until the window is full",
        v[:3] == [None, None, None] and abs(v[4] - 100.0) < 1e-9 and abs(v[5] - 100.0) < 1e-9 and abs(v[8] - 100.0 * math.log10(4 / 3) / math.log10(4)) < 1e-9 and abs(v[6] - 50.0) < 1e-9 and v[8] == v[7] < v[6] < v[5], str(v))
    v = _run("chop:3", [{"h": 12, "l": 8, "c": 10}, {"h": 13, "l": 9, "c": 12}, {"h": 15, "l": 11, "c": 14}, {"h": 14, "l": 14, "c": 14}, {"h": 14, "l": 14, "c": 14}, {"h": 14, "l": 14, "c": 14}])
    chk("choppiness on real ranges: three bars of true range 4 in a box 15-8 = 100*log10(12/7)/log10(3); a flat box (nothing moved for the whole window) is None, not a division by zero",
        abs(v[2] - 100.0 * math.log10(12 / 7) / math.log10(3)) < 1e-9 and v[5] is None, str(v))
    # ADX by hand, n = 2: bar 1 +DM 1 TR 2; bar 2 +DM 1 TR 2 -> averages +DM 1, -DM 0, TR 2: +DI 50, -DI 0, DX 100; bar 3 -DM 1 TR 2.5
    # -> +DM 0.5, -DM 0.5, TR 2.25: DX 0, ADX (100 + 0) / 2 = 50; bar 4 -DM 0.5 TR 1.5 -> +DM 0.25, -DM 0.5, TR 1.875: +DI 13.33,
    # -DI 26.67, DX 33.33, ADX (50 + 33.33) / 2 = 41.67
    v = _run("adx:2", [{"h": 10, "l": 8, "c": 9}, {"h": 11, "l": 9, "c": 10.5}, {"h": 12, "l": 10, "c": 11}, {"h": 11.5, "l": 9, "c": 9.5}, {"h": 10, "l": 8.5, "c": 9}, {"c": None}])
    chk("ADX by hand (n = 2): None until the 4th bar, then 50 and 41.67 (DX 100, 0, 33.33 under Wilder's average); a slot with no close is no candle: none there",
        v[:3] == [None, None, None] and abs(v[3] - 50.0) < 1e-9 and abs(v[4] - 125.0 / 3) < 1e-9 and v[5] is None, str(v))

    def wilder_sums(bars, n):                                  # Wilder's 1978 bookkeeping: running sums (S - S/n + x), DX averaged
        out, prev, first, S, dxs, adx = [], None, [], None, [], None
        for b in bars:
            if prev is None:
                prev = b; out.append(None); continue
            up, dn = b["h"] - prev["h"], prev["l"] - b["l"]
            x = (max(b["h"] - b["l"], abs(b["h"] - prev["c"]), abs(prev["c"] - b["l"])), up if (up > dn and up > 0) else 0.0, dn if (dn > up and dn > 0) else 0.0)
            prev = b
            if S is None:
                first.append(x)
                if len(first) == n:
                    S = [sum(f[j] for f in first) for j in range(3)]
            else:
                S = [S[j] - S[j] / n + x[j] for j in range(3)]
            if S is None:
                out.append(None); continue
            pdi, mdi = 100 * S[1] / S[0], 100 * S[2] / S[0]
            dx = 0.0 if pdi + mdi == 0 else 100 * abs(pdi - mdi) / (pdi + mdi)
            if adx is None:
                dxs.append(dx)
                if len(dxs) == n:
                    adx = sum(dxs) / n
            else:
                adx = (adx * (n - 1) + dx) / n
            out.append(adx)
        return out
    atape = [{"h": max(a, b) * (1 + 0.004 * (i % 5)), "l": min(a, b) * (1 - 0.003 * (i % 7)), "c": b} for i, (a, b) in enumerate(zip(rt_px, rt_px[1:]))]
    got_a, want_a = _run("adx:14", atape), wilder_sums(atape, 14)
    chk("ADX (14) equals Wilder's running-sum bookkeeping bar for bar on a %d-bar tape; the first value at the 28th bar; every value in [0, 100]" % len(atape),
        all(((g is None and w is None) or (g is not None and w is not None and abs(g - w) < 1e-9)) for g, w in zip(got_a, want_a)) and got_a[26] is None and got_a[27] is not None and all(0 <= g <= 100 for g in got_a if g is not None),
        str([None if g is None else round(g, 4) for g in got_a[25:32]]))
    w_ = ATR(3)
    chk("the ATR on Wilder's shared average: None until three true ranges are in, then their mean 2, then (2 x 2 + 2.5) / 3", [w_.step(b) for b in ({"h": 10, "l": 8, "c": 9}, {"h": 11, "l": 9, "c": 10.5}, {"h": 12, "l": 10, "c": 11}, {"h": 13, "l": 11, "c": 12.5}, {"h": 13, "l": 10.5, "c": 11})][1:] == [None, None, 2.0, (4.0 + 2.5) / 3])
    v = _run("cmf:2", [b1, b1, b1, b1, b1, b2, b2, bad, bad, bad])
    chk("CMF: valid bars only, index-aged window, defined once N candles have passed - no count of its own beside the window's: one valid candle in the window is a value, none is unknown", v[0] is None and v[1] == 0.5 and v[5] == 0.0 and v[6] == -0.5 and v[7] == -0.5 and v[8] is None, str(v))
    v = _run("cmffine:2", [{"c": 10, "mfv": 1, "lit": 2}, {"c": 10, "mfv": None, "lit": None}, {"c": 10, "mfv": -1, "lit": 2}])
    chk("CMF fine: rolls over ALL candles (a minute-less candle = 0 flow), Σmfv/Σlit", v == [None, 0.5, -0.5], str(v))
    hs = [100, 110, 121, 108, 112, 130]; ls = [99, 109, 120, 107, 111, 129]; cs_ = [100, 110, 121, 108, 112, 130]   # the 10 % swing tape: the 121 high confirmed on bar 3, the 107 low on bar 5
    r5 = _series_asof(_sw.chip, "swings", [10], [{"t": j, "tEnd": j + 1, "h": h, "l": l, "c": c} for j, (h, l, c) in enumerate(zip(hs, ls, cs_))], 4)
    chk("as of the visible end (bar 4): the low at 3 is not a turn, the zig stops at 121@2, the tail runs 121 -> 107, columns padded to the tape, marks only for turns known by then",
        r5["cols"]["zig"][3] is None and r5["cols"]["tail"][2] == 121 and r5["cols"]["tail"][3] == 107 and len(r5["cols"]["zig"]) == 6 and r5["cols"]["zig"][5] is None and [(m["t"], m["dir"]) for m in r5["marks"]] == [(1, "up"), (3, "down")], str(r5["marks"]))
    gm = {"A": np.array([10, 11, 12, 11.5, 13, 12.0]), "B": np.array([20, 20, 22, 21, 26, 24.0]), "C": np.array([np.nan, 5, 5, 5, 5, 5.0])}
    gc = [{"c": 1, "di": 0}, {"c": 1, "di": 1}, {"c": 1, "di": 2}, {"c": 1, "di": 3}, {"c": 1, "di": 4}, {"c": 1, "di": 5}]
    br = basket_rects([{"a": 1, "b": 4, "p0": 1, "p1": 1, "side": "long", "why": "signal", "pct": 0, "dd": 0, "cl": 0}, {"a": 0, "b": 5, "p0": 1, "p1": 1, "side": "short", "why": "open", "pct": 0, "dd": 0, "cl": 0}], gc, gm)
    chk("the basket's numbers: bought at day 1's closes (11, 20, 5), sold at day 4's (13, 26, 5): the average move +16.06 %, no cost (the basket never dipped below its purchase), three members; a short from day 0 (A and B only, C unpriced) mirrored: -20 %, its cost the whole rise",
        br[0]["members"] == 3 and abs(br[0]["pct"] - ((13 / 11 + 26 / 20 + 1) / 3 - 1) * 100) < 1e-9 and br[0]["cl"] == 0.0
        and br[1]["members"] == 2 and abs(br[1]["pct"] - (-((12 / 10 + 24 / 20) / 2 - 1) * 100)) < 1e-9 and abs(br[1]["cl"] - 30.0) < 1e-9, str(br))
    G = {"o": 1, "c": 2}; R = {"o": 2, "c": 1}
    v = _run("streak:2,1,0", [G, R, G, R, R, R]);          chk("streak(2, skip 1): none until its 2 candles, +1 on the 2nd green with one red skipped, -1 after two reds", v == [None, -1, 1, 1, -1, -1], str(v))
    v = _run("streak:2,0,0", [G, R, G, G]);                chk("streak strict: none until its 2 candles; an opposite candle resets the count", v == [None, -1, -1, 1], str(v))
    v = _runs("impact:0", [{"o": 100, "c": 101, "v": 2, "vw": 100.5}]);   chk("impact = (c/o−1)/(vw·v); depth = 1/|impact|", abs(v[0]["impact"] - 0.01 / 201.0) < 1e-15 and abs(v[0]["depth"] - 201.0 / 0.01) < 1e-9)
    v = _runs("impact:1", [{"o": 100, "c": 100, "v": 1, "vw": 100}, {"o": 100, "c": 102, "v": 1, "vw": 101}])
    chk("impact gapless: from the PREVIOUS close (2%); the first bar falls back to its open (0)", v[0]["impact"] == 0 and abs(v[1]["impact"] - 0.02 / 101.0) < 1e-15)
    v = [x for x in _run("close", [{"c": 1}, {"c": 4}, {"c": 9}])];   d1 = _diff(v); d2 = _diff(d1)
    chk("~d chain: first and second differences", d1 == [None, 3, 5] and d2 == [None, None, 2])
    # residual family: stock doubles while the bench halves over 2 bars -> geometric ratio 4.0 exactly (the arithmetic form would say 2.5)
    rb = [{"c": 100, "bench_c": 100}, {"c": 141.4213562373095, "bench_c": 70.71067811865476}, {"c": 200, "bench_c": 50}]
    mk_ = [100.0]
    for k_ in range(30):
        mk_.append(mk_[-1] * (1 + (0.01 if k_ % 3 else -0.015) * (1 + 0.1 * (k_ % 4))))
    bt2 = [{"c": 50.0 * (1 + 2 * (m_ / 100.0 - 1)), "bench_c": m_} for m_ in mk_]       # the stock's level = 50 x (1 + 2 x the market's cumulative move): its returns lean on the market's with a slope near 2 - the rig checks the machine against the hand regression, not against a round number
    def hand_beta(bars, n):
        pairs = []
        for i in range(1, len(bars)):
            pairs.append((bars[i]["c"] / bars[i - 1]["c"] - 1, bars[i]["bench_c"] / bars[i - 1]["bench_c"] - 1))
        out = []
        for i in range(len(bars)):
            w = pairs[max(0, i - n):i]
            if len(w) < n:
                out.append(None); continue
            k = len(w); mi = sum(a for a, _ in w) / k; mm = sum(b for _, b in w) / k
            cov = sum((a - mi) * (b - mm) for a, b in w) / k; var = sum((b - mm) ** 2 for _, b in w) / k
            out.append(cov / var)
        return out
    got_b = _run("beta:25", bt2); want_b = hand_beta(bt2, 25)
    same_b = all((g is None and w is None) or (g is not None and w is not None and abs(g - w) < 1e-9) for g, w in zip(got_b, want_b))
    bt3 = [dict(b) for b in bt2]; bt3[24] = {"c": bt2[24]["c"]}                        # bar 24 has no benchmark: no pair; the value carries, and the next bar's pair spans the gap
    got_b3 = _run("beta:25", bt3)
    chk("beta: cov / var over the last n return pairs equals the hand regression bar for bar, None before its n (25) pairs are in; a bar without the benchmark adds no pair, so the value waits one candle more",
        same_b and got_b[24] is None and got_b[25] is not None and got_b3[25] is None and got_b3[26] is not None, str([None if g is None else round(g, 4) for g in got_b[18:26]]) + " vs " + str([None if w is None else round(w, 4) for w in want_b[18:26]]))
    v = _run("rspy:0", rb);   chk("rspy ratio telescopes to (A_end/A_start)/(B_end/B_start) = 4.0", v[0] is None and abs(v[2] - 4.0) < 1e-12, str(v))
    v = _run("rspy:1", rb);   chk("rspy roll 1 = the 1-bar % change of the ARITHMETIC excess index (needs two index values: bar 2 = +70.71%)", v[1] is None and abs(v[2] - ((1 + (200/141.4213562373095 - 1) - (50/70.71067811865476 - 1)) - 1) * 100) < 1e-9, str(v))
    v = _run("rsec:0", [{"c": 100, "bench_c": 1.0}, {"c": 110, "bench_c": None}, {"c": 121, "bench_c": 1.1}])
    chk("a composite's day without a level is SKIPPED (stock return ignored that day too), then the next return spans the gap: 1.10/1.10 = 1.0", v[1] is None and abs(v[2] - 1.0) < 1e-12, str(v))
    v = _run("secavg", [{"c": 10, "bench_c": 1.5}, {"c": 10, "bench_c": None}, {"c": None, "bench_c": 1.6}]);   chk("secavg = the composite level per bar (None where none, and none at a slot the name did not trade)", v == [1.5, None, None], str(v))
    v = _run("secspy", [{"c": 10, "bench_c": 1.0, "bench2_c": 1.0}, {"c": 10, "bench_c": 1.1, "bench2_c": 1.0}, {"c": 10, "bench_c": 1.1, "bench2_c": 1.1}])
    chk("chain ratio = Π(1+rA)/(1+rB) from the two levels: 1.10 then 1.10/1.10 = 1.0", abs(v[1] - 1.1) < 1e-12 and abs(v[2] - 1.0) < 1e-12, str(v))
    v = _run("kalman:20", bars([5.0] * 30));   chk("Kalman on a constant stays on it - seeded at the first value, none until its 20 candles (its bandwidth, declared in candles)", v[18] is None and v[19] == 5.0 and abs(v[-1] - 5.0) < 1e-9, str(v[17:21]))
    v = _run("kalman:2", bars([1.0, 2.0, None, None]));   chk("Kalman: a candle with no value is no step - none there, nothing coasted", v[0] is None and v[1] is not None and v[2:] == [None, None], str(v))
    v = _run("poly:5", bars([float(i * i) for i in range(8)]));   chk("trailing quadratic fits an exact parabola: value at the bar = y", v[3] is None and all(abs(v[i] - i * i) < 1e-6 for i in range(4, 8)), str(v))
    v = _run("vwema:2", [{"c": 10, "v": 1, "vw": 10}, {"c": 20, "v": 3, "vw": 20}])   # k=2/3: num=10*1 -> 20*3*(2/3)+10/3 = 43.33 ; den=1 -> 3*(2/3)+1/3 = 2.333 -> 18.571
    chk("VWEMA = EMA(vw·v)/EMA(v), seeded at the first bar, none until its 2 candles", v[0] is None and abs(v[1] - (43.333333333333336 / 2.3333333333333335)) < 1e-9, str(v))
    v = _run("nvwap", [{"c": 10, "v": 1, "vw": 10}, {"c": 30, "v": 1, "vw": 30}])   # $vol 10 and 30 -> (10*10 + 30*30)/(10+30) = 25
    chk("net $VWAP: Σ(p·$vol)/Σ($vol) from birth (dollar-weighted, not share-weighted): 25", v == [10.0, 25.0], str(v))
    ps = spectrum_periods(200);                           chk("spectrum ladder: 2..200 geometric, ~20 lines, strictly increasing", ps[0] == 2 and ps[-1] == 200 and 18 <= len(ps) <= 21 and all(x < y for x, y in zip(ps, ps[1:])), str(ps))
    chk("spectrum ladder: tiny maxes stay honest", spectrum_periods(2) == [2] and spectrum_periods(3) == [2, 3] and spectrum_periods(1) == [1])
    b6 = bars([1, 2, 3, 4, 5, 6])
    v = _runs("spectrum:5", b6)
    chk("spectrum EMAs == the standalone EMAs, period by period", [x["ema2"] for x in v] == _run("ema:2", b6) and [x["ema5"] for x in v] == _run("ema:5", b6), str(v[-1]))
    ntape = [{"t": i, "o": 100.0 + i, "h": 101.0 + i, "l": 99.0 + i, "c": 100.5 + i, "v": 1.0 + i, "vw": 100.0 + i} for i in range(12)]
    def _refused(s):
        try:
            parse_spec(s)
        except ValueError:
            return True
        return False
    below = ["%s:%s" % (nm, ps_[0][2] - 1) for nm, ps_ in PARAMS.items() if ps_[0][2] >= 1]
    chk("a number below the machine's least is refused by name, its least stands (every machine of the registry)", all(_refused(s) for s in below) and not any(_refused("%s:%s" % (nm, ps_[0][2])) for nm, ps_ in PARAMS.items()), str([s for s in below if not _refused(s)]))
    closes_ = [b["c"] for b in ntape]
    chk("over one candle: a sum, an SMA, an EMA are the line itself, a return that candle's change, $ volume its dollars, range % its range",
        _run("sum:1", ntape) == closes_ and _run("sma:1", ntape) == closes_ and _run("ema:1", ntape) == closes_ and _run("ret:1", ntape)[0] is None and abs(_run("ret:1", ntape)[5] - (closes_[5] / closes_[4] - 1)) < 1e-12
        and all(abs(x - b["v"] * b["vw"]) < 1e-9 for x, b in zip(_run("sma:1(dollars)", ntape), ntape)) and all(x is not None for x in _run("rangepct:1", ntape)), "")
    chk("$ volume has its value once its n candles have passed, whatever n; range % 3 once full, as the swing unit's arithmetic is", _run("sma:3(dollars)", ntape)[1] is None and _run("sma:3(dollars)", ntape)[2] is not None and _run("rangepct:3", ntape)[2] is not None and _run("sma:7(dollars)", ntape)[5] is None and _run("sma:7(dollars)", ntape)[6] is not None, "")
    chk("a machine holds the number asked, never another", machine("adx:1")[0].m.m.n == 1 and machine("chop:2")[0].m.m.n == 2 and machine("beta:2")[0].m.m.n == 2 and machine("rangepct:1")[0].m.m.n == 1 and machine("poly:5")[0].m.m.W == 5, "")
    fan = REGISTRY["spectrum"][2]([5]);                   chk("spectrum fan keys == its ladder, each named by the EMA it is", fan == ("ema2", "ema3", "ema4", "ema5"), str(fan))
    usual_ = [k_ + (":" + ",".join(str(p_[1]) for p_ in PARAMS[k_]) if PARAMS.get(k_) else "") for k_ in sorted(REGISTRY)]
    yields_ = {sp_: (set(machine(sp_)[0].step({"o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 1.0, "vw": 1.0, "n": 1.0, "bench_c": 1.0, "bench2_c": 1.0, "mfv": 1.0, "lit": 1.0} if machine(sp_)[1] == "bar" else 1.0)), set(machine(sp_)[2])) for sp_ in usual_}
    trips_ = [(sp_, o_) for sp_ in usual_ for o_ in machine(sp_)[2] if fact(fact_text(sp_, o_)) != (sp_, o_) or fact_text(*fact(fact_text(sp_, o_))) != fact_text(sp_, o_)]
    chk("THE MACHINE DECLARES ITS OUTPUTS: every machine the builder makes yields exactly the outputs its registry entry declares, by name - a line one, %d machines" % len(usual_),
        all(a_ == b_ for a_, b_ in yields_.values()), {k_: v_ for k_, v_ in yields_.items() if v_[0] != v_[1]})
    chk("THE WRITER WRITES EVERY FACT ONE WAY: every output of every machine, the spectrum's too, written and read back is itself, and its text read and written is the one text (%d machines); a line is written as its spec alone, an output of several as the spec and its name" % len(usual_),
        not trips_ and fact_text("sma:20", LINE) == "sma:20" and fact("sma:20") == ("sma:20", LINE) and fact("macd:12,26,9:sig") == ("macd:12,26,9", "sig") and fact_text("macd:12,26,9", "sig") == "macd:12,26,9:sig"
        and fact("spectrum:20:ema5") == ("spectrum:20", "ema5"), trips_)
    second_ = {"sma:20.0": ("sma:20", LINE), "sma:020": ("sma:20", LINE), " sma:20 ": ("sma:20", LINE), "(sma:20)": ("sma:20", LINE), "macd:12.0,26,9:sig": ("macd:12,26,9", "sig"),
               "boll:20,2.0:up": ("boll:20,2", "up"), "(close)~/~sma:20": ("close~/~sma:20", LINE), "close ~/~ sma:20": ("close~/~sma:20", LINE), "sma:50((close)~/~sma:20.0)": ("sma:50(close~/~sma:20)", LINE)}
    got_ = {t_: fact(t_) for t_ in second_}
    hand_ = bars([10 + (i % 7) * 0.5 + i * 0.1 for i in range(80)])
    same_ = all(_runs(_OPERAND.match(t_.strip()).group(1), hand_) == _runs(f_[0], hand_) for t_, f_ in second_.items())   # the machine the second spelling names, built as it stands
    chk("...a second spelling (a number written another way, a space, a parenthesis that groups nothing) is read to the fact and handed on as the one text, and builds the same machine",
        got_ == second_ and same_, {t_: g_ for t_, g_ in got_.items() if g_ != second_[t_]})
    lines_ = {"close~s/1D~d": "close~d~s/1D", "close~d~s/1D": "close~d~s/1D", "(close~sQQQ@2018-01-02/1D)~/~close~sSPY@2018-01-02/1D": "close~sQQQ@2018-01-02/1D~/~close~sSPY@2018-01-02/1D",
              "rank~usp500(sma:50.0(dollars))": "rank~usp500(sma:50(dollars))", "(close~/~sma:20)~d": "close~/~sma:20~d", "(close~d)~/~sma:20": "(close~d)~/~sma:20", "sma:5(macd:12,26,9:sig)": "sma:5(macd:12,26,9:sig)",
              "swturnwig:2,0.50~xnext_open/resting/replaced~c0.0050/1.0/100/0": "swturnwig:2,0.5~xnext_open/resting/replaced~c0.005/1/100/0"}
    wr_ = {t_: written(t_) for t_ in lines_}
    chk("...every line's text written one way: a term's changes before its source, a side's grouping only where it groups, a strategy's execution and costs in their writers' text; the written text written again is itself",
        wr_ == lines_ and all(written(w_) == w_ for w_ in wr_.values()), {t_: w_ for t_, w_ in wr_.items() if w_ != lines_[t_]})
    page_ = {"swturnclwig20:2~xnext_open/next_open~sQQQ@2018-01-02/1W": "swturnclwig20:2~sQQQ@2018-01-02/1W~xnext_open/next_open",
             "swturnclwig20:2~xnext_open/next_open~sQQQ@2018-01-02/1h": "swturnclwig20:2~sQQQ@2018-01-02/1h~xnext_open/next_open",
             "swturnwig:2~xnext_open/resting/replaced~sQQQ@2018-01-02/1W~c0.005/1/100/0": "swturnwig:2~sQQQ@2018-01-02/1W~xnext_open/resting/replaced~c0.005/1/100/0",
             "swturnclwig20:2~sQQQ@2018-01-02/1W~xnext_open/next_open": "swturnclwig20:2~sQQQ@2018-01-02/1W~xnext_open/next_open"}
    pw_ = {t_: written(t_) for t_ in page_}
    chk("...A STRATEGY'S EXECUTION IS A TAG: a strategy on another source in the page's order (its execution before its source) is read whole and written as the writer's (the source, then the execution, then the costs), the same text from either order",
        pw_ == page_ and len(set(pw_[t_] for t_ in list(page_)[::3])) == 1, {t_: w_ for t_, w_ in pw_.items() if w_ != page_[t_]})
    import itertools as _it
    import costs as _co_
    import execution as _exq

    def tree_(t_):                                         # the text read: a two-line value's separator and sides, a term's head, inner line, column, changes and source - each side and inner line read the same way
        n_ = _parse(t_)
        if n_.sep is not None:
            return (n_.sep, tree_(n_.a), tree_(n_.b), n_.nd)
        return (parse_spec(n_.head) if n_.head else n_.head, tree_(n_.inner) if n_.inner is not None else None, n_.col, n_.nd, n_.tk, n_.size)   # a head read: its machine and its numbers

    def read_(t_):                                         # a strategy's text read: its line, its execution and its cost model
        rest_, c_ = tag(t_, "c")
        rest_, x_ = tag(rest_, "x")
        return (tree_(rest_), _exq.parse(x_).text() if x_ is not None else None, _co_.parse(c_) if c_ is not None else None)
    sides_ = [["(close" + "".join(p_) + ")" for p_ in _it.permutations(["~d", "~sQQQ@2018-01-02/1W"])], ["(sma:20.0" + "".join(p_) + ")" for p_ in _it.permutations(["~d", "~sSPY@2018-01-02/1W"])]]
    every_ = ["swturnclwig20:2.0(" + a_ + "~/~" + b_ + "~d)" + "".join(p_) for a_ in sides_[0] for b_ in sides_[1]
              for p_ in _it.permutations(["~d", "~s/1W", "~xnext_open/resting/replaced", "~c0.0050/1.0/100/0"])]
    r0_, w0_ = read_(every_[0]), written(every_[0])
    bad_ = [t_ for t_ in every_ if read_(t_) != r0_ or written(t_) != w0_]
    chk("...A STRATEGY'S TAGS ARE READ WHEREVER THEY STAND: one text carrying every tag the writer knows - a ratio of two sources, each side with its own change and source, the ratio's change, the strategy's change, source, execution and cost model - in every order of its parts (%d texts) reads to one strategy and writes to the one text, read again the same" % len(every_),
        len(every_) == 96 and not bad_ and written(w0_) == w0_ and read_(w0_) == r0_ and r0_[1] == "next_open/resting/replaced" and r0_[2] == _co_.parse("0.005/1/100/0")
        and w0_ == "swturnclwig20:2(close~d~sQQQ@2018-01-02/1W~/~sma:20~d~sSPY@2018-01-02/1W~d)~d~s/1W~xnext_open/resting/replaced~c0.005/1/100/0", (w0_, bad_[:3]))
    chk("...a tag is never the x or c that begins a ratio's side, nor one inside the parentheses (the inner line's)",
        tag("close~/~cmf:20", "c") == ("close~/~cmf:20", None) and tag("close~%~close~sSPY@2018-01-02/1W", "c")[1] is None and tag("sma:5(close~xnext_open/next_open)", "x")[1] is None)
    chk("...no text names no fact: an empty one is written, and resolved, as itself", written("") == "" and written("  ") == "" and resolve("") == "")
    chk("...a cost suffix is ~c and its four numbers at the end: a ratio whose side begins with c carries none",
        split_costs("close~/~cmf:20") == ("close~/~cmf:20", None) and split_costs("(close~sQQQ/1D)~/~close~sSPY/1D")[1] is None and split_costs("swturnwig:2~c0.005/1/100/0")[1]["per_share"] == 0.005)
    chk("...the reader refuses what names nothing: a line's inner name spelled out, a machine of several named by none, an output it has not",
        _raises(lambda: fact("sma:20:" + LINE)) and _raises(lambda: fact("macd:12,26,9")) and _raises(lambda: fact("macd:12,26,9:nope")) and _raises(lambda: fact("rsi:14:x")))
    up = _runs("align:5", bars(list(range(1, 13))))       # ladder [2,3,4,5]: longest seeds at bar 5
    chk("alignment: None until the LONGEST EMA seeds, then 1.0 on a straight rise", all(x["v"] is None for x in up[:4]) and up[5]["v"] == 1.0 and up[-1]["v"] == 1.0, str([x["v"] for x in up]))
    dn = _runs("align:5", bars(list(range(13, 1, -1))));  chk("alignment: 0.0 on a straight fall", dn[-1]["v"] == 0.0)
    fl = _runs("align:5", bars([7] * 12));                chk("alignment: ties are strictly NOT aligned -> 0.0 on constant closes", fl[-1]["v"] == 0.0)
    chk("alignment: hi/lo split == v masked at the 0.5 majority", all((x["hi"] == x["v"] and x["lo"] is None) if (x["v"] is not None and x["v"] > 0.5) else (x["hi"] is None and x["lo"] == x["v"]) for x in up + dn if x["v"] is not None))
    chk("the whole-series registry composes the two grammars: a structure name and a reader name are in, a stop on the structure is not, and each name goes to its own module",
        "swingsclwig" in SERIES_FN and "swturnbothclwigtrailwigre" in SERIES_FN and "swingswigtrailwig" not in SERIES_FN and "swtrailatr" not in SERIES_FN
        and SERIES_FN["swingswig"] is _sw.chip and _raises(lambda: SERIES_FN["swturnwig"]) and _raises(lambda: SERIES_FN["ema"]) and SERIES_GRAMMAR.startswith(_sw.GRAMMAR))
    base_sp, cm = split_costs("swturnwig:2,0.5~c0.005/1/100/0.05")
    chk("split_costs: the base spec and the model; no suffix -> None", base_sp == "swturnwig:2,0.5" and cm["slip"] == 0.05 and cm["shares"] == 100 and split_costs("ema:20") == ("ema:20", None))
    # AN INDICATOR ON ANOTHER SOURCE (2026-10-06): the tag, and the source's outputs placed on the chart's candles
    chk("the source tag: another ticker at a set size, this series at a set size, another ticker at the chart's size; a derivative chain stays on the source; none",
        split_source("sma:200~sSPY/1W") == ("sma:200", "SPY", "1W") and split_source("swingsclwig20:2~s/1W") == ("swingsclwig20:2", None, "1W")
        and split_source("macd:12,26,9~sQQQ") == ("macd:12,26,9", "QQQ", None) and split_source("sma:20~sSPY/1W~d") == ("sma:20~d", "SPY", "1W")
        and split_source("sma:20") == ("sma:20", None, None))
    def _refusal(f):
        try:
            f()
        except ValueError as e:
            return str(e)
        return None
    _no = _refusal(lambda: split_source("sma:5(rsi:14~s/1W)~s/1D"))
    chk("AN INDICATOR ON AN INDICATOR TAKES ITS SOURCE'S CANDLES: at every depth the source's size is the line's; a size after a line over a sized one is refused in words naming both",
        split_source("sma:5(rsi:14~s/1W)") == ("sma:5(rsi:14)", None, "1W") and split_source("sma:3(sma:5(rsi:14~s/1W))") == ("sma:3(sma:5(rsi:14))", None, "1W")
        and _no is not None and "1 day" in _no and "of its own" in _no and _refusal(lambda: split_source("sma:3(sma:5(rsi:14~s/1W))~s/1M")) is not None
        and _refusal(lambda: split_source("sma:5(rsi:14~sSPY)~sQQQ")) is not None)
    K = [None, None, 0, 0, 1, 1, 3]                                   # a chart of 7 candles reading a source of 4: the source's candle 2 completes inside chart candle 6 with candle 3
    sub = {"cols": {"sw:2:zig": [10, 12, 14, 16], "other:1": [1, 2, 3, 4]}, "marks": {"sw:2": [{"t": 1, "v": 5}, {"t": 2, "v": 6}]}, "rects": {"sw:2": [{"a": 0, "b": 3, "pct": 1.0}]}}
    pl = _place_on(sub, "sw:2", "sw:2~sSPY/1W", K, 7)
    chk("placed on the chart's candles: each carries what the source had completed by its end (nothing before the first); a mark lands where its source candle completed - candle 2 completed inside chart candle 6; a box likewise; another spec's columns are not taken",
        pl["cols"] == {"sw:2~sSPY/1W:zig": [None, None, 10, 11.5, 13, 14.5, 16]} and pl["marks"]["sw:2~sSPY/1W"] == [{"t": 4, "v": 5}, {"t": 6, "v": 6}]
        and pl["rects"]["sw:2~sSPY/1W"] == [{"a": 2, "b": 6, "pct": 1.0}], pl)
    K2 = [1, 1, 2, 3]                                                 # a chart that begins after the source's candles 0 and 1 completed
    sub2 = {"cols": {"sw:2": [1, 2, 3, 4]}, "marks": {"sw:2": [{"t": 0, "v": 1}, {"t": 1, "v": 2}, {"t": 3, "v": 4}]},
            "rects": {"sw:2": [{"a": 0, "b": 1}, {"a": 1, "b": 3}, {"a": 2, "b": 3}]}}
    pl2 = _place_on(sub2, "sw:2", "sw:2~sQQQ/1W", K2, 4, before=1)
    chk("what completed before the chart began is not on it: its marks are left out (never piled on the first candle), a box that ended there is left out, one that began there is cut at the first candle",
        pl2["marks"]["sw:2~sQQQ/1W"] == [{"t": 3, "v": 4}] and pl2["rects"]["sw:2~sQQQ/1W"] == [{"a": 0, "b": 3}, {"a": 2, "b": 3}] and pl2["cols"]["sw:2~sQQQ/1W"] == [2, 2, 3, 4], pl2)
    # THE ZIGZAG FROM A LARGER CANDLE IS STRAIGHT LEGS (2026-10-08): a source line up 10 -> 16 (turn at 3), down to 10 (turn at 6), a gap,
    # then a leg 20 -> 22; a chart of two candles per source candle that begins inside the first leg
    zz = [10, 12, 14, 16, 14, 12, 10, None, 20, 22]
    Kz = [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9]      # the chart begins after source candles 0 and 1 completed
    fz = {}
    for i_, k_ in enumerate(Kz):
        for j_ in range(k_ + 1):
            fz.setdefault(j_, i_)
    got_z = _polyline(zz, fz, Kz, len(Kz))
    want_z = [12.0, 13.0, 14.0, 15.0, 16.0, 15.0, 14.0, 13.0, 12.0, 11.0, 10.0, None, None, None, 20.0, 21.0, 22.0, None]
    chk("the zigzag from a larger candle is straight legs: from the chart's first candle (the value the leg had there) to the turn at 16 on the candle its source candle completed, straight down to the turn at 10, nothing across the gap, the next leg 20 -> 22 straight; a held line stays held",
        [None if v is None else round(v, 9) for v in got_z] == want_z and _place_on({"cols": {"sw:2:ph": [1, 2, 3, 4]}}, "sw:2", "x", [None, 0, 0, 1], 4)["cols"]["x:ph"] == [None, 1, 1, 2], got_z)
    # A LINE'S CHANGE PER CANDLE IN THE ONE BUILDER (2026-10-16): the engine reads the change the chart draws
    cl5 = [{"c": c_} for c_ in (10, 11, 12, 13, 20)]
    chk("the one builder's change per candle: SMA 3 of 10, 11, 12, 13, 20 is 11, 12, 15 - its change 1, 3 and its change's change 2; the chart's column differenced the same",
        _run("sma:3~d", cl5) == [None, None, None, 1, 3] and _run("sma:3~d~d", cl5) == [None, None, None, None, 2] and _run("sma:3~d", cl5) == _diff(_run("sma:3", cl5))
        and (_runs("macd:2,3,2~d", cl5)[-1] or {}).get("line") == _diff([(x or {}).get("line") for x in _runs("macd:2,3,2", cl5)])[-1] is not None, (_run("sma:3~d", cl5), _run("sma:3~d~d", cl5)))
    # IBS (2026-10-15): by hand
    ib = _run("ibs", [{"h": 10, "l": 8, "c": 8.4}, {"h": 10, "l": 8, "c": 10}, {"h": 9, "l": 9, "c": 9}, {"h": 12, "l": 10, "c": 11}, {"h": None, "l": 1, "c": 1}])
    chk("IBS: where each candle closed in its own range - 0.2 (8.4 in 8..10), 1 (at its high), none for a candle with no range or a missing high, 0.5 in the middle",
        [None if v is None else round(v, 12) for v in ib] == [0.2, 1.0, None, 0.5, None] and machine("ibs")[1] == "bar" and _raises(lambda: machine("sma:3(ibs)")) is False, ib)
    # THE CANDLE'S MONEY FLOW (2026-11-02): by hand - dollars at the VWAP, +1 at the high, -1 at the low, 0 in the middle or with no range
    fl = _run("flow", [{"h": 10, "l": 8, "c": 10, "v": 2.0, "vw": 9.0}, {"h": 10, "l": 8, "c": 8, "v": 2.0, "vw": 9.0}, {"h": 10, "l": 8, "c": 9, "v": 2.0, "vw": 9.0},
                       {"h": 9, "l": 9, "c": 9, "v": 1.0, "vw": 9.0}, {"h": 10, "l": 8, "c": 9.5, "v": 1.0, "vw": 9.2}, {"h": 10, "l": 8, "c": 9, "v": None, "vw": None}, {"h": None, "l": 8, "c": 9, "v": 1.0, "vw": 9.0}])
    nf = _run("sum:2(flow)", [{"h": 10, "l": 8, "c": 10, "v": 2.0, "vw": 9.0}, {"h": 10, "l": 8, "c": 8, "v": 1.0, "vw": 9.0}, {"h": 10, "l": 8, "c": 9.5, "v": 1.0, "vw": 9.2}])
    chk("THE CANDLE'S MONEY FLOW: 2 M shares at a VWAP of 9 = 18 $M, all in at the high (+18), all out at the low (-18), none in the middle (0); no range counts nothing (0); "
        "a quarter in at 9.5 of 8..10 (+0.5 x 9.2); none without trades or without its high; net flow = sum:2(flow): none, 18 - 9 = 9, -9 + 4.6 = -4.4; a source line (an SMA of it)",
        [None if v is None else round(v, 9) for v in fl] == [18.0, -18.0, 0.0, 0.0, 4.6, None, None] and [None if v is None else round(v, 9) for v in nf] == [None, 9.0, -4.4]
        and machine("flow")[1] == "bar" and _raises(lambda: machine("sma:3(flow)")) is False, (fl, nf))
    # AN INDICATOR OF ANOTHER LINE (2026-10-15): by hand on five candles
    bars5 = [{"o": 10, "h": 11 + i, "l": 9 - i, "c": 10 + i, "v": 1.0 + i, "vw": 10.0 + i} for i in range(5)]
    vol3 = _run("sma:3(volume)", bars5)
    dol2 = _run("sma:2(dollars)", bars5)
    atr_col = _run("atr:2", bars5)
    sm_atr = _run("sma:2(atr:2)", bars5)
    want_sa = over(outers_of(["sma:2"]), atr_col)
    nest = _run("ema:2(sma:2(volume))", bars5)
    want_nest = over(outers_of(["ema:2"]), _run("sma:2(volume)", bars5))
    mh = _run("sma:2(macd:2,3,2:hist)", bars5)
    mcol = [x.get("hist") if isinstance(x, dict) else None for x in _runs("macd:2,3,2", bars5)]
    want_mh = over(outers_of(["sma:2"]), mcol)
    chk("AN INDICATOR OF ANOTHER LINE: SMA 3 of volume (1, 2, 3, 4, 5 M shares) is none, none, 2, 3, 4; SMA 2 of dollar volume (each candle's volume at its "
        "VWAP: 10, 22, 36, 52, 70) is none, 16, 29, 44, 61; SMA 2 of ATR 2 equals SMA 2 run over ATR 2's own values; EMA 2 of SMA 2 of volume nests; SMA 2 of "
        "MACD's histogram reads that one line - each the source's machine feeding the indicator's, one candle at a time",
        vol3 == [None, None, 2.0, 3.0, 4.0] and dol2 == [None, 16.0, 29.0, 44.0, 61.0] and sm_atr == want_sa and nest == want_nest and mh == want_mh
        and parse_spec("sma:20(atr:14)") == ("sma", [20]) and split_of("ema:9(sma:20(volume))") == ("ema:9", "sma:20(volume)"),
        (vol3, dol2, sm_atr, want_sa, nest, want_nest))
    refusals = [_raises(lambda: machine("atr:14(volume)")), _raises(lambda: machine("sma:20(cmffine:20)")), _raises(lambda: machine("sma:20(beta:252)")),
                _raises(lambda: machine("sma:20(macd:12,26,9)")), _raises(lambda: machine("sma:20(atr:14:line)")), _raises(lambda: machine("sma:20(atr:14~sSPY)")),
                _raises(lambda: machine("sma:20(consol:20)"))]
    chk("REFUSED BY NAME: ATR of a line (it reads whole candles); a source that reads the money flow, a benchmark or the window; MACD with no line named; "
        "ATR with a line it does not draw; a source line with a source of its own; a line with no candle-by-candle machine", all(refusals), refusals)
    # THE DISTANCE OF A LINE ABOVE ANOTHER (2026-10-21, A~%~B = A / B - 1, a value of the language): the close over its SMA 3 less one, by hand
    m_d, k_d, f_d = line_machine("close~%~sma:3")
    got_d = [m_d.step({"c": c, "v": 1.0, "vw": c, "o": c, "h": c, "l": c, "n": 1})[f_d] for c in (10.0, 11.0, 12.0, 13.0)]
    chk_ok = got_d[:2] == [None, None] and abs(got_d[2] - (12.0 / 11.0 - 1)) < 1e-12 and abs(got_d[3] - (13.0 / 12.0 - 1)) < 1e-12 and k_d == "bar" and f_d == LINE
    chk_ok = chk_ok and ratio_sep("grank~gX(close~%~sma:50)~s/1D") is None and ratio_sep("sma:5(rank~usp500(close~%~sma:50))") is None and split_ratio("rank~usp500(close~%~sma:50)") is None \
        and ratio_sep("rank~usp500(sma:50)~/~rank~usp500(sma:20)") == RATIO_SEP and ratio_sep("sma:20(volume)~/~sma:50(volume)") == RATIO_SEP and ratio_sep("close~%~sma:50") == DIST_SEP   # A RANK ORDERS BY ANY LINE (2026-10-30)
    chk_ok = chk_ok and split_ratio("sma:5(close~%~sma:50)") == (["sma:5"], "close", "sma:50") and join_ratio(["sma:5"], "close", "sma:50", DIST_SEP) == "sma:5(close~%~sma:50)" and ratio_sep("close~/~sma:50") == RATIO_SEP and ratio_sep("sma:50") is None
    print(("PASS  " if chk_ok else "FAIL  ") + "the distance of a line above another: close~%~sma:3 = close / SMA 3 - 1 (none before the average); the grammar splits and joins it under an outer chain; the two separators told apart")
    if not chk_ok:
        fails.append("distance")
    # THE LINE'S GRAMMAR BY ITS STRUCTURE (2026-11-04): derivations on derivations by construction
    def chk2(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    SP, TG = "~sSPY@2018-01-02/1D", "~s/1D"
    inner_ = "close" + TG + "~/~sma:1" + SP
    R = "sma:1(" + inner_ + ")~/~sma:50(" + inner_ + ")"
    chk2("A STUDY'S LINE PARSES: SMA 1 of (close / SPY's SMA 1) over SMA 50 of the same ratio is a ratio of two machines, each over a ratio; every side one size; its base bare; the securities it reads both named",
         split_ratio(R) == ([], "sma:1(" + inner_ + ")", "sma:50(" + inner_ + ")") and ratio_sep(R) == RATIO_SEP and split_source(R) == ("sma:1(close~/~sma:1)~/~sma:50(close~/~sma:1)", None, "1D") and securities(R) == {None, "SPY@2018-01-02"},
         (split_ratio(R), split_source(R), securities(R)))
    chk2("the separator is the one at its own level: a distance of two machines over ratios is a distance; a machine over it, the distance still; a fact's parentheses keep their own",
         ratio_sep("sma:1(a~/~b)~%~c") == DIST_SEP and ratio_sep("sma:1(a~%~b)~/~c") == RATIO_SEP and ratio_sep("ema:9(sma:1(a~/~b)~%~c)") == DIST_SEP and ratio_sep("rank~usp500(close~%~sma:50)") is None
         and ratio_sep("sma:20(rank~usp500(close~%~sma:50))") is None and split_ratio("rank~usp500(close~%~sma:50)") is None and ratio_sep("sma:50") is None)
    three = "ema:2(sma:2(close~/~sma:2)~/~sma:3(close~/~sma:2))~%~sma:2(close)"
    bars3 = [{"c": c_, "h": c_, "l": c_} for c_ in (10.0, 12.0, 11.0, 13.0, 15.0, 14.0, 16.0, 17.0)]
    m_in, k_in, o_in = line_machine("close~/~sma:2")
    r_col = [_feed(m_in, k_in, b_)[o_in] for b_ in bars3]
    s2, s3, e2, s2b = (outers_of([x_]) for x_ in ("sma:2", "sma:3", "ema:2", "sma:2"))   # each machine by hand, stepped on its line's values (over)
    want3 = []
    for v_, b_ in zip(r_col, bars3):
        a_, c_ = over(s2, [v_])[0], over(s3, [v_])[0]
        want3.append(two_lines(over(e2, [two_lines(a_, c_)])[0], over(s2b, [b_["c"]])[0], True))
    m3, k3, f3 = line_machine(three)
    got3 = [_feed(m3, k3, b_)[f3] for b_ in bars3]
    chk2("A THREE-DEEP NEST: a distance of (EMA of (a ratio of two SMAs of a ratio)) above an SMA steps as those machines stepped by hand; it reads closes alone", got3 == want3 and got3[-1] is not None and f3 == LINE and not reads_bars(three) and line_values(three, [b_["c"] for b_ in bars3]) == want3, (got3, want3))
    chk2("A WHOLE LINE'S CHANGE IS THE CHANGE OF THAT LINE, as the page writes it and the engine reads it: a ~d after a two-line value is a machine over it; a side's own change is in parentheses; a source stays on the sides",
         split_ratio("close~/~sma:5~d") == (["~d"], "close", "sma:5") and split_ratio("close~/~(sma:5~d)") == ([], "close", "(sma:5~d)") and split_ratio("sma:3(close~/~sma:5)~d") == (["~d", "sma:3"], "close", "sma:5")
         and split_source("close" + TG + "~/~sma:5" + TG + "~d") == ("close~/~sma:5~d", None, "1D") and join_ratio(["~d", "sma:3"], "close", "sma:5") == "sma:3(close~/~sma:5)~d" and split_deriv("close~/~sma:5~d") == ("close~/~sma:5", 1))
    md, kd, o_md = line_machine("close~/~sma:2~d")
    me, ke, o_me = line_machine("close~/~sma:2")
    vals_ = [_feed(me, ke, b_)[o_me] for b_ in bars3]
    chk2("... stepped: each value minus the one before it", [_feed(md, kd, b_)[o_md] for b_ in bars3] == _diff(vals_), vals_)
    chk2("A MACHINE TAKES ANY LINE: an average of a change, its source after it or inside it (one reading), a ratio with its source after the machine read there as one line; a line that reads whole candles still says so",
         _run("sma:2(close~d)", [{"c": 1.0}, {"c": 3.0}, {"c": 7.0}])[-1] == 3.0 and split_source("sma:5(close" + TG + ")") == ("sma:5(close)", None, "1D") and split_source("sma:5(close)" + TG) == ("sma:5(close)", None, "1D")
         and split_ratio("sma:5(close~/~sma:2)" + TG) is None and split_source("sma:5(close~/~sma:2)" + TG) == ("sma:5(close~/~sma:2)", None, "1D") and reads_bars("sma:5(volume)") and reads_bars("close~/~sma:5(volume)") and not reads_bars("sma:5(ema:3)"))
    chk2("A LINE IS ONE FACT, A SOURCE ANOTHER: beta (a benchmark's line) is a line a ratio's side can be and no source; an SMA is both; a machine over the view's window or the money flow is neither; one whose columns follow its numbers (the spectrum) is neither; and an SMA over beta is refused in words as a source, typed",
         is_line("beta") and not is_source("beta") and is_line("sma") and is_source("sma") and is_line("macd") and is_source("macd") and not is_line("rvwap") and not is_source("rvwap") and not is_line("offex") and not is_source("offex") and not is_line("spectrum")
         and all(is_line(n_) for n_ in BENCH_NEEDS) and not any(is_source(n_) for n_ in BENCH_NEEDS) and all(is_source(n_) == is_line(n_) for n_ in REGISTRY if n_ not in BENCH_NEEDS)
         and _raises_as(lambda: machine("sma:20(beta:252)"), BeyondCandles) and not _raises(lambda: machine("sma:20(close)")) and not _raises(lambda: machine("beta:252~/~close")))
    chk2("a bare group reads as what it holds; a ratio of a ratio; a tag after a group refused", ratio_sep("(a~/~b)") == RATIO_SEP and split_ratio("(close~/~sma:2)~/~sma:3") == ([], "(close~/~sma:2)", "sma:3") and machine("(close~/~sma:2)~/~sma:3")[0] is not None
         and spec_name("(sma:5)") == "sma" and _raises(lambda: split_source("(close~/~sma:2)" + TG)))
    bad = {"three lines at one level": "a~/~b~/~c", "a separator with no side": "a~/~", "parentheses that do not close": "sma:5(close", "a closing one too many": "sma:5)", "text after a closing parenthesis": "sma:5(close)zz",
           "two sizes": "close~s/1D~/~close~s/1W", "a source twice": "sma:5(close" + TG + ")" + TG}
    said = {}
    for k_, s_ in bad.items():
        try:
            split_source(s_)
            split_of(s_)
            said[k_] = None
        except ValueError as ex_:
            said[k_] = str(ex_)
    chk2("A REFUSAL IS IN WORDS, NEVER THE SPEC: three lines at one level, an empty side, parentheses that do not close, text after them, two sizes, a source said twice", all(said.values()) and not any(("~" in v_ or s_ in v_) for (k_, s_), v_ in zip(bad.items(), said.values())), said)
    # THE CHART READS A NESTED RATIO WHERE EACH SIDE LIVES (the seam with the engine's Sourced, the rule_strategy rig's same line): hand series, Y missing one candle
    x_c, y_c = [10.0, 11.0, 13.0, 12.0, 10.0, 9.0, 12.0, 14.0], [10.0, 10.0, 8.0, 10.0, None, 10.0, 5.0, 10.0]
    ends_ = [(k + 1) * 100 for k in range(8)]
    tape_ = {"X": [{"t": e_ - 100, "tEnd": e_, "c": v_} for e_, v_ in zip(ends_, x_c)], "Y": [{"t": e_ - 100, "tEnd": e_, "c": v_} for e_, v_ in zip(ends_, y_c) if v_ is not None]}
    seam = "sma:1(close~sX/1D~/~close~sY/1D)~/~sma:2(close~sX/1D~/~close~sY/1D)"
    calls_ = []

    def stub_indicators(specs, ticker=None, res=None, **_kw):
        calls_.append((specs[0], ticker, res))
        return {"cols": {specs[0]: _run(specs[0], tape_[ticker])}, "meta": {}}
    was_ = globals()["indicators"], globals()["series_candles"]
    globals()["indicators"], globals()["series_candles"] = stub_indicators, (lambda tk, g, r, t0, t1, e, o: tape_[tk])
    try:
        ends_got, col_got = _ratio_at_ends(seam, split_ratio(seam), "1D", [], None, None, None, None, None)
    finally:
        globals()["indicators"], globals()["series_candles"] = was_
    both = [(e_, x_ / y_) for e_, x_, y_ in zip(ends_, x_c, y_c) if y_ is not None]
    sm2 = [None] + [(both[j][1] + both[j - 1][1]) / 2 for j in range(1, len(both))]
    want_ends = [e_ for e_, _v in both]
    want_col = [(v_ / s_ if s_ else None) for (_e, v_), s_ in zip(both, sm2)]
    chk2("THE CHART'S NESTED RATIO: each source read where it lives at every depth (X and Y each asked of their own series), the inner ratio at the ends both have, each machine stepped once per ratio, the outer ratio of those: the same numbers by hand",
         ends_got == want_ends and all((a_ is None and b_ is None) or (a_ is not None and b_ is not None and abs(a_ - b_) < 1e-12) for a_, b_ in zip(col_got, want_col))
         and {c_[1] for c_ in calls_} == {"X", "Y"} and len(calls_) == 4 and {c_[2] for c_ in calls_} == {split_source(seam)[2]}, (ends_got, col_got, want_col, calls_))
    was_v = globals()["series_candles"], dq._load, globals()["_kept_values"]
    globals()["series_candles"], dq._load = (lambda tk, g, r, t0, t1, e, o: [c_ for c_ in tape_[tk] if t0 is None or c_["t"] >= t0]), (lambda: {})
    globals()["_kept_values"] = lambda spec, tk, r, e, cands: _runs(spec, cands)   # a side's machine over the series it is handed (the store's kept values stand aside on hand candles)
    try:
        nest_ = "sma:3(close~/~sma:2)"
        whole_ = indicators([nest_], ticker="X", res=XT.size_named(1, "day"))["cols"][nest_]
        late_ = indicators([nest_], ticker="X", res=XT.size_named(1, "day"), t0=ends_[4] - 100)["cols"][nest_]
    finally:
        globals()["series_candles"], dq._load, globals()["_kept_values"] = was_v
    chk2("A RATIO READS AS MUCH AS IT NEEDS: an SMA over a ratio asked from a later candle is its whole history's at every candle asked - never warmed up at the view's edge, as a rule reads it",
         len(late_) == 4 and late_ == whole_[4:] and late_[0] is not None, (whole_, late_))
    moved_, kept_out_ = _two_views()
    chk2("A LINE'S VALUE DOES NOT DEPEND ON THE VIEW: every line the vocabulary offers (each machine at its usual numbers, a line of a line, ratios and distances with and without a size, a ratio of two securities, a group's fact and lines over it) asked over the whole history and from a later candle is equal at every candle they share; the lines left out each named with why",
         not moved_ and set(kept_out_) == set(VIEW_FREE_NOT), (moved_, sorted(set(kept_out_) ^ set(VIEW_FREE_NOT))))
    was_o = globals()["series_candles"], dq._load
    globals()["series_candles"], dq._load = (lambda tk, g, r, t0, t1, e, o: tape_[tk]), (lambda: {})
    try:
        on_name =indicators(["$others", "close~/~othersgeo", "sma:5(othersgeo)"], ticker="X", group=None, res=XT.size_named(1, "day"))
    finally:
        globals()["series_candles"], dq._load = was_o
    chk2("EACH MEMBER \u00f7 THE OTHERS ASKED OF A NAME'S CHART answers its words at the spec that asked (the pane says them), and no line of it; a member's leaf outside each is refused in its words, at any depth",
         (on_name["meta"].get("$others") or {}).get(_said.KEY) == NO_EACH and not any(k_.startswith("$others") for k_ in on_name["cols"])
         and all((on_name["meta"].get(sp_) or {}).get(_said.KEY) == NOT_ALONE % MEMBER_LEAVES["othersgeo"] for sp_ in ("close~/~othersgeo", "sma:5(othersgeo)")),
         (on_name["meta"], sorted(on_name["cols"])))
    # EACH IS WRITTEN OUTERMOST: one spelling for one fact - a machine over an each, a ratio of two, a change of one; its source after it; what has no one meaning refused in words
    lifts_ = {"sma:20($others)": "each(sma:20(close~/~othersgeo))", "sma:20(sma:20($others))": "each(sma:20(sma:20(close~/~othersgeo)))", "sma:20(each(close))~/~sma:20(each(othersgeo))": "each(sma:20(close)~/~sma:20(othersgeo))", "each(sma:20(close))~/~each(sma:20(othersgeo))": "each(sma:20(close)~/~sma:20(othersgeo))",
              "$others~d": "each(close~/~othersgeo~d)", "sma:20($others)~s/1W": "each(sma:20(close~/~othersgeo))~s/1W"}
    refused_ = {"each(close)~/~close": _EACH_BOTH, "each(each(close))": _EACH_ONE, "rank~usp500(each(close))": _EACH_FACT}
    said_ = {}
    for sp_, why_ in refused_.items():
        try:
            resolve(sp_)
        except ValueError as ex_:
            said_[sp_] = str(ex_)
    chk2("EACH IS WRITTEN OUTERMOST: a machine over the preset is the each of the machine (sma:20 of it is each(sma:20(close / the others' geometric average))), a ratio of two eaches the each of the ratio, a change inside; an each beside a name's line, an each of an each and a rank of an each refused in words",
         all(resolve(a_) == b_ for a_, b_ in lifts_.items()) and said_ == refused_, ({a_: resolve(a_) for a_ in lifts_}, said_))
    chk2("A PRESET SHOWS ITS WORDS: each member ÷ the others says what it is made of, its own name never standing for itself", made_of("$others") == "for each member: (close / the geometric average of the others)", made_of("$others"))
    chk2("A MEMBER'S MACHINE READS ITS CANDLES AND ITS GROUP ALONE: the others' geometric average a level the member's machine reads, a benchmark, the money flow or a window refused in words; read alone it is refused",
         member_machine("close~/~othersgeo")[2] == LINE and _raises(lambda: member_machine("rspy:0")) and _raises(lambda: member_machine("cmffine:20")) and member_machine("cmf:20")[1] == "bar" and _raises(lambda: fact("close~/~othersgeo"))
         and read_by_change("each(sma:20(close~/~othersgeo))") and read_by_change("each(sma:20(close)~/~sma:20(othersgeo))") and not read_by_change("each(rsi:14)") and not read_by_change("each(close~%~othersgeo)"))
    # A LAYER'S LINES ARE THE REPLY'S OWN FACT FOR THE SPEC THAT ASKED: on a hand group of three (its order B, A, C), the members' layer, each
    # member over the others at the chart's candles and at a set size of its own, and the spectrum - each reply names its members (the
    # spectrum its lines) under the spec that asked, in their order, and its columns are exactly that spec and each of them; the reply holds
    # no list beside the specs
    import group_line as GL_r
    day_r, week_r = XT.size_named(1, "day"), XT.size_named(1, "week")
    bar_r = lambda t_, e_, c_: {"t": t_, "tEnd": e_, "o": c_, "h": c_ + 1.0, "l": c_ - 1.0, "c": c_, "v": 100.0}
    tape_r = {day_r: [bar_r(k * 100, (k + 1) * 100, 10.0 + k) for k in range(10)], week_r: [bar_r(0, 500, 14.0), bar_r(500, 1000, 19.0)]}
    order_r = ["B", "A", "C"]
    in_r = lambda n_: [1 if k_ < n_ // 2 else 0 for k_ in range(n_)]                  # B, A, C in force over the first half, out of it after - held then by another group
    layer_r = lambda recipe, avg, r_, t0, t1, eth: {"members": list(order_r), "m": [[float(i_ + 1)] * len(tape_r[r_]) for i_ in range(len(order_r))],
                                                     "in": [in_r(len(tape_r[r_])) for _ in order_r], "by": [[None if f_ else 0 for f_ in in_r(len(tape_r[r_]))] for _ in order_r], "held": ["the other group"]}
    group_r = {"recipe": {"kind": "rank"}, "avg": "hold", "tickers": list(order_r), "set": "full", "floor": 0}
    sp_wk = "$others~s/" + week_r
    each_r = lambda recipe, avg, r_, line_, t0, t1, eth: layer_r(recipe, avg, r_, t0, t1, eth)
    was_r = globals()["series_candles"], dq._load, GL_r.each, GL_r.member_lines
    globals()["series_candles"], dq._load, GL_r.each, GL_r.member_lines = (lambda tk, g, r_, t0, t1, e, o: tape_r[r_]), (lambda: {}), each_r, layer_r
    REGISTRY["rigladder"], PARAMS["rigladder"] = REGISTRY["spectrum"], PARAMS["spectrum"]   # a machine with a ladder of its own, named by no line written for it
    try:
        got_r = indicators(["$others", sp_wk, "members", "spectrum:5", "rigladder:5"], ticker=None, group=group_r, res=day_r)
    finally:
        globals()["series_candles"], dq._load, GL_r.each, GL_r.member_lines = was_r
        REGISTRY.pop("rigladder", None); PARAMS.pop("rigladder", None)
    named_r = lambda sp_, k_: ((got_r["meta"].get(sp_) or {}).get(k_))
    under_r = lambda sp_: sorted(k_ for k_ in got_r["cols"] if k_.startswith(sp_ + ":"))
    lines_r = list(REGISTRY["spectrum"][2]([5]))
    chk2("A LAYER'S LINES ARE THE REPLY'S OWN FACT FOR THE SPEC THAT ASKED: each member over the others at the chart's candles and at a set size of its own, and the members' layer, "
         "each name its members under the spec that asked in the group's order, each member's line, whether it is in force at each candle and who held it out of force, under that spec "
         "(and a source's at its own candles); the spectrum names its lines under its spec, the "
         "ladder's order, the columns exactly those, and so does a machine with a ladder of its own by the registry's fact alone (its outputs a function of its parameters), "
         "a machine of fixed outputs never; no list of members beside the specs",
         all(named_r(sp_, "members") == order_r and under_r(sp_) == sorted(sp_ + ":" + m_ + x_ for m_ in order_r for x_ in ("", ":in", ":by")) for sp_ in ("$others", sp_wk, "members"))
         and named_r("spectrum:5", "lines") == lines_r and under_r("spectrum:5") == sorted("spectrum:5:" + o_ for o_ in lines_r)
         and named_r("rigladder:5", "lines") == lines_r and under_r("rigladder:5") == sorted("rigladder:5:" + o_ for o_ in lines_r)
         and not any(lines_named(n_) for n_ in ("sma", "boll", "macd")) and lines_named("spectrum")
         and all(len(got_r["cols"][sp_wk + ":" + m_]) == len(tape_r[day_r]) for m_ in order_r) and "members" not in got_r
         and all(named_r(sp_, "held") == ["the other group"] and got_r["cols"][sp_ + ":" + m_ + ":in"][0] == 1 and got_r["cols"][sp_ + ":" + m_ + ":by"][-1] == 0
                 for sp_ in ("$others", "members") for m_ in order_r)
         and all(got_r["cols"][sp_wk + ":" + m_ + ":in"][-1] == 0 and got_r["cols"][sp_wk + ":" + m_ + ":by"][-1] == 0 and named_r(sp_wk, "held") == ["the other group"] for m_ in order_r),
         ({k_: v_ for k_, v_ in got_r["meta"].items()}, sorted(got_r["cols"]), sorted(got_r)))
    # A LINE'S REACH (2026-11-04): stepped over only the slots it says it can reach, a line's value at a candle is the whole history's - on series with gaps, a candle with no range, a candle with no volume
    import random as _rnd
    rnd_ = _rnd.Random(7)

    def series_(n_, gaps_):
        out_, px_ = [], 50.0
        for k_ in range(n_):
            px_ = max(1.0, px_ * (1 + rnd_.uniform(-0.04, 0.04)))
            if rnd_.random() < gaps_:
                out_.append({"o": None, "h": None, "l": None, "c": None, "v": None, "vw": None})
                continue
            hi_, lo_ = px_ * (1 + rnd_.uniform(0, 0.02)), px_ * (1 - rnd_.uniform(0, 0.02))
            if rnd_.random() < 0.05:
                hi_ = lo_ = px_
            vol_ = 0.0 if rnd_.random() < 0.05 else rnd_.uniform(1, 9)
            out_.append({"o": px_, "h": hi_, "l": lo_, "c": px_, "v": vol_ if vol_ else None, "vw": px_ if vol_ else None})
        return out_

    def wrong_(spec_, series_list, r_):
        """Where stepping `spec_` over only the slots holding its last r_ candles with a close and a volume (back past any slot without one) differs from its whole history, on these
        series: [(where, whole, reached)]."""
        bad_ = []
        for bars_ in series_list:
            mw_, kw_, o_w = line_machine(spec_)
            whole_ = [_feed(mw_, kw_, b_)[o_w] for b_ in bars_]
            full_ = [k_ for k_, b_ in enumerate(bars_) if b_["c"] is not None and b_["v"] is not None]
            for j_ in range(0, len(bars_), 3):
                mr_, kr_, o_r = line_machine(spec_)
                held_ = [k_ for k_ in full_ if k_ <= j_]
                a_ = min(max(0, j_ - r_ + 1), held_[-r_] if len(held_) >= r_ else 0)
                last_ = None
                for b_ in bars_[a_:j_ + 1]:
                    last_ = _feed(mr_, kr_, b_)[o_r]
                if not ((last_ is None and whole_[j_] is None) or (last_ is not None and whole_[j_] is not None and abs(last_ - whole_[j_]) < 1e-9)):
                    bad_.append((j_, whole_[j_], last_))
        return bad_
    runs_ = [series_(150, 0.0), series_(150, 0.15), series_(150, 0.4)]
    lines_ = ["close", "open", "high", "low", "volume", "dollars", "flow", "ibs", "sma:1", "sma:7", "sum:1(flow)", "sum:9(dollars)", "ret:1", "ret:8", "cmf:1", "cmf:4", "cmf:12", "close~d", "sma:3~d~d", "sma:5(ret:8)", "sma:3(sum:4(flow))", "ret:3(sma:4)",
              "lag:6", "std:5", "sma:1(dollars)", "sma:7(dollars)", "sma:3(sma:4(dollars))", "sma:5(dollars)~/~sma:9(dollars)", "std:4(ret:1)", "ret:6(lag:3)", "std:3(ret:1)~/~std:8(ret:1)", "close~%~sma:6", "sum:5(flow)~/~sum:5(dollars)", "sma:2(close~/~sma:3)", "(close~/~sma:2)~/~sma:5", "sma:2(close~/~sma:3)~/~sma:6(close~/~sma:3)", "close~/~sma:4~d", "sma:3(close~%~ret:2)"]
    fails_r = {s_: wrong_(s_, runs_, reach(s_))[:2] for s_ in lines_ if reach(s_) is None or wrong_(s_, runs_, reach(s_))}
    chk2("A LINE'S REACH: every machine that states one, alone, under another, in a ratio, with a change: stepped over only the slots holding that many of its candles with a value it is its whole history's, on series with gaps, a candle with no range and one with no volume", not fails_r, fails_r)
    def slots_only_(spec_, series_list, r_):
        """Where stepping `spec_` over only its last r_ SLOTS differs from its whole history: [(where, whole, read)]."""
        bad_ = []
        for bars_ in series_list:
            mw_, kw_, o_w = line_machine(spec_)
            whole_ = [_feed(mw_, kw_, b_)[o_w] for b_ in bars_]
            for j_ in range(0, len(bars_), 3):
                mr_, kr_, o_r = line_machine(spec_)
                last_ = None
                for b_ in bars_[max(0, j_ - r_ + 1):j_ + 1]:
                    last_ = _feed(mr_, kr_, b_)[o_r]
                if not ((last_ is None and whole_[j_] is None) or (last_ is not None and whole_[j_] is not None and abs(last_ - whole_[j_]) < 1e-9)):
                    bad_.append((j_, whole_[j_], last_))
        return bad_
    counted_ = {s_: len(slots_only_(s_, runs_[1:], reach(s_))) for s_ in ("sma:7", "sum:9(dollars)", "std:5", "ret:8", "lag:6", "sma:5(ret:8)")}
    chk2("A WINDOW OF n IS n VALUES, NEVER n SLOTS (indicators.Over): on series with gaps each of these read over only as many slots as its reach differs from its whole history - a slot with no value is no step, so the reader reads back past it - and over the slots holding that many values it is equal (above); red if a machine counts an empty slot as a step",
         all(counted_.values()), counted_)
    chk2("reach by its structure: a machine over a line, the two together less the candle they share (SMA 5 of a return over 21: 26, not 22); a ratio the larger side; a change one more; the number is the line's",
         reach("sma:5(ret:21)") == 26 and reach("sum:21(flow)") == 21 and reach("close~%~sma:50") == 50 and reach("sma:50~d") == 51 and reach("ret:21") == 22 and reach("sum:5(flow)~/~sum:9(dollars)") == 9 and reach("close") == 1 and reach("$netflow:21") == 21 and reach("$smadist:50") == 50 and reach("$mom121:21,5") == 27,
         [reach(x) for x in ("sma:5(ret:21)", "sum:21(flow)", "close~%~sma:50", "sma:50~d")])
    chk2("A LINE WITH NO REACH SAYS SO: what keeps its past, carries across a gap or counts only the candles it saw; a source, a universe's or a group's fact, a column, a strategy; under a machine or on a side too",
         all(reach(x) is None for x in ("ema:5", "rsi:14", "atr:14", "adx:14", "kama:10", "wma:5", "hull:9", "rangepct:21", "chop:14", "wiggle", "streak:2", "beta:63", "macd:12,26,9", "sma:5(ema:3)", "close~/~ema:5", "sma:5~s/1D", "close~s/1D~/~sma:5~s/1D", "rank~usp500(sma:5)", "sma:3(macd:12,26,9:hist)", "rule:x", "nosuch:3")))
    teeth = {"range % counts the candles it saw": wrong_("rangepct:5", runs_[1:], 5), "an EMA keeps its past": wrong_("ema:5", runs_[:1], 5), "a WMA of 5 values read over 4": wrong_("wma:5", runs_[1:], 4), "too short a reach": wrong_("sma:5(ret:8)", runs_[:1], 9)}
    chk2("THE RIG CATCHES A FALSE REACH: each of these, given one, differs from its whole history - so a wrong statement in the table fails here", all(teeth.values()), {k_: len(v_) for k_, v_ in teeth.items()})
    chk2("A LINE IN WORDS: a machine, a source, a ratio at any depth, a rank, a change, a preset by its words; nothing the language writes left in them",
         spoken("sma:20(volume)") == "SMA 20 of volume" and spoken("sma:200" + SP) == "SPY's SMA 200 at 1 day candles" and spoken("close~/~sma:50") == "(close / SMA 50)" and spoken("close~d") == "change of close" and spoken("rank~usp500(sma:50(dollars))") == "rank in S&P 500 by average dollar volume 50"
         and "~" not in spoken(R) and "SPY" in spoken(R) and spoken("((") == "this line", spoken(R))
    said_ = [made_of("sum:21(flow)"), made_of("close~%~(sum:21(dollars)~/~sum:21(volume))"), spoken("nvwap"), spoken("sma:20(each(othersgeo))"), spoken("ema:4(sma:3(each(close)))"), spoken("rsi:14(each(close))~d"), spoken("each(close)")]
    chk2("WORDS, ONE OWNER: a part of the candle and every machine by their words (WORDS), a number where they say n, never their keys; a line over a line for each member wears the each's words around the whole line, at any depth, never glued after a machine's",
         said_ == ["sum over 21 candles of money flow", "(close % above (sum over 21 candles of dollar volume / sum over 21 candles of volume))", "VWAP (net $)", "for each member: SMA 20 of the geometric average of the others",
                   "for each member: EMA 4 of SMA 3 of close", "for each member: change of RSI 14 of close", "for each member: close"]
         and all(WORDS[k] for k in REGISTRY if k in ("open", "high", "low", "close", "volume", "dollars", "flow")), said_)
    usual_ = {k: ",".join(str(p[1]) for p in PARAMS.get(k, [])) for k in REGISTRY}
    keyed_ = {k: t for k, t in ((k, spoken(k + (":" + n if n else ""))) for k, n in usual_.items()) if any(w.lower() in REGISTRY and w not in WORDS.get(w.lower(), "").split() for w in re.findall(r"[A-Z][A-Z0-9]+", t))}
    chk2("EVERY MACHINE HAS WORDS, AND NO KEY IN CAPITALS IS SAID FOR THEM: each machine of the registry is in WORDS; each said at its usual numbers holds no machine's key in capitals outside that machine's own words (LAG 21, RET 1)",
         not (set(REGISTRY) - set(WORDS)) and not keyed_ and made_of("$mom121:231,21") == "return 231 of the value 21 candles back" and spoken("lag:21") == "the value 21 candles back", {"no words": sorted(set(REGISTRY) - set(WORDS)), "keyed": keyed_, "12-1": made_of("$mom121:231,21")})
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
