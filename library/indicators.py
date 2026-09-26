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
Formulas replicate the browser's (emaSeries/smaSeries/rsiSeries/atrSeries/macdSeries — the parity
targets): EMA seeded by the SMA of the first p values, gaps carry the last value; Wilder RSI seeded on
the first change; Wilder ATR seeded by the mean of the first p true ranges; MACD = EMA(f)-EMA(s),
signal = EMA(sig) of the line, hist = line - signal.
"""

import math
import re

import numpy as np

import candles as _c
import dataset_query as dq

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


class ATR:
    """Wilder ATR over (h, l, c): TR = max(h-l, |h-pc|, |pc-l|); seeded by the mean of the first p TRs.
    A closes-only bar (h/l None) uses the close as its range (close-to-close), like the browser."""
    def __init__(self, p):
        self.p, self.pc, self.atr, self.seed = p, None, None, []

    def copy(self):
        o = ATR(self.p); o.pc, o.atr, o.seed = self.pc, self.atr, list(self.seed); return o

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
            return self.atr
        tr = max(h - l, abs(h - pc), abs(pc - l))
        if self.atr is None:
            self.seed.append(tr)
            if len(self.seed) == self.p:
                self.atr = sum(self.seed) / self.p
        else:
            self.atr = (self.atr * (self.p - 1) + tr) / self.p
        return self.atr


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


class VWAP:
    """Each candle's OWN volume-weighted average price: the server candle's vw; typical price (h+l+c)/3
    where vw is missing (a benchmark shell, a gap); the close where h/l are unknown. Stateless."""
    def __init__(self):
        pass

    def copy(self):
        return VWAP()

    def step(self, bar):
        vw, c = bar.get("vw"), bar.get("c")
        if vw is not None:
            return vw
        if c is None:
            return None
        h, l = bar.get("h"), bar.get("l")
        return (h + l + c) / 3 if (h is not None and l is not None) else c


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
        p = bar.get("vw") if bar.get("vw") is not None else c
        self.sw += v; self.sd += p * v
        return self.sd / self.sw


class RANGEPCT:
    """THE TYPICAL DAY'S RANGE over the last n bars, in percent of the price: the mean of true range / close - the x ATR swing
    unit's own arithmetic (_trail_atr_pct, the same numbers bar for bar - a rig holds them equal) with the window a parameter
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
            px = bar.get("vw") if bar.get("vw") is not None else bar.get("c")
            if px is not None:
                d = v * px; self.q.append(d); self.sm += d
        while len(self.q) > self.n:
            self.sm -= self.q.pop(0)
        return (self.sm / len(self.q)) if len(self.q) >= 5 else None


class WIGGLE:
    """THE STOCK'S OWN WIGGLE as a chip, in percent of the price: the running median of true range / close over the whole history
    so far - the x wiggle swing unit (_wiggle_pct, the same numbers bar for bar - a rig holds them equal). No parameter."""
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
        if len(self.trs) >= WIG_MIN:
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
            p = bar.get("vw") if bar.get("vw") is not None else bar.get("c")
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
            p = bar.get("vw") if bar.get("vw") is not None else bar.get("c")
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
# trailing ATR% ("swingsatr:2b" = 2xATR, causal, per bar). Ported verbatim from the browser's
# trailAtrPct / swingPivots / swingLines / swingBreakSeries / swingTrailSeries / swingTradeRects (the
# parity targets). Whole-series functions, not machines: the zigzag is hindsight by nature (drawn
# between CONFIRMED pivots), so it can only be produced over the series; the levels (ph/pl), the
# +-1 signal, the trail stop, the marks and the trade rectangles are lookahead-free by construction —
# each pivot is used from the bar where it became knowable (its confirmation bar).
def _trail_atr_pct(highs, los, closes, win=63):
    """Trailing ATR as a fraction of price per bar, strictly causal: rolling mean of TR/close over the last
    `win` valid bars, defined once >= 5 are in (null before — no threshold, no pivot can confirm)."""
    N = len(closes)
    tr = [None] * N
    prev = None
    for i in range(N):
        h = highs[i] if highs is not None and highs[i] is not None else closes[i]
        l = los[i] if los is not None and los[i] is not None else closes[i]
        c = closes[i]
        if c is None or h is None or l is None:
            continue
        tr[i] = (max(h, prev) - min(l, prev)) if prev is not None else h - l
        prev = c
    out = [None] * N
    q, sm = [], 0.0
    for i in range(N):
        if tr[i] is not None and closes[i] is not None and closes[i] > 0:
            r = tr[i] / closes[i]; q.append(r); sm += r
        while len(q) > win:
            sm -= q.pop(0)
        if len(q) >= 5:
            out[i] = sm / len(q)
    return out


WIG_MIN = 20                                       # bars needed before the wiggle is defined (a fresh listing has no wiggle yet: no threshold, no pivot can confirm)


def _wiggle_pct(highs, los, closes, min_n=WIG_MIN):
    """THE STOCK'S OWN WIGGLE, window-free (a swing unit with no time window): per
    bar, the median of the day's TRUE RANGE as a fraction of the close over the WHOLE history so far - the ATR's meaning (a typical
    day's range, gaps included) with no window: a property of the instrument, not of the last quarter; causal (bars <= t); defined
    once `min_n` bars are in. The first reading measured the smallest turn-to-turn leg instead - about two days of range on every
    name - so k on the wiggle chip meant twice what it means on the ATR chip; retired the same day."""
    import bisect
    N = len(closes); out = [None] * N; trs = []; prev = None
    for i in range(N):
        h = highs[i] if highs is not None and highs[i] is not None else closes[i]
        l = los[i] if los is not None and los[i] is not None else closes[i]
        c = closes[i]
        if c is None or h is None or l is None or c <= 0:
            out[i] = out[i - 1] if i else None                 # a missing bar carries the unit forward
            continue
        tr = (max(h, prev) - min(l, prev)) if prev is not None else h - l
        prev = c
        bisect.insort(trs, tr / c)
        if len(trs) >= min_n:
            m = len(trs) // 2
            out[i] = trs[m] if len(trs) % 2 else (trs[m - 1] + trs[m]) / 2
    return out


def _tick(i, n):
    """A checkpoint every so many bars inside the long walks (2026-09-26): the route's job, if any, sees progress and can stop the walk."""
    import derivations
    derivations.tick(i, n)


def _swing_pivots(highs, los, thr, state=None, trace=None):
    """Backward-looking ZigZag on the wicks; thr = fraction or per-bar list. Each pivot: {i, px, hi, conf, lvl}. `state`, when
    given, is filled with the walk's end: the direction and the running extremes - the leg not yet confirmed. `trace`, when
    given (a list), receives the same three facts AFTER EVERY BAR - (direction, running high, running low) - so a reader can
    place an order at the confirmation level the walk itself will judge the next bar against.
    PLACEABLE BY CONSTRUCTION: the level a bar is judged against is the one that could rest on the book from the previous close - the running
    extreme as of the previous bar (a bar never confirms its own extreme) and the unit as of the previous bar (thr[i-1])."""
    N = len(highs)
    th = (lambda i: (thr[i - 1] if i >= 1 else None)) if isinstance(thr, list) else (lambda i: thr)   # the unit placed at the previous close
    piv = []
    d, hiI, hiP, loI, loP = 0, -1, None, -1, None
    for i in range(N):
        if i & 2047 == 0:
            _tick(i, N)
        h, l = highs[i], los[i]
        if h is None or l is None:
            continue
        t = th(i)
        if t is None:
            continue
        if hiP is None:
            hiI = loI = i; hiP = h; loP = l
            continue
        # previous bar set the level; a bar that crosses it fills there whatever else the bar did; only a bar that confirms nothing
        # moves the running extremes
        if d >= 0 and hiI < i and l <= hiP * (1 - t):
            piv.append({"i": hiI, "px": hiP, "hi": True, "conf": i, "lvl": hiP * (1 - t)}); d = -1; loI, loP = i, l
        elif d <= 0 and loI < i and h >= loP * (1 + t):
            piv.append({"i": loI, "px": loP, "hi": False, "conf": i, "lvl": loP * (1 + t)}); d = 1; hiI, hiP = i, h
        else:
            if d >= 0 and h >= hiP:
                hiI, hiP = i, h
            if d <= 0 and l <= loP:
                loI, loP = i, l
        if trace is not None:
            while len(trace) < i:
                trace.append(trace[-1] if trace else (0, None, None))
            trace.append((d, hiP, loP))
    if trace is not None:
        while len(trace) < N:
            trace.append(trace[-1] if trace else (0, None, None))
    if state is not None:
        state.update({"d": d, "hiI": hiI, "hiP": hiP, "loI": loI, "loP": loP})
    return piv


def _swing_lines(highs, los, thr):
    st = {}; run = []
    piv = _swing_pivots(highs, los, thr, st, trace=run)             # run[i] = (direction, running high, running low) AS OF bar i's close: what an order placed at that close can be measured from
    N = len(highs)
    zig, ph, pl = [None] * N, [None] * N, [None] * N
    for k in range(1, len(piv)):
        A, B = piv[k - 1], piv[k]
        span = (B["i"] - A["i"]) or 1
        for i in range(A["i"], B["i"] + 1):
            zig[i] = A["px"] + (B["px"] - A["px"]) * (i - A["i"]) / span
    for v in piv:
        arr = ph if v["hi"] else pl
        for i in range(v["conf"], N):
            arr[i] = v["px"]
    tail = [None] * N
    if piv and st.get("d"):
        last = piv[-1]
        ci, cp = (st["hiI"], st["hiP"]) if st["d"] > 0 else (st["loI"], st["loP"])
        if ci > last["i"]:
            span = ci - last["i"]
            for i in range(last["i"], ci + 1):
                tail[i] = last["px"] + (cp - last["px"]) * (i - last["i"]) / span
    knownh, knownl = [None] * N, [None] * N            # WHEN A TURN BECAME KNOWN: its price held from its bar to its confirming bar (the delay, drawn); highs and lows apart so stretches never collide
    for v in piv:
        arr = knownh if v["hi"] else knownl
        for i in range(v["i"], v["conf"] + 1):
            arr[i] = v["px"]
    return {"piv": piv, "zig": zig, "ph": ph, "pl": pl, "tail": tail, "knownh": knownh, "knownl": knownl, "run": run}


def _swing_break(highs, los, closes, thr):
    sw = _swing_lines(highs, los, thr)
    N = len(closes); out = [None] * N; s = -1
    for i in range(N):
        p = closes[i]
        if p is None:
            out[i] = s; continue
        if sw["pl"][i] is not None and p < sw["pl"][i]:
            s = -1
        elif sw["ph"][i] is not None and p > sw["ph"][i]:
            s = 1
        out[i] = s
    return out


def _swing_trail(highs, los, closes, thr):
    sw = _swing_lines(highs, los, thr)
    N = len(closes); out = [None] * N; stopA = [None] * N
    thr_at = (lambda i: thr[i]) if isinstance(thr, list) else (lambda i: thr)
    s, peak, stop = -1, None, None
    NEG = float("-inf")
    for i in range(N):
        p = closes[i]
        if p is None:
            out[i] = s; stopA[i] = stop if s == 1 else None; continue
        if s == 1:
            if p > peak:
                peak = p
            th = thr_at(i); trail = peak * (1 - th) if th is not None else None
            f = stop if stop is not None else NEG
            if sw["pl"][i] is not None and sw["pl"][i] > f:
                f = sw["pl"][i]
            if trail is not None and trail > f:
                f = trail
            stop = None if f == NEG else f
            if stop is not None and p < stop:
                s, peak, stop = -1, None, None
        elif sw["ph"][i] is not None and p > sw["ph"][i]:
            s, peak = 1, p
            th = thr_at(i); f = NEG
            if sw["pl"][i] is not None and sw["pl"][i] > f:
                f = sw["pl"][i]
            if th is not None and p * (1 - th) > f:
                f = p * (1 - th)
            stop = None if f == NEG else f
        out[i] = s; stopA[i] = stop if s == 1 else None
    return {"sig": out, "stop": stopA}


def _fill_up(o, lvl):
    """A resting BUY at `lvl`: filled at the open when the bar opens through it (a gap up), else at the level."""
    return o if (o is not None and o >= lvl) else lvl


def _fill_down(o, lvl):
    """A resting SELL at `lvl`: filled at the open when the bar opens through it (a gap down), else at the level."""
    return o if (o is not None and o <= lvl) else lvl


def _swing_turn(sw, closes, opens=None):
    """SWING TURN as RESTING ORDERS ("the confirmation triangles are good places to long and short";
    2026-09-13: "can't the buy orders and sell orders all be resting? because we already know the level"): +1 from an up-triangle,
    filled at the low's confirmation level (or the open through it), until the next down-triangle, filled at the high's level (or
    the open through it). Returns (sig, {bar: fill})."""
    N = len(closes); out = [None] * N; s = -1; fills = {}
    ev = {v["conf"]: v for v in sw["piv"]}
    for i in range(N):
        v = ev.get(i)
        if v is not None:
            o = opens[i] if opens is not None else None
            s = -1 if v["hi"] else 1
            fills[i] = _fill_down(o, v["lvl"]) if v["hi"] else _fill_up(o, v["lvl"])
        out[i] = s
    return out, fills


def _swing_break_touch(sw, closes, opens, highs, lows):
    """SWING BREAK as EVENTS, as RESTING ORDERS (a break
    is an event, not a state). A BREAK is the first touch of a confirmed swing high not yet broken - the level known at the
    previous close - filled there or at the open through it; a DOWN-BREAK the first touch of a confirmed swing low not yet
    broken. Each confirmed level breaks once; the opposite event re-arms the levels (a long's own exit is the touch of the last
    confirmed low, broken before or not). There is no state between events: a stop-out leaves the reader flat and the next
    break of a new confirmed high enters again (CVNA 2023-02-01: the old +1/-1 machine ignored that break because its state was
    still +1 from the break before the stop-out, and sat out the move). Returns (dir, {bar: fill}): dir = the last event's
    direction per bar, 0 before the first; on a flat book that touches both levels on one bar the level nearer the open is the
    one reached first. The close-based _swing_break stays for the engine's ported strategies."""
    N = len(closes); out = [None] * N; s = 0; fills = {}
    piv = sw["piv"]
    hiAt, loAt = [None] * N, [None] * N                  # the last confirmed high / low as of the previous close, by pivot index
    for k, v in enumerate(piv):
        arr = hiAt if v["hi"] else loAt
        for i in range(v["conf"] + 1, N):
            arr[i] = k
    brokenU = brokenD = None                             # the level already broken in each direction; re-armed by the opposite event
    for i in range(N):
        if closes[i] is None or i == 0:
            out[i] = s
            continue
        o = opens[i] if opens is not None else None
        h = highs[i] if highs is not None and highs[i] is not None else closes[i]
        l = lows[i] if lows is not None and lows[i] is not None else closes[i]
        ku, kd = hiAt[i], loAt[i]
        up = piv[ku]["px"] if ku is not None else None
        dn = piv[kd]["px"] if kd is not None else None
        hitU = ku is not None and ku != brokenU and h >= up
        hitD = kd is not None and kd != brokenD and l <= dn
        if hitU and hitD:                                # both levels reached on one bar: the bar left its open toward the nearer one first
            o_ = o if o is not None else closes[i]
            if o_ - dn <= up - o_:
                hitU = False
            else:
                hitD = False
        if hitU:
            s = 1; brokenU, brokenD = ku, None; fills[i] = _fill_up(o, up)
        elif hitD:
            s = -1; brokenD, brokenU = kd, None; fills[i] = _fill_down(o, dn)
        out[i] = s
    return out, fills


def _apply_stop(raw, closes, kind, dist, sw, bars, opens=None, lows=None, rule_fills=None, side=1, highs=None, gated=None, reenter=False, small_leg=None, after_loss=False, events_break=False, refused=None, real=None, memo=False, memo_ref=None, tail=None):
    """A STOP over an entry rule's state, as a RESTING ORDER, for ONE SIDE of the book (side +1 = the long
    taken while the state is +1, side -1 = the short while it is -1; the bidirectional reader). The stop is LIVE FROM
    THE FILL (the bracket goes in with the entry): placed from the entry fill - trailing = the running HIGH
    since the fill (the running low for a short) less / plus the distance, as IBKR's trailing stop trails (
    on the entry bar only the close is surely after a level fill, the bar's extreme after an open fill), fixed = the fill less / plus the distance,
    swing = the last confirmed swing low (long) / high (short) - and judged on the ENTRY BAR itself as far as a daily bar can
    order it: an entry at the open leaves the whole bar after it, so the bar's low (high) decides; an entry at a level inside
    the bar is judged by the CLOSE, the last print; a low beyond the stop with the close back above it is left to the next bar.
    From the next bar on: the level in force during a bar is set by the bars before it; it fills at the level when the low
    (high) touches it, at the open when the bar opens through it. The rule's own exit is a resting order too (rule_fills); when
    both would fill on one bar the one reached FIRST fills - the higher for a long (the way down), the lower for a short (the
    way up); at one price the rule's own exit is the one named. The time stop leaves at the close of its bar. Having left early,
    the position stays flat until the rule's next fill on this side. Returns (the POSITION per bar: side while in at the close,
    0 otherwise; the level per bar; the FILLS in time order: [(bar, "in" | "out", price, why)], why = "entry" | "re-entry" (an
    "in": what opened it) | "signal" (the rule's own exit) | "stop" | "time" | "turn"; the resting RE-ENTRY level per bar while one waits). RE-ENTRY (
    `reenter`): a stop-out leaves a resting entry at the stop-out price, in force from the next bar - the price coming back
    through it fills it (at the level, at the open through it), the stop restarts from that fill; the rule's next fill cancels
    it and the reader waits for a turn entry again. THE LEG RULE: the re-entry lives only while the swing's leg, as known at the previous close (the last
    pivot confirmed before the bar: a low = up, a high = down), runs with the side - against it the resting entry is cancelled
    and none is placed. THE RE-ENTERED POSITION LEAVES WITH ITS SWING: a position a
    re-entry opened rests a sell at the confirmation level of the running high (a buy at the running low's, for a short) beside
    its stop; the bar that confirms the swing's end fills it there (at the open through it), the one reached first of the two
    fills; a position still held after the leg turned leaves at the next open. Its fill is why = "turn". AFTER A LOSS, ENTER
    ONLY ON A BREAK (`after_loss`): once a trade on this side has not paid (break-even counts), the side's
    next entry must be a BREAK - through the last confirmed swing high (low, for a short) as known at the previous close. A rule
    entry whose fill already sits beyond that level passes; otherwise it is refused (recorded in `refused`) and an order rests at
    the level, re-placed as it moves, until the rule's next fill; a losing stop-out rests that break order instead of a
    re-entry at the stop-out price. A winning trade returns the side to normal. `events_break`: the rule's entries are breaks
    already (the break reader), so only the re-entry changes. A break entry's fill is why = "break"."""
    N = len(closes); pos = [0] * N; stopA = [None] * N; fl = []; restA = [None] * N; rest = None
    rule_fills = rule_fills or {}; gated = gated or set()
    sgn = 1 if side > 0 else -1
    beyond = (lambda v, L: v <= L) if sgn > 0 else (lambda v, L: v >= L)
    inpos, entry_i, best, lvl, fixed_lvl = False, None, None, None, None
    dist_at = (lambda i: (dist[i - 1] if i >= 1 else None)) if isinstance(dist, list) else (lambda i: dist)   # THE UNIT PLACED AT THE PREVIOUS CLOSE (2026-09-24, the Books foundation): the stop's distance on bar i is the unit as of bar i - 1 - what an order resting from that close can carry; the swing's threshold already reads it so (_swing_pivots)
    leg = [0] * N                                                  # THE LEG as known at the previous close: +1 from the bar after a low was confirmed, -1 after a high, 0 before the first pivot
    endl = [None] * N                                              # THE SWING'S END: the confirmation level of the pivot against the side, on the bar that confirmed it
    for v in (sw["piv"] if sw else []):
        for j in range(v["conf"] + 1, N):
            leg[j] = -1 if v["hi"] else 1
        if (v["hi"] and sgn > 0) or (not v["hi"] and sgn < 0):
            endl[v["conf"]] = v["lvl"]
    re_pos = False                                                 # the open position was opened by a re-entry
    floor = None; prev_buy = None
    fl_ = lambda v: v if (floor is None or v is None) else (max(v, floor) if sgn > 0 else min(v, floor))
    entry_px = None; lost = False; armed = False                   # AFTER A LOSS: the last trade's result on this side; a break order pending
    memo_on = False; memo_legs = []; memo_lvl = None
    leg_end = {}                                                   # bar -> (the length of the leg WITH the side that a pivot confirmed on that bar - a high's up-leg for a long, from the low pivot before it - as a fraction of its start; whether a PLAIN TURN would have paid on it: in at the low's confirmation fill, out at the high's)
    run = (sw.get("run") if sw else None) or []
    if sw and memo:
        pv = sorted(sw["piv"], key=lambda v: v["conf"])
        for k_, v in enumerate(pv):
            if (v["hi"] and sgn > 0) or (not v["hi"] and sgn < 0):
                prev_ = next((u for u in reversed(pv[:k_]) if u["hi"] != v["hi"]), None)
                if prev_ is not None and prev_["px"]:
                    fin, fout = rule_fills.get(prev_["conf"]), rule_fills.get(v["conf"])
                    paid = (fin is not None and fout is not None and (fout - fin) * sgn > 0)
                    leg_end[v["conf"]] = (abs(v["px"] / prev_["px"] - 1), paid)
    def blevel(i):                                                 # the break level in force on bar i: the last confirmed swing high (low) as known at the previous close
        return ((sw["ph"][i - 1] if sgn > 0 else sw["pl"][i - 1]) if (sw and i >= 1) else None)
    def turn_exit(i, o):                                           # the re-entered position's exit on bar i: (price, "turn") or None
        if not re_pos:
            return None
        if leg[i] != sgn:
            return (o, "turn")                                     # the swing ended before this bar - out at the open
        if endl[i] is not None:
            return ((o if beyond(o, endl[i]) else endl[i]), "turn")   # the confirming bar: at the level, at the open through it
        return None
    for i in range(N):
        if i & 2047 == 0:
            _tick(i, N)
        p = closes[i]; r = raw[i]
        if rest is not None and leg[i] != sgn:
            rest = None                                            # THE LEG RULE: the swing runs against the side - the resting re-entry is cancelled
        if rest is not None and small_leg is not None and small_leg[i] != sgn:
            rest = None
        if p is None:
            pos[i] = side if inpos else 0
            continue
        o = opens[i] if opens is not None and opens[i] is not None else p
        x = (lows[i] if lows is not None and lows[i] is not None else p) if sgn > 0 else (highs[i] if highs is not None and highs[i] is not None else p)   # the adverse extreme of the bar
        fav = (highs[i] if (highs is not None and highs[i] is not None) else p) if sgn > 0 else (lows[i] if (lows is not None and lows[i] is not None) else p)   # the favourable extreme of the bar
        so, sx, sfav = o, x, fav
        if real is not None:
            ro, rh, rl = real[0][i], real[1][i], real[2][i]
            so = ro if ro is not None else o
            sx = ((rl if rl is not None else x) if sgn > 0 else (rh if rh is not None else x))
            sfav = ((rh if rh is not None else fav) if sgn > 0 else (rl if rl is not None else fav))
        rest_live, armed_live = rest, armed                        # THE ORDERS ON THE BOOK DURING THIS BAR: placed by the previous close; a turn this bar's close confirms cancels them AFTER the bar (an order the bar reached has filled), and the reader waits for a turn entry again
        if i in rule_fills:
            rest = None                                            # the re-entry: the rule's fill cancels it (the leg rule has, from the next bar, anyway); THE BREAK ORDER IS NOT CANCELLED BY A TURN - it rests from the loss until an entry
        memo_judged = False                                        # the leg's verdict is given once per bar, after the bar's fills (a resting order fills at the open before anything the close reveals)
        memo_lvl = None
        if memo_on and memo_legs and i >= 1 and i - 1 < len(run):  # the memo level on this bar: the running low (high, for a short) as of the previous close, plus the losing legs' average - it moves down with every lower low, and stays from a confirmed low until the leg turns
            base = run[i - 1][2] if sgn > 0 else run[i - 1][1]
            if base is not None:
                memo_lvl = base * (1 + sgn * sum(memo_legs) / len(memo_legs))
        if inpos:
            cands = []
            if kind == "time":
                if bars and i - entry_i >= bars:
                    cands.append((p, "time"))                      # time: leaves at the close
            elif lvl is not None:
                stopA[i] = lvl                                     # the level in force during this bar
                if beyond(so, lvl):
                    cands.append((so, "stop"))                     # opened through the stop: filled at the open
                elif beyond(sx, lvl):
                    cands.append((lvl, "stop"))                    # traded at the stop: filled at the level
            if r != side:
                cands.append((rule_fills.get(i, p), "signal"))     # the rule's own exit, at its resting level (or the close for a rule without one)
            te = turn_exit(i, o)
            if te is not None:
                cands.append(te)                                   # THE SWING'S END: the re-entered position leaves with its swing
            if cands:
                px = max(cd[0] for cd in cands) if sgn > 0 else min(cd[0] for cd in cands)   # the level reached first: the higher on the way down, the lower on the way up
                why = "signal" if (px, "signal") in cands else next(cd[1] for cd in cands if cd[0] == px)
                if real is not None and any(cd[1] == "stop" for cd in cands):   # in the closes view every other exit is decided AT THE CLOSE; a stop that triggers during the day came first
                    px, why = next(cd for cd in cands if cd[1] == "stop")
                inpos = False; fl.append((i, "out", px, why)); pos[i] = 0
                lost = (px - entry_px) * sgn <= 0                  # the trade's result: a trade that did not pay counts as a loss
                if memo:
                    memo_judged = True
                    if i in leg_end:                               # the trade's leg completed with its exit (a turn exit): a losing LEG joins the memo and keeps it on, a paying leg closes it - whatever this trade's own result (a memo entry can lose on a paying leg by entering late: not evidence)
                        if leg_end[i][1]:
                            memo_on, memo_legs = False, []
                        else:
                            memo_on = True; memo_legs.append(leg_end[i][0])
                    elif lost:                                     # a stop-out before the leg ended: the memo opens (or stays), and the leg is judged when its end confirms
                        memo_on = True
                    else:
                        memo_on, memo_legs = False, []
                if after_loss and lost:
                    armed = True                                   # AFTER A LOSS (any exit): the break order rests at the last confirmed high from the next bar until an entry; no re-entry at the stop-out price - only a break gets back in
                if reenter and why == "stop" and not (memo and lost) and not (after_loss and lost):   # under the memo a losing stop-out rests nothing: the memo level is the only way back in
                    prev_buy = entry_px if lost else None
                    rest = (max(px, entry_px) if sgn > 0 else min(px, entry_px))
                if not (why != "time" and opens is not None and opens[i] is not None and abs(px - opens[i]) < 1e-12):
                    continue                                       # an exit inside the bar or at its close: nothing else fills today
                inpos = False                                      # AN EXIT AT THE OPEN LEAVES THE WHOLE BAR TO THE RESTING ORDERS (found on AAPL 2018-10-24 once re-entries could fill on a turn's bar: the re-entered position left at the open the up-turn's own buy filled at - the same price, the same moment - and the buy was skipped): fall through to the entry section, whose orders are the ones placed by the previous close
            if inpos:                                           # the position held through the bar (an exit at the open fell through, and reaches the entry section below)
                ext = sfav if real is not None else ((highs[i] if (highs is not None and highs[i] is not None) else p) if sgn > 0 else (lows[i] if (lows is not None and lows[i] is not None) else p))
                if (ext > best) if sgn > 0 else (ext < best):
                    best = ext
                if kind == "trail":
                    d = dist_at(i); lvl = best * (1 - sgn * d) if d is not None else lvl
                elif kind == "fixed":
                    lvl = fixed_lvl
                elif kind == "swing":
                    lvl = sw["pl"][i] if sgn > 0 else sw["ph"][i]
                lvl = fl_(lvl)
                pos[i] = side
                continue
        pe = None; re_pos = False; brk_in = False; memo_in = False
        if memo_on and memo_lvl is not None:                       # THE MEMO LEVEL rests from the previous close: filled at it, or at the open through it
            restA[i] = memo_lvl
            if (o >= memo_lvl) if sgn > 0 else (o <= memo_lvl):
                pe = o
            elif (fav >= memo_lvl) if sgn > 0 else (fav <= memo_lvl):
                pe = memo_lvl
            if pe is not None:
                memo_in = True
        if memo_on and i in rule_fills and r == side and pe is None:   # under the memo a turn is not bought: the entry waits at the level (hollow mark, stem to it)
            if memo_ref is not None:
                memo_ref.append((i, memo_lvl, side))
        elif pe is None and i in rule_fills and r == side and i not in gated:       # the rule's fill on this side: a fresh entry at it (unless a gate refused it); the stop is placed from it and is LIVE FROM THE FILL
            bl = blevel(i)
            if after_loss and lost and not events_break and not (bl is not None and ((rule_fills[i] >= bl) if sgn > 0 else (rule_fills[i] <= bl))):
                armed = True                                       # AFTER A LOSS: a turn is not enough - the entry waits for the break
                if refused is not None:
                    refused.append((i, bl, side))
                if armed_live and bl is not None:
                    restA[i] = bl                                  # the break order was on the book during this bar
                    if (fav >= bl) if sgn > 0 else (fav <= bl):
                        pe = bl; armed = False; brk_in = True      # the refused turn's own bar ran on to the break level: the order resting there filled, on this bar
            elif armed_live and bl is not None:
                restA[i] = bl; pe = o if ((o >= bl) if sgn > 0 else (o <= bl)) else bl; armed = False; brk_in = True   # the turn's fill passes the break level, so the break order - resting below it - was reached first (at the open when the open is through both)
            else:
                pe = rule_fills[i]
        elif pe is None and armed_live:                            # THE BREAK ORDER: at the last confirmed high (low) known at the previous close, filled when the bar goes through it - whatever the close then confirms
            bl = blevel(i)
            if bl is not None:
                restA[i] = bl
                if (o >= bl) if sgn > 0 else (o <= bl):
                    pe = o
                elif (fav >= bl) if sgn > 0 else (fav <= bl):
                    pe = bl
                if pe is not None:
                    armed = False; brk_in = True
        elif pe is None and rest_live is not None:                 # RE-ENTRY: the resting entry at the stop-out price, filled when the bar comes back through it - whatever the close then confirms
            restA[i] = rest_live
            if (o >= rest_live) if sgn > 0 else (o <= rest_live):
                pe = o                                             # opened through it: filled at the open
            elif (fav >= rest_live) if sgn > 0 else (fav <= rest_live):
                pe = rest_live                                     # reached inside the bar: filled at the level
            if pe is not None:
                rest = None; re_pos = True
        if pe is not None:
            floor = prev_buy if re_pos else None                   # only a re-entry after a LOSS carries the floor; a fresh entry has none
            armed = False                                          # an entry of any kind consumes the pending break order
            inpos, entry_i, best, entry_px = True, i, pe, pe
            fl.append((i, "in", pe, "re-entry" if re_pos else "break" if brk_in else "memo" if memo_in else "entry"))   # the fill says what opened it: the rule, the resting re-entry, the break after a loss, or the memo level
            d0 = dist_at(i) if kind in ("trail", "fixed") else None
            lvl = (pe * (1 - sgn * d0) if d0 is not None else None) if kind in ("trail", "fixed") else (sw["pl"][i] if sgn > 0 else sw["ph"][i]) if kind == "swing" else None
            lvl = fl_(lvl)
            fixed_lvl = lvl if kind == "fixed" else None
            stopA[i] = lvl
            at_open = abs(pe - o) < 1e-12
            ec = []                                                # THE ENTRY BAR: an open fill leaves the whole bar after it (the extreme decides); a level fill is judged by the close, the last print
            if lvl is not None and (beyond(x, lvl) if at_open else beyond(p, lvl)):
                ec.append((lvl, "stop"))
            if re_pos and endl[i] is not None and (beyond(x, endl[i]) if at_open else beyond(p, endl[i])):
                ec.append((endl[i], "turn"))                       # the re-entry filled on the very bar that ended its swing (CVNA 2023-12-26): out at the confirmation level
            if (memo_in or brk_in) and r != side and i in rule_fills and (beyond(x, rule_fills[i]) if at_open else beyond(p, rule_fills[i])):
                ec.append((rule_fills[i], "signal"))               # the memo level or the break order filled on the very bar that confirmed the turn against the side (AAPL 2020-03-03): the turn's resting sell takes it out the same day
            if ec:
                px, why = max(ec) if sgn > 0 else min(ec)          # the one reached first: the higher for a long
                inpos = False; fl.append((i, "out", px, why))
                lost = (px - entry_px) * sgn <= 0
                if memo:
                    memo_judged = True
                    if i in leg_end:
                        if leg_end[i][1]:
                            memo_on, memo_legs = False, []
                        else:
                            memo_on = True; memo_legs.append(leg_end[i][0])
                    elif lost:
                        memo_on = True
                    else:
                        memo_on, memo_legs = False, []
                if after_loss and lost:
                    armed = True
                if reenter and why == "stop" and not (memo and lost) and not (after_loss and lost):
                    prev_buy = pe if lost else None
                    rest = (max(lvl, pe) if sgn > 0 else min(lvl, pe))   # a same-day stop-out rests its re-entry too, at the stricter of the fill and the stop
            if inpos and kind == "trail":                          # the trail after the entry bar: from the bar's extreme when the fill was the open (the whole bar after it), else from the close (the one print surely after the fill)
                fav = (highs[i] if (highs is not None and highs[i] is not None) else p) if sgn > 0 else (lows[i] if (lows is not None and lows[i] is not None) else p)
                ext = (fav if at_open else p) if lvl is not None else p
                if (ext > best) if sgn > 0 else (ext < best):
                    best = ext
                d0 = dist_at(i)
                lvl = fl_(best * (1 - sgn * d0) if d0 is not None else lvl)
        if memo and memo_on and not inpos and i in leg_end and not memo_judged:
            if leg_end[i][1]:
                memo_on, memo_legs = False, []
            else:
                memo_legs.append(leg_end[i][0])
        pos[i] = side if inpos else 0
    if tail is not None:                                           # THE STATE AT THE LAST CLOSE (the Books foundation, 2026-09-24): what orders_after reads to place the next bar's orders
        piv_ = sw["piv"] if sw else []
        tail.append({"inpos": inpos, "entry_px": entry_px, "best": best, "lvl": lvl, "stop": kind or "", "dist": dist_at(N), "rest": rest, "re_pos": re_pos, "floor": floor,
                     "prev_buy": prev_buy, "armed": armed, "leg_next": ((-1 if piv_[-1]["hi"] else 1) if piv_ else 0)})
    return pos, stopA, fl, restA


