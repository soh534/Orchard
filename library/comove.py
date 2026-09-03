"""The CO-MOVE STRUCTURE and the OWN-MOVES lenses, server-side ([[server-computes-client-renders]]).

Ported, line for line and bit-exact, from the browser's JS (deleted from viz/index.html 2026-08-18 after the
in-page parity harness matched every value; the recorded fixture in viz/parity.js "comove/own" pins them now):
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
CLU_TIGHT = 0.50
CLU_RESOLUTION = 1.0
CLU_EDGE = 0.38
PAIR_CUT = 0.38
CLU_MIN_OVERLAP = 30
CLU_MIN_GROUP = 3
CLU_BLOB_SHARE = 0.18
CMV_COLORS_N = 8                            # len(CMV_COLORS): at most eight named broad clusters
CMV_MIN_OVERLAP = 40                        # index.html 4457: the co-move MATRIX's overlap floor is the literal 40, not CLU_MIN_OVERLAP (30) — kept apart on purpose
PIT_LOOK, PIT_STRIDE = LENS_LOOK, LENS_STRIDE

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


def _gname(tk, g, C):
    med, avg = _medoid(g, C)
    return tk[med] + " group · " + js_tofixed(avg, 2) + " (" + str(len(g)) + ")"


# ================================================================ average linkage, two ports ============
def _avg_link_naive(DM, M):
    """index.html 4464-4486: TRUE average-linkage (Lance-Williams) on the float32-valued distance matrix DM,
    the min pair found by a full upper-triangle scan (first minimum in row-major order, strict <, never past
    CLU_CUT), the TIGHT partition snapshotted at the first merge past CLU_TIGHT. DM is mutated (its stored
    values stay float32-representable). -> (alive, members, tightM)."""
    alive = np.ones(M, dtype=bool)
    size = np.ones(M, dtype=np.int64)
    members = [[k] for k in range(M)]
    W = np.where(np.triu(np.ones((M, M), dtype=bool), 1), DM, np.inf)   # the scanned upper triangle; dead rows/cols -> inf
    tightM = None
    ar = np.arange(M)
    for _step in range(M - 1):
        flat = int(np.argmin(W))
        ba, bb = divmod(flat, M)
        bd = W[ba, bb]
        if not (bd < CLU_CUT):
            ba = -1
            bd = CLU_CUT
        if tightM is None and (ba < 0 or bd > CLU_TIGHT):
            tightM = [members[k][:] for k in range(M) if alive[k] and members[k] is not None]
        if ba < 0:
            break
        na, nb2 = int(size[ba]), int(size[bb])
        ks = alive & (ar != ba) & (ar != bb)
        d = _f32((na * DM[ba, ks] + nb2 * DM[bb, ks]) / (na + nb2))
        DM[ba, ks] = d
        DM[ks, ba] = d
        members[ba] = members[ba] + members[bb]
        members[bb] = None
        size[ba] = na + nb2
        alive[bb] = False
        W[bb, :] = np.inf
        W[:, bb] = np.inf
        up = ks & (ar > ba)
        lo = ks & (ar < ba)
        W[ba, up] = DM[ba, up]
        W[lo, ba] = DM[lo, ba]
    if tightM is None:
        tightM = [members[k][:] for k in range(M) if alive[k] and members[k] is not None]
    return alive, members, tightM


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
def _louvain(C, M, cut, res):
    """DETERMINISTIC weighted Louvain on the pairwise graph (edges = C >= cut): fixed ascending visit order,
    ties to the lowest community id, strict-gain moves (> bestGain + 1e-12), aggregation ids compacted in
    first-seen order, final ids size-desc (stable). Python dicts iterate in insertion order exactly as JS
    Maps do, so every accumulated sum runs in the JS's order. -> per-node community id (-1 = no edges)."""
    adj = [dict() for _ in range(M)]
    m2 = 0.0
    ia, ib = np.nonzero(np.triu(C >= cut, 1))          # row-major (a asc, b asc): the JS's double loop order
    for a, b in zip(ia.tolist(), ib.tolist()):
        w = float(C[a, b])
        adj[a][b] = w
        adj[b][a] = w
        m2 += 2 * w
    out = np.full(M, -1, dtype=np.int32)
    if not m2:
        return out
    members = [[k] for k in range(M)]
    A = adj
    selfW = [0.0] * M
    while True:
        n = len(A)
        deg = [0.0] * n
        for k in range(n):
            d = selfW[k]
            for w in A[k].values():
                d += w
            deg[k] = d
        comm = list(range(n))
        commDeg = deg[:]
        movedAny = False
        moved = True
        guard = 0
        while moved and guard < 200:
            guard += 1
            moved = False
            for k in range(n):
                Ak = A[k]
                if not Ak:
                    continue
                cur = comm[k]
                commDeg[cur] -= deg[k]
                wTo = {cur: 0.0}
                for j, w in Ak.items():
                    c = comm[j]
                    wTo[c] = wTo.get(c, 0.0) + w
                best = cur
                bestGain = wTo[cur] - res * deg[k] * commDeg[cur] / m2
                for c in sorted(wTo.keys()):
                    if c == cur:
                        continue
                    g = wTo[c] - res * deg[k] * commDeg[c] / m2
                    if g > bestGain + 1e-12:
                        bestGain = g
                        best = c
                comm[k] = best
                commDeg[best] += deg[k]
                if best != cur:
                    moved = True
                    movedAny = True
        if not movedAny:
            break
        remap = {}
        for k in range(n):
            if comm[k] not in remap:
                remap[comm[k]] = len(remap)
        nc = len(remap)
        nm = [[] for _ in range(nc)]
        nA = [dict() for _ in range(nc)]
        nSelf = [0.0] * nc
        for k in range(n):
            c = remap[comm[k]]
            nm[c].extend(members[k])
            nSelf[c] += selfW[k]
            for j, w in A[k].items():
                cj = remap[comm[j]]
                if cj == c:
                    nSelf[c] += w / 2
                else:
                    nA[c][cj] = nA[c].get(cj, 0.0) + w
        members, A, selfW = nm, nA, nSelf
        if len(members) == n:
            break
    members = sorted(members, key=lambda g: -len(g))   # stable: size-desc ids, community 0 the biggest
    for ci, g in enumerate(members):
        for k in g:
            out[k] = ci
    return out


