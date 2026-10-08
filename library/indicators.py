"""The indicator layer (L2): every chart indicator computed ON THE SERVER, per candle, at any resolution.

[[server-computes-client-renders]]: the browser asks /indicators for the same (ticker | group, res,
window) it asked /candles for, plus a spec list, and receives one value per candle — arrays aligned to
the candle index. It draws them; it computes nothing.

THE UNIT CONTRACT: an indicator's period is either
  - candle-width based (`b`): N candles at the shown resolution. Computed by running the indicator
    over the candle series itself (a 20b EMA on 5m candles is a 20-candle EMA).
  - day based (`d`): N SESSIONS. Computed over the daily session series and LANDED on each candle:
      * a daily-family candle (1D/1W/1M) carries the value as of its LAST session (all its sessions
        are complete — the last bucket is server-truncated at the window end);
      * an intraday candle carries the state through the last COMPLETED session, stepped once with
        the day's PARTIAL session up to and including this candle (running open/high/low, current
        close) — everything known at that bar, nothing after it. A 200d EMA on a 5m chart is the
        real 200-session EMA as it stood at that minute, never a 200-candle one, never tomorrow's.
Every indicator is a streaming STATE MACHINE (step(bar) -> value); the unit only chooses which bars
it eats. That is what makes the two units, the partial-session extension and warm-up one code path.

Spec grammar: `name:params unit` — "ema:20b", "ema:200d", "sma:50d", "rsi:14b", "atr:14d",
"macd:12,26,9b". Output column names are the specs (macd fans out to spec+":line|sig|hist";
spectrum — the EMA spectrum, its param = the MAX period — fans to spec+":<period>" for every
period in its geometric ladder, so the column SET follows the param, not the name; align:126b —
the same ladder collapsed to the aligned-pair FRACTION — fans to spec+":v|hi|lo", hi/lo being the
value only above / at-or-below the 0.5 majority, so the pane paints the state without client math).
The whole-series swing family (the swings chip, the swing readers) lives in swings.py and readers.py; the registry below composes
their grammars. Formulas replicate the browser's (emaSeries/smaSeries/rsiSeries/atrSeries/macdSeries — the parity
targets): EMA seeded by the SMA of the first p values, gaps carry the last value; Wilder RSI seeded on
the first change; Wilder ATR seeded by the mean of the first p true ranges; MACD = EMA(f)-EMA(s),
signal = EMA(sig) of the line, hist = line - signal.
"""

import math
import re

import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
import readers as _rd
import swings as _sw

INTRA_IM = _c.INTRA_IM


# ---------------------------------------------------------------- the state machines --------------
class EMA:
    """Seeded by the SMA of the first `p` values (null while warming); a null bar carries the last value."""
    def __init__(self, p):
        self.p, self.k, self.e, self.run, self.n = p, 2.0 / (p + 1), None, 0.0, 0

    def copy(self):
        o = EMA(self.p); o.e, o.run, o.n = self.e, self.run, self.n; return o

    def step(self, v):
        if v is None:
            return self.e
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
        return {str(p): m.step(v) for p, m in self.ms}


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
    """Mean of the non-null values among the last `p` bars, defined once `p` bars have passed."""
    def __init__(self, p):
        self.p, self.buf, self.seen = p, [], 0

    def copy(self):
        o = SMA(self.p); o.buf, o.seen = list(self.buf), self.seen; return o

    def step(self, v):
        self.buf.append(v); self.seen += 1
        if len(self.buf) > self.p:
            self.buf.pop(0)
        if self.seen < self.p:
            return None
        vals = [x for x in self.buf if x is not None]
        return sum(vals) / len(vals) if vals else None


class BOLL:
    """BOLLINGER BANDS: mid = the mean of the non-null closes among the last `p` bars, up / lo = mid +- k
    POPULATION standard deviations of those same closes (Bollinger's own definition: divisor N); defined once `p` bars have
    passed and at least two closes are in the window. Fan {mid, up, lo}."""
    def __init__(self, p, k):
        self.p, self.k, self.buf, self.seen = p, k, [], 0

    def copy(self):
        o = BOLL(self.p, self.k); o.buf, o.seen = list(self.buf), self.seen; return o

    def step(self, v):
        self.buf.append(v); self.seen += 1
        if len(self.buf) > self.p:
            self.buf.pop(0)
        vals = [x for x in self.buf if x is not None]
        if self.seen < self.p or len(vals) < 2:
            return {"mid": None, "up": None, "lo": None}
        m = sum(vals) / len(vals)
        sd = (sum((x - m) ** 2 for x in vals) / len(vals)) ** 0.5
        return {"mid": m, "up": m + self.k * sd, "lo": m - self.k * sd}


class RSI:
    """Wilder RSI: average gain/loss seeded on the first change, then (avg*(p-1)+x)/p."""
    def __init__(self, p):
        self.p, self.prev, self.ag, self.al, self.last = p, None, None, None, None

    def copy(self):
        o = RSI(self.p); o.prev, o.ag, o.al, o.last = self.prev, self.ag, self.al, self.last; return o

    def step(self, v):
        if v is None or self.prev is None:
            self.prev = v if v is not None else self.prev
            return self.last                                     # a null bar (or the very first) carries the last value
        ch = v - self.prev
        g, l = max(0.0, ch), max(0.0, -ch)
        self.ag = g if self.ag is None else (self.ag * (self.p - 1) + g) / self.p
        self.al = l if self.al is None else (self.al * (self.p - 1) + l) / self.p
        self.last = 100.0 if self.al == 0 else 100.0 - 100.0 / (1.0 + self.ag / self.al)
        self.prev = v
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
        h, l, c = bar.get("h"), bar.get("l"), bar.get("c")
        if h is None:
            h = c
        if l is None:
            l = c
        pc = self.pc
        if c is not None:
            self.pc = c
        if h is None or l is None or pc is None:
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
        sg = self.sig.step(line)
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
            flow = (((c - l) - (h - c)) / (h - l)) * v * c
        if self.cum:
            self.acc += flow
            return self.m.step(self.acc)
        return self.m.step(flow)


class WMA:
    """Linearly-weighted MA (newest weighs most): null during warm-up; a window with a null carries the
    last value (the browser's wmaSeries)."""
    def __init__(self, p):
        self.p, self.buf, self.last = max(1, p), [], None

    def copy(self):
        o = WMA(self.p); o.buf, o.last = list(self.buf), self.last; return o

    def step(self, v):
        self.buf.append(v)
        if len(self.buf) > self.p:
            self.buf.pop(0)
        if len(self.buf) < self.p:
            return None
        if any(x is None for x in self.buf):
            return self.last
        num = sum(x * (k + 1) for k, x in enumerate(self.buf))       # oldest weight 1 … newest weight p
        den = self.p * (self.p + 1) / 2
        self.last = num / den
        return self.last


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
        d = (2 * f - s) if (f is not None and s is not None) else None
        return self.out.step(d)


class KAMA:
    """Kaufman adaptive MA (the browser's kamaSeries): efficiency ratio = |net move| / path over `p` bars
    gates the speed between the 2-bar and 30-bar EMA constants; seeded at the first bar with `p` fully
    priced bars behind it; a null bar (or a window with a null) carries the last value."""
    def __init__(self, p):
        self.p, self.hist, self.k = p, [], None                       # hist: the last p+1 values (Nones kept)

    def copy(self):
        o = KAMA(self.p); o.hist, o.k = list(self.hist), self.k; return o

    def step(self, v):
        self.hist.append(v)
        if len(self.hist) > self.p + 1:
            self.hist.pop(0)
        if v is None:
            return self.k
        if self.k is None:
            if len(self.hist) == self.p + 1 and all(x is not None for x in self.hist[:-1]):
                self.k = v
                return self.k
            return None
        if len(self.hist) < self.p + 1 or any(x is None for x in self.hist):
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
        v, c = bar.get("v"), bar.get("c")
        if v is None or c is None or v <= 0:
            return (self.sd / self.sw) if self.sw > 0 else None
        p = _c.vwap_of(bar.get("vw"), v, "the VWAP line")
        self.sw += v; self.sd += p * v
        return self.sd / self.sw


class RANGEPCT:
    """THE TYPICAL DAY'S RANGE over the last n bars, in percent of the price: the mean of true range / close - the x ATR swing
    unit's own arithmetic (swings.trail_atr_pct, the same numbers bar for bar - a rig holds them equal) with the window a parameter
    (the unit itself is 63). The building block of the ratio that separated the swing turn's trades."""
    def __init__(self, n):
        self.n, self.prev, self.q, self.sm = max(1, n), None, [], 0.0

    def copy(self):
        o = RANGEPCT(self.n); o.prev, o.q, o.sm = self.prev, list(self.q), self.sm; return o

    def step(self, bar):
        c = bar.get("c"); h = bar.get("h"); l = bar.get("l")
        h = c if h is None else h; l = c if l is None else l
        if c is not None and h is not None and l is not None:
            tr = (max(h, self.prev) - min(l, self.prev)) if self.prev is not None else h - l
            self.prev = c
            if c > 0:
                r = tr / c; self.q.append(r); self.sm += r
        while len(self.q) > self.n:
            self.sm -= self.q.pop(0)
        return (100.0 * self.sm / len(self.q)) if len(self.q) >= 5 else None


class DVOL:
    """THE MONEY TRADED PER DAY over the last n bars, in millions of dollars: the mean of volume (served in millions of shares,
    the dataset's unit) x the bar's VWAP (the close when a bar has none); a bar with no volume is skipped, not counted as zero. (NBIS: the dollar volume steps
    up and the turn's trades pay from there): the building block - "$ volume 21 / $ volume 63" and "/ lifetime" are ratio
    indicators over it, the same shape as the range ratios."""
    def __init__(self, n):
        self.n, self.q, self.sm = max(1, n), [], 0.0

    def copy(self):
        o = DVOL(self.n); o.q, o.sm = list(self.q), self.sm; return o

    def step(self, bar):
        v = bar.get("v")
        if v is not None:
            px = _c.vwap_of(bar.get("vw"), v, "$ volume")
            if px is not None:
                d = v * px; self.q.append(d); self.sm += d
        while len(self.q) > self.n:
            self.sm -= self.q.pop(0)
        return (self.sm / len(self.q)) if len(self.q) >= 5 else None


