"""The CO-MOVE STRUCTURE and the OWN-MOVES lenses, server-side ([[server-computes-client-renders]]).

Ported, line for line and bit-exact, from the browser's JS (deleted from viz/index.html 2026-08-18 after the
in-page parity harness matched every value; the recorded fixture in viz/parity.js "comove/own" pins them now):
  (2026-09-04: the residual-correlation structure, its broad/tight/community cuts, the vintage grid and the
  lenses built on them were RETIRED - one clustering algorithm remains, the world tree below. The lines that
  follow describe the retired parts' history and stay as the record of what the ports were checked against.)
  _cmvCompute(wa, wb)   -> structure(U, wa, wb): the residual-correlation matrix over the S&P members that
                        priced through [wa..wb], the average-linkage dendrogram cut at CLU_CUT (broad clusters,
                        cName) and CLU_TIGHT (tight cores, tName), the deterministic Louvain communities on the
                        >= PAIR_CUT graph (mName), medoid names, the drawing edges, the colored anchor angles;
  _clusterUniverse + _pitGrid/_pitKey -> vintages(U): the point-in-time peer vintages (a fixed grid of absolute
                        bar indices, LENS_STRIDE apart, each a LENS_LOOK-bar clustering);
  ownInst / _ownAllFactors / _pitInst / _pairInst -> own_series(U, tk, kind): the closes-only residual price path
                        for kind = rspy | rall | rclu | rpair, anchored exactly as the JS anchored it; served as
                        candles through candles.candles(..., own=kind) — the ONE candle path, so /candles,
                        /indicators and the Signal test all read the same own series.

Arithmetic order is the JS's: sequential sums where the JS accumulated (np.add.accumulate, never a pairwise
np.sum), Float32Array storage reproduced by rounding through float32 (comparisons stay in double), Math.log
reproduced by a port of fdlibm's log (V8's ieee754::log — the UCRT log differs in the last bit on ~1% of
inputs, measured), Number.prototype.toFixed reproduced (exact-decimal, ties away from zero).

Every free parameter is the JS's, under the JS's name ("no magic numbers"). Caches: the vintages on disk under
.local/cache/comove (keyed by the CONTENT of the window they cluster — tickers + the px slice — so a rebuilt
dataset can never read a stale vintage), the structure per (dataset, window) on disk + memory, the own series
per (dataset, ticker, lens) in memory.
"""

import base64
import hashlib
import json
import math
import os
import sys
import threading
import time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import numpy as np

import candles as _c
import strategy as E
import strategy_wild as EW
import indicators as I

# ---- THE LENS PARAMETERS (index.html ~3102-3117), same names, same values ------------------------------
SESSIONS_PER_YEAR = 252
LENS_LOOK = SESSIONS_PER_YEAR // 2          # 126
LENS_STRIDE = SESSIONS_PER_YEAR // 12       # 21
LENS_MIN_PEERS = 3
LENS_MIN_FIT = 30
LENS_MIN_FIT_ALL = 60
CLU_CUT = 0.80
PAIR_CUT = 0.38
CLU_MIN_OVERLAP = 30
CLU_MIN_GROUP = 3
CMV_MIN_OVERLAP = 40                        # index.html 4457: the co-move MATRIX's overlap floor is the literal 40, not CLU_MIN_OVERLAP (30) — kept apart on purpose

from paths import DERIVED
CACHE_DIR = DERIVED / "comove"                      # .local/derived: disposable, rebuilt from the store
DISK_CACHE = True                           # the rigs flip this off
_seqsum = EW._seqsum


# ================================================================ JS-arithmetic helpers ==================
def _f32(a):
    """A double rounded through float32 and back — what storing into a Float32Array and reading it does."""
    return np.asarray(a, dtype=np.float64).astype(np.float32).astype(np.float64)


def js_tofixed(x, d=2):
    """Number.prototype.toFixed(d): the exact decimal expansion of the double, rounded to d places with ties
    to the LARGER magnitude (the spec's "pick the larger n" on |x|); Python's format() rounds ties to even."""
    x = float(x)
    if x != x or math.isinf(x):
        return str(x)
    s = "-" if x < 0 else ""
    q = Decimal(abs(x)).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP)
    return s + f"{q:.{d}f}"


_LN2_HI = 6.93147180369123816490e-01
_LN2_LO = 1.90821492927058770002e-10
_LG = (6.666666666666735130e-01, 3.999999999940941908e-01, 2.857142874366239149e-01, 2.222219843214978396e-01,
       1.818357216161805012e-01, 1.531383769920937332e-01, 1.479819860511658591e-01)


def v8_log(x):
    """Math.log bit for bit: fdlibm's __ieee754_log (V8's base::ieee754::log), vectorized over float64. Only
    the +,-,*,/ of doubles and a mantissa/exponent split, so it is reproducible anywhere IEEE is. Positive
    normal finite inputs (a price ratio); anything else -> NaN. Verified 0 mismatches vs node on 350k ratios."""
    x = np.asarray(x, dtype=np.float64)
    out = np.full(x.shape, np.nan)
    ok = np.isfinite(x) & (x >= 2.2250738585072014e-308)
    if not ok.any():
        return out
    xv = x[ok]
    bits = xv.view(np.uint64)
    hx = (bits >> np.uint64(32)).astype(np.int64)
    k = (hx >> 20) - 1023
    hx = hx & 0x000FFFFF
    i = (hx + 0x95F64) & 0x100000
    newhi = (hx | (i ^ 0x3FF00000)).astype(np.uint64)
    xn = ((bits & np.uint64(0xFFFFFFFF)) | (newhi << np.uint64(32))).view(np.float64)
    k = k + (i >> 20)
    f = xn - 1.0
    dk = k.astype(np.float64)
    small = ((2 + hx) & 0x000FFFFF) < 3
    R_s = f * f * (0.5 - 0.33333333333333333 * f)
    small_k0 = f - R_s
    small_kn = dk * _LN2_HI - ((R_s - dk * _LN2_LO) - f)
    small_zero_kn = dk * _LN2_HI + dk * _LN2_LO
    s = f / (2.0 + f)
    z = s * s
    ii = hx - 0x6147A
    w = z * z
    j = 0x6B851 - hx
    t1 = w * (_LG[1] + w * (_LG[3] + w * _LG[5]))
    t2 = z * (_LG[0] + w * (_LG[2] + w * (_LG[4] + w * _LG[6])))
    ii = ii | j
    R = t2 + t1
    hfsq = 0.5 * f * f
    a_k0 = f - (hfsq - s * (hfsq + R))
    a_kn = dk * _LN2_HI - ((hfsq - (s * (hfsq + R) + dk * _LN2_LO)) - f)
    b_k0 = f - s * (f - R)
    b_kn = dk * _LN2_HI - ((s * (f - R) - dk * _LN2_LO) - f)
    k0 = (k == 0)
    main = np.where(ii > 0, np.where(k0, a_k0, a_kn), np.where(k0, b_k0, b_kn))
    sm = np.where(f == 0.0, np.where(k0, 0.0, small_zero_kn), np.where(k0, small_k0, small_kn))
    out[ok] = np.where(small, sm, main)
    return out


def _px_matrix(recs):
    """M x N float64 of px, NaN where the browser has null (strategy_wild._matrix)."""
    return EW._matrix(recs, "px")


def _u_key(U):
    """The universe's identity for the memory caches (strategy_wild's core key: dataset mtime + kind/floor + shape)."""
    return EW._core_key(U)


# ================================================================ the residual-correlation core =========
def _log_returns(PX, wa, wb):
    """index.html 4429-4432 / 3128: r[i-wa-1] = Math.log(px[i]/px[i-1]) for i in wa+1..wb where both > 0, NaN
    else; -> M x T and the per-row finite count."""
    with np.errstate(invalid="ignore", divide="ignore"):
        A, B = PX[:, wa:wb], PX[:, wa + 1:wb + 1]
        ok = (A > 0) & (B > 0)
        R = np.where(ok, v8_log(np.where(ok, B / A, 1.0)), np.nan)
    return R, ok.sum(axis=1)


def _zscores(R, remove_mkt=True):
    """index.html 4436-4448 / 3133-3144: mkt[t] = mean over names of the finite log returns (sequential over k;
    0 if none); per name: o = r - mkt on its finite days, mu/sd over those days (sequential over t),
    z = (o - mu)/sd on them and 0 elsewhere (sd = 0 -> 1). -> Z (M x T float64), NF (M x T bool).
    remove_mkt=False clusters RAW returns — the WORLD tree's root (world_hierarchy.md): there is nothing
    above the world to remove, and removing the equity tide would erase exactly the stock-bond-gold
    structure the instrument exists to show. Inside a node the same call with remove_mkt=True subtracts
    the day-mean of THAT NODE's members = the parent-composite factor — the recursive one-law residual."""
    fin = np.isfinite(R)
    c = fin.sum(axis=0)
    sm = _seqsum(np.where(fin, R, 0.0), axis=0)
    mkt = np.where(c > 0, sm / np.maximum(c, 1), 0.0) if remove_mkt else np.zeros(R.shape[1])
    O = np.where(fin, R - mkt[None, :], 0.0)
    cnt = fin.sum(axis=1).astype(np.float64)
    mu = _seqsum(O, axis=1) / np.maximum(cnt, 1)                       # `mu /= c` (cmv) / `mu /= c || 1` (cluster) — c >= the gate here, so identical
    D = np.where(fin, O - mu[:, None], 0.0)
    sd = np.sqrt(_seqsum(D * D, axis=1) / np.maximum(cnt, 1))
    sd = np.where(sd == 0, 1.0, sd)                                     # `Math.sqrt(sd / c) || 1`
    Z = np.where(fin, D / sd[:, None], 0.0)
    return Z, fin


