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
"macd:12,26,9b". Output column names are the specs (macd fans out to spec+":line|sig|hist").
Formulas replicate the browser's (emaSeries/smaSeries/rsiSeries/atrSeries/macdSeries — the parity
targets): EMA seeded by the SMA of the first p values, gaps carry the last value; Wilder RSI seeded on
the first change; Wilder ATR seeded by the mean of the first p true ranges; MACD = EMA(f)-EMA(s),
signal = EMA(sig) of the line, hist = line - signal.
"""

import re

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


class HULL:
    """Hull MA: WMA(2·WMA(n/2) − WMA(n), √n) — the browser's hullSeries composition, as three WMA machines."""
    def __init__(self, n):
        n = max(2, n)
        self.fast, self.slow, self.out = WMA(max(1, round(n / 2))), WMA(n), WMA(max(1, round(n ** 0.5)))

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


def _swing_pivots(highs, los, thr):
    """Backward-looking ZigZag on the wicks; thr = fraction or per-bar list. Each pivot: {i, px, hi, conf}."""
    N = len(highs)
    th = (lambda i: thr[i]) if isinstance(thr, list) else (lambda i: thr)
    piv = []
    d, hiI, hiP, loI, loP = 0, -1, None, -1, None
    for i in range(N):
        h, l = highs[i], los[i]
        if h is None or l is None:
            continue
        t = th(i)
        if t is None:
            continue
        if hiP is None:
            hiI = loI = i; hiP = h; loP = l
            continue
        if d >= 0 and h >= hiP:
            hiI, hiP = i, h
        if d <= 0 and l <= loP:
            loI, loP = i, l
        if d >= 0 and hiI < i and l <= hiP * (1 - t):
            piv.append({"i": hiI, "px": hiP, "hi": True, "conf": i}); d = -1; loI, loP = i, l
        elif d <= 0 and loI < i and h >= loP * (1 + t):
            piv.append({"i": loI, "px": loP, "hi": False, "conf": i}); d = 1; hiI, hiP = i, h
    return piv


def _swing_lines(highs, los, thr):
    piv = _swing_pivots(highs, los, thr)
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
    return {"piv": piv, "zig": zig, "ph": ph, "pl": pl}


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


def _swing_rects(sig, closes):
    out = []; buy = None
    for t in range(1, len(closes)):
        if closes[t] is None or sig[t] == sig[t - 1]:
            continue
        if sig[t] == 1:
            buy = {"t": t, "p": closes[t]}
        elif buy is not None:
            out.append({"a": buy["t"], "b": t, "p0": buy["p"], "p1": closes[t], "open": False}); buy = None
    if buy is not None:
        e = len(closes) - 1
        while e > buy["t"] and closes[e] is None:
            e -= 1
        out.append({"a": buy["t"], "b": e, "p0": buy["p"], "p1": closes[e], "open": True})
    return out


def _swing_family(name, ps, cands):
    """One of swings|swbreak|swtrail (fixed % = ps[0]) or their `atr` twins (k = ps[0] x trailing ATR%),
    over the candle series -> {cols, marks, vlines, rects, meta}. Bar-space indices."""
    highs = [c.get("h") for c in cands]; los = [c.get("l") for c in cands]; cl = [c.get("c") for c in cands]
    hasHL = any(h is not None for h in highs) and any(l is not None for l in los)
    H = highs if hasHL else cl; L = los if hasHL else cl
    atr_mode = name.endswith("atr")
    base = name[:-3] if atr_mode else name
    k = float(ps[0]) if ps else (2.0 if atr_mode else 3.0)
    thr = [(v * k if v is not None else None) for v in _trail_atr_pct(H, L, cl)] if atr_mode else k / 100.0
    last_thr = None
    if atr_mode:
        for v in reversed(thr):
            if v is not None:
                last_thr = v; break
    meta = {"thrLast": last_thr, "atr": atr_mode, "k": k}
    if base == "swings":
        sw = _swing_lines(H, L, thr)
        return {"cols": {"zig": sw["zig"], "ph": sw["ph"], "pl": sw["pl"]}, "marks": [], "vlines": [], "rects": [], "meta": meta}
    trail = (base == "swtrail")
    res = _swing_trail(H, L, cl, thr) if trail else None
    sig = res["sig"] if trail else _swing_break(H, L, cl, thr)
    marks, vlines = [], []
    for t in range(1, len(cl)):
        if cl[t] is None or sig[t] == sig[t - 1]:
            continue
        marks.append({"t": t, "v": cl[t], "dir": "up" if sig[t] == 1 else "down"})
        vlines.append({"t": t, "dir": "up" if sig[t] == 1 else "down"})
    rects = []
    for tr in _swing_rects(sig, cl):                              # the DENOISED series decides WHEN; here the candles ARE the real prices, so pct/dd/cl come from them
        pk = 0.0; dd = 0.0; cl_ = 0.0; ep = cl[tr["a"]]
        for t2 in range(tr["a"], tr["b"] + 1):
            v = cl[t2]
            if v is None:
                continue
            if v > pk:
                pk = v
            elif pk > 0:
                dd = max(dd, 1 - v / pk)
            if ep and ep > 0:
                cl_ = max(cl_, 1 - v / ep)
        pct = ((cl[tr["b"]] / cl[tr["a"]] - 1) * 100) if (cl[tr["a"]] and cl[tr["b"]] and cl[tr["a"]] > 0) else None
        rects.append(dict(tr, pct=pct, dd=dd * 100, cl=cl_ * 100))
    cols = {"sig": sig}
    if trail:
        cols["stop"] = res["stop"]
    return {"cols": cols, "marks": marks, "vlines": vlines, "rects": rects, "meta": meta}


