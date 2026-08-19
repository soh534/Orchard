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

import hashlib
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

import strategy as E
import dataset_query as dq
import indicators as I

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

_RESEARCH = E.HERE.parent / "researchv2"                                     # `paths` lives there (the local root follows ORCHARD_LOCAL)
if str(_RESEARCH) not in sys.path:
    sys.path.insert(0, str(_RESEARCH))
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
    atr_lists = [I._trail_atr_pct(s["h"], s["l"], s["px"]) for s in stocks]           # JS 923
    ATR = np.array([[np.nan if v is None else v for v in a] for a in atr_lists]) if M else np.zeros((0, N))
    thr2_lists = [[None if v is None else v * 2 for v in a] for a in atr_lists]       # JS 924
    log("crowd pass …")
    rsC, rp = _crowd_pass(R, mkt, r126, progress=log)
    # ---- the swing series the preps need (JS 977, 1084, 1537, 1563 — all 2xATR trailing thresholds)
    log("swing series …")
    sigT = np.zeros((M, N), dtype=np.int8); sigB = np.zeros((M, N), dtype=np.int8); PL = np.full((M, N), np.nan)
    for k, s in enumerate(stocks):
        sigT[k] = I._swing_trail(s["h"], s["l"], s["px"], thr2_lists[k])["sig"]
        sigB[k] = I._swing_break(s["h"], s["l"], s["px"], thr2_lists[k])
        pl = I._swing_lines(s["h"], s["l"], thr2_lists[k])["pl"]
        PL[k] = [np.nan if v is None else v for v in pl]
    # ---- leaderPair's residual paths + their break signal (JS 1527-1535)
    log("residual fits …")
    rr = _pit_fit(R, rp, LENS_LOOK, LENS_MIN_FIT)          # rs[i] = rf[i] where a number (JS 1528) == R with NaN
    RES = np.full((M, N), np.nan); resSig = np.zeros((M, N), dtype=np.int8)
    for k in range(M):
        px = _resid_path(rr[k])
        RES[k] = [np.nan if v is None else v for v in px]
        rthr = [None if z is None else z * 2 for z in I._trail_atr_pct(px, px, px)]   # closes-only ATR (JS 1534)
        resSig[k] = I._swing_break(px, px, px, rthr)                                # JS 1535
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
            os.replace(tmp, fpath)                            # atomic: a reader never sees a half-written core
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
def _gates(c, PXpos):
    """JS 978-985: per-day TOP-QUINTILE bars thrRS / thrATR (sorted ascending, index floor(len*0.8), needs
    >= 50 values; ATR values only for names with px > 0) and the gate matrix G[f, i] = gatePass(f, i)."""
    M, N = c["M"], c["N"]; rsC = c["rsC"]; ATR = c["ATR"]
    thrRS = np.full(N, np.nan); thrATR = np.full(N, np.nan)
    for i in range(1, N):
        col = rsC[:, i]; v = np.sort(col[np.isfinite(col)])
        if v.size >= 50:
            thrRS[i] = v[int(math.floor(v.size * 0.8))]
        col = ATR[:, i]; w2 = np.sort(col[np.isfinite(col) & PXpos[:, i]])
        if w2.size >= 50:
            thrATR[i] = w2[int(math.floor(w2.size * 0.8))]
    with np.errstate(invalid="ignore"):
        G = (ATR >= thrATR[None, :]) & (rsC >= thrRS[None, :])   # every `!= null` / `=== x` term is a NaN comparison -> false
    return thrRS, thrATR, G


