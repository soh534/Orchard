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

import dataset_query as dq

_cache = {}          # (name, kind, floor, i, w, mtime) -> {ticker: value|None}
_bench_cache = {}    # (ticker, mtime) -> unmasked full-axis px for a benchmark (SPY/RSP), computed once

# Server-reported COMPUTE PROGRESS. A slow derivation writes (done, total) here keyed by a client-
# supplied job id as it loops; the concurrent /progress endpoint (serve.py, ThreadingHTTPServer) serves
# it so the browser fills a REAL progress bar — never a faked fraction — while a cold compute runs.
# Cleared when the compute finishes. Single-key dict writes are safe enough under CPython threading.
_PROGRESS = {}
def _prog(job, done, total):
    if job:
        _PROGRESS[job] = (int(done), int(total))
def _progdone(job):
    if job:
        _PROGRESS.pop(job, None)
def get_progress(job):
    p = _PROGRESS.get(job)
    return {"done": p[0], "total": p[1]} if p else None


def _real_full(ds, m, mask, field):
    """One record's field on the full date axis in REAL units (px = $, vol = millions of shares),
    NaN outside [first,last] and outside the universe on each day — identical to what the browser
    decoder yields for a slice, so a derivation here matches the JS arithmetic bit-for-bit."""
    NULL = ds["null"]
    D = len(ds["dates"])
    sc = ds["scales"][field]
    ints = dq._ints(ds, m, field)
    w = m["last"] - m["first"] + 1
    seg = np.where((ints != NULL) & mask, ints / sc, np.nan)
    arr = np.full(D, np.nan)
    arr[m["first"]:m["first"] + w] = seg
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
    sh = m.get("shares") or 0                               # match the JS coercion: null shares (delisted, unknown count) -> 0, not None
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
    for m in ds["recs"]:
        if m["t"] == ticker:
            w = m["last"] - m["first"] + 1
            arr = _real_full(ds, m, np.ones(w, dtype=bool), "px")
            break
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


def _ego_setup(ds, kind, floor, i):
    """The crowd/correlation CORE shared by rscrowd and ego_neighbors (one implementation, no drift):
    the in-universe records, their ego-window (LENS_LOOK ending at i-1) daily returns R, validity, and
    the per-day sum/count over all names (for the leave-self-out market). None if the window underflows."""
    N = len(ds["dates"])
    hi = min(N - 1, i) - 1
    lo = hi - _LENS_LOOK + 1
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


def ego_neighbors(kind, floor, ticker, i):
    """One focal name's neighbourhood at cursor i: peers with corr >= PAIR_CUT over >= CLU_MIN_OVERLAP
    shared sessions, sorted by corr desc — the exact set ÷pairwise / the ego treemap use."""
    ds = dq._load()
    ticker = ticker.upper().replace(".", "-")
    eg = _ego_setup(ds, kind, float(floor), int(i))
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


def _rscrowd(ds, kind, floor, i, w, job=None):
    """RS vs crowd, via the shared ego engine. The crowd's window-w return is the corr-weighted mean of
    the focal's egoNeighbors' returns; rscrowd = (1+stockRet)/(1+crowdRet)-1. None unless >= LENS_MIN_PEERS."""
    eg = _ego_setup(ds, kind, floor, i)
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
        vwj = vw[j] if not np.isnan(vw[j]) else c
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
        vwt = vw[t] if not np.isnan(vw[t]) else c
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
        add = (((vw[t] if not np.isnan(vw[t]) else c) * v) if dollar else v) if good else 0.0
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
    want = {t.upper().replace(".", "-") for t in names} if names is not None else None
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
            vwt = vw[t] if not np.isnan(vw[t]) else c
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


_METRICS = {                                                   # per-name: fn(ds, record, mask, i, w) -> value
    "return": _m_return,
    "marketcap": _m_marketcap,
    "price": _m_price,
    "dollarvol": _m_dollarvol,
    "cmf": _m_cmf,
    "netflow": _m_netflow,
    "rsdown": _m_rsdown,
    "rsrsp": _m_rsrsp,
}                                                              # NOT here: "cmw" (co-move weight) — it is not a per-name derivation of the universe but the ego frame's per-member share (ego_neighbors -> list[].c, served by /ego); the treemap sizes ego tiles from that frame directly

_WHOLE = {                                                     # cross-sectional: fn(ds, kind, floor, i, w) -> {ticker: value}
    "pe": _pe,
    "rscrowd": _rscrowd,
}

_rankrows_cache = {}