SERIES_FN = {n: _swing_family for n in ("swings", "swingsatr", "swbreak", "swbreakatr", "swtrail", "swtrailatr")}   # whole-series indicators: name -> fn(name, params, cands) -> {cols, marks, vlines, rects, meta}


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


# name -> (constructor(params) , input: "c" (close) | "bar" (o/h/l/c/v/vw dict), fan-out keys or None)
REGISTRY = {
    "ema":   (lambda ps: EMA(int(ps[0])), "c", None),
    "sma":   (lambda ps: SMA(int(ps[0])), "c", None),
    "wma":   (lambda ps: WMA(int(ps[0])), "c", None),
    "hull":  (lambda ps: HULL(int(ps[0])), "c", None),
    "kama":  (lambda ps: KAMA(int(ps[0])), "c", None),
    "rsi":   (lambda ps: RSI(int(ps[0])), "c", None),
    "atr":   (lambda ps: ATR(int(ps[0])), "bar", None),
    "macd":  (lambda ps: MACD(int(ps[0]), int(ps[1]), int(ps[2])), "c", ("line", "sig", "hist")),
    "vwap":  (lambda ps: VWAP(), "bar", None),
    "rvwap": (lambda ps: RVWAP(), "bar", None),
    "cmf":   (lambda ps: CMF(int(ps[0])), "bar", None),
    "cmffine": (lambda ps: CMFFINE(int(ps[0])), "bar", None),
    "close": (lambda ps: CLOSE(), "c", None),
    "streak": (lambda ps: STREAK(int(ps[0]), int(ps[1]) if len(ps) > 1 else 1, int(ps[2]) if len(ps) > 2 else 0), "bar", None),   # streak:n,tol,net
    "impact": (lambda ps: IMPACT(int(ps[0]) if ps else 0), "bar", ("impact", "depth")),                                          # impact:gapless
}
_SPEC = re.compile(r"^([a-z]+):([0-9.,]*)([bd])$")   # params may be empty (vwap:b) or decimal (swingsatr:2.5b)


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
    if not m or (m.group(1) not in REGISTRY and m.group(1) not in SERIES_FN):
        raise ValueError(f"bad indicator spec {spec!r} (name:params[b|d], names: {sorted(REGISTRY) + sorted(SERIES_FN)})")
    return m.group(1), [(float(x) if "." in x else int(x)) for x in m.group(2).split(",") if x], m.group(3)


def _feed(machine, kind, bar):
    return machine.step(bar.get("c") if kind == "c" else bar)


def _run(spec, bars):
    """Run one indicator over a bar list -> list of values (or dicts for fan-out), aligned to bars."""
    name, ps, _ = parse_spec(spec)
    ctor, kind, _fan = REGISTRY[name]
    m = ctor(ps)
    return [_feed(m, kind, b) for b in bars]