# ================================================================ structure(U, wa, wb) ====================
_STRUCT = {}


def _struct_key(U, wa, wb):
    return f"{_u_key(U)}|{wa}|{wb}"


def structure(U, wa, wb):
    """index.html _cmvCompute(wa, wb), over strategy.universe()'s stocks in order: the residual-correlation
    matrix C over [wa..wb] (float32-valued), the broad clusters (cName/gi), tight cores (tName/ti), Louvain
    communities (mName/mi), medoid names, the drawing edges, and the anchor angles the layout starts from
    (only the colored nodes' — the gray nodes' angles are Math.random() in the JS: presentation, not a
    derivation). Pure over U; cached per (universe, wa, wb)."""
    key = _struct_key(U, wa, wb)
    hit = _STRUCT.get(key)
    if hit is not None:
        return hit
    fpath = CACHE_DIR / ("struct_" + hashlib.sha1(key.encode()).hexdigest()[:16] + ".json")
    if DISK_CACHE and fpath.exists():
        try:
            out = json.loads(fpath.read_text(encoding="utf-8"))
            _struct_memo(key, out)
            return out
        except Exception:
            pass
    t0 = time.time()
    stocks = U["stocks"]
    if not (0 <= wa < wb < len(U["dates"])):
        raise ValueError(f"comove window out of range: wa={wa} wb={wb} N={len(U['dates'])}")
    T = wb - wa
    gate = max(40, min(126, math.floor(T * 0.8)))      # enough of THIS window to correlate honestly
    cand = [s for s in stocks if s.get("px") and s.get("shares")]   # `!s.px || !s.shares` -> out
    noshares = sum(1 for s in stocks if s.get("px") and not s.get("shares"))   # excluded for an UNKNOWN share count (the pane sizes by cap): said out loud, never a silent shrink
    PX = _px_matrix(cand)
    R, fin = _log_returns(PX, wa, wb)
    keepm = fin >= gate
    keep = [s for s, k in zip(cand, keepm) if k]
    tk = [s["t"] for s in keep]
    R = R[keepm]
    M = len(keep)
    Z, NF = _zscores(R)
    C = _f32(_corr_matrix(Z, NF, CMV_MIN_OVERLAP))    # Float32Array C
    DM = _f32(1.0 - C)                                # Float32Array DM = 1 - C (the float32 C, subtracted in double, stored float32)
    alive, members, tightM = _avg_link_naive(DM.copy(), M)
    clusters = [members[k] for k in range(M) if alive[k] and members[k] is not None and len(members[k]) >= CLU_MIN_GROUP]
    clusters = sorted(clusters, key=lambda g: -len(g))
    colorable = clusters
    if clusters and len(clusters[0]) > M * CLU_BLOB_SHARE:   # the mega-blob rule: the market wearing a cluster's clothes -> gray "other"
        colorable = clusters[1:]
    cId = [-1] * M
    cName = []
    for gi, g in enumerate(colorable[:CMV_COLORS_N]):
        cName.append(_gname(tk, g, C))
        for k in g:
            cId[k] = gi
    tId = [-1] * M
    tName = []
    for g in sorted([g for g in tightM if len(g) >= 2], key=lambda g: -len(g)):
        tName.append(_gname(tk, g, C))
        ti = len(tName) - 1
        for k in g:
            tId[k] = ti
    # edges for DRAWING: strong pairs (row-major) + every node's top-2 by C (stable desc), first-seen order
    eSet = {}
    ia, ib = np.nonzero(np.triu(C >= CLU_EDGE, 1))
    for a, b in zip(ia.tolist(), ib.tolist()):
        eSet[a * M + b] = True
    for k in range(M):
        idx = np.delete(np.arange(M), k)
        order = idx[np.argsort(-C[k, idx], kind="stable")]
        for j in order[:2].tolist():
            eSet[min(k, j) * M + max(k, j)] = True
    edges = [{"a": x // M, "b": x % M, "w": float(C[x // M, x % M])} for x in eSet]
    mRaw = _louvain(C, M, PAIR_CUT, CLU_RESOLUTION)
    by = {}
    for k in range(M):
        if mRaw[k] >= 0:
            by.setdefault(int(mRaw[k]), []).append(k)
    mId = [-1] * M
    mName = []
    for g in sorted([g for g in by.values() if len(g) >= CLU_MIN_GROUP], key=lambda g: -len(g)):
        mName.append(_gname(tk, g, C))
        mi = len(mName) - 1
        for k in g:
            mId[k] = mi
    ncol = max(1, min(len(colorable), CMV_COLORS_N))
    nodes = []
    for k in range(M):
        gi = cId[k]
        pxb = keep[k]["px"][wb] if wb < len(keep[k]["px"]) else None       # the window-end close (None while the name is masked out)
        ip = keep[k].get("issuer_primary")
        pm = U["INSTR"].get(ip) if (ip and ip != keep[k]["t"]) else None
        sib = bool(pm and wb < len(pm["px"]) and pm["px"][wb] is not None)   # a sibling class whose primary trades at the window end: the primary's dot carries the company's cap
        mcap = (keep[k]["shares"] * pxb) if (keep[k].get("shares") and pxb and not sib) else None   # market cap = shares × close at the window end — COMPUTED (the same derivation the treemap uses), never a stored snapshot; the pane sizes dots by it
        nodes.append({"t": tk[k], "k": k, "gi": gi, "ti": tId[k], "mi": mId[k], "mcap": mcap})   # layout anchors are the CLIENT's derivation now (2026-09-01): a cluster anchors at the stretched centroid of its members' fixed name-homes - the index-angle anchors this file used to serve moved whole clumps whenever the enumeration order shuffled
    out = {"wa": wa, "wb": wb, "T": T, "gate": gate, "M": M, "excluded": {"noshares": noshares}, "nodes": nodes, "edges": edges,
           "cName": cName, "tName": tName, "mName": mName, "ncol": ncol,
           "C_b64": base64.b64encode(C.astype("<f4").tobytes()).decode("ascii"),   # row-major float32, the JS's Float32Array bytes
           "ms": round((time.time() - t0) * 1000)}
    if DISK_CACHE:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = fpath.with_suffix(".tmp")
            tmp.write_text(json.dumps(out), encoding="utf-8")
            os.replace(tmp, fpath)
            _prune_struct_cache()
        except Exception:
            pass
    _struct_memo(key, out)
    return out


STRUCT_DISK_KEEP = 48                                 # `sync windows` strikes a new (wa, wb) per scrub position: the disk cache is size-bounded, newest kept


def _prune_struct_cache():
    files = sorted(CACHE_DIR.glob("struct_*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    for f in files[STRUCT_DISK_KEEP:]:
        try:
            f.unlink()
        except Exception:
            pass


def _struct_memo(key, out):
    """A handful of windows in memory (the pane's window, the treemap's, a parity sweep) — oldest out."""
    if len(_STRUCT) >= 6:
        _STRUCT.pop(next(iter(_STRUCT)))
    _STRUCT[key] = out


# ================================================================ PIT vintages (index.html 3122-3229) ====
def cluster_universe(recs, PX, wa, wb):
    """index.html _clusterUniverse(wa, wb) over the given records (px only — no shares gate here): keep the
    names with >= min(40, TW*0.8) finite log returns over the window, z-score the market-residual returns,
    distances 1 - corr (overlap >= CLU_MIN_OVERLAP, else 1), the memoized average linkage.
    -> {tk, gid} or None when fewer than 20 names qualify."""
    TW = wb - wa
    R, fin = _log_returns(PX, wa, wb)
    keepm = fin >= min(40, TW * 0.8)
    tk = [s["t"] for s, k in zip(recs, keepm) if k]
    M = len(tk)
    if M < 20:
        return None
    Z, NF = _zscores(R[keepm])
    DM = _f32(1.0 - _corr_matrix(Z, NF, CLU_MIN_OVERLAP))   # dd = 1 - cc in double, stored Float32Array
    gid = _avg_link_memo(DM, M)
    return {"tk": tk, "gid": gid.tolist()}


def pit_grid(N):
    """index.html _pitGrid: vintage END indices PIT_LOOK-1, +PIT_STRIDE, ... < N-1 (anchored at 0, so appending
    sessions never moves an existing vintage)."""
    return list(range(PIT_LOOK - 1, N - 1, PIT_STRIDE))


_VINT = {}


def _vint_key(U, PX, wa, wb):
    """The vintage's identity = the CONTENT it clusters: the calendar dates of its window, the ticker list and
    the px slice — a rebuilt dataset with revised prices can never read a stale vintage (the JS keyed by
    dates + stocks.length and accepted that risk)."""
    h = hashlib.sha1()
    h.update(f"{U['dates'][wa]}|{U['dates'][wb]}|{PIT_LOOK}|{PIT_STRIDE}|".encode())
    h.update("|".join(s["t"] for s in U["stocks"]).encode())
    h.update(np.ascontiguousarray(PX[:, wa:wb + 1]).tobytes())
    return h.hexdigest()


def vintages(U, progress=None):
    """Every vintage of the PIT grid for U: [{v, wa, date, tk, gid}] (tk/gid empty when the vintage could not
    cluster — the JS stores {tk:[], gid:[]} then too). Each vintage cached on disk by its content key."""
    ukey = _u_key(U)
    hit = _VINT.get(ukey)
    if hit is not None:
        return hit
    dates = U["dates"]; N = len(dates)
    stocks = U["stocks"]
    PX = _px_matrix(stocks)
    out = []
    t0 = time.time()
    grid = pit_grid(N)
    for n, v in enumerate(grid):
        wa = v - PIT_LOOK + 1
        vk = _vint_key(U, PX, wa, v)
        fpath = CACHE_DIR / ("vint_" + vk[:20] + ".json")
        rec = None
        if DISK_CACHE and fpath.exists():
            try:
                rec = json.loads(fpath.read_text(encoding="utf-8"))
            except Exception:
                rec = None
        if rec is None:
            r = cluster_universe(stocks, PX, wa, v)
            rec = {"tk": r["tk"], "gid": r["gid"]} if r else {"tk": [], "gid": []}
            if DISK_CACHE:
                try:
                    CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    tmp = fpath.with_suffix(".tmp")
                    tmp.write_text(json.dumps(rec), encoding="utf-8")
                    os.replace(tmp, fpath)
                except Exception:
                    pass
            if progress is not None:
                progress(n + 1, len(grid))                # (done, total) — the server's /progress contract
        out.append({"v": v, "wa": wa, "date": dates[v], "tk": rec["tk"], "gid": rec["gid"]})
    _VINT.clear(); _VINT[ukey] = out
    return out


def pit_timeline(U, vints, t):
    """index.html _pitTimeline: the stock's peer set at each vintage — leave-one-out groupmates when the vintage
    clustered it with >= LENS_MIN_PEERS others, else CARRIED FORWARD from the previous vintage.
    -> [{v, date, members, note}]."""
    out = []
    prev = None
    for V in vints:
        members, note = None, "cluster"
        tk = V["tk"]
        if t in tk:
            ti = tk.index(t)
            g = V["gid"][ti]
            mem = [tk[k] for k in range(len(tk)) if V["gid"][k] == g and k != ti]
            if len(mem) >= LENS_MIN_PEERS:
                members = mem
        if members is None and prev is not None:
            members = prev["members"]; note = "carried from " + prev["date"]
        if members is not None:
            out.append({"v": V["v"], "date": V["date"], "members": members, "note": note})
            prev = {"members": members, "date": V["date"]}
    return out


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


def _composite_seq(U, pick, min_n):
    """index.html sectorRets / groupRets: the equal-weight daily return of the picked stocks (in `stocks` order,
    sequential sums, _dRet semantics), None when fewer than min_n contribute. The same quantity as
    indicators.composite_rets (which sums pairwise, ~1e-16 apart) — this one is the JS bit for bit."""
    N = len(U["dates"])
    recs = [s for s in U["stocks"] if pick(s)]
    if not recs:
        return [None] * N
    PX = _px_matrix(recs)
    A, B = PX[:, :-1], PX[:, 1:]
    with np.errstate(invalid="ignore", divide="ignore"):
        ok = np.isfinite(A) & np.isfinite(B) & (A > 0)
        R = np.where(ok, B / A - 1, 0.0)
    sm = _seqsum(R, axis=0); cnt = ok.sum(axis=0)
    out = [None] * N
    for i in range(1, N):
        if cnt[i - 1] >= min_n:
            out[i] = float(sm[i - 1] / cnt[i - 1])
    return out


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


def own_all_factors(U, base):
    """index.html _ownAllFactors: the hierarchical rolling factor stack — f1 = SPY, f2 = sector beyond market,
    f3 = subsector beyond sector; KxK normal equations kept incrementally over [i-LENS_LOOK, i-1] (bar i never
    enters its own fit), Gaussian elimination with partial pivoting, null under LENS_MIN_FIT_ALL bars or when
    rank-deficient; residual = rs - Σ beta·f over the factors present at the bar. -> {resid, beta, betaAt, use3}
    or None (never enough past anywhere)."""
    spy = U["spy"]["px"] if U.get("spy") else None
    if spy is None:
        return None
    px = base["px"]; N = len(px)
    rs = _simple_rets(px)
    sec_name = base.get("sector")
    sec = _composite_seq(U, lambda s: s.get("sector") == sec_name, 3) if sec_name else None
    gname, gmembers = I.subsector_of(base["t"])
    grp = _composite_seq(U, (lambda s, w=set(gmembers): s["t"] in w), 2) if gname else None
    f1 = [None] * N; f2 = [None] * N; f3 = [None] * N
    for i in range(1, N):
        m = _d_ret(spy, i)
        f1[i] = m
        if sec is not None and sec[i] is not None and m is not None:
            f2[i] = sec[i] - m
        if grp is not None and grp[i] is not None and sec is not None and sec[i] is not None:
            f3[i] = grp[i] - sec[i]
    use3 = any(v is not None for v in f3)
    F = [f1, f2, f3] if use3 else [f1, f2]
    K = len(F)
    A = [[0.0] * K for _ in range(K)]; Y = [0.0] * K
    n = 0

    def acc(i, sign):
        nonlocal n
        if i < 1 or i >= N or rs[i] is None or any(f[i] is None for f in F):
            return
        n += sign
        for a2 in range(K):
            Y[a2] += sign * F[a2][i] * rs[i]
            for b2 in range(K):
                A[a2][b2] += sign * F[a2][i] * F[b2][i]

    def solve():
        if n < LENS_MIN_FIT_ALL:
            return None
        M2 = [row[:] + [Y[i2]] for i2, row in enumerate(A)]
        for c in range(K):
            piv = c
            for r2 in range(c + 1, K):
                if abs(M2[r2][c]) > abs(M2[piv][c]):
                    piv = r2
            M2[c], M2[piv] = M2[piv], M2[c]
            if abs(M2[c][c]) < 1e-12:
                return None
            for r2 in range(K):
                if r2 == c:
                    continue
                f = M2[r2][c] / M2[c][c]
                for c2 in range(c, K + 1):
                    M2[r2][c2] -= f * M2[c][c2]
        return [row[K] / row[i2] for i2, row in enumerate(M2)]

    resid = [None] * N; betaAt = [None] * N
    last = None; anyfit = False
    for i in range(1, N):
        acc(i - 1, +1); acc(i - 1 - LENS_LOOK, -1)
        beta = solve()
        if beta is None or rs[i] is None:
            continue
        betaAt[i] = beta; last = beta; anyfit = True
        v = rs[i]
        for a2 in range(K):
            if F[a2][i] is not None:
                v -= beta[a2] * F[a2][i]
        resid[i] = v
    if not anyfit:
        return None
    return {"resid": resid, "beta": last, "betaAt": betaAt, "use3": use3}


def own_rall(U, base):
    """index.html ownInst(base, "rall"): P compounds the residuals strictly after the first bar; scale(i) =
    px[first]·P[i]/px[i] (1 where the close is not > 0); every close × its scale."""
    px = base["px"]; N = len(px)
    first = next((i for i, v in enumerate(px) if v is not None), -1)
    if first < 0:
        return {"none": "no prices"}
    fa = own_all_factors(U, base)
    if fa is None:
        return {"none": "÷all: never enough past to fit the factor stack (no SPY, no sector composite, or under " + str(LENS_MIN_FIT_ALL) + " bars)"}
    P = [0.0] * N; v = 1.0
    for i in range(N):
        if i > first and fa["resid"][i] is not None:
            v = v * (1 + fa["resid"][i])
        P[i] = v
    out = [None] * N
    for i in range(N):
        if px[i] is None:
            continue
        scale = (px[first] * P[i] / px[i]) if px[i] > 0 else 1
        out[i] = px[i] * scale
    return {"px": out, "first": first, "betas": [_js_num(x) for x in fa["beta"]], "use3": fa["use3"], "betaAt": fa["betaAt"]}


def own_rclu(U, base, t, vints):
    """index.html _pitInst(base, t): per vintage segment (bars STRICTLY after the vintage's window up to the next
    vintage's end), the equal-weight peer composite (>= 2 priced peers) reaching PIT_LOOK bars back so the
    first bar of the segment can fit, _pitFit over the segment, residuals compounded from the real close before
    the first residual (gaps left None). -> {px, first, betas, clu, pit} or {none}."""
    tl = pit_timeline(U, vints, t)
    if not tl:
        return {"none": (NOMEMBER if not any(s["t"] == t for s in U["stocks"]) else "no vintage ever clustered " + t + " with >= " + str(LENS_MIN_PEERS) + " peers")}
    px = base["px"]; N = len(px)
    rs = _simple_rets(px)
    rr = [None] * N; betaAt = [None] * N; vintOf = [-1] * N
    INSTR = U["INSTR"]
    for k, seg in enumerate(tl):
        a = seg["v"] + 1
        b = tl[k + 1]["v"] if k + 1 < len(tl) else N - 1
        if a > b:
            continue
        insts = [INSTR[m] for m in seg["members"] if INSTR.get(m) is not None and INSTR[m].get("px")]
        if len(insts) < 2:
            continue
        rp = [None] * N
        for i in range(max(1, a - PIT_LOOK), b + 1):
            s2 = 0.0; c = 0
            for x in insts:
                p0, p1 = x["px"][i - 1], x["px"][i]
                if p0 is not None and p1 is not None and p0 > 0 and p1 > 0:
                    s2 += p1 / p0 - 1; c += 1
            if c >= 2:
                rp[i] = s2 / c
        bA, rA = _pit_fit_1(rs, rp, a, b, PIT_LOOK, LENS_MIN_FIT)
        for i in range(a, b + 1):
            if bA[i] is not None:
                betaAt[i] = bA[i]
            if rA[i] is not None:
                rr[i] = rA[i]
            vintOf[i] = k
    out, first, gaps = _anchored_path(rr, px)
    if out is None:
        return {"none": "no bar with a fitted residual"}
    lb = _last_beta(betaAt)
    last = tl[-1]
    return {"px": out, "first": first, "betas": [_js_num(lb) if lb is not None else "?"],
            "clu": {"members": last["members"], "date": last["date"], "note": last["note"], "v": last["v"]},
            "pit": {"look": PIT_LOOK, "stride": PIT_STRIDE, "first": first, "gaps": gaps, "vints": tl, "vintOf": vintOf, "betaAt": betaAt}}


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


OWN_KINDS = ("rspy", "rall", "rclu", "rpair")
NOMEMBER = "not an S&P 500 member: ÷cluster discovers peers by clustering the members-only universe (ETFs and baskets are factors, not peers), so a non-member has no peer group to divide out"   # the plain sentence the browser shows (the JS badge's wording); nothing is substituted for it
_OWN = {}                                              # (universe, ticker, lens) -> own_series result: /candles, /indicators and the Signal test each ask for the same series (rpair is ~0.3s of rolling sums)


def own_series(U, tk, kind, progress=None):
    """The closes-only own-moves path of tk under lens `kind` (rspy | rall | rclu | rpair): {kind, t, px (full
    calendar, None where undefined), first, betas, + the lens's metadata (rall: use3/betaAt; rclu: clu/pit;
    rpair: pair)} — or {kind, t, none: <why>} when the lens is UNDEFINED for the name (the browser then shows
    that reason; nothing is fabricated). Intraday has no own-moves: the caller refuses it. Memoized per
    (universe, ticker, lens)."""
    tk = tk.upper().replace(".", "-")
    if kind not in OWN_KINDS:
        raise ValueError(f"unknown own-moves lens {kind!r} (rspy|rall|rclu|rpair)")
    key = f"{_u_key(U)}|{tk}|{kind}"
    hit = _OWN.get(key)
    if hit is not None:
        return hit
    base = base_record(U, tk)
    if base is None or not base.get("px"):
        raise ValueError(f"{tk}: not in the dataset")
    if kind == "rspy":
        r = own_rspy(U, base)
    elif kind == "rall":
        r = own_rall(U, base)
    elif kind == "rclu":
        r = own_rclu(U, base, tk, vintages(U, progress))
    else:
        r = own_rpair(U, base, tk)
    r["kind"] = kind; r["t"] = tk
    if len(_OWN) >= 32:
        _OWN.pop(next(iter(_OWN)))
    _OWN[key] = r
    return r


def lens_universe():
    """The ONE peer universe of every lens and of the co-move structure: strategy.universe() — the S&P members'
    survivorship-masked records + SPY (the browser's `stocks` / INSTR / BENCH.SPY)."""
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
    {kind, t, first, betas, none?, rall: use3/betaAt, rclu: clu/pit, rpair: pair}."""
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

    # (1) structure(): T = 250 days. A, B, C share a hidden factor (B IS the factor -> the medoid); D and E move
    # against each other; Z00..Z24 are independent noise (so {A,B,C} is 10% of the universe — under the 18% blob
    # rule; in a 5-name universe the rule would gray the only cluster as "the market"). F prices only 10 days ->
    # below the gate -> excluded.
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
    st = structure(U, 0, N - 1)
    tks = [n["t"] for n in st["nodes"]]
    chk("gate: F (9 finite returns < gate 126) is excluded; 30 names kept in universe order", tks == ["A", "B", "C", "D", "E"] + [f"Z{k:02d}" for k in range(25)] and st["gate"] == 126, str(tks))
    Cm = np.frombuffer(base64.b64decode(st["C_b64"]), dtype="<f4").reshape(st["M"], st["M"]).astype(np.float64)
    chk("C symmetric with unit diagonal, float32-valued", np.allclose(Cm, Cm.T) and np.all(np.diag(Cm) == 1.0))
    gi = {n["t"]: n["gi"] for n in st["nodes"]}
    chk("broad cluster {A,B,C} = group 0, D/E/noise unclustered", gi["A"] == 0 and gi["B"] == 0 and gi["C"] == 0 and all(v == -1 for t, v in gi.items() if t not in ("A", "B", "C")), str(gi))
    chk("cName = ['B group · x.xx (3)'] (the medoid = the factor itself), nothing else named",
        len(st["cName"]) == 1 and st["cName"][0].startswith("B group · ") and st["cName"][0].endswith(" (3)"), str(st["cName"]))
    ti = {n["t"]: n["ti"] for n in st["nodes"]}
    chk("tight core {A,B,C} (avg corr >= 0.5) is the ONLY core, tName[0] medoid B", ti["A"] == 0 and ti["B"] == 0 and ti["C"] == 0 and all(v == -1 for t, v in ti.items() if t not in ("A", "B", "C")) and len(st["tName"]) == 1 and st["tName"][0].startswith("B group"), str(ti) + str(st["tName"]))
    mi = {n["t"]: n["mi"] for n in st["nodes"]}
    chk("Louvain community {A,B,C} on the >= 0.38 graph is the only one; D/E/noise none", mi["A"] == 0 and mi["B"] == 0 and mi["C"] == 0 and all(v == -1 for t, v in mi.items() if t not in ("A", "B", "C")) and len(st["mName"]) == 1, str(mi))
    ek = {(e["a"], e["b"]) for e in st["edges"]}
    deg = {}
    for a, b in ek:
        deg[a] = deg.get(a, 0) + 1; deg[b] = deg.get(b, 0) + 1
    chk("edges: every strong pair (>= 0.38) present, every node has >= 2 edges (top-2 rule), w = C exactly",
        (0, 1) in ek and (1, 2) in ek and (0, 2) in ek and all(deg.get(k, 0) >= 2 for k in range(st["M"])) and all(e["w"] == Cm[e["a"], e["b"]] for e in st["edges"]))
    chk("colored groups: A/B/C clustered as gi 0 (one color -> ncol 1), gray nodes gi -1", st["ncol"] == 1 and st["nodes"][0]["gi"] == 0 and st["nodes"][3]["gi"] == -1)
    # (1b) the blob rule by construction: with ONLY A..E the 3-cluster is 60% of the universe -> grayed, cName empty
    stb = structure(_rig_universe(["A", "B", "C", "D", "E"], [A, B, Cc, D, Ee]), 0, N - 1)
    chk("blob rule: a cluster over 18% of the universe is 'the market' -> no named broad cluster (tight core / community still named)",
        stb["cName"] == [] and len(stb["tName"]) == 1 and len(stb["mName"]) == 1 and all(n["gi"] == -1 for n in stb["nodes"]))
    # (1c) the medoid rule by construction: 3 names where X correlates 0.9 with both others and they 0.5 with each other
    Cx = np.array([[1, .9, .9], [.9, 1, .5], [.9, .5, 1]])
    chk("medoid = the member with the highest mean corr (X), avg 0.9", _medoid([1, 0, 2], Cx) == (0, 0.9))
    # (1d) Louvain ANTI-CHAINING by construction (the browser's 15n rig, moved here with the algorithm): two 3-cliques at 0.9
    # joined by ONE 0.5 bridge must stay TWO communities — chaining was the reason the dendrogram was rejected for the lens;
    # and the same matrix twice -> the identical partition (determinism is load-bearing: both machines must agree)
    R6 = np.eye(6)
    for a2, b2, v2 in [(0, 1, .9), (0, 2, .9), (1, 2, .9), (3, 4, .9), (3, 5, .9), (4, 5, .9), (2, 3, .5)]:
        R6[a2, b2] = R6[b2, a2] = v2
    l1 = _louvain(R6, 6, PAIR_CUT, CLU_RESOLUTION).tolist(); l2 = _louvain(R6, 6, PAIR_CUT, CLU_RESOLUTION).tolist()
    chk("Louvain: two bridged 3-cliques stay TWO communities (no chaining), deterministic", l1[0] == l1[1] == l1[2] and l1[3] == l1[4] == l1[5] and l1[0] != l1[3] and l1 == l2, str(l1))

    # (2) cluster_universe + PIT timeline: 24 names, 3 factor groups of 8; group 1 = names 0-7.
    N = 400
    f1 = rng.normal(0, 0.02, N); f2 = rng.normal(0, 0.02, N); f3 = rng.normal(0, 0.02, N)
    names = [f"N{k:02d}" for k in range(24)]
    PXl = []
    for k in range(24):
        base = [f1, f2, f3][k // 8]
        PXl.append(path(base + rng.normal(0, 0.005, N)))
    U2 = _rig_universe(names, PXl)
    PX2 = _px_matrix(U2["stocks"])
    cu = cluster_universe(U2["stocks"], PX2, 0, 125)
    gids = cu["gid"]
    chk("cluster_universe: three groups of 8 by construction (0-7 / 8-15 / 16-23)",
        len(set(gids[0:8])) == 1 and len(set(gids[8:16])) == 1 and len(set(gids[16:24])) == 1 and len({gids[0], gids[8], gids[16]}) == 3, str(gids))
    vints = vintages(U2)
    chk("PIT grid over 400 sessions: ends 125, 146, ... < 399 -> 14 vintages", [v["v"] for v in vints] == list(range(125, 399, 21)) and len(vints) == 14)
    tl = pit_timeline(U2, vints, "N03")
    chk("timeline: N03's peers = the other seven of group 1 at every vintage, note 'cluster'",
        len(tl) == 14 and all(sorted(seg["members"]) == [f"N{k:02d}" for k in range(8) if k != 3] and seg["note"] == "cluster" for seg in tl))
    # (2b) rclu by construction: a 25th name S = 2 x the group-1 composite in RETURNS -> beta 2 exactly, residual 0, path flat at its anchor
    comp = [None] + [float(np.mean([PXl[k][i] / PXl[k][i - 1] - 1 for k in range(8)])) for i in range(1, N)]
    S = [100.0]
    for i in range(1, N):
        S.append(S[-1] * (1 + 2 * comp[i]))
    U3 = _rig_universe(names + ["S"], PXl + [S])
    v3 = vintages(U3)
    tl3 = pit_timeline(U3, v3, "S")
    chk("S clusters with group 1 (its residual log returns track theirs)", len(tl3) == 14 and all(sorted(seg["members"]) == [f"N{k:02d}" for k in range(8)] for seg in tl3), str([len(s["members"]) for s in tl3]))
    r3 = own_series(U3, "S", "rclu")
    okflat = r3.get("px") is not None and all(abs(v / r3["px"][r3["first"] - 1] - 1) < 1e-9 for v in r3["px"] if v is not None)
    chk("÷cluster of S: beta 2.00, path FLAT at the anchor (residual 0 by construction), first bar 126 (window 125 + 1)",
        okflat and r3["betas"] == [2.0] and r3["first"] == 126 and r3["pit"]["vintOf"][126] == 0 and r3["pit"]["gaps"] == 0, str((r3.get("betas"), r3.get("first"), r3.get("none"))))
    # (2c) N03 (= f1 + small noise) against its seven groupmates: beta ~1; a name outside the universe -> nomember
    r4 = own_series(U2, "N03", "rclu")
    chk("N03 rclu: series exists, anchor is N03's real close, beta ~1 (its peers ARE its factor)", r4.get("px") is not None and abs(r4["betas"][0] - 1) < 0.1 and r4["px"][r4["first"] - 1] == PXl[3][r4["first"] - 1], str(r4.get("betas")))
    chk("a name outside the members universe: undefined, said plainly", own_series(_rig_universe(names, PXl, spy=path(f1)), "SPY", "rclu").get("none") == NOMEMBER)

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
    U6 = _rig_universe(names + ["S"], [[100.0] * N] * 24 + [S])
    r6 = own_series(U6, "S", "rpair")
    chk("flat peers: ÷pairwise undefined (none), not a fabricated path", r6.get("px") is None and "no co-mover" in r6.get("none", ""))

    # (4) rspy / rall by construction: SPY = path(f1); sector Q = {X, XH, Q0..Q3} with Q0..3 = f1 + f2 (f2 independent),
    # X = f1 (IS the market), XH = f1 + (4/11) f2 -> the sector-beyond-market factor is (4/11 + 4)/6 f2 = (8/11) f2, so
    # XH loads exactly 0.5 on it. Betas by construction: X (1, 0), XH (1, 0.5); residual 0 -> flat paths.
    spy = path(f1)
    secn = {f"Q{k}": "Q" for k in range(4)}
    Qs = [path(f1 + f2) for _ in range(4)]
    Xs = path(f1)
    Xh = path(f1 + (4 / 11) * f2)
    U7 = _rig_universe(["X", "XH"] + list(secn), [Xs, Xh] + Qs, sectors={"X": "Q", "XH": "Q", **secn}, spy=spy)
    r7 = own_series(U7, "X", "rspy")
    chk("÷SPY of a stock that IS SPY: flat at px[first] within 1e-12", all(abs(v / Xs[0] - 1) < 1e-12 for v in r7["px"] if v is not None) and r7["first"] == 0)
    r8 = own_series(U7, "X", "rall")
    chk("÷all of X (= SPY): betas (1.00, 0.00), use3 false, path flat within 1e-9, first fit at bar 61 (60 past bars)",
        r8.get("betas") == [1.0, 0.0] and r8["use3"] is False and all(abs(v / Xs[0] - 1) < 1e-9 for v in r8["px"] if v is not None) and r8["betaAt"][60] is None and r8["betaAt"][61] is not None, str((r8.get("betas"), r8.get("none"))))
    r9 = own_series(U7, "XH", "rall")
    chk("÷all of XH: betas (1.00, 0.50), flat", r9.get("betas") == [1.0, 0.5] and all(abs(v / Xh[0] - 1) < 1e-9 for v in r9["px"] if v is not None), str(r9.get("betas")))
    chk("÷all of a name with no sector composite (SPY itself): undefined, never fabricated", own_series(U7, "SPY", "rall").get("none", "").startswith("÷all"))
    wk = own_candles("X", "rspy", "1W", U=U7)
    chk("closes-only candles through the ONE resampler: 1W buckets the own path (c only, o/h/l/vw None), 5 sessions per full week, v = the week's RAW volume (5 x 1.0 in the rig)",
        len(wk) > 10 and all(c["o"] is None and c["vw"] is None and c["c"] is not None for c in wk) and wk[1]["di"] - wk[1]["diStart"] == 4 and wk[1]["v"] == 5.0 and wk[1]["c"] == r7["px"][wk[1]["di"]])
    dy = own_candles("X", "rspy", "1D", U=U7)
    chk("1D own candles: one per own bar, v = the day's raw volume, c = the own path", len(dy) == sum(1 for v in r7["px"] if v is not None) and all(c["v"] == 1.0 and c["c"] == r7["px"][c["di"]] for c in dy))
    _OWN.clear()
    chk("own_meta: the lens metadata without the path (kind/t/first, no px)", (lambda m: m["kind"] == "rspy" and m["t"] == "X" and m["first"] == 0 and "px" not in m)(own_meta("X", "rspy", U=U7)))
    try:
        own_candles("X", "rspy", "5m", U=U7); bad = False
    except ValueError:
        bad = True
    chk("intraday own-moves = an error, never a fabrication", bad)
    chk("an undefined lens serves NO candles (rall of SPY: no sector composite)", own_candles("SPY", "rall", "1D", U=U7) == [] and own_meta("SPY", "rall", U=U7).get("none", "").startswith("÷all"))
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
    chk("rig universes keyed by CONTENT (U3 vs U5 vs U6 share names+N, differ in prices)", len({_u_key(U3), _u_key(U5), _u_key(U6)}) == 3)
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails




# "the strategy we choose for tiling should apply it on the cluster as well, considering the cluster as a
# financial instrument, and anything inside the cluster also applies the tiling used" — every treemap
# territory is an INSTRUMENT scored by the SAME metric as the tiles inside it. Membership is FROZEN at the
# clustering window (snapshot tier — no lineage yet); the metric evaluates at any (i, w) the map asks.
_GS = {}


def _territories(U, kind, wa, wb):
    """{displayKey: [member records]} for one grouping. kind "sector" = the GICS partition (wa/wb unused);
    "broad"/"tight"/"comm" = the structure(U, wa, wb) partition — keys are the display prefix the browser
    groups by ("CRM group"), unique per structure (one medoid per group). Unclustered/other is NOT emitted:
    a grab bag is a container, not an instrument (the hdrAvg precedent)."""
    if kind == "sector":
        out = {}
        for s2 in U["stocks"]:
            sec = s2.get("sector")
            if sec:
                out.setdefault(sec, []).append(s2)
        return out
    st = structure(U, wa, wb)
    names, field = (st["cName"], "gi") if kind == "broad" else (st["tName"], "ti") if kind == "tight" else (st["mName"], "mi")
    by_t = {s2["t"]: s2 for s2 in U["stocks"]}
    out = {}
    for nd in st["nodes"]:
        gi = nd[field]
        if gi is not None and gi >= 0:
            rec = by_t.get(nd["t"])
            if rec is not None:
                out.setdefault(names[gi].split(" · ")[0], []).append(rec)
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
    else:
        out = {"_undef": True}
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


def _wt_members(node, out=None):
    if out is None:
        out = {}
    mem = list(node.get("atoms") or [])
    for c in node.get("children") or []:
        _wt_members(c, out)
        mem += out[c["id"]]
    out[node["id"]] = mem
    return out


def world_tree(U, wa, wb):
    """The full measured hierarchy for the world universe over [wa..wb]; cached (memory + disk)."""
    key = _struct_key(U, wa, wb) + "|wtree11"   # wtree11: every node carries xy (fixed-start deflated subspace iteration, Rayleigh-scaled, cohesion-weighted masses, centred, unit RMS)
    hit = _WTREE.get(key)
    if hit is not None:
        return hit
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
    if "--time" in sys.argv:                          # real-data timings: structure over the last 126/504 sessions, the vintage grid, the four lenses on MSFT
        U = E.universe(); N = len(U["dates"])
        for w in (126, 504):
            t0 = time.time(); s = structure(U, N - w, N - 1); print(f"structure({N - w},{N - 1}): M={s['M']} clusters={len(s['cName'])} tight={len(s['tName'])} comm={len(s['mName'])} edges={len(s['edges'])} {time.time() - t0:.2f}s (compute {s['ms']}ms)")
        t0 = time.time(); v = vintages(U, progress=lambda d, t: print(f"  vintage {d}/{t} {time.time() - t0:.1f}s") if d % 10 == 0 else None); print(f"vintages: {len(v)} in {time.time() - t0:.1f}s")
        for k in OWN_KINDS:
            t0 = time.time(); r = own_series(U, "MSFT", k); print(f"MSFT {k}: first={r.get('first')} betas={r.get('betas')} none={r.get('none')} {time.time() - t0:.2f}s")
            t0 = time.time(); rows = _c.candles("MSFT", "1W", own=k); print(f"  candles(MSFT, 1W, own={k}): {len(rows)} rows (memo hit) {time.time() - t0:.2f}s · last v={rows[-1]['v'] if rows else None}")
        sys.exit(0)
    sys.exit(0 if _selftest() else 1)