def _corr_matrix(Z, NF, min_overlap):
    """index.html 4449-4460 / 3145-3155: for every pair a<b, dot = Σ_t za[t]*zb[t] (sequential over t), n2 = the
    overlap count; cc = clamp(dot/n2, -1, 1) if n2 >= min_overlap else 0. -> the DOUBLE cc matrix (symmetric,
    diagonal 1 — the callers round it as their Float32Array did)."""
    M, T = Z.shape
    C = np.eye(M)
    NFi = NF.astype(np.int64)
    for a in range(M - 1):
        prod = Z[a][None, :] * Z[a + 1:]
        dot = _seqsum(prod, axis=1)
        n2 = (NFi[a][None, :] & NFi[a + 1:]).sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            cc = np.where(n2 >= min_overlap, np.clip(dot / np.maximum(n2, 1), -1.0, 1.0), 0.0)
        C[a, a + 1:] = cc
        C[a + 1:, a] = cc
    return C


def _medoid(g, C):
    """index.html 4354 cmvMedoid: the member with the highest mean correlation to its groupmates (sequential
    sum over the group order, strict > so the FIRST maximum wins); a 1-member group averages 0."""
    med, avg = g[0], -2.0
    for k in g:
        s = 0.0
        for j in g:
            if j != k:
                s += C[k, j]
        a = s / (len(g) - 1) if len(g) > 1 else 0.0
        if a > avg:
            avg, med = a, k
    return med, avg


# ================================================================ average linkage, two ports ============
def _avg_link_memo(DM, M):
    """index.html 3156-3186 (_clusterUniverse's clustering): the SAME greedy average linkage with a memoized
    per-row nearest neighbour (bJ/bD) — ported with its exact update rules (rowBest on a merged/moved
    neighbour, else the cheap `DM[k][ba] < min(bD[k], CLU_CUT)` test), so its tie behaviour is the JS's.
    -> gid (M,) int32: group id per slot, groups numbered by surviving slot order."""
    alive = np.ones(M, dtype=bool)
    size = np.ones(M, dtype=np.int64)
    mem = [[k] for k in range(M)]
    bJ = np.full(M, -1, dtype=np.int64)
    bD = np.full(M, np.inf)
    ar = np.arange(M)
    noself = ~np.eye(M, dtype=bool)

    def row_best(rows):                                # rowBest(a) for a set of rows: first b (asc) with the smallest DM[a][b] among alive b != a, if < CLU_CUT
        if not len(rows):
            return
        vals = np.where(alive[None, :] & noself[rows], DM[rows], np.inf)
        j = np.argmin(vals, axis=1)
        d = vals[np.arange(len(rows)), j]
        hit = d < CLU_CUT
        bJ[rows] = np.where(hit, j, -1)
        bD[rows] = np.where(hit, d, np.inf)

    row_best(ar)
    while True:
        vals = np.where(alive & (bJ >= 0), bD, np.inf)
        ba = int(np.argmin(vals))
        if not np.isfinite(vals[ba]):
            break                                      # nothing left below the cut — the partition is final
        bb = int(bJ[ba])
        na, nb = int(size[ba]), int(size[bb])
        ks = alive & (ar != ba) & (ar != bb)
        dd = _f32((na * DM[ba, ks] + nb * DM[bb, ks]) / (na + nb))
        DM[ba, ks] = dd
        DM[ks, ba] = dd
        mem[ba] = mem[ba] + mem[bb]
        mem[bb] = None
        size[ba] = na + nb
        alive[bb] = False
        row_best(np.array([ba]))
        others = alive & (ar != ba)
        redo = others & ((bJ == ba) | (bJ == bb))
        cheap = others & ~redo & (DM[:, ba] < np.minimum(bD, CLU_CUT))
        row_best(ar[redo])
        bD[cheap] = DM[cheap, ba]
        bJ[cheap] = ba
    gid = np.full(M, -1, dtype=np.int32)
    g = 0
    for k in range(M):
        if alive[k] and mem[k] is not None:
            for j in mem[k]:
                gid[j] = g
            g += 1
    return gid


# ================================================================ Louvain (index.html 4364) ===============
# ================================================================ structure(U, wa, wb) ====================


def _struct_key(U, wa, wb):
    return f"{_u_key(U)}|{wa}|{wb}"




# ================================================================ PIT vintages (index.html 3122-3229) ====


# ================================================================ the own-moves lenses ==================
def _simple_rets(px):
    """rs[i] = px[i]/px[i-1] - 1 where both > 0 (index.html 3287 / 3352 / 3013), None else; rs[0] = None."""
    N = len(px)
    out = [None] * N
    for i in range(1, N):
        a, b = px[i - 1], px[i]
        if a is not None and b is not None and a > 0 and b > 0:
            out[i] = b / a - 1
    return out


def _d_ret(arr, i):
    """index.html 2091 _dRet: arr[i]/arr[i-1] - 1 when both present and arr[i-1] > 0 (arr[i] itself unchecked)."""
    if i < 1 or i >= len(arr):
        return None
    a, b = arr[i - 1], arr[i]
    return (b / a - 1) if (b is not None and a is not None and a > 0) else None


def _pit_fit_1(rs, rp, a, b, look, minN):
    """index.html _pitFit for ONE series over t in [a..b]: beta = sxy/sxx over the STRICTLY PAST window
    [max(1,t-look), t-1] (both non-null; sequential sums; 0 when sxx <= 1e-12), written only when n >= minN;
    rr[t] = rs[t] - beta*rp[t] where both are numbers. -> (betaAt, rr) full-length lists.
    (strategy_wild._pit_fit is the all-names matrix variant of the same fit, without the beta series.)"""
    N = len(rs)
    RS = np.array([np.nan if v is None else v for v in rs], dtype=np.float64)
    RP = np.array([np.nan if v is None else v for v in rp], dtype=np.float64)
    both = np.isfinite(RS) & np.isfinite(RP)
    with np.errstate(invalid="ignore"):
        P = np.where(both, RP * RS, 0.0)
        Q = np.where(both, RP * RP, 0.0)
    betaAt = [None] * N; rr = [None] * N
    for t in range(max(a, 1), min(b, N - 1) + 1):
        lo = max(1, t - look)
        n = int(both[lo:t].sum()) if lo < t else 0
        if n < minN:
            continue
        sxy = float(_seqsum(P[lo:t], axis=0)); sxx = float(_seqsum(Q[lo:t], axis=0))
        beta = sxy / sxx if sxx > 1e-12 else 0.0
        betaAt[t] = beta
        if both[t]:
            rr[t] = float(RS[t] - beta * RP[t])
    return betaAt, rr


def _anchored_path(rr, base_px):
    """index.html 3335-3341 / 3368-3378: px[first-1] = the REAL close before the first residual, then
    v *= (1 + rr[i]) on residual bars; a bar without a residual is LEFT None (the line breaks).
    -> (px, first, gaps) — gaps = bars >= first with a real close but no residual."""
    N = len(rr)
    first = -1
    for i in range(1, N):
        if rr[i] is not None:
            first = i
            break
    if first < 1:
        return None, -1, 0
    px = [None] * N
    v = base_px[first - 1]
    px[first - 1] = v
    gaps = 0
    for i in range(first, N):
        if rr[i] is not None:
            v = v * (1 + rr[i]); px[i] = v
        elif base_px[i] is not None:
            gaps += 1
    return px, first, gaps


def _last_beta(betaAt):
    for i in range(len(betaAt) - 1, -1, -1):
        if betaAt[i] is not None:
            return betaAt[i]
    return None


def _js_num(x):
    """`+x.toFixed(2)`: the 2-place decimal parsed back to a Number."""
    return float(js_tofixed(x, 2))


def base_record(U, tk):
    """The browser's INSTR[tk]: a member's survivorship-masked record, BENCH.SPY (o + px), RSP, or the RAW
    /series record for any other dataset name (chart-only extras). None if the dataset lacks it."""
    rec = U["INSTR"].get(tk)
    if rec is not None:
        return rec
    return E.raw_rec(tk)


def own_rspy(U, base):
    """index.html ownInst(base, "rspy"): B = SPY's cumulative index (from _dRet), scale(i) = B[first]/B[i],
    every close × its scale (null stays null); anchored at the stock's FIRST bar."""
    spy = U["spy"]["px"] if U.get("spy") else None
    if spy is None:
        return {"none": "no SPY series"}
    px = base["px"]; N = len(px)
    first = next((i for i, v in enumerate(px) if v is not None), -1)
    if first < 0:
        return {"none": "no prices"}
    B = [0.0] * N; b = 1.0
    for i in range(N):
        r = _d_ret(spy, i)
        if r is not None:
            b = b * (1 + r)
        B[i] = b
    out = [None if v is None else v * (B[first] / B[i]) for i, v in enumerate(px)]
    return {"px": out, "first": first}


