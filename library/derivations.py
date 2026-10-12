"""Server-side DERIVATIONS: values COMPUTED from the raw dataset, never stored raw.

The architecture ([[server-computes-client-renders]]): raw Polygon facts live in dataset.bin;
every derived quantity is computed HERE, on the server, cached and VERSIONED to the raw
dataset's mtime so it self-invalidates when the raw data changes; the browser consumes the
result and derives nothing itself. This module is the single source of truth for each
derivation — no browser copy, no drift.

Each metric is ported to match the JS `METRICS.<name>` semantics OP-FOR-OP on identical inputs
(real units, same window bounds, same guards, same summation order) so the parity harness
(viz/parity.js, /?parity=1) confirms bit-identical agreement with the code it replaces.
"""

import datetime as _dt
import math

import numpy as np

import candles as _c
import dataset_query as dq

_cache = {}          # (name, kind, floor, i, w, mtime) -> {ticker: value|None}
_bench_cache = {}    # (ticker, mtime) -> unmasked full-axis px for a benchmark (SPY/RSP), computed once

# Server-reported COMPUTE PROGRESS. A slow derivation writes (done, total) here keyed by a client-
# supplied job id as it loops; the concurrent /progress endpoint (serve.py, ThreadingHTTPServer) serves
# it so the browser fills a REAL progress bar — never a faked fraction — while a cold compute runs.
# Cleared when the compute finishes. Single-key dict writes are safe enough under CPython threading.
_PROGRESS = {}
class JobCancelled(Exception):
    """Raised INSIDE a computation when its job was cancelled (a newer client state superseded it).
    Every slow loop already reports through _prog, so the check lives there ONCE and every
    progress-reporting computation becomes cancellable for free — no per-loop plumbing."""


def cancel_job(job):
    if job:
        now = _time.time()
        for j, t in list(_CANCELLED.items()):      # hygiene on every cancel: entries whose job never showed up expire (a cancel racing a compute that already finished, or a client gone away) — the set must never hold grudges against reused ids
            if now - t > 60:
                _CANCELLED.pop(j, None)
        _CANCELLED[job] = now
        _PROGRESS.pop(job, None)


_CANCELLED = {}                                    # job -> cancel time (TTL 60s, purged in cancel_job)
import time as _time


def _prog(job, done, total):
    if job:
        if job in _CANCELLED:
            _CANCELLED.pop(job, None)              # one-shot: the raise consumes the cancellation
            raise JobCancelled(job)
        _PROGRESS[job] = (int(done), int(total), None)


def note(job, done, total, at=None):
    """Progress that stops nothing (2026-10-11): a computation shared by several jobs - a strategy's run - reports to the job that
    asked, which may have gone; `at` the moment it has reached (nanoseconds)."""
    if job:
        _PROGRESS[job] = (int(done), int(total), at)


def current():
    """The job bound to this thread (bind), or None."""
    return getattr(_TL, "job", None)


def _progdone(job):
    if job:
        _PROGRESS.pop(job, None)
        _CANCELLED.pop(job, None)                  # a job that finished before its cancel landed must not poison a reused id
    if getattr(_TL, "job", None) == job:
        _TL.job = None


import threading as _threading
_TL = _threading.local()                           # THE ROUTE'S JOB, BOUND TO ITS THREAD (2026-09-26): bind(job) at the route, tick(done, total) anywhere below it -
                                                   # an indicator walk, a stop walk, the backtest's day loop - reports and is cancellable with no plumbing through the calls


def bind(job):
    _TL.job = job


def tick(done, total):
    """A checkpoint inside any long loop: progress for the bar, and the raise when the bound job was cancelled. Nothing bound = nothing."""
    _prog(getattr(_TL, "job", None), done, total)