def _sit_out(results):
    """SIT OUT AFTER A LOSS: over a reader's trades in time order (each one's result, > 0 = it paid),
    which are TAKEN. After a taken trade that did not pay the reader watches; a watched trade is not taken; the first watched
    trade that would have paid puts it back - the trade after that one is taken again. Causal: a trade's flag reads only the
    trades closed before it opened. Said in one line: a trade is taken when the trade before it - taken or watched - paid."""
    out = []; watching = False
    for r in results:
        out.append(not watching)
        watching = not (r is not None and r > 0)                 # after a taken loss: watch; after a watched loss: keep watching; after any winner: back in
    return out


def _position(raw, rfills, side, gated=None):
    """The POSITION a reader holds from its state and its fills, with no stop: side +1 = long while the state is +1, -1 = short
    while it is -1, 0 = both (the state itself, a stop-and-reverse at every fill). Flat until the first fill. A bar in `gated`
    (an entry a gate refused) leaves the position flat: the rule's exit still happens there, no entry does. Returns
    (pos, the fills in time order [(bar, "in" | "out", price, why)])."""
    N = len(raw); pos = [0] * N; fl = []; cur = 0; gated = gated or set()
    for i in range(N):
        if i in rfills:
            want = raw[i] if (side == 0 or raw[i] == side) else 0
            new = (cur if want == cur else 0) if i in gated else want   # a refused event in the direction ALREADY HELD changes nothing (the break reader emits successive same-direction events); a refused event the other way still closes the position, it only opens none
            if cur != 0 and new != cur:
                fl.append((i, "out", rfills[i], "signal"))
            if new != 0 and new != cur:
                fl.append((i, "in", rfills[i], "entry"))
            cur = new
        pos[i] = cur
    return pos, fl


def _trend_gate(raw, rfills, sw, sides):
    """THE HIGHER-TURN GATE: the turn entries refused because the pivot just
    confirmed does not extend the trend in the swing's own structure - an up-turn whose low is not above the previous confirmed
    swing low, a down-turn whose high is not below the previous confirmed swing high (the previous pivot of the kind, traded or
    not; the pivots alternate, so it is two back). The series' first turn of a kind has no reference and is refused. Only for the
    sides that would enter on it. Returns ({bar}, {bar: (the pivot's price, the previous pivot's price or None)})."""
    gated = set(); info = {}
    piv = sw["piv"]
    byconf = {v["conf"]: k_ for k_, v in enumerate(piv)}
    for i in rfills:
        if i not in byconf:
            continue
        d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides):
            continue
        k_ = byconf[i]; v = piv[k_]
        if k_ < 2:
            gated.add(i); info[i] = (v["px"], None); continue      # no previous turn of this kind: refused
        prev = piv[k_ - 2]
        if (v["px"] <= prev["px"]) if not v["hi"] else (v["px"] >= prev["px"]):
            gated.add(i); info[i] = (v["px"], prev["px"])
    return gated, info


def _boll_gate(raw, rfills, closes, n, kk, sides, opens=None, highs=None, lows=None, skip=None):
    """THE OUTSIDE-BAND GATE: the
    entry bars refused because the fill sits inside the Bollinger band AS KNOWN AT THE PREVIOUS CLOSE. The band of bar i-1 =
    the mean +- kk population sd of the n closes ending at bar i-1 (BOLL's own definition) - both levels are known before bar i
    opens, so a resting order can be checked against them. A long is taken only with its fill above the upper band, a short
    only with its fill below the lower; with no band yet (fewer than n bars before the entry) the entry is refused. Only for
    the sides that would enter. THE BAND ARMS, THE PRICE TRIGGERS (after LYB's October slide): a refused
    entry stays ARMED until the reader's next event; while armed an order rests at the band's edge as known at the previous
    close - the lower band for a short, the upper for a long - re-placed each bar as the band moves; it fills at the level when
    the bar reaches it, at the open when the bar opens through it (a closes-only series at its close). An event in `skip`
    (another gate already refused it) is neither judged nor armed. Returns ({bar}, {bar: (the band level it failed to clear or
    None, "upper" | "lower" | None)}, the armed fills {bar: price}, the resting level per bar while armed)."""
    gated = set(); info = {}; extra = {}; N = len(raw); wait = [None] * N
    bars = sorted(rfills)

    def band(i):
        w = [c for c in closes[max(0, i - n):i] if c is not None] if i >= n else []
        if len(w) < 2:
            return None
        m = sum(w) / len(w); sd = (sum((x - m) ** 2 for x in w) / len(w)) ** 0.5
        return m + kk * sd, m - kk * sd

    for i in bars:
        px = rfills[i]; d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides) or not d or (skip and i in skip):
            continue
        bd = band(i)
        if bd is None:
            gated.add(i); info[i] = (None, None)                   # no band known yet: refused (and armed: the band may come)
        elif d > 0 and not (px > bd[0]):
            gated.add(i); info[i] = (bd[0], "upper")
        elif d < 0 and not (px < bd[1]):
            gated.add(i); info[i] = (bd[1], "lower")
        else:
            continue
        nxt = next((b for b in bars if b > i), N)                 # ARMED until the reader's next event
        for j in range(i + 1, nxt):
            if closes[j] is None:
                continue
            bj = band(j)
            if bj is None:
                continue
            lvl = bj[0] if d > 0 else bj[1]
            wait[j] = lvl
            o = opens[j] if (opens is not None and opens[j] is not None) else closes[j]
            x = ((highs[j] if (highs is not None and highs[j] is not None) else closes[j]) if d > 0 else (lows[j] if (lows is not None and lows[j] is not None) else closes[j]))
            if (x >= lvl) if d > 0 else (x <= lvl):
                extra[j] = _fill_up(o, lvl) if d > 0 else _fill_down(o, lvl)
                break
    return gated, info, extra, wait


def _range_gate(raw, rfills, sw_at, closes, margin, nlegs, sides, opens=None, highs=None, lows=None, skip=None):
    """SKIP RANGES (equal waves, one long leg, equal waves). At an entry, THE LEG IT RIDES runs from the leg's starting
    spike - the last confirmed low for a long, the last confirmed high for a short, confirmed at or before the entry bar - to
    the fill, as a percent of the start. THE AMPLITUDE of the waves before it = the largest of the last `nlegs` completed legs
    ending at that spike, up or down alike, each a percent of its own start. A leg not longer than margin x amplitude rides
    waves of the same size: refused. With fewer than `nlegs` legs behind it there are no waves to compare and the entry passes.
    REFUSED IS ARMED: until the reader's next event an order rests where the leg will have outgrown the waves - the start x
    (1 + margin x amplitude) for a long, x (1 - ...) for a short, a fixed level known at the previous close; it fills at the
    level when the bar reaches it, at the open when the bar opens through it. `sw_at(i)` gives the structure judging event i
    (under auto k the rung listened to on that bar). An event in `skip` is neither judged nor armed. Returns ({bar},
    {bar: (the leg at the fill, the amplitude, the resting level)}, the armed fills {bar: price}, the resting level per bar)."""
    gated = set(); info = {}; extra = {}; N = len(raw); wait = [None] * N
    bars = sorted(rfills)
    for i in bars:
        px = rfills[i]; d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides) or not d or (skip and i in skip):
            continue
        sw = sw_at(i)
        if not sw:
            continue
        piv = sw["piv"]; up = d > 0
        ks = max((j for j, v in enumerate(piv) if v["conf"] <= i and (v["hi"] != up)), default=None)   # the leg's starting spike
        if ks is None or ks < nlegs or not piv[ks]["px"]:
            continue                                               # no waves to compare against yet: the entry passes
        start = piv[ks]["px"]
        amp = max(abs(piv[j]["px"] - piv[j - 1]["px"]) / piv[j - 1]["px"] for j in range(ks - nlegs + 1, ks + 1) if piv[j - 1]["px"])
        need = margin * amp
        leg = (px - start) / start if up else (start - px) / start
        if leg > need:
            continue
        lvl = start * (1 + need) if up else start * (1 - need)
        gated.add(i); info[i] = (leg, amp, lvl)
        nxt = next((b for b in bars if b > i), N)                 # ARMED until the reader's next event
        for j in range(i + 1, nxt):
            if closes[j] is None:
                continue
            wait[j] = lvl
            o = opens[j] if (opens is not None and opens[j] is not None) else closes[j]
            x = ((highs[j] if (highs is not None and highs[j] is not None) else closes[j]) if up else (lows[j] if (lows is not None and lows[j] is not None) else closes[j]))
            if (x >= lvl) if up else (x <= lvl):
                extra[j] = _fill_up(o, lvl) if up else _fill_down(o, lvl)
                break
    return gated, info, extra, wait


def _small_entry_gate(raw, rfills, trace, thr, closes, sides, opens=None, highs=None, lows=None, skip=None):
    """THE SMALL SWING TIMES THE ENTRY (BXP weekly: the big turn gives the direction, the small turn the
    entry - the 3x short entered on the week its turn confirmed, the exhausted bottom of the small leg, and was stopped on the
    bounce; the winner got in the week the small swing confirmed the bounce was over). Every entry event is refused AND ARMED
    until the reader's next event. While armed, on each bar the small zigzag's state AS OF THE PREVIOUS CLOSE (`trace`) says
    whether a turn the entry's way is pending: for a long the small swing must be running DOWN, and the order rests at its
    confirmation level - the running low x (1 + the small threshold) - the very level the small walk judges that bar against;
    for a short the mirror. It fills at the level when the bar reaches it, at the open when it opens through it. While the
    small swing runs the entry's own way there is no pending turn and no order. An event in `skip` is neither refused nor
    armed. Returns ({bar}, {bar: True}, the armed fills {bar: price}, the resting level per bar)."""
    gated = set(); info = {}; extra = {}; N = len(raw); wait = [None] * N
    th = (lambda j: (thr[j - 1] if j >= 1 else None)) if isinstance(thr, list) else (lambda j: thr)
    bars = sorted(rfills)
    for i in bars:
        d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides) or not d or (skip and i in skip):
            continue
        up = d > 0
        gated.add(i); info[i] = True
        nxt = next((b for b in bars if b > i), N)
        for j in range(i + 1, nxt):
            if closes[j] is None:
                continue
            sd_, hiP, loP = trace[j - 1]; t = th(j)
            if t is None:
                continue
            if up and sd_ < 0 and loP:
                lvl = loP * (1 + t)
            elif (not up) and sd_ > 0 and hiP:
                lvl = hiP * (1 - t)
            else:
                continue                                           # the small swing runs the entry's own way: no turn pending, no order
            wait[j] = lvl
            o = opens[j] if (opens is not None and opens[j] is not None) else closes[j]
            x = ((highs[j] if (highs is not None and highs[j] is not None) else closes[j]) if up else (lows[j] if (lows is not None and lows[j] is not None) else closes[j]))
            if (x >= lvl) if up else (x <= lvl):
                extra[j] = _fill_up(o, lvl) if up else _fill_down(o, lvl)
                break
    return gated, info, extra, wait


def _late_gate(raw, rfills, sw, cands, maxn, days, sides, brk=False):
    """THE MAX DELAY: the entry bars
    refused for lateness. ONE CLOCK, FROM THE TURN ITSELF: THE TURN is refused
    when more than `maxn` bars ran from the pivot's bar to the bar that confirmed it; THE BREAK when more than `maxn` bars ran
    from the pivot's bar of the turn before it - the pivot confirmed after the broken level's own pivot - to the bar that breaks
    the level (so the confirmation and the break must both fall within N of the low); a break with no confirmed turn since the
    level's pivot is refused ("no turn"). With `days` the bars are
    sessions by the candles' session index (a weekly bucket counts as its last session, an intraday bar as its session). Only
    for the sides that would enter on it. Returns ({bar}, {bar: (delay or None, the pivot's price)})."""
    gated = set(); info = {}
    piv = sw["piv"]
    byconf = {v["conf"]: k_ for k_, v in enumerate(piv)}
    def span(j, i):
        a, b = cands[j].get("di"), cands[i].get("di")
        return (b - a) if (days and a is not None and b is not None) else (i - j)
    for i in rfills:
        d = raw[i]
        if (d > 0 and 1 not in sides) or (d < 0 and -1 not in sides):
            continue
        if not brk:
            if i not in byconf:
                continue
            pv = piv[byconf[i]]
            delay = span(pv["i"], i)
            if delay > maxn:
                gated.add(i); info[i] = (delay, pv["px"])
            continue
        want_hi = d > 0                                                     # an up-break breaks the last confirmed HIGH; the turn before it is the low confirmed after that high
        k_ = max((k for k, v in enumerate(piv) if v["hi"] == want_hi and v["conf"] <= i - 1), default=None)
        turn = piv[k_ + 1] if (k_ is not None and k_ + 1 < len(piv) and piv[k_ + 1]["conf"] <= i) else None
        if turn is None:
            gated.add(i); info[i] = (None, piv[k_]["px"] if k_ is not None else rfills[i]); continue
        delay = span(turn["i"], i)                                          # from the turn itself (its pivot bar), not its confirmation
        if delay > maxn:
            gated.add(i); info[i] = (delay, turn["px"])
    return gated, info


def _merge_fills(lists):
    """One time-ordered list from the sides' lists (each already in order): at a bar, the side whose events start with an "out"
    (closing what was open before the bar) goes first, then the side that enters - a flip reads out / in, a same-bar round trip
    stays in / out."""
    bars = sorted({f[0] for L in lists for f in L})
    out = []
    for t in bars:
        groups = [[f for f in L if f[0] == t] for L in lists]
        groups = [g for g in groups if g]
        groups.sort(key=lambda g: 0 if g[0][1] == "out" else 1)
        for g in groups:
            out += g
    return out


def _swing_rects(closes, fills, sides=None):
    """Trade rectangles from the reader's FILLS in time order ([(bar, "in" | "out", price, why)], the side of each "in" given in
    `sides` as {index in fills: +1 | -1}, else long): an "in" opens a rect at its fill, the next "out" closes it at its fill on
    its own bar - the same bar for a same-day stop-out. Each rect says its SIDE and WHY it ended ("signal", "stop", "time", "turn",
    or "open" - still held at the tape's end, marked at its last real close), and re: True when a re-entry opened it (the
    2026-09-17 ask: the box itself says it is a re-entry)."""
    out = []; cur = None
    def rect(t, px, why):
        r = {"a": cur["t"], "b": t, "p0": cur["p"], "p1": px, "side": "long" if cur["s"] > 0 else "short", "why": why}
        if cur["re"]:
            r["re"] = True
        if cur["brk"]:
            r["brk"] = True
        if cur["memo"]:
            r["memo"] = True
        return r
    for k, (t, act, px, why) in enumerate(fills):
        if act == "out":
            if cur is not None:
                out.append(rect(t, px, why)); cur = None
        else:
            cur = {"t": t, "p": px, "s": (sides or {}).get(k, 1), "re": why == "re-entry", "brk": why == "break", "memo": why == "memo"}
    if cur is not None:
        e = len(closes) - 1
        while e > cur["t"] and closes[e] is None:
            e -= 1
        out.append(rect(e, closes[e], "open"))
    return out


SWING_ENTRIES = ("swbreak", "swturn")            # the readers of the swings
SWING_SIDES = ("", "both", "short")
SWING_BASES = ("", "cl")
SWING_UNITS = ("", "atr", "wig")                   # the swing threshold's unit suffix: percent (none), x ATR, x wiggle
STOP_KINDS = ("trail", "fixed", "swing", "time")
STOP_UNITS = ("atr", "wig", "pct")


def _swing_parse(name):
    """'swturnwigtrailatr' -> entry swturn, sunit wig, stop trail, stunit atr; 'swingsatr' -> entry swings, sunit atr."""
    for e in ("sweff", "swings") + SWING_ENTRIES:
        if name.startswith(e):
            rest = name[len(e):]
            break
    else:
        raise ValueError(f"not a swing spec: {name!r}")
    bare = e in ("swings", "sweff")                               # a structure or a measure of it, not a reader: no side, no stop, no gate
    side = ""
    for sd in ("both", "short"):
        if not bare and rest.startswith(sd):
            side, rest = sd, rest[len(sd):]
            break
    basis = ""
    if rest.startswith("cl"):
        basis, rest = "cl", rest[2:]
    sunit = ""
    for u in ("atr", "wig"):
        if rest.startswith(u):
            sunit, rest = u, rest[len(u):]
            break
    gunit = None
    if e == "sweff" and rest.startswith("g"):                     # THE GROUND FROM ANOTHER ZIGZAG (2026-09-20): g + that zigzag's unit (atr | wig | pct)
        for u in ("atr", "wig", "pct"):
            if rest[1:].startswith(u):
                gunit, rest = u, rest[1 + len(u):]
                break
    stop = stunit = ""
    for st in (STOP_KINDS if not bare else ()):              # the bare swings are a structure, not a reader: no stop, no gate
        if rest.startswith(st):
            stop, rest = st, rest[len(st):]
            break
    if stop in ("trail", "fixed"):
        for u in STOP_UNITS:
            if rest.startswith(u):
                stunit, rest = u, rest[len(u):]
                break
    re = False
    if stop in ("trail", "fixed", "swing") and rest.startswith("re"):
        re, rest = True, rest[2:]
    trend = False
    if e == "swturn" and rest.startswith("trend"):
        trend, rest = True, rest[5:]
    late = ""
    if e in ("swturn", "swbreak"):
        for tk in ("lateday", "late"):
            if rest.startswith(tk):
                late, rest = tk, rest[len(tk):]
                break
    bb = False
    if e in ("swturn", "swbreak") and rest.startswith("bb"):
        bb, rest = True, rest[2:]
    rng = False
    if e in ("swturn", "swbreak") and rest.startswith("rng"):
        rng, rest = True, rest[3:]
    sme = smr = False
    if e in ("swturn", "swbreak") and rest.startswith("sme"):
        sme, rest = True, rest[3:]
    if e in ("swturn", "swbreak") and re and rest.startswith("smr"):   # THE SMALL SWING GUARDS THE RE-ENTRY: only while the small leg runs with the side
        smr, rest = True, rest[3:]
    alb = False
    if e in ("swturn", "swbreak") and rest.startswith("alb"):
        alb, rest = True, rest[3:]
    sit = False
    if e in ("swturn", "swbreak") and rest.startswith("sit"):
        sit, rest = True, rest[3:]
    memo = False
    if e == "swturn" and rest.startswith("memo"):
        memo, rest = True, rest[4:]
    if rest or (stop in ("trail", "fixed") and not stunit):
        raise ValueError(f"bad swing spec name {name!r}")
    out = {"entry": e, "side": side, "sunit": sunit, "stop": stop, "stunit": stunit, "re": re, "late": late, "trend": trend, "bb": bb, "rng": rng, "basis": basis, "sme": sme, "smr": smr, "alb": alb, "sit": sit, "memo": memo}
    if e == "sweff":
        out["gunit"] = gunit                                     # only the measure carries it: the readers' parse stays what it was
    return out