def _wild_prep(cfg, U, trail, resting):
    """JS 969: ONE builder for the wild composites — trail picks the base signal (swingTrail .sig vs
    swingBreak), resting picks the mode: False = held state machine (wildLeader / wildPlain), "ladder" |
    "ladder10" = the Livermore share book, True = the resting-stop walk (wildStop)."""
    c = core(U)
    stocks = U["stocks"]; N, M = c["N"], c["M"]
    S = c["sigT"] if trail else c["sigB"]                    # JS 977
    PX = _matrix(stocks, "px"); PXpos = PX > 0                # `uni[f].px[i] > 0`
    thrRS, thrATR, G = _gates(c, PXpos)
    fresh = np.zeros((M, N), dtype=bool)
    fresh[:, 1:] = (S[:, 1:] == 1) & (S[:, :-1] != 1)        # `s3[i] === 1 && s3[i - 1] !== 1`
    tick = [s["t"] for s in stocks]
    THR2 = c["ATR"] * 2                                       # thr2[f][i] (NaN = null)
    rsC = c["rsC"]
    wts = [None] * N

    if not resting:                                           # JS 987-999: the held state machine
        held = np.zeros(M, dtype=bool)
        for i in range(1, N):
            held = (held & (S[:, i] == 1)) | (fresh[:, i] & PXpos[:, i] & G[:, i])   # exit when sig != 1; enter on a fresh gated +1 with px > 0
            on = np.nonzero(held & PXpos[:, i])[0]
            wts[i] = {tick[f]: 1 / len(on) for f in on} if len(on) else None
        return E.Decide(lambda i: wts[i] if (i >= 0 and wts[i]) else CASH)

    if resting == "ladder" or resting == "ladder10":         # JS 1001-1076: THE LIVERMORE LADDER share book
        # math.pow here IS the browser's Math.pow: Chromium calls the platform CRT's pow (ucrtbase.dll), and so
        # does CPython — verified 300/300 on inputs where fdlibm disagrees. (node's static CRT differs by an
        # ulp in ~7% of (1+th0)^k — node is NOT an oracle for the rungs; the browser is.)
        FIX10 = resting == "ladder10"
        SLOTW = 1 / LADDER_SLOTS; CUM = [0.2, 0.4, 0.6, 1.0]
        wts2 = [None] * N; fills = {}; addsLog = {}; buyF = {}
        act = [None] * M
        nAct = 0; cash = 1; eqPrev = 1
        with np.errstate(invalid="ignore"):
            candM = fresh & PXpos & G & (THR2 > 0)            # the per-name candidate test of JS 1055 (minus `!act[f]`)
        for i in range(1, N):
            for f in range(M):                                # exits first, then adds (JS 1017-1047)
                pos = act[f]
                if pos is None:
                    continue
                st2 = stocks[f]
                stopL = pos["L0"] * math.pow(1 + pos["th0"], pos["m"] - 1) if pos["m"] >= 1 else pos["L0"] * (1 - pos["th0"])
                l = st2["l"][i]
                if l is not None and l <= stopL:
                    o = st2["o"][i]
                    fill = o if (o is not None and o < stopL) else stopL
                    fills.setdefault(i, {})[st2["t"]] = fill
                    cash += pos["sh"] * fill                  # the whole stack's shares become cash at the one fill
                    act[f] = None; nAct -= 1
                    continue
                h = st2["h"][i]
                if h is not None:
                    m2 = pos["m"]
                    while h >= pos["L0"] * math.pow(1 + pos["th0"], m2 + 1):
                        m2 += 1
                    if m2 > pos["m"]:
                        pos["m"] = m2
                        while pos["stage"] < 3 and m2 >= pos["stage"] + 1:
                            pos["stage"] += 1
                            stage = pos["stage"]
                            rung = pos["L0"] * math.pow(1 + pos["th0"], stage)
                            o = st2["o"][i]
                            fill = o if (o is not None and o > rung) else rung
                            D = min((CUM[stage] - CUM[stage - 1]) * pos["B"], max(0, cash))
                            px = st2["px"][i]
                            if px is not None and px > 0 and fill > 0 and D > 0:
                                cash -= D; pos["sh"] += D / fill
                                addsLog.setdefault(i, []).append({"tk": st2["t"], "price": fill, "frac": CUM[stage] - CUM[stage - 1], "stage": stage})
                                buyF.setdefault(i, {}).setdefault(st2["t"], []).append({"dw": D / eqPrev, "fill": fill})
            val = 0                                           # JS 1048-1050: value the book at today's closes
            for f in range(M):
                pos = act[f]
                if pos is not None and PXpos[f, i]:
                    val += pos["sh"] * PX[f, i]
            eqNow = cash + val
            cands = [f for f in np.nonzero(candM[:, i])[0].tolist() if act[f] is None]   # JS 1051-1056
            def score(f):                                     # `rsC[f][i] || -9`: NaN and 0 are both falsy
                x = rsC[f, i]
                return -9 if (x != x or x == 0) else x
            cands.sort(key=lambda f: -score(f))               # descending, stable (JS 1057)
            for f in cands:                                   # JS 1058-1067
                if nAct >= LADDER_SLOTS:
                    break
                th0 = LADDER_REF if FIX10 else THR2[f, i]
                B = SLOTW * min(1, LADDER_REF / th0) * eqNow
                D0 = min(0.2 * B, max(0, cash))
                if D0 <= 0:
                    continue
                cash -= D0
                p0 = PX[f, i]
                act[f] = {"L0": p0, "th0": th0, "B": B, "sh": D0 / p0, "stage": 0, "m": 0}
                nAct += 1
            w = {}                                            # JS 1068-1071: the emitted weights are value fractions
            for f in range(M):
                pos = act[f]
                if pos is not None and PXpos[f, i]:
                    w[tick[f]] = pos["sh"] * PX[f, i] / eqNow
            wts2[i] = w if w else None
            eqPrev = eqNow
        return E.Decide(lambda i: wts2[i] if (i >= 0 and wts2[i]) else CASH, fills=fills, adds=addsLog, buyF=buyF)

    # JS 1077-1116: RESTING-STOP mode — identical gated entries, exit = a resting order at the trail level
    PL = c["PL"]
    fills = {}; inWts = [[] for _ in range(N)]
    for f in range(M):
        s3 = S[f].tolist(); st2 = stocks[f]; pl = PL[f]; th2 = THR2[f]
        pxl, ol, ll = st2["px"], st2["o"], st2["l"]
        i = 1
        while i < N:                                          # `for (let i = 1; i < N; i++) { ...; i = xC; }`
            if not (s3[i] == 1 and s3[i - 1] != 1 and PXpos[f, i] and G[f, i]):
                i += 1; continue
            xC = N - 1
            for j in range(i + 1, N):
                if s3[j] != 1:
                    xC = j; break
            peak = pxl[i]; stop = -math.inf
            th0 = th2[i]
            if pl[i] == pl[i]:
                stop = pl[i]
            if th0 == th0 and pxl[i] * (1 - th0) > stop:
                stop = pxl[i] * (1 - th0)
            xR = N; fillR = None                              # N = "never touched"
            for j in range(i + 1, N):
                if stop > -math.inf and ll[j] is not None and ll[j] <= stop:
                    xR = j; fillR = ol[j] if (ol[j] is not None and ol[j] < stop) else stop
                    break
                px = pxl[j]
                if px is None:
                    continue
                if px > peak:
                    peak = px
                th = th2[j]
                if pl[j] == pl[j] and pl[j] > stop:
                    stop = pl[j]
                if th == th and peak * (1 - th) > stop:
                    stop = peak * (1 - th)
            for j in range(i, xR):
                inWts[j].append(f)
            if fillR is not None:
                fills.setdefault(xR, {})[st2["t"]] = fillR
            i = xC                                            # next entry only after the base series has flipped flat
            i += 1                                            # the for-loop's i++
    for i in range(1, N):
        on = [tick[f] for f in inWts[i] if PXpos[f, i]]
        wts[i] = {t: 1 / len(on) for t in on} if on else None  # (a doubled name keeps 1/len(on) with the duplicate counted, as Object.fromEntries does)
    return E.Decide(lambda i: wts[i] if (i >= 0 and wts[i]) else CASH, fills=fills)