def get_progress(job):
    p = _PROGRESS.get(job)
    return {"done": p[0], "total": p[1], "at": None if p[2] is None else p[2] // 1_000_000} if p else None   # at: epoch ms, the browser's clock


def _real_full(ds, m, mask, field):
    """One record's field on the full date axis in REAL units (px = $, vol = millions of shares),
    NaN outside [first,last] and outside the universe on each day — identical to what the browser
    decoder yields for a slice, so a derivation here matches the JS arithmetic bit-for-bit. The dataset's one read (dq.series)."""
    arr = np.full(len(ds["dates"]), np.nan)
    arr[m["first"]:m["last"] + 1] = np.where(mask, dq.series(ds, m, field), np.nan)
    return arr


# --- metric providers: (ds, record, membership-mask, cursor i, window w) -> value|None ---------
# Each mirrors the JS METRICS.<name>.fn exactly.

def _m_return(ds, m, mask, i, w):
    """px[i]/px[i-w]-1, only if i-w>=0, no data gap anywhere in [i-w,i], and px[i-w]>0."""
    px = _real_full(ds, m, mask, "px")
    if i - w < 0:
        return None
    if np.isnan(px[i - w:i + 1]).any() or px[i - w] <= 0:   # no gap in window (== JS nullBefore[i] < i-w) + endpoints present
        return None
    return px[i] / px[i - w] - 1.0


def _m_marketcap(ds, m, mask, i, w):                        # winFree: px[i] != null ? shares*px[i] : null
    px = _real_full(ds, m, mask, "px")
    if np.isnan(px[i]):
        return None
    sh = m.get("shares")
    if not sh:                                              # UNKNOWN share count (a delisted name, no reference record) -> null, never a real 0.0 (the tile drops as unknown, the count is reported)
        return None
    ip = m.get("issuer_primary")
    if ip and ip != m["t"]:                                 # a sibling CLASS of a multi-class issuer: the PRIMARY listing carries the company's cap on the days it trades (one tile per company, no double count); on days the primary has no price (a renamed issuer's old ticker) this listing carries it
        pm = ds["by_t"].get(ip)
        if pm is not None and dq.value(ds, pm, "px", i) is not None:   # the primary's RAW close at i exists (membership masks don't matter: the question is whether it trades)
            return None
    return float(sh * px[i])


def _m_price(ds, m, mask, i, w):                           # winFree: px[i]
    px = _real_full(ds, m, mask, "px")
    return None if np.isnan(px[i]) else float(px[i])


def _m_dollarvol(ds, m, mask, i, w):
    """Σ vol[j]·px[j] over j in [max(0,i-w+1), i] where both present ($ millions). Sequential
    ascending sum to match the JS loop's float order exactly. None if no valid day."""
    px = _real_full(ds, m, mask, "px")
    vol = _real_full(ds, m, mask, "vol")
    s = 0.0
    any_ = False
    for j in range(max(0, i - w + 1), i + 1):
        if not np.isnan(vol[j]) and not np.isnan(px[j]):
            s += vol[j] * px[j]
            any_ = True
    return s if any_ else None


def _mfm_full(ds, m, mask):
    """Money-flow multiplier per bar: ((c-l)-(h-c))/(h-l), NaN where h<=l or any of h/l/c missing
    (c = close = px). THE single server-side source for mfm — replaces the browser's 3 copies."""
    h = _real_full(ds, m, mask, "h")
    lo = _real_full(ds, m, mask, "l")
    c = _real_full(ds, m, mask, "px")
    ok = (~np.isnan(h)) & (~np.isnan(lo)) & (~np.isnan(c)) & (h > lo)
    with np.errstate(invalid="ignore"):
        return np.where(ok, ((c - lo) - (h - c)) / (h - lo), np.nan)


def _m_cmf(ds, m, mask, i, w):
    """Chaikin money flow: Σ(mfm·vol)/Σ(vol) over [max(0,i-w+1),i] where mfm & vol present.
    None if Σvol <= 0. Sequential sums to match the JS float order."""
    mfm = _mfm_full(ds, m, mask)
    vol = _real_full(ds, m, mask, "vol")
    mfv = 0.0
    v = 0.0
    for j in range(max(0, i - w + 1), i + 1):
        if not np.isnan(mfm[j]) and not np.isnan(vol[j]):
            mfv += mfm[j] * vol[j]
            v += vol[j]
    return (mfv / v) if v > 0 else None


def _m_netflow(ds, m, mask, i, w):
    """Net dollar flow (A/D in $ millions): Σ(mfm·vol·px) over [max(0,i-w+1),i] where all present.
    None if no valid day. Sequential sums to match the JS float order."""
    mfm = _mfm_full(ds, m, mask)
    vol = _real_full(ds, m, mask, "vol")
    px = _real_full(ds, m, mask, "px")
    s = 0.0
    any_ = False
    for j in range(max(0, i - w + 1), i + 1):
        if not np.isnan(mfm[j]) and not np.isnan(vol[j]) and not np.isnan(px[j]):
            s += mfm[j] * vol[j] * px[j]
            any_ = True
    return s if any_ else None


def _bench_px(ds, ticker):
    """Unmasked full-axis px for a benchmark (SPY/RSP), computed once per dataset. Benchmarks are
    raw facts, never universe-masked — a name is measured AGAINST the full index series."""
    key = (ticker, ds["mtime"])
    if key in _bench_cache:
        return _bench_cache[key]
    arr = None
    m = ds["by_t"].get(dq.holder_of(ticker, ds))                # the benchmark is the security holding its ticker today (an edge: the code names it)
    if m is not None:
        w = m["last"] - m["first"] + 1
        arr = _real_full(ds, m, np.ones(w, dtype=bool), "px")
    _bench_cache[key] = arr
    return arr


def bench_ret(ticker, i, w):
    """A benchmark's plain window return px[i]/px[i-w]-1 over the map's window (i-w >= 0, px[i-w] > 0,
    px[i] present; else None) — the treemap legend's "SPY +x%" anchor, served beside the return metric
    (the browser used to divide two entries of its own SPY array here)."""
    ds = dq._load()
    px = _bench_px(ds, ticker)
    i = int(i); w = int(w)
    if px is None or i - w < 0 or i >= len(px):
        return None
    a, b = px[i - w], px[i]
    if np.isnan(a) or a <= 0 or np.isnan(b):
        return None
    return float(b / a - 1.0)


def bench_ret_live(rows, ticker):
    """The benchmark's live return last/prevClose-1 from the snapshot rows (None if the feed lacks it) —
    the legend's live anchor, the same arithmetic as the live `return` metric."""
    r = rows.get(ticker)
    if not r or not r[1] or r[1] <= 0:
        return None
    return float(r[0] / r[1] - 1.0)


def drawdowns(thresh=0.10):
    """SPY drawdown episodes (peak -> trough, where the decline reaches >= thresh) from the dataset's
    SPY close series. A DERIVATION, computed on the server — the browser only renders the timeline
    bands. Faithful port of the retired data.js builder's drawdowns(). Returns [{s, t, dep}] = peak date,
    trough date, trough depth (negative, 3dp). Cached to the dataset mtime."""
    ds = dq._load()
    key = ("drawdowns", float(thresh), ds["mtime"])
    if key in _cache:
        return _cache[key]
    dates = ds["dates"]
    spy = _bench_px(ds, "SPY")
    eps = []
    if spy is not None:
        cmax = None
        in_ep = False
        last_peak = 0                                             # index of the running peak (matches pandas cummax over the dropna'd series)
        start = 0
        trough = 0.0
        trough_i = 0
        for i in range(len(spy)):
            v = spy[i]
            if v is None or (isinstance(v, float) and math.isnan(v)) or v <= 0:
                continue                                          # dropna: only real closes participate, exactly like the pipeline
            if cmax is None or v > cmax:
                cmax = v
            d = v / cmax - 1.0
            if d >= -1e-9:                                        # at/above the running peak: close any qualifying episode
                last_peak = i
                if in_ep and trough <= -thresh:
                    eps.append((start, trough_i, trough))
                in_ep = False
            else:
                if not in_ep:
                    in_ep, start, trough, trough_i = True, last_peak, d, i
                elif d < trough:
                    trough, trough_i = d, i
        if in_ep and trough <= -thresh:
            eps.append((start, trough_i, trough))
    out = [{"s": dates[a], "t": dates[b], "dep": round(float(c), 3)} for a, b, c in eps]
    _cache[key] = out
    return out


def _rswin(px, i, w):
    """Simple window return px[i]/px[i-w]-1 — endpoints only, NO gap guard (matches the JS
    `_rsWinRet`, which the RS metrics use, distinct from the stricter `return` metric)."""
    if i - w >= 0 and not np.isnan(px[i]) and px[i - w] > 0:
        return px[i] / px[i - w] - 1.0
    return None


def _m_rsrsp(ds, m, mask, i, w):
    """RS vs RSP: (1+stockRet)/(1+RSP_ret)-1, geometric window ratio vs the equal-weight S&P ETF."""
    rsp = _bench_px(ds, "RSP")
    if rsp is None:
        return None
    px = _real_full(ds, m, mask, "px")
    rs2 = _rswin(px, i, w)
    rb = _rswin(rsp, i, w)
    if rs2 is not None and rb is not None and rb > -1:
        return (1 + rs2) / (1 + rb) - 1.0
    return None


def _m_rsdown(ds, m, mask, i, w):
    """Mean EXCESS return (stock − SPY) on the window's SPY-down days (SPY day-return <= -0.5%),
    over j in [max(1,i-w+1), i]. None unless >= 3 such days. Measures refusal to fall with the
    market (low-beta caveat noted in the JS)."""
    spy = _bench_px(ds, "SPY")
    if spy is None:
        return None
    px = _real_full(ds, m, mask, "px")
    s = 0.0
    n = 0
    for j in range(max(1, i - w + 1), i + 1):
        sp0, sp1, p0, p1 = spy[j - 1], spy[j], px[j - 1], px[j]
        if np.isnan(sp0) or np.isnan(sp1) or np.isnan(p0) or np.isnan(p1) or sp0 <= 0 or p0 <= 0:
            continue
        sr = sp1 / sp0 - 1
        if sr <= -0.005:
            s += (p1 / p0 - 1) - sr
            n += 1
    return (s / n) if n >= 3 else None


def _m_rsup(ds, m, mask, i, w):
    """Mean EXCESS return (stock − SPY) on the window's SPY-UP days (SPY day-return >= +0.5%) —
    rsdown's twin and the beta untangler: strong on red days AND not weak here = accumulation;
    strong-red + weak-up = just low beta. None unless >= 3 such days."""
    spy = _bench_px(ds, "SPY")
    if spy is None:
        return None
    px = _real_full(ds, m, mask, "px")
    s = 0.0
    n = 0
    for j in range(max(1, i - w + 1), i + 1):
        sp0, sp1, p0, p1 = spy[j - 1], spy[j], px[j - 1], px[j]
        if np.isnan(sp0) or np.isnan(sp1) or np.isnan(p0) or np.isnan(p1) or sp0 <= 0 or p0 <= 0:
            continue
        sr = sp1 / sp0 - 1
        if sr >= 0.005:
            s += (p1 / p0 - 1) - sr
            n += 1
    return (s / n) if n >= 3 else None


def _spy_day_pairs(ds, m, mask, i, w):
    """The window's (SPY day-return, stock day-return) pairs where BOTH sides have consecutive
    prices — the one shared sample for beta and own-news vol, so their variance decomposition
    is exact on it. -> (x, y) arrays, or (None, None) with no SPY."""
    spy = _bench_px(ds, "SPY")
    if spy is None:
        return None, None
    px = _real_full(ds, m, mask, "px")
    xs = []
    ys = []
    for j in range(max(1, i - w + 1), i + 1):
        sp0, sp1, p0, p1 = spy[j - 1], spy[j], px[j - 1], px[j]
        if np.isnan(sp0) or np.isnan(sp1) or np.isnan(p0) or np.isnan(p1) or sp0 <= 0 or p0 <= 0:
            continue
        xs.append(sp1 / sp0 - 1.0)
        ys.append(p1 / p0 - 1.0)
    return np.asarray(xs), np.asarray(ys)


def _m_beta(ds, m, mask, i, w):
    """Beta vs SPY over the window (a, i]: OLS slope of the stock's daily returns on SPY's
    (covariance ÷ SPY variance) over day-pairs where both sides have consecutive prices.
    THE control variable for the flip reads: where a lens's map matches the beta map, the
    lens was beta. None unless >= 10 pairs (too gappy to regress = unknown, never zero)."""
    x, y = _spy_day_pairs(ds, m, mask, i, w)
    if x is None or len(x) < 10:
        return None
    vx = float(((x - x.mean()) ** 2).sum())
    if vx <= 0:
        return None
    return float(((x - x.mean()) * (y - y.mean())).sum() / vx)


def _m_ownvol(ds, m, mask, i, w):
    """OWN-NEWS volatility: the part of a name's daily movement NOT imported from the market —
    the std of the beta-regression residuals over the window, per day. On the shared sample this
    is EXACTLY total² = (beta·SPYvol)² + own² rearranged, computed as residuals so the root
    never goes negative. The DIVERSIFIABLE part of risk: own-news averages out across a basket;
    the beta part never does. None unless >= 10 pairs."""
    x, y = _spy_day_pairs(ds, m, mask, i, w)
    if x is None or len(x) < 10:
        return None
    vx = float(((x - x.mean()) ** 2).mean())
    vy = float(((y - y.mean()) ** 2).mean())
    if vx <= 0:
        return float(np.sqrt(vy))                              # SPY flat in the window: nothing imported — all own
    b = float(((x - x.mean()) * (y - y.mean())).mean() / vx)
    return float(np.sqrt(max(0.0, vy - b * b * vx)))


def _m_volregime(ds, m, mask, i, w):
    """PAT-2's trigger verbatim as a metric: realized vol (std of daily returns) of the last 21
    sessions ÷ of the last 252, both ending at i. FIXED periods — the window select has no
    effect (winFree); >= 2x = the confirmed break zone (−19..−33 bp/day for weeks, then the
    hangover). None unless >= 15 short / >= 126 long valid returns."""
    px = _real_full(ds, m, mask, "px")

    def _rets(n):
        rs = []
        for j in range(max(1, i - n + 1), i + 1):
            p0, p1 = px[j - 1], px[j]
            if np.isnan(p0) or np.isnan(p1) or p0 <= 0:
                continue
            rs.append(p1 / p0 - 1.0)
        return rs

    s = _rets(21)
    l = _rets(252)
    if len(s) < 15 or len(l) < 126:
        return None
    sd_l = float(np.std(np.asarray(l)))
    if sd_l <= 0:
        return None
    return float(np.std(np.asarray(s))) / sd_l


def _m_mom121(ds, m, mask, i, w):
    """12-1 momentum: px[i-21] ÷ px[i-252] − 1 — the year's move EXCLUDING the last month (the
    classic separation of momentum from short-term reversal). Fixed periods (winFree); None
    when either endpoint is missing."""
    px = _real_full(ds, m, mask, "px")
    if i - 252 < 0:
        return None
    p0, p1 = px[i - 252], px[i - 21]
    if np.isnan(p0) or np.isnan(p1) or p0 <= 0:
        return None
    return float(p1 / p0 - 1.0)


def _m_vwapdist(ds, m, mask, i, w):
    """Price vs the WINDOW's VWAP: px[i] ÷ (Σ vol·vw ÷ Σ vol over (a, i]) − 1 — how far the name
    trades from where the window's volume actually changed hands (the extension-into-vacuum lens,
    PAT-L1: breakouts into thin volume FADE). None unless the window has >= max(5, w//4)
    volume-weighted days."""
    px = _real_full(ds, m, mask, "px")
    vol = _real_full(ds, m, mask, "vol")
    vw = _real_full(ds, m, mask, "vw")
    if np.isnan(px[i]) or px[i] <= 0:
        return None
    sv = 0.0
    sd = 0.0
    n = 0
    for j in range(max(0, i - w + 1), i + 1):
        v, p = vol[j], vw[j]
        if np.isnan(v) or np.isnan(p) or v <= 0 or p <= 0:
            continue
        sv += v * p
        sd += v
        n += 1
    if sd <= 0 or n < max(5, w // 4):
        return None
    return float(px[i] / (sv / sd) - 1.0)


def _m_pocdist(ds, m, mask, i, w):
    """Distance from the POINT OF CONTROL, volatility-scaled: build the
    window's volume-at-price profile from daily (vw, $ volume) in 2.5% log bins — the pattern
    mine's vap.py conventions — take the heaviest bin's center as the node (the point of
    control: the price where the window's money actually traded), and serve
    log(px / node) / (daily-return vol over the same window): how many of its OWN typical
    daily moves the price sits from control. Positive = above control. Minimums are the
    MATHEMATICAL floor only — >= 3 profiled days, >= 3 returns, vol > 0 — not a statistical
    taste: a 1-week window serves its coarse 5-point answer rather than refusing (the
    2026-08-28 call, asked twice; the coarseness is judged on the instrument)."""
    px = _real_full(ds, m, mask, "px")
    vol = _real_full(ds, m, mask, "vol")
    vw = _real_full(ds, m, mask, "vw")
    if np.isnan(px[i]) or px[i] <= 0:
        return None
    BIN = np.log(1.025)
    bins = {}
    n = 0
    for j in range(max(0, i - w + 1), i + 1):
        v, p = vol[j], vw[j]
        if np.isnan(v) or np.isnan(p) or v <= 0 or p <= 0:
            continue
        b = int(np.floor(np.log(p) / BIN))
        bins[b] = bins.get(b, 0.0) + v * p
        n += 1
    if n < 3 or not bins:
        return None
    node = float(np.exp((max(bins.items(), key=lambda kv: kv[1])[0] + 0.5) * BIN))
    rets = []
    for j in range(max(1, i - w + 1), i + 1):
        p0, p1 = px[j - 1], px[j]
        if np.isnan(p0) or np.isnan(p1) or p0 <= 0:
            continue
        rets.append(p1 / p0 - 1.0)
    if len(rets) < 3:
        return None
    sd = float(np.std(np.asarray(rets)))
    if sd <= 0:
        return None
    return float(np.log(px[i] / node) / sd)


def _m_pocpct(ds, m, mask, i, w):
    """Distance from the point of control in RAW PERCENT (log points): the same node as
    _m_pocdist, WITHOUT the vol divisor — dollars of dislocation, not personal units. The
    2026-08-29 question; the strategy comparison answered it: the sigma scaling was right
    for the LENS (cross-sectional comparability) and wrong for the SELECTION (the weekly
    below-control book at bottom-5%: 26.2%/yr vs 19.5%). Both are served; each does its job."""
    px = _real_full(ds, m, mask, "px")
    vol = _real_full(ds, m, mask, "vol")
    vw = _real_full(ds, m, mask, "vw")
    if np.isnan(px[i]) or px[i] <= 0:
        return None
    BIN = np.log(1.025)
    bins = {}
    n = 0
    for j in range(max(0, i - w + 1), i + 1):
        v, p = vol[j], vw[j]
        if np.isnan(v) or np.isnan(p) or v <= 0 or p <= 0:
            continue
        b = int(np.floor(np.log(p) / BIN))
        bins[b] = bins.get(b, 0.0) + v * p
        n += 1
    if n < 3 or not bins:
        return None
    node = float(np.exp((max(bins.items(), key=lambda kv: kv[1])[0] + 0.5) * BIN))
    return float(np.log(px[i] / node))


def _pe(ds, kind, floor, i, w, job=None):
    """P/E — the first CROSS-SECTIONAL derivation. Per name: value = px[i]/eps (eps>0 & px present);
    color = log2(pe ÷ that day's SECTOR-median P/E). Sector medians need >= 5 positive-P/E members
    (px>0), and the median is the element at index len//2 of the sorted list (matches JS `a[len>>1]`).
    Returns {ticker: {"v": value, "c": color}} (or None where value is undefined)."""
    rows = []                                                  # (record, eps, px[i])
    by_sector = {}
    for m in ds["recs"]:
        mask = dq.umask(ds, m, kind, floor)
        if not mask.any():
            continue
        pxi = _real_full(ds, m, mask, "px")[i]
        eps = m.get("eps")
        rows.append((m, eps, pxi))
        if eps is not None and eps > 0 and not np.isnan(pxi) and pxi > 0:   # median pool: eps>0 AND price>0
            by_sector.setdefault(m["sector"], []).append(pxi / eps)
    med = {}
    for sec, arr in by_sector.items():
        if len(arr) >= 5:
            a = sorted(arr)
            med[sec] = a[len(a) // 2]
    out = {}
    for m, eps, pxi in rows:
        if eps is not None and eps > 0 and not np.isnan(pxi):
            v = pxi / eps
            sm = med.get(m["sector"])
            c = math.log2(v / sm) if (sm is not None and sm > 0) else None
            out[m["t"]] = {"v": v, "c": c}
        else:
            out[m["t"]] = None
    return out


_LENS_LOOK, _PAIR_CUT, _CLU_MIN_OVERLAP, _LENS_MIN_PEERS = 126, 0.38, 30, 3


def _ego_setup(ds, kind, floor, i, look=None):
    """The crowd/correlation CORE shared by rscrowd and ego_neighbors (one implementation, no drift):
    the in-universe records, their ego-window (`look` sessions ending at i-1; default _LENS_LOOK=126)
    daily returns R, validity, and the per-day sum/count over all names (for the leave-self-out
    market). None if the window underflows. `look` is the conjured CROWD WINDOW (the 2026-08-29
    ruling: no fixed 6-month crowd definition — 126 is only the dropdown's default)."""
    N = len(ds["dates"])
    hi = min(N - 1, i) - 1
    lo = hi - (int(look) if look else _LENS_LOOK) + 1
    if lo < 1:
        return None
    recs, pxs = [], []
    for m in ds["recs"]:
        mask = dq.umask(ds, m, kind, floor)
        if mask.any():
            recs.append(m)
            pxs.append(_real_full(ds, m, mask, "px"))
    if not recs:
        return None
    PX = np.array(pxs)
    a, b = PX[:, lo - 1:hi], PX[:, lo:hi + 1]                  # px[j-1], px[j] for j in [lo,hi]
    with np.errstate(invalid="ignore"):
        R = np.where((a > 0) & (b > 0), b / a - 1.0, np.nan)
    validR = ~np.isnan(R)
    return {"recs": recs, "PX": PX, "R": R, "validR": validR,
            "S": np.where(validR, R, 0.0).sum(axis=0), "Cnt": validR.sum(axis=0), "hi": hi, "lo": lo}


def _focal_corr(eg, ti):
    """Correlation of focal ti's market-residualized (leave-self-out) returns vs every candidate over
    the ego window, aligned to eg['recs']; also the per-pair overlap count n. corr[ti] is self (ignore)."""
    R, validR, S, Cnt = eg["R"], eg["validR"], eg["S"], eg["Cnt"]
    den = Cnt - validR[ti].astype(np.int64)
    with np.errstate(invalid="ignore"):
        mkt = np.where(den > 0, (S - np.where(validR[ti], R[ti], 0.0)) / den, 0.0)
    rself = np.where(validR[ti], R[ti] - mkt, np.nan)
    Y = np.where(validR, R - mkt[None, :], np.nan)             # candidate residuals y = rc - mkt_t
    ov = (~np.isnan(rself))[None, :] & (~np.isnan(Y))
    n = ov.sum(axis=1).astype(np.float64)
    x = np.where(ov, rself[None, :], 0.0)
    y = np.where(ov, Y, 0.0)
    sx, sy = x.sum(axis=1), y.sum(axis=1)
    sxx, syy, sxy = (x * x).sum(axis=1), (y * y).sum(axis=1), (x * y).sum(axis=1)
    cov, vx, vy = n * sxy - sx * sy, n * sxx - sx * sx, n * syy - sy * sy
    with np.errstate(invalid="ignore", divide="ignore"):
        corr = np.where((vx > 1e-18) & (vy > 1e-18), cov / np.sqrt(vx * vy), 0.0)
    return corr, n


def ego_neighbors(kind, floor, ticker, i, look=None):
    """One focal name's neighbourhood at cursor i: peers with corr >= PAIR_CUT over >= CLU_MIN_OVERLAP
    shared sessions, sorted by corr desc — the exact set ÷pairwise / the ego treemap use. `look` = the
    map's conjured crowd window; the CHART's ÷pairwise lens keeps its own standing definition."""
    ds = dq._load()
    eg = _ego_setup(ds, kind, float(floor), int(i), look)
    if eg is None:
        return {"focus": ticker, "list": []}
    recs = eg["recs"]
    idx = next((k for k, m in enumerate(recs) if m["t"] == ticker), None)
    if idx is None or not eg["validR"][idx].any():
        return {"focus": ticker, "at": eg["hi"], "list": []}
    corr, n = _focal_corr(eg, idx)
    out = [{"t": recs[k]["t"], "c": float(corr[k])}
           for k in range(len(recs)) if k != idx and n[k] >= _CLU_MIN_OVERLAP and corr[k] >= _PAIR_CUT]
    out.sort(key=lambda x: -x["c"])
    return {"focus": ticker, "at": eg["hi"], "lo": eg["lo"], "list": out}


def _rscrowd(ds, kind, floor, i, w, job=None, cw=None):
    """RS vs crowd, via the shared ego engine. The crowd's window-w return is the corr-weighted mean of
    the focal's egoNeighbors' returns; rscrowd = (1+stockRet)/(1+crowdRet)-1. None unless >= LENS_MIN_PEERS.
    `cw` = the conjured crowd window (who the peers ARE); `w` = the return leg (the tiling/color window)."""
    eg = _ego_setup(ds, kind, floor, i, cw)
    recs = eg["recs"] if eg else []
    out = {m["t"]: None for m in recs}
    if eg is None:
        return out
    PX = eg["PX"]
    rswin = np.full(len(recs), np.nan)                         # window-w return per name (endpoints, px[i-w] > 0)
    if i - w >= 0:
        pi, piw = PX[:, i], PX[:, i - w]
        with np.errstate(invalid="ignore"):
            rswin = np.where((~np.isnan(pi)) & (piw > 0), pi / piw - 1.0, np.nan)
    for ti in range(len(recs)):
        if (ti & 63) == 0:
            _prog(job, ti, len(recs))                          # report the slow correlation loop to /progress
        if np.isnan(PX[ti, i]) or not eg["validR"][ti].any():  # JS skips focal names with no px at the cursor
            continue
        corr, n = _focal_corr(eg, ti)
        peers = (n >= _CLU_MIN_OVERLAP) & (corr >= _PAIR_CUT)
        peers[ti] = False                                      # candidates exclude self
        pk = np.where(peers)[0]
        if pk.size < _LENS_MIN_PEERS:
            continue
        pk = pk[np.argsort(-corr[pk])]                         # DESC corr, matching the JS nb.list float-sum order
        sw = sr = 0.0
        for k in pk:
            r = rswin[k]
            if not np.isnan(r):
                sw += corr[k]
                sr += corr[k] * r
        if sw <= 0:
            continue
        cr = sr / sw
        rt = rswin[ti]
        if not np.isnan(rt) and cr > -1:
            out[recs[ti]["t"]] = (1 + rt) / (1 + cr) - 1.0
    return out


# --- RANK / List panel general-path metrics (renderRankPanel), over the window (a, i], a=max(0,i-w),
# for every in-universe name. Ports the intricate JS — median-Amihud impact, the prior-250 rolling
# spike percentile, the loudest-day surge via effortSeries, red/green-day excess — OP-FOR-OP (drafted
# by parallel agents, parity-verified in viz/parity.js). The client sorts + displays (presentation).

def _rank_impact(px, o, vol, vw, a, i):
    """Median Amihud illiquidity over (a,i]: median |px/o-1|/(vw·vol) × 1e6, needs >= 3 samples."""
    imps = []
    for j in range(a + 1, i + 1):
        v, c = vol[j], px[j]
        if np.isnan(v) or v <= 0 or np.isnan(c):
            continue
        vwj = _c.vwap_of(vw[j], v, "illiquidity")
        oj = o[j]
        if (not np.isnan(oj)) and oj > 0 and vwj * v > 0:
            imps.append(abs(c / oj - 1.0) / (vwj * v))
    if len(imps) < 3:
        return None
    imps.sort()
    return imps[len(imps) // 2] * 1e6


def _rank_spike(px, vol, vw, a, i, w, dollar):
    """This window's per-day avg vs every same-length rolling window in the prior ~250 sessions
    (complete windows only): {pct: below/pool*100, ratio: x/median}. None if too little history."""
    dv = sv = 0.0
    nv = 0
    for t in range(a + 1, i + 1):
        v, c = vol[t], px[t]
        if np.isnan(v) or v <= 0 or np.isnan(c):
            continue
        vwt = _c.vwap_of(vw[t], v, "dollar volume")
        dv += vwt * v
        sv += v
        nv += 1
    if nv == 0:
        return None
    x = (dv / nv) if dollar else (sv / nv)
    t0 = max(0, a - 250 - w + 1)
    mm = a - t0 + 1
    if mm < w + 30:
        return None
    cs = [0.0] * (mm + 1)
    ck = [0] * (mm + 1)
    for t in range(t0, a + 1):
        v, c = vol[t], px[t]
        good = (not np.isnan(v)) and v > 0 and (not np.isnan(c))
        add = ((_c.vwap_of(vw[t], v, "dollar volume") * v) if dollar else v) if good else 0.0
        cs[t - t0 + 1] = cs[t - t0] + add
        ck[t - t0 + 1] = ck[t - t0] + (1 if good else 0)
    pool = []
    for e in range(w, mm + 1):
        if ck[e] - ck[e - w] == w:                             # only COMPLETE windows (every day traded)
            pool.append((cs[e] - cs[e - w]) / w)
    if len(pool) < 30:
        return None
    pool.sort()
    med = pool[len(pool) >> 1]
    below = sum(1 for y in pool if y <= x)
    return {"pct": below / len(pool) * 100.0, "ratio": (x / med) if med > 0 else None}


def _shift_val(sp):
    """The sortable dshift/vshift value: pct + min(ratio||0, 999)/1e5 (ratio breaks percentile ties)."""
    if sp is None:
        return None
    r = sp["ratio"] or 0.0
    return sp["pct"] + min(r, 999) / 1e5


def _effort_series(arr, a, b):
    """value ÷ median of the prior <=20 non-missing bars (needs >= 8 prior samples) — the chart's
    effort tint. Matches index.html effortSeries op-for-op. arr may hold NaN/None for missing."""
    out = [None] * len(arr)
    buf = []
    for t in range(0, b + 1):
        v = arr[t]
        if v is None or v != v:                                # None / NaN -> missing, never buffered
            continue
        if len(buf) >= 8 and t >= a:
            s = sorted(buf)
            med = s[len(s) // 2]
            if med > 0:
                out[t] = v / med
        buf.append(v)
        if len(buf) > 20:
            buf.pop(0)
    return out


def _peak_of(arr, a, i, dates):
    """Loudest single bar over (a,i] on the effort scale -> {r: peak ratio, d: 'MM-DD', v: raw value}."""
    eff = _effort_series(arr, a + 1, i)
    pk = pkt = None
    for t in range(a + 1, i + 1):
        e = eff[t]
        if e is not None and (pk is None or e > pk):           # strict > -> earliest bar wins ties
            pk = e
            pkt = t
    if pk is None:
        return None
    return {"r": float(pk), "d": dates[pkt][5:], "v": float(arr[pkt])}


def _rank_rsred(px, spy, a, i):
    """Mean stock-minus-SPY excess on the window's SPY-down days (rsred) and SPY-up days (rsup),
    each defined only with >= 3 such days. |SPY day-return| < 0.5% is a dead band (neither bucket)."""
    dnS = upS = 0.0
    dnN = upN = 0
    for j in range(a + 1, i + 1):
        sp0, sp1, p0, p1 = spy[j - 1], spy[j], px[j - 1], px[j]
        if np.isnan(sp0) or np.isnan(sp1) or np.isnan(p0) or np.isnan(p1) or sp0 <= 0 or p0 <= 0:
            continue
        sr = sp1 / sp0 - 1.0
        ex = (p1 / p0 - 1.0) - sr
        if sr <= -0.005:
            dnS += ex
            dnN += 1
        elif sr >= 0.005:
            upS += ex
            upN += 1
    return ((dnS / dnN) if dnN >= 3 else None), ((upS / upN) if upN >= 3 else None)


def _pool(ds, kind, floor, names=None):
    """The List's member pool as (record, per-window mask) pairs: a universe (kind/floor, masked by
    umask — the same membership the /universe slice serves) or an explicit `names` set (the watchlist:
    the name's own full raw series, unmasked). Built up front so /progress has a real total. names=None
    = the universe; names=[] = an explicit EMPTY list (an empty watchlist) -> an empty pool, never the universe."""
    want = set(names) if names is not None else None
    pool = []
    for m in ds["recs"]:
        if want is not None:
            if m["t"] not in want:
                continue
            mask = np.ones(m["last"] - m["first"] + 1, dtype=bool)
        else:
            mask = dq.umask(ds, m, kind, floor)
            if not mask.any():
                continue
        pool.append((m, mask))
    return pool


def _red_days(spy, a, i):
    """The window's SPY-down days (day return <= -0.5%) — the RS·red-days gate's count. Line for line
    the browser's old count: spy[t-1] > 0, spy[t] present, spy[t]/spy[t-1]-1 <= -0.005."""
    if spy is None:
        return 0
    red = 0
    for t in range(a + 1, i + 1):
        if spy[t - 1] > 0 and (not np.isnan(spy[t])) and spy[t] / spy[t - 1] - 1.0 <= -0.005:
            red += 1
    return red


def _rankrows(ds, kind, floor, i, w, names=None, job=None):
    """The rank/List panel's general per-name row (window (a,i], a=max(0,i-w)). Over a universe
    (kind/floor) by default, or over an explicit `names` set (the watchlist) served unmasked from the
    complete dataset. Returns {ticker: {ret,dvol,vol,impact,depth,cmf,rsred,rsup,dshift,vshift,dsurge,vsurge}}."""
    a = max(0, i - w)
    dates = ds["dates"]
    spy = _bench_px(ds, "SPY")
    out = {}
    pool = _pool(ds, kind, floor, names)
    N = len(pool)
    for k in range(N):
        if (k & 31) == 0:
            _prog(job, k, N)
        m, mask = pool[k]
        px = _real_full(ds, m, mask, "px")
        if np.isnan(px[a]) or np.isnan(px[i]) or px[a] <= 0:   # rank caller guard: px[a],px[i] present, px[a]>0
            continue
        o = _real_full(ds, m, mask, "o")
        h = _real_full(ds, m, mask, "h")
        lo = _real_full(ds, m, mask, "l")
        vol = _real_full(ds, m, mask, "vol")
        vw = _real_full(ds, m, mask, "vw")
        dv = sv = mfS = mfV = 0.0
        nv = 0
        for t in range(a + 1, i + 1):                          # window sums: $vol, share vol, CMF (Σmfm·vol / Σvol)
            v, c = vol[t], px[t]
            if np.isnan(v) or v <= 0 or np.isnan(c):
                continue
            vwt = _c.vwap_of(vw[t], v, "window sums")
            dv += vwt * v
            sv += v
            nv += 1
            hh, ll = h[t], lo[t]
            if (not np.isnan(hh)) and (not np.isnan(ll)) and hh > ll:
                mfS += (((c - ll) - (hh - c)) / (hh - ll)) * v
                mfV += v
        if nv == 0:
            continue
        impact = _rank_impact(px, o, vol, vw, a, i)
        rsred, rsup = _rank_rsred(px, spy, a, i) if spy is not None else (None, None)
        dsp = _rank_spike(px, vol, vw, a, i, w, True)          # each spike computed once -> composite + raw ratio
        vsp = _rank_spike(px, vol, vw, a, i, w, False)
        mult = np.where(~np.isnan(vw), vw, np.where(~np.isnan(px), px, 0.0))
        dvolser = np.where(~np.isnan(vol), vol * mult, np.nan)  # $-volume series for dsurge
        out[m["t"]] = {
            "ret": float(px[i] / px[a] - 1.0),
            "dvol": dv / nv,
            "vol": sv / nv,
            "impact": impact,
            "depth": (1.0 / impact) if (impact is not None and impact > 0) else None,
            "cmf": (mfS / mfV) if mfV > 0 else None,
            "rsred": rsred,
            "rsup": rsup,
            "dshift": _shift_val(dsp), "dshR": (dsp["ratio"] if dsp else None),
            "vshift": _shift_val(vsp), "vshR": (vsp["ratio"] if vsp else None),
            "dsurge": _peak_of(dvolser, a, i, dates),
            "vsurge": _peak_of(vol, a, i, dates),
        }
    return out


def _m_dvspike(ds, m, mask, i, w):
    """The treemap-size form of the List's "$vol spike (loudest day)": the window's loudest single
    day's DOLLAR volume vs the name's own prior-20-day median — the SAME _peak_of/_effort_series
    the rank rows use (ONE definition; the screen and its green variant are untouched). Value =
    the peak ratio (1.0 = an ordinary loudest day, 2x+ = what brightens chart bars)."""
    px = _real_full(ds, m, mask, "px")
    vol = _real_full(ds, m, mask, "vol")
    vw = _real_full(ds, m, mask, "vw")
    mult = np.where(~np.isnan(vw), vw, np.where(~np.isnan(px), px, 0.0))
    dvolser = np.where(~np.isnan(vol), vol * mult, np.nan)
    a = max(0, i - w)
    sp = _peak_of(dvolser, a, i, ds["dates"])
    return sp["r"] if sp else None


_METRICS = {                                                   # per-name: fn(ds, record, mask, i, w) -> value
    "return": _m_return,
    "dvspike": _m_dvspike,
    "marketcap": _m_marketcap,
    "price": _m_price,
    "dollarvol": _m_dollarvol,
    "cmf": _m_cmf,
    "netflow": _m_netflow,
    "rsdown": _m_rsdown,
    "rsup": _m_rsup,
    "beta": _m_beta,
    "ownvol": _m_ownvol,
    "volregime": _m_volregime,
    "mom121": _m_mom121,
    "vwapdist": _m_vwapdist,
    "pocdist": _m_pocdist,
    "pocpct": _m_pocpct,
    "rsrsp": _m_rsrsp,
}                                                              # NOT here: "cmw" (co-move weight) — it is not a per-name derivation of the universe but the ego frame's per-member share (ego_neighbors -> list[].c, served by /ego); the treemap sizes ego tiles from that frame directly

_align_cache = {}
_ALIGN_STEP = 1


def _align_matrix(ds, kind, floor, wmax, job=None):
    """The whole [name, day] spectrum-alignment matrix for the ladder with max period wmax:
    the fraction of the ladder's C(n,2) EMA pairs with the faster STRICTLY above the slower,
    ladder = indicators.spectrum_periods(wmax). Vectorized over names but MIRRORING
    indicators.ALIGN op-for-op (SMA seed over the first p bars, null bars carry, NaN until
    EVERY EMA is seeded — unknown is never zero); the parity rig asserts the mirror against
    the class. Built once per (universe, ladder, dataset) and cached — align and its
    slope/concavity readers share it, each /derive after the build is a column read.
    -> ({ticker: row}, al[name, day])."""
    import indicators as I
    key = (kind, float(floor), wmax, ds["mtime"])
    if key not in _align_cache:
        pool = _pool(ds, kind, floor, None)
        N, T = len(pool), len(ds["dates"])
        PX = np.full((N, T), np.nan)
        for k2, (m, mask) in enumerate(pool):
            PX[k2] = _real_full(ds, m, mask, "px")
        ps = I.spectrum_periods(wmax)
        E = np.full((len(ps), N, T), np.nan)
        for pi, per in enumerate(ps):
            kk = 2.0 / (per + 1)
            e = np.full(N, np.nan)
            run = np.zeros(N)
            cnt = np.zeros(N, np.int64)
            for t in range(T):
                if job and pi == 0:
                    _prog(job, t, T)
                x = PX[:, t]
                fin = np.isfinite(x)
                seeding = fin & ~np.isfinite(e)
                run[seeding] += x[seeding]
                cnt[seeding] += 1
                just = seeding & (cnt == per)
                e[just] = run[just] / per
                run[just] = 0.0
                upd = fin & np.isfinite(e) & ~just
                e[upd] += kk * (x[upd] - e[upd])
                E[pi, :, t] = e
        tot = len(ps) * (len(ps) - 1) // 2
        al = np.zeros((N, T))
        with np.errstate(invalid="ignore"):
            for a2 in range(len(ps)):
                for b2 in range(a2 + 1, len(ps)):
                    al += E[a2] > E[b2]
        al = np.where(np.isfinite(E).all(axis=0), al / max(tot, 1), np.nan)
        _align_cache.clear()                                   # one ladder matrix at a time (~20MB expanded); a new ladder/dataset replaces it
        _align_cache[key] = ({m["t"]: k2 for k2, (m, _) in enumerate(pool)}, al)
    return _align_cache[key]


def _align_col(pos, v):
    return {t: (None if np.isnan(v[k2]) else float(v[k2])) for t, k2 in pos.items()}


def _align(ds, kind, floor, i, w, job=None):
    """Spectrum ALIGNMENT per name at cursor i (the LEVEL, 0..1); ladder max period = w (the
    window select doing double duty for the whole align family)."""
    pos, al = _align_matrix(ds, kind, floor, max(2, int(w)), job)
    return _align_col(pos, al[:, i])


def _alignvel(ds, kind, floor, i, w, job=None):
    """Alignment SLOPE at cursor i: the DAY's change of the level (align(i) - align(i-1)) —
    the instantaneous slope of the curve the chart's alignment indicator draws; positive =
    the shorter EMAs climbed over the longer ones today. Same ladder rule as align
    (window = max period). None unless BOTH points exist (NaN propagates)."""
    s = _ALIGN_STEP
    pos, al = _align_matrix(ds, kind, floor, max(2, int(w)), job)
    v = (al[:, i] - al[:, i - s]) if i >= s else np.full(al.shape[0], np.nan)
    return _align_col(pos, v)


def _alignacc(ds, kind, floor, i, w, job=None):
    """Alignment CONCAVITY at cursor i: today's change minus yesterday's
    (align(i) - 2*align(i-1) + align(i-2)) — the instantaneous second difference; positive =
    the alignment curve is bending upward. Same ladder rule; None unless all three points exist."""
    s = _ALIGN_STEP
    pos, al = _align_matrix(ds, kind, floor, max(2, int(w)), job)
    v = (al[:, i] - 2.0 * al[:, i - s] + al[:, i - 2 * s]) if i >= 2 * s else np.full(al.shape[0], np.nan)
    return _align_col(pos, v)


def _leadage(ds, kind, floor, i, w, job=None):
    """LEADER AGE: how many CONSECUTIVE trailing 21-session blocks (newest first, ending at i)
    the name ranked in the TOP QUINTILE of the universe by that block's return. 0 = not a
    leader right now; 7 = has led for ~seven straight months. The visual-mining v2 instrument
    (2026-08-27): the 14-frame run suggested leadership AGE, not last month's heat, carries
    the flip risk (fresh-hot leaders continued 2025-07; seven-month-old leaders crashed
    2026-07). Blocks are fixed 21 sessions — the window select plays no part (winFree).
    A name missing either endpoint of a block stops counting there (unknown ends the streak,
    it never extends it)."""
    pool = _pool(ds, kind, floor, None)
    N = len(pool)
    T = len(ds["dates"])
    PX = np.full((N, T), np.nan)
    for k2, (m, mask) in enumerate(pool):
        PX[k2] = _real_full(ds, m, mask, "px")
    ages = np.zeros(N, np.int64)
    alive = np.ones(N, bool)
    known = np.zeros(N, bool)                                  # a name with no return in the newest block is UNKNOWN, never 0 (2026-10-08: the pool holds every name ever in the universe - a later member, or one not yet listed, read 0 at a date before it)
    for b in range(24):                                        # cap at ~two years of streak — beyond that the story is told
        e = i - 21 * b
        s = e - 21
        if s < 0:
            break
        with np.errstate(invalid="ignore"):
            r = np.where((PX[:, s] > 0) & ~np.isnan(PX[:, e]), PX[:, e] / PX[:, s] - 1.0, np.nan)
        valid = ~np.isnan(r)
        if valid.sum() < 25:
            break
        cut = np.nanpercentile(r[valid], 80)                   # the block's top-quintile threshold among names that EXIST there
        if b == 0:
            known = valid
        top = valid & (r >= cut)
        ages[alive & top] += 1
        alive &= top
        if not alive.any():
            break
    return {m["t"]: (int(ages[k2]) if known[k2] else None) for k2, (m, _) in enumerate(pool)}


def _composite(ds, kind, floor, i, w, job=None):
    """THE LEDGER COMPOSITE (built 2026-08-27). Ingredients are
    the ledger's confirmed/classical effects, SIGNS from evidence, EQUAL weights declared
    before any testing (fitted weights would be curve-fitting):
        score = z(12-1 momentum) - z(past-5d return) - z(vol regime 21/252) - z(px vs 126d VWAP)
    (momentum the slow positive; stretch, the PAT-2 vol-break penalty, and vacuum extension
    the fades). Z-scores are cross-sectional per frame, clipped +-3. The two CORE terms
    (momentum, 5d) are required; the two modifiers enter when defined and are NEUTRAL (0)
    when unknown — declared here, never silent. Fixed periods throughout (winFree).
    KNOWN BLIND SPOT, stated up front: deep-drawdown rebound months (2020-04 style) invert
    every static ranking — those belong to the defense rule, not this score."""
    pool = _pool(ds, kind, floor, None)
    vals = {"mom": [], "st": [], "vr": [], "vx": []}
    names = []
    for m, mask in pool:
        px = _real_full(ds, m, mask, "px")
        mom = _m_mom121(ds, m, mask, i, w)
        st = None
        if i - 5 >= 0 and not np.isnan(px[i]) and not np.isnan(px[i - 5]) and px[i - 5] > 0:
            st = float(px[i] / px[i - 5] - 1.0)
        if mom is None or st is None:
            continue
        names.append(m["t"])
        vals["mom"].append(mom)
        vals["st"].append(st)
        vals["vr"].append(_m_volregime(ds, m, mask, i, w))
        vals["vx"].append(_m_vwapdist(ds, m, mask, i, 126))
    if len(names) < 25:
        return {}
    def z(a):
        arr = np.array([np.nan if v is None else v for v in a], float)
        fin = np.isfinite(arr)
        mu = arr[fin].mean()
        sd = arr[fin].std()
        out = np.zeros(len(arr))
        if sd > 0:
            out[fin] = np.clip((arr[fin] - mu) / sd, -3.0, 3.0)
        return out                                             # unknown modifier -> z 0 (neutral, by declaration above)
    score = z(vals["mom"]) - z(vals["st"]) - z(vals["vr"]) - z(vals["vx"])
    return {t: float(score[k]) for k, t in enumerate(names)}


_WHOLE = {                                                     # cross-sectional: fn(ds, kind, floor, i, w) -> {ticker: value}
    "pe": _pe,
    "rscrowd": _rscrowd,
    "align": _align,
    "alignvel": _alignvel,
    "alignacc": _alignacc,
    "leadage": _leadage,
    "composite": _composite,
}

_rankrows_cache = {}


def rankrows(kind="sp500", floor=dq.FLOOR, i=None, w=0, names=None, job=None):
    """Public entry for the rank/List panel rows — universe (kind) or a names list (watchlist),
    cached + versioned to the dataset. Served by /derive?name=rankrows (&set= or &names=).
    Returns {"rows": {ticker: row}, "red": the window's SPY-down-day count (the rsred gate)}."""
    ds = dq._load()
    i = int(i)
    w = int(w)
    key = ("rankrows", tuple(sorted(names)) if names is not None else kind, float(floor), i, w, ds["mtime"])
    if key in _rankrows_cache:
        return _rankrows_cache[key]
    try:
        rows = _rankrows(ds, kind, floor, i, w, names, job)
    finally:
        _progdone(job)
    out = {"rows": rows, "red": _red_days(_bench_px(ds, "SPY"), max(0, i - w), i)}
    _rankrows_cache[key] = out
    return out


# --- the List panel's remaining screens, ported 2026-08-17 from renderRankPanel's browser loops (the
# whole-market / cap-tier rows, the near-long-EMA screens, off-exchange share) — line for line, so the
# parity harness (viz/parity.js "rank:*") holds them bit-exact against the JS copies it keeps as oracles.
# Every one reads THE dataset (dataset.bin, the complete US market): the old browser paths pulled the
# same facts from side caches (/grouped per-day files, the /caps sweep, /offexflow's Polygon daily) —
# two sources of one fact. Now one.

CAP_TIERS = {"nano": (0.0, 50e6), "micro": (50e6, 300e6), "small": (300e6, 2e9), "large": (2e9, math.inf)}   # [lo, hi) $ market cap
OFFEX_TIER_N = 150   # off-exchange% on a cap tier ranks the TOP-N most-liquid names: per-name minutes bound the count, and thin names are noise anyway (the VCX lesson)
_list_cache = {}     # (name, params..., ds mtime) -> served payload


def _day_val(ds, m, field, i):
    """One record's field on global day i in real units (px $, vol millions), or None outside the
    record's window / on a NULL day — the per-day read the whole-market rows use (two days of 24k
    names: no full-axis expansion)."""
    return dq.value(ds, m, field, i)


def _marketrows(ds, i, w, tier=None):
    """The whole US market (optionally one cap tier) over the window: every name with a bar on both
    the window's ends, >= $2 and >= $2M/day traded on the cursor day, ret/dvol/volD/impact/depth from
    the two endpoint bars. Cap tiers are STOCK tiers (CS/ADRC — what the old caps sweep listed), cap =
    shares x px[i], the treemap's marketcap derivation (one definition of market cap)."""
    a = max(0, i - w)
    lo, hi = CAP_TIERS[tier] if tier else (0.0, math.inf)
    rows = []
    for m in ds["recs"]:
        c = _day_val(ds, m, "px", i)                          # r.c  (the cursor day's close)
        c0 = _day_val(ds, m, "px", a)                         # base.get(r.t)  (the window start's close)
        v = _day_val(ds, m, "vol", i)                         # r.v  (millions of shares)
        vw = _day_val(ds, m, "vw", i)
        if not c0 or not c or c < 2 or not v or not vw:       # needs both endpoints; sub-$2 shells out
            continue
        dv = v * vw                                           # $M traded on the day
        if dv < 2:                                            # < $2M/day traded = pump-and-dump territory, not a signal
            continue
        if tier:
            if m.get("type") not in ("CS", "ADRC"):
                continue
            sh = m.get("shares")
            if not sh:
                continue                                      # unknown share count -> no cap -> not in any tier
            mc = sh * c
            if mc < lo or mc >= hi:
                continue
        ret = c / c0 - 1.0
        ar = abs(ret)
        rows.append({"t": m["t"], "label": m.get("label"), "name": m.get("name") or m.get("label"), "ret": ret, "dvol": dv, "volD": v,
                     "impact": ar / dv * 1e6, "depth": (dv / ar / 1e6) if ar > 1e-4 else None})
    return {"rows": rows, "n": len(rows), "a": ds["dates"][a], "b": ds["dates"][i]}


def marketrows(i, w, tier=None):
    """Public entry: /derive?name=marketrows&i=&w=[&tier=nano|micro|small|large]."""
    ds = dq._load()
    i, w = int(i), int(w)
    if tier and tier not in CAP_TIERS:
        raise ValueError(f"unknown cap tier {tier!r}")
    key = ("marketrows", i, w, tier or "", ds["mtime"])
    if key not in _list_cache:
        _list_cache[key] = _marketrows(ds, i, w, tier)
    return _list_cache[key]


def _offexrows(ds, pool, i, w, job, lock):
    """OFF-EXCHANGE share over the window, each stock vs ITSELF: sum max(0, daily - lit) / sum daily over
    (a, i], daily = the dataset's consolidated session volume, lit = the session's 1-minute volume
    (candles.session_flow, RTH: the security's minutes, its labels and splits). A session without minutes counts in the denominator
    only (the old browser loop's null handling). `lock(tk)` = serve.py's per-ticker minute lock (the
    minute cache is a shared write)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    import candles as _cndl
    a = max(0, i - w)
    dates = ds["dates"]
    da, db = dates[a], dates[i]
    cands = []
    for m, mask in pool:
        px = _real_full(ds, m, mask, "px")
        if np.isnan(px[i]) or np.isnan(px[a]) or px[a] <= 0:
            continue
        cands.append((m, mask, px))
    N = len(cands)

    def flow_of(tk):
        with lock(tk):
            rows = _cndl.session_flow(tk, da, db, rth=True)      # THE SECURITY's (the record id): its labels, its splits
        return {r["d"]: r["vol"] for r in rows}

    flows = {}
    done = 0
    _prog(job, 0, N)
    with ThreadPoolExecutor(max_workers=6) as ex:                # I/O-bound cold (a real minute backfill), cache reads warm
        futs = {ex.submit(flow_of, m["t"]): m["t"] for m, _, _ in cands}
        for fut in as_completed(futs):
            tk = futs[fut]
            try:
                flows[tk] = fut.result()
            except Exception:
                flows[tk] = None
            done += 1
            _prog(job, done, N)
    rows = []
    failed = 0
    for m, mask, px in cands:
        fm = flows.get(m["t"])
        if fm is None:
            failed += 1
            continue
        vol = _real_full(ds, m, mask, "vol")
        vw = _real_full(ds, m, mask, "vw")
        offEx = tot = dv = 0.0
        nv = 0
        for t in range(a + 1, i + 1):
            v = vol[t]
            if np.isnan(v) or v <= 0 or np.isnan(px[t]):
                continue
            dsh = v * 1e6
            vwt = _c.vwap_of(vw[t], v, "flow")
            tot += dsh
            dv += vwt * v
            nv += 1
            f = fm.get(dates[t])
            if f is not None:
                offEx += max(0.0, dsh - f)                      # off-exchange = consolidated daily minus what the lit minutes captured (clamped on minute>daily quirk days)
        if tot <= 0 or not nv:
            continue
        rows.append({"t": m["t"], "label": m.get("label"), "name": m.get("name") or m.get("label"), "offex": offEx / tot, "dvol": dv / nv,
                     "ret": float(px[i] / px[a] - 1.0)})
    return {"rows": rows, "n": N, "failed": failed, "a": da, "b": db}


def offexrows(kind="sp500", floor=dq.FLOOR, i=None, w=0, names=None, tier=None, job=None, lock=None):
    """Public entry: /derive?name=offexrows&i=&w=(&set= | &names= | &tier=): the S&P (PIT), the watchlist,
    or a cap tier's TOP-N most-liquid names (the tier's market rows by cursor-day $vol — the same pool
    marketrows serves)."""
    ds = dq._load()
    i, w = int(i), int(w)
    if tier and tier not in CAP_TIERS:
        raise ValueError(f"unknown cap tier {tier!r}")
    key = ("offexrows", ("tier", tier) if tier else (tuple(sorted(names)) if names is not None else kind), float(floor), i, w, ds["mtime"])
    if key in _list_cache:
        return _list_cache[key]
    if lock is None:
        lock = lambda tk: __import__("threading").Lock()
    try:
        if tier:
            top = sorted(marketrows(i, w, tier)["rows"], key=lambda r: -r["dvol"])[:OFFEX_TIER_N]
            pool = _pool(ds, kind, floor, [r["t"] for r in top])
        else:
            pool = _pool(ds, kind, floor, names)
        out = _offexrows(ds, pool, i, w, job, lock)
    finally:
        _progdone(job)
    _list_cache[key] = out
    return out


def compute(name, kind="sp500", floor=dq.FLOOR, i=None, w=0, job=None, cw=None):
    """Compute a named derivation for every name in the universe, cached + versioned to the raw
    dataset. Per-name metrics run through _METRICS; cross-sectional ones through _WHOLE. `job` (a
    client id) lets a cold compute report progress to /progress so the browser fills a real bar.
    `cw` = the conjured crowd window — consumed only by rscrowd (who the peers are); part of the key."""
    ds = dq._load()
    i = int(i)
    w = int(w)
    cw = int(cw) if cw else None
    key = (name, kind, float(floor), i, w, cw if name == "rscrowd" else None, ds["mtime"])
    if key in _cache:
        return _cache[key]
    try:
        if name in _WHOLE:
            out = _WHOLE[name](ds, kind, floor, i, w, job, **({"cw": cw} if (name == "rscrowd" and cw) else {}))
        elif name in _METRICS:
            fn = _METRICS[name]
            out = {}
            members = []
            for m in ds["recs"]:
                mask = dq.umask(ds, m, kind, floor)
                if mask.any():
                    members.append((m, mask))
            N = len(members)
            for k, (m, mask) in enumerate(members):
                if (k & 63) == 0:
                    _prog(job, k, N)
                out[m["t"]] = fn(ds, m, mask, i, w)
            if name == "marketcap":                          # ONE tile per company WITHIN THIS VIEW: a sibling class whose primary listing is not in the view that day (not a member, or no price in it) carries the company's cap itself
                for m, mask in members:
                    ip = m.get("issuer_primary")
                    if ip and ip != m["t"] and out.get(m["t"]) is None and out.get(ip) is None and m.get("shares"):
                        px = _real_full(ds, m, mask, "px")
                        if not np.isnan(px[i]):
                            out[m["t"]] = float(m["shares"] * px[i])
        else:
            raise ValueError(f"unknown derivation {name!r}")
    finally:
        _progdone(job)
    _cache[key] = out
    return out


# --- LIVE: the "today · LIVE" metrics, computed from the whole-market /snapshot feed rather than
# dataset.bin. A snapshot row is [last, prevClose, dayVol, dayO, dayH, dayL, dayC, dayVWAP] with the
# day OHLC null OUTSIDE regular trading hours. The market-state contract falls out by construction:
# return/marketcap/price/dollarvol/pe/rsrsp work around the clock (last vs prevClose); cmf/netflow
# need the day bar (null outside RTH); rsdown/rscrowd are never live. Mirrors the JS METRICS.*.live.

def _live_one(name, r, m, ctx):
    if r is None:
        return None
    last, pc, dvol, do, dh, dl, dc, dvw = r
    if name == "marketcap":
        sh = m.get("shares")
        return sh * last if (sh and last) else None
    if name == "return":
        return last / pc - 1.0 if (pc and pc > 0) else None
    if name == "price":
        return last
    if name == "dollarvol":
        return dvol * (dvw or last) / 1e6 if dvol else None
    if name == "cmf":                                          # today = ONE bar -> CMF reduces to its money-flow multiplier; needs the day bar (RTH)
        return ((dc - dl) - (dh - dc)) / (dh - dl) if (dh is not None and dl is not None and dc is not None and dh > dl) else None
    if name == "netflow":
        if dvol and dh is not None and dl is not None and dc is not None and dh > dl:
            return ((dc - dl) - (dh - dc)) / (dh - dl) * dvol * last / 1e6
        return None
    if name in ("rsdown", "rsup", "beta", "ownvol", "volregime", "mom121", "vwapdist", "pocdist", "pocpct", "composite", "rscrowd"):   # need completed sessions (dataset history, not the snapshot) -> never live
        return None
    if name == "rsrsp":
        b = ctx.get("rsp")
        if b is None or not (pc and pc > 0) or not (b[1] and b[1] > 0):
            return None
        return (last / pc) / (b[0] / b[1]) - 1.0
    if name == "pe":
        eps = m.get("eps")
        if not (eps and eps > 0):
            return None
        v = last / eps
        sm = ctx["pe_med"].get(m["sector"])
        return {"v": v, "c": (math.log2(v / sm) if (sm and sm > 0) else None)}
    raise ValueError(f"unknown live derivation {name!r}")


def live(name, rows, kind="sp500", floor=dq.FLOOR):
    """Compute a live metric for every in-universe name from the whole-market snapshot `rows` (keyed
    by ticker). Pure in `rows`, so a test can pass rigged rows (market-open vs market-closed) and get
    the contract deterministically — no dependence on whether the market is actually open."""
    if name not in _METRICS and name not in _WHOLE:
        raise ValueError(f"unknown derivation {name!r}")
    ds = dq._load()
    recs = [m for m in ds["recs"] if dq.umask(ds, m, kind, floor).any()]
    ctx = {"rsp": rows.get("RSP")}
    if name == "pe":                                          # live sector medians from live prices (last/eps), >= 5 members
        by = {}
        for m in recs:
            r, eps = rows.get(dq.ticker_now(m)), m.get("eps")
            if r and eps and eps > 0 and r[0] > 0:
                        by.setdefault(m["sector"], []).append(r[0] / eps)
        ctx["pe_med"] = {s: sorted(a)[len(a) // 2] for s, a in by.items() if len(a) >= 5}
    return {m["t"]: _live_one(name, rows.get(dq.ticker_now(m)), m, ctx) for m in recs}   # Polygon's live rows are keyed by the ticker a security carries today


if __name__ == "__main__":   # rigged-row LIVE contract self-test — market-state-independent (no live feed)
    import sys
    row = "[last, prevClose, dayVol, dayO, dayH, dayL, dayC, dayVWAP]"
    OPEN = {"AAPL": [200, 190, 50e6, 192, 205, 189, 200, 198], "RSP": [170, 168, 0, None, None, None, None, None]}
    CLOSED = {"AAPL": [200, 190, 0, None, None, None, None, None], "RSP": [170, 168, 0, None, None, None, None, None]}
    g = lambda rows, nm: live(nm, rows).get(dq.holder_of("AAPL"))     # the answers are keyed by permanent id
    fails = []

    def chk(cond, msg):
        print(("  ok    " if cond else "  FAIL  ") + msg)
        if not cond:
            fails.append(msg)

    print("LIVE contract (rigged rows " + row + "):")
    print(" market OPEN (day bar present):")
    chk(abs(g(OPEN, "return") - (200 / 190 - 1)) < 1e-12, "return = last/prevClose-1")
    chk(g(OPEN, "price") == 200, "price = last")
    chk(g(OPEN, "dollarvol") is not None, "dollarvol present")
    chk(abs(g(OPEN, "cmf") - ((11 - 5) / 16)) < 1e-12, "cmf = day-bar money-flow multiplier")
    chk(abs(g(OPEN, "netflow") - (0.375 * 50e6 * 200 / 1e6)) < 1e-9, "netflow = mfm*dayVol*last/1e6")
    chk(g(OPEN, "rsdown") is None and g(OPEN, "rscrowd") is None, "rsdown/rscrowd never live")
    print(" market CLOSED (day OHLC null):")
    chk(g(CLOSED, "return") == g(OPEN, "return"), "return still works (last vs prevClose)")
    chk(g(CLOSED, "price") == 200, "price still works")
    chk(g(CLOSED, "cmf") is None, "cmf null (needs the day bar)")
    chk(g(CLOSED, "netflow") is None, "netflow null (needs the day bar)")
    chk(g(CLOSED, "dollarvol") is None, "dollarvol null (no day volume)")
    print("PASS" if not fails else f"FAIL ({len(fails)})")
    sys.exit(1 if fails else 0)