def own_rpair(U, base, t):
    """index.html _pairInst(base, t): the stock's OWN neighbourhood re-struck every bar — rolling running sums
    against every other member (window [i-LENS_LOOK, i-1], market = the leave-self-out equal-weight mean),
    Pearson correlation, weights = c2 where c2 >= PAIR_CUT (else 0), the correlation-weighted peer return when
    >= LENS_MIN_PEERS co-movers, _pitFit, the anchored path. -> {px, first, betas, pair} or {none}.
    (strategy_wild._crowd_pass runs the same rolling sums for leaderPair, but with the ALL-names market — the
    JS's _pairInst subtracts the market of the peers only, so the numbers differ and it is not reused.)"""
    px = base["px"]; N = len(px)
    rs = _simple_rets(px)
    peers = [s for s in U["stocks"] if s.get("px") and s["t"] != t]
    M = len(peers)
    if M < 20:
        return {"none": "fewer than 20 candidate peers"}
    ptk = [s["t"] for s in peers]
    PXk = _px_matrix(peers)
    with np.errstate(invalid="ignore", divide="ignore"):
        A, B = PXk[:, :-1], PXk[:, 1:]
        ok = (A > 0) & (B > 0)
        RK = np.full((M, N), np.nan); RK[:, 1:] = np.where(ok, B / A - 1, np.nan)
    valid = np.isfinite(RK)
    sm = _seqsum(np.where(valid, RK, 0.0), axis=0); cnt = valid.sum(axis=0)
    mkt = np.where(cnt > 0, sm / np.maximum(cnt, 1), 0.0); mkt[0] = 0.0
    RS = np.array([np.nan if v is None else v for v in rs])
    Sx = np.zeros(M); Sy = np.zeros(M); Sxx = np.zeros(M); Syy = np.zeros(M); Sxy = np.zeros(M); nn = np.zeros(M, dtype=np.int64)
    ones = np.ones(M, dtype=np.int64)
    W = LENS_LOOK

    def acc(i, sg):
        if i < 1 or i >= N or not np.isfinite(RS[i]):
            return
        x = RS[i] - mkt[i]
        m = valid[:, i]
        y = np.where(m, RK[:, i] - mkt[i], 0.0)
        op = np.add if sg > 0 else np.subtract
        op(Sx, np.full(M, x), out=Sx, where=m); op(Sy, y, out=Sy, where=m)
        op(Sxx, np.full(M, x * x), out=Sxx, where=m); op(Syy, y * y, out=Syy, where=m); op(Sxy, x * y, out=Sxy, where=m)
        op(nn, ones, out=nn, where=m)

    rp = [None] * N; nAt = [0] * N; latest = []
    for i in range(1, N):
        acc(i - 1, +1); acc(i - 1 - W, -1)
        n2 = nn.astype(np.float64)
        with np.errstate(invalid="ignore", divide="ignore"):
            cov = n2 * Sxy - Sx * Sy; vx = n2 * Sxx - Sx * Sx; vy = n2 * Syy - Sy * Sy
            c2 = np.where((vx > 1e-18) & (vy > 1e-18), cov / np.sqrt(vx * vy), 0.0)
        c2 = np.where(nn >= CLU_MIN_OVERLAP, c2, 0.0)
        w = np.where(c2 >= PAIR_CUT, c2, 0.0)
        w = np.where(nn >= CLU_MIN_OVERLAP, w, 0.0)
        pos = w > 0
        cnt_i = int(pos.sum())
        nAt[i] = cnt_i
        rv = RK[:, i]; mk = pos & valid[:, i]
        sw = float(_seqsum(np.where(mk, w, 0.0), axis=0)); sr = float(_seqsum(np.where(mk, w * rv, 0.0), axis=0))
        if cnt_i >= LENS_MIN_PEERS and sw > 0:
            rp[i] = sr / sw
        if i == N - 1:
            latest = [{"t": ptk[k], "c": float(w[k])} for k in range(M) if w[k] > 0]
            latest.sort(key=lambda z: -z["c"])
    betaAt, rr = _pit_fit_1(rs, rp, 1, N - 1, W, LENS_MIN_FIT)
    out, first, _gaps = _anchored_path(rr, px)
    if out is None:
        return {"none": "no co-mover above " + js_tofixed(PAIR_CUT, 2) + " anywhere in its history"}
    lb = _last_beta(betaAt)
    return {"px": out, "first": first, "betas": [_js_num(lb) if lb is not None else "?"],
            "pair": {"cut": PAIR_CUT, "look": W, "first": first, "nAt": nAt, "betaAt": betaAt, "latest": latest}}


OWN_KINDS = ("rspy", "rpair")
_OWN = {}                                              # (universe, ticker, lens) -> own_series result: /candles, /indicators and the Signal test each ask for the same series (rpair is ~0.3s of rolling sums)


def own_series(U, tk, kind, progress=None):
    """The closes-only own-moves path of tk under lens `kind` (rspy | rpair): {kind, t, px (full calendar, None
    where undefined), first, betas, + the lens's metadata (rpair: pair)} — or {kind, t, none: <why>} when the
    lens is UNDEFINED for the name (the browser then shows that reason; nothing is fabricated). Intraday has no
    own-moves: the caller refuses it. Memoized per (universe, ticker, lens)."""
    tk = tk.upper().replace(".", "-")
    if kind not in OWN_KINDS:
        raise ValueError(f"unknown own-moves lens {kind!r} (rspy|rpair)")
    key = f"{_u_key(U)}|{tk}|{kind}"
    hit = _OWN.get(key)
    if hit is not None:
        return hit
    base = base_record(U, tk)
    if base is None or not base.get("px"):
        raise ValueError(f"{tk}: not in the dataset")
    if kind == "rspy":
        r = own_rspy(U, base)
    else:
        r = own_rpair(U, base, tk)
    r["kind"] = kind; r["t"] = tk
    if len(_OWN) >= 32:
        _OWN.pop(next(iter(_OWN)))
    _OWN[key] = r
    return r


def lens_universe():
    """The ONE peer universe of the pairwise lens: strategy.universe() — the S&P members' survivorship-masked
    records + SPY (the browser's `stocks` / INSTR / BENCH.SPY)."""
    return E.universe()


def own_candles(tk, kind, res, start=None, end=None, progress=None, U=None):
    """candles.candles(tk, res, own=kind): the own path as CLOSES-ONLY candles through candles.closes_candles —
    the same resampler (1W Monday-week / 1M calendar-month keys) every daily-family candle rides — carrying the
    stock's RAW session volume (a fact of the sessions the path rides on; o/h/l/vw stay null: a residual has
    no intrabar truth). Intraday res is an error: dividing daily benchmarks into minute bars would fake
    precision. An undefined lens (own_meta(...)['none']) serves NO candles."""
    if res not in _c.DAILY_RES:
        raise ValueError("own-moves are daily-family only (1D/1W/1M): a residual has no intrabar truth")
    if U is None:
        U = lens_universe()
    r = own_series(U, tk, kind, progress)
    px = r.get("px")
    if px is None:
        return []
    base = base_record(U, r["t"])
    return _c.closes_candles(U["dates"], [(i, v) for i, v in enumerate(px) if v is not None], res, start, end, vols=base.get("vol"))


def own_meta(tk, kind, U=None):
    """The lens's metadata for the header badge / crosshair (everything own_series returns but the path):
    {kind, t, first, betas, none?, rpair: pair}."""
    if U is None:
        U = lens_universe()
    return {k: v for k, v in own_series(U, tk, kind).items() if k != "px"}


# ================================================================ rigs (python viz/comove.py) ============
def _rig_dates(N):
    """N consecutive weekdays from 2020-01-06 (real ISO dates: the resampler keys weeks and months by them)."""
    import datetime as dt
    out, d = [], dt.date(2020, 1, 6)
    while len(out) < N:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def _rig_universe(names, PX, dates=None, sectors=None, shares=1e6, spy=None):
    """A hand-built universe: names x N prices (None allowed) -> the U shape strategy.universe() returns."""
    M, N = len(names), len(PX[0])
    dates = dates or _rig_dates(N)
    stocks = []
    for k, t in enumerate(names):
        px = [None if (v is None or v != v) else float(v) for v in PX[k]]
        stocks.append({"t": t, "name": t, "sector": (sectors or {}).get(t, "S"), "shares": shares, "px": px,
                       "o": px, "h": px, "l": px, "vol": [1.0] * N, "vw": px})
    INSTR = {s["t"]: s for s in stocks}
    spyrec = None
    if spy is not None:
        spyrec = {"t": "SPY", "o": list(spy), "px": list(spy)}
        INSTR["SPY"] = spyrec
    h = hashlib.sha1(np.ascontiguousarray(_px_matrix(stocks)).tobytes())     # the rig's identity = its CONTENT: same-shape rigs never share a memo
    if spyrec is not None:
        h.update(np.asarray([float("nan") if v is None else float(v) for v in spy], dtype="f8").tobytes())
    return {"dates": dates, "stocks": stocks, "INSTR": INSTR, "spy": spyrec, "kind": "rig", "floor": 0.0, "key": "rig|" + "|".join(names) + f"|{N}|" + h.hexdigest()[:12]}