def _swing_unit(kind, H, L, cl):
    """The yardstick per bar: a typical day's range (x ATR, windowed), the stock's own wiggle (window-free), or none (percent)."""
    return _trail_atr_pct(H, L, cl) if kind == "atr" else _wiggle_pct(H, L, cl) if kind == "wig" else None


def _last(vals):
    for v in reversed(vals):
        if v is not None:
            return v
    return None


def _swing_eff(piv, cl, back):
    """SWING EFFICIENCY (the chart's own clock): per bar t, from the pivot `back` pivots before the latest
    one CONFIRMED BY BAR t to the close of t - progress / ground covered along the zigzag, in log terms: progress = ln(close /
    the anchor pivot), signed; ground = the sum of |ln| steps between the confirmed pivots from the anchor to the latest, plus
    |ln(close / the latest pivot)|. `back` even = as many swings up as down in the span, so a range cancels toward 0; +1 =
    straight up, -1 = straight down. None until back + 1 pivots are confirmed. `piv` in confirmation order."""
    import math
    N = len(cl); out = [None] * N; known = []; j = 0
    P = sorted(piv, key=lambda v: v["conf"])
    for t in range(N):
        while j < len(P) and P[j]["conf"] <= t:
            known.append(P[j]["px"]); j += 1
        c = cl[t]
        if len(known) < back + 1 or c is None or c <= 0:
            continue
        span = known[-(back + 1):]
        if any(v is None or v <= 0 for v in span):
            continue
        ground = sum(abs(math.log(span[i + 1] / span[i])) for i in range(back)) + abs(math.log(c / span[-1]))
        out[t] = (math.log(c / span[0]) / ground) if ground > 0 else None
    return out


def _swing_eff2(big, small, cl, back):
    """SWING EFFICIENCY WITH THE GROUND FROM A FINER ZIGZAG (2026-09-20): per bar t the anchor is the BIG pivot `back` before the
    latest big pivot confirmed by t; the ground is walked along the SMALL zigzag - from the anchor's price through every small
    pivot that lies after the anchor's bar and is confirmed by t, in the order the extremes happened, to the close; progress =
    ln(close / anchor). The span asks the big reader's question, the path is measured at the fine scale. Same sign and range as
    _swing_eff; with no small pivot in the span the path is the straight line and the score is +-1."""
    import math
    N = len(cl); out = [None] * N
    B = sorted(big, key=lambda v: v["conf"]); S = sorted(small, key=lambda v: v["i"])
    kb = 0; known = []
    for t in range(N):
        while kb < len(B) and B[kb]["conf"] <= t:
            known.append(B[kb]); kb += 1
        c = cl[t]
        if len(known) < back + 1 or c is None or c <= 0:
            continue
        an = known[-(back + 1)]
        if not an["px"] or an["px"] <= 0:
            continue
        prev = an["px"]; ground = 0.0
        for v in S:
            if v["i"] <= an["i"] or v["conf"] > t or not v["px"] or v["px"] <= 0:
                continue
            ground += abs(math.log(v["px"] / prev)); prev = v["px"]
        ground += abs(math.log(c / prev))
        out[t] = (math.log(c / an["px"]) / ground) if ground > 0 else None
    return out


AUTO_LADDER = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0)   # the rungs auto k chooses among, in multiples of the unit
AUTO_NS = (10, 20, 40)                               # the score blends the means over the last 10, 20 and 40 completed swings: no single lookback is picked
AUTO_MIN = 8                                         # a rung needs this many completed swings before it may be chosen


def _auto_scale(entry, H, L, cl, opens, unit):
    """AUTO K: the rung of AUTO_LADDER in force per bar, and the reader's events under it. Each rung runs
    its own causal zigzag; its SCORE at bar t is what the turn reader actually kept per swing there - (exit fill - entry fill) /
    entry fill, signed by the swing, in units of the rung's threshold known before the entry bar - averaged over its last 10, 20
    and 40 swings COMPLETED THROUGH BAR t-1, the three means blended. The rung in force = the best score; none above zero = no
    scale pays = None (stand aside). Returns (kA per bar, the rung listened to per bar - the last one in force, the merged raw
    state and fills, the exit-only bars {bar: why}, the composite structure {piv, ph, pl}, the threshold in force per bar, the
    per-rung views). NO LOOK-AHEAD by construction: every input of bar t is a fact of bars < t; a rig holds a prefix fixed
    while the tape grows."""
    N = len(cl); views = {}
    for k in AUTO_LADDER:
        thr = [(v * k if v is not None else None) for v in unit]
        sw = _swing_lines(H, L, thr)
        traw, tfills = _swing_turn(sw, cl, opens)
        ev = sorted(tfills); done, kept = [], []
        for a_, b_ in zip(ev, ev[1:]):
            u = thr[a_ - 1] if a_ >= 1 else None
            fa, fb = tfills[a_], tfills[b_]
            if not u or not fa or fb is None:
                continue
            kept.append((1 if traw[a_] > 0 else -1) * (fb - fa) / fa / u); done.append(b_)
        raw, fills = _swing_break_touch(sw, cl, opens, H, L) if entry == "swbreak" else (traw, tfills)
        views[k] = {"sw": sw, "thr": thr, "raw": raw, "fills": fills, "done": done, "kept": kept}
    kA = [None] * N; ptr = {k: 0 for k in AUTO_LADDER}
    for t in range(N):
        best, bk = None, None
        for k in AUTO_LADDER:
            v = views[k]
            while ptr[k] < len(v["done"]) and v["done"][ptr[k]] <= t - 1:
                ptr[k] += 1
            n = ptr[k]
            if n < AUTO_MIN:
                continue
            ks = v["kept"][:n]
            sc = sum(sum(ks[-m:]) / len(ks[-m:]) for m in AUTO_NS) / len(AUTO_NS)
            if best is None or sc > best:
                best, bk = sc, k
        kA[t] = bk if (best is not None and best > 0) else None
    raw = [0] * N; rfills = {}; exit_only = {}; lisA = [None] * N; ph = [None] * N; pl = [None] * N; thrA = [None] * N
    state = 0; lis = None; prev = None
    for t in range(N):
        if kA[t] is not None:
            lis = kA[t]
        lisA[t] = lis
        if lis is not None:
            v = views[lis]
            ph[t], pl[t], thrA[t] = v["sw"]["ph"][t], v["sw"]["pl"][t], v["thr"][t]
            if t in v["fills"]:
                state = v["raw"][t]; rfills[t] = v["fills"][t]
                if kA[t] is None:
                    exit_only[t] = "no scale"                       # no rung pays: the event may close a position, it opens none
            elif prev is not None and lis != prev and t >= 1:
                st2 = v["raw"][t - 1]
                o = opens[t] if (opens is not None and opens[t] is not None) else cl[t]
                if st2 and st2 != state and o is not None:          # THE RUNG CHANGED and the new zigzag's swing runs against the state: out at the open; a change of rung opens nothing
                    state = st2; rfills[t] = o; exit_only[t] = "rung"
            prev = lis
        raw[t] = state
    piv = sorted((pv for k in AUTO_LADDER for pv in views[k]["sw"]["piv"] if lisA[pv["conf"]] == k), key=lambda pv: pv["conf"])
    return kA, lisA, raw, rfills, exit_only, {"piv": piv, "ph": ph, "pl": pl}, thrA, views


def _rects_metrics(cl, fills, sideOf=None):
    """The trades of a list of fills WITH THEIR NUMBERS: pct (the gain; a short gains when the price falls), dd (the deepest
    give-back from the trade's best close, %), cl (the worst cost against the entry fill, %). The entry and exit bars count at
    their fills. ONE function for every caller - the swing chips and the rule layer (library/rules.py)."""
    rects = []
    for tr in _swing_rects(cl, fills, sideOf):                   # the DENOISED series decides WHEN; here the candles ARE the real prices, so pct/dd/cl come from them (and the stop's fill); each rect says its side and why it ended
        short = tr["side"] == "short"; best = None; dd = 0.0; cl_ = 0.0; ep = tr["p0"]   # the cost measure runs from the ENTRY FILL; a short's adverse move is UP
        path = [tr["p0"]] + [cl[t2] for t2 in range(tr["a"] + 1, tr["b"])] + [tr["p1"]]   # the entry and exit bars count at their fills (a one-bar trade: the entry, then the exit)
        for v in path:
            if v is None:
                continue
            if not short:
                if best is None or v > best:
                    best = v
                elif best > 0:
                    dd = max(dd, 1 - v / best)
                if ep and ep > 0:
                    cl_ = max(cl_, 1 - v / ep)
            else:
                if best is None or v < best:
                    best = v
                elif best > 0:
                    dd = max(dd, v / best - 1)
                if ep and ep > 0:
                    cl_ = max(cl_, v / ep - 1)
        pct = ((tr["p1"] / tr["p0"] - 1) * (-100 if short else 100)) if (tr["p0"] and tr["p1"] and tr["p0"] > 0) else None   # the trade's gain: a short gains when the price falls
        rects.append(dict(tr, pct=pct, dd=dd * 100, cl=cl_ * 100))
    return rects


def orders_after(name, ps, cands):
    """THE ALPHA'S ORDERS (2026-09-24, the Books foundation; the field's word for the stage): the resting orders for the bar AFTER the
    last one given, from the reader's state at that close - what the trader places overnight, what the chart draws as its resting
    levels, what the sim fills. v1 speaks the flagship family only: swing turn, long, a unit, an optional trailing or fixed stop,
    re-entry; every other token is refused (no silent fallback). An order: {"side": BUY | SELL, "type": STP | TRAIL | MOO, "level":
    the price (STP: the stop price; TRAIL: the level in force from this close; a child's None = from its parent's fill), "pct": the
    distance as a fraction of price (TRAIL / a fixed child), "floor": a price the stop never sits below (a re-entry after a loss),
    "why": turn | re-entry | trail | fixed | turn-exit | swing-end, "children": the orders attached to a BUY, live from its fill}.
    A held position carries its stop and the swing's own exit (the running high's confirmation level) - one cancels the other; a
    re-entered position whose swing turned down at this close leaves at the open (MOO) and the next turn's buy rests beside it."""
    q = _swing_parse(name)
    if q["entry"] != "swturn" or q["side"] not in ("", "long") or q["basis"] == "cl" or q["late"] or q["stop"] not in ("", "trail", "fixed") or any(q[t] for t in ("alb", "sit", "memo", "rng", "bb", "trend", "sme", "smr")):
        raise ValueError("orders_after: v1 speaks the flagship family only (swing turn, long, a unit, a trailing or fixed stop, re-entry): %r" % name)
    if not ps or float(ps[0]) == 0:
        raise ValueError("orders_after: auto k is not an order (the rung is chosen bar by bar)")
    if not cands:
        return []
    tail = []
    fam = _swing_family(name, ps, cands, tail=tail)
    T = tail[0]; run = (T.get("sw") or {}).get("run") or []
    if not run:
        return []
    d, hiP, loP = run[-1]
    t = fam["meta"].get("thrLast")
    if t is None:
        t = float(ps[0]) / 100.0
    dist = T["dist"]; stop = T["stop"]
    def children(floor):
        ch = []
        if stop == "trail" and dist is not None:
            ch.append({"side": "SELL", "type": "TRAIL", "level": None, "pct": dist, "floor": floor, "why": "trail"})
        elif stop == "fixed" and dist is not None:
            ch.append({"side": "SELL", "type": "STP", "level": None, "pct": dist, "floor": floor, "why": "fixed"})
        return ch
    out = []
    leaving = T["inpos"] and T["re_pos"] and T["leg_next"] == -1     # the re-entered position held past its swing's end: out at the open
    if T["inpos"]:
        if stop in ("trail", "fixed") and T["lvl"] is not None:
            out.append({"side": "SELL", "type": "TRAIL" if stop == "trail" else "STP", "level": T["lvl"], "pct": dist if stop == "trail" else None, "floor": T["floor"], "why": stop})
        if leaving:
            out.append({"side": "SELL", "type": "MOO", "level": None, "pct": None, "floor": None, "why": "swing-end"})
        elif d >= 0 and hiP is not None:
            out.append({"side": "SELL", "type": "STP", "level": hiP * (1 - t), "pct": None, "floor": None, "why": "turn-exit"})
    if not T["inpos"] or leaving:
        if not T["inpos"] and T["rest"] is not None and T["leg_next"] == 1:
            ch = children(T["prev_buy"])
            if d >= 0 and hiP is not None:
                ch.append({"side": "SELL", "type": "STP", "level": hiP * (1 - t), "pct": None, "floor": None, "why": "swing-end"})   # the re-entered position leaves with its swing: the running high's confirmation level, live from the fill
            out.append({"side": "BUY", "type": "STP", "level": T["rest"], "pct": None, "floor": None, "why": "re-entry", "children": ch})
        elif d <= 0 and loP is not None:
            out.append({"side": "BUY", "type": "STP", "level": loP * (1 + t), "pct": None, "floor": None, "why": "turn", "children": children(None)})
    return out


def fill_orders(orders, bar, held):
    """THE MODEL'S FILLS of one bar's resting orders - _apply_stop's fill rule stated over orders, so the sim broker and the backtest
    are one machine (rigged equal below). `held` = None when flat, else {"entry": the fill price}. Returns (fills, held_after) with
    fills = [(side, price, why)] in the bar's own order. The rule: an exit at the open (MOO, or a stop the open is through) leaves
    the bar to the buy orders; of several exits the one reached first fills (the higher, on the way down; the swing's own exit at a
    tie); a buy fills at the open through its level, else at the level; on the entry bar the children are judged by the bar's low
    when the fill was the open (the whole bar came after it), by the close when the fill was the level (the one print surely after
    it); nothing else fills the same bar."""
    o_raw, h, l, c = bar.get("o"), bar.get("h"), bar.get("l"), bar.get("c")
    if c is None:
        return [], held
    o = c if o_raw is None else o_raw; h = c if h is None else h; l = c if l is None else l   # a bar without an open: the position layer reads the close as the open (as _apply_stop does); the reader's own fills (a turn, its exit) fill at the level (_fill_up / _fill_down) - real bars carry an open and never see the difference
    fills = []
    if held is not None:
        cands = []
        for od in orders:
            if od["side"] != "SELL":
                continue
            if od["type"] == "MOO":
                cands.append((o, od["why"], True))
            elif od["level"] is not None:
                if od["why"] == "turn-exit" and o_raw is None:        # the reader's own exit on a bar without an open: judged by the low, filled at the level
                    if l <= od["level"]:
                        cands.append((od["level"], od["why"], False))
                elif o <= od["level"]:
                    cands.append((o, od["why"], True))
                elif l <= od["level"]:
                    cands.append((od["level"], od["why"], False))
        if cands:
            moo = [x for x in cands if x[1] == "swing-end" and x[2]]
            if moo:
                px, why, at_open = moo[0]
            else:
                px = max(x[0] for x in cands)
                why = next((x[1] for x in cands if x[0] == px and x[1] == "turn-exit"), next(x[1] for x in cands if x[0] == px))
                at_open = abs(px - o) < 1e-12
            fills.append(("SELL", px, why)); held = None
            if not at_open:
                return fills, held
    if held is None:
        for od in orders:
            if od["side"] != "BUY" or od["type"] != "STP" or od["level"] is None:
                continue
            if od["why"] == "turn" and o_raw is None:                 # the reader's own entry on a bar without an open: judged by the high, filled at the level
                pe = od["level"] if h >= od["level"] else None
            else:
                pe = o if o >= od["level"] else (od["level"] if h >= od["level"] else None)
            if pe is None:
                continue
            fills.append(("BUY", pe, od["why"])); held = {"entry": pe}
            at_open = abs(pe - o) < 1e-12
            ec = []
            for ch in od.get("children") or []:
                if ch["type"] in ("TRAIL", "STP") and ch.get("pct") is not None:
                    lvl = pe * (1 - ch["pct"])
                    if ch.get("floor") is not None:
                        lvl = max(lvl, ch["floor"])
                    if (l <= lvl) if at_open else (c <= lvl):
                        ec.append((lvl, ch["why"]))
                elif ch["type"] == "STP" and ch.get("level") is not None:
                    if (l <= ch["level"]) if at_open else (c <= ch["level"]):
                        ec.append((ch["level"], ch["why"]))
            if ec:
                px = max(x[0] for x in ec); why = next(x[1] for x in ec if x[0] == px)
                fills.append(("SELL", px, why)); held = None
            break
    return fills, held


def _swing_inputs(q, ps, cands):
    """What every swing computation reads, from a parsed swing name, its params and the candles - ONE place, so the chips and the
    rule layer (library/rules.py, 2026-09-21) stand on the same numbers: k, the unit's yardstick per bar, the highs / lows / closes /
    opens the zigzag reads in this view, whether it reads real ranges, and the real bars kept for the yardstick and the stop."""
    highs = [c.get("h") for c in cands]; los = [c.get("l") for c in cands]; cl = [c.get("c") for c in cands]
    hasHL = any(h is not None for h in highs) and any(l is not None for l in los)
    H = highs if hasHL else cl; L = los if hasHL else cl
    k = float(ps[0]) if ps else (2.0 if q["sunit"] else 3.0)
    unit = _swing_unit(q["sunit"], H, L, cl)
    real_hl = hasHL; ropens = [c.get("o") for c in cands]
    Hr, Lr = H, L
    if q["basis"] == "cl":                                       # THE SWINGS FOLLOW THE VIEW: closes only - pivots from closes, events judged on the close, fills at the close (the closes-only path a group average already takes)
        hasHL = False; H = cl; L = cl
    opens = [c.get("o") for c in cands] if hasHL else list(cl)
    return k, unit, H, L, cl, opens, hasHL, real_hl, ropens, Hr, Lr