# ---------------------------------------------------------------- landing day-based on candles ------
def _session_bars(ticker, group):
    """The daily SESSION series (whole life, unmasked) an indicator's day-unit runs over: the record's
    daily bars, or a group's daily index (closes only)."""
    ds = dq._load()
    if group is not None:
        return _c.group_candles(ds, group["tickers"], group["set"], group["floor"], "1D")
    m = _c._rec(ds, ticker)
    return _c.daily_bars(ds, m) if m else []


def _day_based(spec, cands, res, sessions):
    """Land a day-unit indicator on `cands` at resolution `res`, using the session series."""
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
            run = {"o": c.get("o"), "h": c.get("h"), "l": c.get("l"), "c": c.get("c")}
        else:                                                     # extend the day's partial session with this candle
            run = {"o": run["o"] if run["o"] is not None else c.get("o"),
                   "h": c["h"] if run["h"] is None else (max(run["h"], c["h"]) if c.get("h") is not None else run["h"]),
                   "l": c["l"] if run["l"] is None else (min(run["l"], c["l"]) if c.get("l") is not None else run["l"]),
                   "c": c.get("c")}
        trial = snap.copy()                                       # never mutate the settled state with a partial day
        out[i] = _feed(trial, kind, run)
    return out


# ---------------------------------------------------------------- the service ---------------------
NEEDS_FLOW = {"cmffine"}   # needs the minute-attributed per-candle sums (mfv, lit): intraday candles carry them; daily-family candles get them from session_flow for the requested day range only (a cold multi-month fetch) — so these are WINDOWED with a warm-up: computed over cands[i0-N .. i1] and delivered for that span
WINDOWED = {"rvwap"}   # window-relative indicators: ONE value over the bars the client DISPLAYS — computed over cands[i0..i1] (the client names its visible bar range; the server does the arithmetic) and returned as a constant column over that range, null elsewhere