def prep_wild_leader(cfg, U):
    return _wild_prep(cfg, U, True, False)


def prep_wild_plain(cfg, U):
    return _wild_prep(cfg, U, False, False)


def prep_wild_ladder(cfg, U):
    return _wild_prep(cfg, U, True, "ladder")


def prep_wild_ladder10(cfg, U):
    return _wild_prep(cfg, U, True, "ladder10")


def prep_wild_stop(cfg, U):
    return _wild_prep(cfg, U, True, True)


# ================================================================ leaderPair (JS 1492-1550) =============
def prep_leader_pair(cfg, U):
    """A name qualifies on a FRESH swing break of its ÷pairwise residual path (JS 1535) while its own price
    trail is ALREADY long (JS 1537); exit is the price trail alone (JS 1538-1547)."""
    c = core(U)
    stocks = U["stocks"]; N, M = c["N"], c["M"]
    sigs = c["resSig"]; pSig = c["sigT"]                      # pSig = swingTrail(h, l, px, 2 x trailAtrPct) == the core's trail sig
    PXpos = _matrix(stocks, "px") > 0
    tick = [s["t"] for s in stocks]
    fresh = np.zeros((M, N), dtype=bool)
    fresh[:, 1:] = (sigs[:, 1:] == 1) & (sigs[:, :-1] != 1)
    wts = [None] * N; holding = np.zeros(M, dtype=bool)
    for i in range(1, N):
        long_ = pSig[:, i] == 1
        holding = (holding & long_) | (fresh[:, i] & long_)   # exit when pSig != 1; enter on FRESH residual break + price ALREADY long
        on = np.nonzero(holding & PXpos[:, i])[0]
        wts[i] = {tick[f]: 1 / len(on) for f in on} if len(on) else None
    return E.Decide(lambda i: wts[i] if (i >= 0 and wts[i]) else CASH)