def _swing_family(name, ps, cands, tail=None):
    """The swings at a unit and k (swings | swingsatr | swingswig -> the structure: zig, tail, known-from, prior high/low, the
    triangles with their confirmation levels), or a READER of them (swbreak | swturn, + the swing unit, + a stop and its unit:
    the state, the flips, the trade rectangles, the stop's level). Params: k[, the stop's k or bars]. Bar-space indices."""
    q = _swing_parse(name)
    k, unit, H, L, cl, opens, hasHL, real_hl, ropens, Hr, Lr = _swing_inputs(q, ps, cands)
    auto = (k == 0 and unit is not None)
    if k == 0 and unit is None:
        raise ValueError("auto k needs a unit (xATR or xwiggle): a percent threshold has no ladder to stand on")
    views = None; exit_only = {}; lisA = None
    if auto:
        kA, lisA, raw, rfills, exit_only, sw, thr, views = _auto_scale(q["entry"], H, L, cl, opens, unit)
        k = _last(lisA) or 0.0
        meta = {"thrLast": _last(thr), "atr": q["sunit"] == "atr", "wig": q["sunit"] == "wig", "k": k, "auto": True, "autoNone": sum(1 for t, v in enumerate(kA) if v is None and lisA[t] is not None), "autoSteps": sum(1 for t in range(1, len(kA)) if lisA[t] != lisA[t - 1])}
    else:
        thr = [(v * k if v is not None else None) for v in unit] if unit is not None else k / 100.0
        meta = {"thrLast": _last(thr) if unit is not None else None, "atr": q["sunit"] == "atr", "wig": q["sunit"] == "wig", "k": k}
        sw = _swing_lines(H, L, thr)
    if q["basis"] == "cl":
        meta["closes"] = True
    if q["entry"] in ("swings", "sweff"):
        if auto:
            nb = len(cl); at = lambda nm: [(views[lisA[t]]["sw"][nm][t] if lisA[t] in views else None) for t in range(nb)]
            sw = {"piv": sorted((pv for kk, v in views.items() for pv in v["sw"]["piv"] if lisA[pv["conf"]] == kk), key=lambda pv: pv["conf"]),
                  "zig": at("zig"), "ph": at("ph"), "pl": at("pl"), "knownh": at("knownh"), "knownl": at("knownl"), "tail": (views[k]["sw"]["tail"] if k in views else [None] * nb)}
        if q["entry"] == "sweff":
            back = int(ps[1]) if len(ps) > 1 else 2
            back = max(2, back + (back % 2))                     # even, at least 2: an odd span holds an unmatched swing and reads one side of a range as a trend
            if len(ps) > 2:                                       # THE GROUND FROM A FINER ZIGZAG (2026-09-20): its size is the third number, its unit the g token (the chip's own unit without one); 0 on a unit = that zigzag under auto
                kg = float(ps[2]); gk = q["gunit"] if q["gunit"] is not None else (q["sunit"] or "pct")
                ug = _swing_unit("" if gk == "pct" else gk, Hr, Lr, cl)
                if kg == 0 and ug is None:
                    raise ValueError("an auto ground needs a unit (gatr or gwig)")
                small = _auto_scale("swings", H, L, cl, opens, ug)[5]["piv"] if kg == 0 else _swing_lines(H, L, [(v * kg if v is not None else None) for v in ug] if ug is not None else kg / 100.0)["piv"]
                eff = _swing_eff2(sw["piv"], small, cl, back)
                meta["ground"] = {"k": kg, "unit": gk}
            else:
                eff = _swing_eff(sw["piv"], cl, back)
            meta["back"] = back; meta["effLast"] = _last(eff)
            return {"cols": {"eff": eff}, "marks": [], "vlines": [], "rects": [], "meta": meta}
        marks = [{"t": v["conf"], "v": v["px"], "dir": "down" if v["hi"] else "up", "lvl": v["lvl"]} for v in sw["piv"]]   # the hollow mark: the bar on which the turn became known; lvl = the price it had to reach
        cols = {"zig": sw["zig"], "ph": sw["ph"], "pl": sw["pl"], "tail": sw["tail"], "knownh": sw["knownh"], "knownl": sw["knownl"]}
        changes = []
        if auto:
            cols["autok"] = kA                                   # the rung in force per bar; None = no scale pays (stand aside)
            for t in range(1, len(cl)):
                if lisA[t] is not None and lisA[t - 1] is not None and lisA[t] != lisA[t - 1]:
                    changes.append({"t": t, "from": lisA[t - 1], "to": lisA[t], "label": "%g\u00d7 \u2192 %g\u00d7" % (lisA[t - 1], lisA[t])})
        return {"cols": cols, "marks": marks, "vlines": changes, "rects": [], "meta": meta}
    if not auto:
        raw, rfills = _swing_break_touch(sw, cl, opens, H, L) if q["entry"] == "swbreak" else _swing_turn(sw, cl, opens)
    side = q["side"]; sides = (1, -1) if side == "both" else (-1,) if side == "short" else (1,)
    meta["side"] = side
    pos = [0] * len(cl); stopA = None; lists = []; sideOf = {}
    nstop = 1 if q["stop"] in ("trail", "fixed", "time") else 0                 # the params: k, then the stop's number when the stop takes one, then the room
    gated, wait, reN, tinfo = set(), None, 0, {}
    gated |= set(exit_only)                                                  # AUTO K: a bar where no rung pays, or where the rung changed against the state, closes and opens nothing
    real = lambda t: t in rfills and t not in exit_only                      # a real event of the rung listened to (the per-rung gates judge it in that rung's own structure)
    def per_rung(fn):                                                        # AUTO K: a gate that reads a structure runs in each rung's own and answers for the events that rung gave
        g, inf = set(), {}
        for kk, v in views.items():
            gk, ik = fn(v["raw"], v["fills"], v["sw"])
            for t in gk:
                if lisA[t] == kk and real(t):
                    g.add(t); inf[t] = ik[t]
        return g, inf
    nlate = 1 if q["late"] else 0                                            # the params: k, the stop's number, then the max delay, then the room
    rinfo = {}
    if q["trend"]:
        rg2, rinfo = per_rung(lambda r_, f_, s_: _trend_gate(r_, f_, s_, sides)) if auto else _trend_gate(raw, rfills, sw, sides)
        gated |= rg2
        meta["trend"] = True; meta["trendSkipped"] = len(rg2)
    if q["late"]:
        maxn = int(ps[1 + nstop]) if len(ps) > 1 + nstop else 5
        tg, tinfo = per_rung(lambda r_, f_, s_: _late_gate(r_, f_, s_, cands, maxn, q["late"] == "lateday", sides, brk=q["entry"] == "swbreak")) if auto else _late_gate(raw, rfills, sw, cands, maxn, q["late"] == "lateday", sides, brk=q["entry"] == "swbreak")
        gated |= tg
        meta["late"] = maxn; meta["lateUnit"] = "d" if q["late"] == "lateday" else "b"; meta["lateSkipped"] = len(tg)
    qinfo = {}; qextra = {}; qwait = None                                     # the params: k, the stop's number, the max delay, the band's window and sigmas, then skip ranges' margin and legs
    nbb_ = 2 if q["bb"] else 0
    if q["rng"]:
        rm = float(ps[1 + nstop + nlate + nbb_]) if len(ps) > 1 + nstop + nlate + nbb_ else 1.5
        rn = int(ps[2 + nstop + nlate + nbb_]) if len(ps) > 2 + nstop + nlate + nbb_ else 4
        sw_at = (lambda t: (views[lisA[t]]["sw"] if lisA[t] in views else None)) if auto else (lambda t: sw)
        qg, qinfo, qextra, qwait = _range_gate(raw, rfills, sw_at, cl, rm, max(1, rn), sides, opens=opens, highs=H if hasHL else None, lows=L if hasHL else None, skip=gated)
        gated |= qg
        meta["rng"] = [rm, max(1, rn)]; meta["rngSkipped"] = len(qg); meta["rngArmed"] = len(qextra)
    sinfo = {}; sextra = {}; swait = None; small_leg = None
    if q["sme"] or q["smr"]:
        if auto:
            raise ValueError("the small swing is not defined under auto k: auto already chooses among sizes")
        nrng_ = 2 if q["rng"] else 0
        ksm = float(ps[1 + nstop + nlate + nbb_ + nrng_]) if len(ps) > 1 + nstop + nlate + nbb_ + nrng_ else 1.0
        thr_s = [(v * ksm if v is not None else None) for v in unit] if unit is not None else ksm / 100.0
        tr_ = []; piv_s = _swing_pivots(H, L, thr_s, None, tr_)   # THE SMALL SWING: the same walk, the same basis, a finer threshold in the reader's own unit
        meta["small"] = ksm
        if q["smr"]:
            small_leg = [0] * len(cl)                             # the small leg as known at the previous close
            for v in piv_s:
                for j in range(v["conf"] + 1, len(cl)):
                    small_leg[j] = -1 if v["hi"] else 1
        if q["sme"]:
            sg, sinfo, sextra, swait = _small_entry_gate(raw, rfills, tr_, thr_s, cl, sides, opens=opens, highs=H if hasHL else None, lows=L if hasHL else None, skip=gated)
            gated |= sg
            meta["smallWaited"] = len(sg); meta["smallArmed"] = len(sextra)
    binfo = {}; bextra = {}; bwait = None; nbb = 2 if q["bb"] else 0                                     # the params: k, the stop's number, the max delay, then the band's window and sigmas, then the room
    if q["bb"]:
        bn = int(ps[1 + nstop + nlate]) if len(ps) > 1 + nstop + nlate else 20
        bk = float(ps[2 + nstop + nlate]) if len(ps) > 2 + nstop + nlate else 2.0
        bg, binfo, bextra, bwait = _boll_gate(raw, rfills, cl, bn, bk, sides, opens=opens, highs=H if hasHL else None, lows=L if hasHL else None, skip=gated)
        gated |= bg
        meta["bb"] = [bn, bk]; meta["bbSkipped"] = len(bg); meta["bbArmed"] = len(bextra)
    for ex_, wt_ in ((bextra, bwait), (qextra, qwait), (sextra, swait)):            # THE ARMED ORDERS (the band's, skip ranges') join the rule's fills; their resting levels join the wait column
        if ex_ or (wt_ and any(v is not None for v in wt_)):
            rfills = {**rfills, **ex_}
            if wait is None:
                wait = [None] * len(cl)
            for j, v in enumerate(wt_):
                if v is not None:
                    wait[j] = v
    alb_ref = []; memo_ref = []
    if q["stop"] or q["alb"] or q["memo"]:                                    # AFTER A LOSS lives in the position layer (the one place that knows a trade's result): with no stop the positions go through it too, the rule's own exit the only one
        st = q["stop"] or None
        k2 = (float(ps[1]) if len(ps) > 1 else (10.0 if st == "time" else 5.0 if q["stunit"] == "pct" else 2.0)) if st else None
        su = _swing_unit(q["stunit"], Hr, Lr, cl) if q["stunit"] in ("atr", "wig") else None
        dist = [(v * k2 if v is not None else None) for v in su] if su is not None else (k2 / 100.0 if q["stunit"] == "pct" else None)
        stopA = [None] * len(cl)
        for sd in sides:                                          # the stop applies per side; the sides never hold at once
            p_, sa, fl, ra = _apply_stop(raw, cl, st, dist, sw, int(k2) if st == "time" else None, opens=opens, lows=L if hasHL else None, rule_fills=rfills, side=sd, highs=H if hasHL else None, gated=gated, reenter=q["re"], real=((ropens, Hr, Lr) if (q["basis"] == "cl" and real_hl) else None), small_leg=small_leg, after_loss=q["alb"], events_break=q["entry"] == "swbreak", refused=alb_ref, memo=q["memo"], memo_ref=memo_ref, tail=tail)
            for i in range(len(cl)):
                if p_[i]:
                    pos[i] = p_[i]
                if sa[i] is not None:
                    stopA[i] = sa[i]
                if ra[i] is not None:                                  # RE-ENTRY: the resting level joins the wait column (the dotted stair)
                    if wait is None:
                        wait = [None] * len(cl)
                    wait[i] = ra[i]
            reN += sum(1 for f in fl if f[1] == "in" and f[3] == "re-entry")
            lists.append([(f, sd) for f in fl])
        if not st:
            stopA = None
        if q["alb"]:
            meta["alb"] = True; meta["albSkipped"] = len(alb_ref); meta["albBreaks"] = sum(1 for L_ in lists for f, _ in L_ if f[1] == "in" and f[3] == "break")
        if q["memo"]:
            meta["memo"] = True; meta["memoWaited"] = len(memo_ref); meta["memoEntries"] = sum(1 for L_ in lists for f, _ in L_ if f[1] == "in" and f[3] == "memo")
        if st:
          meta.update({"stop": st, "stopUnit": q["stunit"], "stopK": k2, "stopLast": _last(dist) if isinstance(dist, list) else dist})
        if q["re"]:
            meta["re"] = True; meta["reentries"] = reN
    else:
        for sd in sides:
            p_, fl = _position(raw, rfills, sd if side != "both" else 0, gated)
            for i in range(len(cl)):
                if p_[i]:
                    pos[i] = p_[i]
            lists.append([(f, (f[2] and (raw[f[0]] if side == "both" else sd))) for f in fl])
            if side == "both":
                break
    tagged = _merge_fills([[f for f, _ in L] for L in lists])
    sideAt = {}
    for L in lists:                                              # the side of each "in", by identity of the fill
        for f, sd in L:
            if f[1] == "in":
                sideAt[(f[0], f[2])] = (raw[f[0]] if side == "both" else sd)
    fills = tagged
    for k, f in enumerate(fills):
        if f[1] == "in":
            sideOf[k] = sideAt.get((f[0], f[2]), 1)
    ghost_k = set(); taken = None
    if q["sit"]:
        pairs = []; curk = None                                  # each trade's fills, by index: the same walk _swing_rects makes
        for k_, f_ in enumerate(fills):
            if f_[1] == "in":
                curk = k_
            elif curk is not None:
                pairs.append((curk, k_)); curk = None
        if curk is not None:
            pairs.append((curk, None))
        pre = _swing_rects(cl, fills, sideOf)
        taken = _sit_out([((r_["p1"] / r_["p0"] - 1) * (-1 if r_["side"] == "short" else 1)) if (r_["p0"] and r_["p1"] and r_["p0"] > 0) else None for r_ in pre])
        for j, (r_, tk_) in enumerate(zip(pre, taken)):
            if tk_:
                continue
            ghost_k.add(pairs[j][0])
            if pairs[j][1] is not None:
                ghost_k.add(pairs[j][1])
            nxt_real_here = j + 1 < len(pre) and pre[j + 1]["a"] == r_["b"] and taken[j + 1]   # the next trade opens on this one's last bar and is real: that bar's position and stop are ITS
            for t2 in range(r_["a"], r_["b"] + 1):
                if t2 < r_["b"] or r_["why"] == "open" or not nxt_real_here:
                    if t2 < r_["b"] or r_["why"] == "open":
                        pos[t2] = 0                              # no position was held
                    if stopA is not None:
                        stopA[t2] = None
            if wait is not None:                                 # the resting entry that opened a watched trade was never placed
                for t2 in range((pre[j - 1]["b"] + 1) if j > 0 else 0, r_["a"] + 1):
                    wait[t2] = None
    def _mk(t_, px_, dir_, k_):                                  # a watched trade's fills draw hollow: it was followed, not taken
        m_ = {"t": t_, "v": px_, "dir": dir_}
        if k_ in ghost_k:
            m_.update({"hollow": True, "lvl": px_, "note": "watched, not taken: sitting out after a loss"})
        return m_
    sig = pos                                                    # the served series IS the position at the close: +1 long, 0 flat, -1 short
    marks, vlines = [], []
    k = 0
    while k < len(fills):                                        # every mark sits at its FILL; a flip at one price is ONE order (stop and reverse), one mark
        t, act, px, why = fills[k]
        if act == "out" and k + 1 < len(fills) and fills[k + 1][1] == "in" and fills[k + 1][0] == t and abs(fills[k + 1][2] - px) < 1e-12 and ((k in ghost_k) == ((k + 1) in ghost_k)):   # one mark only when both halves are real, or both watched
            marks.append(_mk(t, px, "up" if sideOf.get(k + 1, 1) > 0 else "down", k + 1)); k += 2; continue
        if act == "in":
            marks.append(_mk(t, px, "up" if sideOf.get(k, 1) > 0 else "down", k))
        else:
            prev_in = max((j for j in range(k) if fills[j][1] == "in"), default=None)
            marks.append(_mk(t, px, "down" if (prev_in is None or sideOf.get(prev_in, 1) > 0) else "up", k))   # the leaving order: a long sells, a short buys
        k += 1
    held = lambda i: i > 0 and pos[i - 1] == (1 if raw[i] > 0 else -1)   # an event on a side already held: no entry was possible, so no refusal to show (the break reader emits events while holding)
    tinfo = {i: v for i, v in tinfo.items() if not held(i)}; rinfo = {i: v for i, v in rinfo.items() if not held(i)}; binfo = {i: v for i, v in binfo.items() if not held(i)}; qinfo = {i: v for i, v in qinfo.items() if not held(i)}; sinfo = {i: v for i, v in sinfo.items() if not held(i)}
    if "smallWaited" in meta:
        meta["smallWaited"] = len(sinfo)
    if "rngSkipped" in meta:
        meta["rngSkipped"] = len(qinfo)
    if "bbSkipped" in meta:
        meta["bbSkipped"] = len(binfo)
    if "trendSkipped" in meta:
        meta["trendSkipped"] = len(rinfo)
    if "lateSkipped" in meta:
        meta["lateSkipped"] = len(tinfo)
    for i in sorted(rinfo):                                      # a turn the higher-turn gate refused: a hollow mark at its level with a stem to the previous pivot it failed to clear
        pxv, prev = rinfo[i]
        up = raw[i] > 0
        marks.append({"t": i, "v": rfills[i], "dir": "up" if up else "down", "lvl": prev if prev is not None else pxv, "hollow": True, "note": (("skipped: low not above the last low" if up else "skipped: high not below the last high") if prev is not None else ("skipped: no last low" if up else "skipped: no last high"))})
    for i in sorted(t for t, why in exit_only.items() if why == "no scale" and not held(t) and ((raw[t] > 0 and 1 in sides) or (raw[t] < 0 and -1 in sides))):   # AUTO K: an entry refused because no rung pays
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": rfills[i], "hollow": True, "note": "skipped: no scale pays"})
    for i, ml_, sd_ in sorted(memo_ref):                         # a turn not bought under the memo: a hollow mark at its level with a stem to the memo level it waits at
        marks.append({"t": i, "v": rfills[i], "dir": "up" if sd_ > 0 else "down", "lvl": ml_ if ml_ is not None else rfills[i], "hollow": True, "note": ("waiting at the memo level %.2f" % ml_) if ml_ is not None else "waiting: the memo has no leg yet"})
    for i, bl_, sd_ in sorted(alb_ref):                          # a turn refused after a loss: a hollow mark at its level with a stem to the level it must break
        marks.append({"t": i, "v": rfills[i], "dir": "up" if sd_ > 0 else "down", "lvl": bl_ if bl_ is not None else rfills[i], "hollow": True, "note": "skipped: after a loss, waiting for a break"})
    for i in sorted(sinfo):                                      # an entry waiting for its small turn: a hollow mark at the event's own level
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": rfills[i], "hollow": True, "note": "waiting for the small turn"})
    for i in sorted(qinfo):                                      # an entry skip ranges refused: a hollow mark at its level with a stem to where the leg would have outgrown the waves
        leg_, amp_, lvl_ = qinfo[i]
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": lvl_, "hollow": True, "note": "skipped: leg %.1f%%, waves %.1f%%" % (leg_ * 100, amp_ * 100)})
    for i in sorted(binfo):                                      # an entry the outside-band gate refused: a hollow mark at its level with a stem to the band edge it failed to clear
        lvl, which = binfo[i]
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": lvl if lvl is not None else rfills[i], "hollow": True, "note": ("skipped: inside the band (%s %.2f)" % (which, lvl)) if lvl is not None else "skipped: no band yet"})
    for i in sorted(tinfo):                                      # a turn the max delay refused: a hollow mark at its level with a stem to the pivot it confirmed too late
        delay, pxv = tinfo[i]
        marks.append({"t": i, "v": rfills[i], "dir": "up" if raw[i] > 0 else "down", "lvl": pxv, "hollow": True, "note": ("skipped: late %d %s" % (delay, "days" if meta.get("lateUnit") == "d" else "bars")) if delay is not None else "skipped: no turn before the break"})
    rects = _rects_metrics(cl, fills, sideOf)
    ghosts = []
    if taken is not None:                                        # the watched trades leave the trades and travel in their own channel: whoever reads `rects` sees only what was really traded
        ghosts = [dict(r_, watched=True) for r_, tk_ in zip(rects, taken) if not tk_]
        rects = [r_ for r_, tk_ in zip(rects, taken) if tk_]
        meta["sit"] = True; meta["sitWatched"] = len(ghosts)
    cols = {"sig": sig}
    if stopA is not None:
        cols["stop"] = stopA
    if wait is not None:
        cols["wait"] = wait                                        # ELSE BREAK: the resting entry's level while it waits (a dotted stair on the chart)
    if tail is not None:                                                     # the reader's state at the last close, for orders_after: the position layer's (when a stop or an after-a-loss rule ran) or the plain position's
        if not tail:
            tail.append({"inpos": bool(pos and pos[-1] == 1), "entry_px": None, "best": None, "lvl": None, "stop": "", "dist": None, "rest": None, "re_pos": False, "floor": None, "prev_buy": None, "armed": False,
                         "leg_next": ((-1 if sw["piv"][-1]["hi"] else 1) if sw["piv"] else 0)})
        tail[0]["sw"] = sw
    return {"cols": cols, "marks": marks, "vlines": vlines, "rects": rects, "ghosts": ghosts, "meta": meta}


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


class _SwingNames:
    """The swing family's names, decided by READING them: _swing_parse is the ONE grammar (side, basis, unit, stop, re-entry,
    gates, in that order), and a name belongs when it parses. The names were once also written out as a list - 10,374 of them,
    doubling with every option - a second statement of the same fact; proven equal to the grammar and removed 2026-09-20."""
    def __contains__(self, name):
        try:
            _swing_parse(name)
            return True
        except (ValueError, TypeError, AttributeError):
            return False

    def __getitem__(self, name):
        if name in self:
            return _swing_family
        raise KeyError(name)


SERIES_FN = _SwingNames()                            # whole-series indicators: name -> fn(name, params, cands) -> {cols, marks, vlines, rects, meta}
SERIES_GRAMMAR = "swings[cl][atr|wig] | sweff[cl][atr|wig][g(atr|wig|pct)] | sw(break|turn)[both|short][cl][atr|wig][swing|time|(trail|fixed)(atr|wig|pct)][re][trend][late|lateday][bb][rng][sme][smr][alb][sit][memo]"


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
        dv = (vw if vw is not None else c) * v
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
        c = bar.get("c"); p = bar.get("vw") if bar.get("vw") is not None else c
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
        v = bar.get("v"); c = bar.get("c"); p = bar.get("vw") if bar.get("vw") is not None else c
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
    "vwap":  (lambda ps: VWAP(), "bar", None),
    "rvwap": (lambda ps: RVWAP(), "bar", None),
    "chop":  (lambda ps: CHOP(int(ps[0])), "bar", None),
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
_SPEC = re.compile(r"^([a-z]+):([0-9.,]*)([bd])$")   # params may be empty (vwap:b) or decimal (swingsatr:2.5b)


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


def parse_spec(spec):
    """'ema:20b' -> ('ema', [20], 'b'). Loud on anything else — a silently-ignored spec is a lie."""
    spec, _k = split_deriv(spec)
    m = _SPEC.match(spec.strip())
    if not m or (m.group(1) not in REGISTRY and m.group(1) not in SERIES_FN and m.group(1) not in WINDOW_FN and m.group(1) not in EVENT_FN):
        raise ValueError(f"bad indicator spec {spec!r} (name:params[b|d], names: {sorted(REGISTRY) + [SERIES_GRAMMAR] + sorted(WINDOW_FN) + sorted(EVENT_FN)})")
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
_SUBS = _Path(__file__).resolve().parent / "data" / "subsectors.json"   # ONE curated map (library/data/ since the 2026-08-23 restructure); the browser loads the SAME file at boot via serve.py's /subsectors.json route — one home, two readers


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
    D = len(ds["dates"]); NULL, sc = ds["null"], ds["scales"]["px"]
    want = {t.upper().replace(".", "-") for t in tickers}
    rows = []
    for m in ds["recs"]:
        if m["t"] not in want:
            continue
        mask = dq.umask(ds, m, set_kind, floor); raw = dq._ints(ds, m, "px")
        px = np.full(D, np.nan); px[m["first"]:m["last"] + 1] = np.where((raw != NULL) & mask, raw / sc, np.nan)
        rows.append(px)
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


def bench_map(kind, ticker, group, res, start, end, eth, sessions_dates=None, rets=False):
    """{bar key -> benchmark close} for `kind` in spy|sec|sub at the requested address, or for the daily
    session series when sessions_dates is given (then keyed by date). A composite on an intraday address
    -> {} (no intraday composite exists)."""
    ds = dq._load()
    if kind == "spy":
        cs = _c.candles("SPY", res if sessions_dates is None else "1D", start if sessions_dates is None else None, end if sessions_dates is None else None, eth)
        return {_key_of(c): c["c"] for c in cs}
    if sessions_dates is None and res not in _c.DAILY_RES:
        return {}                                                # no intraday composite: unknown, never fabricated
    m = _c._rec(ds, ticker) if ticker else None
    if kind == "sec":
        if not m or not m.get("sector"):
            return {}
        members = sector_members(ds, m["sector"], "sp500", 50e6)   # composites are built over the S&P slice, as the browser's `stocks` were
        rr = composite_rets(ds, members, "sp500", 50e6, 3)
    else:
        name, members = subsector_of(ticker)
        if not name:
            return {}
        rr = composite_rets(ds, members, "sp500", 50e6, 2)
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
        return _c.group_candles(dq._load(), group["tickers"], group["set"], group["floor"], "1D")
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
        d = _c.pm._et(c["t"]).date().isoformat()
        if d != day:                                              # a new intraday day: advance the machine through every session BEFORE it
            day = d
            while fed < len(dates) and dates[fed] < d:
                _feed(m, kind, sessions[fed]); fed += 1
            snap = m                                              # state through the last completed session
            run = {"o": c.get("o"), "h": c.get("h"), "l": c.get("l"), "c": c.get("c"), "v": c.get("v"), "vw": c.get("vw")}
        else:                                                     # extend the day's partial session with this candle (running o/h/l/c, Σv, volume-weighted vw)
            pv, pvw = run.get("v"), run.get("vw"); cv, cvw = c.get("v"), c.get("vw")
            sv = (pv or 0.0) + (cv or 0.0)
            svw = ((pvw or 0.0) * (pv or 0.0) + (cvw if cvw is not None else (c.get("c") or 0.0)) * (cv or 0.0)) / sv if sv > 0 else None
            run = {"o": run["o"] if run["o"] is not None else c.get("o"),
                   "h": c["h"] if run["h"] is None else (max(run["h"], c["h"]) if c.get("h") is not None else run["h"]),
                   "l": c["l"] if run["l"] is None else (min(run["l"], c["l"]) if c.get("l") is not None else run["l"]),
                   "c": c.get("c"), "v": sv if (pv is not None or cv is not None) else None, "vw": svw}
        if intra_bench is not None:                               # the benchmark's own partial (SPY's candle at this bucket); a composite has none -> None -> carry
            bb = intra_bench.get(_key_of(c), (None, None))
            run["bench_c"], run["bench2_c"] = bb[0], bb[1]
        trial = snap.copy()                                       # never mutate the settled state with a partial day
        out[i] = _feed(trial, kind, run)
    return out


def _member_closes(ds, tickers, set_kind, floor):
    """{ticker: the close per calendar day (NaN where unpriced or out of the universe)} for a group's members - the same read
    group_index makes (the universe mask per day, point in time)."""
    D = len(ds["dates"]); NULL, sc = ds["null"], ds["scales"]["px"]
    want = {t.upper().replace(".", "-") for t in tickers}
    out = {}
    for m in ds["recs"]:
        if m["t"] not in want:
            continue
        mask = dq.umask(ds, m, set_kind, floor)
        raw = dq._ints(ds, m, "px")
        px = np.full(D, np.nan)
        px[m["first"]:m["last"] + 1] = np.where((raw != NULL) & mask, raw / sc, np.nan)
        out[m["t"]] = px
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


