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

import math

import numpy as np

import dataset_query as dq

_cache = {}          # (name, kind, floor, i, w, mtime) -> {ticker: value|None}
_bench_cache = {}    # (ticker, mtime) -> unmasked full-axis px for a benchmark (SPY/RSP), computed once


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


def _pe(ds, kind, floor, i, w):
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


def _m_cmw(ds, m, mask, i, w):                                # co-move weight — a placeholder metric (JS `fn: () => 1`); the real weight comes from egoNeighbors during ego-grouping
    return 1.0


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


def _rscrowd(ds, kind, floor, i, w):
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


_METRICS = {                                                   # per-name: fn(ds, record, mask, i, w) -> value
    "return": _m_return,
    "marketcap": _m_marketcap,
    "price": _m_price,
    "dollarvol": _m_dollarvol,
    "cmf": _m_cmf,
    "netflow": _m_netflow,
    "rsdown": _m_rsdown,
    "rsrsp": _m_rsrsp,
    "cmw": _m_cmw,
}

_WHOLE = {                                                     # cross-sectional: fn(ds, kind, floor, i, w) -> {ticker: value}
    "pe": _pe,
    "rscrowd": _rscrowd,
}


def compute(name, kind="sp500", floor=50e6, i=None, w=0):
    """Compute a named derivation for every name in the universe, cached + versioned to the raw
    dataset. Per-name metrics run through _METRICS; cross-sectional ones through _WHOLE."""
    ds = dq._load()
    i = int(i)
    w = int(w)
    key = (name, kind, float(floor), i, w, ds["mtime"])
    if key in _cache:
        return _cache[key]
    if name in _WHOLE:
        out = _WHOLE[name](ds, kind, floor, i, w)
    elif name in _METRICS:
        fn = _METRICS[name]
        out = {}
        for m in ds["recs"]:
            mask = dq.umask(ds, m, kind, floor)
            if not mask.any():
                continue
            out[m["t"]] = fn(ds, m, mask, i, w)
    else:
        raise ValueError(f"unknown derivation {name!r}")
    _cache[key] = out
    return out