# ================================================================ swtrailAll (JS 1551-1572) =============
def prep_swtrail_all(cfg, U):
    """Equal weight of every name whose swing break + trail 2xATR is long right now (from bar 0)."""
    c = core(U)
    stocks = U["stocks"]; N, M = c["N"], c["M"]
    S = c["sigT"]; PXpos = _matrix(stocks, "px") > 0
    tick = [s["t"] for s in stocks]
    wts = [None] * N
    for i in range(N):
        on = np.nonzero((S[:, i] == 1) & PXpos[:, i])[0]
        wts[i] = {tick[f]: 1 / len(on) for f in on} if len(on) else None
    return E.Decide(lambda i: wts[i] if (i >= 0 and wts[i]) else CASH)   # JS 1570: wts[i] || CASH (undefined for i<0)


# ================================================================ the registry ==========================
E.register("wildLeader", {"label": "swtrail · ATR-Q5 ∧ crowd-RS20", "basket": True, "noReb": True, "fillClose": True,
                          "warmup": lambda W: LENS_LOOK, "prep": prep_wild_leader})
E.register("wildPlain", {"label": "swbreak · ATR-Q5 ∧ crowd-RS20", "basket": True, "noReb": True, "fillClose": True,
                         "warmup": lambda W: LENS_LOOK, "prep": prep_wild_plain})
E.register("wildLadder", {"label": "ladder 20/20/20/40 · ATR-Q5 + crowd-RS20", "basket": True, "fillClose": True,
                          "warmup": lambda W: LENS_LOOK, "prep": prep_wild_ladder})
E.register("wildLadder10", {"label": "ladder 20/20/20/40 · fixed 10% · ATR-Q5 + crowd-RS20", "basket": True, "fillClose": True,
                            "warmup": lambda W: LENS_LOOK, "prep": prep_wild_ladder10})
E.register("wildStop", {"label": "swtrail-stop · ATR-Q5 ∧ crowd-RS20", "basket": True, "noReb": True, "fillClose": True,
                        "warmup": lambda W: LENS_LOOK, "prep": prep_wild_stop})