def rankrows(kind="sp500", floor=50e6, i=None, w=0, names=None, job=None):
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
    if i < m["first"] or i > m["last"]:
        return None
    x = dq._ints(ds, m, field)[i - m["first"]]
    if x == ds["null"]:
        return None
    return float(x / ds["scales"][field])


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
        rows.append({"t": m["t"], "name": m.get("name") or m["t"], "ret": ret, "dvol": dv, "volD": v,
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


_week_ids_cache = {}


def _week_ids(ds):
    """Monday-aligned week id per date-axis index: floor((days since epoch + 3) / 7) — the browser's
    old formula (Date.parse(d)/86400e3 + 3)/7, and aggDaily's week key."""
    k = ds["mtime"]
    if k not in _week_ids_cache:
        ep = _dt.date(1970, 1, 1)
        _week_ids_cache.clear()
        _week_ids_cache[k] = [((_dt.date.fromisoformat(d) - ep).days + 3) // 7 for d in ds["dates"]]
    return _week_ids_cache[k]


def _wilder_rsi(cl, n):
    """Standard Wilder RSI over a chronological close list -> the LAST value (None if too short).
    index.html's wilderRSI line for line: SMA seed of the first n changes, then (avg*(n-1)+x)/n."""
    if len(cl) < n + 1:
        return None
    g = 0.0
    l = 0.0
    for k in range(1, n + 1):
        d = cl[k] - cl[k - 1]
        if d >= 0:
            g += d
        else:
            l -= d
    g /= n
    l /= n
    for k in range(n + 1, len(cl)):
        d = cl[k] - cl[k - 1]
        g = (g * (n - 1) + max(0.0, d)) / n
        l = (l * (n - 1) + max(0.0, -d)) / n
    return 100.0 if l == 0 else 100.0 - 100.0 / (1.0 + g / l)


def _lemarows(ds, kind, floor, i, w, names, base, no_rsi, job):
    """NEAR-LONG-EMA screens: price within +-5% of the N-month / N-week EXPONENTIAL moving average
    (alpha = 2/(N+1), SMA-seeded); the RSI variants also require daily Wilder RSI(14) < 30. Point-in-time
    at the cursor: the in-progress month/week's close IS the cursor day's price. Weekly closes from the
    dataset's own daily series (Monday-aligned weeks); monthly history from the MONTHLY cache (Yahoo 30y)
    plus the cursor price as the current month. base: lema200m | lema200w | lema100w."""
    import monthly
    from indicators import EMA
    a = max(0, i - w)
    dates = ds["dates"]
    MAN = 100 if base == "lema100w" else 200
    weekly = base != "lema200m"
    pool = _pool(ds, kind, floor, names)
    scanned_pool = []                                          # pass 1: the names actually SCANNED (a price at the cursor) — the monthly history is fetched for these only, never for the pool's delisted ex-members (each of those was a doomed Yahoo call per key)
    for m, mask in pool:
        px = _real_full(ds, m, mask, "px")
        pi = px[i]
        if np.isnan(pi) or pi <= 0:
            continue
        scanned_pool.append((m, mask, px, pi))
    N = len(scanned_pool)
    mon = None
    if not weekly:                                             # the monthly history: fetched/refreshed for the scanned names up front (parallel; the bar fills as names land)
        mon = monthly.closes_many([m["t"] for m, _, _, _ in scanned_pool], progress=lambda d, t: _prog(job, d, t))
    wk = _week_ids(ds)
    cur_month = dates[i][:7]
    rows = []
    scanned = failed = short = 0
    for k in range(N):
        if (k & 15) == 0:
            _prog(job, k, N)
        m, mask, px, pi = scanned_pool[k]
        scanned += 1
        if weekly:                                             # weekly closes from the daily series up to the cursor (the current week's value = px[i])
            wkC = []
            last_id = None
            for k2 in range(0, i + 1):
                if np.isnan(px[k2]):
                    continue
                wid = wk[k2]
                if last_id == wid:
                    wkC[-1] = px[k2]
                else:
                    wkC.append(px[k2])
                    last_id = wid
            if len(wkC) < MAN:
                short += 1
                continue
            closes = wkC
        else:
            st = mon.get(m["t"])
            if st is None:
                failed += 1
                continue
            hist = [r["c"] for r in st if r["d"] < cur_month]
            if len(hist) < MAN - 1:
                short += 1
                continue
            closes = hist + [float(pi)]                        # current month = the cursor day's own price
        ema = EMA(MAN)                                         # SMA seed of the first MAN closes, then the exponential recursion to the cursor
        ma = None
        for c in closes:
            ma = ema.step(float(c))
        dcl = [float(px[k2]) for k2 in range(max(0, i - 400), i + 1) if not np.isnan(px[k2])]
        rsi = _wilder_rsi(dcl, 14) if len(dcl) > 15 else None
        dist = pi / ma - 1.0
        if abs(dist) > 0.05:                                   # core near-EMA condition: within +-5% of the long MA
            continue
        if (not no_rsi) and (rsi is None or rsi >= 30):        # RSI variants also require daily-oversold; the "MA only" variants drop this
            continue
        vol = _real_full(ds, m, mask, "vol")
        vw = _real_full(ds, m, mask, "vw")
        dv = 0.0
        nv = 0
        for t2 in range(max(1, i - 20), i + 1):
            v, c = vol[t2], px[t2]
            if (not np.isnan(v)) and (not np.isnan(c)):
                dv += (vw[t2] if not np.isnan(vw[t2]) else c) * v
                nv += 1
        rows.append({"t": m["t"], "name": m.get("name") or m["t"], "dist": float(dist), "rsi": rsi,
                     "dvol": (dv / nv) if nv else 0.0, "ret": float(pi / px[a] - 1.0) if px[a] > 0 else 0.0})
    return {"rows": rows, "scanned": scanned, "failed": failed, "short": short, "man": MAN,
            "tf": "month" if not weekly else "week", "asof": dates[i]}


def lemarows(kind="sp500", floor=50e6, i=None, w=0, names=None, base="lema200w", rsi=True, job=None):
    """Public entry: /derive?name=lemarows&base=lema200m|lema200w|lema100w&rsi=1|0&i=&w=(&set= | &names=)."""
    ds = dq._load()
    i, w = int(i), int(w)
    if base not in ("lema200m", "lema200w", "lema100w"):
        raise ValueError(f"unknown near-EMA screen {base!r}")
    key = ("lemarows", tuple(sorted(names)) if names is not None else kind, float(floor), i, w, base, bool(rsi), ds["mtime"])
    if key in _list_cache:
        return _list_cache[key]
    try:
        out = _lemarows(ds, kind, floor, i, w, names, base, not rsi, job)
    finally:
        _progdone(job)
    _list_cache[key] = out
    return out


def _offexrows(ds, pool, i, w, job, lock):
    """OFF-EXCHANGE share over the window, each stock vs ITSELF: sum max(0, daily - lit) / sum daily over
    (a, i], daily = the dataset's consolidated session volume, lit = the session's 1-minute volume
    (researchv2/polygon_minute.session_flow, RTH). A session without minutes counts in the denominator
    only (the old browser loop's null handling). `lock(tk)` = serve.py's per-ticker minute lock (the
    minute cache is a shared write)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from candles import pm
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
            rows = pm.session_flow(tk, da, db, rth=True)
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
            vwt = vw[t] if not np.isnan(vw[t]) else px[t]
            tot += dsh
            dv += vwt * v
            nv += 1
            f = fm.get(dates[t])
            if f is not None:
                offEx += max(0.0, dsh - f)                      # off-exchange = consolidated daily minus what the lit minutes captured (clamped on minute>daily quirk days)
        if tot <= 0 or not nv:
            continue
        rows.append({"t": m["t"], "name": m.get("name") or m["t"], "offex": offEx / tot, "dvol": dv / nv,
                     "ret": float(px[i] / px[a] - 1.0)})
    return {"rows": rows, "n": N, "failed": failed, "a": da, "b": db}


def offexrows(kind="sp500", floor=50e6, i=None, w=0, names=None, tier=None, job=None, lock=None):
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


def compute(name, kind="sp500", floor=50e6, i=None, w=0, job=None):
    """Compute a named derivation for every name in the universe, cached + versioned to the raw
    dataset. Per-name metrics run through _METRICS; cross-sectional ones through _WHOLE. `job` (a
    client id) lets a cold compute report progress to /progress so the browser fills a real bar."""
    ds = dq._load()
    i = int(i)
    w = int(w)
    key = (name, kind, float(floor), i, w, ds["mtime"])
    if key in _cache:
        return _cache[key]
    try:
        if name in _WHOLE:
            out = _WHOLE[name](ds, kind, floor, i, w, job)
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
    if name in ("rsdown", "rscrowd"):                          # need completed sessions -> never live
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


def live(name, rows, kind="sp500", floor=50e6):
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
            r, eps = rows.get(m["t"]), m.get("eps")
            if r and eps and eps > 0 and r[0] > 0:
                        by.setdefault(m["sector"], []).append(r[0] / eps)
        ctx["pe_med"] = {s: sorted(a)[len(a) // 2] for s, a in by.items() if len(a) >= 5}
    return {m["t"]: _live_one(name, rows.get(m["t"]), m, ctx) for m in recs}


if __name__ == "__main__":   # rigged-row LIVE contract self-test — market-state-independent (no live feed)
    import sys
    row = "[last, prevClose, dayVol, dayO, dayH, dayL, dayC, dayVWAP]"
    OPEN = {"AAPL": [200, 190, 50e6, 192, 205, 189, 200, 198], "RSP": [170, 168, 0, None, None, None, None, None]}
    CLOSED = {"AAPL": [200, 190, 0, None, None, None, None, None], "RSP": [170, 168, 0, None, None, None, None, None]}
    g = lambda rows, nm: live(nm, rows).get("AAPL")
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
