"""The WILD COMPOSITES of the strategy engine — viz/index.html's _wildCore / _wildPrep (lines 912-1117) and
the leaderPair / swtrailAll entries (1454-1573) ported to the server line for line, bit-exact
([[server-computes-client-renders]]). engine.py holds the core (universe / Decide / decisions / backtest /
ledger / register); this module only builds the seven preps and registers them.

The crowd-RS pass (JS 928-951: per focus name, a rolling incremental correlation against every other name,
window [i-LENS_LOOK, i-1]) and leaderPair's pairwise pass (JS 1504-1526) share IDENTICAL running sums, so
they run as ONE day-major sweep over M x M matrices: for every pair (f, k) the sequence of adds/removes is
the JS's, elementwise, on the same doubles — a numpy vector across k reproduces the JS loop over k exactly.
Every "sum over k" that the JS accumulates sequentially is a np.add.accumulate (strictly sequential), never
a reduce (pairwise summation rounds differently). No corrcoef, no cumulative-sum shortcuts.

The core (returns, market factor, r126, ATR%, crowd-RS, peer returns, residual paths, and the swing series
every prep needs) is a pure function of the universe and is cached on disk under .local/cache/engine keyed
by dataset mtime + universe shape, so a page load never recomputes it (a cold build is ~1-2 min of numpy).

Parity (2026-08-17): the JS block (912-1117, 1492-1572, swing functions, _pitFit) run in node on the
identical universe, with Math.pow tabled to the browser's CRT pow — rsC, every day's weights, fills, adds
and buyF of all seven keys agree bit for bit.
"""

import fileio
import hashlib
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

import strategy as E
import dataset_query as dq
import readers as _rd
import swings as _sw

CASH = E.CASH

# ---- the lens parameters (JS 4699-4712) — the same values, the same names -----------------------------
LENS_LOOK = 126
LENS_MIN_PEERS = 3
LENS_MIN_FIT = 30
LADDER_SLOTS = 12
LADDER_REF = 0.10
PAIR_CUT = 0.38
CLU_MIN_OVERLAP = 30
W126 = 126                      # JS 921 `const W = 126` — the r126 window (numerically LENS_LOOK, named apart as the JS names it)

from paths import DERIVED
CACHE_DIR = DERIVED / "strategy"                    # .local/derived: disposable, rebuilt from the store
DISK_CACHE = True               # the selftest's rigs flip this off; production keeps the core on disk
_MEMO = {}                      # core key -> core dict (one process, one universe at a time)


# ================================================================ helpers ================================
def _seqsum(A, axis):
    """Sequential (left-to-right) sum along `axis` — np.add.accumulate's last slice, which is the JS's
    `s += v` loop bit for bit; np.sum would pairwise-sum and round differently."""
    if A.shape[axis] == 0:
        return np.zeros(A.shape[:axis] + A.shape[axis + 1:])
    return np.take(np.add.accumulate(A, axis=axis), -1, axis=axis)


def _matrix(stocks, fld):
    """M x N float64 of a rec field, NaN where the browser has null."""
    N = len(stocks[0][fld]) if stocks else 0
    out = np.full((len(stocks), N), np.nan)
    for k, s in enumerate(stocks):
        out[k] = [np.nan if v is None else v for v in s[fld]]
    return out


def _nan_list(row):
    """A NaN-matrix row back to the browser's null-carrying array (a Python list — the swing functions'
    per-bar thresholds are `isinstance(thr, list)`)."""
    return [None if v != v else float(v) for v in row.tolist()]


def _core_key(U):
    """dataset mtime + universe kind/floor + the universe's shape/tickers (the JS keyed its core by
    dates.length|stocks.length — the mtime added so a rebuilt dataset of the same shape never reads a stale
    core; kind/floor because dq.umask shapes every rec's px/o/h/l, so a different mask over the same tickers
    is a different core)."""
    if U.get("key") is not None:
        return str(U["key"])
    tick = hashlib.sha1("|".join(s["t"] for s in U["stocks"]).encode()).hexdigest()[:12]
    return f"{dq._load()['mtime']!r}|{U['kind']}|{U['floor']!r}|{len(U['dates'])}|{len(U['stocks'])}|{tick}"