E.register("leaderPair", {"label": "leader: ÷pairwise break + price trail", "basket": True, "noReb": True, "fillClose": True,
                          "warmup": lambda W: LENS_LOOK * 2, "prep": prep_leader_pair})
E.register("swtrailAll", {"label": "swing break+trail 2×ATR · whole S&P", "basket": True, "noReb": True, "fillClose": True,
                          "warmup": lambda W: LENS_LOOK, "prep": prep_swtrail_all})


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


def _rig_universe(name, paths):
    """A synthetic universe: paths = [(ticker, closes, wick)] -> rec with px, o = previous close (gap-free),
    h = c*(1+wick), l = c*(1-wick); None outside a path's non-None span. Keyed so no disk cache is touched."""
    N = max(len(c) for _, c, _ in paths)
    stocks = []
    for t, closes, e in paths:
        px = [None] * N; o = [None] * N; h = [None] * N; l = [None] * N
        prev = None
        for i, cl in enumerate(closes):
            if cl is None:
                prev = None; continue
            px[i] = cl; o[i] = prev if prev is not None else cl; h[i] = cl * (1 + e); l[i] = cl * (1 - e); prev = cl
        stocks.append({"t": t, "name": t, "sector": "", "shares": None, "px": px, "o": o, "h": h, "l": l,
                       "vol": [None] * N, "vw": [None] * N, "mfm": [None] * N, "earn": [], "first": 0, "last": N - 1})
    INSTR = {s["t"]: s for s in stocks}
    return {"dates": [f"2020-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(N)], "stocks": stocks, "INSTR": INSTR, "spy": None, "key": "rig:" + name}


def _path(base, legs):
    """closes from a base and (count, per-bar return) legs: c[0] = base, then c *= (1 + r)."""
    out = [base]
    for n, r in legs:
        for _ in range(n):
            out.append(out[-1] * (1 + r))
    return out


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

    # ---- T3: a 3-name price rig. A rises 2%/bar, pulls back 2%x12, rises again and breaks its swing high;
    # B mirrors down; C is flat. Fewer than 50 names -> the top-quintile bars are NaN -> no wild strategy may
    # ever enter (known by construction); at most 2 peers -> crowd-RS NaN everywhere; the residual fits have
    # no peer return -> leaderPair flat; swtrailAll enters A on the hand-derived break bar.
    legsA = [(40, 0.02), (12, -0.02), (25, 0.02), (30, 0.0)]
    U3 = _rig_universe("t3", [("A", _path(100.0, legsA), 0.05), ("B", _path(80.0, [(n, -r) for n, r in legsA]), 0.05), ("C", [50.0] * 108, 0.05)])
    N = len(U3["dates"])
    c3 = core(U3)
    assert not np.isfinite(c3["rsC"]).any() and not np.isfinite(c3["rp"]).any(), "T3 crowd must be empty (< 3 peers)"
    assert not np.isfinite(c3["RES"]).any() and (c3["resSig"] == -1).all(), "T3 residual paths must be empty"
    Ub = len(U3["dates"]) - 1
    for key in ("wildLeader", "wildPlain", "wildLadder", "wildLadder10", "wildStop", "leaderPair"):
        bt = E.backtest(U3, {"strategy": key, "W": 21, "a": 0, "b": Ub, "momN": 20, "momVol": True, "exitStop": "", "exitTime": 0, "exitCool": 0})
        assert all(h == CASH for h in bt["held"]), f"T3 {key} must stay CASH"
        assert not bt["fills"] and not bt["adds"] and not bt["buyF"], f"T3 {key} side channels must be empty"
        assert bt["eq"][Ub] == 1.0, f"T3 {key} eq"
    # swtrailAll: A's swing high = bar 40 (top close 100*1.02^40, wick 1.05x); pullback 2%/bar: the pivot
    # confirms when l = 0.95c <= 0.8*hiP, i.e. 0.98^k <= 0.8842 -> k = 7 (bar 47); the swing low = bar 52's
    # low wick; the rise 2%/bar confirms it when 1.05c >= 1.2*loP -> k = 5 (bar 57); the close breaks the
    # swing high (1.05 * c40) when 0.98^12 * 1.02^k > 1.05 -> k = 15 -> bar 67: sig +1, entry at that close.
    S3 = c3["sigT"][0].tolist()
    assert S3[66] == -1 and S3[67] == 1 and all(v == -1 for v in S3[:67]), f"T3 A trail sig around the break: {S3[60:70]}"
    bt = E.backtest(U3, {"strategy": "swtrailAll", "W": 21, "a": 0, "b": Ub, "momN": 20, "momVol": True, "exitStop": "", "exitTime": 0, "exitCool": 0})
    assert bt["held"][67] == {"A": 1.0} and bt["held"][66] == CASH, f"T3 swtrailAll entry {bt['held'][65:69]}"
    pxA = U3["INSTR"]["A"]["px"]
    assert all(isinstance(bt["held"][i], dict) and set(bt["held"][i]) == {"A"} for i in range(67, Ub + 1)), "T3 A held to the end (flat tail never trips the trail)"
    assert abs(bt["eq"][Ub] / (pxA[Ub] / pxA[67]) - 1) < 1e-12, "T3 swtrailAll equity = A's path from the entry close"
    led = E.ledger(U3, bt); assert abs(led["resid"]) < 1e-12 and led["nLegs"] == 1 and led["nOpen"] == 1, "T3 ledger"
    print("T3 3-name rig: ok (gates NaN -> all wild CASH; crowd empty; swtrailAll enters A at bar 67, rides to the end)")

    # ---- T4: the 52-name gate/ladder rig. 26 (P_j, Q_j) pairs interleaved; P1 (15 names, +1%/bar pattern),
    # P2 (11 names, +2%), Q1 (15, -1%), Q2 (11, -2%) — same up/down PATTERN, so every same-sign pair is a
    # ~1.0 crowd peer and every opposite-sign pair ~-1. Only the 11 P2 names carry wide wicks (5% -> ATR%
    # ~0.10, thr2 ~0.20); everyone else 0.1% (ATR% ~0.011..0.021) -> the ATR top quintile (52 names: index
    # 41 = the 11 largest) is EXACTLY the P2 set. Pattern: 140 up, 9 down, then up 52 (break of the swing
    # high at bar 161 for P2), then down 12, then flat. Hand-derived P2 timeline (L0 = close at 161,
    # th0 = 2xATR at 161 ~ 0.2): rungs L0(1+th0)^k are reached by the HIGH (1.05c) at bars 168 / 177 / 187
    # (stages 1-3, fills AT the rung since the open = previous close sits below it), level 4 at 196
    # (stop -> L0(1+th0)^3), then the 2%/bar decline from bar 202: the resting stop (wildStop, trail level
    # 0.8 x peak close) is touched at bar 210, the ladder's quantized stop at 211, the close-confirmed trail
    # (wildLeader) exits at 213. wildPlain never sees a close below its swing low -> holds to the end.
    pattern = [(140, 1.0), (9, -1.0), (52, 1.0), (12, -1.0), (16, 0.0)]
    paths = []
    for j in range(26):                                       # every P2 name is the SAME animal (same base, same path) — one hand-derived
        s = 2 if j < 11 else 1                                # timeline serves all eleven, and their identical per-day operations commute
        wick = 0.05 if s == 2 else 0.001
        paths.append((f"P{j:02d}", _path(100.0, [(n, 0.01 * s * d) for n, d in pattern]), wick))
        paths.append((f"Q{j:02d}", _path(90.0, [(n, -0.01 * s * d) for n, d in pattern]), 0.001))
    U4 = _rig_universe("t4", paths)
    N = len(U4["dates"]); Ub = N - 1; M = 52
    c4 = core(U4)
    P2 = [2 * j for j in range(11)]                           # the P2 names' indices in uni order (P00, P01, .. P10 at even slots)
    PX = _matrix(U4["stocks"], "px"); PXpos = PX > 0
    thrRS, thrATR, G = _gates(c4, PXpos)
    E_ = 161
    atr_all = sorted(c4["ATR"][:, E_].tolist()); rs_all = sorted(c4["rsC"][:, E_].tolist())
    assert len(rs_all) == 52 and all(v == v for v in rs_all), "T4 every name needs a crowd-RS at the entry bar"
    assert thrATR[E_] == atr_all[41] and thrATR[E_] == min(c4["ATR"][P2, E_]), "T4 ATR bar = the smallest P2 ATR"
    assert thrRS[E_] == rs_all[41] and thrRS[E_] == min(c4["rsC"][P2, E_]), "T4 RS bar = the smallest P2 crowd-RS"
    assert sorted(np.nonzero(G[:, E_])[0].tolist()) == P2, f"T4 gate at {E_} must admit exactly the P2 names: {np.nonzero(G[:, E_])[0]}"
    S4 = c4["sigT"]
    for f in P2:
        assert S4[f, E_ - 1] == -1 and S4[f, E_] == 1, f"T4 P2 trail sig fresh at {E_}"
    P2t = [U4["stocks"][f]["t"] for f in P2]
    cfg = lambda k: {"strategy": k, "W": 21, "a": 0, "b": Ub, "momN": 20, "momVol": True, "exitStop": "", "exitTime": 0, "exitCool": 0}
    # wildLeader: 11 equal weights from 161, exit on the close-confirmed trail at 213
    dec = prep_wild_leader(cfg("wildLeader"), U4)
    assert dec(E_ - 1) == CASH and dec(E_) == {t: 1 / 11 for t in P2t}, "T4 wildLeader entry weights"
    assert set(dec(212)) == set(P2t) and dec(213) == CASH, f"T4 wildLeader trail exit at 213: {dec(212) if dec(212) == CASH else len(dec(212))} / {dec(213)}"
    assert all(dec(i) == CASH for i in range(1, E_)) and all(dec(i) == CASH for i in range(213, N)), "T4 wildLeader nothing else"
    bt = E.backtest(U4, cfg("wildLeader")); led = E.ledger(U4, bt)
    assert abs(led["resid"]) < 1e-12 and led["nLegs"] == 11 and led["nOpen"] == 0, "T4 wildLeader ledger"
    # wildPlain: same entry, no exit (the swing low is far below)
    dec = prep_wild_plain(cfg("wildPlain"), U4)
    assert dec(E_) == {t: 1 / 11 for t in P2t} and set(dec(Ub)) == set(P2t) and dec(E_ - 1) == CASH, "T4 wildPlain holds to the end"
    # wildStop: resting stop at the trail level (0.8 x peak close 2.208 L0) touched at bar 210
    dec = prep_wild_stop(cfg("wildStop"), U4)
    assert set(dec(209)) == set(P2t) and dec(210) == CASH and dec(E_) == {t: 1 / 11 for t in P2t}, "T4 wildStop weights"
    assert list(dec.fills) == [210] and set(dec.fills[210]) == set(P2t), f"T4 wildStop fills {list(dec.fills)}"
    peakC = U4["INSTR"]["P00"]["px"][201]
    for t in P2t:
        assert abs(dec.fills[210][t] / (0.8 * peakC) - 1) < 1e-9, "T4 wildStop fill = trail level"
    bt = E.backtest(U4, cfg("wildStop")); led = E.ledger(U4, bt)
    assert abs(led["resid"]) < 1e-12 and led["nLegs"] == 11 and led["nOpen"] == 0, "T4 wildStop ledger"
    # wildLadder: the first-principles book. Every P2 name is the same animal, so each day's per-name
    # operations are identical and their order does not matter; the rules produce these numbers.
    dec = prep_wild_ladder(cfg("wildLadder"), U4)
    px0 = U4["INSTR"]["P00"]["px"]
    L0 = px0[E_]; th0 = float(c4["ATR"][0, E_] * 2)
    assert 0.19 < th0 < 0.21, f"T4 th0 {th0}"
    SLOTW = 1 / LADDER_SLOTS
    cash = 1
    B = SLOTW * min(1, LADDER_REF / th0) * 1                  # eqNow at entry = 1 (no positions yet)
    D0 = min(0.2 * B, max(0, cash))
    sh = D0 / L0
    for _ in range(11):
        cash -= D0
    assert set(dec(E_)) == set(P2t) and abs(dec(E_)[P2t[0]] - sh * L0 / 1) < 1e-15, "T4 ladder entry weights"
    expect_adds = {}
    book = {"cash": cash, "sh": sh}
    for day, stage, frac in ((168, 1, 0.4 - 0.2), (177, 2, 0.6 - 0.4), (187, 3, 1.0 - 0.6)):
        rung = L0 * math.pow(1 + th0, stage)
        assert px0[day - 1] < rung <= px0[day] * 1.05 and px0[day - 1] * 1.05 < rung, f"T4 rung {stage} must be first reached at bar {day}"
        expect_adds[day] = [{"tk": t, "price": rung, "frac": frac, "stage": stage} for t in P2t]
        Dd = frac * B
        assert 11 * Dd < book["cash"], "T4 cash never binds"
        for _ in range(11):
            book["cash"] -= Dd
        book["sh"] += Dd / rung
    got_adds = {d: [(a["tk"], a["price"], a["frac"], a["stage"]) for a in v] for d, v in dec.adds.items()}
    exp_adds = {d: [(a["tk"], a["price"], a["frac"], a["stage"]) for a in v] for d, v in expect_adds.items()}
    assert got_adds == exp_adds, f"T4 ladder adds\n got {got_adds}\n exp {exp_adds}"
    stopL = L0 * math.pow(1 + th0, 3)                         # m = 4 reached at 196 -> stop one level below the highest reached
    assert px0[195] * 1.05 < L0 * math.pow(1 + th0, 4) <= px0[196] * 1.05, "T4 level 4 reached at 196"
    assert px0[210] * 0.95 > stopL >= px0[211] * 0.95 and px0[210] > stopL, "T4 the low touches the quantized stop at 211, open above it"
    assert list(dec.fills) == [211] and all(dec.fills[211][t] == stopL for t in P2t), f"T4 ladder fills {dec.fills}"
    for _ in range(11):
        book["cash"] += book["sh"] * stopL
    assert dec(211) == CASH and set(dec(210)) == set(P2t), "T4 ladder weights around the exit"
    bt = E.backtest(U4, cfg("wildLadder")); led = E.ledger(U4, bt)
    assert abs(bt["eq"][Ub] / book["cash"] - 1) < 1e-9, f"T4 ladder equity {bt['eq'][Ub]} vs the book {book['cash']}"
    assert abs(led["resid"]) < 1e-9 and led["nLegs"] == 11, f"T4 ladder ledger resid {led['resid']}"
    # wildLadder10: fixed 10% rungs from the same L0 -> level 1 at 1.1 L0 is reached earlier (1.05 x 1.02^k >= 1.1 -> k = 3, bar 164)
    dec = prep_wild_ladder10(cfg("wildLadder10"), U4)
    assert 164 in dec.adds and all(a["price"] == L0 * math.pow(1.1, 1) and a["stage"] == 1 for a in dec.adds[164]), "T4 ladder10 first rung"
    bt = E.backtest(U4, cfg("wildLadder10")); led = E.ledger(U4, bt)
    assert abs(led["resid"]) < 1e-9, "T4 ladder10 ledger"
    for key in ("leaderPair", "swtrailAll"):
        bt = E.backtest(U4, cfg(key)); led = E.ledger(U4, bt)
        assert abs(led["resid"]) < 1e-9, f"T4 {key} ledger"
    print("T4 52-name gate/ladder rig: ok (gate = P2 exactly; entry 161; ladder adds 168/177/187, stop 211; resting stop 210; trail 213)")
    print("strategy_wild selftest: ALL OK")


if __name__ == "__main__":
    _selftest()