def indicators(specs, ticker=None, group=None, res="1D", start=None, end=None, eth="0", i0=None, i1=None, progress=None):
    """Compute `specs` for the SAME candles /candles returns for these arguments (same function, same
    inputs -> aligned by construction). Returns {"n", "cols": {spec[:fan]: [values]}}. i0/i1: the
    client's visible bar range, for WINDOWED specs."""
    ds = dq._load()
    if group is not None:
        cands = _c.group_candles(ds, group["tickers"], group["set"], group["floor"], res, start, end)
    else:
        cands = _c.candles(ticker, res, start, end, eth)
    cols, marks, vlines, rects, meta = {}, {}, {}, {}, {}
    sessions = None
    for spec_in in specs:
        spec, nd = split_deriv(spec_in)                          # a ~d chain: compute the base, then difference nd times under the requested name
        if nd:
            base = indicators([spec], ticker=ticker, group=group, res=res, start=start, end=end, eth=eth, i0=i0, i1=i1)
            for k, arr in base["cols"].items():
                for _ in range(nd):
                    arr = _diff(arr)
                cols[spec_in + k[len(spec):]] = arr
            continue
        name, ps, unit = parse_spec(spec)
        if name in SERIES_FN:                                    # whole-series indicators (the swing family): several columns + marks/vlines/rects, bar unit
            r = SERIES_FN[name](name, ps, cands)
            for k, v in r["cols"].items():
                cols[spec + ":" + k] = v
            marks[spec], vlines[spec], rects[spec], meta[spec] = r["marks"], r["vlines"], r["rects"], r["meta"]
            continue
        _ctor, _kind, fan = REGISTRY[name]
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
                fl = _c.candles(ticker, res, seg[0].get("dateStart") or seg[0]["date"], seg[-1]["date"], eth, offex=True, progress=progress)   # cold minute months report progress (the client bar)
                by = {c["date"]: c for c in fl}
                seg = [dict(c, mfv=(by.get(c["date"]) or {}).get("mfv"), lit=(by.get(c["date"]) or {}).get("lit")) for c in seg]
            vals = [None] * len(cands)
            for i, v in zip(range(lo, hi + 1), _run(spec, seg)):
                vals[i] = v
        elif unit == "b":
            vals = _run(spec, cands)
        else:
            if sessions is None:
                sessions = _session_bars(ticker, group)
            vals = _day_based(spec, cands, res, sessions)
        if fan:
            for k in fan:
                cols[spec + ":" + k] = [(v[k] if isinstance(v, dict) else None) for v in vals]
        else:
            cols[spec] = vals
    return {"n": len(cands), "cols": cols, "marks": marks, "vlines": vlines, "rects": rects, "meta": meta}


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
    v = _run("cmf:2b", [b1, b1, b1, b1, b1, b2, b2, bad, bad, bad])
    chk("CMF: valid bars only, index-aged window, min(N,5) valid needed", v[0] is None and v[1] == 0.5 and v[5] == 0.0 and v[6] == -0.5 and v[7] is None, str(v))
    v = _run("cmffine:2b", [{"mfv": 1, "lit": 2}, {"mfv": None, "lit": None}, {"mfv": -1, "lit": 2}])
    chk("CMF fine: rolls over ALL candles (a minute-less candle = 0 flow), Σmfv/Σlit", v == [None, 0.5, -0.5], str(v))
    # swing family, fixed 10%: wicks rise 100->110->121, then fall to 108 (a >10% drop from 121 confirms the HIGH at bar 2 on bar 3), then rise to 130 (a >10% rise from 108 confirms the LOW at bar 3 on bar 5)
    hs = [100, 110, 121, 108, 112, 130]; ls = [99, 109, 120, 107, 111, 129]; cs_ = [100, 110, 121, 108, 112, 130]
    piv = _swing_pivots(hs, ls, 0.10)
    chk("swing pivots: bootstrap low@0 (99, conf 1: 110 >= 99*1.1), high@2 (121, conf 3), low@3 (107, conf 5)", [(v["i"], v["px"], v["hi"], v["conf"]) for v in piv] == [(0, 99, False, 1), (2, 121, True, 3), (3, 107, False, 5)], str(piv))
    sw = _swing_lines(hs, ls, 0.10)
    chk("levels held from each pivot's CONFIRMATION bar: ph null before 3 then 121; pl 99 from bar 1, 107 from bar 5", sw["ph"][2] is None and sw["ph"][3] == 121 and sw["ph"][5] == 121 and sw["pl"][0] is None and sw["pl"][1] == 99 and sw["pl"][4] == 99 and sw["pl"][5] == 107)
    sig = _swing_break(hs, ls, cs_, 0.10)
    chk("swing break: +1 once the CLOSE exceeds the latest confirmed swing high (bar 5: 130 > 121)", sig[4] == -1 and sig[5] == 1, str(sig))
    r = _swing_family("swbreak", [10], [{"h": h, "l": l, "c": c} for h, l, c in zip(hs, ls, cs_)])
    chk("swbreak family: one ▲ mark at bar 5, one OPEN trade rect from bar 5", [(m["t"], m["dir"]) for m in r["marks"]] == [(5, "up")] and len(r["rects"]) == 1 and r["rects"][0]["a"] == 5 and r["rects"][0]["open"] is True)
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
    sessions = [{"date": f"2026-01-{d:02d}", "di": i, "c": float(i + 1), "o": None, "h": None, "l": None} for i, d in enumerate([5, 6, 7, 8, 9, 12, 13, 14, 15, 16])]
    v = _day_based("sma:5d", [{"di": 4, "date": "2026-01-09"}, {"di": 9, "date": "2026-01-16"}], "1W", sessions)
    chk("1W candle carries the 5-session SMA as of its LAST session", v == [3.0, 8.0], str(v))
    def ms(day, hh, mm): return int(dt.datetime(2026, 1, day, hh, mm, tzinfo=dt.timezone(dt.timedelta(hours=-5))).timestamp() * 1000)
    intra = [{"t": ms(16, 9, 30), "o": 20, "h": 21, "l": 19, "c": 20}, {"t": ms(16, 9, 35), "o": 20, "h": 30, "l": 19, "c": 30}]
    v = _day_based("sma:5d", intra, "5m", sessions);      chk("5m: SMA(5d) = 4 completed sessions + the day's partial close, per candle", v == [10.0, 12.0], str(v))
    v = _day_based("atr:2d", intra, "5m", [dict(s, o=s["c"], h=s["c"] + 1, l=s["c"] - 1) for s in sessions])
    chk("5m: ATR(2d) partial day uses the RUNNING high/low, prev close = last completed session", v == [7.0, 11.5], str(v))
    v = _day_based("ema:2d", intra, "5m", sessions);      chk("intraday day-based never sees the day's final close", all(x is not None for x in v) and v[0] != v[1])
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