# ================================================================ the core (JS 912-951 + 1499-1536) =====
def _returns(PX):
    """JS 918-922: R[k][i] = px[i]/px[i-1]-1 where both > 0 (NaN else); mkt[i] = equal-weight mean of the
    valid returns (0 if none); r126[k][i] = px[i]/px[i-W]-1 where both > 0."""
    M, N = PX.shape
    R = np.full((M, N), np.nan); r126 = np.full((M, N), np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        A, B = PX[:, :-1], PX[:, 1:]
        ok = (A > 0) & (B > 0)                              # JS `a > 0 && b > 0` (null/NaN -> false)
        R[:, 1:] = np.where(ok, B / A - 1, np.nan)          # JS `b / a - 1`
        if N > W126:
            A, B = PX[:, :-W126], PX[:, W126:]
            ok = (A > 0) & (B > 0)
            r126[:, W126:] = np.where(ok, B / A - 1, np.nan)
    valid = np.isfinite(R)
    s2 = _seqsum(np.where(valid, R, 0.0), axis=0)          # JS 920 `s2 += v` in k order (adding 0.0 for a NaN k is exact)
    c = valid.sum(axis=0)
    mkt = np.where(c > 0, s2 / np.maximum(c, 1), 0.0)       # `c ? s2 / c : 0`
    mkt[0] = 0.0
    return R, mkt, r126


def _crowd_pass(R, mkt, r126, progress=None):
    """JS 928-951 (crowd-RS, per focus f) and JS 1504-1526 (leaderPair's peer return rp) in ONE day-major
    sweep. Running sums Sx/Sy/Sxx/Syy/Sxy/nn are M x M (row f = focus, column k = peer): day i adds bar
    i-1 and removes bar i-1-LENS_LOOK for every pair at once — per pair the JS's exact add/remove
    sequence — then the pairwise correlation, the peer set (nn >= CLU_MIN_OVERLAP, c2 >= PAIR_CUT), and
    the correlation-weighted peer means, accumulated over k in k order.
    -> rsC (M x N, NaN where the JS leaves NaN), rp (M x N, NaN where the JS leaves null)."""
    M, N = R.shape
    valid = np.isfinite(R)
    with np.errstate(invalid="ignore"):
        D = np.where(valid, R - mkt[None, :], 0.0)          # x = rf[i] - mkt[i] (JS 934) == y for the peer (JS 936); 0 where the JS skips
    Sx = np.zeros((M, M)); Sy = np.zeros((M, M)); Sxx = np.zeros((M, M)); Syy = np.zeros((M, M)); Sxy = np.zeros((M, M))
    nn = np.zeros((M, M), dtype=np.int32)
    offdiag = ~np.eye(M, dtype=bool)                        # `if (k === f) continue`
    rsC = np.full((M, N), np.nan); rp = np.full((M, N), np.nan)
    ones = np.ones((M, M), dtype=np.int32)

    def acc(j, sg):                                          # JS 932-938: add (sg=+1) / remove (sg=-1) bar j from every pair's sums
        if j < 1 or j >= N:
            return
        v = valid[:, j]
        if not v.any():
            return
        x = D[:, j]
        m = (v[:, None] & v[None, :]) & offdiag              # focus valid (`rf[i] !== rf[i]` -> return) AND peer valid (`v !== v` -> continue)
        X = np.broadcast_to(x[:, None], (M, M))              # x_f down the rows
        Y = np.broadcast_to(x[None, :], (M, M))              # y_k across the columns
        XX = np.broadcast_to((x * x)[:, None], (M, M))       # `sg * x * x` == ±(x*x): sg*x is an exact sign flip
        YY = np.broadcast_to((x * x)[None, :], (M, M))
        XY = np.multiply.outer(x, x)                         # `sg * x * y` == ±(x*y)
        op = np.add if sg > 0 else np.subtract
        op(Sx, X, out=Sx, where=m); op(Sy, Y, out=Sy, where=m)
        op(Sxx, XX, out=Sxx, where=m); op(Syy, YY, out=Syy, where=m); op(Sxy, XY, out=Sxy, where=m)
        op(nn, ones, out=nn, where=m)

    t0 = time.time()
    for i in range(1, N):
        acc(i - 1, 1); acc(i - 1 - LENS_LOOK, -1)            # JS 940 / 1516: window [i-LENS_LOOK, i-1]
        with np.errstate(invalid="ignore", divide="ignore"):
            n2 = nn.astype(np.float64)
            cov = n2 * Sxy - Sx * Sy; vx = n2 * Sxx - Sx * Sx; vy = n2 * Syy - Sy * Sy   # JS 945
            c2 = np.where((vx > 1e-18) & (vy > 1e-18), cov / np.sqrt(vx * vy), 0.0)       # JS 946
        peer = offdiag & (nn >= CLU_MIN_OVERLAP) & (c2 >= PAIR_CUT)                     # JS 944 / 947 (`c2 < PAIR_CUT` -> continue)
        cnt = peer.sum(axis=1)
        # -- leaderPair's rp (JS 1517-1525): weights c2, values = the peers' DAILY return R[k][i]
        rv = R[:, i]; mk = peer & valid[:, i][None, :]
        sw = _seqsum(np.where(mk, c2, 0.0), axis=1); sr = _seqsum(np.where(mk, c2 * rv[None, :], 0.0), axis=1)
        okp = (cnt >= LENS_MIN_PEERS) & (sw > 0)
        with np.errstate(invalid="ignore", divide="ignore"):
            rp[:, i] = np.where(okp, sr / sw, np.nan)
        # -- the crowd-RS (JS 941-950): weights c2, values = the peers' r126; rows need i >= W and a finite r126
        if i >= W126:
            rv = r126[:, i]; fin = np.isfinite(rv); mk = peer & fin[None, :]
            sw = _seqsum(np.where(mk, c2, 0.0), axis=1); sr = _seqsum(np.where(mk, c2 * rv[None, :], 0.0), axis=1)
            with np.errstate(invalid="ignore", divide="ignore"):
                cr = sr / sw
                val = (1 + rv) / (1 + cr) - 1
            ok = fin & (cnt >= LENS_MIN_PEERS) & (sw > 0) & (cr > -1)
            rsC[:, i] = np.where(ok, val, np.nan)
        if progress is not None and (i % 200 == 0 or i == N - 1):
            progress(f"crowd pass {i}/{N - 1} ({time.time() - t0:.0f}s)")
    return rsC, rp


def _pit_fit(RS, RP, look, minN):
    """JS 4827 _pitFit for every name at once: beta = sxy/sxx over [max(1,t-look), t-1] (both non-null),
    recomputed from scratch per t as the JS does (sequential over the window), null when n < minN;
    residual rr[t] = rs[t] - beta*rp[t] where both are numbers. -> M x N NaN-for-null."""
    M, N = RS.shape
    both = np.isfinite(RS) & np.isfinite(RP)
    with np.errstate(invalid="ignore"):
        P = np.where(both, RP * RS, 0.0)                    # `sxy += x * y` (x = rp, y = rs)
        Q = np.where(both, RP * RP, 0.0)                    # `sxx += x * x`
    rr = np.full((M, N), np.nan)
    for t in range(1, N):
        lo = max(1, t - look)
        if lo >= t:
            continue                                        # empty window: n = 0 < minN
        n = both[:, lo:t].sum(axis=1)
        sxy = _seqsum(P[:, lo:t], axis=1); sxx = _seqsum(Q[:, lo:t], axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            beta = np.where(sxx > 1e-12, sxy / sxx, 0.0)    # `sxx > 1e-12 ? sxy / sxx : 0`
            val = RS[:, t] - beta * RP[:, t]
        rr[:, t] = np.where((n >= minN) & both[:, t], val, np.nan)
    return rr


def _resid_path(rr_row):
    """JS 1531-1533: the residual compounded into a price path — 100 the bar BEFORE the first residual,
    then v *= (1 + rr[i]). Python list with None."""
    N = len(rr_row); px = [None] * N
    v = 100; started = False
    for i in range(1, N):
        r = rr_row[i]
        if r == r:
            if not started:
                px[i - 1] = v; started = True
            v = v * (1 + r); px[i] = v
    return px


def _build_core(U, progress=None):
    """Everything the seven preps read, as a pure function of U (JS 917-927 + the per-name swing series
    the preps derive from it)."""
    stocks = U["stocks"]; N = len(U["dates"]); M = len(stocks)   # `uni = stocks.filter(x => x.px && x.h && x.l)` -> every rec
    log = progress or (lambda s: None)
    PX = _matrix(stocks, "px")
    R, mkt, r126 = _returns(PX)
    atr_lists = [_sw.trail_atr_pct(s["h"], s["l"], s["px"]) for s in stocks]           # JS 923
    ATR = np.array([[np.nan if v is None else v for v in a] for a in atr_lists]) if M else np.zeros((0, N))
    thr2_lists = [[None if v is None else v * 2 for v in a] for a in atr_lists]       # JS 924
    log("crowd pass …")
    rsC, rp = _crowd_pass(R, mkt, r126, progress=log)
    # ---- the swing series the preps need (JS 977, 1084, 1537, 1563 — all 2xATR trailing thresholds)
    log("swing series …")
    sigT = np.zeros((M, N), dtype=np.int8); sigB = np.zeros((M, N), dtype=np.int8); PL = np.full((M, N), np.nan)
    for k, s in enumerate(stocks):
        sigT[k] = _rd.trail_state(s["h"], s["l"], s["px"], thr2_lists[k])["sig"]
        sigB[k] = _rd.break_state(s["h"], s["l"], s["px"], thr2_lists[k])
        pl = _sw.lines(s["h"], s["l"], thr2_lists[k])["pl"]
        PL[k] = [np.nan if v is None else v for v in pl]
    # ---- leaderPair's residual paths + their break signal (JS 1527-1535)
    log("residual fits …")
    rr = _pit_fit(R, rp, LENS_LOOK, LENS_MIN_FIT)          # rs[i] = rf[i] where a number (JS 1528) == R with NaN
    RES = np.full((M, N), np.nan); resSig = np.zeros((M, N), dtype=np.int8)
    for k in range(M):
        px = _resid_path(rr[k])
        RES[k] = [np.nan if v is None else v for v in px]
        rthr = [None if z is None else z * 2 for z in _sw.trail_atr_pct(px, px, px)]   # closes-only ATR (JS 1534)
        resSig[k] = _rd.break_state(px, px, px, rthr)                                # JS 1535
    return {"N": N, "M": M, "R": R, "mkt": mkt, "r126": r126, "ATR": ATR, "rsC": rsC, "rp": rp,
            "sigT": sigT, "sigB": sigB, "PL": PL, "RES": RES, "resSig": resSig,
            "tickers": np.array([s["t"] for s in stocks])}


_NPZ_KEYS = ("R", "mkt", "r126", "ATR", "rsC", "rp", "sigT", "sigB", "PL", "RES", "resSig", "tickers")


def core(U, progress=None):
    """The memoized / disk-cached core for U (the JS's _wildCoreEnsure, minus the async grind — the
    server pays the cold minute once per dataset build)."""
    key = _core_key(U)
    c = _MEMO.get(key)
    if c is not None:
        return c
    fpath = CACHE_DIR / ("wildcore_" + hashlib.sha1(key.encode()).hexdigest()[:16] + ".npz")
    if DISK_CACHE and fpath.exists():
        with np.load(fpath, allow_pickle=False) as z:
            c = {k: z[k] for k in _NPZ_KEYS}
        c["N"] = int(c["R"].shape[1]); c["M"] = int(c["R"].shape[0])
    else:
        c = _build_core(U, progress)
        if DISK_CACHE:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = fpath.with_suffix(".tmp.npz")
            np.savez(tmp, **{k: c[k] for k in _NPZ_KEYS})
            fileio.replace(tmp, fpath)                        # atomic: a reader never sees a half-written core
            _prune_core_cache()
    _MEMO.clear(); _MEMO[key] = c
    return c


CORE_DISK_KEEP = 4                                    # the key carries the dataset mtime, so every daily rebuild strands the previous core (84 MB): size-bounded, newest kept — enough for the sp500/expanded kinds of the current dataset


def _prune_core_cache():
    files = sorted(CACHE_DIR.glob("wildcore_*.npz"), key=lambda f: f.stat().st_mtime, reverse=True)
    for f in files[CORE_DISK_KEEP:]:
        try:
            f.unlink()
        except Exception:
            pass


# ================================================================ _wildPrep (JS 969-1117) ===============


# ================================================================ selftest ==============================
def _ref_one_name(f, R, mkt, r126):
    """The JS oneName (928-951) AND leaderPair's per-focus loop (1504-1526), scalar, line for line in plain
    Python floats — the ground truth the numpy day-major sweep must reproduce bit for bit."""
    M = len(R); N = len(R[0])
    Sx = [0.0] * M; Sy = [0.0] * M; Sxx = [0.0] * M; Syy = [0.0] * M; Sxy = [0.0] * M; nn = [0] * M
    rf = R[f]; out = [float("nan")] * N; rpo = [None] * N

    def acc(i, sg):
        if i < 1 or i >= N or rf[i] != rf[i]:
            return
        x = rf[i] - mkt[i]
        for k in range(M):
            if k == f:
                continue
            v = R[k][i]
            if v != v:
                continue
            y = v - mkt[i]
            Sx[k] += sg * x; Sy[k] += sg * y; Sxx[k] += sg * x * x; Syy[k] += sg * y * y; Sxy[k] += sg * x * y; nn[k] += sg
    for i in range(1, N):
        acc(i - 1, 1); acc(i - 1 - LENS_LOOK, -1)
        sw = 0; sr = 0; cnt = 0                                # leaderPair (1517-1525)
        for k in range(M):
            if k == f or nn[k] < CLU_MIN_OVERLAP:
                continue
            n2 = nn[k]; cov = n2 * Sxy[k] - Sx[k] * Sy[k]; vx = n2 * Sxx[k] - Sx[k] * Sx[k]; vy = n2 * Syy[k] - Sy[k] * Sy[k]
            c2 = cov / math.sqrt(vx * vy) if (vx > 1e-18 and vy > 1e-18) else 0
            if c2 < PAIR_CUT:
                continue
            cnt += 1; rv = R[k][i]
            if rv == rv:
                sw += c2; sr += c2 * rv
        if cnt >= LENS_MIN_PEERS and sw > 0:
            rpo[i] = sr / sw
        if i < W126 or r126[f][i] != r126[f][i]:
            continue
        sw = 0; sr = 0; cnt = 0                                # crowd-RS (942-950)
        for k in range(M):
            if k == f or nn[k] < CLU_MIN_OVERLAP:
                continue
            n2 = nn[k]; cov = n2 * Sxy[k] - Sx[k] * Sy[k]; vx = n2 * Sxx[k] - Sx[k] * Sx[k]; vy = n2 * Syy[k] - Sy[k] * Sy[k]
            c2 = cov / math.sqrt(vx * vy) if (vx > 1e-18 and vy > 1e-18) else 0
            if c2 < PAIR_CUT:
                continue
            cnt += 1; rv = r126[k][i]
            if rv == rv:
                sw += c2; sr += c2 * rv
        if cnt >= LENS_MIN_PEERS and sw > 0:
            cr = sr / sw
            if cr > -1:
                out[i] = (1 + r126[f][i]) / (1 + cr) - 1
    return out, rpo


def _ref_pit_fit(rs, rp, a, b, look, minN):
    """JS 4827 _pitFit, scalar."""
    N = len(rs); rr = [None] * N
    for t in range(a, b + 1):
        sxy = 0; sxx = 0; n = 0
        for i in range(max(1, t - look), t):
            x = rp[i]; y = rs[i]
            if x is None or y is None:
                continue
            sxy += x * y; sxx += x * x; n += 1
        if n < minN:
            continue
        beta = sxy / sxx if sxx > 1e-12 else 0
        if rs[t] is not None and rp[t] is not None:
            rr[t] = rs[t] - beta * rp[t]
    return rr


def _selftest():
    global DISK_CACHE
    DISK_CACHE = False
    _MEMO.clear()
    rng = np.random.default_rng(7)
    same = lambda a, b: (a != a and b != b) or a == b      # NaN == NaN for the purpose of bit-equality
    checks = 0

    # ---- T1: crowd-RS / peer-return by construction on a hand-built returns matrix (no prices): 8 names,
    # A/C/E/G = x, 2x, 4x, x (powers of two -> c2 exactly 1) and B/D/F/H their negatives, interleaved so the
    # equal-weight market factor is EXACTLY 0 (x + -x = 0 pairwise); G's returns are NaN over bars 100..250,
    # so windows overlapping that gap drop it as a peer (nn < CLU_MIN_OVERLAP) -> A has 2 peers -> NaN.
    N = 400; M = 8
    x = np.where(np.arange(N) % 3 == 0, 0.011, -0.007) * (1 + 0.5 * np.sin(np.arange(N) / 7.0))
    x[0] = np.nan
    scale = [1, -1, 2, -2, 4, -4, 1, -1]
    R = np.array([x * s for s in scale]); R[6, 100:251] = np.nan
    mkt = np.zeros(N)
    r126 = np.array([np.where(np.arange(N) >= W126, 0.05 * (k + 1) * (1 + np.cos(np.arange(N) / 11.0)), np.nan) for k in range(M)])
    rsC, rp = _crowd_pass(R, mkt, r126)
    for i in range(1, N):
        # peers of A (row 0): C (k=2), E (k=4), and G (k=6) unless G's overlap in [i-126, i-1] < 30
        gOverlap = sum(1 for j in range(max(1, i - LENS_LOOK), i) if R[6, j] == R[6, j])
        peers = [2, 4] + ([6] if gOverlap >= CLU_MIN_OVERLAP else [])
        expect_rp = float("nan"); expect_rs = float("nan")
        if len(peers) >= LENS_MIN_PEERS:
            sw = 0.0; sr = 0.0
            for k in peers:
                if R[k, i] == R[k, i]:
                    sw += 1.0; sr += 1.0 * float(R[k, i])
            expect_rp = sr / sw if sw > 0 else float("nan")
            if i >= W126:
                sw = 0.0; sr = 0.0
                for k in peers:
                    sw += 1.0; sr += 1.0 * float(r126[k, i])
                cr = sr / sw
                expect_rs = (1 + float(r126[0, i])) / (1 + cr) - 1
        # a NaN focus bar (i where x is NaN: only i=0) contributes nothing; the peer count needs nn >= 30 -> i > 30
        if i <= CLU_MIN_OVERLAP:
            expect_rp = float("nan"); expect_rs = float("nan")
        assert same(rp[0, i], expect_rp), f"T1 rp[A][{i}] {rp[0, i]} != {expect_rp}"
        assert same(rsC[0, i], expect_rs), f"T1 rsC[A][{i}] {rsC[0, i]} != {expect_rs}"
        checks += 2
    # B's peers are D, F, H (c2 = 1 exactly among the negatives too): rp[B] = mean of their returns
    i = 300
    assert same(rp[1, i], (((0.0 + float(R[3, i])) + float(R[5, i])) + float(R[7, i])) / 3.0), "T1 rp[B]"
    checks += 1
    print(f"T1 crowd pass by construction: ok ({checks} checks)")

    # ---- T2: the numpy sweep vs the scalar line-for-line JS on a random universe with gaps — bit-exact
    N = 420; M = 14
    f1 = rng.normal(0, 1, N); f2 = rng.normal(0, 1, N)      # two group factors so the demeaned pairs really correlate (~0.67 within a group)
    rets = np.array([0.02 * (f1 if k < 7 else f2) + 0.01 * rng.normal(0, 1, N) for k in range(M)])
    PX = np.exp(np.cumsum(rets, axis=1)) * 50
    for k in range(M):                                        # holes: a late starter, an early leaver, a mid gap
        if k % 4 == 1:
            PX[k, :rng.integers(5, 200)] = np.nan
        if k % 4 == 2:
            PX[k, rng.integers(250, 400):] = np.nan
        if k % 4 == 3:
            g = rng.integers(50, 300); PX[k, g:g + rng.integers(1, 80)] = np.nan
    R, mkt, r126 = _returns(PX)
    Rl = R.tolist(); ml = mkt.tolist(); r126l = r126.tolist()
    for i in range(1, N):                                     # mkt / R / r126 vs the JS formulas
        s2 = 0; c = 0
        for k in range(M):
            a, b = PX[k, i - 1], PX[k, i]
            rr_ = (b / a - 1) if (a > 0 and b > 0) else float("nan")
            assert same(rr_, R[k, i]), "T2 R"
            if rr_ == rr_:
                s2 += rr_; c += 1
        assert mkt[i] == (s2 / c if c else 0), "T2 mkt"
        if i >= W126:
            for k in range(M):
                a, b = PX[k, i - W126], PX[k, i]
                assert same((b / a - 1) if (a > 0 and b > 0) else float("nan"), r126[k, i]), "T2 r126"
    rsC, rp = _crowd_pass(R, mkt, r126)
    for f in range(M):
        out, rpo = _ref_one_name(f, Rl, ml, r126l)
        for i in range(N):
            assert same(rsC[f, i], out[i]), f"T2 rsC[{f}][{i}] {rsC[f, i]} vs {out[i]}"
            assert same(rp[f, i], float("nan") if rpo[i] is None else rpo[i]), f"T2 rp[{f}][{i}]"
    npeer = int(np.sum(np.isfinite(rp))); nrs = int(np.sum(np.isfinite(rsC)))
    assert npeer > 500 and nrs > 200, f"T2 fixture too thin ({npeer}, {nrs})"   # the fixture must actually exercise the peer path
    rr = _pit_fit(R, rp, LENS_LOOK, LENS_MIN_FIT)
    for f in range(M):
        rs = [None if v != v else v for v in Rl[f]]; rpl = [None if v != v else v for v in rp[f].tolist()]
        ref = _ref_pit_fit(rs, rpl, 1, N - 1, LENS_LOOK, LENS_MIN_FIT)
        for i in range(N):
            assert same(rr[f, i], float("nan") if ref[i] is None else ref[i]), f"T2 rr[{f}][{i}]"
    assert int(np.sum(np.isfinite(rr))) > 300, "T2 residual fixture too thin"
    print(f"T2 numpy sweep == scalar JS port: ok (rp {npeer} cells, rsC {nrs} cells, rr {int(np.sum(np.isfinite(rr)))} cells)")

    print("strategy_wild selftest: ALL OK")


if __name__ == "__main__":
    _selftest()