def indicators(specs, ticker=None, group=None, res="1D", start=None, end=None, eth="0", i0=None, i1=None, progress=None, own=None):
    """Compute `specs` for the SAME candles /candles returns for these arguments (same function, same
    inputs -> aligned by construction; `own` = the series' own-moves lens, forwarded to candles.candles so
    an indicator over an own chart is computed over the own closes). Returns {"n", "cols": {spec[:fan]:
    [values]}}. i0/i1: the client's visible bar range, for WINDOWED specs."""
    ds = dq._load()
    if group is not None:
        cands = _c.group_candles(ds, group["tickers"], group["set"], group["floor"], res, start, end)
    else:
        cands = _c.candles(ticker, res, start, end, eth, own=own)
    cols, marks, vlines, rects, meta = {}, {}, {}, {}, {}
    ghosts = {}                                                  # a reader's WATCHED trades (sit out after a loss): followed, not taken - never mixed into rects
    shades, rays, ribbon, events = {}, {}, {}, {}
    sessions = None
    for k_spec, spec_in in enumerate(specs):
        _tick(k_spec, len(specs))
        if spec_in.startswith("rule:"):
            import rules as _rules
            N_ = len(cands); hi_ = N_ - 1 if i1 is None else max(0, min(N_ - 1, int(i1)))
            r = _rules.serve(_rules.decode(spec_in), cands[:hi_ + 1])
            cols[spec_in + ":sig"] = list(r["pos"]) + [None] * (N_ - 1 - hi_)
            rr = r["rects"]
            if group is not None and rr:
                rr = basket_rects(rr, cands, _member_closes(ds, group["tickers"], group["set"], group["floor"]))
            marks[spec_in], vlines[spec_in], rects[spec_in], meta[spec_in] = r["marks"], [], rr, r["meta"]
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
        name, ps, unit = parse_spec(pspec)
        if name in SERIES_FN:                                    # whole-series indicators (the swing family): several columns + marks/vlines/rects, bar unit
            r = _series_asof(SERIES_FN[name], name, ps, cands, i1)
            for k, v in r["cols"].items():
                cols[spec + ":" + k] = v
            rr = r["rects"]
            if cost_model is not None:
                import costs as _costs
                rr = _costs.net_rects(rr, cost_model)
            if group is not None and rr:
                rr = basket_rects(rr, cands, _member_closes(ds, group["tickers"], group["set"], group["floor"]))
            marks[spec], vlines[spec], rects[spec], meta[spec] = r["marks"], r["vlines"], rr, r["meta"]
            gg = r.get("ghosts") or []
            if gg:
                ghosts[spec] = basket_rects(gg, cands, _member_closes(ds, group["tickers"], group["set"], group["floor"])) if group is not None else gg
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
    v = _run("vwap:b", [{"c": 10, "h": 12, "l": 8, "vw": 10.5}, {"c": 10, "h": 12, "l": 8, "vw": None}, {"c": 10, "h": None, "l": None, "vw": None}])
    chk("VWAP: server vw, else typical price, else close", v == [10.5, 10.0, 10.0], str(v))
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
    chk("range %: the chip is the x ATR unit's own arithmetic with the window a parameter - equal to _trail_atr_pct bar for bar at 21 and at 63, on a tape with a missing bar and a closes-only bar; in percent",
        same_(_run("rangepct:21b", rtape), _trail_atr_pct(rH, rL, rC, win=21)) and same_(_run("rangepct:63b", rtape), _trail_atr_pct(rH, rL, rC, win=63)) and _run("rangepct:21b", rtape)[3] is None and _run("rangepct:21b", rtape)[4] is not None)
    # $ VOLUME: the mean of v x vwap over the window in $M; a bar with no volume is skipped (the value carries), a bar without a vwap uses its close; None until five are in
    dtape = [{"c": 10.0 + i, "v": 1000.0 * (i + 1), "vw": 10.0 + i + 0.5} for i in range(30)]
    dtape[7] = {"c": 17.0, "v": None, "vw": 17.5}; dtape[12] = {"c": 22.0, "v": 13000.0}
    dv_ = [((b["v"] * (b["vw"] if b.get("vw") is not None else b["c"])) if b.get("v") is not None else None) for b in dtape]
    def dwant(i, n):
        vals = [x for x in dv_[:i + 1] if x is not None][-n:]
        return (sum(vals) / len(vals)) if len(vals) >= 5 else None
    got_d = _run("dvol:5b", dtape); want_d = [dwant(i, 5) for i in range(30)]
    chk("$ volume: the mean of the last n bars' volume (millions of shares) x vwap = $M - a bar with no volume is skipped (the value carries), a bar without a vwap uses its close (bar 12: 13,000 x 22), None until five are in",
        all(((g is None and w is None) or (g is not None and w is not None and abs(g - w) < 1e-9 * max(1.0, abs(w)))) for g, w in zip(got_d, want_d)) and got_d[3] is None and got_d[4] is not None and got_d[7] == got_d[6] and abs(got_d[12] * 5 - (9000 * 18.5 + 10000 * 19.5 + 11000 * 20.5 + 12000 * 21.5 + 13000 * 22.0)) < 1e-6,
        str([None if g is None else round(g, 6) for g in got_d[:14]]))
    chk("wiggle: the chip is the x wiggle unit - equal to _wiggle_pct bar for bar, None until 20 bars are in, a missing bar carries it forward; in percent",
        same_(_run("wiggle:b", rtape), _wiggle_pct(rH, rL, rC)) and _run("wiggle:b", rtape)[18] is None and _run("wiggle:b", rtape)[20] is not None and _run("wiggle:b", rtape)[77] == _run("wiggle:b", rtape)[76])
    chk("the ratio of two chips: A / B bar by bar, None where either side is unknown or B is 0; an operand may name a column",
        _ratio_cols([2.0, None, 3.0, 1.0], [4.0, 1.0, None, 0]) == [0.5, None, None, None] and _OPERAND.match("macd:12,26,9b:hist").groups() == ("macd:12,26,9b", "hist") and _OPERAND.match("ema:20b~d").groups() == ("ema:20b~d", None) and _OPERAND.match("wiggle:b").groups() == ("wiggle:b", None))
    cb = lambda x: {"h": x, "l": x, "c": x}
    v = _run("chop:4b", [cb(x) for x in (10, 11, 10, 11, 10, 11, 12, 13, 14)])
    chk("choppiness: a pure back-and-forth reads 100 (four bars of ground 1 each inside a box of 1), half way out of it reads 50, a straight run reads 100*log10(4/3)/log10(4) = 20.8 (four steps of ground inside a box of three), None until the window is full",
        v[:3] == [None, None, None] and abs(v[4] - 100.0) < 1e-9 and abs(v[5] - 100.0) < 1e-9 and abs(v[8] - 100.0 * math.log10(4 / 3) / math.log10(4)) < 1e-9 and abs(v[6] - 50.0) < 1e-9 and v[8] == v[7] < v[6] < v[5], str(v))
    v = _run("chop:3b", [{"h": 12, "l": 8, "c": 10}, {"h": 13, "l": 9, "c": 12}, {"h": 15, "l": 11, "c": 14}, {"h": 14, "l": 14, "c": 14}, {"h": 14, "l": 14, "c": 14}, {"h": 14, "l": 14, "c": 14}])
    chk("choppiness on real ranges: three bars of true range 4 in a box 15-8 = 100*log10(12/7)/log10(3); a flat box (nothing moved for the whole window) is None, not a division by zero",
        abs(v[2] - 100.0 * math.log10(12 / 7) / math.log10(3)) < 1e-9 and v[5] is None, str(v))
    v = _run("cmf:2b", [b1, b1, b1, b1, b1, b2, b2, bad, bad, bad])
    chk("CMF: valid bars only, index-aged window, min(N,5) valid needed", v[0] is None and v[1] == 0.5 and v[5] == 0.0 and v[6] == -0.5 and v[7] is None, str(v))
    v = _run("cmffine:2b", [{"mfv": 1, "lit": 2}, {"mfv": None, "lit": None}, {"mfv": -1, "lit": 2}])
    chk("CMF fine: rolls over ALL candles (a minute-less candle = 0 flow), Σmfv/Σlit", v == [None, 0.5, -0.5], str(v))
    # swing family, fixed 10%: wicks rise 100->110->121, then fall to 108 (a >10% drop from 121 confirms the HIGH at bar 2 on bar 3), then rise to 130 (a >10% rise from 108 confirms the LOW at bar 3 on bar 5)
    hs = [100, 110, 121, 108, 112, 130]; ls = [99, 109, 120, 107, 111, 129]; cs_ = [100, 110, 121, 108, 112, 130]
    piv = _swing_pivots(hs, ls, 0.10)
    chk("swing pivots: bootstrap low@0 (99, conf 1: 110 >= 99*1.1), high@2 (121, conf 3), low@3 (107, conf 5)", [(v["i"], v["px"], v["hi"], v["conf"]) for v in piv] == [(0, 99, False, 1), (2, 121, True, 3), (3, 107, False, 5)], str(piv))
    pv_u = _swing_pivots([100, 110, 121, 108, 112, 115], [99, 109, 120, 107, 111, 114], [0.10] * 5 + [0.05])
    chk("the unit in force is the previous bar's: with the unit dropping to 5 % ON bar 5, bar 5 (115) does not confirm the 107 low - the level placed at bar 4's close was 117.7, not 112.35",
        [(v["i"], v["conf"]) for v in pv_u] == [(1, 2), (2, 3)], str(pv_u))
    pv_v = _swing_pivots([100, 101, 100, 100], [100, 99, 90, 100], 0.10)
    chk("a same-bar V never confirms its own extreme: bar 2 makes the 90 low and rallies past 99 within the bar, yet the low confirms at bar 3, against the 99 level placed at bar 2's close",
        [(v["i"], v["px"], v["hi"], v["conf"], round(v["lvl"], 4)) for v in pv_v] == [(1, 101, True, 2, 90.9), (2, 90, False, 3, 99.0)], str(pv_v))
    # THE RESTING ORDER IS JUDGED BEFORE THE BAR MOVES THE EXTREMES: a bar that makes a new low and then rallies through the level that
    # rested from the OLD low fills there (the order was on the book); a bar that makes a new high and then dips through the level
    # from the OLD high sells there - it does not get to hold on and sell later, higher, from the new high
    pv_b = _swing_pivots([100, 100, 99, 106], [100, 88, 85, 100], 0.10)   # bar 1 confirms the 100 high (88 <= 90); the 88 low rests a buy at 96.8; bar 2 dips to 85 then rallies to 99: filled at 96.8 ON bar 2
    chk("a buy resting from the old low fills on the bar that crosses it, even though that bar made a new low first: the 88 low confirms at bar 2 at 96.8, not at bar 3 from 85",
        [(v["i"], v["px"], v["hi"], v["conf"], round(v["lvl"], 4)) for v in pv_b] == [(0, 100, True, 1, 90.0), (1, 88, False, 2, 96.8)], str(pv_b))
    pv_s = _swing_pivots([100, 111, 118, 100], [99, 105, 99, 90], 0.10)   # bar 1 confirms the 99 low (111 >= 108.9); the 111 high rests a sell at 99.9; bar 2 rallies to 118 then dips to 99: sold at 99.9 ON bar 2
    chk("a sell resting from the old high fills on the bar that crosses it, even though that bar made a new high first: the 111 high confirms at bar 2 at 99.9, not later from 118",
        [(v["i"], v["px"], v["hi"], v["conf"], round(v["lvl"], 4)) for v in pv_s] == [(0, 99, False, 1, 108.9), (1, 111, True, 2, 99.9)], str(pv_s))
    chk("every pivot carries its CONFIRMATION LEVEL: the low 99 confirmed at 108.9 (+10 %), the high 121 at 108.9 (-10 %), the low 107 at 117.7",
        all(abs(v["lvl"] - w) < 1e-9 for v, w in zip(piv, (108.9, 108.9, 117.7))), str([round(v["lvl"], 3) for v in piv]))
    wh = [101, 103, 102, 106, 104]; wl = [99, 101, 100, 104, 102]; wcl = [100, 102, 101, 105, 103]   # true ranges 2, 3 (103 less the prior close 100), 2, 5, 3 -> 0.02, 0.029412, 0.019802, 0.047619, 0.029126
    wg = _wiggle_pct(wh, wl, wcl, min_n=1)
    chk("wiggle: the running median of every day's true range over the close, gaps included, as of each bar",
        all(abs(a - b) < 1e-6 for a, b in zip(wg, (0.02, 0.024706, 0.02, 0.024706, 0.029126))), str([round(v, 6) for v in wg]))
    chk("wiggle: undefined until min_n bars are in (a fresh listing has no wiggle)", _wiggle_pct(wh, wl, wcl, min_n=3)[1] is None and abs(_wiggle_pct(wh, wl, wcl, min_n=3)[2] - 0.02) < 1e-9)
    chk("wiggle is causal: the tape cut at bar 3 reads the same unit at bar 3", abs(_wiggle_pct(wh[:4], wl[:4], wcl[:4], min_n=1)[3] - wg[3]) < 1e-12)
    wc = [100, 104, 100, 106, 101, 110, 103, 112]
    rw0 = _swing_family("swingswig", [2], [{"h": v, "l": v, "c": v} for v in wc])
    chk("swingswig on a tape too short for the wiggle: no unit, no threshold, no pivot (a fresh listing)", rw0["meta"]["wig"] and rw0["meta"]["thrLast"] is None and all(v is None for v in rw0["cols"]["zig"]), str(rw0["meta"]))
    saw = [v for j in range(30) for v in (100 + j, 105 + j)]
    rw = _swing_family("swingswig", [2], [{"h": v, "l": v, "c": v} for v in saw])
    chk("swingswig: the threshold is k x the wiggle per bar, the meta says wig and the resolved %", rw["meta"]["wig"] and not rw["meta"]["atr"] and rw["meta"]["thrLast"] > 0 and abs(rw["meta"]["thrLast"] - 2 * _wiggle_pct(saw, saw, saw)[-1]) < 1e-12, str(rw["meta"]))
    sw = _swing_lines(hs, ls, 0.10)
    chk("levels held from each pivot's CONFIRMATION bar: ph null before 3 then 121; pl 99 from bar 1, 107 from bar 5", sw["ph"][2] is None and sw["ph"][3] == 121 and sw["ph"][5] == 121 and sw["pl"][0] is None and sw["pl"][1] == 99 and sw["pl"][4] == 99 and sw["pl"][5] == 107)
    chk("swing tail: from the last confirmed turn (low@3, 107) to the running high as of the end (bar 5, 130), nothing before it",
        sw["tail"][2] is None and sw["tail"][3] == 107 and abs(sw["tail"][4] - 118.5) < 1e-9 and sw["tail"][5] == 130, str(sw["tail"]))
    chk("a turn is drawn as known from its confirming bar: 121 held over bars 2..3, 107 over 3..5, 99 over 0..1",
        sw["knownh"][2] == 121 and sw["knownh"][3] == 121 and sw["knownh"][4] is None and sw["knownl"][0] == 99 and sw["knownl"][1] == 99 and sw["knownl"][2] is None and sw["knownl"][3] == 107 and sw["knownl"][5] == 107, str((sw["knownh"], sw["knownl"])))
    sw4 = _swing_lines(hs[:5], ls[:5], 0.10)   # the same tape cut before bar 5: the low at 3 is not yet a turn
    chk("causal: cut before the confirming bar, 121 -> 107 is only the dashed tail, the confirmed turns are unchanged, nothing repaints",
        [(v["i"], v["px"]) for v in sw4["piv"]] == [(0, 99), (2, 121)] and sw4["tail"][2] == 121 and sw4["tail"][3] == 107 and sw4["tail"][4] is None and sw4["zig"][3] is None, str(sw4["tail"]))
    r5 = _series_asof(_swing_family, "swings", [10], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)], 4)
    chk("as of the visible end (bar 4): the low at 3 is not a turn, the zig stops at 121@2, the tail runs 121 -> 107, columns padded to the tape, marks only for turns known by then",
        r5["cols"]["zig"][3] is None and r5["cols"]["tail"][2] == 121 and r5["cols"]["tail"][3] == 107 and len(r5["cols"]["zig"]) == 6 and r5["cols"]["zig"][5] is None and [(m["t"], m["dir"]) for m in r5["marks"]] == [(1, "up"), (3, "down")], str(r5["marks"]))
    sig = _swing_break(hs, ls, cs_, 0.10)
    chk("swing break: +1 once the CLOSE exceeds the latest confirmed swing high (bar 5: 130 > 121)", sig[4] == -1 and sig[5] == 1, str(sig))
    r = _swing_family("swbreak", [10], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)])
    chk("swbreak family: one ▲ mark at bar 5, one OPEN trade rect from bar 5", [(m["t"], m["dir"]) for m in r["marks"]] == [(5, "up")] and len(r["rects"]) == 1 and r["rects"][0]["a"] == 5 and r["rects"][0]["why"] == "open")
    chk("swing spec names: entry + the swing's unit + the stop + the stop's unit; the old break+trail name is no spec",
        _swing_parse("swturnwigtrailatr") == {"entry": "swturn", "side": "", "sunit": "wig", "stop": "trail", "stunit": "atr", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and _swing_parse("swbreak") == {"entry": "swbreak", "side": "", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False}
        and _swing_parse("swturnatrswing") == {"entry": "swturn", "side": "", "sunit": "atr", "stop": "swing", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and _swing_parse("swingswig")["entry"] == "swings" and _swing_parse("swturnbothwigtrailatr")["side"] == "both" and _swing_parse("swbreakshort") == {"entry": "swbreak", "side": "short", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and "swturnbothclwigtrailwigretrendlatedaybbrng" in SERIES_FN and "swingsclwig" in SERIES_FN and "swingswigtrailwig" not in SERIES_FN and "swturnwigtrail" not in SERIES_FN and "swbreakwigrngbb" not in SERIES_FN and "swturntimere" not in SERIES_FN and "swturnwiglegroom" not in SERIES_FN and "swturnleg" not in SERIES_FN and _swing_parse("swturnwigfixedpctre")["re"] is True and "swturntimere" not in SERIES_FN and "swturnre" not in SERIES_FN and "swturnroom" not in SERIES_FN and "swturnwigroombrk" not in SERIES_FN and "swtrail" not in SERIES_FN and "swtrailatr" not in SERIES_FN)
    rt = _swing_family("swturn", [10], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)])
    R = lambda x: round(x, 4)
    chk("swing turn as resting orders: in at bar 1 at the low's level 108.9 (99 x 1.1), out at bar 3 at the high's level 108.9 (121 x 0.9), in again at bar 5 at 117.7 (107 x 1.1); marks at the fills",
        rt["cols"]["sig"] == [0, 1, 1, 0, 0, 1] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in rt["rects"]] == [(1, 3, 108.9, 108.9, "signal"), (5, 5, 117.7, 130, "open")] and [(m["t"], m["dir"], R(m["v"])) for m in rt["marks"]] == [(1, "up", 108.9), (3, "down", 108.9), (5, "up", 117.7)], str(rt["cols"]["sig"]) + str(rt["rects"]))
    gap = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 112, "h": 114, "l": 111, "c": 113}, {"o": 113, "h": 121, "l": 112, "c": 121}]   # bar 1 opens at 112, above the 110 level: a gap up
    rg = _swing_family("swturn", [10], gap)
    chk("a buy that gaps through its level fills at the open: 112, not 110", rg["cols"]["sig"][1] == 1 and R(rg["rects"][0]["p0"]) == 112, str(rg["rects"]))
    rb = _swing_family("swbreak", [10], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)])
    chk("swing break on the touch: the 121 high confirmed at bar 3 is the level; bar 5 touches it (130) and fills AT 121, not at the 130 close",
        rb["cols"]["sig"] == [0, 0, 0, 0, 0, 1] and [(x["a"], R(x["p0"]), x["why"]) for x in rb["rects"]] == [(5, 121, "open")], str(rb["rects"]))
    wide = [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)] + [{"o": 131, "h": 140, "l": 90, "c": 100}]   # bar 6 touches the 121 high (long since bar 5) AND the 107 low: the low sells
    rw_ = _swing_family("swbreak", [10], wide)
    chk("the break's exit on the touch of the last confirmed low: bar 6 low 90 <= 107 -> out at 107 (opened above it)", rw_["cols"]["sig"][6] == 0 and R(rw_["rects"][0]["p1"]) == 107, str(rw_["rects"]))
    dip = [100, 111, 121, 113, 125, 112]                 # the low@0 confirms at bar 1 (111 >= 110); 121 is never confirmed (113 > 108.9); the high@4 (125) confirms at bar 5 (112 <= 112.5): turn = [-1, 1, 1, 1, 1, -1]
    dc = [{"h": v, "l": v, "c": v} for v in dip]
    r_tr = _swing_family("swturntrailpct", [10, 5], dc)
    chk("trailing stop 5 %: the entry fills at the 110 level (100 x 1.1), the stop is placed from it at 104.5 and the entry bar's 111 close lifts it to 105.45 for bar 2; the 121 high lifts it to 114.95 for bar 3; bar 3 opens at 113 through it - filled at the open; no re-entry while the rule stays +1",
        r_tr["cols"]["sig"] == [0, 1, 1, 0, 0, 0] and abs(r_tr["cols"]["stop"][1] - 104.5) < 1e-9 and abs(r_tr["cols"]["stop"][2] - 105.45) < 1e-9 and abs(r_tr["cols"]["stop"][3] - 114.95) < 1e-9 and r_tr["cols"]["stop"][4] is None and [(x["a"], x["b"], R(x["p0"]), x["p1"]) for x in r_tr["rects"]] == [(1, 3, 110, 113)] and r_tr["meta"]["stop"] == "trail" and abs(r_tr["meta"]["stopLast"] - 0.05) < 1e-12, str(r_tr["cols"]) + str(r_tr["rects"]))
    wk = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 105, "h": 111, "l": 105, "c": 111}, {"o": 115, "h": 121, "l": 118, "c": 121}, {"o": 120, "h": 122, "l": 112, "c": 119}, {"o": 118, "h": 119, "l": 116, "c": 117}]
    r_wk = _swing_family("swturntrailpct", [10, 5], wk)
    chk("a resting stop: in at the 110 level (bar 1 opened at 105, below it); 114.95 in force at bar 3 (peak close 121 x 0.95); the low 112 touches it while the close 119 sits above - filled AT THE LEVEL, the rect runs 110 -> 114.95, the marks sit at the fills",
        r_wk["cols"]["sig"] == [0, 1, 1, 0, 0] and abs(r_wk["cols"]["stop"][3] - 114.95) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), round(x["p1"], 2), round(x["pct"], 2)) for x in r_wk["rects"]] == [(1, 3, 110, 114.95, 4.5)] and [(m["t"], m["dir"], round(m["v"], 2)) for m in r_wk["marks"]] == [(1, "up", 110), (3, "down", 114.95)], str(r_wk["rects"]) + str(r_wk["marks"]))
    wk2 = [dict(b) for b in wk]; wk2[3] = {"o": 110, "h": 122, "l": 108, "c": 119}
    r_wk2 = _swing_family("swturntrailpct", [10, 5], wk2)
    chk("a gap through the stop: bar 3 opens at 110 below 114.95 - filled at the open, not at the level", [(x["b"], x["p1"]) for x in r_wk2["rects"]] == [(3, 110), (4, 117)], str(r_wk2["rects"]))
    chk("a rect says why it ended: the SLV trade ended by its trailing stop, the gap case by its stop at the open (110 above the rule's 108.9), the re-entry still open",
        r_wk["rects"][0]["why"] == "stop" and [x["why"] for x in r_wk2["rects"]] == ["stop", "open"], str(r_wk["rects"]) + str(r_wk2["rects"]))
    wkh = [dict(b) for b in wk]; wkh[2] = {"o": 115, "h": 125, "l": 118, "c": 121}   # bar 2 prints 125 and closes 121: the trail follows the HIGH, 118.75 for bar 3, and bar 3's low 112 fills it there
    r_wkh = _swing_family("swturntrailpct", [10, 5], wkh)
    chk("the trail follows the high, not the close: 125 x 0.95 = 118.75 in force at bar 3, filled there", abs(r_wkh["cols"]["stop"][3] - 118.75) < 1e-9 and [(x["b"], round(x["p1"], 2), x["why"]) for x in r_wkh["rects"]][:1] == [(3, 118.75, "stop")], str(r_wkh["cols"]["stop"]) + str(r_wkh["rects"]))
    wk3 = [dict(b) for b in wk]; wk3[3] = {"o": 105, "h": 122, "l": 104, "c": 119}   # bar 3 opens at 105, through the stop (114.95) AND the rule's level (108.9): both fill at the open
    r_wk3 = _swing_family("swturntrailpct", [10, 5], wk3)
    chk("a gap through the stop and the rule's level at once: one price, the open 105, named the rule's own exit", [(x["b"], x["p1"], x["why"]) for x in r_wk3["rects"]][:1] == [(3, 105, "signal")], str(r_wk3["rects"]))
    r_fx = _swing_family("swturnfixedpct", [10, 5], dc)
    chk("fixed stop 5 %: 104.5 from the 110 entry fill, never hit - the rule's own resting exit at bar 5 fills at the high's level 112.5 (125 x 0.9)", r_fx["cols"]["sig"] == [0, 1, 1, 1, 1, 0] and abs(r_fx["cols"]["stop"][4] - 104.5) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in r_fx["rects"]] == [(1, 5, 110, 112.5)], str(r_fx["cols"]) + str(r_fx["rects"]))
    chk("the fixed stop never hit: the rect ended by the rule's own exit, why signal", r_fx["rects"][0]["why"] == "signal", str(r_fx["rects"]))
    nv = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 92, "h": 93, "l": 90, "c": 91}, {"o": 105, "h": 106, "l": 95, "c": 96}, {"o": 97, "h": 98, "l": 96, "c": 97}]   # the 90 low confirms at bar 2 (o 105 > 99): a gap up, bought at the OPEN 105; the day then falls to 95, through a 2.5 % stop at 102.375
    r_nv = _swing_family("swturnfixedpct", [10, 2.5], nv)
    chk("the NVDA shape: bought at the open (a gap through the level), the whole bar is after the fill - the stop fills AT 102.375 that same bar, a one-bar trade of -2.5 %, not the -9.5 % of waiting a day",
        r_nv["cols"]["sig"] == [0, 0, 0, 0] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], round(x["pct"], 2)) for x in r_nv["rects"]] == [(2, 2, 105, 102.375, "stop", -2.5)] and [(m["t"], m["dir"]) for m in r_nv["marks"]] == [(2, "up"), (2, "down")], str(r_nv["cols"]["sig"]) + str(r_nv["rects"]))
    lv = [dict(b) for b in nv]; lv[2] = {"o": 98, "h": 106, "l": 95, "c": 96}   # bought at the 99 LEVEL inside the bar; the low 95 is beyond the 96.525 stop but the close 96 is too: the close, the last print, says stopped
    r_lv = _swing_family("swturnfixedpct", [10, 2.5], lv)
    chk("a level entry judged by the close: bought at 99, the bar closes at 96 below the 96.525 stop - stopped that bar at the level", [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_lv["rects"]] == [(2, 2, 99, 96.525, "stop")], str(r_lv["rects"]))
    lv2 = [dict(b) for b in nv]; lv2[2] = {"o": 98, "h": 106, "l": 95, "c": 100}   # the low 95 beyond the stop, the close 100 back above it: the bar cannot order it - left to the next bar; bar 3 (l 96 <= 96.525) then fills it
    r_lv2 = _swing_family("swturnfixedpct", [10, 2.5], lv2)
    chk("a level entry with the low beyond the stop but the close above it is left to the next bar, which fills it at the level", [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_lv2["rects"]] == [(2, 3, 99, 96.525, "stop")], str(r_lv2["rects"]))
    fb = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 111, "h": 112, "l": 110, "c": 111}, {"o": 99, "h": 106, "l": 98, "c": 105}]   # long from 110 (bar 1, opened through); bar 2 gaps to 99 through the 100.8 turn level (the 112 high x 0.9): the long leaves at 99, the short opens at 99, its 5 % stop at 103.95 is reached by the 106 high the same bar
    r_fb = _swing_family("swturnbothtrailpct", [10, 5], fb)
    chk("a flip and a same-bar stop-out: the long leaves at the open 99, the short opens there and is stopped at 103.95 by the bar's high - three fills on one bar, two rects, flat at the close",
        r_fb["cols"]["sig"] == [0, 1, 0] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_fb["rects"]] == [(1, 2, 111, 99, "long", "signal"), (2, 2, 99, 103.95, "short", "stop")], str(r_fb["cols"]["sig"]) + str(r_fb["rects"]))
    r_sw = _swing_family("swturnswing", [10], dc)
    chk("last-swing-low stop: the level is the confirmed low (100), never hit here", r_sw["cols"]["sig"] == [0, 1, 1, 1, 1, 0] and r_sw["cols"]["stop"][2] == 100 and r_sw["meta"]["stop"] == "swing", str(r_sw["cols"]))
    r_tm = _swing_family("swturntime", [10, 2], dc)
    chk("time stop 2 bars: in at bar 1, out at bar 3, why time", r_tm["cols"]["sig"] == [0, 1, 1, 0, 0, 0] and [(x["a"], x["b"], x["why"]) for x in r_tm["rects"]] == [(1, 3, "time")], str(r_tm["cols"]["sig"]) + str(r_tm["rects"]))
    r_bt = _swing_family("swbreaktrailpct", [10, 5], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)])
    chk("swing break with a trailing stop: the touch of 121 enters at bar 5 at 121, the stop is placed from the fill at 114.95 = 121 x 0.95", r_bt["cols"]["sig"][5] == 1 and abs(r_bt["cols"]["stop"][5] - 114.95) < 1e-9 and R(r_bt["rects"][0]["p0"]) == 121 and r_bt["meta"]["stopUnit"] == "pct", str(r_bt["cols"]["stop"]) + str(r_bt["rects"]))
    co = [{"c": v} for v in [100, 111, 121, 113, 125, 112]]   # a CLOSES-ONLY series (a group average): no o/h/l at all
    r_co = _swing_family("swturn", [10], co)
    chk("a closes-only series fills at the close, not at the level: in at 111 (the bar that crossed 110), out at 112 (the bar that crossed 112.5)",
        [(x["a"], x["b"], x["p0"], x["p1"], x["why"]) for x in r_co["rects"]] == [(1, 5, 111, 112, "signal")], str(r_co["rects"]))
    gm = {"A": np.array([10, 11, 12, 11.5, 13, 12.0]), "B": np.array([20, 20, 22, 21, 26, 24.0]), "C": np.array([np.nan, 5, 5, 5, 5, 5.0])}
    gc = [{"c": 1, "di": 0}, {"c": 1, "di": 1}, {"c": 1, "di": 2}, {"c": 1, "di": 3}, {"c": 1, "di": 4}, {"c": 1, "di": 5}]
    br = basket_rects([{"a": 1, "b": 4, "p0": 1, "p1": 1, "side": "long", "why": "signal", "pct": 0, "dd": 0, "cl": 0}, {"a": 0, "b": 5, "p0": 1, "p1": 1, "side": "short", "why": "open", "pct": 0, "dd": 0, "cl": 0}], gc, gm)
    chk("the basket's numbers: bought at day 1's closes (11, 20, 5), sold at day 4's (13, 26, 5): the average move +16.06 %, no cost (the basket never dipped below its purchase), three members; a short from day 0 (A and B only, C unpriced) mirrored: -20 %, its cost the whole rise",
        br[0]["members"] == 3 and abs(br[0]["pct"] - ((13 / 11 + 26 / 20 + 1) / 3 - 1) * 100) < 1e-9 and br[0]["cl"] == 0.0
        and br[1]["members"] == 2 and abs(br[1]["pct"] - (-((12 / 10 + 24 / 20) / 2 - 1) * 100)) < 1e-9 and abs(br[1]["cl"] - 30.0) < 1e-9, str(br))
    fd = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 106, 95]]   # the low 108 (bar 3) is confirmed at bar 4; bar 5's 106 takes it out
    r_fd = _swing_family("swbreakboth", [10], fd); r_fl = _swing_family("swbreak", [10], fd)
    chk("swing break, bidirectional, on a tape that falls first: the short opens at bar 5 at the taken-out low 108 with no long before it; long-only takes nothing",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_fd["rects"]] == [(5, 6, 108, 95, "short", "open")] and r_fd["cols"]["sig"] == [0, 0, 0, 0, 0, -1, -1] and r_fd["rects"] is not None and r_fl["rects"] == [] and r_fl["cols"]["sig"] == [0] * 7, str(r_fd["rects"]) + str(r_fd["cols"]["sig"]) + str(r_fl["rects"]))
    bb = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 118, "h": 122, "l": 107, "c": 110}]
    r_bb = _swing_family("swbreakboth", [10], bb)
    chk("a flat book touching both levels on one bar: the open 118 is nearer the high 121 than the low 108 - the long fills at 121, nothing else that bar",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"]) for x in r_bb["rects"]] == [(5, 5, 121, 110, "long")] and r_bb["cols"]["sig"][5] == 1, str(r_bb["rects"]) + str(r_bb["cols"]["sig"]))
    rt_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121]] + [{"o": 112, "h": 113, "l": 109.2, "c": 110.5}, {"o": 109, "h": 112, "l": 108.95, "c": 111}, {"o": 111, "h": 115, "l": 110, "c": 114}]
    r_re = _swing_family("swturnfixedpctre", [10, 0.5], rt_); r_no = _swing_family("swturnfixedpct", [10, 0.5], rt_)
    chk("re-entry at the stricter price: bought 110, stopped 109.45 on bar 3 - a loss, so the buy rests at the BUY price 110, not the cheaper stop-out; bar 4 (opened 109, reached 112) fills it at 110; its stop may not sit below the losing buy price, so it sits AT 110 (not 109.45) and bar 5's low of 110 takes it out there - a scratch; without the option the reader stays flat until the next turn",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_re["rects"]] == [(1, 3, 110, 109.45, "stop"), (4, 5, 110, 110, "stop")] and abs(r_re["cols"]["wait"][4] - 110) < 1e-9 and r_re["cols"]["wait"][3] is None and r_re["cols"]["wait"][5] is None
        and abs(r_re["cols"]["stop"][4] - 110) < 1e-9 and r_re["meta"]["reentries"] == 1 and [x.get("re") for x in r_re["rects"]] == [None, True] and [(x["a"], x["b"]) for x in r_no["rects"]] == [(1, 3)] and r_no["cols"]["sig"] == [0, 1, 1, 0, 0, 0], str(r_re["rects"]) + str(r_re["cols"]["wait"]) + str(r_no["rects"]))
    # the buy rests at the stop-out 118.58 (the higher); bar 4 reaches 120 - in at 118.58, its trail 117.6 from the bar's close 120; bar 5 (low 116) stops it at 117.6, a LOSS: the buy rests at 118.58, the BUY price, not the cheaper 117.6; bar 6 tops at 118 - NO second attempt
    sq_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121]] + [{"o": 120, "h": 120.5, "l": 117, "c": 119}, {"o": 118, "h": 120, "l": 117.8, "c": 120}, {"o": 119, "h": 119.5, "l": 116, "c": 117}, {"o": 117, "h": 118, "l": 116.5, "c": 117.5}]
    r_sq = _swing_family("swturntrailpctre", [10, 2], sq_)
    chk("the stricter of the buy price and the stop-out price: a winner stopped above its entry rests its buy at the stop-out; the re-entry stopped at a loss rests its next buy at its own buy price - the price must reclaim it, a lower bounce does not get in",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_sq["rects"]] == [(1, 3, 110, 118.58, "stop", None), (4, 5, 118.58, 117.6, "stop", True)] and abs(r_sq["cols"]["wait"][4] - 118.58) < 1e-9 and abs(r_sq["cols"]["wait"][6] - 118.58) < 1e-9 and r_sq["meta"]["reentries"] == 1,
        str(r_sq["rects"]) + str(r_sq["cols"].get("wait")))
    # through the resting 110 - re-entered at 110.4; its ordinary 0.5 % stop would be 109.848, BELOW the 110 it was bought at before: the stop is 110. Bar 5's low 109.9 takes it out AT 110 (-0.36 %, not -0.50 %)
    fq_ = rt_[:4] + [{"o": 110.4, "h": 113, "l": 110.1, "c": 112}, {"o": 111, "h": 111.5, "l": 109.9, "c": 110.5}]
    r_fq = _swing_family("swturnfixedpctre", [10, 0.5], fq_)
    chk("the floor: a re-entry after a loss never risks more than back down to the losing buy price - its stop sits at that price when the ordinary stop would be lower; a re-entry after a win has no floor (the case above)",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_fq["rects"]] == [(1, 3, 110, 109.45, "stop", None), (4, 5, 110.4, 110, "stop", True)] and abs(r_fq["cols"]["stop"][4] - 110) < 1e-9 and abs(r_fq["cols"]["stop"][5] - 110) < 1e-9,
        str(r_fq["rects"]) + str(r_fq["cols"]["stop"]))
    # during the day (the closes-only stop had held); a bar that OPENS at 103 fills at the open; a wicks reader on the same tape is the twin that always did this
    ib = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 105, "h": 111.5, "l": 104.9, "c": 111}, {"o": 112, "h": 122, "l": 104, "c": 121}, {"o": 121, "h": 122, "l": 119, "c": 120}]
    ig = ib[:2] + [{"o": 103, "h": 122, "l": 102, "c": 121}, ib[3]]
    r_ib = _swing_family("swturnclfixedpct", [10, 5], ib); r_ig = _swing_family("swturnclfixedpct", [10, 5], ig)
    chk("stops the IBKR way in the closes view: the turn is read on closes and filled at the close (111), the stop is a resting order on the real bar - filled at 105.45 when the low reaches it though the close is 121, at the open 103 when the bar opens through it",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_ib["rects"]] == [(1, 2, 111, 105.45, "stop")] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_ig["rects"]] == [(1, 2, 111, 103, "stop")], str(r_ib["rects"]) + str(r_ig["rects"]))
    it = ib[:2] + [{"o": 112, "h": 130, "l": 111, "c": 112}, {"o": 113, "h": 114, "l": 112.5, "c": 113}]
    r_it = _swing_family("swturncltrailpct", [10, 5], it)
    chk("the trail follows the REAL high in the closes view, as IBKR's does: bar 2 runs to 130 and closes 112 - the trail stands at 123.5, and bar 3, opening at 113, is filled at its open",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_it["rects"]] == [(1, 3, 111, 113, "stop")] and abs(r_it["cols"]["stop"][3] - 123.5) < 1e-9, str(r_it["rects"]) + str(r_it["cols"]["stop"]))
    iy = ib[:2] + [{"o": 120, "h": 121, "l": 119, "c": 121}, {"o": 120, "h": 120.5, "l": 104, "c": 108}]
    r_iy = _swing_family("swturnclfixedpct", [10, 5], iy)
    chk("a stop that triggers during the day comes before anything decided at that day's close: bar 3 dips to 104 (the stop 105.45) and its close 108 confirms the down-turn - out at the stop, not at the close",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_iy["rects"]] == [(1, 3, 111, 105.45, "stop")], str(r_iy["rects"]))
    co2 = [{"c": v} for v in [100, 111, 112, 104.5, 105]]   # the high 112 needs 100.8 to confirm, so the 104.5 close breaks only the stop (105.45). (My first tape fell to 104 from 121: that close also confirmed the down-turn, and at one price the rule's own exit is the one named - the expectation was wrong, the code stood)
    chk("a series with no real bars (a group average) keeps its closes-only stop: nothing to rest an order on - out at the close that broke it",
        [(x["a"], x["b"], x["p1"], x["why"]) for x in _swing_family("swturnfixedpct", [10, 5], co2)["rects"]][:1] == [(1, 3, 104.5, "stop")], str(_swing_family("swturnfixedpct", [10, 5], co2)["rects"]))
    # loss, loss, win, win, loss, win. With sit: the first loss is real; the second trade is WATCHED (a loss - still watching); the third is watched and would have paid - back in; the fourth is real
    # (a win); the fifth real (a loss); the sixth watched. Real = 1st, 4th, 5th; watched = 2nd, 3rd, 6th; nothing about the trades themselves changes
    def zz_(lengths, down=1.5, thr=0.10, step=0.01):
        px = [100.0]
        for u_ in lengths:
            for tgt in (px[-1] * (1 + u_ * thr), None):
                tgt = px[-1] * (1 - down * thr) if tgt is None else tgt
                while abs(px[-1] / tgt - 1) > step:
                    px.append(px[-1] * (1 + step if tgt > px[-1] else 1 - step))
                px.append(tgt)
        return [{"c": v} for v in px]
    st_ = zz_([1.5, 1.5, 4, 4, 1.5, 4])
    r_s0 = _swing_family("swturn", [10], st_); r_s1 = _swing_family("swturnsit", [10], st_)
    key_ = lambda x: (x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"])
    chk("sit out after a loss: of the plain reader's six trades (loss, loss, win, win, loss, win) the 1st, 4th and 5th are real and the 2nd, 3rd and 6th only watched - the same trades, split; the watched ones are flagged and leave the rects",
        [x["pct"] > 0 for x in r_s0["rects"]] == [False, False, True, True, False, True] and [key_(x) for x in r_s1["rects"]] == [key_(r_s0["rects"][j]) for j in (0, 3, 4)]
        and [key_(x) for x in r_s1["ghosts"]] == [key_(r_s0["rects"][j]) for j in (1, 2, 5)] and all(x.get("watched") for x in r_s1["ghosts"]) and r_s1["meta"]["sitWatched"] == 3 and r_s0["ghosts"] == [] and "sit" not in r_s0["meta"],
        str([key_(x) for x in r_s1["rects"]]) + str([key_(x) for x in r_s1["ghosts"]]))
    chk("sit out after a loss: no position is held across a watched trade and the real ones keep theirs; a watched trade's two marks are hollow and say so, the real ones' are solid",
        all(r_s1["cols"]["sig"][t2] == 0 for g_ in r_s1["ghosts"] for t2 in range(g_["a"], g_["b"])) and all(r_s1["cols"]["sig"][t2] == 1 for x in r_s1["rects"] for t2 in range(x["a"], x["b"]))
        and sum(1 for m_ in r_s1["marks"] if m_.get("hollow")) == 6 and sum(1 for m_ in r_s1["marks"] if not m_.get("hollow")) == 6 and all("watched" in m_["note"] for m_ in r_s1["marks"] if m_.get("hollow")),
        str(r_s1["marks"]))
    chk("sit out: the rule itself - a break-even counts as a loss, a watched winner puts the NEXT trade back, an unknown result keeps it watching",
        _sit_out([-1, -2, 3, 4, -1, 2, -1, -1, 5, 1]) == [True, False, False, True, True, False, True, False, False, True] and _sit_out([0, 5, 5]) == [True, False, True] and _sit_out([-1, None, 2, 2]) == [True, False, False, True]
        and _swing_parse("swturnwigtrailwigrealbsit")["sit"] is True and "swingssit" not in SERIES_FN, str(_sit_out([-1, -2, 3, 4, -1, 2, -1, -1, 5, 1])))
    sj_ = [{"c": x["c"] * (1.015 if i % 5 == 0 else 0.985 if i % 5 == 2 else 1.0)} for i, x in enumerate(st_)]   # the same zigzag made jagged: stops get hit, re-entries happen, both sides lose sometimes
    sb_ = _swing_family("swturnbothtrailpctresit", [10, 4], sj_); sb0 = _swing_family("swturnbothtrailpctre", [10, 4], sj_)
    chk("sit out over a stop, re-entries and both sides: real + watched together are exactly the plain reader's trades, in order; the flags follow the rule from the results",
        len(sb_["ghosts"]) >= 3 and len(sb_["rects"]) >= 3 and any(x.get("re") for x in sb_["ghosts"] + sb_["rects"]) and any(x["side"] == "short" for x in sb_["ghosts"] + sb_["rects"])
        and sorted([key_(x) for x in sb_["rects"]] + [key_(x) for x in sb_["ghosts"]]) == sorted(key_(x) for x in sb0["rects"])
        and [not x.get("watched") for x in sorted(sb_["rects"] + sb_["ghosts"], key=lambda x: (x["a"], x["b"]))][:len(sb0["rects"]) - 1] == _sit_out([x["pct"] for x in sb0["rects"]])[:len(sb0["rects"]) - 1],
        str(len(sb_["rects"])) + "+" + str(len(sb_["ghosts"])) + " vs " + str(len(sb0["rects"])))
    # (the leg was 15 %). The memo = [0.15]; the next low is confirmed -> a buy rests at low x 1.15; leg 2 tops at +12 % - never reached, the turn is not bought (hollow), the leg joins the memo
    # (average 13.5 %); the next low -> level low x 1.135; leg 3 runs 40 % - filled AT the level (why memo), the down-turn sells 10 % under the 40 % top: a WIN, the memo closes; leg 4 is
    # bought as a plain turn again and loses, and a fresh memo opens
    def mz_(lengths, down=1.5, thr=0.10, step=0.01):
        px = [100.0]
        for u_ in lengths:
            for tgt in (px[-1] * (1 + u_ * thr), None):
                tgt = px[-1] * (1 - down * thr) if tgt is None else tgt
                while abs(px[-1] / tgt - 1) > step:
                    px.append(px[-1] * (1 + step if tgt > px[-1] else 1 - step))
                px.append(tgt)
        return [{"c": v} for v in px]
    mt_ = mz_([1.5, 1.2, 4, 1.5])
    r_m = _swing_family("swturnmemo", [10], mt_); r_m0 = _swing_family("swturn", [10], mt_)
    mk_ = [(x["a"], x["why"], x.get("memo")) for x in r_m["rects"]]; lows_ = [v for v in sorted(r_m0["marks"], key=lambda m: m["t"]) if v["dir"] == "up"]
    lo3 = mz_([1.5, 1.2])[-1]["c"]                                 # the low that starts leg 3 (the tape's value after two full swings)
    hol_ = [(m["t"], m["lvl"]) for m in sorted(r_m["marks"], key=lambda m: m["t"]) if m.get("hollow")]
    cl_m = [b["c"] for b in mt_]; a3 = r_m["rects"][1]["a"]
    chk("the memo after a loss: the plain reader takes all four turns; with the memo trade 1 loses; the turn of leg 2 is not bought (hollow, waiting at low x 1.15 - never reached, leg 2 tops at +12 %); the turn of leg 3 is not bought either (hollow, waiting at low x 1.135 - the average of the 15 % lost leg and the 12 % watched one) and leg 3 is entered when a close goes through that level (why memo; a closes-only series fills at the close); after that win leg 4 is a plain turn again",
        len(r_m0["rects"]) == 4 and len(r_m["rects"]) == 3 and [x.get("memo") for x in r_m["rects"]] == [None, True, None] and [x["pct"] > 0 for x in r_m["rects"]] == [False, True, False]
        and len(hol_) == 2 and abs(hol_[0][1] - mz_([1.5])[-1]["c"] * 1.15) < 1e-6 and abs(hol_[1][1] - lo3 * 1.135) < 1e-6 and hol_[1][0] == lows_[2]["t"]
        and cl_m[a3] >= lo3 * 1.135 > cl_m[a3 - 1] and abs(r_m["rects"][1]["p0"] - cl_m[a3]) < 1e-9 and r_m["meta"]["memoWaited"] == 2 and r_m["meta"]["memoEntries"] == 1,
        str(mk_) + " " + str([(t_, R(l_)) for t_, l_ in hol_]) + " p0=%.4f level %.4f" % (r_m["rects"][1]["p0"], lo3 * 1.135))
    # close comes through a memo ENTRY on that leg - won or lost. Legs 1.9 (plain, lost -> memo), 1.7 (watched, lost -> joins: level low x 1.18), 2.6 (the level is reached, the entry LOSES
    # late, but a plain turn would have paid -> the memo CLOSES), 1.5 (a plain turn again, lost -> memo), 4 (a memo entry, wins)
    mt2 = mz_([1.9, 1.7, 2.6, 1.5, 4]); r_m2 = _swing_family("swturnmemo", [10], mt2); r_m20 = _swing_family("swturn", [10], mt2)
    hol2 = [(m["t"], m["lvl"]) for m in sorted(r_m2["marks"], key=lambda m: m["t"]) if m.get("hollow")]
    chk("the memo holds losing legs only, and a late-entry loss is not evidence: the memo entry on the 2.6 leg loses, but that leg would have paid a plain turn, so the memo closes and the next turn is bought plain (and loses, and the memo reopens); the level after two losing legs of 19 % and 17 % is low x 1.18",
        [(x.get("memo"), x["pct"] > 0) for x in r_m2["rects"]] == [(None, False), (True, False), (None, False), (True, True)] and len(r_m20["rects"]) == 5
        and abs(hol2[1][1] - mz_([1.9, 1.7])[-1]["c"] * 1.18) < 1e-6 and r_m2["meta"]["memoEntries"] == 2,
        str([(x["a"], x["why"], x.get("memo"), round(x["pct"], 2)) for x in r_m2["rects"]]) + " " + str([(t_, R(l_)) for t_, l_ in hol2]))
    # THE ALPHA'S ORDERS FILLED BAR BY BAR ARE THE BACKTEST (the Books foundation, 2026-09-24): a 360-bar constructed tape with gaps and real ranges; from bar 40 on, the orders placed at each close and filled against the next bar by the model's fill rule must give the family's trade boxes exactly - the same bars, the same prices - for the flagship, for the plain turn with no stop, and for a fixed stop with re-entry
    import random as _rnd
    rg_ = _rnd.Random(7); px_ = 100.0; ot_ = []
    for i_ in range(360):
        drift = 0.012 * math.sin(i_ / 9.0)
        o_ = px_ * (1 + rg_.gauss(0, 0.006)); c_ = o_ * (1 + drift + rg_.gauss(0, 0.012))
        h_ = max(o_, c_) * (1 + abs(rg_.gauss(0, 0.006))); l_ = min(o_, c_) * (1 - abs(rg_.gauss(0, 0.006)))
        ot_.append({"o": o_, "h": h_, "l": l_, "c": c_}); px_ = c_
    def replay_(name_, ps_):
        held_ = None; trades_ = []; open_ = None
        for i_ in range(40, len(ot_) - 1):
            ords_ = orders_after(name_, ps_, ot_[:i_ + 1])
            fills_, held_ = fill_orders(ords_, ot_[i_ + 1], held_)
            for side_, p_, why_ in fills_:
                if side_ == "BUY":
                    open_ = (i_ + 1, p_)
                else:
                    trades_.append((open_[0], i_ + 1, R(open_[1]), R(p_))); open_ = None
        return trades_, open_
    for name_, ps_ in (("swturnwigtrailwigre", [2, 0.5]), ("swturnwig", [2]), ("swturnfixedpctre", [2, 1.5])):
        fam_ = _swing_family(name_, ps_, ot_)
        want_ = [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in fam_["rects"] if x["why"] != "open" and x["a"] > 40]
        got_, open_ = replay_(name_, ps_)
        wopen_ = [(x["a"], R(x["p0"])) for x in fam_["rects"] if x["why"] == "open"]
        chk("the alpha's orders, filled bar by bar by the model's rule, reproduce the backtest's boxes exactly: " + name_ + " (" + str(len(want_)) + " trades on the constructed tape)",
            got_ == want_ and (open_ is None or [(open_[0], R(open_[1]))] == wopen_) and len(want_) >= 5,
            "first difference: " + str(next(((a_, b_) for a_, b_ in zip(got_, want_) if a_ != b_), None)) + " got %d vs want %d" % (len(got_), len(want_)) + " open " + str(open_) + " vs " + str(wopen_))
    # CASE 2 IN ORDERS (the swing-end at the open, then the turn's buy the same bar - AAPL 2018-10-24's shape): on the exit-at-open tape (10 %, 0.5 % fixed, re-enter) the orders placed at bar 4's close are a MOO sell and a buy stop at 97.9; bar 5 opens 98.5: sold at the open, bought at the open
    xo2 = [{"h": 100, "l": 100, "c": 100}, {"h": 90, "l": 90, "c": 90}, {"h": 99.5, "l": 99.5, "c": 99.5}, {"h": 98, "l": 98, "c": 98}, {"o": 97, "h": 99.8, "l": 89, "c": 99.7}, {"o": 98.5, "h": 101, "l": 98.2, "c": 100.5}, {"h": 105, "l": 105, "c": 105}]
    o4 = orders_after("swturnfixedpctre", [10, 0.5], xo2[:5])
    kinds4 = sorted((od["side"], od["type"], od["why"]) for od in o4)
    held_ = None; seq_ = []
    for i_ in range(1, len(xo2) - 1):
        f_, held_ = fill_orders(orders_after("swturnfixedpctre", [10, 0.5], xo2[:i_ + 1]), xo2[i_ + 1], held_)
        seq_ += [(i_ + 1, sd_, R(p_), w_) for sd_, p_, w_ in f_]
    chk("case 2 as orders: at bar 4's close a re-entered position whose swing turned down carries a MOO sell, its stop, and the next turn's buy stop at 97.9; bar 5 sells at the open 98.5 and buys at that same open; the whole tape's fills are the family's",
        kinds4 == [("BUY", "STP", "turn"), ("SELL", "MOO", "swing-end"), ("SELL", "STP", "fixed")] and abs(next(od["level"] for od in o4 if od["side"] == "BUY") - 97.9) < 1e-9
        and seq_ == [(2, "BUY", 99, "turn"), (3, "SELL", 98, "fixed"), (4, "BUY", 99, "re-entry"), (5, "SELL", 98.5, "swing-end"), (5, "BUY", 98.5, "turn")] and held_ is not None,
        str(kinds4) + " " + str(seq_))
    # at the next open 22 % above its level). Real bars, a 10 % turn. Bar 3 confirms the low 85 (a plain entry at 94); bar 5 confirms the high 96 (out at 86: a loss; the leg 85 -> 96 -> memo
    # [12.9 %]); bar 7 makes the low 78: from bar 8 the plain turn's buy rests at 85.8 and the memo's at 78 x 1.129 = 88.09; bar 8 goes to 99 - BOTH fill on it, the memo at 88.09; bar 9 confirms
    # the high 99 (level 89.1): out at 89.1, a win, and the leg paid a plain turn too: the memo CLOSES, bar 12's up-turn is bought plain at 77.5
    fb_ = lambda v: {"o": v, "h": v, "l": v, "c": v}
    ms_ = [fb_(100), fb_(90), fb_(85), fb_(94), fb_(96), fb_(86), fb_(80), fb_(78), {"o": 86, "h": 99, "l": 84, "c": 86}, {"o": 90, "h": 91, "l": 84, "c": 85}, fb_(75), fb_(70), fb_(77.5), fb_(80)]
    r_ms = _swing_family("swturnmemo", [10], ms_)
    got_ms = [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("memo")) for x in r_ms["rects"]]
    chk("the memo level rests from the running low like the turn's confirmation: the bar that confirms the low and runs on through the memo level fills the memo AT ITS LEVEL on that bar (not at the next open); the leg paid, so the memo closes and the next turn is bought plain",
        got_ms == [(3, 5, 94, 86, "signal", None), (8, 9, R(78 * 96 / 85), 89.1, "signal", True), (12, 13, 77.5, 80, "open", None)] and abs(r_ms["cols"]["wait"][8] - 78 * 96 / 85) < 1e-6 and r_ms["cols"]["wait"][9] is None, str(got_ms) + " wait8=" + str(r_ms["cols"]["wait"][8]))
    # AND IT IS A RESTING ORDER (AAPL 2020-03-03): bar 9 confirms the low 78 at 86 (plain fill) with the running high 87 - the memo level 88.09 is not reached; bar 10 OPENS at 90 through it - filled
    # at the open - and falls to 78.3, confirming the high 87 (level 78.3): the down-turn's resting sell takes the memo entry out the same day at 78.3 (a loss); the leg 78 -> 87 lost a plain turn
    # too (in 86, out 78.3): it JOINS the memo (average 12.2 %); the low 70 of bar 12 confirms at bar 13 (plain 77.5; the memo waits at 70 x 1.122 = 78.57, hollow); bar 14 opens at 80 through it
    ms2 = ms_[:8] + [{"o": 80, "h": 82, "l": 79, "c": 81}, {"o": 86, "h": 87, "l": 85, "c": 86}, {"o": 90, "h": 91, "l": 78.3, "c": 78.4}, fb_(75), fb_(70), fb_(77.5), fb_(80)]
    r_ms2 = _swing_family("swturnmemo", [10], ms2)
    got_ms2 = [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("memo")) for x in r_ms2["rects"]]
    avg2 = ((96 / 85 - 1) + (87 / 78 - 1)) / 2
    chk("the memo level is a resting order: a bar that opens through it fills the buy at the open even though its close confirms the leg's high - the down-turn's resting sell takes it out the same day; that leg lost a plain turn too, so it joins the memo and the next turn waits at the new low plus the average",
        got_ms2 == [(3, 5, 94, 86, "signal", None), (10, 10, 90, 78.3, "signal", True), (14, 14, 80, 80, "open", True)] and abs(r_ms2["cols"]["wait"][13] - 70 * (1 + avg2)) < 1e-6 and r_ms2["meta"]["memoWaited"] == 2,
        str(got_ms2) + " wait13=" + str(r_ms2["cols"]["wait"][13]) + " waited=" + str(r_ms2["meta"]["memoWaited"]))
    wcol = r_m["cols"].get("wait") or []
    chk("the memo level is served as the resting-entry column while the memo waits, and gone while a position is held", any(v is not None for v in wcol) and all(v is None for v in wcol[r_m["rects"][1]["a"] + 1:r_m["rects"][1]["b"]]) and wcol[r_m["rects"][0]["b"]] is None, str([R(v) if v is not None else None for v in wcol]))
    chk("the memo parses on the turn reader only; the plain reader's trades are untouched by the option's existence", _swing_parse("swturnwigtrailwigrememo")["memo"] is True and "swbreakmemo" not in SERIES_FN and "swingsmemo" not in SERIES_FN
        and [(x["a"], x["b"]) for x in r_m0["rects"]] == [(x["a"], x["b"]) for x in _swing_family("swturn", [10], mt_)["rects"]])
    rc_ = rt_[:4] + [{"o": 108, "h": 108.5, "l": 105, "c": 106}, {"o": 107, "h": 120, "l": 106, "c": 119}]
    r_rc = _swing_family("swturnfixedpctre", [10, 0.5], rc_)
    chk("re-entry cancelled by a turn: the resting entry at 110 is on the book through bar 4 (the wait level shows there; the bar's high 108.5 does not reach it) and bar 4's down-turn (105 <= 108.9) cancels it after the bar - no re-entry; bar 5's up-turn enters afresh at 115.5",
        [(x["a"], x["b"], R(x["p0"]), x["why"]) for x in r_rc["rects"]] == [(1, 3, 110, "stop"), (5, 5, 115.5, "open")] and [R(v) if v is not None else None for v in r_rc["cols"]["wait"]] == [None, None, None, None, 110, None] and r_rc["meta"]["reentries"] == 0, str(r_rc["rects"]) + str(r_rc["cols"].get("wait")))
    # at 99 (the stricter). Bar 4 OPENS at 100 through it - re-entered at 100, the stop 99.5 (floored at the losing buy 99) - and falls to 88: the stop at 99.5 is reached first on the way down (the bar-2 high 99.5 is confirmed at 89.55
    # by the same close). One same-day trade, where the old reader cancelled the order at the start of the bar and had none
    ro_ = [{"h": 100, "l": 100, "c": 100}, {"h": 90, "l": 90, "c": 90}, {"h": 99.5, "l": 99.5, "c": 99.5}, {"h": 98, "l": 98, "c": 98}, {"o": 100, "h": 101, "l": 88, "c": 89}, {"h": 85, "l": 85, "c": 85}]
    r_ro = _swing_family("swturnfixedpctre", [10, 0.5], ro_)
    chk("a resting re-entry the bar opens through fills at the open even though that bar's close confirms the down-turn: re-entered at 100 on bar 4, stopped at 99.5 the same day (reached before the turn's 89.55); one re-entry",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_ro["rects"]] == [(2, 3, 99, 98, "stop", None), (4, 4, 100, 99.5, "stop", True)] and r_ro["meta"]["reentries"] == 1 and abs(r_ro["cols"]["wait"][4] - 99) < 1e-9, str(r_ro["rects"]) + str(r_ro["cols"].get("wait")))
    # AN EXIT AT THE OPEN LEAVES THE BAR TO THE RESTING ORDERS (AAPL 2018-10-24): the re-entry at 99 fills inside bar 4 (o 97, h 99.8) whose low 89 confirms the bar-2 high 99.5 with the close 99.7 back above the level -
    # the position is held into bar 5 with the leg turned down; bar 5 opens at 98.5 through the low's confirmation level 97.9: the re-entered position leaves at that open (why turn) AND the up-turn's own buy fills at it - the
    # same price, the same moment - so the reader is long from 98.5; a hold-path bug made the exit skip the bar's entries (three of AAPL's 164 turns were lost that way)
    xo_ = [{"h": 100, "l": 100, "c": 100}, {"h": 90, "l": 90, "c": 90}, {"h": 99.5, "l": 99.5, "c": 99.5}, {"h": 98, "l": 98, "c": 98}, {"o": 97, "h": 99.8, "l": 89, "c": 99.7}, {"o": 98.5, "h": 101, "l": 98.2, "c": 100.5}, {"h": 105, "l": 105, "c": 105}]
    r_xo = _swing_family("swturnfixedpctre", [10, 0.5], xo_); r_xo0 = _swing_family("swturnfixedpct", [10, 0.5], xo_)
    chk("an exit at the open leaves the bar to the resting orders: the re-entered position leaves at bar 5's open 98.5 and the up-turn's own buy fills at that same open - the reader is long from 98.5 like the plain reader; the re-entry from bar 4 is the one trade between",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x.get("re")) for x in r_xo["rects"]] == [(2, 3, 99, 98, None), (4, 5, 99, 98.5, True), (5, 6, 98.5, 105, None)] and [(x["a"], x["b"], R(x["p0"])) for x in r_xo0["rects"]] == [(2, 3, 99), (5, 6, 98.5)],
        str([(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_xo["rects"]]) + " | plain " + str([(x["a"], x["b"], R(x["p0"])) for x in r_xo0["rects"]]))
    # THE BREAK ORDER TOO (after a loss, enter only on a break; 10 %, no stop): in at 99 on bar 2, out at 89.55 on bar 4 (the high 99.5 confirmed) - a loss: the break order rests at 99.5. Bar 6 confirms the low 89 at 97.9 - refused (under
    # 99.5), its high 99 short of the level. Bar 7 OPENS at 101 through 99.5 - the break fills at 101 - and falls to 88.5, confirming the bar-6 high 99 (level 89.1): out at 89.1 the same day, why signal. Then, on a second tape, the
    # refused turn's OWN bar runs on to the level: bar 6 (o 96, h 100.5, c 100) confirms the low at 97.9 - refused - and reaches 99.5: the break fills at 99.5 on that bar, not the next
    bo_ = [{"h": v, "l": v, "c": v} for v in [100, 90, 99.5, 95, 89, 92, 99]] + [{"o": 101, "h": 102, "l": 88, "c": 88.5}, {"h": 86, "l": 86, "c": 86}]
    r_bo = _swing_family("swturnalb", [10], bo_)
    bo2 = [{"h": v, "l": v, "c": v} for v in [100, 90, 99.5, 95, 89, 92]] + [{"o": 96, "h": 100.5, "l": 95, "c": 100}, {"h": 104, "l": 104, "c": 104}]
    r_bo2 = _swing_family("swturnalb", [10], bo2)
    chk("a pending break order the bar opens through fills at the open even though that bar's close confirms the down-turn: the break at 101 on bar 7, out at the turn's 89.1 the same day; and a refused turn whose own bar runs on to the break level fills the break there, on that bar (99.5 on bar 6)",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_bo["rects"]] == [(2, 4, 99, 89.55, "signal", None), (7, 7, 101, 89.1, "signal", True)] and r_bo["meta"]["albBreaks"] == 1
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_bo2["rects"]] == [(2, 4, 99, 89.55, "signal", None), (6, 7, 99.5, 104, "open", True)] and r_bo2["meta"]["albSkipped"] == 1,
        str(r_bo["rects"]) + " | " + str(r_bo2["rects"]))
    rl_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 120, "h": 125, "l": 119.5, "c": 122}, {"o": 122, "h": 123, "l": 120, "c": 121}, {"o": 119, "h": 119.5, "l": 112, "c": 112.5}, {"o": 118, "h": 123, "l": 117, "c": 122}]
    r_rl = _swing_family("swbreakfixedpctre", [10, 0.5], rl_)
    chk("the leg rule on the re-entry: stopped on bar 6, the high confirmed on bar 7 - the resting entry lives through bar 7 and is cancelled from bar 8; bar 8 comes back through the resting buy (121, the buy price - the stricter of the two) and does not re-enter",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_rl["rects"]] == [(5, 6, 121, 120.395, "stop")] and abs(r_rl["cols"]["wait"][7] - 121) < 1e-9 and r_rl["cols"]["wait"][8] is None and r_rl["meta"]["reentries"] == 0 and r_rl["cols"]["sig"][8] == 0, str(r_rl["rects"]) + str(r_rl["cols"].get("wait")))
    # rests at the BUY price 121 and the re-entry's stop may not sit below it (2026-09-21); bar 7 opens 116 and runs to 140 - re-entered AT 121, stop 121 (floored from 114.95), the running high now 140 (its confirmation level 126);
    # bar 8 (low 125) confirms the high at 126 - the position leaves THERE (the stop 121 is below it), why "turn"
    rx_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 120, "h": 125, "l": 119.5, "c": 122}, {"o": 122, "h": 123, "l": 114.5, "c": 116}, {"o": 116, "h": 140, "l": 115.5, "c": 138}, {"o": 137, "h": 137.5, "l": 125, "c": 125.5}]
    r_rx = _swing_family("swbreakfixedpctre", [10, 5], rx_); r_rx0 = _swing_family("swbreakfixedpct", [10, 5], rx_)
    chk("the re-entered position leaves with its swing: re-entered at the buy price 121 on bar 7, out at the high's confirmation level 126 on bar 8 (why turn), the stop - floored at 121 - unreached; the plain reader has only the first trade",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_rx["rects"]] == [(5, 6, 121, 114.95, "stop", None), (7, 8, 121, 126, "turn", True)] and r_rx["meta"]["reentries"] == 1 and abs(r_rx["cols"]["stop"][8] - 121) < 1e-9
        and [(x["a"], x["b"], x["why"]) for x in r_rx0["rects"]] == [(5, 6, "stop")], str(r_rx["rects"]) + str(r_rx0["rects"]))
    ev_ = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119]] + [{"o": 120, "h": 125, "l": 119.5, "c": 122}, {"o": 122, "h": 123, "l": 114.5, "c": 116}, {"o": 115, "h": 116, "l": 112, "c": 113}, {"o": 114, "h": 118, "l": 113, "c": 117}, {"o": 120, "h": 127, "l": 119, "c": 126}]
    r_ev = _swing_family("swbreakfixedpct", [10, 5], ev_); r_ev0 = _swing_family("swbreak", [10], ev_)
    chk("the break is an event: stopped out on bar 6, the reader enters again on bar 9 at the break of the newly confirmed high 125 (the old state machine sat it out); without a stop one position from bar 5, one mark",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_ev["rects"]] == [(5, 6, 121, 114.95, "stop"), (9, 9, 125, 126, "open")] and abs(r_ev["cols"]["stop"][9] - 125 * 0.95) < 1e-9
        and [(x["a"], x["b"], x["why"]) for x in r_ev0["rects"]] == [(5, 9, "open")] and [(m["t"], m["dir"]) for m in r_ev0["marks"]] == [(5, "up")], str(r_ev["rects"]) + str(r_ev0["rects"]) + str(r_ev0["marks"]))
    al_ = [{"h": v, "l": v, "c": v} for v in [100, 95, 90, 99.5, 96, 92, 88, 97, 99, 102, 106]]
    r_al = _swing_family("swturnfixedpctrealb", [10, 2], al_); r_al0 = _swing_family("swturnfixedpctre", [10, 2], al_); r_an = _swing_family("swturnalb", [10], al_); r_an0 = _swing_family("swturn", [10], al_)
    chk("after a loss, enter only on a break: the plain reader buys the bar-7 turn at 96.8; with the rule the losing stop-out rests no re-entry, the break order rests at 100 then 99.5, the bar-7 turn is refused (hollow, stem to 99.5) and bar 9 enters at 102 as a break; with no stop the same (the bar-6 exit at 89.55 is the loss); the first entry, before any loss, is the plain turn",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_al0["rects"]] == [(3, 4, 99, 96, "stop"), (7, 10, 96.8, 106, "open")]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_al["rects"]] == [(3, 4, 99, 96, "stop", None), (9, 10, 102, 106, "open", True)]
        and [(m["t"], m["note"], R(m["lvl"])) for m in r_al["marks"] if m.get("hollow")] == [(7, "skipped: after a loss, waiting for a break", 99.5)]
        and [R(v) if v is not None else None for v in r_al["cols"]["wait"]] == [None, None, None, None, None, 100, 100, 99.5, 99.5, 99.5, None] and r_al["meta"]["albSkipped"] == 1 and r_al["meta"]["albBreaks"] == 1
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_an0["rects"]] == [(3, 6, 99, 89.55, "signal"), (7, 10, 96.8, 106, "open")]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("brk")) for x in r_an["rects"]] == [(3, 6, 99, 89.55, "signal", None), (9, 10, 102, 106, "open", True)] and "stop" not in r_an["cols"]
        and _swing_parse("swbreakwigtrailwigresmesmralb")["alb"] is True and "swingsalb" not in SERIES_FN,
        str(r_al0["rects"]) + str(r_al["rects"]) + str(r_al["cols"].get("wait")) + str(r_an["rects"]) + str(r_an0["rects"]))
    se_ = [{"h": v, "l": v, "c": v} for v in [100, 95, 90, 94, 99.5, 101, 97, 96, 99.5, 104, 108]]
    r_se = _swing_family("swturnsme", [10, 3], se_); r_se0 = _swing_family("swturn", [10], se_)
    chk("the small swing times the entry: the plain reader buys the big turn at 99 on bar 4; with the rule the event waits (hollow), no order rests while the small swing runs up (bars 5-6), the order rests at 99.91 then 98.88 once it runs down, and bar 8 fills it at 99.5",
        [(x["a"], R(x["p0"])) for x in r_se0["rects"]] == [(4, 99)] and [(x["a"], R(x["p0"])) for x in r_se["rects"]] == [(8, 99.5)] and [(m["t"], m["note"]) for m in r_se["marks"] if m.get("hollow")] == [(4, "waiting for the small turn")]
        and r_se["cols"]["wait"][5] is None and r_se["cols"]["wait"][6] is None and abs(r_se["cols"]["wait"][7] - 97 * 1.03) < 1e-9 and abs(r_se["cols"]["wait"][8] - 96 * 1.03) < 1e-9
        and r_se["meta"]["small"] == 3.0 and r_se["meta"]["smallWaited"] == 1 and r_se["meta"]["smallArmed"] == 1,
        str(r_se0["rects"]) + str(r_se["rects"]) + str(r_se["cols"].get("wait")) + str([(m["t"], m.get("note")) for m in r_se["marks"]]))
    # THE SMALL SWING GUARDS THE RE-ENTRY (big 10 %, small 3 %, a 2 % fixed stop): in at 99 on bar 4, stop 97.02; the small high 104 is confirmed on bar 6 (100.5 <= 100.88) - the small leg is DOWN from bar 7; bar 7 (96.5) is through the stop: out at 96.5, a re-entry rests there; the buy rests at the BUY price 99 (2026-09-21: the stricter of the two) - bar 8 (98) does not reach it, bar 9 (103) opens through it: the plain re-enter buys 103, the guarded one does not (the small leg known at bar 7's close is down and cancels the resting buy; the big leg is still up)
    sr_ = [{"h": v, "l": v, "c": v} for v in [100, 95, 90, 94, 99.5, 104, 100.5, 96.5, 98, 103, 106]]
    r_sr = _swing_family("swturnfixedpctresmr", [10, 2, 3], sr_); r_sr0 = _swing_family("swturnfixedpctre", [10, 2], sr_)
    chk("the small swing guards the re-entry: stopped at 96.5 on bar 7 with the small swing already turned down (its high confirmed on bar 6) - the plain re-enter buys bar 9 at the open 103, once the price has reclaimed the 99 it was bought at; the guarded one takes nothing more; smr without re-enter is not a name",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"], x.get("re")) for x in r_sr0["rects"]] == [(4, 7, 99, 96.5, "stop", None), (9, 10, 103, 106, "open", True)]
        and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_sr["rects"]] == [(4, 7, 99, 96.5, "stop")] and r_sr["meta"]["small"] == 3.0 and r_sr["meta"]["reentries"] == 0
        and _swing_parse("swturnwigtrailwigresmesmr")["sme"] is True and _swing_parse("swturnwigtrailwigresmesmr")["smr"] is True and "swturnsmr" not in SERIES_FN and "swingssme" not in SERIES_FN and "swbreakwigsme" in SERIES_FN,
        str(r_sr0["rects"]) + str(r_sr["rects"]))
    vb_ = [{"o": c, "h": h, "l": c, "c": c} for c, h in zip([100, 105, 106, 104, 105, 94], [100, 105, 120, 104, 105, 94])]
    r_vw = _swing_family("swings", [10], vb_); r_vc = _swing_family("swingscl", [10], vb_)
    long_ = [{"o": 100 + (i % 7), "h": 103 + (i % 7), "l": 98 + (i % 7), "c": 100 + (i % 7)} for i in range(80)]
    chk("the swings follow the view: on the wicks the spike to 120 makes a high (low 100 confirmed on bar 2, high 120 on bar 3); on closes the spike is not there - one pivot, the 106 close, confirmed on bar 5; the unit is measured from the real ranges in both (the same threshold)",
        [(m["t"], m["v"], m["dir"]) for m in r_vw["marks"]] == [(2, 100, "up"), (3, 120, "down")] and [(m["t"], m["v"], m["dir"]) for m in r_vc["marks"]] == [(5, 106, "down")] and r_vc["meta"].get("closes") is True and "closes" not in r_vw["meta"]
        and _swing_family("swingsclwig", [2], long_)["meta"]["thrLast"] == _swing_family("swingswig", [2], long_)["meta"]["thrLast"] and _swing_parse("swturnbothclwigtrailwigre")["basis"] == "cl" and _swing_parse("swturnbothclwigtrailwigre")["side"] == "both",
        str(r_vw["marks"]) + str(r_vc["marks"]))
    rq_ = [{"h": v, "l": v, "c": v} for v in [100, 115, 100, 114, 100, 113, 100.5, 112, 99, 105, 111, 118, 126, 140, 155, 170, 150, 171, 150, 172, 150, 160]]
    r_q = _swing_family("swbreakrng", [10, 1.5, 4], rq_); r_q0 = _swing_family("swbreak", [10], rq_)
    chk("skip ranges: the plain reader buys the break of 112 (bar 11) and the upper range's break of 171 (bar 19); with the gate the bar-11 break is refused (leg 13.1 % against waves 13.0 %, under the 1.5 x margin), the armed buy at 118.305 fills on bar 12 at 126, the position leaves at the 150 low on bar 18, and the bar-19 break is refused against the long leg's 71.7 %",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in r_q0["rects"]] == [(11, 18, 112, 150), (19, 20, 171, 150)] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"])) for x in r_q["rects"]] == [(12, 18, 126, 150)]
        and [(m["t"], m["note"], R(m["lvl"])) for m in r_q["marks"] if m.get("hollow")] == [(11, "skipped: leg 13.1%, waves 13.0%", R(99 * 1.195)), (19, "skipped: leg 14.0%, waves 71.7%", R(150 * (1 + 1.5 * 71 / 99)))]
        and abs(r_q["cols"]["wait"][12] - 99 * 1.195) < 1e-9 and r_q["meta"]["rng"] == [1.5, 4] and r_q["meta"]["rngSkipped"] == 2 and r_q["meta"]["rngArmed"] == 1
        and _swing_parse("swturnwigtrailwigrebbrng")["rng"] is True and "swingsrng" not in SERIES_FN,
        str(r_q0["rects"]) + str(r_q["rects"]) + str([(m["t"], m["note"], m.get("lvl")) for m in r_q["marks"] if m.get("hollow")]) + str(r_q["meta"]))
    tt = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 104, 115, 103, 114, 106, 117]]
    r_tt = _swing_family("swturntrend", [10], tt); r_tt0 = _swing_family("swturn", [10], tt); r_ts = _swing_family("swturnshorttrend", [10], tt)
    chk("the higher-turn gate: the first low (no last low) and the lower lows 104 and 103 are refused, hollow with a stem to the last low; only the higher low 108 enters (bar 4); the plain reader enters on all four; the short mirror refuses the first high and takes the lower highs 119 and 115",
        [x["a"] for x in r_tt["rects"]] == [4] and [x["a"] for x in r_tt0["rects"]] == [1, 4, 6, 8] and r_tt["meta"]["trendSkipped"] == 3
        and [(m["t"], m["note"], m.get("lvl")) for m in r_tt["marks"] if m.get("hollow")] == [(1, "skipped: no last low", 100), (6, "skipped: low not above the last low", 108), (8, "skipped: low not above the last low", 104)]
        and [x["a"] for x in r_ts["rects"]] == [5, 7] and r_ts["meta"]["trendSkipped"] == 1 and [(m["t"], m["note"]) for m in r_ts["marks"] if m.get("hollow")] == [(3, "skipped: no last high")]
        and _swing_parse("swturnwigtrailwigretrendlateday") == {"entry": "swturn", "side": "", "sunit": "wig", "stop": "trail", "stunit": "wig", "re": True, "bb": False, "late": "lateday", "trend": True, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and "swbreaktrend" not in SERIES_FN and "swturntrendleg" not in SERIES_FN,
        str(r_tt["rects"]) + str(r_tt0["rects"]) + str([m for m in r_tt["marks"] if m.get("hollow")]) + str(r_ts["rects"]) + str([m for m in r_ts["marks"] if m.get("hollow")]))
    # the 10 % tape of the gates' rigs: turns at bars 1 (up), 3 (down), 4 (up), 5 (down), 6 (up)
    lt = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 106, 125]]
    # session index bars 6-9 sit in sessions 5, 5, 5, 6 so the same confirmation is one session late
    lt2 = [{"h": v, "l": v, "c": v, "di": di} for v, di in zip([100, 111, 121, 108, 119, 106, 107, 108, 110, 125], [0, 1, 2, 3, 4, 5, 5, 5, 5, 6])]
    r_t2 = _swing_family("swturnlate", [10, 2], lt2); r_t4 = _swing_family("swturnlate", [10, 4], lt2); r_td = _swing_family("swturnlateday", [10, 2], lt2)
    chk("max delay 2 bars: the bar-1 and bar-4 turns (confirmed one bar after their lows) are taken, the bar-9 turn (four bars after) is refused, hollow with the delay; at 4 bars it is taken; in DAYS the same turn is one session late and taken at 2",
        [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"]) for x in r_t2["rects"]] == [(1, 3, 110, 108.9, "signal"), (4, 5, 118.8, 107.1, "signal")] and r_t2["meta"]["late"] == 2 and r_t2["meta"]["lateUnit"] == "b" and r_t2["meta"]["lateSkipped"] == 1
        and any(m.get("hollow") and m["t"] == 9 and abs(m["lvl"] - 106) < 1e-9 and m["note"] == "skipped: late 4 bars" for m in r_t2["marks"])
        and [(x["a"], x["b"]) for x in r_t4["rects"]] == [(1, 3), (4, 5), (9, 9)] and r_t4["meta"]["lateSkipped"] == 0
        and [(x["a"], x["b"]) for x in r_td["rects"]] == [(1, 3), (4, 5), (9, 9)] and r_td["meta"]["lateUnit"] == "d" and r_td["meta"]["lateSkipped"] == 0, str(r_t2["rects"]) + str(r_t2["marks"]) + str(r_t4["rects"]) + str(r_td["rects"]))
    lb = [{"h": v, "l": v, "c": v} for v in [100, 111, 121, 108, 119, 106, 117, 115, 116, 125]]
    r_b2 = _swing_family("swbreaklate", [10, 3], lb); r_b3 = _swing_family("swbreaklate", [10, 4], lb); r_b0 = _swing_family("swbreak", [10], lb)
    chk("the break's max delay: the bar-9 up-break came four bars after the turn itself (the low on bar 5) - refused at 3 (hollow, stem to the low), taken at 4, taken with no gate",
        r_b2["meta"]["lateSkipped"] == 1 and [(x["a"], x["b"]) for x in r_b2["rects"]] == [] and any(m.get("hollow") and m["t"] == 9 and abs(m["lvl"] - 106) < 1e-9 and m["note"] == "skipped: late 4 bars" for m in r_b2["marks"])
        and r_b3["meta"]["lateSkipped"] == 0 and [(x["a"], R(x["p0"])) for x in r_b3["rects"]] == [(9, 119)] and [(x["a"], R(x["p0"])) for x in r_b0["rects"]] == [(9, 119)] and _swing_parse("swbreakshortlateday") == {"entry": "swbreak", "side": "short", "sunit": "", "stop": "", "stunit": "", "re": False, "bb": False, "late": "lateday", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and "swbreaklateroom" not in SERIES_FN,
        str(r_b2["rects"]) + str(r_b2["marks"]) + str(r_b3["rects"]) + str(r_b0["rects"]))
    r_tl = _swing_family("swturnfixedpctlate", [10, 5, 2], lt)
    chk("params order with a stop and the max delay: fixed 5 %, late 2 parse as (10, 5, 2); the leg gate and room are gone from the grammar",
        r_tl["meta"]["stopK"] == 5.0 and r_tl["meta"]["late"] == 2 and "leg" not in r_tl["meta"] and "room" not in r_tl["meta"] and _swing_parse("swturnwiglateday") == {"entry": "swturn", "side": "", "sunit": "wig", "stop": "", "stunit": "", "re": False, "bb": False, "late": "lateday", "trend": False, "rng": False, "basis": "", "sme": False, "smr": False, "alb": False, "sit": False, "memo": False} and "swturnleg" not in SERIES_FN and "swturnlateroom" not in SERIES_FN, str(r_tl["meta"]))
    # lower band is 10.667 - 2 x 0.9428 = 8.781: a short filled at 9.5 is inside it; an entry on bar 1 has no band yet
    bg_, bi_, _bx, _bw = _boll_gate([0, 1, 0, 0, 1, -1], {1: 10.5, 4: 11.0, 5: 9.5}, [10, 10, 10, 10, 12, 9], 3, 2.0, (1, -1))
    chk("outside-band gate: a fill above the band known at the previous close is taken, a short fill inside it refused with the lower edge it failed to clear, no band yet refused; long-only ignores the short",
        bg_ == {1, 5} and bi_[1] == (None, None) and bi_[5][1] == "lower" and abs(bi_[5][0] - (32 / 3 - 2 * (8 / 9) ** 0.5)) < 1e-9 and _boll_gate([0, 1, 0, 0, 1, -1], {4: 11.0, 5: 9.5}, [10, 10, 10, 10, 12, 9], 3, 2.0, (1,))[0] == set(), str(bg_) + str(bi_))
    chk("the gate never reads the entry bar's own close: moving it leaves the verdict unchanged",
        _boll_gate([0, 0, 0, 0, 1], {4: 11.0}, [10, 10, 10, 10, 50], 3, 2.0, (1,)) == _boll_gate([0, 0, 0, 0, 1], {4: 11.0}, [10, 10, 10, 10, 1], 3, 2.0, (1,)), "")
    # has its lower edge at 9.6835 and the bar trades down to 8.9 having opened at 10.3 - the resting sell fills AT 9.6835; an event the other way on bar 5 would have cancelled it
    ac = [10, 11, 10, 11, 10.5, 9.0, 8.5]; ao = [10, 11, 10, 11, 10.6, 10.3, 8.9]; al = [10, 11, 10, 11, 10.1, 8.9, 8.4]
    ag, ai, ax, aw = _boll_gate([0, 0, 0, 0, -1, -1, -1], {4: 10.2}, ac, 3, 2.0, (1, -1), opens=ao, highs=ac, lows=al)
    lo5 = 10.5 - 2 * ((0.25 + 0.25 + 0) / 3) ** 0.5
    ag2, _, ax2, aw2 = _boll_gate([0, 0, 0, 0, -1, 1, 1], {4: 10.2, 5: 10.6}, ac, 3, 2.0, (-1,), opens=ao, highs=ac, lows=al)
    chk("the band arms, the price triggers: the refused short rests a sell at the band's lower edge as known at the previous close and fills there on the bar that reaches it; the reader's next event cancels it; an event another gate refused is not armed",
        ag == {4} and ai[4][1] == "lower" and list(ax) == [5] and abs(ax[5] - lo5) < 1e-9 and aw[4] is None and abs(aw[5] - lo5) < 1e-9 and aw[6] is None
        and ag2 == {4} and ax2 == {} and all(v is None for v in aw2) and _boll_gate([0, 0, 0, 0, -1, -1, -1], {4: 10.2}, ac, 3, 2.0, (1, -1), opens=ao, highs=ac, lows=al, skip={4})[0] == set(), str(ax) + str(aw) + str(ax2))
    chk("a refused event in the direction already held leaves the position alone; one the other way closes it and opens none",
        _position([0, 1, 1, 1], {1: 10, 3: 12}, 1, {3}) == ([0, 1, 1, 1], [(1, "in", 10, "entry")]) and _position([0, 1, 1, -1], {1: 10, 3: 9}, 0, {3}) == ([0, 1, 1, 0], [(1, "in", 10, "entry"), (3, "out", 9, "signal")]), str(_position([0, 1, 1, 1], {1: 10, 3: 12}, 1, {3})))
    r_bq = _swing_family("swbreakfixedpctlatebb", [10, 5, 2, 3, 1.5], lt); r_tq = _swing_family("swturntrendbb", [10, 3, 1], lt)
    chk("params order with the band: fixed 5 %, late 2, band 3 / 1.5 sigma parse as (10, 5, 2, 3, 1.5); on the turn with the higher-turn gate band 3 / 1 sigma as (10, 3, 1)",
        r_bq["meta"]["stopK"] == 5.0 and r_bq["meta"]["late"] == 2 and r_bq["meta"]["bb"] == [3, 1.5] and r_tq["meta"]["bb"] == [3, 1.0] and r_tq["meta"]["trend"] is True and _swing_parse("swbreakbb")["bb"] is True and "swingsbb" not in SERIES_FN, str(r_bq["meta"]) + str(r_tq["meta"]))
    def _tape(n):
        out = []; x = 100.0; sd = 12345
        for t in range(n):
            sd = (sd * 1103515245 + 12345) % 2147483648; nz = (sd / 2147483648.0 - 0.5) * 0.012
            drift = 0.0 if (t < 150 or t >= 450) else (0.006 if ((t - 150) // 50) % 2 == 0 else -0.006)
            c = x * (1 + drift + nz); h = max(x, c) * 1.003; l = min(x, c) * 0.997
            out.append({"o": x, "h": h, "l": l, "c": c}); x = c
        return out
    tp = _tape(600)
    a_full = _swing_family("swingswig", [0], tp); a_pre = _swing_family("swingswig", [0], tp[:400])
    t_full = _swing_family("swturnbothwig", [0], tp); t_pre = _swing_family("swturnbothwig", [0], tp[:400])
    done = lambda R, n: [(x["a"], x["b"], x["side"], round(x["p0"], 9), round(x["p1"], 9)) for x in R["rects"] if x["b"] < n - 1]
    chk("auto k never looks ahead: the rung stair and every closed trade over the first 400 bars are identical whether the tape ends there or 200 bars later",
        a_full["cols"]["autok"][:400] == a_pre["cols"]["autok"] and done(t_full, 400) == done(t_pre, 400) and len(done(t_pre, 400)) > 3, str(a_pre["cols"]["autok"][-5:]) + str(len(done(t_pre, 400))))
    ak = a_full["cols"]["autok"]; rungs = sorted({v for v in ak if v is not None})
    lis_ = []; cur_ = None                                       # the size the reader listened to per bar = the last one in force
    for v in ak:
        cur_ = v if v is not None else cur_
        lis_.append(cur_)
    own_ = {kk: _swing_family("swingswig", [kk], tp)["cols"]["zig"] for kk in {v for v in lis_ if v is not None}}
    want_ = [(t, lis_[t - 1], lis_[t]) for t in range(1, len(lis_)) if lis_[t] is not None and lis_[t - 1] is not None and lis_[t] != lis_[t - 1]]
    chk("the swings chip marks where auto changed size and to what: one marker per change of the size listened to, on its bar, labelled from -> to; none on a plain chip",
        [(v["t"], v["from"], v["to"]) for v in a_full["vlines"]] == want_ and len(want_) >= 1 and a_full["vlines"][0]["label"] == "%g\u00d7 \u2192 %g\u00d7" % (want_[0][1], want_[0][2]) and _swing_family("swingswig", [2], tp)["vlines"] == [],
        str(a_full["vlines"][:3]) + str(want_[:3]))
    chk("the swings chip under auto shows the swings the reader uses: on every bar the drawn zigzag is the zigzag of the size listened to on that bar (more than one size over the tape), and every turn mark belongs to the size listened to on its confirming bar",
        len(own_) >= 2 and all((a_full["cols"]["zig"][t] is None and lis_[t] is None) or (lis_[t] is not None and a_full["cols"]["zig"][t] == own_[lis_[t]][t]) for t in range(len(ak)))
        and all(any(m["t"] == m2["t"] and m["v"] == m2["v"] for m2 in _swing_family("swingswig", [lis_[m["t"]]], tp)["marks"]) for m in a_full["marks"]) and len(a_full["marks"]) > 5,
        str(sorted(own_)) + " marks " + str(len(a_full["marks"])))
    chk("auto k chooses from the ladder, only after a rung has 8 completed swings, and the chip says what it did",
        all(v in AUTO_LADDER for v in rungs) and len(rungs) >= 1 and ak[0] is None and a_full["meta"]["auto"] is True and a_full["meta"]["k"] in AUTO_LADDER and t_full["meta"]["autoSteps"] >= 1, str(rungs) + str(a_full["meta"]))
    # A GAPPING CHOP where every rung loses by construction: closes alternate 100 / 102, each bar gapping half-way toward its close (up bar o 101.5 h 102.5 l 101, down bar o 100.5 h 101 l 99.5), true range 2.5.
    # At 0.5x and 0.75x both turn levels sit inside the gap, so the reader buys the open 101.5 and sells the open 100.5; at 1x it buys 101.96 and sells 99.96; from 1.5x the up level (103.2) is never reached - no swings.
    # (The first attempt used a two-price tape with no gaps: there the 0.5x rung is EXACTLY break-even - a swing of 2 units - and earns a hair, so auto rightly traded it: my expectation was wrong, the code stood.)
    ch = [({"o": 100.5, "h": 101.0, "l": 99.5, "c": 100.0} if t % 2 == 0 else {"o": 101.5, "h": 102.5, "l": 101.0, "c": 102.0}) for t in range(300)]
    r_ch = _swing_family("swturnbothwig", [0], ch); a_ch = _swing_family("swingswig", [0], ch)
    chk("auto k stands aside when no scale pays: on a gapping chop every rung that turns loses on every swing - no rung is ever in force, no trades",
        r_ch["rects"] == [] and r_ch["meta"]["k"] == 0.0 and all(v is None for v in a_ch["cols"]["autok"]), str(r_ch["rects"][:3]) + str(r_ch["meta"]))
    r_as = _swing_family("swturnwigtrailwigre", [0, 1], tp)
    chk("auto k carries a stop and re-entry: k 0 then the stop's number parse as (0, 1); a percent threshold refuses auto",
        r_as["meta"]["auto"] is True and r_as["meta"]["stopK"] == 1.0 and r_as["meta"]["re"] is True and _raises(lambda: _swing_family("swturn", [0], tp)), str(r_as["meta"]))
    import math as _m
    pv = [{"px": 100, "conf": 1, "hi": False}, {"px": 120, "conf": 3, "hi": True}, {"px": 112, "conf": 5, "hi": False}]
    ef = _swing_eff(pv, [101, 105, 118, 119, 113, 113.5, 115], 2)
    want = _m.log(1.15) / (_m.log(1.2) + _m.log(120 / 112) + _m.log(115 / 112))
    rg_ = _swing_eff([{"px": 100, "conf": 1, "hi": False}, {"px": 110, "conf": 3, "hi": True}, {"px": 100, "conf": 5, "hi": False}], [100, 104, 109, 108, 101, 102, 103], 2)
    dn_ = _swing_eff([{"px": 100, "conf": 1, "hi": False}, {"px": 104, "conf": 3, "hi": True}, {"px": 90, "conf": 5, "hi": False}], [100, 101, 103, 102, 92, 92, 93], 2)
    chk("swing efficiency: a trend (100, 120, 112, now 115) reads +0.50, a range (100, 110, 100, now 103) +0.13, a downtrend (100, 104, 90, now 93) negative; nothing until three pivots are confirmed; only pivots confirmed by the bar are read",
        ef[:5] == [None] * 5 and ef[5] is not None and abs(ef[6] - want) < 1e-12 and abs(want - 0.503) < 0.001 and abs(rg_[6] - _m.log(1.03) / (2 * _m.log(1.1) + _m.log(1.03))) < 1e-12 and rg_[6] < 0.15 and dn_[6] < -0.3
        and _swing_eff(pv, [101, 105, 118, 119, 113, 113.5, 115, 999], 2)[:7] == ef, str(ef) + str(rg_[6]) + str(dn_[6]))
    # THE GROUND FROM A FINER ZIGZAG: big pivots 100 (bar 0), 120 (bar 3), 112 (bar 4); the small zigzag also turned at 110 (bar 1) and 106 (bar 2) on the way up - the same progress over MORE ground
    bigp = [{"px": 100, "i": 0, "conf": 1, "hi": False}, {"px": 120, "i": 3, "conf": 4, "hi": True}, {"px": 112, "i": 4, "conf": 5, "hi": False}]
    smlp = [{"px": 100, "i": 0, "conf": 1, "hi": False}, {"px": 110, "i": 1, "conf": 2, "hi": True}, {"px": 106, "i": 2, "conf": 3, "hi": False}, {"px": 120, "i": 3, "conf": 4, "hi": True}, {"px": 112, "i": 4, "conf": 5, "hi": False}]
    e2 = _swing_eff2(bigp, smlp, [100, 110, 106, 120, 112, 113.5, 115], 2); e1 = _swing_eff(bigp, [100, 110, 106, 120, 112, 113.5, 115], 2)
    want2 = _m.log(1.15) / (_m.log(1.1) + _m.log(110 / 106) + _m.log(120 / 106) + _m.log(120 / 112) + _m.log(115 / 112))
    chk("swing efficiency, ground from a finer zigzag: the anchor is the big pivot two back, the path walks the small pivots after it - the same progress over more ground reads lower (0.42 against 0.50); a small pivot not yet confirmed is not walked; with the same zigzag for both it is the plain measure",
        abs(e2[6] - want2) < 1e-12 and e2[6] < e1[6] and e2[:5] == [None] * 5 and _swing_eff2(bigp, [dict(v, conf=99) if v["px"] == 106 else v for v in smlp], [100, 110, 106, 120, 112, 113.5, 115], 2)[6] > e2[6]
        and all((a_ is None and b_ is None) or abs(a_ - b_) < 1e-12 for a_, b_ in zip(_swing_eff2(bigp, bigp, [100, 110, 106, 120, 112, 113.5, 115], 2), e1)), str(e2) + str(e1))
    r_eg = _swing_family("sweffwiggwig", [3, 2, 0.5], tp); r_e3 = _swing_family("sweffwig", [3, 2], tp)
    pairs = [(a_, b_) for a_, b_ in zip(r_eg["cols"]["eff"], r_e3["cols"]["eff"]) if a_ is not None and b_ is not None]
    chk("the ground spec: a finer zigzag only adds ground, so the score is never further from 0 than the plain one; the ground's unit token and an auto ground parse, a reader does not take them",
        len(pairs) > 100 and sum(1 for a_, b_ in pairs if abs(a_) <= abs(b_) + 1e-9) >= 0.97 * len(pairs) and r_eg["meta"]["ground"] == {"k": 0.5, "unit": "wig"} and _swing_family("sweffwiggatr", [3, 2, 0], tp)["meta"]["ground"]["unit"] == "atr"
        and _swing_family("sweffwig", [3, 2, 0.5], tp)["meta"]["ground"]["unit"] == "wig" and "swturngwig" not in SERIES_FN and "swingsgwig" not in SERIES_FN, str(r_eg["meta"]) + " " + str(sum(1 for a_, b_ in pairs if abs(a_) <= abs(b_) + 1e-9)) + "/" + str(len(pairs)))
    r_ef = _swing_family("sweffwig", [2, 3], tp); r_es = _swing_family("swingswig", [2], tp)
    chk("swing efficiency as a spec: it reads the same pivots the swings chip draws, an odd span is lifted to the next even one, the values stay within -1..+1, the auto form parses, a reader's options do not",
        r_ef["meta"]["back"] == 4 and r_ef["cols"]["eff"] == _swing_eff(_swing_lines([c["h"] for c in tp], [c["l"] for c in tp], [(v * 2 if v is not None else None) for v in _wiggle_pct([c["h"] for c in tp], [c["l"] for c in tp], [c["c"] for c in tp])])["piv"], [c["c"] for c in tp], 4)
        and all(v is None or -1.0000001 <= v <= 1.0000001 for v in r_ef["cols"]["eff"]) and len(r_es["marks"]) > 4 and _swing_family("sweffwig", [0, 2], tp)["meta"]["auto"] is True and "sweffcl" in SERIES_FN and "sweffbothwig" not in SERIES_FN and "swefftrailpct" not in SERIES_FN, str(r_ef["meta"]))
    r_nd = _swing_family("swturnwigtrailatr", [], dc)
    chk("a reader on a tape too short for the wiggle: no swings, no trades, the stop's defaults in the meta (k 2, stop k 2)", r_nd["rects"] == [] and r_nd["meta"]["k"] == 2.0 and r_nd["meta"]["stopK"] == 2.0 and r_nd["meta"]["stopUnit"] == "atr", str(r_nd["meta"]))
    # the browser selftest's swing-rect rigs (15c + the pct/dd/cl rig), moved here when the client builder was deleted
    highs = [101, 102, 103, 130, 104, 103, 102, 102, 103, 104, 113, 131, 132, 95]; los = [99, 100, 101, 105, 96, 95, 94, 90, 95, 96, 99, 100, 120, 80]
    px = [100, 101, 102, 112, 100, 99, 98, 101, 100, 102, 110, 131, 125, 85]
    sb = _swing_break(highs, los, px, 0.10); sbf = [(t, "in" if sb[t] == 1 else "out", px[t], "entry" if sb[t] == 1 else "signal") for t in range(1, len(px)) if sb[t] != sb[t - 1]]
    tr = _swing_rects(px, sbf)
    chk("swing rects: one CLOSED losing trade — bought at the 131 break-close (bar 11), sold at the 85 breakdown-close (bar 13)", tr == [{"a": 11, "b": 13, "p0": 131, "p1": 85, "side": "long", "why": "signal"}], str(tr))
    chk("swing rects: still long -> an OPEN rect to the edge, mark-to-market", _swing_rects([10, 11, 12, 13, 14], [(2, "in", 12, "entry")]) == [{"a": 2, "b": 4, "p0": 12, "p1": 14, "side": "long", "why": "open"}])
    chk("swing rects: a null tail walks the open edge back to the last REAL close", _swing_rects([10, 12, 13, None, None], [(1, "in", 12, "entry")]) == [{"a": 1, "b": 2, "p0": 12, "p1": 13, "side": "long", "why": "open"}])
    chk("swing rects: a short rect from its fills, in at 12.5 on bar 1 and out at 11.2 on bar 3", _swing_rects([10, 12, 13, 11, 11], [(1, "in", 12.5, "entry"), (3, "out", 11.2, "signal")], {0: -1}) == [{"a": 1, "b": 3, "p0": 12.5, "p1": 11.2, "side": "short", "why": "signal"}])
    chk("swing rects: a same-bar round trip is a one-bar rect", _swing_rects([10, 12, 13], [(1, "in", 12.5, "entry"), (1, "out", 12.0, "stop"), (2, "in", 13, "entry")]) == [{"a": 1, "b": 1, "p0": 12.5, "p1": 12.0, "side": "long", "why": "stop"}, {"a": 2, "b": 2, "p0": 13, "p1": 13, "side": "long", "why": "open"}])
    r_bo = _swing_family("swturnboth", [10], dc)
    chk("bidirectional turn on the dip tape: long from the 110 level at bar 1, reversed to short at 112.5 on bar 5 (the high's level), the short open; one mark per flip; the short's gain is the fall",
        r_bo["cols"]["sig"] == [0, 1, 1, 1, 1, -1] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_bo["rects"]] == [(1, 5, 110, 112.5, "long", "signal"), (5, 5, 112.5, 112, "short", "open")]
        and [(m["t"], m["dir"], R(m["v"])) for m in r_bo["marks"]] == [(1, "up", 110), (5, "down", 112.5)] and abs(r_bo["rects"][1]["pct"] - (1 - 112 / 112.5) * 100) < 1e-9 and r_bo["meta"]["side"] == "both", str(r_bo["cols"]["sig"]) + str(r_bo["rects"]) + str(r_bo["marks"]))
    r_sh = _swing_family("swturnshort", [10], dc)
    chk("short-only turn: flat through the up-leg, short from 112.5 at bar 5", r_sh["cols"]["sig"] == [0, 0, 0, 0, 0, -1] and [(x["a"], R(x["p0"]), x["side"], x["why"]) for x in r_sh["rects"]] == [(5, 112.5, "short", "open")], str(r_sh["rects"]))
    r_bt2 = _swing_family("swturnbothtrailpct", [10, 5], dc)
    chk("bidirectional with a trailing stop: the long stopped at bar 3 (113 at the open, through 114.95), flat until the down-turn, then short from 112.5 with its stop ABOVE at 118.125",
        r_bt2["cols"]["sig"] == [0, 1, 1, 0, 0, -1] and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"]) for x in r_bt2["rects"]] == [(1, 3, 110, 113, "long", "stop"), (5, 5, 112.5, 112, "short", "open")] and abs(r_bt2["cols"]["stop"][5] - 118.125) < 1e-9, str(r_bt2["cols"]) + str(r_bt2["rects"]))
    dn = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 95, "h": 95, "l": 89, "c": 89}, {"o": 85, "h": 88, "l": 82, "c": 82}, {"o": 84, "h": 90, "l": 83, "c": 86}, {"o": 86, "h": 87, "l": 85, "c": 86}]   # the 100 high confirms at bar 1 (89 <= 90): short at the 90 level; the trough close 82 sets a 5 % trail at 86.1 for bar 3; bar 3's high 90 touches it
    r_st = _swing_family("swturnshorttrailpct", [10, 5], dn)
    chk("a short's trailing stop is above and trails the running low: 94.5 from the 90 entry, 93.45 after the entry bar's 89 close, 86.1 after the 82 low, filled AT 86.1 when bar 3's high reaches it; the short gained 4.33 %",
        r_st["cols"]["sig"] == [0, -1, -1, 0, 0] and abs(r_st["cols"]["stop"][1] - 94.5) < 1e-9 and abs(r_st["cols"]["stop"][2] - 93.45) < 1e-9 and abs(r_st["cols"]["stop"][3] - 86.1) < 1e-9 and [(x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["side"], x["why"], round(x["pct"], 2)) for x in r_st["rects"]] == [(1, 3, 90, 86.1, "short", "stop", 4.33)], str(r_st["cols"]) + str(r_st["rects"]))
    dn2 = [dict(b) for b in dn]; dn2[3] = {"o": 84, "h": 91, "l": 83, "c": 86}   # bar 3 also reaches the up-turn's level 90.2 (the 82 low x 1.1): the LOWER level fills first on the way up
    r_s8 = _swing_family("swturnshorttrailpct", [10, 8], dn2); r_s12 = _swing_family("swturnshorttrailpct", [10, 12], dn2)
    chk("a short's stop against the rule's own exit on one bar - the lower fills first on the way up: trail 8 % (88.56) beats the 90.2 turn level; trail 12 % (91.84) loses to it, why signal",
        [(x["b"], R(x["p1"]), x["why"]) for x in r_s8["rects"]] == [(3, 88.56, "stop")] and [(x["b"], R(x["p1"]), x["why"]) for x in r_s12["rects"]] == [(3, 90.2, "signal")], str(r_s8["rects"]) + str(r_s12["rects"]))
    own = [10, 12, 11.5, 13, 14, 15, 13, 13.2, 12, 11]                # swbreak(5%, wicks ±0.5): HI@12.5 confirms at bar 2 -> close 13 buys at 3; LO@12.5 confirms at 7 -> close 12 sells at 8
    r2 = _swing_family("swbreak", [5], [{"h": o + 0.5, "l": o - 0.5, "c": o} for o in own])
    chk("swbreak 5%: the rig's one trade is bars 3 -> 8", [(x["a"], x["b"]) for x in r2["rects"]] == [(3, 8)], str(r2["rects"]))
    chk("rect metrics from the fills: in on the touch of 12.5, out on the touch of 12.5 -> pct 0; dd = peak close 15 -> the 12.5 exit fill = 16.67 %; cl = entry fill -> worst = 0", abs(r2["rects"][0]["pct"]) < 1e-9 and abs(r2["rects"][0]["dd"] - (1 - 12.5 / 15) * 100) < 1e-9 and abs(r2["rects"][0]["cl"]) < 1e-9, str(r2["rects"]))
    # the browser selftest's swing property rigs (15c ratchet / 15i identity+causality), moved here with the client swing functions
    ownR = [100, 111, 101, 96, 113, 126, 141, 161, 181, 201, 186, 176, 161, 151]; losR = [99, 109, 95, 94, 105, 124, 139, 159, 179, 199, 183, 173, 158, 148]
    pxR = [100, 110, 100, 95, 112, 125, 140, 160, 180, 200, 185, 175, 160, 150]
    sbR = _swing_break(ownR, losR, pxR, 0.10); trR = _swing_trail(ownR, losR, pxR, 0.10)
    ratchet = all(trR["stop"][i] is not None and (i == 4 or trR["stop"][i] >= trR["stop"][i - 1] - 1e-9) for i in range(4, 11))
    chk("swing break+trail: same entry on the 111 break, the trail exits at 175 < 180 while the break rides to 150, the ratchet is monotone and sits at 200x0.9 at the peak",
        sbR[4] == 1 and trR["sig"][4] == 1 and sbR[13] == 1 and trR["sig"][10] == 1 and trR["sig"][11] == -1 and ratchet and abs(trR["stop"][9] - 180) < 1e-9)
    chk("break vs trail identical on the crash path (both the floor and the trail break on the same bar)", _swing_break(highs, los, px, 0.10) == _swing_trail(highs, los, px, 0.10)["sig"])
    zz = []; pz = 100.0                                            # a constant-vol zigzag: k x trailing ATR% must equal a fixed % (identity), truncation must never change confirmed pivots (causality)
    for n_, g_ in [(6, 1.02), (6, 0.98)] * 6:
        for _ in range(n_):
            pz *= g_; zz.append(pz)
    hz = [v * 1.03 for v in zz]; lz = [v * 0.97 for v in zz]        # the wick band CONTAINS the previous close (2% steps inside +-3% wicks) -> TR = h-l = 6% of close exactly, every bar: a truly constant ATR%
    atrz = _trail_atr_pct(hz, lz, zz); k_ = 1.5                       # 1.5 x 6% = 9% threshold, inside the ~12.6% legs
    thrArr = [(v * k_ if v is not None else None) for v in atrz]
    pT = _swing_pivots(hz, lz, thrArr); pF = _swing_pivots(hz, lz, atrz[-1] * k_)
    same = [(q["i"], q["hi"]) for q in pT if q["conf"] >= 70] == [(q["i"], q["hi"]) for q in pF if q["conf"] >= 70]
    chk("trailing swings: constant vol -> the k x ATR pivots equal the fixed-% pivots once the ATR is warm", same and len(pT) >= 6)
    causal = True
    for t in range(40, len(zz), 7):                                   # every truncation: the pivots confirmed by bar t-1 must be the same as in the full run
        a2 = [(v * k_ if v is not None else None) for v in _trail_atr_pct(hz[:t], lz[:t], zz[:t])]
        part = {(q["i"], q["hi"], q["px"]) for q in _swing_pivots(hz[:t], lz[:t], a2)}
        full = {(q["i"], q["hi"], q["px"]) for q in pT if q["conf"] < t}
        if not part >= full:
            causal = False
    chk("trailing swings are causal: no truncation changes an already-confirmed pivot", causal)
    atr = _trail_atr_pct(hs, ls, cs_)
    chk("trailing ATR% needs 5 bars, then = mean(TR/close) — causal", atr[3] is None and atr[4] is not None and abs(atr[5] - sum([(max(hs[i], cs_[i-1]) - min(ls[i], cs_[i-1])) / cs_[i] for i in range(1, 6)] + [(hs[0]-ls[0])/cs_[0]]) / 6) < 1e-12)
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
    base_sp, cm = split_costs("swturnwig:2,0.5b~c0.005/1/100/0.05")
    chk("split_costs: the base spec and the model; no suffix -> None", base_sp == "swturnwig:2,0.5b" and cm["slip"] == 0.05 and cm["shares"] == 100 and split_costs("ema:20b") == ("ema:20b", None))
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