class WIGGLE:
    """THE STOCK'S OWN WIGGLE as a chip, in percent of the price: the running median of true range / close over the whole history
    so far - the x wiggle swing unit (swings.wiggle_pct, the same numbers bar for bar - a rig holds them equal). No parameter."""
    def __init__(self):
        self.prev, self.trs, self.out = None, [], None

    def copy(self):
        o = WIGGLE(); o.prev, o.trs, o.out = self.prev, list(self.trs), self.out; return o

    def step(self, bar):
        import bisect
        c = bar.get("c"); h = bar.get("h"); l = bar.get("l")
        h = c if h is None else h; l = c if l is None else l
        if c is None or h is None or l is None or c <= 0:
            return self.out                                        # a missing bar carries the unit forward
        tr = (max(h, self.prev) - min(l, self.prev)) if self.prev is not None else h - l
        self.prev = c
        bisect.insort(self.trs, tr / c)
        if len(self.trs) >= _sw.WIG_MIN:
            m = len(self.trs) // 2
            self.out = 100.0 * (self.trs[m] if len(self.trs) % 2 else (self.trs[m - 1] + self.trs[m]) / 2)
        return self.out


class CHOP:
    """THE CHOPPINESS INDEX (E. W. Dreiss; TradingView's built-in CHOP): over the last n bars,
    100 * log10(sum of the true ranges / (highest high - lowest low)) / log10(n). The ground covered bar by bar against the box
    the bars ended up in: 100 = all movement, no progress (a range); toward 0 = a straight line. TR = max(h-l, |h-pc|, |pc-l|),
    the first bar's TR = h-l; a closes-only bar uses its close as its range. None until n bars are in, and while the box is flat."""
    def __init__(self, n):
        self.n, self.pc, self.q = max(2, n), None, []

    def copy(self):
        o = CHOP(self.n); o.pc, o.q = self.pc, list(self.q); return o

    def step(self, bar):
        import math
        h, l, c = bar.get("h"), bar.get("l"), bar.get("c")
        if h is None:
            h = c
        if l is None:
            l = c
        if h is None or l is None:
            return None
        pc = self.pc
        tr = (h - l) if pc is None else max(h - l, abs(h - pc), abs(pc - l))
        if c is not None:
            self.pc = c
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
    A closes-only bar uses its close as its high and low; a bar with no close carries the value."""
    def __init__(self, n):
        self.n, self.ph, self.pl = max(2, n), None, None
        self.tr, self.pdm, self.mdm, self.adx = ATR(self.n), WilderAvg(self.n), WilderAvg(self.n), WilderAvg(self.n)

    def copy(self):
        o = ADX(self.n); o.ph, o.pl = self.ph, self.pl
        o.tr, o.pdm, o.mdm, o.adx = self.tr.copy(), self.pdm.copy(), self.mdm.copy(), self.adx.copy(); return o

    def step(self, bar):
        h, l, c = bar.get("h"), bar.get("l"), bar.get("c")
        if c is None:
            return self.adx.out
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
    """Chaikin Money Flow over N candles: Σ(mfm·v)/Σv, mfm = ((c−l)−(h−c))/(h−l) from the candle's own
    h/l/c/v (the browser's cmfSeries): only VALID bars (h>l, v>0) enter the window; the window drops
    entries older than N bars by INDEX; defined once ≥ min(N,5) valid bars are in and Σv > 0."""
    def __init__(self, n):
        self.n, self.i, self.q, self.sm, self.sv = n, -1, [], 0.0, 0.0

    def copy(self):
        o = CMF(self.n); o.i, o.q, o.sm, o.sv = self.i, list(self.q), self.sm, self.sv; return o

    def step(self, bar):
        self.i += 1
        h, l, c, v = bar.get("h"), bar.get("l"), bar.get("c"), bar.get("v")
        if h is not None and l is not None and c is not None and v is not None and v > 0 and h > l:
            m = ((c - l) - (h - c)) / (h - l) * v
            self.q.append((self.i, m, v)); self.sm += m; self.sv += v
        while self.q and self.q[0][0] <= self.i - self.n:
            _, m, v = self.q.pop(0); self.sm -= m; self.sv -= v
        return (self.sm / self.sv) if (self.sv > 0 and len(self.q) >= min(self.n, 5)) else None


class CMFFINE:
    """CMF over N candles with the money flow attributed at 1-MINUTE resolution: each candle brings its
    (mfv, lit) minute sums (candles.py attaches them: intraday from the bucket's minutes, daily family
    from session_flow); the window rolls over the last N CANDLES (a candle without minutes counts as
    0 flow, like the browser's cmfFineSeries/cmfFineFromFlow); defined once ≥ min(N,5) candles are in
    and Σ lit > 0."""
    def __init__(self, n):
        self.n, self.q, self.sm, self.sv = n, [], 0.0, 0.0

    def copy(self):
        o = CMFFINE(self.n); o.q, o.sm, o.sv = list(self.q), self.sm, self.sv; return o

    def step(self, bar):
        m, v = bar.get("mfv") or 0.0, bar.get("lit") or 0.0
        self.q.append((m, v)); self.sm += m; self.sv += v
        while len(self.q) > self.n:
            m0, v0 = self.q.pop(0); self.sm -= m0; self.sv -= v0
        return (self.sm / self.sv) if (self.sv > 0 and len(self.q) >= min(self.n, 5)) else None


class EFFORT:
    """Volume EFFORT (the browser's effortSeries): this bar's volume (shares, or dollars = v·vw with `dollar`)
    vs the MEDIAN of the prior n valid volumes — bar space, so it adapts to any granularity; defined once 8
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
        if len(self.buf) >= 8:
            m = sorted(self.buf)[len(self.buf) // 2]
            out = (v / m) if m > 0 else None
        self.buf.append(v)
        if len(self.buf) > self.n:
            self.buf.pop(0)
        return out


class EFFPCT:
    """Volume RARITY (the browser's effortPct): the percentile of this bar's volume among the prior ≤ n valid
    volumes (how RARE, vs EFFORT's how BIG); needs 20; Math.round half-up."""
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
        if len(self.buf) >= 20:
            below = sum(1 for x in self.buf if x < v)
            out = _jsround(below / len(self.buf) * 100)
        self.buf.append(v)
        if len(self.buf) > self.n:
            self.buf.pop(0)
        return out


class OFFEX:
    """The off-exchange share per candle (offExchFrac, attached from the minutes) and whether it is ELEVATED
    for this name (the browser's _offexHot): >= 1.4x its own median over the prior ≤ n valid shares AND
    >= +8pp absolute, needs 8 prior; a macro-event day (rebalance / witching / OpEx ... the mechanical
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
        if len(self.buf) >= 8 and not bar.get("macroDay"):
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
    """A whole-series indicator computed on the bars up to the client's last VISIBLE bar (i1), its columns padded back to the
    tape's length. The bars after the
    viewport are the future, and a turn only they confirm is not yet a turn (a scrubbed chart drew the leg to a
    high that only the following weeks confirmed)."""
    N = len(cands)
    hi = N - 1 if i1 is None else max(0, min(N - 1, int(i1)))
    r = fn(name, ps, cands[:hi + 1])
    if hi < N - 1:
        pad = N - 1 - hi
        r["cols"] = {k: (list(v) + [None] * pad) for k, v in r["cols"].items()}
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
        hull = _run("hull:%db" % tape.ribbon_period(a, b), cands)
        out["ribbon"] = tape.trend_ribbon(cl, hull, a, b)
    return out


# ---------------------------------------------------------------- events (earnings markers + EPS bars, macro lines) ---
def _events(name, ps, cands, ticker, group, res, eth):
    """earn -> {earn: [t...], bars: [...]} (a group average has no filings: empty); macro -> {macro: [...]} —
    viz/events.py lands the calendar on this candle series (fractional t in gaps)."""
    import events as _ev
    if name == "macro":
        return {"macro": _ev.macro_lines(cands, res, eth)}
    if group is not None or not ticker:
        return {"earn": [], "bars": []}
    return _ev.earn_events(ticker, cands, res, eth)


EVENT_FN = {"earn": _events, "macro": _events}       # per-series event families: name -> fn(name, params, cands, ticker, group, res, eth) -> the events payload
WINDOW_FN = {n: _tape for n in ("consol", "coil", "setup", "absorb", "wallsig", "wallrev", "shelves", "ribbon")}   # window-relative shape families: name -> fn(name, params, cands, i0, i1) -> {marks, shades, rays, ribbon, meta}


class CLOSE:
    """The close itself as a spec ("close:b") — the base of a derivative chain (close:b~d = change per bar)."""
    def copy(self): return CLOSE()
    def step(self, v): return v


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
    number (against the S&P 500; the window and bar are the spec's). Defined once 20 pairs are in, over the last n (partial
    until full); a bar missing either side adds no pair and CARRIES the value - unknown is not zero."""
    def __init__(self, n):
        self.n = max(2, n); self.pc = self.pb = None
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
        if k >= 20:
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
        if "bench_r" in bar:                                      # a composite: its return stream (null on a no-composite day)
            rm = bar.get("bench_r")
        else:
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
        ra = bar.get("bench_r") if "bench_r" in bar else ((a / self.pa - 1) if (a is not None and self.pa not in (None, 0)) else None)
        rb = bar.get("bench2_r") if "bench2_r" in bar else ((b / self.pb - 1) if (b is not None and self.pb not in (None, 0)) else None)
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
    like an EMA of ~N bars; a null bar coasts on the trend; seeded at the first value."""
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
        if z is None:
            return self.l
        if self.l is None:
            self.l = z; return self.l
        S = self.P00 + self.R; k0 = self.P00 / S; k1 = self.P10 / S; resid = z - self.l
        self.l += k0 * resid; self.s += k1 * resid
        m00 = (1 - k0) * self.P00; m01 = (1 - k0) * self.P01; m10 = self.P10 - k1 * self.P00; m11 = self.P11 - k1 * self.P01
        self.P00, self.P01, self.P10, self.P11 = m00, m01, m10, m11
        return self.l


class POLY:
    """Trailing local quadratic (the browser's polySeries): each bar fits ONLY its last W bars (W = max(5, n)),
    zero future data; needs >= 5 priced bars in the window; the fitted value at the bar itself."""
    def __init__(self, n):
        self.W, self.buf = max(5, n), []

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
        if v is None:
            return None
        s0 = s1 = s2 = s3 = s4 = t0 = t1 = t2 = 0.0
        n = len(self.buf)
        for j, y in enumerate(self.buf):
            if y is None:
                continue
            x = float(j - (n - 1)); x2 = x * x
            s0 += 1; s1 += x; s2 += x2; s3 += x2 * x; s4 += x2 * x2; t0 += y; t1 += x * y; t2 += x2 * y
        if s0 < 5:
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
REGISTRY = {
    "ema":   (lambda ps: EMA(int(ps[0])), "c", None),
    "spectrum": (lambda ps: SPECTRUM(spectrum_periods(int(ps[0]))), "c",
                 lambda ps: tuple(str(p) for p in spectrum_periods(int(ps[0])))),   # the EMA spectrum: param = MAX period; fan keys follow the params (a callable fan, resolved at emission)
    "align": (lambda ps: ALIGN(spectrum_periods(int(ps[0]))), "c", ("v", "hi", "lo")),   # spectrum ALIGNMENT: the same ladder collapsed to one number per candle (aligned-pair fraction)
    "sma":   (lambda ps: SMA(int(ps[0])), "c", None),
    "boll":  (lambda ps: BOLL(int(ps[0]), float(ps[1]) if len(ps) > 1 else 2.0), "c", ("mid", "up", "lo")),   # Bollinger bands: the window, then the width in sigmas (20, 2 by convention)
    "wma":   (lambda ps: WMA(int(ps[0])), "c", None),
    "hull":  (lambda ps: HULL(int(ps[0])), "c", None),
    "kama":  (lambda ps: KAMA(int(ps[0])), "c", None),
    "rsi":   (lambda ps: RSI(int(ps[0])), "c", None),
    "atr":   (lambda ps: ATR(int(ps[0])), "bar", None),
    "macd":  (lambda ps: MACD(int(ps[0]), int(ps[1]), int(ps[2])), "c", ("line", "sig", "hist")),
    "rvwap": (lambda ps: RVWAP(), "bar", None),
    "chop":  (lambda ps: CHOP(int(ps[0])), "bar", None),
    "adx":   (lambda ps: ADX(int(ps[0])), "bar", None),
    "rangepct": (lambda ps: RANGEPCT(int(ps[0])), "bar", None),
    "dvol":  (lambda ps: DVOL(int(ps[0])), "bar", None),
    "wiggle": (lambda ps: WIGGLE(), "bar", None),
    "cmf":   (lambda ps: CMF(int(ps[0])), "bar", None),
    "cmffine": (lambda ps: CMFFINE(int(ps[0])), "bar", None),
    "fmacd": (lambda ps: FMACD(int(ps[0]), int(ps[1]), int(ps[2]), True), "bar", ("line", "sig", "hist")),
    "frate": (lambda ps: FMACD(int(ps[0]), int(ps[1]), int(ps[2]), False), "bar", ("line", "sig", "hist")),
    "effort": (lambda ps: EFFORT(int(ps[0]), int(ps[1]) if len(ps) > 1 else 0), "bar", None),
    "effpct": (lambda ps: EFFPCT(int(ps[0]), int(ps[1]) if len(ps) > 1 else 0), "bar", None),
    "offex":  (lambda ps: OFFEX(int(ps[0])), "bar", ("frac", "hot")),
    "close": (lambda ps: CLOSE(), "c", None),
    "kalman": (lambda ps: KALMAN(int(ps[0])), "c", None),
    "poly":  (lambda ps: POLY(int(ps[0])), "c", None),
    "vwema": (lambda ps: VWEMA(int(ps[0])), "bar", None),
    "nvwap": (lambda ps: NVWAP(), "bar", None),
    "beta":  (lambda ps: BETA(int(ps[0])), "bar", None),
    "rspy":  (lambda ps: RESID("rspy", int(ps[0]) if ps else 0), "bar", None),     # rspy:0b = ratio, rspy:21b = rolling 21-bar %
    "rbeta": (lambda ps: RESID("rbeta", int(ps[0]) if ps else 0), "bar", None),
    "rsec":  (lambda ps: RESID("rsec", int(ps[0]) if ps else 0), "bar", None),
    "rsub":  (lambda ps: RESID("rsub", int(ps[0]) if ps else 0), "bar", None),
    "secavg": (lambda ps: LEVEL(), "bar", None),
    "subavg": (lambda ps: LEVEL(), "bar", None),
    "secspy": (lambda ps: CHAIN(), "bar", None),
    "subsec": (lambda ps: CHAIN(), "bar", None),
    "streak": (lambda ps: STREAK(int(ps[0]), int(ps[1]) if len(ps) > 1 else 1, int(ps[2]) if len(ps) > 2 else 0), "bar", None),   # streak:n,tol,net
    "impact": (lambda ps: IMPACT(int(ps[0]) if ps else 0), "bar", ("impact", "depth")),                                          # impact:gapless
}
_SPEC = re.compile(r"^([a-z][a-z0-9]*):([0-9.,]*)([bd])$")   # params may be empty (rvwap:b) or decimal (swingsatr:2.5b); a name may carry digits after its first letter (a wiggle window: swingswig63:2b)


RATIO_SEP = "~/~"
_OPERAND = re.compile(r"^(.+?[bd](?:~d)*)(?::([a-z]+))?$")   # an operand = a spec, and - for a chip with several columns - the column after it (macd:12,26,9b:hist)


def _ratio_cols(a, b):
    """A / B per bar: None where either side is unknown or B is 0 - never a guess."""
    return [((x / y) if (x is not None and y is not None and y != 0) else None) for x, y in zip(a, b)]


def split_costs(spec):
    """'swturnwig:2,0.5b~c0.005/1/100/0' -> ('swturnwig:2,0.5b', the cost model); no suffix -> (spec, None)."""
    if "~c" not in spec:
        return spec, None
    base, _, tail = spec.rpartition("~c")
    import costs as _costs
    return base, _costs.parse(tail)


def split_deriv(spec):
    """'ema:20b~d~d' -> ('ema:20b', 2): a spec may carry a chain of `~d` suffixes = repeated first differences
    (change per bar) of the base spec's column — the browser's derivative chip, composable server-side."""
    base, k = spec.strip(), 0
    while base.endswith("~d"):
        base = base[:-2]; k += 1
    return base, k


def _diff(arr):
    out = [None] * len(arr)
    for i in range(1, len(arr)):
        if arr[i] is not None and arr[i - 1] is not None:
            out[i] = arr[i] - arr[i - 1]
    return out


def window_gain(bars, from_open=False):
    """THE WINDOW'S GAIN (2026-10-03, one definition - the page worked it out in three places): the first priced bar's close
    (from_open: its open) to the last priced bar's close, a fraction; None when no bar is priced or the first price is not above zero.
    `bars` may hold None (a bar the series has no candle for)."""
    priced = [b for b in bars if b is not None and b.get("c") is not None]
    if not priced:
        return None
    p0 = priced[0].get("o") if from_open else priced[0]["c"]
    return (priced[-1]["c"] / p0 - 1) if (p0 is not None and p0 > 0) else None


def window_gains(bars, spy, from_open=False):
    """The window's gain, SPY's over the same bars (`spy`: SPY's candle at each bar's key, None where it has none) and the excess."""
    g, s = window_gain(bars, from_open), window_gain(spy, from_open)
    return {"gain": g, "spy": s, "ex": (g - s) if (g is not None and s is not None) else None}


FIGURES = {"gain"}   # window figures: ONE set of numbers over the visible bars, served in meta (no column) - gain:b = first close -> last close, gain:1b = the first bar's open -> the last close


def parse_spec(spec):
    """'ema:20b' -> ('ema', [20], 'b'). Loud on anything else — a silently-ignored spec is a lie."""
    spec, _k = split_deriv(spec)
    m = _SPEC.match(spec.strip())
    if not m or (m.group(1) not in REGISTRY and m.group(1) not in SERIES_FN and m.group(1) not in WINDOW_FN and m.group(1) not in EVENT_FN and m.group(1) not in FIGURES):
        raise ValueError(f"bad indicator spec {spec!r} (name:params[b|d], names: {sorted(REGISTRY) + [SERIES_GRAMMAR] + sorted(WINDOW_FN) + sorted(EVENT_FN) + sorted(FIGURES)})")
    return m.group(1), [(float(x) if "." in x else int(x)) for x in m.group(2).split(",") if x], m.group(3)


def _feed(machine, kind, bar):
    return machine.step(bar.get("c") if kind == "c" else bar)


def _run(spec, bars):
    """Run one indicator over a bar list -> list of values (or dicts for fan-out), aligned to bars."""
    name, ps, _ = parse_spec(spec)
    ctor, kind, _fan = REGISTRY[name]
    m = ctor(ps)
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


def bench_map(kind, ticker, group, res, start, end, eth, sessions_dates=None, rets=False, bars=False):
    """{bar key -> benchmark close} for `kind` in spy|sec|sub at the requested address, or for the daily
    session series when sessions_dates is given (then keyed by date). A composite on an intraday address
    -> {} (no intraday composite exists). bars: SPY's whole candle instead of its close (a composite is a level - it has no open)."""
    ds = dq._load()
    if kind == "spy":
        cs = _c.candles(dq.holder_of("SPY", ds), res if sessions_dates is None else "1D", start if sessions_dates is None else None, end if sessions_dates is None else None, eth)
        return {_key_of(c): (c if bars else c["c"]) for c in cs}
    if bars:
        raise ValueError("a composite (%s) is a level: it has no candle" % kind)
    if sessions_dates is None and res not in _c.DAILY_RES:
        return {}                                                # no intraday composite: unknown, never fabricated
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
    dates = ds["dates"]
    if rets:                                                      # the composite's RETURN stream (None on a no-composite day: the browser skipped those days entirely)
        return {dates[i]: v for i, v in enumerate(rr) if v is not None}
    idx = composite_index(rr)                                     # the composite's LEVEL (carried across a no-composite day); on W/M candles = the level at the bucket's last day (keyed by the candle's date)
    return {dates[i]: v for i, v in enumerate(idx) if v is not None}


# ---------------------------------------------------------------- landing day-based on candles ------
def _session_bars(ticker, group, own=None):
    """The daily SESSION series (whole life, unmasked) an indicator's day-unit runs over: the record's
    daily bars (or its own-moves path under `own` — the same series the candles hold), or a group's daily
    index (closes only)."""
    if group is not None:
        return _c.group_candles(dq._load(), group["tickers"], group["set"], group["floor"], "1D", hold=group["hold"])
    return _c.candles(ticker, "1D", own=own)


def _with_bench(bars, keyf, b1, b2, r1=None, r2=None, date1=False, date2=False):
    """Copy of `bars` with bench_c / bench2_c (levels) and, when given, bench_r / bench2_r (the benchmark's
    RETURN into the bar) attached from key->value maps (None where absent). A machine prefers the return
    stream when present (a composite's no-composite day is a NULL return, not a zero). date1/date2: that
    benchmark's maps are keyed by DATE (a composite is a daily object landed at the candle's last day),
    else by the bar's bucket key (SPY's own candles at the same resolution)."""
    if b1 is None and b2 is None and r1 is None and r2 is None:
        return bars
    out = []
    for b in bars:
        k = keyf(b)
        k1 = b.get("date") if date1 else k
        k2 = b.get("date") if date2 else k
        d = dict(b)
        if b1 is not None:
            d["bench_c"] = b1.get(k1)
        if b2 is not None:
            d["bench2_c"] = b2.get(k2)
        if r1 is not None:
            d["bench_r"] = r1.get(k1)
        if r2 is not None:
            d["bench2_r"] = r2.get(k2)
        out.append(d)
    return out


def _day_based(spec, cands, res, sessions, intra_bench=None):
    """Land a day-unit indicator on `cands` at resolution `res`, using the session series. intra_bench:
    {candle key -> (bench_c, bench2_c)} for the intraday PARTIAL step (SPY has a partial candle; a
    composite has none -> the machine carries)."""
    name, ps, _ = parse_spec(spec)
    ctor, kind, _fan = REGISTRY[name]
    out = [None] * len(cands)
    if not sessions:
        return out
    if res in _c.DAILY_RES:                                       # value as of the candle's LAST session (complete)
        vals = _run(spec, sessions)
        at = {s["di"]: v for s, v in zip(sessions, vals)}
        for i, c in enumerate(cands):
            out[i] = at.get(c["di"])
        return out
    # intraday: state through the last COMPLETED session, then one step with the day's partial session
    by_date = {}
    for s in sessions:
        by_date[s["date"]] = s
    dates = [s["date"] for s in sessions]
    m = ctor(ps)
    fed = 0                                                       # sessions fed so far (chronological)
    day = None; run = None; snap = None
    for i, c in enumerate(cands):
        d = XT.at_ms(c["t"]).date().isoformat()
        if d != day:                                              # a new intraday day: advance the machine through every session BEFORE it
            day = d
            while fed < len(dates) and dates[fed] < d:
                _feed(m, kind, sessions[fed]); fed += 1
            snap = m                                              # state through the last completed session
            partial = _c.Running()                                # THE ONE REDUCER, a candle at a time: the day's partial session (2026-10-02 - its VWAP fell back to the close)
        partial.add(c)
        run = dict(partial.candle() or {"o": None, "h": None, "l": None, "c": None, "v": None, "vw": None})
        if intra_bench is not None:                               # the benchmark's own partial (SPY's candle at this bucket); a composite has none -> None -> carry
            bb = intra_bench.get(_key_of(c), (None, None))
            run["bench_c"], run["bench2_c"] = bb[0], bb[1]
        trial = snap.copy()                                       # never mutate the settled state with a partial day
        out[i] = _feed(trial, kind, run)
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
NEEDS_FLOW = {"cmffine", "offex"}   # needs the minute-attributed per-candle sums (mfv, lit): intraday candles carry them; daily-family candles get them from session_flow for the requested day range only (a cold multi-month fetch) — so these are WINDOWED with a warm-up: computed over cands[i0-N .. i1] and delivered for that span
WINDOWED = {"rvwap"}   # window-relative indicators: ONE value over the bars the client DISPLAYS — computed over cands[i0..i1] (the client names its visible bar range; the server does the arithmetic) and returned as a constant column over that range, null elsewhere


def series_candles(ticker=None, group=None, res="1D", start=None, end=None, eth="0", own=None):
    """The candles an indicator is computed on: a group's line (candles.group_candles), or a security's (its own-moves lens)."""
    if group is not None:
        return _c.group_candles(dq._load(), group["tickers"], group["set"], group["floor"], res, start, end, hold=group["hold"], base=group.get("from"))
    return _c.candles(ticker, res, start, end, eth, own=own)


_SOURCE = re.compile(r"~s([A-Z][A-Za-z0-9.@\-]*)?(?:/(%s))?(?=~|$)" % "|".join(_c.DAILY_RES + _c.INTRA_RES))   # a source is a security's permanent id (SPY@2018-01-02, 2026-10-08) - a bare ticker is no security: the read refuses it   # the chart's sizes, the one list


def split_source(spec):
    """AN INDICATOR ON ANOTHER SOURCE (2026-10-06: an indicator on SPY or QQQ, or on a set candle size, drawn on the chart):
    'sma:200b~sSPY@2018-01-02/1W' -> ('sma:200b', 'SPY@2018-01-02', '1W') - computed on SPY's weekly candles (the source is the security's permanent id), read at the chart's; '~s/1W' = this series at
    weekly candles; '~sQQQ' = QQQ at the chart's size; '~sSPY/1h' = SPY's hours (2026-10-07: 4h, 2h, 1h, 15m, 5m, 1m - the chart's
    sizes). No source -> (spec, None, None)."""
    m = _SOURCE.search(spec)
    if not m or not (m.group(1) or m.group(2)):
        return spec, None, None
    return spec[:m.start()] + spec[m.end():], m.group(1), m.group(2)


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


def _read_on_source(spec_in, base, s_tk, s_res, cands, ticker, group, res, start, end, eth, i0, i1, own):
    """`base` computed on its source - another ticker (at the chart's candle size, or a set one), or this series at a set size - and
    placed on the chart's candles (candles.known_index, _place_on). A strategy, a ratio and the tape's window shapes read the chart's
    own series."""
    name = parse_spec(split_deriv(base)[0])[0] if not base.startswith("rule:") and RATIO_SEP not in base else None
    if name is None or _rd.is_name(name) or name in WINDOW_FN or name in FIGURES or name in EVENT_FN:
        raise ValueError("%s reads the chart's own series at the chart's candles" % base)
    s_res_ = s_res or res
    intra = s_res_ not in _c.DAILY_RES
    eth = "0" if intra else eth
    first = XT.wall(_c.candle_start(cands[0], res))[:10] if cands else start   # the session of the chart's first candle: an intraday source is read from it, as a rule's run reads it
    if s_tk:
        src = {"ticker": s_tk, "group": None, "own": None}
        sa, sb = (first, end) if intra else (None, end)          # a daily-family source: its whole history up to the chart's end
    else:
        src = {"ticker": ticker, "group": group, "own": own}
        sa, sb = (first, end) if intra else (start, end)
    scands = series_candles(src["ticker"], src["group"], s_res_, sa, sb, eth, src["own"])
    K = _c.known_index(scands, s_res_, cands, res)
    pick = lambda i: (K[int(i)] if 0 <= int(i) < len(K) else None) if i is not None else None
    sub = indicators([base], ticker=src["ticker"], group=src["group"], res=s_res_, start=sa, end=sb, eth=eth, i0=pick(i0), i1=pick(i1), own=src["own"])
    sm = (sub.get("meta") or {}).get(base) or {}
    if sm.get("error"):
        raise ValueError(sm["error"])
    out = _place_on(sub, base, spec_in, K, len(cands), _c.known_before(scands, s_res_, cands, res))
    out["meta"] = dict(sm, source={"ticker": s_tk, "res": s_res})
    return out


def _strategy_on_source(base, s_tk, s_res, cands, ticker, group, res, start, end, eth, i1):
    """A SWING STRATEGY ON ITS SOURCE (2026-10-06: the weekly swing turn on QQQ / SPY for reading the market): run on another
    ticker's candles, or deciding at a set candle size, and drawn on the chart's candles by its fills' real sessions (engine_chart: its
    position held between its decisions; a trade's path its own prices) - the buy / sell rules too (2026-10-06), at a session or longer
    or intraday (2026-10-07)."""
    import engine_chart as _ec
    pspec, cost_model = split_costs(base)
    if pspec.startswith("rule:"):                                # the buy / sell rules (2026-10-06): on another ticker like a swing strategy - never at a candle size of their own (2026-10-07: they decide at their words')
        import rule_strategy as _rs
        if s_res:
            raise ValueError(_rs.NO_RULE_SIZE)
        rule_, execution_ = _ec.split_rule(pspec, res)
        what = ("rule", rule_)
        run = lambda tk, **kw: _ec.chart_rule(tk, rule_, execution_, cands, res, i1, **kw)
    else:
        pspec, execution_ = _ec.split_execution(pspec)
        if execution_ is None:
            raise ValueError("a strategy states its entry, exits, stop and unclear minute: %r has none" % base)
        name, ps, _unit = parse_spec(pspec)
        what = ("swing", name, tuple(ps))
        run = lambda tk, **kw: _ec.chart(tk, name, ps, execution_, cands, res, i1, run_res=s_res, **kw)
    if s_tk:
        scands = series_candles(s_tk, None, res, start if res not in _c.DAILY_RES else None, end, eth, None)
        cl = [scands[k]["c"] if k is not None else None for k in _c.known_index(scands, res, cands, res)]   # its own closes on the chart's candles
        r = run(s_tk, cl=cl, whole=True)                         # another ticker's history is real before the chart begins: read from its start
    elif group is not None:
        if cost_model is not None:
            raise ValueError("a cluster's trading costs are not figured yet: take the costs off this strategy")
        r = _ec.chart_basket(group, what, execution_, cands, res, i1, run_res=s_res)
    else:
        r = run(ticker)
    if cost_model is not None:
        import costs as _costs
        r = dict(r, rects=_costs.net_rects(r["rects"], cost_model))
    r["meta"] = dict(r["meta"], source={"ticker": s_tk, "res": s_res})
    return r


def indicators(specs, ticker=None, group=None, res="1D", start=None, end=None, eth="0", i0=None, i1=None, progress=None, own=None):
    """Compute `specs` for the SAME candles /candles returns for these arguments (same function, same
    inputs -> aligned by construction; `own` = the series' own-moves lens, forwarded to candles.candles so
    an indicator over an own chart is computed over the own closes). Returns {"n", "cols": {spec[:fan]:
    [values]}}. i0/i1: the client's visible bar range, for WINDOWED specs."""
    ds = dq._load()
    cands = series_candles(ticker, group, res, start, end, eth, own)
    cols, marks, vlines, rects, meta = {}, {}, {}, {}, {}
    ghosts = {}                                                  # a reader's WATCHED trades (sit out after a loss): followed, not taken - never mixed into rects
    shades, rays, ribbon, events = {}, {}, {}, {}
    sessions = None
    for k_spec, spec_in in enumerate(specs):
        _sw.tick(k_spec, len(specs))
        base_s, s_tk, s_res = split_source(spec_in)
        if base_s != spec_in:                                    # AN INDICATOR ON ANOTHER SOURCE (2026-10-06): computed there, read at the chart's candles
            if base_s.startswith("rule:") or _rd.is_name(base_s.split(":", 1)[0]):   # a strategy: run there, drawn on the chart's candles by its real fills
                import matcher as _mt
                import timeline as _tl
                try:
                    r = _strategy_on_source(base_s, s_tk, s_res, cands, ticker, group, res, start, end, eth, i1)
                except (ValueError, _tl.NoData, _mt.Halt) as ex_:
                    meta[spec_in], marks[spec_in], vlines[spec_in], rects[spec_in] = {"error": str(ex_)}, [], [], []
                    continue
                for k, v in r["cols"].items():
                    cols[spec_in + ":" + k] = v
                marks[spec_in], vlines[spec_in], rects[spec_in], meta[spec_in] = r["marks"], r["vlines"], r["rects"], r["meta"]
                continue
            try:
                got = _read_on_source(spec_in, base_s, s_tk, s_res, cands, ticker, group, res, start, end, eth, i0, i1, own)
            except ValueError as ex_:
                meta[spec_in], marks[spec_in], vlines[spec_in], rects[spec_in] = {"error": str(ex_)}, [], [], []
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
            import timeline as _tl
            try:
                if own:
                    raise ValueError("a strategy trades a security: an own-moves lens has no orders an engine can fill")
                rule_, ex_ = _ec.split_rule(spec_in, res)
                if group is not None:                          # A CLUSTER (2026-10-06): its members bought and sold together (library/basket_strategy.py)
                    r = _ec.chart_basket(group, ("rule", rule_), ex_, cands, res, i1)
                else:
                    r = _ec.chart_rule(ticker, rule_, ex_, cands, res, i1)
            except (ValueError, _tl.NoData, _mt.Halt) as ex2:
                meta[spec_in], marks[spec_in], vlines[spec_in], rects[spec_in] = {"error": str(ex2)}, [], [], []
                continue
            except Exception as ex2:                            # anything else (a minute fetch that failed): said on this chip, the other chips unharmed
                meta[spec_in], marks[spec_in], vlines[spec_in], rects[spec_in] = {"error": "%s: %s" % (type(ex2).__name__, ex2)}, [], [], []
                continue
            for k, v in r["cols"].items():
                cols[spec_in + ":" + k] = v
            marks[spec_in], vlines[spec_in], rects[spec_in], meta[spec_in] = r["marks"], r["vlines"], r["rects"], r["meta"]
            continue
        if RATIO_SEP in spec_in:
            sides = []
            for part in spec_in.split(RATIO_SEP):
                m_ = _OPERAND.match(part.strip())
                if not m_ or len(spec_in.split(RATIO_SEP)) != 2:
                    raise ValueError(f"bad ratio spec {spec_in!r} (A{RATIO_SEP}B, each a chip's spec[:column])")
                key_ = m_.group(1) + ((":" + m_.group(2)) if m_.group(2) else "")
                got = indicators([m_.group(1)], ticker=ticker, group=group, res=res, start=start, end=end, eth=eth, i0=i0, i1=i1, own=own)["cols"]
                if key_ not in got:
                    raise ValueError(f"a ratio reads one column: {part!r} gives {sorted(got)}")
                sides.append(got[key_])
            cols[spec_in] = _ratio_cols(sides[0], sides[1])
            continue
        spec, nd = split_deriv(spec_in)                          # a ~d chain: compute the base, then difference nd times under the requested name
        pspec, cost_model = split_costs(spec)                    # a ~c suffix (2026-09-26): the strategy's cost model - the rectangles come out net; the key keeps the suffix
        if nd:
            base = indicators([spec], ticker=ticker, group=group, res=res, start=start, end=end, eth=eth, i0=i0, i1=i1, own=own)
            for k, arr in base["cols"].items():
                for _ in range(nd):
                    arr = _diff(arr)
                cols[spec_in + k[len(spec):]] = arr
            continue
        import engine_chart as _ec
        try:
            pspec, execution_ = _ec.split_execution(pspec)      # a ~x suffix (2026-10-01): the strategy's entry / exits / stop / unclear minute - part of what it is
        except ValueError as ex_:
            meta[spec], marks[spec], vlines[spec], rects[spec] = {"error": str(ex_)}, [], [], []
            continue
        name, ps, unit = parse_spec(pspec)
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
                meta[spec], marks[spec], vlines[spec], rects[spec] = {"error": str(ex_)}, [], [], []
                continue
            except Exception as ex_:                            # anything else (a minute fetch that failed): said on this chip, the chart's other chips unharmed
                meta[spec], marks[spec], vlines[spec], rects[spec] = {"error": "%s: %s" % (type(ex_).__name__, ex_)}, [], [], []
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
                meta[spec], marks[spec], vlines[spec], rects[spec] = {"error": "the VWAP input reads a security's trades: a group average or an own-moves lens has none"}, [], [], []
                continue
            r = _series_asof(SERIES_FN[name], name, ps, cands, i1)
            for k, v in r["cols"].items():
                cols[spec + ":" + k] = v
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
        if name in EVENT_FN:                                     # earnings markers + EPS bars / macro lines landed on these candles
            events[spec] = EVENT_FN[name](name, ps, cands, ticker, group, res, eth)
            continue
        if name in FIGURES:                                      # THE WINDOW'S GAIN (2026-10-03): the visible bars' gain, SPY's over the same bars (by bar key) and the excess
            lo = max(0, int(i0)) if i0 is not None else 0
            hi = min(len(cands) - 1, int(i1)) if i1 is not None else len(cands) - 1
            win = cands[lo:hi + 1]
            spy = bench_map("spy", ticker, group, res, start, end, eth, bars=True)
            meta[spec] = window_gains(win, [spy.get(_key_of(c)) for c in win], from_open=bool(ps and ps[0]))
            continue
        if name in WINDOW_FN:                                    # the tape overlays: shapes over the VISIBLE bars (the client names its range; the window is part of each definition)
            lo = max(0, int(i0)) if i0 is not None else 0
            hi = min(len(cands) - 1, int(i1)) if i1 is not None else len(cands) - 1
            r = WINDOW_FN[name](name, ps, cands, lo, hi)
            marks[spec], shades[spec], rays[spec], ribbon[spec], meta[spec] = r["marks"], r["shades"], r["rays"], r["ribbon"], r["meta"]
            continue
        _ctor, _kind, fan = REGISTRY[name]
        if callable(fan):                                # a param-dependent fan (the spectrum): the column set derives from the spec's own params
            fan = fan(ps)
        if name in BENCH_NEEDS:                                  # residual family: benchmark closes ride on the bars, aligned server-side
            k1, k2 = BENCH_NEEDS[name]
            comp = lambda k: k in ("sec", "sub")
            if unit == "b":
                b1 = bench_map(k1, ticker, group, res, start, end, eth)
                b2 = bench_map(k2, ticker, group, res, start, end, eth) if k2 else None
                r1 = bench_map(k1, ticker, group, res, start, end, eth, rets=True) if (comp(k1) and res == "1D") else None   # daily: the composite's return stream (null days skipped, as the browser did); W/M: level ratio = the bucket return
                r2 = bench_map(k2, ticker, group, res, start, end, eth, rets=True) if (k2 and comp(k2) and res == "1D") else None
                vals = _run(spec, _with_bench(cands, _key_of, b1, b2, r1, r2, date1=comp(k1), date2=bool(k2 and comp(k2))))
            else:
                if sessions is None:
                    sessions = _session_bars(ticker, group, own)
                b1 = bench_map(k1, ticker, group, "1D", None, None, eth, sessions_dates=True)
                b2 = bench_map(k2, ticker, group, "1D", None, None, eth, sessions_dates=True) if k2 else None
                r1 = bench_map(k1, ticker, group, "1D", None, None, eth, sessions_dates=True, rets=True) if comp(k1) else None
                r2 = bench_map(k2, ticker, group, "1D", None, None, eth, sessions_dates=True, rets=True) if (k2 and comp(k2)) else None
                sess_b = _with_bench(sessions, lambda b: b["date"], b1, b2, r1, r2)
                ib = None
                if res not in _c.DAILY_RES:                      # intraday partial: SPY's candle at each bucket; composites None
                    i1m = bench_map(k1, ticker, group, res, start, end, eth) if k1 == "spy" else {}
                    i2m = bench_map(k2, ticker, group, res, start, end, eth) if k2 == "spy" else {}
                    ib = {_key_of(c): (i1m.get(_key_of(c)), i2m.get(_key_of(c))) for c in cands}
                vals = _day_based(spec, cands, res, sess_b, intra_bench=ib)
            cols[spec] = vals
            continue
        if name in WINDOWED:
            lo = max(0, int(i0)) if i0 is not None else 0
            hi = min(len(cands) - 1, int(i1)) if i1 is not None else len(cands) - 1
            seg = _run(spec, cands[lo:hi + 1]) if hi >= lo else []
            val = seg[-1] if seg else None                        # the whole-window value (a running machine's last step)
            vals = [(val if lo <= i <= hi else None) for i in range(len(cands))]
        elif name in NEEDS_FLOW:
            warm = int(ps[0]) if ps else 0
            hi = min(len(cands) - 1, int(i1)) if i1 is not None else len(cands) - 1
            lo = max(0, (int(i0) if i0 is not None else 0) - warm)
            seg = cands[lo:hi + 1]
            if res in _c.DAILY_RES and seg and group is None:     # daily family: fetch the flow-attached candles for exactly this day span (the minute months it needs)
                fl = _c.candles(ticker, res, seg[0].get("dateStart") or seg[0]["date"], seg[-1]["date"], eth, offex=True, progress=progress, own=own)   # cold minute months report progress (the client bar)
                by = {c["date"]: c for c in fl}
                seg = [dict(c, mfv=(by.get(c["date"]) or {}).get("mfv"), lit=(by.get(c["date"]) or {}).get("lit"), offExchFrac=(by.get(c["date"]) or {}).get("offExchFrac")) for c in seg]
            if name == "offex":                                   # a macro-event day is never "elevated": the mechanical closing auction, not accumulation
                import events as _ev
                md = {int(math.ceil(e["t"])) for e in _ev.macro_lines(cands, res, eth)}
                seg = [dict(c, macroDay=(i in md)) for i, c in zip(range(lo, hi + 1), seg)]
            vals = [None] * len(cands)
            for i, v in zip(range(lo, hi + 1), _run(spec, seg)):
                vals[i] = v
        elif unit == "b":
            vals = _run(spec, cands)
        else:
            if sessions is None:
                sessions = _session_bars(ticker, group, own)
            vals = _day_based(spec, cands, res, sessions)
        if fan:
            for k in fan:
                cols[spec + ":" + k] = [(v[k] if isinstance(v, dict) else None) for v in vals]
        else:
            cols[spec] = vals
    return {"n": len(cands), "cols": cols, "marks": marks, "vlines": vlines, "rects": rects, "ghosts": ghosts, "meta": meta, "shades": shades, "rays": rays, "ribbon": ribbon, "events": events}


def _raises(fn):
    try:
        fn()
    except Exception:
        return True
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
    v = _run("ema:3b", bars([5, 5, 5, 5, 5]));            chk("EMA null until p values, then the SMA seed", v[:2] == [None, None] and v[2] == 5 and v[4] == 5)
    wb = [{"o": 9, "c": None}, {"o": 8, "c": 10}, {"o": 11, "c": 12}, {"o": 12, "c": None}, {"o": 14, "c": 15}, None]
    chk("the window gain: the first priced close 10 to the last priced close 15 (+50 %); from the open, the first priced bar's open 8 (+87.5 %); nothing priced = none",
        window_gain(wb) == 0.5 and window_gain(wb, True) == 15 / 8 - 1 and window_gain([None, {"c": None}]) is None and window_gain([{"o": 0, "c": 1}, {"c": 2}], True) is None, str(window_gain(wb)))
    wg = window_gains([{"c": 10}, {"c": 11}], [None, {"c": 100}])
    wg2 = window_gains([{"c": 10}, {"c": 11}], [{"c": 100}, {"c": 105}])
    chk("the window gains: SPY over the bars it has a candle for (one bar here = no move); the excess the difference, none without both",
        abs(wg["gain"] - 0.1) < 1e-12 and wg["spy"] == 0.0 and abs(wg["ex"] - 0.1) < 1e-12 and abs(wg2["ex"] - 0.05) < 1e-12 and window_gains([], [])["ex"] is None, str((wg, wg2)))
    v = _run("ema:2b", bars([1, 3, 5]));                  chk("EMA hand value (seed 2, then 4.0)", v[1] == 2 and abs(v[2] - 4.0) < 1e-12, str(v))
    v = _run("ema:2b", bars([1, 3, None, 5]));            chk("EMA null gap carries the last value", v[2] == 2)
    v = _run("sma:3b", bars([1, 2, 3, 4]));               chk("SMA(3) = [None,None,2,3]", v == [None, None, 2, 3], str(v))
    v = _run("boll:3,2b", bars([1, 2, 3, 4])); sd3 = (2.0 / 3.0) ** 0.5   # the closes 1,2,3: mean 2, population variance 2/3
    chk("Bollinger(3, 2 sigma): no band until the window is full, then the mean +- 2 population sd (2 +- 1.633, 3 +- 1.633); 2.5 sigma and the default width parse",
        v[0] == {"mid": None, "up": None, "lo": None} and v[1]["mid"] is None and abs(v[2]["mid"] - 2) < 1e-12 and abs(v[2]["up"] - (2 + 2 * sd3)) < 1e-12 and abs(v[2]["lo"] - (2 - 2 * sd3)) < 1e-12
        and abs(v[3]["mid"] - 3) < 1e-12 and abs(v[3]["up"] - (3 + 2 * sd3)) < 1e-12 and abs(_run("boll:3,2.5b", bars([1, 2, 3]))[2]["up"] - (2 + 2.5 * sd3)) < 1e-12 and abs(_run("boll:3b", bars([1, 2, 3]))[2]["up"] - (2 + 2 * sd3)) < 1e-12, str(v))
    v = _run("rsi:14b", bars(list(range(1, 30))));        chk("RSI of a monotone rise = 100", v[-1] == 100)
    v = _run("rsi:2b", bars([10, 11, 10]));               chk("RSI hand value (Wilder, seeded on the first change)", v[1] == 100 and abs(v[2] - 50) < 1e-12, str(v))
    v = _run("atr:14b", [{"o": 10, "h": 11, "l": 9, "c": 10}] * 20); chk("ATR of constant 2-point ranges = 2 once seeded", v[13] is None and abs(v[14] - 2) < 1e-12 and abs(v[19] - 2) < 1e-12)
    v = _run("macd:3,5,2b", bars([7] * 12));              chk("MACD on a constant = 0/0/0 once warm", v[-1] == {"line": 0.0, "sig": 0.0, "hist": 0.0})
    v = _run("wma:3b", bars([1, 2, 3, 4]));               chk("WMA(3): 14/6 then 20/6", v[:2] == [None, None] and abs(v[2] - 14 / 6) < 1e-12 and abs(v[3] - 20 / 6) < 1e-12, str(v))
    v = _run("hull:4b", bars([5] * 10));                  chk("Hull of a constant = the constant once warm", v[-1] == 5 and v[0] is None)
    v = _run("kama:2b", bars([1, 2, 3, 4, 5]));           chk("KAMA seeds at the first bar with p priced bars behind it, then adapts (3, 3+4/9)", v[:2] == [None, None] and v[2] == 3 and abs(v[3] - (3 + 4 / 9)) < 1e-12, str(v))
    v = _run("rvwap:b", [{"c": 10, "v": 1, "vw": 10}, {"c": 20, "v": 3, "vw": 20}, {"c": 30, "v": 0, "vw": 30}])
    chk("range VWAP: running Σ(vw·v)/Σv; a zero-volume bar keeps the running value", v == [10.0, 17.5, 17.5], str(v))
    b1 = {"h": 12, "l": 8, "c": 11, "v": 2}; b2 = {"h": 12, "l": 8, "c": 9, "v": 2}; bad = {"h": 10, "l": 10, "c": 10, "v": 5}   # mfm ±0.5, v 2 -> m ±1; `bad` (h==l) never enters
    import random as _rnd
    _rnd.seed(5); rt_px = [100.0]
    for _ in range(140):
        rt_px.append(rt_px[-1] * (1 + _rnd.uniform(-0.03, 0.03)))
    rtape = [{"h": x * 1.012, "l": x * 0.99, "c": x} for x in rt_px]
    rtape[30] = {"h": None, "l": None, "c": None}; rtape[31] = {"h": None, "l": None, "c": rt_px[31]}; rtape[77] = {"c": None}
    rH = [b.get("h") for b in rtape]; rL = [b.get("l") for b in rtape]; rC = [b.get("c") for b in rtape]
    same_ = lambda got, want: all((g is None and w is None) or (g is not None and w is not None and abs(g - 100.0 * w) < 1e-9) for g, w in zip(got, want))
    chk("range %: the chip is the x ATR unit's own arithmetic with the window a parameter - equal to _sw.trail_atr_pct bar for bar at 21 and at 63, on a tape with a missing bar and a closes-only bar; in percent",
        same_(_run("rangepct:21b", rtape), _sw.trail_atr_pct(rH, rL, rC, win=21)) and same_(_run("rangepct:63b", rtape), _sw.trail_atr_pct(rH, rL, rC, win=63)) and _run("rangepct:21b", rtape)[3] is None and _run("rangepct:21b", rtape)[4] is not None)
    # $ VOLUME: the mean of v x vwap over the window in $M; a bar with no volume is skipped (the value carries); a traded bar without a vwap is refused (the close never stands in); None until five are in
    dtape = [{"c": 10.0 + i, "v": 1000.0 * (i + 1), "vw": 10.0 + i + 0.5} for i in range(30)]
    dtape[7] = {"c": 17.0, "v": None, "vw": 17.5}; dtape[12] = {"c": 22.0, "v": None}
    dv_ = [(b["v"] * b["vw"]) if b.get("v") is not None else None for b in dtape]
    try:
        _run("dvol:5b", dtape[:12] + [{"c": 22.0, "v": 13000.0}]); refusedV = None
    except ValueError as ex:
        refusedV = str(ex)
    chk("a traded bar without a VWAP is refused, never priced at its close", refusedV is not None and "VWAP" in refusedV, refusedV)
    def dwant(i, n):
        vals = [x for x in dv_[:i + 1] if x is not None][-n:]
        return (sum(vals) / len(vals)) if len(vals) >= 5 else None
    got_d = _run("dvol:5b", dtape); want_d = [dwant(i, 5) for i in range(30)]
    chk("$ volume: the mean of the last n bars' volume (millions of shares) x vwap = $M - a bar with no volume is skipped (the value carries: bars 7 and 12), None until five are in",
        all(((g is None and w is None) or (g is not None and w is not None and abs(g - w) < 1e-9 * max(1.0, abs(w)))) for g, w in zip(got_d, want_d)) and got_d[3] is None and got_d[4] is not None and got_d[7] == got_d[6] and got_d[12] == got_d[11],
        str([None if g is None else round(g, 6) for g in got_d[:14]]))
    chk("wiggle: the chip is the x wiggle unit - equal to _sw.wiggle_pct bar for bar, None until 20 bars are in, a missing bar carries it forward; in percent",
        same_(_run("wiggle:b", rtape), _sw.wiggle_pct(rH, rL, rC)) and _run("wiggle:b", rtape)[18] is None and _run("wiggle:b", rtape)[20] is not None and _run("wiggle:b", rtape)[77] == _run("wiggle:b", rtape)[76])
    chk("the ratio of two chips: A / B bar by bar, None where either side is unknown or B is 0; an operand may name a column",
        _ratio_cols([2.0, None, 3.0, 1.0], [4.0, 1.0, None, 0]) == [0.5, None, None, None] and _OPERAND.match("macd:12,26,9b:hist").groups() == ("macd:12,26,9b", "hist") and _OPERAND.match("ema:20b~d").groups() == ("ema:20b~d", None) and _OPERAND.match("wiggle:b").groups() == ("wiggle:b", None))
    cb = lambda x: {"h": x, "l": x, "c": x}
    v = _run("chop:4b", [cb(x) for x in (10, 11, 10, 11, 10, 11, 12, 13, 14)])
    chk("choppiness: a pure back-and-forth reads 100 (four bars of ground 1 each inside a box of 1), half way out of it reads 50, a straight run reads 100*log10(4/3)/log10(4) = 20.8 (four steps of ground inside a box of three), None until the window is full",
        v[:3] == [None, None, None] and abs(v[4] - 100.0) < 1e-9 and abs(v[5] - 100.0) < 1e-9 and abs(v[8] - 100.0 * math.log10(4 / 3) / math.log10(4)) < 1e-9 and abs(v[6] - 50.0) < 1e-9 and v[8] == v[7] < v[6] < v[5], str(v))
    v = _run("chop:3b", [{"h": 12, "l": 8, "c": 10}, {"h": 13, "l": 9, "c": 12}, {"h": 15, "l": 11, "c": 14}, {"h": 14, "l": 14, "c": 14}, {"h": 14, "l": 14, "c": 14}, {"h": 14, "l": 14, "c": 14}])
    chk("choppiness on real ranges: three bars of true range 4 in a box 15-8 = 100*log10(12/7)/log10(3); a flat box (nothing moved for the whole window) is None, not a division by zero",
        abs(v[2] - 100.0 * math.log10(12 / 7) / math.log10(3)) < 1e-9 and v[5] is None, str(v))
    # ADX by hand, n = 2: bar 1 +DM 1 TR 2; bar 2 +DM 1 TR 2 -> averages +DM 1, -DM 0, TR 2: +DI 50, -DI 0, DX 100; bar 3 -DM 1 TR 2.5
    # -> +DM 0.5, -DM 0.5, TR 2.25: DX 0, ADX (100 + 0) / 2 = 50; bar 4 -DM 0.5 TR 1.5 -> +DM 0.25, -DM 0.5, TR 1.875: +DI 13.33,
    # -DI 26.67, DX 33.33, ADX (50 + 33.33) / 2 = 41.67
    v = _run("adx:2b", [{"h": 10, "l": 8, "c": 9}, {"h": 11, "l": 9, "c": 10.5}, {"h": 12, "l": 10, "c": 11}, {"h": 11.5, "l": 9, "c": 9.5}, {"h": 10, "l": 8.5, "c": 9}, {"c": None}])
    chk("ADX by hand (n = 2): None until the 4th bar, then 50 and 41.67 (DX 100, 0, 33.33 under Wilder's average); a bar with no close carries it",
        v[:3] == [None, None, None] and abs(v[3] - 50.0) < 1e-9 and abs(v[4] - 125.0 / 3) < 1e-9 and v[5] == v[4], str(v))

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
    got_a, want_a = _run("adx:14b", atape), wilder_sums(atape, 14)
    chk("ADX (14) equals Wilder's running-sum bookkeeping bar for bar on a %d-bar tape; the first value at the 28th bar; every value in [0, 100]" % len(atape),
        all(((g is None and w is None) or (g is not None and w is not None and abs(g - w) < 1e-9)) for g, w in zip(got_a, want_a)) and got_a[26] is None and got_a[27] is not None and all(0 <= g <= 100 for g in got_a if g is not None),
        str([None if g is None else round(g, 4) for g in got_a[25:32]]))
    w_ = ATR(3)
    chk("the ATR on Wilder's shared average: None until three true ranges are in, then their mean 2, then (2 x 2 + 2.5) / 3", [w_.step(b) for b in ({"h": 10, "l": 8, "c": 9}, {"h": 11, "l": 9, "c": 10.5}, {"h": 12, "l": 10, "c": 11}, {"h": 13, "l": 11, "c": 12.5}, {"h": 13, "l": 10.5, "c": 11})][1:] == [None, None, 2.0, (4.0 + 2.5) / 3])
    v = _run("cmf:2b", [b1, b1, b1, b1, b1, b2, b2, bad, bad, bad])
    chk("CMF: valid bars only, index-aged window, min(N,5) valid needed", v[0] is None and v[1] == 0.5 and v[5] == 0.0 and v[6] == -0.5 and v[7] is None, str(v))
    v = _run("cmffine:2b", [{"mfv": 1, "lit": 2}, {"mfv": None, "lit": None}, {"mfv": -1, "lit": 2}])
    chk("CMF fine: rolls over ALL candles (a minute-less candle = 0 flow), Σmfv/Σlit", v == [None, 0.5, -0.5], str(v))
    hs = [100, 110, 121, 108, 112, 130]; ls = [99, 109, 120, 107, 111, 129]; cs_ = [100, 110, 121, 108, 112, 130]   # the 10 % swing tape: the 121 high confirmed on bar 3, the 107 low on bar 5
    r5 = _series_asof(_sw.chip, "swings", [10], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)], 4)
    chk("as of the visible end (bar 4): the low at 3 is not a turn, the zig stops at 121@2, the tail runs 121 -> 107, columns padded to the tape, marks only for turns known by then",
        r5["cols"]["zig"][3] is None and r5["cols"]["tail"][2] == 121 and r5["cols"]["tail"][3] == 107 and len(r5["cols"]["zig"]) == 6 and r5["cols"]["zig"][5] is None and [(m["t"], m["dir"]) for m in r5["marks"]] == [(1, "up"), (3, "down")], str(r5["marks"]))
    gm = {"A": np.array([10, 11, 12, 11.5, 13, 12.0]), "B": np.array([20, 20, 22, 21, 26, 24.0]), "C": np.array([np.nan, 5, 5, 5, 5, 5.0])}
    gc = [{"c": 1, "di": 0}, {"c": 1, "di": 1}, {"c": 1, "di": 2}, {"c": 1, "di": 3}, {"c": 1, "di": 4}, {"c": 1, "di": 5}]
    br = basket_rects([{"a": 1, "b": 4, "p0": 1, "p1": 1, "side": "long", "why": "signal", "pct": 0, "dd": 0, "cl": 0}, {"a": 0, "b": 5, "p0": 1, "p1": 1, "side": "short", "why": "open", "pct": 0, "dd": 0, "cl": 0}], gc, gm)
    chk("the basket's numbers: bought at day 1's closes (11, 20, 5), sold at day 4's (13, 26, 5): the average move +16.06 %, no cost (the basket never dipped below its purchase), three members; a short from day 0 (A and B only, C unpriced) mirrored: -20 %, its cost the whole rise",
        br[0]["members"] == 3 and abs(br[0]["pct"] - ((13 / 11 + 26 / 20 + 1) / 3 - 1) * 100) < 1e-9 and br[0]["cl"] == 0.0
        and br[1]["members"] == 2 and abs(br[1]["pct"] - (-((12 / 10 + 24 / 20) / 2 - 1) * 100)) < 1e-9 and abs(br[1]["cl"] - 30.0) < 1e-9, str(br))
    G = {"o": 1, "c": 2}; R = {"o": 2, "c": 1}
    v = _run("streak:2,1,0b", [G, R, G, R, R, R]);          chk("streak(2, skip 1): +1 on the 2nd green with one red skipped, -1 after two reds", v == [-1, -1, 1, 1, -1, -1], str(v))
    v = _run("streak:2,0,0b", [G, R, G, G]);                chk("streak strict: an opposite candle resets the count", v == [-1, -1, -1, 1], str(v))
    v = _run("impact:0b", [{"o": 100, "c": 101, "v": 2, "vw": 100.5}]);   chk("impact = (c/o−1)/(vw·v); depth = 1/|impact|", abs(v[0]["impact"] - 0.01 / 201.0) < 1e-15 and abs(v[0]["depth"] - 201.0 / 0.01) < 1e-9)
    v = _run("impact:1b", [{"o": 100, "c": 100, "v": 1, "vw": 100}, {"o": 100, "c": 102, "v": 1, "vw": 101}])
    chk("impact gapless: from the PREVIOUS close (2%); the first bar falls back to its open (0)", v[0]["impact"] == 0 and abs(v[1]["impact"] - 0.02 / 101.0) < 1e-15)
    v = [x for x in _run("close:b", [{"c": 1}, {"c": 4}, {"c": 9}])];   d1 = _diff(v); d2 = _diff(d1)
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
            if len(w) < 20:
                out.append(None); continue
            k = len(w); mi = sum(a for a, _ in w) / k; mm = sum(b for _, b in w) / k
            cov = sum((a - mi) * (b - mm) for a, b in w) / k; var = sum((b - mm) ** 2 for _, b in w) / k
            out.append(cov / var)
        return out
    got_b = _run("beta:25b", bt2); want_b = hand_beta(bt2, 25)
    same_b = all((g is None and w is None) or (g is not None and w is not None and abs(g - w) < 1e-9) for g, w in zip(got_b, want_b))
    bt3 = [dict(b) for b in bt2]; bt3[24] = {"c": bt2[24]["c"]}                        # bar 24 has no benchmark: no pair; the value carries, and the next bar's pair spans the gap
    got_b3 = _run("beta:25b", bt3)
    chk("beta: cov / var over the last n return pairs equals the hand regression bar for bar (partial window from 20 pairs), None before 20 pairs; a bar without the benchmark carries the value",
        same_b and got_b[19] is None and got_b[20] is not None and got_b3[24] == got_b3[23] and got_b3[25] is not None, str([None if g is None else round(g, 4) for g in got_b[18:26]]) + " vs " + str([None if w is None else round(w, 4) for w in want_b[18:26]]))
    v = _run("rspy:0b", rb);   chk("rspy ratio telescopes to (A_end/A_start)/(B_end/B_start) = 4.0", v[0] is None and abs(v[2] - 4.0) < 1e-12, str(v))
    v = _run("rspy:1b", rb);   chk("rspy roll 1 = the 1-bar % change of the ARITHMETIC excess index (needs two index values: bar 2 = +70.71%)", v[1] is None and abs(v[2] - ((1 + (200/141.4213562373095 - 1) - (50/70.71067811865476 - 1)) - 1) * 100) < 1e-9, str(v))
    v = _run("rsec:0b", [{"c": 100, "bench_r": None}, {"c": 110, "bench_r": None}, {"c": 121, "bench_r": 0.10}])
    chk("a composite's null-return day is SKIPPED (stock return ignored that day too), then steps: 1.10/1.10 = 1.0", v[1] is None and abs(v[2] - 1.0) < 1e-12, str(v))
    v = _run("secavg:b", [{"bench_c": 1.5}, {"bench_c": None}]);   chk("secavg = the composite level per bar (None where none)", v == [1.5, None])
    v = _run("secspy:b", [{"bench_r": 0.10, "bench2_r": 0.0}, {"bench_r": 0.0, "bench2_r": 0.10}])
    chk("chain ratio = Π(1+rA)/(1+rB): 1.10 then 1.10/1.10 = 1.0", abs(v[0] - 1.1) < 1e-12 and abs(v[1] - 1.0) < 1e-12, str(v))
    v = _run("kalman:20b", bars([5.0] * 30));   chk("Kalman on a constant stays on it (seeded at the first value)", v[0] == 5.0 and abs(v[-1] - 5.0) < 1e-9)
    v = _run("kalman:20b", bars([1.0, None, None]));   chk("Kalman coasts on the trend across a null bar (level carried, slope 0)", v[1] == 1.0 and v[2] == 1.0)
    v = _run("poly:5b", bars([float(i * i) for i in range(8)]));   chk("trailing quadratic fits an exact parabola: value at the bar = y", v[3] is None and all(abs(v[i] - i * i) < 1e-6 for i in range(4, 8)), str(v))
    v = _run("vwema:2b", [{"c": 10, "v": 1, "vw": 10}, {"c": 20, "v": 3, "vw": 20}])   # k=2/3: num=10*1 -> 20*3*(2/3)+10/3 = 43.33 ; den=1 -> 3*(2/3)+1/3 = 2.333 -> 18.571
    chk("VWEMA = EMA(vw·v)/EMA(v), seeded at the first bar", abs(v[0] - 10) < 1e-12 and abs(v[1] - (43.333333333333336 / 2.3333333333333335)) < 1e-9, str(v))
    v = _run("nvwap:b", [{"c": 10, "v": 1, "vw": 10}, {"c": 30, "v": 1, "vw": 30}])   # $vol 10 and 30 -> (10*10 + 30*30)/(10+30) = 25
    chk("net $VWAP: Σ(p·$vol)/Σ($vol) from birth (dollar-weighted, not share-weighted): 25", v == [10.0, 25.0], str(v))
    sessions = [{"date": f"2026-01-{d:02d}", "di": i, "c": float(i + 1), "o": None, "h": None, "l": None} for i, d in enumerate([5, 6, 7, 8, 9, 12, 13, 14, 15, 16])]
    v = _day_based("sma:5d", [{"di": 4, "date": "2026-01-09"}, {"di": 9, "date": "2026-01-16"}], "1W", sessions)
    chk("1W candle carries the 5-session SMA as of its LAST session", v == [3.0, 8.0], str(v))
    def ms(day, hh, mm): return int(dt.datetime(2026, 1, day, hh, mm, tzinfo=dt.timezone(dt.timedelta(hours=-5))).timestamp() * 1000)
    intra = [{"t": ms(16, 9, 30), "o": 20, "h": 21, "l": 19, "c": 20}, {"t": ms(16, 9, 35), "o": 20, "h": 30, "l": 19, "c": 30}]
    v = _day_based("sma:5d", intra, "5m", sessions);      chk("5m: SMA(5d) = 4 completed sessions + the day's partial close, per candle", v == [10.0, 12.0], str(v))
    v = _day_based("atr:2d", intra, "5m", [dict(s, o=s["c"], h=s["c"] + 1, l=s["c"] - 1) for s in sessions])
    chk("5m: ATR(2d) partial day uses the RUNNING high/low, prev close = last completed session", v == [7.0, 11.5], str(v))
    v = _day_based("ema:2d", intra, "5m", sessions);      chk("intraday day-based never sees the day's final close", all(x is not None for x in v) and v[0] != v[1])
    ps = spectrum_periods(200);                           chk("spectrum ladder: 2..200 geometric, ~20 lines, strictly increasing", ps[0] == 2 and ps[-1] == 200 and 18 <= len(ps) <= 21 and all(x < y for x, y in zip(ps, ps[1:])), str(ps))
    chk("spectrum ladder: tiny maxes stay honest", spectrum_periods(2) == [2] and spectrum_periods(3) == [2, 3] and spectrum_periods(1) == [1])
    b6 = bars([1, 2, 3, 4, 5, 6])
    v = _run("spectrum:5b", b6)
    chk("spectrum EMAs == the standalone EMAs, period by period", [x["2"] for x in v] == _run("ema:2b", b6) and [x["5"] for x in v] == _run("ema:5b", b6), str(v[-1]))
    fan = REGISTRY["spectrum"][2]([5]);                   chk("spectrum fan keys == its ladder", fan == ("2", "3", "4", "5"), str(fan))
    up = _run("align:5b", bars(list(range(1, 13))))       # ladder [2,3,4,5]: longest seeds at bar 5
    chk("alignment: None until the LONGEST EMA seeds, then 1.0 on a straight rise", all(x["v"] is None for x in up[:4]) and up[5]["v"] == 1.0 and up[-1]["v"] == 1.0, str([x["v"] for x in up]))
    dn = _run("align:5b", bars(list(range(13, 1, -1))));  chk("alignment: 0.0 on a straight fall", dn[-1]["v"] == 0.0)
    fl = _run("align:5b", bars([7] * 12));                chk("alignment: ties are strictly NOT aligned -> 0.0 on constant closes", fl[-1]["v"] == 0.0)
    chk("alignment: hi/lo split == v masked at the 0.5 majority", all((x["hi"] == x["v"] and x["lo"] is None) if (x["v"] is not None and x["v"] > 0.5) else (x["hi"] is None and x["lo"] == x["v"]) for x in up + dn if x["v"] is not None))
    chk("the whole-series registry composes the two grammars: a structure name and a reader name are in, a stop on the structure is not, and each name goes to its own module",
        "swingsclwig" in SERIES_FN and "swturnbothclwigtrailwigre" in SERIES_FN and "swingswigtrailwig" not in SERIES_FN and "swtrailatr" not in SERIES_FN
        and SERIES_FN["swingswig"] is _sw.chip and _raises(lambda: SERIES_FN["swturnwig"]) and _raises(lambda: SERIES_FN["ema"]) and SERIES_GRAMMAR.startswith(_sw.GRAMMAR))
    base_sp, cm = split_costs("swturnwig:2,0.5b~c0.005/1/100/0.05")
    chk("split_costs: the base spec and the model; no suffix -> None", base_sp == "swturnwig:2,0.5b" and cm["slip"] == 0.05 and cm["shares"] == 100 and split_costs("ema:20b") == ("ema:20b", None))
    # AN INDICATOR ON ANOTHER SOURCE (2026-10-06): the tag, and the source's outputs placed on the chart's candles
    chk("the source tag: another ticker at a set size, this series at a set size, another ticker at the chart's size; a derivative chain stays on the source; none",
        split_source("sma:200b~sSPY/1W") == ("sma:200b", "SPY", "1W") and split_source("swingsclwig20:2b~s/1W") == ("swingsclwig20:2b", None, "1W")
        and split_source("macd:12,26,9b~sQQQ") == ("macd:12,26,9b", "QQQ", None) and split_source("sma:20b~sSPY/1W~d") == ("sma:20b~d", "SPY", "1W")
        and split_source("sma:20b") == ("sma:20b", None, None))
    K = [None, None, 0, 0, 1, 1, 3]                                   # a chart of 7 candles reading a source of 4: the source's candle 2 completes inside chart candle 6 with candle 3
    sub = {"cols": {"sw:2b:zig": [10, 12, 14, 16], "other:1b": [1, 2, 3, 4]}, "marks": {"sw:2b": [{"t": 1, "v": 5}, {"t": 2, "v": 6}]}, "rects": {"sw:2b": [{"a": 0, "b": 3, "pct": 1.0}]}}
    pl = _place_on(sub, "sw:2b", "sw:2b~sSPY/1W", K, 7)
    chk("placed on the chart's candles: each carries what the source had completed by its end (nothing before the first); a mark lands where its source candle completed - candle 2 completed inside chart candle 6; a box likewise; another spec's columns are not taken",
        pl["cols"] == {"sw:2b~sSPY/1W:zig": [None, None, 10, 11.5, 13, 14.5, 16]} and pl["marks"]["sw:2b~sSPY/1W"] == [{"t": 4, "v": 5}, {"t": 6, "v": 6}]
        and pl["rects"]["sw:2b~sSPY/1W"] == [{"a": 2, "b": 6, "pct": 1.0}], pl)
    K2 = [1, 1, 2, 3]                                                 # a chart that begins after the source's candles 0 and 1 completed
    sub2 = {"cols": {"sw:2b": [1, 2, 3, 4]}, "marks": {"sw:2b": [{"t": 0, "v": 1}, {"t": 1, "v": 2}, {"t": 3, "v": 4}]},
            "rects": {"sw:2b": [{"a": 0, "b": 1}, {"a": 1, "b": 3}, {"a": 2, "b": 3}]}}
    pl2 = _place_on(sub2, "sw:2b", "sw:2b~sQQQ/1W", K2, 4, before=1)
    chk("what completed before the chart began is not on it: its marks are left out (never piled on the first candle), a box that ended there is left out, one that began there is cut at the first candle",
        pl2["marks"]["sw:2b~sQQQ/1W"] == [{"t": 3, "v": 4}] and pl2["rects"]["sw:2b~sQQQ/1W"] == [{"a": 0, "b": 3}, {"a": 2, "b": 3}] and pl2["cols"]["sw:2b~sQQQ/1W"] == [2, 2, 3, 4], pl2)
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
        [None if v is None else round(v, 9) for v in got_z] == want_z and _place_on({"cols": {"sw:2b:ph": [1, 2, 3, 4]}}, "sw:2b", "x", [None, 0, 0, 1], 4)["cols"]["x:ph"] == [None, 1, 1, 2], got_z)
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