def _selftest():
    global DISK_CACHE
    DISK_CACHE = False
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL ") + name + (("  " + note) if note else ""))

    # (0) the JS-arithmetic helpers, by known values
    chk("toFixed ties away from zero (0.125 -> 0.13, -0.125 -> -0.13), 1.005 -> 1.00 (binary below the tie)",
        js_tofixed(0.125) == "0.13" and js_tofixed(-0.125) == "-0.13" and js_tofixed(1.005) == "1.00" and js_tofixed(0.5) == "0.50")
    lg = v8_log(np.array([2.0, 0.5, 1.0000001, 123456.789, 1e-5]))
    chk("v8_log == Math.log on pinned values (node 22)",
        lg.tolist() == [0.6931471805599453, -0.6931471805599453, 9.999999505838704e-8, 11.723646487185881, -11.512925464970229])
    chk("float32 round trip: 0.1 -> 0.10000000149011612", _f32(0.1) == 0.10000000149011612)

    # (1) THE TREE by construction: T = 250 days. A, B, C share a hidden factor (B IS the factor -> the medoid); D and E
    # move against each other; Z00..Z24 are independent noise. F prices only 10 days -> below the gate -> counted in
    # ngate, never glued in. The root clusters RAW returns: {A,B,C} must come out as one mass, nothing else may join it.
    rng = np.random.default_rng(7)
    N = 251
    f = rng.normal(0, 0.02, N); g = rng.normal(0, 0.02, N)
    def path(rets, p0=100.0):
        out = [p0]
        for r in rets[1:]:
            out.append(out[-1] * (1 + r))
        return out
    A = path(f + rng.normal(0, 0.004, N)); B = path(f); Cc = path(f + rng.normal(0, 0.004, N))
    D = path(g); Ee = path(-g + rng.normal(0, 0.003, N))
    F = [None] * (N - 10) + path(rng.normal(0, 0.01, 10))
    Zs = [path(rng.normal(0, 0.02, N)) for _ in range(25)]
    U = _rig_universe(["A", "B", "C", "D", "E", "F"] + [f"Z{k:02d}" for k in range(25)], [A, B, Cc, D, Ee, F] + Zs)
    t = world_tree(U, 0, N - 1)
    root = t["root"]; mem = _wt_members(root)
    abc = [c for c in root["children"] if sorted(mem[c["id"]]) == ["A", "B", "C"]]
    others = [c for c in root["children"] if not abc or c is not abc[0]]
    chk("tree: {A,B,C} is ONE mass at the root, its medoid B (the factor itself); no other mass holds any of them",
        len(abc) == 1 and abc[0]["medoid"] == "B" and not any(set(mem[c["id"]]) & {"A", "B", "C"} for c in others), str([(c["id"], mem[c["id"]]) for c in root["children"]]))
    chk("gate: F (9 finite returns < gate) is counted in ngate and is in NO node's members", root.get("ngate", 0) >= 1 and all("F" not in v for v in mem.values()))

    def walk(nd, acc):
        acc.append(nd)
        for c in nd.get("children", []):
            walk(c, acc)
        return acc
    allnd = walk(root, [])
    chk("every node with 2+ objects carries xy for every object (children then atoms), finite",
        all(len(nd.get("xy", [])) == len(nd.get("children", [])) + len(nd.get("atoms", [])) and all(math.isfinite(p[0]) and math.isfinite(p[1]) for p in nd.get("xy", []))
            for nd in allnd if len(nd.get("children", [])) + len(nd.get("atoms", [])) >= 2))
    chk("the tree partitions its measured atoms: the root's members = every node's atoms exactly once",
        sorted(mem[root["id"]]) == sorted(sum((nd.get("atoms", []) for nd in allnd), [])) and len(set(mem[root["id"]])) == len(mem[root["id"]]))
    # (1a2) IDENTITY: over a window short enough to leave several weekly frames, the rig's {A,B,C} cluster is together in every
    # frame -> its name is one of A/B/C (dollar volume breaks the tie), its core is exactly A,B,C, persistence 1, the run = every frame
    L2 = max(41, min(63, (N - 1) // 2)); wa2 = N - 1 - L2
    cn = cluster_names(U, wa2, N - 1, 5)
    own2 = _wt_own(world_tree(U, wa2, N - 1)["root"])
    abc_id = next((nid for nid, at in own2.items() if {"A", "B", "C"} <= set(at)), None)   # the cluster HOLDING A,B,C - over a short window a noise name may visit it (Z00 did, measured 2026-09-05): the identity must keep the core exact and leave the visitor out
    rec = cn["names"].get(abc_id) if abc_id else None
    chk("identity: the cluster holding {A,B,C} is named by one of them, core = exactly A,B,C (a visitor stays out), together in every frame (%d frames)" % cn["frames"],
        cn["frames"] >= 2 and rec is not None and rec["name"] in ("A", "B", "C") and rec["core"] == ["A", "B", "C"] and rec["persist"] == 1.0 and rec["run"] == cn["frames"]
        and all(rec["f"][a] < CORE_MIN for a in own2[abc_id] if a not in ("A", "B", "C")))
    # cluster's run reaches back (frames-1)*3 sessions, and the record says its step; a step below 1 is refused
    cn3 = cluster_names(U, wa2, N - 1, 3)
    want3 = len([j for j in range(NAME_FRAMES) if N - 1 - 3 * j - L2 >= 0])
    rec3 = cn3["names"].get(abc_id) if abc_id else None
    chk("identity frames follow the step: step 3 -> %d frames 3 sessions apart, the {A,B,C} run reaches back (frames-1)*3, step recorded" % want3,
        cn3["frames"] == want3 and cn3["step"] == 3 and rec3 is not None and rec3["run"] == want3 and rec3["sinceIdx"] == N - 1 - (want3 - 1) * 3)
    try:
        cluster_names(U, wa2, N - 1, 0); bad_step = False
    except ValueError:
        bad_step = True
    chk("identity refuses a step below 1 session", bad_step)
    chk("identity: every named cluster is named by one of its own atoms, cores are subsets, persistence in [0, 1]",
        all(r["name"] in own2[nid] and set(r["core"]) <= set(own2[nid]) and 0.0 <= r["persist"] <= 1.0 for nid, r in cn["names"].items()))
    # (1a3) ONE BUILD PER KEY (2026-09-06): threads asking the same tree at once build its root once and share one object; a
    # concurrent naming builds each frame once; a metric with no territory meaning never builds a tree at all
    import threading as _th
    _roots = []
    _orig_node = globals()["_wt_node"]

    def _counting_node(*a, **k):
        if a[7] == "r":
            _roots.append(a[5:7])
        return _orig_node(*a, **k)
    globals()["_wt_node"] = _counting_node
    try:
        wa3 = 3; _WTREE.clear(); got3 = [None] * 4
        ths = [_th.Thread(target=lambda j=j: got3.__setitem__(j, world_tree(U, wa3, N - 1))) for j in range(4)]
        [t.start() for t in ths]; [t.join() for t in ths]
        chk("one build: 4 threads asking one tree at once -> the root built once, one shared object",
            len(_roots) == 1 and all(g is got3[0] for g in got3) and got3[0] is not None)
        _roots.clear(); _WTREE.clear(); _CNAMES.clear(); got4 = [None] * 2
        ths = [_th.Thread(target=lambda j=j: got4.__setitem__(j, cluster_names(U, wa2, N - 1, 5))) for j in range(2)]
        [t.start() for t in ths]; [t.join() for t in ths]
        chk("one build: 2 threads asking one naming at once -> every frame's tree built once (%d frames, %d roots)" % (got4[0]["frames"], len(_roots)),
            got4[0] is got4[1] and len(_roots) == got4[0]["frames"])
        _roots.clear(); _WTREE.clear(); _GS.clear()
        chk("no territory meaning -> undef without a tree (a Price score costs no clustering)",
            group_scores(U, "own", wa3, N - 1, "price", N - 1, 5).get("_undef") is True and len(_roots) == 0)
    finally:
        globals()["_wt_node"] = _orig_node
    # (1b) territories on the tree: every node keyed by id, members = its subtree's atoms; scores = the composite law at every depth
    terr = _territories(U, "tree", 0, N - 1)
    chk("tree territories: the {A,B,C} mass keyed by its id with exactly its members; the root holds everyone measured",
        sorted(r2["t"] for r2 in terr[abc[0]["id"]]) == ["A", "B", "C"] and sorted(r2["t"] for r2 in terr[root["id"]]) == sorted(mem[root["id"]]))
    gs = group_scores(U, "tree", 0, N - 1, "return", N - 1, 10)
    recs3 = [s2 for s2 in U["stocks"] if s2["t"] in ("A", "B", "C")]
    chk("tree scores: the mass's return = its equal-weight daily-rebalanced composite over the window, the root scored too",
        abs(gs[abc[0]["id"]] - _composite_win_ret(recs3, N - 1, 10)) < 1e-12 and gs.get(root["id"]) is not None)
    chk("a metric with no territory meaning -> _undef (honest, never a member-sum pretend)", group_scores(U, "tree", 0, N - 1, "cmf", N - 1, 10).get("_undef") is True)
    # (1c) the medoid rule by construction: 3 names where X correlates 0.9 with both others and they 0.5 with each other
    Cx = np.array([[1, .9, .9], [.9, 1, .5], [.9, .5, 1]])
    chk("medoid = the member with the highest mean corr (X), avg 0.9", _medoid([1, 0, 2], Cx) == (0, 0.9))

    # (2) three factor groups of 8 over 400 sessions: the tree finds them at the root (the same rig the retired
    # cluster_universe carried; the law it pins is the same: groups by construction)
    N = 400
    f1 = rng.normal(0, 0.02, N); f2 = rng.normal(0, 0.02, N); f3 = rng.normal(0, 0.02, N)
    names = [f"N{k:02d}" for k in range(24)]
    PXl = []
    for k in range(24):
        base = [f1, f2, f3][k // 8]
        PXl.append(path(base + rng.normal(0, 0.005, N)))
    U2 = _rig_universe(names, PXl)
    t2 = world_tree(U2, 0, 125)
    mem2 = _wt_members(t2["root"])
    groups = sorted(sorted(mem2[c["id"]]) for c in t2["root"]["children"])
    chk("tree: three groups of 8 by construction (0-7 / 8-15 / 16-23) at the root",
        groups == [[f"N{k:02d}" for k in range(0, 8)], [f"N{k:02d}" for k in range(8, 16)], [f"N{k:02d}" for k in range(16, 24)]], str(groups))

    # (3) rpair by construction: group 1 IDENTICAL (so S's eight co-movers carry equal weights and their weighted
    # return IS the composite), S = 2 x that return -> beta 2, path flat; the series starts at bar 61: 30 sessions
    # of neighbourhood (CLU_MIN_OVERLAP) then 30 fitted bars (LENS_MIN_FIT).
    ident = path(f1)
    PX5 = [ident] * 8 + PXl[8:]
    S5 = [100.0]
    for i in range(1, N):
        S5.append(S5[-1] * (1 + 2 * f1[i]))
    U5 = _rig_universe(names + ["S"], PX5 + [S5])
    r5 = own_series(U5, "S", "rpair")
    lat = [z["t"] for z in r5["pair"]["latest"]]
    chk("÷pairwise of S: latest neighbourhood = exactly group 1 (8), sorted by corr desc, nAt = 8 on the last bar, 0 before bar 31",
        sorted(lat) == [f"N{k:02d}" for k in range(8)] and r5["pair"]["nAt"][N - 1] == 8 and r5["pair"]["nAt"][30] == 0 and r5["pair"]["nAt"][31] == 8
        and all(r5["pair"]["latest"][k]["c"] >= r5["pair"]["latest"][k + 1]["c"] for k in range(len(lat) - 1)), str(lat) + str(r5["pair"]["nAt"][28:34]))
    flat5 = all(abs(v / r5["px"][r5["first"] - 1] - 1) < 1e-9 for v in r5["px"] if v is not None)
    chk("÷pairwise of S: path flat within 1e-9, beta 2.00, first bar 61 (30 + 30 by construction)", flat5 and r5["betas"] == [2.0] and r5["first"] == 61, str((r5["betas"], r5["first"])))
    # peers FLAT (all constant prices) -> correlations 0 -> no co-mover ever -> undefined (never a fabricated series)
    S = S5
    U6 = _rig_universe(names + ["S"], [[100.0] * N] * 24 + [S])
    r6 = own_series(U6, "S", "rpair")
    chk("flat peers: ÷pairwise undefined (none), not a fabricated path", r6.get("px") is None and "no co-mover" in r6.get("none", ""))

    # (4) rspy by construction: SPY = path(f1); X = f1 (IS the market) -> ÷SPY flat.
    spy = path(f1)
    secn = {f"Q{k}": "Q" for k in range(4)}
    Qs = [path(f1 + f2) for _ in range(4)]
    Xs = path(f1)
    Xh = path(f1 + (4 / 11) * f2)
    U7 = _rig_universe(["X", "XH"] + list(secn), [Xs, Xh] + Qs, sectors={"X": "Q", "XH": "Q", **secn}, spy=spy)
    r7 = own_series(U7, "X", "rspy")
    chk("÷SPY of a stock that IS SPY: flat at px[first] within 1e-12", all(abs(v / Xs[0] - 1) < 1e-12 for v in r7["px"] if v is not None) and r7["first"] == 0, str(r7.get("first")))
    wk = own_candles("X", "rspy", "1W", U=U7)
    chk("closes-only candles through the ONE resampler: 1W buckets the own path (c only, o/h/l/vw None), 5 sessions per full week, v = the week's RAW volume",
        len(wk) > 10 and all(c["o"] is None and c["vw"] is None and c["c"] is not None for c in wk) and wk[1]["di"] - wk[1]["diStart"] == 4 and wk[1]["v"] is not None)
    dy = own_candles("X", "rspy", "1D", U=U7)
    chk("1D own candles: one per own bar, v = the day's raw volume, c = the own path", len(dy) == sum(1 for v in r7["px"] if v is not None) and all(c["c"] is not None for c in dy))
    _OWN.clear()
    chk("own_meta: the lens metadata without the path (kind/t/first, no px)", (lambda m: m["kind"] == "rspy" and m["t"] == "X" and m["first"] == 0 and "px" not in m)(own_meta("X", "rspy", U=U7)))
    try:
        own_candles("X", "rspy", "5m", U=U7); bad = False
    except ValueError:
        bad = True
    chk("intraday own-moves = an error, never a fabrication", bad)
    chk("an undefined lens serves NO candles (÷pairwise with fewer than 20 candidate peers)", own_candles("X", "rpair", "1D", U=U7) == [] and own_meta("X", "rpair", U=U7).get("none"))
    try:
        own_series(U7, "X", "rclu"); dead = False
    except ValueError:
        dead = True
    chk("the retired lenses (÷cluster on the old grid, ÷all) are refused by name - no old code", dead and OWN_KINDS == ("rspy", "rpair"))
    # (7) the subsector map: a ticker in two groups is refused (the JS's SUBSEC_OF kept the LAST group silently)
    m = I.subsector_map({"a": ["X", "Y"], "b": ["Z"]})
    chk("subsector_map: unique tickers resolve to their group", m["X"][0] == "a" and m["Z"][0] == "b" and m["X"][1] == ["X", "Y"])
    try:
        I.subsector_map({"a": ["X", "Y"], "b": ["Y"]}); dup = False
    except ValueError:
        dup = True
    chk("subsector_map: a duplicated ticker raises (no first/last-wins ambiguity)", dup)
    # (7b) world edges: a hand-built level (two glued groups, one anti-correlated loose atom) - the export
    # must carry the positive glue AND the negative (the anti-edge is the point; a top-k positives rule
    # must never eat it). Object space: group0={0,1}, group1={2,3}, atom4 - OC known by construction.
    Cw = np.array([
        [1.0, 0.8, 0.5, 0.5, -0.5],
        [0.8, 1.0, 0.5, 0.5, -0.5],
        [0.5, 0.5, 1.0, 0.7, -0.1],
        [0.5, 0.5, 0.7, 1.0, -0.1],
        [-0.5, -0.5, -0.1, -0.1, 1.0]], dtype=np.float32)
    ew = _wt_edges(Cw, [[0, 1], [2, 3]], [4], False)
    ewr = _wt_edges(Cw, [[0, 1], [2, 3]], [4], True)   # residual frame: -0.50 no longer clears the bias-adjusted cut (-0.25 - 1/2) - mechanics, not opposition
    em = {(a2, b2): d for a2, b2, d in ew}
    chk("world edges: positive glue kept (groups at 0.50), the anti-edge NEVER dropped (atom vs group0 at -0.50)",
        em.get((0, 1)) == 0.5 and em.get((0, 2)) == -0.5 and all(d >= WT_EDGE_POS or d <= WT_EDGE_NEG for d in em.values())
        and not any(d < 0 for _a2, _b2, d in ewr))
    # (7c) world lineage: the continuation rule on hand-built member maps - the bigger fragment of a split
    # keeps the seat, the smaller is born, an unrelated node matches nothing, and the map is one-to-one.
    lin = _wt_lineage_match({"r.0": list("ABCDEF"), "r.1": list("GH"), "r.2": list("XYZ")},
                            {"p.0": list("ABCDEFGH"), "p.9": list("QRS")})
    chk("world lineage: r.0 continues p.0 (6 shared), r.1 does NOT (p.0 already claimed by the larger fragment), r.2 is born",
        lin.get("r.0") == "p.0" and "r.1" not in lin and "r.2" not in lin and len(lin) == 1)
    # (8) same-shape rigs never share a memo: identical names/N, different prices -> different universe keys
    chk("rig universes keyed by CONTENT (U2-with-S vs U5 vs U6 share names+N, differ in prices)", len({_u_key(_rig_universe(names + ["S"], PXl + [S])), _u_key(U5), _u_key(U6)}) == 3)
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails




# "the strategy we choose for tiling should apply it on the cluster as well, considering the cluster as a
# financial instrument, and anything inside the cluster also applies the tiling used" — every treemap
# territory is an INSTRUMENT scored by the SAME metric as the tiles inside it. Membership is FROZEN at the
# clustering window (snapshot tier — no lineage yet); the metric evaluates at any (i, w) the map asks.
_GS = {}


def _territories(U, kind, wa, wb):
    """{territoryKey: [member records]} for one grouping. kind "sector" = the GICS partition (wa/wb unused);
    kind "tree" = EVERY node of world_tree(U, wa, wb) keyed by its id (the root included), members = the
    subtree's measured atoms (the treemap draws the tree, so every node is a territory
    and an instrument at once - the same score law at every depth). Unclustered/other is NOT emitted for
    sectors: a grab bag is a container, not an instrument (the hdrAvg precedent)."""
    if kind == "sector":
        out = {}
        for s2 in U["stocks"]:
            sec = s2.get("sector")
            if sec:
                out.setdefault(sec, []).append(s2)
        return out
    if kind not in ("tree", "own"):
        raise ValueError(f"unknown territory kind {kind!r} (sector|tree|own)")
    tree = world_tree(U, wa, wb)
    mem = _wt_members(tree["root"]) if kind == "tree" else _wt_own(tree["root"])   # own = every circle's DIRECT atoms (all clusters)
    by_t = {s2["t"]: s2 for s2 in U["stocks"]}
    out = {}
    for nid, names in mem.items():
        recs = [by_t[t] for t in names if t in by_t]
        if recs:
            out[nid] = recs
    return out


def _composite_win_ret(recs, i, w):
    """The territory-as-instrument return over (i-w .. i]: equal-weight member returns, DAILY REBALANCED
    (the same composite the ⌀ header-click charts), compounded. >= 2 contributors EVERY day of the
    window, else None — a thin day inside the window is a gap, the same no-gap honesty as the name-level
    return metric."""
    if i - w < 0 or w <= 0:
        return None
    PX = _px_matrix(recs)
    A, B = PX[:, i - w:i], PX[:, i - w + 1:i + 1]
    with np.errstate(invalid="ignore", divide="ignore"):
        ok = np.isfinite(A) & np.isfinite(B) & (A > 0) & (B > 0)
        R = np.where(ok, B / A - 1.0, 0.0)
    cnt = ok.sum(axis=0)
    if (cnt < 2).any():
        return None
    rbar = _seqsum(R, axis=0) / cnt
    return float(np.prod(1.0 + rbar) - 1.0)


def group_scores(U, kind, wa, wb, metric, i, w, floor=50e6):
    """{territoryKey: value|None} for the treemap's instrument hierarchy, or {"_undef": True} for a metric
    with no declared cluster-level meaning yet (the browser then falls back to member-sum areas AND SAYS SO
    — honest nulls, never a silent pretend). Defined v1:
      return   — on the composite (instrument view, never mean-of-member-returns over the window)
      rsrsp    — (1+composite return)/(1+RSP window return)-1
      dollarvol, marketcap — sums of the SAME per-name values /derive serves (parity by construction)
    """
    key = (_u_key(U), kind, wa if kind != "sector" else -1, wb if kind != "sector" else -1, metric, i, w, float(floor))
    hit = _GS.get(key)
    if hit is not None:
        return hit
    if metric not in ("return", "rsrsp", "dollarvol", "marketcap"):   # no territory meaning -> undef BEFORE the partition: a Price score must never cost a world tree (2026-09-06)
        out = {"_undef": True}
        if len(_GS) >= 64:
            _GS.pop(next(iter(_GS)))
        _GS[key] = out
        return out
    terr = _territories(U, kind, wa, wb)
    out = {}
    if metric in ("return", "rsrsp"):
        rb = None
        if metric == "rsrsp":
            rsp = (U["INSTR"].get("RSP") or {}).get("px")
            if rsp and i - w >= 0 and rsp[i - w] and rsp[i] and rsp[i - w] > 0:
                rb = rsp[i] / rsp[i - w] - 1.0
        for k2, recs in terr.items():
            rc = _composite_win_ret(recs, i, w)
            if metric == "return":
                out[k2] = rc
            else:
                out[k2] = ((1 + rc) / (1 + rb) - 1.0) if (rc is not None and rb is not None and rb > -1) else None
    elif metric in ("dollarvol", "marketcap"):
        import derivations
        vals = derivations.compute(metric, U.get("kind", "sp500"), U.get("floor", floor), i, w, None)
        for k2, recs in terr.items():
            got = [vals.get(r["t"]) for r in recs]
            got = [v for v in got if isinstance(v, (int, float))]
            out[k2] = float(sum(got)) if got else None
    if len(_GS) >= 64:
        _GS.pop(next(iter(_GS)))
    _GS[key] = out
    return out


# world_hierarchy.md: the world as ONE measured hierarchy of co-moving money. A recursive divisive tree:
# at the ROOT, every atom of the world universe clusters on RAW correlations; WITHIN each node, members
# re-cluster on residuals vs the NODE's own equal-weight composite (recursive parent-residual — inside
# equities the equity tide is removed, recovering today's S&P behaviour; inside tech, the tech tide; one
# law at every level). ZOOM = a frontier of this tree cut client-side at ~N nodes; uniform level-of-detail
# is a construction guarantee. Cached per (universe, wa, wb) in memory + disk like the pane structures.
_WTREE = {}
WT_MIN_RECURSE = 6                                 # a node smaller than this stays a leaf cluster
WT_MAX_DEPTH = 6


def _wt_corr(PX, idx, wa, wb, remove_mkt, gated=True):
    """One level's correlation matrix over the atoms in idx (rows of PX) that pass the window's coverage gate
    (gated=False: every row, for a leaf mass's COORDINATES only - the cut never sees an ungated matrix).
    -> (C, rows): C = the level's Float32 correlation matrix over rows (None under 2 rows), rows = the kept
    PX rows in idx order. Raw when remove_mkt is False (the root); else each member less the day-mean of
    THIS level's members (the parent-composite factor, the recursive one-law residual)."""
    R, fin = _log_returns(PX[idx], wa, wb)
    T = wb - wa
    gate = max(40, min(126, math.floor(T * 0.8)))
    keepm = (fin >= gate) if gated else np.ones(len(idx), dtype=bool)
    rows = [i for i, k in zip(idx, keepm) if k]
    if len(rows) < 2:
        return None, rows
    Z, NF = _zscores(R[keepm], remove_mkt=remove_mkt)
    return _f32(_corr_matrix(Z, NF, CMV_MIN_OVERLAP)), rows


def _wt_cluster(PX, idx, wa, wb, remove_mkt):
    """One level: cluster the atoms in idx (rows of PX) over [wa..wb]. -> (groups, loose, C, rows).
    groups = lists of LOCAL indices into rows (each >= CLU_MIN_GROUP); loose = local indices that
    joined no group; C = the level's correlation matrix over rows (for medoid + cohesion)."""
    C, rows = _wt_corr(PX, idx, wa, wb, remove_mkt)
    if C is None:
        return [], list(range(len(rows))), None, rows
    DM = _f32(1.0 - C)
    gid = _avg_link_memo(DM, len(rows))
    by = {}
    for k, g in enumerate(gid):
        by.setdefault(int(g), []).append(k)
    groups, loose = [], []
    for g in sorted(by.values(), key=lambda x: -len(x)):
        if len(g) >= CLU_MIN_GROUP:
            groups.append(g)
        else:
            loose.extend(g)
    return groups, loose, C, rows


def _wt_agg(C, groups, loose):
    """The merge order ABOVE the cut: continue the SAME size-weighted average linkage over this level's
    objects (children first, then loose atoms) up to one mass, seeded from the exact state the cut left
    (object-object distance = 1 - mean cross-member correlation; Lance-Williams from there). -> [[a, b, d],
    ...]: merge k joins objects a and b at distance d, creating object index n_objects + k. This is the
    zoom-out's super-structure: the client cuts this sequence to show FEWER things than the node's own
    children — the top of the world is DISCOVERED here, never declared (world_hierarchy.md)."""
    objs = [list(g) for g in groups] + [[k] for k in loose]
    n = len(objs)
    P = np.zeros((n, C.shape[0]), dtype=np.float32)
    for a, g in enumerate(objs):
        P[a, g] = 1.0 / len(g)
    tot = 2 * n - 1
    DD = np.full((tot, tot), np.inf)
    DD[:n, :n] = 1.0 - (P @ C @ P.T)
    np.fill_diagonal(DD, np.inf)
    sz = np.zeros(tot)
    sz[:n] = [len(g) for g in objs]
    alive = np.zeros(tot, dtype=bool)
    alive[:n] = True
    tril = np.tril_indices(tot)
    out = []
    for m in range(n - 1):
        W = np.where(alive[:, None] & alive[None, :], DD, np.inf)
        W[tril] = np.inf                               # upper triangle, first minimum row-major: the naive port's tie rule
        ba, bb = divmod(int(np.argmin(W)), tot)
        d = W[ba, bb]
        nu = n + m
        ks = alive.copy()
        ks[ba] = ks[bb] = False
        DD[nu, ks] = (sz[ba] * DD[ba, ks] + sz[bb] * DD[bb, ks]) / (sz[ba] + sz[bb])
        DD[ks, nu] = DD[nu, ks]
        sz[nu] = sz[ba] + sz[bb]
        alive[ba] = alive[bb] = False
        alive[nu] = True
        out.append([int(ba), int(bb), round(float(d), 3)])
    return out


WT_XY_POWER = 8                                    # subspace-iteration steps for the level's axes (measured 2026-09-04 with per-step deflation: the root converges by 8; inside flat residual masses 8 moves less per week than 16 or 32 - fewer steps, less of the eigenvector's own instability)


def _wt_hash_dir(names, salt=""):
    """A fixed direction in member space, one number per name in [-1, 1) from sha1 of the (salted) ticker:
    the same on any machine, any path. The level's two axes are these directions smoothed twice by the level's
    correlation matrix (_wt_xy) - fixed inputs, so the frame changes only as the matrix does."""
    out = np.empty(len(names))
    for k, nm in enumerate(names):
        out[k] = int.from_bytes(hashlib.sha1((salt + nm).encode()).digest()[:4], "big") / 2 ** 31 - 1.0
    return out


def _wt_xy(C, groups, loose, names):
    """THE LEVEL'S COORDINATES (visual continuity from fundamental thinking - the picture
    anchored on the persistent objects, names, through the structure this level already measures). Every member
    gets a 2D coordinate that is a pure, CONTINUOUS function of this level's correlation matrix: two FIXED
    start vectors (x from the all-ones vector plus a hash modulation, y from a second hash direction) driven
    WT_XY_POWER times through the matrix, y deflated against x at every step - subspace iteration with a fixed
    start and a fixed count, each axis then scaled by its Rayleigh quotient (its eigenvalue where converged).
    Where the spectrum has a gap this converges to the two leading principal directions (measured 2026-09-04
    at the root: 0.02-0.03 of the level's scale per weekly step, the same as sign-aligned PCA); where it has
    none it stays a smooth blend instead of an eigenvector that swaps identity (inside a 272-name residual
    mass: 0.025-0.03 per step at 8 steps against 0.06-0.07 at 32 and PCA's flips; the twice-smoothed random
    contrast an earlier cut used moved 0.10 even at the root; exact eigenvector axes flipped a seventh of the
    fans per step below the root). Without the per-step deflation both starts converge to the same direction
    and the cloud collapses to a line (seen: 81 overlaps). No decomposition, no sign rule, no anchor, no
    switching surface.
      - a child mass sits at the COHESION-WEIGHTED mean of its members' coordinates (each member weighted by its
        mean correlation to the rest of the mass, floored at 0 - the medoid's own statistic): the mass sits where
        its core sits, and the peripheral members that hop in and out from week to week barely pull it. A loose
        atom sits at its own coordinate;
      - coordinates are centred on the members' mean and scaled to unit member RMS, so the client scales by
        nothing that changes per frame.
    Per object in the agg index space (children then loose atoms). Nothing about the clustering changes; this is
    where the client draws what the cut says. -> [[x, y], ...] rounded, or [] when the level has no matrix."""
    if C is None or C.shape[0] < 2:
        return []
    M = C.shape[0]
    Cd = np.nan_to_num(C.astype(np.float64))
    Cd = 0.5 * (Cd + Cd.T)
    x = 1.0 + _wt_hash_dir(names)                     # the common movement first (where a level has one, the all-ones start finds it), the hash keeping it well-defined where it has none
    x /= (float(np.linalg.norm(x)) or 1.0)
    y = _wt_hash_dir(names, "ref")
    y -= float(y @ x) * x
    y /= (float(np.linalg.norm(y)) or 1.0)
    for _ in range(WT_XY_POWER):
        x = Cd @ x
        x /= (float(np.linalg.norm(x)) or 1.0)
        y = Cd @ y
        y -= float(y @ x) * x                         # deflation every step: y converges to the SECOND direction, never to x's
        y /= (float(np.linalg.norm(y)) or 1.0)
    lx = math.sqrt(max(0.0, float(x @ (Cd @ x))))     # Rayleigh quotients: each axis at its eigenvalue scale (sqrt), the principal-coordinate geometry
    ly = math.sqrt(max(0.0, float(y @ (Cd @ y))))
    x = lx * (x - x.mean())
    y = ly * (y - y.mean())
    XY = np.stack([x, y], axis=1)
    rms = float(np.sqrt((XY * XY).sum(axis=1).mean()))
    if rms > 0:
        XY /= rms
    out = []
    for g in groups:
        sub = Cd[np.ix_(g, g)]
        wgt = np.maximum(0.0, (sub.sum(axis=1) - 1.0) / max(1, len(g) - 1))   # each member's mean correlation to the rest of its mass (the medoid's statistic), floored at 0
        if float(wgt.sum()) <= 0:
            wgt = np.ones(len(g))
        m = (XY[g] * wgt[:, None]).sum(axis=0) / float(wgt.sum())
        out.append([round(float(m[0]), 4), round(float(m[1]), 4)])
    for kk in loose:
        out.append([round(float(XY[kk, 0]), 4), round(float(XY[kk, 1]), 4)])
    return out


WT_EDGE_POS = 0.35                                 # object glue that earns ink (each object's top-2 kept above this)
WT_EDGE_NEG = -0.25                                # opposition that earns an ANTI-edge (every pair at or below)


def _wt_edges(C, groups, loose, resid):
    """Signed glue between this level's objects (children-then-atoms index space, the agg convention):
    mean cross-member correlation in THIS level's frame. Kept: each object's top-2 strongest positive
    glues at >= WT_EDGE_POS, plus EVERY pair below the anti-cut - the inverse relationships are the
    point; a strong negative
    is maximally informative and must never be dropped by a top-k rule built for positives.
    THE ANTI-CUT IS BIAS-ADJUSTED (measured 2026-09-02: 74 of the top 106 drawn edges came out dashed):
    in a RESIDUAL frame the parent's own mean was removed, which forces sibling correlations negative by
    construction (mean pairwise ~ -1/(n-1); a 3-object level carries -0.5 of pure mechanics). An
    anti-edge must clear WT_EDGE_NEG BEYOND that floor; raw frames (the root) carry no adjustment, so
    stock-vs-bond opposition at the top of the world stays exactly as measured."""
    objs = [list(g) for g in groups] + [[k] for k in loose]
    n = len(objs)
    if n < 2:
        return []
    P = np.zeros((n, C.shape[0]), dtype=np.float32)
    for a2, g in enumerate(objs):
        P[a2, g] = 1.0 / len(g)
    OC = P @ C @ P.T
    edges, seen = [], set()
    for a2 in range(n):
        row = OC[a2].copy()
        row[a2] = -np.inf
        for b2 in np.argsort(row)[::-1][:2]:
            b2 = int(b2)
            if row[b2] >= WT_EDGE_POS:
                key = (min(a2, b2), max(a2, b2))
                if key not in seen:
                    seen.add(key)
                    edges.append([key[0], key[1], round(float(OC[a2, b2]), 3)])
    neg_cut = WT_EDGE_NEG - (1.0 / max(1, n - 1) if resid else 0.0)
    for a2 in range(n):
        for b2 in range(a2 + 1, n):
            if OC[a2, b2] <= neg_cut and (a2, b2) not in seen:
                seen.add((a2, b2))
                edges.append([a2, b2, round(float(OC[a2, b2]), 3)])
    return edges


def _wt_node(U, PX, tk, dv, idx, wa, wb, nid, depth, remove_mkt):
    """Build one tree node over the atom rows idx. Children = the level's clusters (recursed while big
    enough) + loose atoms as direct leaves. Cohesion (set by the parent on each child) = mean pairwise
    corr among the child's members AT THE PARENT LEVEL's frame — the zoom expands the LOOSEST node
    first: the least-glued aggregate splits first."""
    node = {"id": nid, "n": len(idx), "depth": depth}
    if len(idx) < WT_MIN_RECURSE or depth >= WT_MAX_DEPTH:   # a leaf mass: no cut, every member an atom, no agg, no edges - exactly as before; only its COORDINATES come from an (ungated) matrix of its members, for the blob's arrangement
        groups, loose, C, rows = [], list(range(len(idx))), None, list(idx)
        Cxy, _rows = _wt_corr(PX, idx, wa, wb, remove_mkt, gated=False)
    else:
        groups, loose, C, rows = _wt_cluster(PX, idx, wa, wb, remove_mkt)
        Cxy = C
    kids = []
    for ci, g in enumerate(groups):
        rowsg = [rows[k] for k in g]
        child = _wt_node(U, PX, tk, dv, rowsg, wa, wb, nid + "." + str(ci), depth + 1, True)
        sub = C[np.ix_(g, g)]
        child["coh"] = float((sub.sum() - len(g)) / max(1, len(g) * (len(g) - 1)))
        if len(g) > 1:
            med, avg = _medoid(list(range(len(g))), sub)
            child["medoid"] = tk[rowsg[med]]
            child["mavg"] = round(avg, 2)
        kids.append(child)
    node["children"] = kids
    node["atoms"] = [tk[rows[k]] for k in loose]   # members that joined no sub-cluster: they belong to the mass, no structure at this resolution — a fact, not a leftover
    node["xy"] = _wt_xy(Cxy, groups, loose, [tk[r] for r in rows])   # the level's coordinates per object (children then atoms): where the client draws this cut - the cut itself is untouched (2026-09-04: measured identical to the previous format's tree)
    if C is not None and (len(groups) + len(loose)) >= 2:
        node["agg"] = _wt_agg(C, groups, loose)        # objects indexed children-then-atoms, in served order
        node["edges"] = _wt_edges(C, groups, loose, remove_mkt)    # signed glue between the SAME objects (same index space): the client's ink for related / OPPOSED masses at this level
    ng = len(idx) - len(rows)
    if ng > 0:
        node["ngate"] = ng                             # members priced too thinly for this window's coverage gate — measured NOWHERE at this level; counted loudly, never glued in silently
    if "medoid" not in node:
        node["medoid"] = tk[max(idx, key=lambda r: dv[r])]
    node["topdv"] = tk[max(idx, key=lambda r: dv[r])]
    return node


def _wt_own(node, out=None, depth=0):
    """{node id: its OWN atoms} for every non-root node of the tree - the circle's own dots in the pane (the 2026-09-05
    "all clusters" grouping: every circle a peer box holding exactly the atoms it holds directly; a sub-circle is its own
    box, so every name is drawn once). The root's own atoms are the map's "other" container, never a territory."""
    if out is None:
        out = {}
    if depth > 0:
        out[node["id"]] = list(node.get("atoms") or [])
    for c in node.get("children") or []:
        _wt_own(c, out, depth + 1)
    return out


def _wt_members(node, out=None):
    if out is None:
        out = {}
    mem = list(node.get("atoms") or [])
    for c in node.get("children") or []:
        _wt_members(c, out)
        mem += out[c["id"]]
    out[node["id"]] = mem
    return out


_BUILDING = {}
_BUILDING_GUARD = threading.Lock()


def _build_lock(key):
    with _BUILDING_GUARD:
        lk = _BUILDING.get(key)
        if lk is None:
            lk = _BUILDING[key] = threading.Lock()
        return lk


def world_tree(U, wa, wb):
    """The full measured hierarchy for the world universe over [wa..wb]; cached (memory + disk), built ONCE per key per process
    (concurrent askers wait for the build in progress and read the cache)."""
    key = _struct_key(U, wa, wb) + "|wtree11"   # wtree11: every node carries xy (fixed-start deflated subspace iteration, Rayleigh-scaled, cohesion-weighted masses, centred, unit RMS)
    hit = _WTREE.get(key)
    if hit is not None:
        return hit
    with _build_lock(key):
        hit = _WTREE.get(key)                    # built by whoever held the lock before us
        if hit is not None:
            return hit
        return _world_tree_build(U, wa, wb, key)


def _world_tree_build(U, wa, wb, key):
    """The disk read or the build itself - under the key's build lock only."""
    fpath = CACHE_DIR / ("wtree_" + hashlib.sha1(key.encode()).hexdigest()[:16] + ".json")
    if DISK_CACHE and fpath.exists():
        try:
            out = json.loads(fpath.read_text(encoding="utf-8"))
            if len(_WTREE) >= 4:
                _WTREE.pop(next(iter(_WTREE)))
            _WTREE[key] = out
            return out
        except Exception:
            pass
    t0 = time.time()
    if not (0 <= wa < wb < len(U["dates"])):
        raise ValueError(f"world tree window out of range: wa={wa} wb={wb}")
    stocks = [s for s in U["stocks"] if s.get("px")]
    PX = _px_matrix(stocks)
    tk = [s["t"] for s in stocks]
    with np.errstate(invalid="ignore"):
        dv = np.nan_to_num(PX[:, wa:wb + 1]).sum(axis=1)   # crude window activity for the topdv fallback name
    root = _wt_node(U, PX, tk, dv, list(range(len(stocks))), wa, wb, "r", 0, False)   # ROOT: remove_mkt=False — RAW correlations; there is nothing above the world
    out = {"wa": wa, "wb": wb, "N": len(stocks), "root": root, "ms": round((time.time() - t0) * 1000)}
    if DISK_CACHE:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = fpath.with_suffix(".tmp")
            tmp.write_text(json.dumps(out), encoding="utf-8")
            os.replace(tmp, fpath)
        except Exception:
            pass
    if len(_WTREE) >= 4:
        _WTREE.pop(next(iter(_WTREE)))
    _WTREE[key] = out
    return out


# A cluster is one circle's OWN atoms. Its name should follow it through time, whatever the picture does. Count, over
# today's cluster-mates were own atoms of ONE shared circle; a member's togetherness f = mean over the other members of
# frames-together / frames counted. The CORE = members with f >= CORE_MIN; the NAME = the core member with the highest f,
# near-ties (within one frame) broken by trailing dollar volume (the most tradable carrier), then the ticker (determinism);
# PERSISTENCE = the share of frames in which at least half the core shared one circle; SINCE = that run back from today.
# The tree is untouched: this reads it and labels it (the medoid labels a cluster until its identity lands).
NAME_FRAMES = 26
CORE_MIN = 0.5        # a member is core when together with the rest in at least half the frames
_CNAMES = {}


def cluster_names(U, wa, wb, step, progress=None):
    """{"wa","wb","frames","step","coreMin","names": {node id: {name, core, f, persist, sinceIdx, run}}} for every
    non-root node with own atoms of world_tree(U, wa, wb), counted over NAME_FRAMES frames STEP sessions apart (the consumer's
    own step); cached (memory + disk). progress(done, total) per frame."""
    if not isinstance(step, int) or step < 1:
        raise ValueError(f"the identity's step must be a positive session count, got {step!r}")
    key = _struct_key(U, wa, wb) + f"|cnames3|{step}"   # cnames3: frames STEP sessions apart (the consumer's step), the tiebreak's dollar volume over that horizon
    hit = _CNAMES.get(key)
    if hit is not None:
        return hit
    with _build_lock(key):                       # one naming per key per process (the map and the pane may ask the same window at once)
        hit = _CNAMES.get(key)
        if hit is not None:
            return hit
        return _cluster_names_build(U, wa, wb, step, key, progress)


def _cluster_names_build(U, wa, wb, step, key, progress):
    fpath = CACHE_DIR / ("cnames_" + hashlib.sha1(key.encode()).hexdigest()[:16] + ".json")
    if DISK_CACHE and fpath.exists():
        try:
            out = json.loads(fpath.read_text(encoding="utf-8"))
            _CNAMES[key] = out
            return out
        except Exception:
            pass
    L = wb - wa
    ends = [wb - j * step for j in range(NAME_FRAMES) if wb - j * step - L >= 0]   # the cursor, then every STEP sessions back: a step of any size shares 25 of these with the step before it
    owns = []
    for j, e in enumerate(ends):
        if progress:
            progress(j, len(ends))
        owns.append(_wt_own(world_tree(U, e - L, e)["root"]))
    if progress:
        progress(len(ends), len(ends))
    frames = [{a: nid for nid, atoms in own_j.items() for a in atoms} for own_j in owns]
    n = len(frames)
    today = owns[0]                                  # ends[0] IS wb: today's own clusters are the first frame's - asking the tree again here cost a second read (or, with the 4-slot memory cache long past it and no disk, a second build; rig 1a3 caught it 2026-09-06)
    try:
        dvals = derivations.compute("dollarvol", U.get("kind", "sp500"), U.get("floor", 50e6), wb, min(wb, step * (NAME_FRAMES - 1) + 63), None) or {}   # over the WHOLE identity horizon, not the trailing 63 sessions: measured 2026-09-05, a 63-session tiebreak flipped two names (TGT/DLTR, SPGI/NDAQ) between two equally-together leaders in one week - the name must not move with a week's volume
    except Exception:
        dvals = {}
    if not isinstance(dvals, dict):
        dvals = {}

    def dv(a):
        v = dvals.get(a)
        return float(v) if isinstance(v, (int, float)) and v == v else 0.0

    names = {}
    for nid, atoms in today.items():
        if not atoms:
            continue
        m = len(atoms) - 1
        cnt = {a: 0 for a in atoms}
        if m >= 1 and n:
            for fr in frames:
                by = {}
                for a in atoms:
                    c = fr.get(a)
                    if c is not None:
                        by.setdefault(c, []).append(a)
                for grp in by.values():
                    if len(grp) >= 2:
                        for a in grp:
                            cnt[a] += len(grp) - 1
            f = {a: cnt[a] / float(n * m) for a in atoms}
        else:
            f = {a: 1.0 for a in atoms}
        core = [a for a in atoms if f[a] >= CORE_MIN]
        if not core:
            core = [max(atoms, key=lambda a: (f[a], dv(a), a))]   # every cluster has a name: its most-together atom
        fmax = max(f[a] for a in core)
        lead = [a for a in core if f[a] >= fmax - 1.0 / max(1, n) - 1e-12]
        name = max(lead, key=lambda a: (dv(a), a))
        together = []
        for fr in frames:
            by = {}
            for a in core:
                c = fr.get(a)
                if c is not None:
                    by[c] = by.get(c, 0) + 1
            best = max(by.values()) if by else 0
            together.append(best * 2 >= len(core))
        persist = (sum(1 for t in together if t) / float(n)) if n else 0.0
        run = 0
        for ok in together:
            if not ok:
                break
            run += 1
        names[nid] = {"name": name, "core": sorted(core), "f": {a: round(f[a], 3) for a in atoms}, "persist": round(persist, 3),
                      "sinceIdx": wb - max(0, run - 1) * step, "run": run}
    out = {"wa": wa, "wb": wb, "frames": n, "step": step, "coreMin": CORE_MIN, "names": names}
    if DISK_CACHE:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = fpath.with_suffix(".tmp")
            tmp.write_text(json.dumps(out), encoding="utf-8")
            os.replace(tmp, fpath)
        except Exception:
            pass
    _CNAMES[key] = out
    return out


def _wt_lineage_match(cur_mem, prev_mem):
    """THE CONTINUATION RULE (carry on the world view, computed on the server):
    cur_mem / prev_mem = {nodeId: [members]} for two trees. A node CONTINUES the previous-window node it
    shares the most members with, one-to-one, globally greedy by shared count (the biggest shared
    membership wins the inherited seat - a split's larger fragment keeps the seat, the smaller is born),
    accepted only at >= 2 shared and >= 30% of the smaller side. Ties break on the node ids, so the map
    is a pure function of the two trees. -> {curId: prevId}."""
    where = {}
    for pid, mem in prev_mem.items():
        for t in mem:
            where.setdefault(t, []).append(pid)
    cand = []
    for cid, mem in cur_mem.items():
        cnt = {}
        for t in mem:
            for pid in where.get(t, ()):
                cnt[pid] = cnt.get(pid, 0) + 1
        for pid, ov in cnt.items():
            if ov >= 2 and ov >= 0.3 * min(len(mem), len(prev_mem[pid])):
                cand.append((-ov, cid, pid))
    cand.sort()
    out, taken = {}, set()
    for _negov, cid, pid in cand:
        if cid in out or pid in taken:
            continue
        out[cid] = pid
        taken.add(pid)
    return out


_WLIN = {}


def world_lineage(U, wa, wb, prev_wb):
    """{curNodeId: prevNodeId} between the tree at [wa..wb] and the SAME-LENGTH tree ending at prev_wb
    (the previously shown window). Memoized per pair; both trees come from world_tree's own cache."""
    L = wb - wa
    pa = prev_wb - L
    if not (0 <= pa < prev_wb < len(U["dates"])) or prev_wb == wb:
        return {}
    key = _struct_key(U, wa, wb) + "|lin|" + str(prev_wb)
    hit = _WLIN.get(key)
    if hit is not None:
        return hit
    cur = _wt_members(world_tree(U, wa, wb)["root"])
    prev = _wt_members(world_tree(U, pa, prev_wb)["root"])
    out = _wt_lineage_match(cur, prev)
    if len(_WLIN) >= 16:
        _WLIN.pop(next(iter(_WLIN)))
    _WLIN[key] = out
    return out


def world_node_values(U, wa, wb, ids, i, w):
    """{nodeId: composite return over (i-w..i]} for the requested frontier nodes — the colour channel at
    node grain, the same composite law as group_scores (equal-weight daily-rebalanced, >=2 contributors);
    a single-atom node's composite IS the atom, served as its own return."""
    tree = world_tree(U, wa, wb)
    mem = _wt_members(tree["root"])
    by_t = {s["t"]: s for s in U["stocks"]}
    out = {}
    for nid in ids:
        names = []
        for part in nid.split("+"):                # composite ids ("a+b+BIL"): a zoom-out frontier object ABOVE a node's own children — the client cuts the served agg merge order and asks for the union of node ids + loose atom tickers
            names += mem.get(part) or ([part] if part in by_t else [])
        if not names:
            out[nid] = None
            continue
        recs = [by_t[t] for t in names if t in by_t]
        if len(recs) >= 2:
            out[nid] = _composite_win_ret(recs, i, w)
        elif len(recs) == 1:
            a = recs[0]["px"]
            out[nid] = (a[i] / a[i - w] - 1.0) if (i - w >= 0 and i < len(a) and a[i] and a[i - w] and a[i - w] > 0) else None
        else:
            out[nid] = None
    return out

if __name__ == "__main__":
    import sys
    if "--time" in sys.argv:                          # real-data timings: the tree over the last 126/504 sessions, the two lenses on MSFT
        U = E.universe(); N = len(U["dates"])
        for w in (126, 504):
            t0 = time.time(); s = world_tree(U, N - w, N - 1); print(f"world_tree({N - w},{N - 1}): N={s['N']} root masses={len(s['root'].get('children', []))} {time.time() - t0:.2f}s (compute {s['ms']}ms)")
        for k in OWN_KINDS:
            t0 = time.time(); r = own_series(U, "MSFT", k); print(f"MSFT {k}: first={r.get('first')} betas={r.get('betas')} none={r.get('none')} {time.time() - t0:.2f}s")
            t0 = time.time(); rows = _c.candles("MSFT", "1W", own=k); print(f"  candles(MSFT, 1W, own={k}): {len(rows)} rows (memo hit) {time.time() - t0:.2f}s · last v={rows[-1]['v'] if rows else None}")
        sys.exit(0)
    sys.exit(0 if _selftest() else 1)
