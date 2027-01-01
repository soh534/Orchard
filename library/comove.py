"""The CO-MOVE STRUCTURE and the OWN-MOVES lenses, server-side ([[server-computes-client-renders]]).

Ported, line for line and bit-exact, from the browser's JS (deleted from viz/index.html 2026-08-18 after the
in-page parity harness matched every value):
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

import asking
import fileio
import base64
import hashlib
import json
import math
import os
import sys
import threading
from memo import Memo
import time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles as _c
import strategy as E
import dataset_query as dq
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
_WTREE_ID = {}                              # THE TREE'S IDENTITY, once per process (wtree()): what makes a tree - the measure of 'move together' and the shape it cuts - read from its code; the tree's cache carries it, so a new measure makes its trees again; the names and chains are memory and never carry it (a registry is keyed by the tree's shape, _names_key; the chains by their clustering, Struct.chain_key), so a tree made again the same keeps them (2026-10-26: the old tree's names on the new tree's nodes, shifted one box over; a page's node id refused by the server)
CMV_MIN_OVERLAP = 40                        # index.html 4457: the co-move MATRIX's overlap floor is the literal 40, not CLU_MIN_OVERLAP (30) — kept apart on purpose

from paths import kept_dir, KEPT_MEMORY
CACHE_DIR = kept_dir("comove_by_id")                # .local/derived: disposable, rebuilt from the store; 2026-10-08 a new location - its trees, names and chains name securities by permanent id (the "comove" folder, by ticker, is removed by hand)
_CONTENT_KINDS = ("wtree_", "names_")             # content-addressed kinds: a file's name is the key of the content it was built from (a proving instance links them in, proving.link_shared)
DISK_CACHE = True                           # the rigs flip this off


# ================================================================ JS-arithmetic helpers ==================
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
    """M x N float64 of px, NaN where the browser has null."""
    return _matrix(recs, "px")


def _u_key(U):
    """The universe's identity for the memory caches: dataset mtime + universe kind/floor + the universe's shape and tickers (a
    rebuilt dataset of the same shape never reads a stale entry; a different mask over the same tickers is a different universe)."""
    if U.get("key") is not None:
        return str(U["key"])
    tick = hashlib.sha1("|".join(s["t"] for s in U["stocks"]).encode()).hexdigest()[:12]
    return f"{dq._load()['mtime']!r}|{U['kind']}|{U['floor']!r}|{len(U['dates'])}|{len(U['stocks'])}|{tick}"


# ================================================================ the residual-correlation core =========
def _log_returns(PX, wa, wb):
    """index.html 4429-4432 / 3128: r[i-wa-1] = Math.log(px[i]/px[i-1]) for i in wa+1..wb where both > 0, NaN
    else; -> M x T and the per-row finite count. (The own-moves lenses' day grid; the structure reads _log_returns_of.)"""
    with np.errstate(invalid="ignore", divide="ignore"):
        A, B = PX[:, wa:wb], PX[:, wa + 1:wb + 1]
        ok = (A > 0) & (B > 0)
        R = np.where(ok, v8_log(np.where(ok, B / A, 1.0)), np.nan)
    return R, ok.sum(axis=1)


def _log_returns_of(CL):
    """Each candle's log return over the candle before it, from a closes block whose first column is the candle before the window:
    name x candle inside, NaN unless both closes are positive; and the per-row finite count."""
    with np.errstate(invalid="ignore", divide="ignore"):
        A, B = CL[:, :-1], CL[:, 1:]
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
    """HOW OFTEN TWO NAMES MAKE THE SAME MOVE (2026-10-26, after the MSFT box): for every pair a<b, over the candles both have,
    the share of candles their residual moves (Z: the market's or the parent composite's move removed) point the same way less the
    share they point apart - the agreement (same - apart) / overlap, in [-1, 1] - placed on the correlation's own scale as
    sin(pi x agreement / 2): for a pair whose moves are jointly normal that is exactly their correlation, so the cut, the cohesion,
    the medoid and the pane's words read it as before. A candle's SIZE no longer counts, only its direction: an earnings jump is one
    candle like any other, and one shared announcement day cannot glue strangers (MSFT with BAX, HII and WTW over 2026-07..10: 0.6 by
    the mean product of the moves, 0.25 without that one day). Before: the mean product of the z-scores (Pearson's), the page's old
    arithmetic. 0 below min_overlap shared candles. -> the DOUBLE matrix (symmetric, diagonal 1).
    THE SCALE IS THE SHARE ITSELF (the first cut tried sin(pi a / 2), the correlation of a jointly normal pair with that agreement: it
    stretches small chance values by half again - noise crossed the merge cut and strangers glued by chance; removed): the merge cut
    CLU_CUT = 0.80 on 1 - agreement now says 'the same way on at least 60 % of the candles they share', the ink thresholds 67.5 % and
    37.5 %, each a frequency a person can check on the chart."""
    S = np.where(NF, np.sign(Z), 0.0)                                   # +1 up, -1 down against the composite; 0 where missing (or exactly flat)
    F = NF.astype(np.float64)
    agree = S @ S.T                                                     # THE COUNT, ONE PRODUCT: the same way counts +1, apart -1, a missing candle 0 - whole numbers, the same sum in any order
    n2 = F @ F.T                                                        # the candles both have
    with np.errstate(invalid="ignore", divide="ignore"):
        C = np.where(n2 >= min_overlap, np.clip(agree / np.maximum(n2, 1), -1.0, 1.0), 0.0)
    np.fill_diagonal(C, 1.0)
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


def _size(sz):
    """A size string ('126D', '6M') -> (n, '1<unit>'): how many of the calendar's unit; refused naming it when it is no size."""
    import exchange_time as XT
    n, _u = XT.size_of(sz)
    return n, "1" + sz[len(str(n)):]


_STRUCTS = Memo(8)                                   # THE STRUCTURES MADE, by what each is and what it read (Struct): a walk's birth, its previous birth and a reader's moment or two
_STRUCTS_MADE = [0]                                   # how many structures this process has made (not read from _STRUCTS): the rig's count - a process's memory, so private: a public upper-case name is a constant of the code (kept.code_id)


def _made(M, a, end):
    """A structure's own making from its matrix: its slots, its names and its closes with the candle before the window first (a column of
    nothing where the lifelong window begins at the matrix's first slot: the first return is unknown); its key filled at its first read."""
    _STRUCTS_MADE[0] += 1
    j0, j1 = M.slots(a, end)
    if j0 >= 1:
        closes = np.asarray(M.vals("c", j0 - 1, j1)).view()
    else:
        c0 = np.asarray(M.vals("c", 0, j1), dtype=np.float64)
        closes = np.concatenate([np.full((c0.shape[0], 1), np.nan), c0], axis=1)
    closes.flags.writeable = False                                    # every reader holds this one array: none can change it under another
    return {"j0": j0, "j1": j1, "ids": tuple(M.ids), "closes": closes, "key": None}


class Struct:
    """THE CLUSTERING'S WINDOW (the world program's step 3, 2026-10-13): a set (kind, floor) at a size (res) over the stretch a window
    (`win`, a size - the calendar's unit counted back by the one cut) lays ending at the moment b, in the parts of the trading day `eth`
    names - its candles the world matrix's (world.matrix over [the candle before a, b)), `ids` its names, `closes` name x candle with the
    candle before the window first (the first return is that candle's), `key` what the structure is a function of (the closes inside and
    the roster, hashed - never the dataset's mtime: a tree of a window whose prices did not change is the same tree), `chain_key` the
    chain registry's home (the set, the size and the window - a lineage outlives every rebuild). `facts` (id -> sector, shares) are the
    world's records, or a rig's own; a rig hands a matrix built in memory (M) and its previous windows read the same one."""

    def __init__(self, kind, floor, res, win, b, eth="0", M=None, facts=None, cad=None):
        import exchange_time as XT
        self.kind, self.floor, self.res, self.win, self.b, self.eth = kind, float(floor), res, win, int(b), eth
        if M is None:
            self.b = _c.known_by(self.b)[0]                           # AS FAR AS THE DATA REACHES BY THE MOMENT (2026-11-01): a candle ended by the clock but not yet come whole is not a fact - the structure's candles are those ended by the moment the market's data reaches
        self.parts, _pool = _c.parts_of_eth(eth)
        cal = XT.Calendar.xnys()
        self.all = str(win) == "all"                                     # THE LIFELONG WINDOW (2026-10-30): every candle of the size known at the moment - from the data's first candle (a rig's hand matrix: its first slot)
        if not self.all and (not str(win).lstrip("-").isdigit() or int(str(win).lstrip("-")) < 1):
            raise ValueError("a clustering's window is a count of candles of its size (2026-10-14), or all - every candle known at the moment (2026-10-30): %r" % (win,))
        self.cad = cad or None
        if self.cad:                                                  # THE CLUSTERING IN FORCE AT A MOMENT (the cadence): a clustering with a cadence is re-formed at the close of each slot of the cadence's size and stands until the next closes - the structure at b is the one born at the end of the last cadence slot ended by b (none ended yet: b itself)
            no = XT.cadence_refused(cal, res, self.cad)                 # never finer than the clustering's candles
            if no:
                raise ValueError(no)
            slot = XT.ended_by(cal, self.b, self.cad, self.parts)
            if slot is not None:
                self.b = int(slot[1])
        last = XT.ended_by(cal, self.b, res, self.parts)              # A STRUCTURE IS MADE OF ENDED CANDLES (2026-10-27): the last candle of its size ended by its moment - a candle under way is not yet a fact, so a structure at a moment inside a session is the structure of the candles ended by then (a session is known at its close), the same at every moment until the next candle ends, and derivable again at any later moment. (Before: the window held the candle under way as it stood at the clock - the feed's tail - so the tree moved every minute at the live edge and a circle chosen there could not be resolved a minute later: 'not the clustering this moment's world gives'.)
        self.end = int(last[1]) if last is not None else self.b     # the structure's last candle's end: its window ends here, its key names it
        if self.all:
            first_ns = int(M.starts[0]) if M is not None else int(dq._load()["matrix"]["starts"][0])
            bf = XT.begun_from(cal, first_ns, res, self.parts)       # the first candle of the size begun at or after the data's first moment
            self.a = int(bf[0]) if bf is not None else first_ns
        else:
            self.a = XT.back(cal, self.end, int(str(win).lstrip("-")), res, self.parts)   # the window's n whole candles ended by self.end
        self.hand = M is not None
        self.world = None                                             # THE WORLD THIS STRUCTURE IS READ FROM: as known at its own moment (a rig's hand matrix has none)
        if M is None:
            import world as _world
            self.world = dq.world_at(self.b)                          # ONE TREE PER MOMENT (2026-10-26): the structure derives its world from its own moment and hands it to everything it reads - the treemap's tree and the tree a cluster recipe resolves against are one object with one key (built from the world as it stands, the two once differed and every node id named another circle)
            M = _world.matrix(self.world, kind, self.floor, res, XT.back(cal, self.a, 1, res, self.parts), self.end, self.parts)   # to the last ended candle: nothing under way is read
        self.M = M
        import world as _world
        what = (kind, self.floor, res, str(win), self.b, self.end, self.a, eth, self.cad, _world.set_id(M))   # A STRUCTURE IS ONE THING AT ITS MOMENT, MADE ONCE: what it is, and what it read - its names, their cells and who was in the set (world.set_id), never the world's version
        made = _STRUCTS.get(what)
        if made is None:
            made = _STRUCTS.put(what, _made(M, self.a, self.end))
        self._made = made
        self.j0, self.j1 = made["j0"], made["j1"]
        self.ids = list(made["ids"])
        self.closes = made["closes"]                                  # one array for every reader of the structure: read only
        self._facts = facts
        self._reads = {}                                              # the measure stretches this structure has read: (am, bm, res, ids) -> the matrix (_over); a reader's own, never the memo's (a stretch past the moment reads the session under way afresh)

    @property
    def key(self):
        if self._made["key"] is None:
            import exchange_time as XT
            h = hashlib.sha1(np.ascontiguousarray(self.closes).tobytes())
            h.update("|".join(self.ids).encode())
            self._made["key"] = f"{self.kind}|{self.floor!r}|{self.res}|{self.win}|{XT.wall(self.end)}|{h.hexdigest()[:16]}"   # the end of the last candle it is made of (2026-10-27): every moment inside the next candle names the same structure
        return self._made["key"]

    @property
    def chain_key(self):
        return f"{self.kind}|{self.floor!r}|{self.res}|{self.win}|chains3"   # THE CHAINS ARE MEMORY, KEYED BY THE CLUSTERING THEY FOLLOW (its set, size and window): never the tree builder's code, for they cannot be made again (chains3: chains2 carried the code identity)

    def prev(self, prev_b):
        """The same window ending at another moment (the previously shown one): the structure continuity is read against."""
        return Struct(self.kind, self.floor, self.res, self.win, prev_b, self.eth, self.M if self.hand else None, self._facts, self.cad)

    def facts(self):
        """id -> {sector, shares} for the structure's names."""
        if self._facts is None:
            by = (self.world if self.world is not None else dq._load())["by_t"]   # a rig's hand structure has no world of its own: its facts are given, or read as they stand
            self._facts = {t: {"sector": (by.get(t) or {}).get("sector"), "shares": (by.get(t) or {}).get("shares")} for t in self.ids}
        return self._facts

    def _over(self, am, bm, res, ids=None):
        """The matrix of this set (or of the named ids, their own cells) over the measure stretch [am, bm) at `res` with the candle
        before it; a rig's own matrix. A STRUCTURE READS A MEASURE STRETCH ONCE (2026-11-11, the tree's 114 s at the open: group_scores
        measured each of 105 territories through here and each read the whole set's matrix again - a candle under way kept by no reply was
        read 105 times in one ask, 55,335 store reads, and could have been 105 versions of the newest candle): the first read is kept on
        the structure, and every territory, root or leaf, takes its rows from that one matrix. A structure lives as long as the ask that
        made it, so the next ask reads the session under way afresh."""
        if self.hand:
            return self.M
        key = (int(am), int(bm), res, tuple(ids) if ids is not None else None)
        got = self._reads.get(key)
        if got is None:
            got = self._reads[key] = self._read(am, bm, res, ids)
        return got

    def _read(self, am, bm, res, ids):
        import exchange_time as XT
        import world as _world
        cal = XT.Calendar.xnys()
        w = self.world if am < self.b else dq.world_at(bm)        # A MEASURE PAST THE STRUCTURE'S MOMENT READS THE WORLD AS OF ITS OWN END (2026-10-29): a stretch that BEGINS at or after the structure's moment (the forward colour window); a stretch that ends inside the candle under way keeps the structure's own world - A STRUCTURE IS MADE OF ENDED CANDLES: a stretch's return is known at bm, and the world as of the structure's moment has no slot after it - the treemap's forward colour window ("+1") met "cannot reshape array of size 498 into shape (498,2)" there; the names stay the structure's own
        return _world.matrix(w, self.kind if ids is None else "full", self.floor if ids is None else 0.0, res, XT.back(cal, am, 1, res, self.parts), bm, self.parts, ids=ids)

    def measure(self, ids, am, bm, res=None):
        """The closes of `ids` over the measure stretch [am, bm) at the size `res` (this structure's when none) with the candle before it
        first (name x candle)."""
        am, bm, res = int(am), int(bm), res or self.res
        Mm = self._over(am, bm, res)
        j0, j1 = Mm.slots(am, bm)
        rows = [Mm.row[t] for t in ids if t in Mm.row]
        return Mm.vals("c", j0 - 1, j1)[rows] if rows else np.empty((0, max(0, j1 - j0 + 1)))

    def bench(self, ticker, am, bm, res=None):
        """A benchmark's closes over the measure stretch with the candle before, or None (a rig has none)."""
        if self.hand:
            return None
        sid = dq.holder_of(ticker)
        if sid is None:
            return None
        am, bm, res = int(am), int(bm), res or self.res
        B = self._over(am, bm, res, ids=[sid])
        if not B.ids:
            return None
        j0, j1 = B.slots(am, bm)
        return B.vals("c", j0 - 1, j1, masked=False)[0]


def _refused_win(M):
    try:
        Struct("rig", 0.0, "1D", "some", int(M.ends[30]), "0", M=M)
    except ValueError:
        return True
    return False


def _rig_struct(U, wa, wb):
    """A rig's structure over its universe's trading days wa..wb: a matrix laid from the rig's prices (one candle a trading day, the close
    the price), kept on the universe; the window the count of those days, ending as the last one ends."""
    M = U.get("_rig_matrix")
    if M is None:
        M = U["_rig_matrix"] = _rig_matrix([s["t"] for s in U["stocks"]], [s["px"] for s in U["stocks"]], U["dates"])
    facts = {s["t"]: {"sector": s.get("sector"), "shares": s.get("shares")} for s in U["stocks"]}
    return Struct("rig", 0.0, "1D", wb - wa + 1, int(M.ends[wb]), "0", M=M, facts=facts)


def _rig_matrix(names, PX, dates):
    """A matrix built in memory from names x prices over the trading days `dates` (None = no candle) - the rigs' world."""
    import exchange_time as XT
    import world as _world
    cal = XT.Calendar.xnys()
    pre, _op, _cl, post = XT.day_parts(cal)
    ks = [cal.index(d) for d in dates]
    starts = np.array([int(pre[k]) for k in ks], dtype=np.int64)
    ends = np.array([int(post[k]) for k in ks], dtype=np.int64)
    cube = np.full((len(names), len(dates), len(_world.FIELDS)), np.nan)
    for i, px in enumerate(PX):
        c = np.array([np.nan if (v is None or v != v) else float(v) for v in px], dtype=np.float64)
        for f in ("o", "h", "l", "c", "vw"):
            cube[i, :, _world.FIELDS.index(f)] = c
        cube[i, :, _world.FIELDS.index("v")] = np.where(np.isfinite(c), 1.0, np.nan)
    return _world.Matrix("rig", 0.0, "1D", tuple(_c.SESSION), int(starts[0]), int(ends[-1]), list(names), starts, ends, _world.FIELDS, cube, None, 0,
                         np.ones((len(names), len(dates)), dtype=bool), np.arange(len(dates)), False)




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
    """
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


OWN_KINDS = ("rspy", "rpair")                       # the lenses that need no clustering: ÷SPY and ÷pairwise. ÷cluster comes back on the TREE (the peers = the other atoms in the stock's own circle, from the window ending at the chart's first visible bar) - built after the treemap port; the old ÷cluster / ÷all rode the retired method and died with it
_OWN = Memo(32)                                            # (dataset, ticker, lens, size, reach) -> own_series result: /candles, /indicators and the Signal test each ask for the same series (rpair is ~0.3s of rolling sums) (memo.py: the request threads share it)


def _nn(a):
    """A matrix row as the lenses' list: None where there is no candle."""
    return [None if x != x else float(x) for x in np.asarray(a, dtype=np.float64).tolist()]


def own_rspy(px, spy):
    """÷SPY (index.html ownInst(base, "rspy")): B = SPY's cumulative index of candle returns (_d_ret), scale(i) = B[first] / B[i], every
    close x its scale (None stays None); anchored at the stock's FIRST candle. px, spy: lists over the same candles."""
    N = len(px)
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


def own_rpair(px, PXk, ptk):
    """÷pairwise (index.html _pairInst(base, t)): the stock's OWN neighbourhood re-struck every candle - rolling running sums against every
    other member (window [i-LENS_LOOK, i-1] candles, market = the leave-self-out equal-weight mean), Pearson correlation, weights = c2 where
    c2 >= PAIR_CUT (else 0), the correlation-weighted peer return when >= LENS_MIN_PEERS co-movers, _pitFit, the anchored path. px: the
    stock's closes (a list over the candles); PXk: the peers' closes (M x N, NaN none - the set's members, masked); ptk their ids.
    -> {px, first, betas, pair} or {none}."""
    N = len(px)
    rs = _simple_rets(px)
    M = PXk.shape[0]
    if M < 20:
        return {"none": "fewer than 20 candidate peers"}
    with np.errstate(invalid="ignore", divide="ignore"):
        A, Bk = PXk[:, :-1], PXk[:, 1:]
        ok = (A > 0) & (Bk > 0)
        RK = np.full((M, N), np.nan); RK[:, 1:] = np.where(ok, Bk / A - 1, np.nan)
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


def own_series(tk, kind, res, progress=None):
    """THE OWN-MOVES PATH OF tk UNDER LENS `kind` (rspy | rpair) ON THE CANDLES OF `res` (2026-10-13, step 4c: one rule at every size -
    the lens reads the chart's own candles over the kept history to the slot under way, its window LENS_LOOK a count of them):
    {kind, t, res, starts, ends (the candles' moments, nanoseconds), px (per candle, None where undefined), vol (the stock's own volume
    per candle, shares), first (the candle the path is anchored at), betas, + the lens's metadata (rpair: pair)} - or {kind, t, res,
    none: <why>} when the lens is UNDEFINED for the name (the browser then shows that reason; nothing is fabricated) or when the peers'
    candles at this size would not fit the matrix's budget. Memoized per (dataset, name, lens, size, reach)."""
    import exchange_time as XT
    import world as _world
    if kind not in OWN_KINDS:
        raise ValueError(f"unknown own-moves lens {kind!r} (rspy|rpair)")
    ds = dq._load(); mx = ds["matrix"]
    if tk not in ds["by_t"]:
        raise dq.NoSuchSecurity(tk, ds)                          # a name kept outside the world is its record's at the door (dataset_query.own_id); below it, said in words
    cal = XT.Calendar.xnys()
    reach = XT.reach(cal, XT.now_ns(), res)   # the end of the slot under way at the clock (exchange_time.reach, 2026-10-31)
    key = (ds["mtime"], tk, kind, res, reach, _c.known_by(reach))   # .. and the reply the candles past the final moment were read from (2026-11-01)
    hit = _OWN.get(key)
    if hit is not None:
        return hit
    a = int(mx["starts"][0])
    spy = dq.holder_of("SPY", ds)
    ids = [tk] + ([spy] if spy and spy != tk else [])
    M1 = _world.matrix(ds, "full", dq.FLOOR, res, a, reach, _c.SESSION, ids=ids)
    px = _nn(M1.vals("c", 0, M1.m)[M1.row[tk]]) if tk in M1.row else []
    base = {"kind": kind, "t": tk, "res": res, "starts": np.asarray(M1.starts, dtype=np.int64), "ends": np.asarray(M1.ends, dtype=np.int64),
            "vol": M1.vals("v", 0, M1.m)[M1.row[tk]] if tk in M1.row else None}
    if kind == "rspy":
        r = own_rspy(px, _nn(M1.vals("c", 0, M1.m)[M1.row[spy]])) if (spy is not None and spy in M1.row) else {"none": "no SPY series"}
    else:
        _n, _m, nbytes, _view = _world.fit(ds, "sp500", dq.FLOOR, res, a, reach, _c.SESSION)
        if nbytes > _world.KEPT_BUDGET // 2:
            r = {"none": "the peers' candles of %s over the history would take %.1f GB - more than the matrix keeps" % (XT.words(res), nbytes / 1e9)}
        else:
            M2 = _world.matrix(ds, "sp500", dq.FLOOR, res, a, reach, _c.SESSION)         # the same stretch at the same size: the same slots as M1's
            keep = [i for i, t_ in enumerate(M2.ids) if t_ != tk]
            r = own_rpair(px, M2.vals("c", 0, M2.m)[keep], [M2.ids[i] for i in keep])
    r.update(base)
    if r.get("pair") is not None:
        r["pair"]["first"] = int(base["starts"][r["pair"]["first"]]) // 1_000_000 if 0 <= r["pair"]["first"] < len(base["starts"]) else None   # the moment the series starts (epoch ms), for a person
    return _OWN.put(key, r)


def own_candles(tk, kind, res, t0=None, t1=None, progress=None):
    """candles.candles(tk, res, own=kind): the own path as CLOSES-ONLY candles of `res` over the moments [t0, t1) (nanoseconds; None open)
    - the chart's own candles, each carrying the stock's RAW volume there (a fact of the candles the path rides on; o/h/l/vw stay null: a
    residual has no truth inside its candle). An undefined lens (own_meta(...)['none']) serves NO candles."""
    r = own_series(tk, kind, res, progress)
    px = r.get("px")
    if px is None:
        return []
    starts, ends = r["starts"], r["ends"]
    c = np.array([np.nan if v is None else v for v in px], dtype=np.float64)
    keep = ~np.isnan(c)                                                 # the candles begun in [t0, t1) - the one rule (2026-10-14)
    if t0 is not None:
        keep &= starts >= int(t0)
    if t1 is not None:
        keep &= starts < int(t1)
    n = int(keep.sum())
    nan = np.full(n, np.nan)
    vol = np.asarray(r["vol"], dtype=np.float64)[keep] if r.get("vol") is not None else nan.copy()
    return _c.dicts({"start": starts[keep], "end": ends[keep], "o": nan.copy(), "h": nan.copy(), "l": nan.copy(), "c": c[keep], "v": vol, "vw": nan.copy(), "n": np.zeros(n)}, _c.SESSION, t1)


def own_meta(tk, kind, res):
    """The lens's metadata for the header badge / crosshair (everything own_series returns but the path): {kind, t, res, first, betas,
    none?, rpair: pair + starts (the candles' starts, epoch ms - the per-candle columns nAt / betaAt are keyed by them)}."""
    r = own_series(tk, kind, res)
    out = {k: v for k, v in r.items() if k not in ("px", "vol", "starts", "ends")}
    if r.get("pair") is not None:
        out["starts"] = (np.asarray(r["starts"]) // 1_000_000).tolist()
    return out


# ================================================================ rigs (python viz/comove.py) ============
def _rig_dates(N):
    """N consecutive exchange sessions from 2020-01-06 (real sessions: the resampler keys weeks and months by them, and the calendar's
    events - options expiration, month-ends - are the exchange's; weekdays would have counted holidays as sessions)."""
    import exchange_time as XT
    cal = XT.Calendar.xnys()
    k0 = cal.index("2020-01-06")
    return cal.dates[k0:k0 + N]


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
    global DISK_CACHE, _STRUCTS
    DISK_CACHE = False
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL ") + name + (("  " + note) if note else ""))

    # ---- 0d THE ONE-NODE LAW (2026-09-09): a chain names exactly one node in a frame - the resolution cuts a wrong merge, the seam refuses one
    raw0 = {"A": {"chain": "10:A"}, "B": {"chain": "12:B"}, "C": {"chain": "14:C"}}
    al0 = {"14:C": "12:B", "12:B": "10:A"}                     # every node resolves to 10:A: two wrong merges
    res0, cut0 = _chain_unique(raw0, al0, {"A": 5, "B": 3, "C": 2})
    chk("0d one node per chain: the direct bearer keeps the id, the others fall back to their own identities",
        res0 == {"A": "10:A", "B": "12:B", "C": "14:C"} and cut0 and al0 == {}, f"{res0} alias {al0}")
    raw1 = {"P": {"chain": "20:P"}, "Q": {"chain": "22:Q"}}
    al1 = {"20:P": "9:Z", "22:Q": "9:Z"}                       # neither is the direct bearer: the larger membership keeps the seat
    res1, cut1 = _chain_unique(raw1, al1, {"P": 2, "Q": 7})
    chk("0d ... without a direct bearer the larger membership keeps the seat", res1 == {"P": "20:P", "Q": "9:Z"} and cut1 and al1 == {"22:Q": "9:Z"}, f"{res1} alias {al1}")
    chk("0d the seam refuses a merge that would put one id on two nodes of a frame at hand",
        not _chain_merge_ok("12:B", "10:A", {"A": "10:A", "B": "12:B"}, {"P": "10:A"}) and _chain_merge_ok("12:B", "10:A", {"B": "12:B"}, {"P": "10:A"}))

    # (0a) HOW OFTEN THE SAME MOVE (2026-10-26): the measure by construction
    rg0 = np.random.default_rng(7)
    x0, y0 = rg0.standard_normal(60), rg0.standard_normal(60)
    xj, yj = x0.copy(), y0.copy(); xj[30] += 12.0; yj[30] += 12.0                   # two strangers sharing one jump day
    pear = lambda u, v: float(np.corrcoef(u, v)[0, 1])
    nf = np.ones((2, 60), dtype=bool)
    z_ = lambda u, v: np.vstack([(u - u.mean()) / u.std(), (v - v.mean()) / v.std()])
    c_same = _corr_matrix(z_(xj, yj), nf, 40)[0, 1]
    chk("0a two strangers sharing one jump day: the mean product of their moves says %.2f, how often they move the same way says %.2f (the one day counts once)" % (pear(xj, yj), c_same),
        pear(xj, yj) > 0.5 and abs(c_same) < 0.25)
    f0 = rg0.standard_normal(60); xa, ya = f0 + 0.8 * rg0.standard_normal(60), f0 + 0.8 * rg0.standard_normal(60)   # a pair with a shared factor
    c_f = _corr_matrix(z_(xa, ya), nf, 40)[0, 1]
    chk("0a a pair with a real shared factor keeps its glue either way (%.2f by product, %.2f by direction: the same way on %.0f %% of candles)" % (pear(xa, ya), c_f, 50 * (1 + c_f)), c_f > 0.2)
    fb = rg0.standard_normal(20000); xb, yb = fb + rg0.standard_normal(20000) * np.sqrt(3), fb + rg0.standard_normal(20000) * np.sqrt(3)   # a normal pair at correlation 0.25
    c_n = _corr_matrix(z_(xb, yb), np.ones((2, 20000), dtype=bool), 40)[0, 1]
    chk("0a the share is its own scale: a jointly normal pair at correlation %.3f moves the same way on %.1f %% of candles (agreement %.3f = 2/pi x arcsin, %.3f expected)" % (pear(xb, yb), 50 * (1 + c_n), c_n, 2 / np.pi * np.arcsin(pear(xb, yb))),
        abs(c_n - 2 / np.pi * np.arcsin(pear(xb, yb))) < 0.02)
    chk("0a below the overlap floor the pair reads 0", _corr_matrix(z_(xa, ya), nf, 61)[0, 1] == 0.0)
    # (0a) THE COUNT IS ONE PRODUCT: every cell the same bits as the count by its definition, pair by pair over the candles both have
    rgc = np.random.default_rng(11)
    Zc = rgc.standard_normal((9, 70))
    Zc[2, 5:9] = 0.0                                                          # exactly flat candles: no direction
    NFc = rgc.random((9, 70)) > 0.15                                          # missing cells everywhere
    NFc[7, :45] = False                                                       # a name sharing fewer candles than the floor with every other
    NFc[8, :] = False                                                         # a name with none at all
    Zc = np.where(NFc, Zc, 0.0)

    def by_definition(Z, NF, floor):
        M_ = Z.shape[0]
        out = np.eye(M_)
        for a_ in range(M_):
            for b_ in range(M_):
                if a_ != b_:
                    same = apart = both = 0
                    for t_ in range(Z.shape[1]):
                        if NF[a_, t_] and NF[b_, t_]:
                            both += 1
                            d_ = np.sign(Z[a_, t_]) * np.sign(Z[b_, t_])
                            same += d_ > 0
                            apart += d_ < 0
                    out[a_, b_] = min(1.0, max(-1.0, (same - apart) / both)) if both >= floor else 0.0
        return out
    ref_c, got_c = by_definition(Zc, NFc, 40), _corr_matrix(Zc, NFc, 40)
    chk("0a the count as two products: every cell the same bits as same less apart over the candles both have, with missing cells, flat candles and a pair under the floor (0)",
        got_c.tobytes() == ref_c.tobytes() and (got_c[7, :7] == 0.0).all() and (got_c[8, :8] == 0.0).all() and (np.abs(got_c[:7, :7]) > 0).sum() > 7, str(np.abs(got_c - ref_c).max()))

    # (0) the JS-arithmetic helpers, by known values
    chk("toFixed ties away from zero (0.125 -> 0.13, -0.125 -> -0.13), 1.005 -> 1.00 (binary below the tie)",
        js_tofixed(0.125) == "0.13" and js_tofixed(-0.125) == "-0.13" and js_tofixed(1.005) == "1.00" and js_tofixed(0.5) == "0.50")
    lg = v8_log(np.array([2.0, 0.5, 1.0000001, 123456.789, 1e-5]))
    chk("v8_log == Math.log on pinned values (node 22)",
        lg.tolist() == [0.6931471805599453, -0.6931471805599453, 9.999999505838704e-8, 11.723646487185881, -11.512925464970229])
    chk("float32 round trip: 0.1 -> 0.10000000149011612", _f32(0.1) == 0.10000000149011612)

    # (0c) CONTENT KEYS (2026-09-09): two universes with the same prices inside a window share the tree's key whatever else differs;
    # a price inside the window changes it; the chain registry's key names only the universe and the window length
    _Ua = _rig_universe(["A", "B", "C", "D", "E", "F"], [[100 + k + 0.1 * j for j in range(40)] for k in range(6)])
    _Ub = _rig_universe(["A", "B", "C", "D", "E", "F"], [[100 + k + 0.1 * j for j in range(40)] for k in range(6)])
    _Ub["stocks"][0]["px"][39] += 1.0                                            # a price OUTSIDE the window [0..30]
    _Uc = _rig_universe(["A", "B", "C", "D", "E", "F"], [[100 + k + 0.1 * j for j in range(40)] for k in range(6)])
    _Uc["stocks"][0]["px"][10] += 1.0                                            # a price INSIDE the window
    chk("a tree's key is its window's content: the same under a change outside the window, another under a change inside; the chain registry's home the set, the size and the window",
        _rig_struct(_Ua, 0, 30).key == _rig_struct(_Ub, 0, 30).key and _rig_struct(_Ua, 0, 30).key != _rig_struct(_Uc, 0, 30).key and _rig_struct(_Ua, 0, 30).key != _rig_struct(_Ua, 0, 31).key
        and _rig_struct(_Ua, 0, 30).chain_key == _rig_struct(_Uc, 0, 30).chain_key and _rig_struct(_Ua, 0, 30).chain_key != _rig_struct(_Ua, 0, 31).chain_key)
    # THE TREE'S IDENTITY (2026-11-09, in place of wtree1 to wtree14 written by hand): the code the build reaches, read once per process; every registry of a tree carries it.
    # On comove as the server imports it: run as a script its functions are __main__'s, and code_id follows the library's modules
    import comove as _cm
    import kept as _kp
    _wid, _code = _cm.wtree(), _cm._wt_node.__code__
    _cm._wt_node.__code__ = (lambda *a, **k: None).__code__                     # another code in a function the build reaches, walked afresh (kept.code_id walks once per process: a process's code is one version)
    _wid2 = _kp._made((_cm._world_tree_build,), True, ())
    _cm._wt_node.__code__ = _code
    _cm._WTREE_ID.clear()
    chk("THE TREE'S IDENTITY is the code that makes a tree: the same read again, another once a function the build reaches runs other code; the chains' key carries no code",
        _wid == _cm.wtree() and _wid2 != _wid and wtree() not in _rig_struct(_Ua, 0, 30).chain_key, f"{_wid} then {_wid2}")
    _S30 = _rig_struct(_Ua, 0, 30); _M30 = _S30.M                                  # A STRUCTURE IS MADE OF ENDED CANDLES (2026-10-27)
    _Sin = Struct("rig", 0.0, "1D", 31, int(_M30.ends[30]) - 3_600_000_000_000, "0", M=_M30, facts=_S30._facts)   # a moment an hour before the 31st candle's end: inside it
    _S29 = Struct("rig", 0.0, "1D", 31, int(_M30.ends[29]), "0", M=_M30, facts=_S30._facts)
    chk("a structure at a moment inside a candle under way is made of the candles ended by then: its end, key and closes are the previous candle's end's; another structure once that candle has ended",
        _Sin.end == int(_M30.ends[29]) and _Sin.key == _S29.key and _Sin.closes.shape == _S29.closes.shape and np.array_equal(_Sin.closes, _S29.closes, equal_nan=True) and _Sin.key != _S30.key and _S30.end == int(_M30.ends[30]) and _S29.end == int(_M30.ends[29]))
    _Sall = Struct("rig", 0.0, "1D", "all", int(_M30.ends[30]), "0", M=_M30, facts=_S30._facts)   # THE LIFELONG WINDOW (2026-10-30): every candle of the matrix to the moment
    chk("THE LIFELONG WINDOW: a structure over every candle known at the moment begins at the matrix's first slot, its closes carry a column of nothing before it, its key names the window all; a window that is neither a count nor all is refused",
        _Sall.a == int(_M30.starts[0]) and _Sall.j0 == 0 and _Sall.closes.shape[1] == _Sall.j1 + 1 and np.isnan(_Sall.closes[:, 0]).all() and "|all|" in _Sall.key and _Sall.end == _S30.end
        and _refused_win(_M30),
        str((_Sall.a, int(_M30.starts[0]), _Sall.j0, _Sall.closes.shape, _Sall.key)))
    _Sw = _rig_struct(_Ua, 5, 30)
    chk("a structure's closes: the window's candles with the candle before it first; the first return is that candle's",
        _Sw.closes.shape == (6, 27) and _Sw.closes[0, 0] == _Ua["stocks"][0]["px"][4] and _Sw.closes[0, -1] == _Ua["stocks"][0]["px"][30] and _Sw.j1 - _Sw.j0 == 26
        and _log_returns_of(_Sw.closes)[0].shape == (6, 26) and abs(_log_returns_of(_Sw.closes)[0][0, 0] - math.log(_Ua["stocks"][0]["px"][5] / _Ua["stocks"][0]["px"][4])) < 1e-12)
    _S0 = _rig_struct(_Ua, 0, 30)
    chk("a window from the first candle: no candle before it, its first return unknown", _S0.closes.shape == (6, 32) and np.isnan(_S0.closes[:, 0]).all() and np.isnan(_log_returns_of(_S0.closes)[0][:, 0]).all())

    # (1m) A STRUCTURE IS ONE THING AT ITS MOMENT, MADE ONCE: a walk over three births - each birth's key, its tree and its names (read
    # against the birth before, the previous structure) - makes one structure a birth; every reader holds the same closes
    Uw = _rig_universe(["A", "B", "C", "D", "E", "F", "G"], [[100 + k + 0.3 * math.sin(j * (k + 1)) for j in range(120)] for k in range(7)])

    def walk_three():
        made0, inits, prev_b, keys = _STRUCTS_MADE[0], 0, None, []
        for wb in (60, 75, 90):
            S_ = _rig_struct(Uw, wb - 49, wb)
            keys.append(S_.key)
            world_tree(_rig_struct(Uw, wb - 49, wb))
            cluster_names_resolved(_rig_struct(Uw, wb - 49, wb), prev_b)
            prev_b = int(S_.M.ends[wb])
        return _STRUCTS_MADE[0] - made0, keys
    _STRUCTS.clear()
    made_w, keys_w = walk_three()
    held = _STRUCTS
    _STRUCTS = type("Forgets", (), {"get": lambda self, k: None, "put": lambda self, k, v: v, "clear": lambda self: None})()   # the memo off: every reader makes its own
    try:
        made_off, keys_off = walk_three()
    finally:
        _STRUCTS = held
    S1, S2 = _rig_struct(Uw, 11, 60), _rig_struct(Uw, 11, 60)
    chk("A STRUCTURE IS ONE THING AT ITS MOMENT, MADE ONCE: a walk of three births makes three structures (with every reader making its own: %d), the same keys either way; two readers hold one read-only closes array" % made_off,
        made_w == 3 and made_off > 3 and keys_w == keys_off and S1.closes is S2.closes and not S1.closes.flags.writeable, str((made_w, made_off)))

    # (1s) A LEVEL TAKES ITS OWN ROWS OF THE TREE'S RETURNS: one mass of six names placed LAST, after twenty strangers - all six share a
    # factor (one mass at the root, raw), and inside it two triples share a factor each, so the mass's own cut is the two triples by
    # construction; a level reading any rows but its members' cannot find them
    rgs = np.random.default_rng(5)
    Ns = 251
    fs, ga, gb = rgs.normal(0, 0.02, Ns), rgs.normal(0, 0.01, Ns), rgs.normal(0, 0.01, Ns)
    walk = lambda r: list(100.0 * np.cumprod(1 + r))
    tri = [walk(fs + ga + rgs.normal(0, 0.002, Ns)) for _ in range(3)] + [walk(fs + gb + rgs.normal(0, 0.002, Ns)) for _ in range(3)]
    Us = _rig_universe([f"N{k:02d}" for k in range(20)] + ["PA", "PB", "PC", "QA", "QB", "QC"], [walk(rgs.normal(0, 0.02, Ns)) for _ in range(20)] + tri)
    ts = world_tree(_rig_struct(Us, 0, Ns - 1))
    mass = [c for c in ts["root"]["children"] if set(_wt_members(c)[c["id"]]) == {"PA", "PB", "PC", "QA", "QB", "QC"}]
    subs = sorted(sorted(_wt_members(k)[k["id"]]) for k in (mass[0]["children"] if mass else []))
    chk("a level takes its own rows of the tree's returns: the six names placed last are one mass at the root, and the mass's own cut is its two triples by name",
        len(mass) == 1 and subs == [["PA", "PB", "PC"], ["QA", "QB", "QC"]], str((len(mass), subs)))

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
    S = lambda wa, wb: _rig_struct(U, wa, wb)          # the structure over the rig's trading days wa..wb (a matrix built in memory from its prices)
    RM = S(0, 1).M
    b_at = lambda k: int(RM.ends[k])                   # the moment a rig trading day ends: where a window ends
    t = world_tree(S(0, N - 1))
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
    # (1a2) NAMES BY CONTINUITY. Birth: the {A,B,C} circle at [0..N-4] is named by its largest market
    # cap (rig shares equal -> the highest price at the cursor). Continuity: the same circle at [3..N-1], matched mutually to the
    # first, KEEPS that name and its chain; asked again with no prev, the registry answers the same; every name is one of the
    # circle's members and no two circles share one; the root is never named.
    n1 = cluster_names(S(0, N - 4))
    own_a = _wt_own(world_tree(S(0, N - 4))["root"]); mem_a = _wt_members(world_tree(S(0, N - 4))["root"])
    abc1 = next(nid for nid, at in own_a.items() if {"A", "B", "C"} <= set(at))
    cap1 = max(("A", "B", "C"), key=lambda t: U["INSTR"][t]["px"][N - 4])
    chk("names: a newborn circle is named by its largest market cap (rig: the highest price at the window's end), the root unnamed, its chain born at that moment",
        n1[abc1]["name"] == cap1 and root["id"] not in n1 and n1[abc1]["chain"] == f"{b_at(N - 4) // 1_000_000}:{abc1}")
    chk("names: every circle's name is one of its members, and no two circles share one",
        all(r["name"] in mem_a[nid] for nid, r in n1.items()) and len({r["name"] for r in n1.values()}) == len(n1))
    n2 = cluster_names(S(3, N - 1), prev_b=b_at(N - 4))
    own_b = _wt_own(world_tree(S(3, N - 1))["root"])
    abc2 = next(nid for nid, at in own_b.items() if {"A", "B", "C"} <= set(at))
    chk("names: the continued circle keeps its name and its chain across the step (matched mutually to its predecessor)",
        n2[abc2]["name"] == n1[abc1]["name"] and n2[abc2]["chain"] == n1[abc1]["chain"] and world_lineage(S(3, N - 1), b_at(N - 4)).get(abc2) == abc1)
    chk("names: the registry is fixed at the first arrival - asked again without a prev, the same names come back",
        cluster_names(S(3, N - 1)) is n2)
    # (1a2b) A CIRCLE HAS ONE NAME (2026-11-03: NVDA 53 names since 2018 and NVDA 2 names since 2026-10; the inner reads AVGO): an outer circle and a
    # circle inside it whose largest member is the same name, by hand - the elder keeps it whichever is outer, the younger takes its next member; across a
    # re-forming each keeps its own while it lives; a bearer that left gives way to the next free name, never to the other circle's; three nested circles
    # whose inner two hold the same two names all get one.
    outer, inner = ["NVDA", "AVGO", "AMD", "X"], ["NVDA", "AVGO"]
    d1 = distinct_names({"o": ((2018, -4), None, outer), "i": ((2026, -2), None, inner)})
    chk("one name: the outer circle older - it keeps the bearer, the inner takes its next member", d1 == {"o": "NVDA", "i": "AVGO"}, str(d1))
    d2 = distinct_names({"o": ((2026, -4), None, outer), "i": ((2018, -2), None, inner)})
    chk("one name: the inner circle older - it keeps the bearer, the outer takes its next free member", d2 == {"i": "NVDA", "o": "AVGO"}, str(d2))
    d3 = distinct_names({"o": ((2018, -4), None, outer), "i": ((2018, -2), None, inner)})
    chk("one name: born together - the larger circle first", d3 == {"o": "NVDA", "i": "AVGO"}, str(d3))
    d4 = distinct_names({"o": ((2018, -4), "NVDA", ["AVGO", "NVDA", "AMD", "X"]), "i": ((2026, -2), "AVGO", ["AVGO", "NVDA"])})
    chk("one name, across a re-forming: AVGO grew past NVDA - each keeps its own while both live", d4 == {"o": "NVDA", "i": "AVGO"}, str(d4))
    d5 = distinct_names({"o": ((2018, -3), "NVDA", ["AVGO", "AMD", "X"]), "i": ((2026, -2), "AVGO", ["AVGO", "AMD"])})
    chk("one name, the outer's bearer left: it takes its next member, never the name the inner bears", d5 == {"o": "AMD", "i": "AVGO"}, str(d5))
    d6 = distinct_names({"a": ((1, -4), None, ["A", "B", "C", "D"]), "b": ((2, -3), None, ["A", "B", "C"]), "c": ((3, -2), None, ["A", "B"])})
    chk("one name: three nested, the eldest two wanting the youngest's two names - every circle has one, no two the same", set(d6) == {"a", "b", "c"} and len(set(d6.values())) == 3 and d6["a"] == "A" and d6["c"] == "B" and d6["b"] == "C", str(d6))
    # THE NAMES A CIRCLE HOLDS AT ITS MOMENT, by hand: TMUS's circle clustered ATVI and CERN (in the tree's matrix: they traded once) and holds a sub-circle
    # {TTWO, EA} whose EA left too; LOOSE sits among the root's own atoms. Only names in the set are held: own and whole, the root's own too.
    hand = {"key": "h", "root": {"id": "r", "atoms": ["LOOSE", "GONE"], "children": [{"id": "r.0", "atoms": ["TMUS", "ATVI", "CERN", "GEN"], "children": [{"id": "r.0.0", "atoms": ["TTWO", "EA"], "children": []}]}, {"id": "r.1", "atoms": ["AAPL", "MSFT"], "children": []}]}}
    cn = circle_names(hand, {"LOOSE", "TMUS", "GEN", "TTWO", "AAPL", "MSFT"})
    chk("the names a circle holds at its moment: those in the set, its own and every one under it - ATVI, CERN, EA and GONE clustered but in none",
        cn == {"r": (["LOOSE"], ["LOOSE", "TMUS", "GEN", "TTWO", "AAPL", "MSFT"]), "r.0": (["TMUS", "GEN"], ["TMUS", "GEN", "TTWO"]), "r.0.0": (["TTWO"], ["TTWO"]), "r.1": (["AAPL", "MSFT"], ["AAPL", "MSFT"])}, str(cn))
    # WHICH CIRCLES ARE GROUPS, the same hand tree: TTWO alone in r.0.0 (EA left) is a circle and no group; the line's arithmetic, the lineage table's
    # periods and this answer are three readers of one rule, so they are held to each other here.
    import group_line as _glr
    import lineage as _lnr
    cg = circle_groups(cn)
    chk("a circle of one name is no group, in either reading: r.0.0 holds TTWO alone; its parent and AAPL MSFT are groups, the root's own LOOSE is none",
        cg == {"r": {"own": False, "whole": True}, "r.0": {"own": True, "whole": True}, "r.0.0": {"own": False, "whole": False}, "r.1": {"own": True, "whole": True}}, str(cg))
    hand1 = hand_tree({"A": "r.0", "B": "r.0.0", "C": "r.1", "D": "r.2", "E": "r.2"})
    cn1 = circle_names(hand1, set("ABCDE")); cg1 = circle_groups(cn1)
    chk("one name of its own over a sub-circle of one: no group by its own names, a group by every name under it", cg1["r.0"] == {"own": False, "whole": True} and not cg1["r.0.0"]["whole"] and not cg1["r.1"]["whole"], str(cg1))
    chk("the circles that are groups are the circles the lineage table holds, on both hand trees",
        all({n for n, g in circle_groups(circle_names(t, i)).items() if g["whole"] and n != t["root"]["id"]} == set(_lnr._nodes(t, i)[1]) for t, i in ((hand, {"LOOSE", "TMUS", "GEN", "TTWO", "AAPL", "MSFT"}), (hand1, set("ABCDE")))))
    chk("a group is what the line's arithmetic makes a line of: none of 0 or 1 names, one of 2 and 3", [_glr.is_group(n) for n in range(4)] == [False, False, True, True])
    ev = world_events(S(3, N - 1), b_at(N - 4))
    chk("events: the continued circle says continues (its predecessor, the shared count), not born",
        ev[abc2]["prev"] == abc1 and ev[abc2]["shared"] >= 3 and not ev[abc2]["merged"] and ev[abc2]["absorbed"] == [])
    # (1a2d) THE SEAM (2026-09-07): a window first reached by a scrub (no prev) registers fresh chains; served later
    # against its neighbour, the matched circle's chain RESOLVES to the older lineage's id - and the neighbour, served against
    # it, agrees. Nothing in the registry's names changes.
    _NAMES.clear(); _CHAIN_ALIAS.clear()
    s1 = cluster_names(S(6, N - 1))                  # a scrub lands here first: fresh chains
    own_s = _wt_own(world_tree(S(6, N - 1))["root"]); abcS = next(nid for nid, at in own_s.items() if {"A", "B", "C"} <= set(at))
    s0 = cluster_names(S(0, N - 7))                  # its neighbour, reached later, also fresh
    own_0 = _wt_own(world_tree(S(0, N - 7))["root"]); abc0 = next(nid for nid, at in own_0.items() if {"A", "B", "C"} <= set(at))
    chk("seam: two windows reached independently carry two chains for one circle", s1[abcS]["chain"] != s0[abc0]["chain"])
    r1 = cluster_names_resolved(S(6, N - 1), prev_b=b_at(N - 7))
    r0 = cluster_names_resolved(S(0, N - 7), prev_b=b_at(N - 1))
    chk("seam: served against each other, both resolve the circle to ONE chain, the older lineage's (born at the earlier window); the names are untouched",
        r1[abcS]["chain"] == r0[abc0]["chain"] == s0[abc0]["chain"] and r1[abcS]["name"] == s1[abcS]["name"] and r0[abc0]["name"] == s0[abc0]["name"])
    # (1a2e) MEMORY IS NEVER KEYED BY CODE: a registry and its chains made and kept on disk; the tree builder's identity moves (an edit that changes no value); in a
    # process that forgot everything the trees are made again under the new identity and the same registry and chains are read - not one name made again
    import scratch, shutil as _shm
    _tdm = Path(scratch.folder(prefix="orchard-memory-"))
    _was_m = (globals()["CACHE_DIR"], globals()["DISK_CACHE"], dict(_WTREE_ID), globals()["_LEADER_RULES"])
    globals()["CACHE_DIR"], globals()["DISK_CACHE"] = _tdm, True
    try:
        _NAMES.clear(); _CHAIN_ALIAS.clear(); _WTREE.clear()
        _WTREE_ID["id"] = "identity-before"
        cluster_names_resolved(S(6, N - 1)); cluster_names_resolved(S(0, N - 7))   # the seam: two windows reached apart, then served against each other - an alias kept
        m_before = cluster_names_resolved(S(6, N - 1), prev_b=b_at(N - 7))
        trees_before = sorted(p_.name for p_ in _tdm.glob("wtree_*"))
        chains_before = {p_.name: p_.read_bytes() for p_ in _tdm.glob(KEPT_MEMORY + "*")}
        _NAMES.clear(); _CHAIN_ALIAS.clear(); _WTREE.clear()
        _WTREE_ID["id"] = "identity-after"
        made_again = []
        globals()["_LEADER_RULES"] = {k_: (lambda *a_, **k2_: made_again.append(1) or {}) for k_ in _was_m[3]}   # a registry made again would ask the leader rule
        m_after = cluster_names_resolved(S(6, N - 1), prev_b=b_at(N - 7))
        trees_after = sorted(p_.name for p_ in _tdm.glob("wtree_*"))
        chains_after = {p_.name: p_.read_bytes() for p_ in _tdm.glob(KEPT_MEMORY + "*")}
        chk("MEMORY IS NEVER KEYED BY CODE: the builder's identity moved, the trees made again under it (new files beside the old), and the same names and chains read back - not one registry made again, the chains' file the same",
            m_after == m_before and not made_again and len(trees_after) > len(trees_before) and chains_after == chains_before and len(chains_before) == 1, str((len(m_before), m_after == m_before, made_again, len(trees_before), len(trees_after), len(chains_before), chains_after == chains_before)))
        # THE ONE FILL: memory written under a code identity (names2, chains2) carried to the keys of what it is; nothing overwritten, another identity's not taken
        globals()["_LEADER_RULES"] = _was_m[3]
        _NAMES.clear(); _CHAIN_ALIAS.clear(); _WTREE.clear()
        for p_ in list(_tdm.iterdir()):
            p_.unlink()
        Sx = S(3, N - 1)
        tx = dict(world_tree(Sx))
        reg_x = {"n1": {"name": "Z", "chain": "1:n1"}}
        fileio.write_json(_tdm / "wtree_old.json", dict(tx, key=Sx.key + "|OLDID"))
        fileio.write_json(_tdm / ("names_" + hashlib.sha1((Sx.key + "|names2|" + LEADER_RULE + "|OLDID").encode()).hexdigest()[:16] + ".json"), reg_x)
        fileio.write_json(_tdm / ("names_" + hashlib.sha1((Sx.key + "|names2|" + LEADER_RULE + "|OTHERID").encode()).hexdigest()[:16] + ".json"), {"n1": {"name": "W", "chain": "2:n1"}})
        fileio.write_json(_tdm / (KEPT_MEMORY + hashlib.sha1(("|".join(Sx.key.split("|")[:4]) + "|chains2|OLDID").encode()).hexdigest()[:16] + ".json"), {"9:a": "1:b"})
        got_c = carry_memory([_tdm], "OLDID", log=lambda s_: None)
        carried_n = fileio.read_json(_names_path(_names_key(Sx, tx))) if _names_path(_names_key(Sx, tx)).exists() else None
        carried_c = fileio.read_json(_chains_path(Sx.chain_key)) if _chains_path(Sx.chain_key).exists() else None
        fileio.write_json(_names_path(_names_key(Sx, tx)), {"kept": True})                       # the new side's own registry for that structure
        fileio.write_json(_chains_path(Sx.chain_key), {"9:a": "1:b", "7:e": "3:f"})              # the new side's own alias
        Sy = S(0, N - 4)                                                                          # the old side, still answering, meets a new structure and learns an alias
        ty = dict(world_tree(Sy))
        reg_y = {"n2": {"name": "Y", "chain": "4:n2"}}
        fileio.write_json(_tdm / "wtree_old_y.json", dict(ty, key=Sy.key + "|OLDID"))
        fileio.write_json(_tdm / ("names_" + hashlib.sha1((Sy.key + "|names2|" + LEADER_RULE + "|OLDID").encode()).hexdigest()[:16] + ".json"), reg_y)
        fileio.write_json(_tdm / (KEPT_MEMORY + hashlib.sha1(("|".join(Sx.key.split("|")[:4]) + "|chains2|OLDID").encode()).hexdigest()[:16] + ".json"), {"9:a": "1:b", "8:c": "2:d"})
        again_c = carry_memory([_tdm], "OLDID", log=lambda s_: None)
        chk("THE ONE FILL: a registry written under a code identity is carried to its structure and its tree's shape, the chains to their clustering; another identity's registry is not taken",
            got_c == {"trees": 1, "names": 1, "chains": 1} and carried_n == reg_x and carried_c == {"9:a": "1:b"}, str((got_c, carried_n, carried_c)))
        chk("...SAFE TWICE AND WHOLE ON THE SECOND RUN: the registry and the alias the old side gained since are carried, the chain merged; the new side's own registry and alias are kept",
            again_c == {"trees": 2, "names": 1, "chains": 1} and fileio.read_json(_names_path(_names_key(Sy, ty))) == reg_y and fileio.read_json(_names_path(_names_key(Sx, tx))) == {"kept": True}
            and fileio.read_json(_chains_path(Sx.chain_key)) == {"9:a": "1:b", "8:c": "2:d", "7:e": "3:f"}, str((again_c, fileio.read_json(_chains_path(Sx.chain_key)))))
        third_c = carry_memory([_tdm], "OLDID", log=lambda s_: None)
        chk("...a third run with nothing new writes nothing", third_c == {"trees": 2, "names": 0, "chains": 0}, str(third_c))
    finally:
        globals()["CACHE_DIR"], globals()["DISK_CACHE"], globals()["_LEADER_RULES"] = _was_m[0], _was_m[1], _was_m[3]
        _WTREE_ID.clear(); _WTREE_ID.update(_was_m[2])
        _NAMES.clear(); _CHAIN_ALIAS.clear(); _WTREE.clear()
        _shm.rmtree(_tdm, ignore_errors=True)
    # (1a4) THE COLOUR LENS: "world" measures a node in units of the root's composite, "parent" in units of its
    # parent's - (1+r)/(1+ref)-1, the chart's ÷ form; the root stays raw in every lens (its reference is the numeraire); an atom's
    # parent is the node that owns it; a mass under the parent lens whose parent is the root reads the same as under the world lens
    SL = S(3, N - 1); tL = world_tree(SL); rootId = tL["root"]["id"]; parL = _wt_parents(tL["root"]); tks = {s["t"] for s in U["stocks"]}
    kidL = (tL["root"].get("children") or [{}])[0].get("id")
    atomL = next((t for t, pp in parL.items() if pp != rootId and t in tks), None)   # an atom owned below the root
    idsL = [x for x in (rootId, kidL, atomL) if x]
    am21, bm21 = int(RM.starts[N - 21]), int(RM.ends[N - 1])    # the measure stretch: the last 21 trading days (their returns from the candle before)
    vRaw = world_node_values(SL, idsL, am21, bm21)
    vWorld = world_node_values(SL, idsL, am21, bm21, lens="world")
    vPar = world_node_values(SL, idsL, am21, bm21, lens="parent")
    ratio = lambda x, y: (1.0 + x) / (1.0 + y) - 1.0
    ownerV = world_node_values(SL, [parL[atomL]], am21, bm21)[parL[atomL]] if atomL else None
    chk("colour lens: the root raw in every lens, a mass ÷ world = (1+r)/(1+world)-1 (= ÷ parent for a root child), an atom ÷ parent against the node that owns it",
        kidL is not None and atomL is not None and vWorld[rootId] == vRaw[rootId] == vPar[rootId]
        and abs(vWorld[kidL] - ratio(vRaw[kidL], vRaw[rootId])) < 1e-12 and vPar[kidL] == vWorld[kidL]
        and abs(vPar[atomL] - ratio(vRaw[atomL], ownerV)) < 1e-12
        and abs(vWorld[atomL] - ratio(vRaw[atomL], vRaw[rootId])) < 1e-12,
        f"root {vRaw.get(rootId)} · {kidL} raw {vRaw.get(kidL)} ÷world {vWorld.get(kidL)} · {atomL} raw {vRaw.get(atomL)} ÷parent {vPar.get(atomL)} (owner {parL.get(atomL)})")
    # (1a3) ONE BUILD PER KEY (2026-09-06): threads asking the same tree at once build its root once and share one object; a
    # metric with no territory meaning never builds a tree at all
    import threading as _th
    _roots = []
    _orig_node = globals()["_wt_node"]

    def _counting_node(*a, **k):
        if a[4] == "r":
            _roots.append(a[4])
        return _orig_node(*a, **k)
    globals()["_wt_node"] = _counting_node
    try:
        S3 = S(3, N - 1); _WTREE.clear(); got3 = [None] * 4
        ths = [_th.Thread(target=lambda j=j: got3.__setitem__(j, world_tree(S3))) for j in range(4)]
        [t.start() for t in ths]; [t.join() for t in ths]
        chk("one build: 4 threads asking one tree at once -> the root built once, one shared object",
            len(_roots) == 1 and all(g is got3[0] for g in got3) and got3[0] is not None)
        _roots.clear(); _WTREE.clear(); _GS.clear()
        chk("no territory meaning -> undef without a tree (a Price score costs no clustering)",
            group_scores(S3, "own", "price", int(RM.starts[N - 5]), int(RM.ends[N - 1])).get("_undef") is True and len(_roots) == 0)
    finally:
        globals()["_wt_node"] = _orig_node
    # (1b) territories on the tree: every node keyed by id, members = its subtree's atoms; scores = the composite law at every depth
    S0 = S(0, N - 1)
    terr = _territories(S0, "tree")
    chk("tree territories: the {A,B,C} mass keyed by its id with exactly its members; the root holds everyone measured",
        sorted(terr[abc[0]["id"]]) == ["A", "B", "C"] and sorted(terr[root["id"]]) == sorted(mem[root["id"]]))
    am10, bm10 = int(RM.starts[N - 10]), int(RM.ends[N - 1])
    gs = group_scores(S0, "tree", "return", am10, bm10)
    CL3 = S0.measure(["A", "B", "C"], am10, bm10)
    pxA = [U["INSTR"][t]["px"] for t in ("A", "B", "C")]
    by_hand = 1.0
    for j in range(N - 10, N):
        by_hand *= 1.0 + sum(pxA[q][j] / pxA[q][j - 1] - 1.0 for q in range(3)) / 3.0
    chk("tree scores: the mass's return = its equal-weight composite rebalanced every candle over the window (the last 10 trading days, by hand), the root scored too",
        abs(gs[abc[0]["id"]] - _composite_ret(CL3)) < 1e-12 and abs(gs[abc[0]["id"]] - (by_hand - 1.0)) < 1e-9 and gs.get(root["id"]) is not None and CL3.shape == (3, 11))
    chk("a metric with no territory meaning -> _undef (honest, never a member-sum pretend)", group_scores(S0, "tree", "price", am10, bm10).get("_undef") is True)
    chk("A TERRITORY TAKES A SAVED LINE AS THE LINE SAYS: a CMF box is a mean over its members, as every rate is; net flow a sum; a measure with code of its own has no meaning by this rule", (_take_of("cmf"), _take_of("netflow"), _take_of("price")) == ("mean", "sum", None) and _take_of("dollarvol") == "sum", str((_take_of("cmf"), _take_of("netflow"), _take_of("price"))))
    # (1b2) ONLY THE COLOUR FOLLOWS THE SESSION UNDER WAY (the tile colour follows the live edge, the tile size and
    # the groups read ended candles), AND A STRUCTURE READS A MEASURE STRETCH ONCE AN ASK (2026-11-11, the tree's 114 s at the open: each
    # of 105 territories read the whole set's matrix again). The rig's last trading day is the session under way; the world is read
    # through the one accessor (world.matrix - here the rig's prices, the newest candle's close moving with the moment), every read counted.
    import world as _wd
    import exchange_time as _XTl
    calL = _XTl.Calendar.xnys()
    s_live, e_live = int(RM.starts[N - 1]), int(RM.ends[N - 1])
    move = lambda t: 1.0 + 0.1 * (t - s_live) / (e_live - s_live)        # the candle under way, as it stands at the moment t
    namesL, pxL = [s["t"] for s in U["stocks"]], [list(s["px"]) for s in U["stocks"]]
    readsL = []

    def matL(ds, kind, floor, res, a, b, parts, ids=None, flow=False):
        readsL.append((int(a), int(b)))
        j0, j1 = int(np.searchsorted(RM.starts, a, side="left")), int(np.searchsorted(RM.starts, b, side="left"))
        px = [p[j0:j1] for p in pxL]
        if j1 == N and b < e_live:
            px = [p[:-1] + [None if p[-1] is None else p[-1] * move(b)] for p in px]
        return _rig_matrix(namesL, px, U["dates"][j0:j1])
    worldL = {"by_t": {s["t"]: {"sector": s.get("sector"), "shares": s.get("shares")} for s in U["stocks"]}}
    was = (_wd.matrix, _c.known_by, dq.world_at)
    _wd.matrix, _c.known_by, dq.world_at = matL, (lambda t: (int(t), None)), (lambda t: worldL)
    try:
        t1, t2 = s_live + (e_live - s_live) * 3 // 10, s_live + (e_live - s_live) * 7 // 10   # two moments of the session under way
        S1, S2 = Struct("rig", 0.0, S0.res, 60, t1), Struct("rig", 0.0, S0.res, 60, t2)
        ended = int(_XTl.ended_by(calL, t1, S0.res, S1.parts)[1])
        terrL = _territories(S1, "tree")
        groups_still = S1.key == S2.key and terrL == _territories(S2, "tree") and S1.end == S2.end == ended == int(RM.ends[N - 2])
        rootL = world_tree(S1)["root"]["id"]
        _GS.clear()
        del readsL[:]
        g1 = group_scores(S1, "tree", "return", s_live, t1)
        reads1 = list(readsL)
        g2 = group_scores(S2, "tree", "return", s_live, t2)
        e_am = int(RM.starts[N - 2])
        del readsL[:]
        z1 = group_scores(S1, "tree", "return", e_am, ended)
        _GS.clear()
        z2 = group_scores(S2, "tree", "return", e_am, ended)
        size_reads = list(readsL)
    finally:
        _wd.matrix, _c.known_by, dq.world_at = was
    pxRoot = [pxL[namesL.index(t)] for t in terrL[rootL]]                  # the root's members: every name the structure measures
    by_hand = lambda t: float(np.mean([p[N - 1] * move(t) / p[N - 2] - 1.0 for p in pxRoot if p[N - 1] is not None and p[N - 2] is not None]))
    chk("ONLY THE COLOUR FOLLOWS THE SESSION UNDER WAY: at two moments of one session under way the groups are one (the structure's key, its territories, its last candle - the one ended before the session), the colour moves with the moment (every territory's return over the candle under way as it stands; the root's the composite by hand at each)",
        groups_still and g1.get(rootL) is not None and g1[rootL] != g2[rootL] and abs(g1[rootL] - by_hand(t1)) < 1e-12 and abs(g2[rootL] - by_hand(t2)) < 1e-12,
        str((groups_still, g1.get(rootL), g2.get(rootL), by_hand(t1), by_hand(t2))))
    chk("...AND THE SIZE DOES NOT: a measure asked as of the end of the last candle ended by the moment (the page's endedBy, the calendar's ended_by) reads nothing past that end, and says the same at both moments",
        z1 == z2 and len(size_reads) > 0 and all(b_ == ended for _a, b_ in size_reads), str((size_reads, ended)))
    chk("A STRUCTURE READS A MEASURE STRETCH ONCE AN ASK (2026-11-11, the tree's 114 s at the open: 105 territories, 105 reads of the set): every territory's colour, root to leaf, from one read of the set over the candle under way",
        len(terrL) > 2 and len(reads1) == 1 and reads1[0][1] == t1, str((len(terrL), reads1)))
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
    t2 = world_tree(_rig_struct(U2, 0, 125))
    mem2 = _wt_members(t2["root"])
    groups = sorted(sorted(mem2[c["id"]]) for c in t2["root"]["children"])
    chk("tree: three groups of 8 by construction (0-7 / 8-15 / 16-23) at the root",
        groups == [[f"N{k:02d}" for k in range(0, 8)], [f"N{k:02d}" for k in range(8, 16)], [f"N{k:02d}" for k in range(16, 24)]], str(groups))

    # (3) THE LENSES ON MATRICES (2026-10-13): the rig's prices laid as matrices of its base size and folded to a coarser one, handed to the
    #     lens through the world's own doors (world.matrix / world.fit / the dataset's by_t and SPY holder, monkeypatched for the rig)
    import exchange_time as _XT
    import world as _world
    cal_r = _XT.Calendar.xnys()
    rig_days = _rig_dates(N)
    day_sz = _XT.size_named(1, "day")

    def rig_M(names, PX, size, with_v=False):                   # the rig's matrix at `size`: the base size's candles folded (last close, summed volume)
        base_M = _rig_matrix(names, PX, rig_days)
        if size == day_sz:
            M_ = base_M
        else:
            sl = _XT.slots(cal_r, int(base_M.starts[0]), int(base_M.ends[-1]), size, _XT.EVERY_PART)
            st_ = np.array([x for x, _e in sl], dtype=np.int64); en_ = np.array([e for _x, e in sl], dtype=np.int64)
            cube = np.full((len(names), len(st_), len(_world.FIELDS)), np.nan)
            w_of = np.searchsorted(st_, np.asarray(base_M.starts), side="right") - 1
            closes = base_M.vals("c", 0, base_M.m, masked=False)          # the base candles' closes, through the matrix's own door
            for i_ in range(len(names)):
                for k_, w_ in enumerate(w_of.tolist()):
                    c_ = closes[i_, k_]
                    if c_ == c_ and w_ >= 0:
                        cube[i_, w_, _world.FIELDS.index("c")] = c_
                        cube[i_, w_, _world.FIELDS.index("v")] = np.nansum([cube[i_, w_, _world.FIELDS.index("v")], 1.0])
            M_ = _world.Matrix("rig", 0.0, size, tuple(_XT.EVERY_PART), int(st_[0]), int(en_[-1]), list(names), st_, en_, _world.FIELDS, cube, None, 0, np.ones((len(names), len(st_)), dtype=bool), np.arange(len(st_)), False)
        return M_

    class _RigWorld:
        """The rig's universe behind the world's doors: `set_px` the members' prices (name -> list), `own_px` every name's own (members and SPY)."""

        def __init__(self, set_px, own_px):
            self.set_px, self.own_px = set_px, own_px
            base_ = _rig_matrix(["_"], [[1.0] * N], rig_days)
            self.ds = {"mtime": ("rig", id(self)), "matrix": {"starts": np.asarray(base_.starts), "ends": np.asarray(base_.ends), "size": day_sz}, "dates": list(rig_days),
                       "by_t": {t_: {"t": t_} for t_ in own_px}, "recs": [{"t": t_} for t_ in own_px]}

        def matrix(self, ds, kind, floor, size, a, b, parts, ids=None, flow=False):   # the world handed in (ds) is the rig's own
            names_ = list(ids) if ids is not None else list(self.set_px)
            src = self.own_px if ids is not None else self.set_px
            return rig_M([n_ for n_ in names_ if n_ in src], [src[n_] for n_ in names_ if n_ in src], size)

        def fit(self, ds, kind, floor, size, a, b, parts, ids=None):
            return len(self.set_px), N, 0, True

        def __enter__(self):
            self._real = (_world.matrix, _world.fit, dq._load, dq.holder_of)
            _world.matrix, _world.fit, dq._load = self.matrix, self.fit, (lambda: self.ds)
            dq.holder_of = lambda ticker, ds=None: "SPY" if "SPY" in self.own_px else None
            _OWN.clear()
            return self

        def __exit__(self, *a):
            _world.matrix, _world.fit, dq._load, dq.holder_of = self._real
            _OWN.clear()
    # rpair by construction: group 1 IDENTICAL (so S's eight co-movers carry equal weights and their weighted return IS the composite),
    # S = 2 x that return -> beta 2, path flat; the series starts at candle 61: 30 candles of neighbourhood (CLU_MIN_OVERLAP) then 30
    # fitted ones (LENS_MIN_FIT)
    ident = path(f1)
    PX5 = [ident] * 8 + PXl[8:]
    S5 = [100.0]
    for i in range(1, N):
        S5.append(S5[-1] * (1 + 2 * f1[i]))
    set5 = dict(zip(names + ["S"], PX5 + [S5]))
    with _RigWorld(set5, dict(set5)):
        r5 = own_series("S", "rpair", day_sz)
        lat = [z["t"] for z in r5["pair"]["latest"]]
        chk("÷pairwise of S: latest neighbourhood = exactly group 1 (8), sorted by corr desc, nAt = 8 on the last candle, 0 before candle 31",
            sorted(lat) == [f"N{k:02d}" for k in range(8)] and r5["pair"]["nAt"][N - 1] == 8 and r5["pair"]["nAt"][30] == 0 and r5["pair"]["nAt"][31] == 8
            and all(r5["pair"]["latest"][k]["c"] >= r5["pair"]["latest"][k + 1]["c"] for k in range(len(lat) - 1)), str(lat) + str(r5["pair"]["nAt"][28:34]))
        flat5 = all(abs(v / r5["px"][r5["first"] - 1] - 1) < 1e-9 for v in r5["px"] if v is not None)
        chk("÷pairwise of S: path flat within 1e-9, beta 2.00, first candle 61 (30 + 30 by construction); the series' start a moment (that candle's)",
            flat5 and r5["betas"] == [2.0] and r5["first"] == 61 and r5["pair"]["first"] == int(r5["starts"][61]) // 1_000_000, str((r5["betas"], r5["first"])))
        m5 = own_meta("S", "rpair", day_sz)
        chk("own_meta: the lens metadata without the path, the candles' starts beside the per-candle columns (nAt, betaAt), keyed by them",
            "px" not in m5 and len(m5["starts"]) == len(m5["pair"]["nAt"]) == N and m5["starts"][0] == int(r5["starts"][0]) // 1_000_000)
    # peers FLAT (all constant prices) -> correlations 0 -> no co-mover ever -> undefined (never a fabricated series)
    set6 = dict(zip(names + ["S"], [[100.0] * N] * 24 + [S5]))
    with _RigWorld(set6, dict(set6)):
        r6 = own_series("S", "rpair", day_sz)
        chk("flat peers: ÷pairwise undefined (none), not a fabricated path", r6.get("px") is None and "no co-mover" in r6.get("none", ""))
    # (4) rspy by construction: SPY = path(f1); X = f1 (IS the market) -> ÷SPY flat, at the base size and at weeks (computed on the week candles themselves)
    spy = path(f1)
    Qs = [path(f1 + f2) for _ in range(4)]
    Xs = path(f1)
    set7 = dict([("X", Xs)] + [(f"Q{k}", Qs[k]) for k in range(4)])
    with _RigWorld(set7, dict(set7, SPY=spy)):
        r7 = own_series("X", "rspy", day_sz)
        chk("÷SPY of a stock that IS SPY: flat at px[first] within 1e-12", all(abs(v / Xs[0] - 1) < 1e-12 for v in r7["px"] if v is not None) and r7["first"] == 0, str(r7.get("first")))
        wk = own_candles("X", "rspy", "1W")
        chk("ONE RULE AT EVERY SIZE: the lens at 1-week candles is computed on the week candles themselves - closes only (o/h/l/vw None), a full week carrying the five sessions' volume, flat at the first week's close (anchored at the series' first candle of that size)",
            len(wk) > 10 and all(c["o"] is None and c["vw"] is None and c["c"] is not None for c in wk) and abs(wk[5]["v"] * 1e6 - 5.0) < 1e-9 and all(abs(c["c"] / wk[0]["c"] - 1) < 1e-12 for c in wk), str([(c["v"], c["c"]) for c in wk[:3]]))
        dy = own_candles("X", "rspy", day_sz)
        chk("own candles at the base size: one per candle with a path value, v = the candle's raw volume, c = the own path", len(dy) == sum(1 for v in r7["px"] if v is not None) and all(c["c"] is not None for c in dy))
        chk("own_meta: the lens metadata without the path (kind/t/res/first, no px)", (lambda m: m["kind"] == "rspy" and m["t"] == "X" and m["first"] == 0 and "px" not in m)(own_meta("X", "rspy", day_sz)))
        chk("an undefined lens serves NO candles (÷pairwise with fewer than 20 candidate peers)", own_candles("X", "rpair", day_sz) == [] and own_meta("X", "rpair", day_sz).get("none"))
        try:
            own_series("X", "rclu", day_sz); dead = False
        except ValueError:
            dead = True
        chk("the retired lenses (÷cluster on the old grid, ÷all) are refused by name - no old code", dead and OWN_KINDS == ("rspy", "rpair"))
        # A KEPT NAME READS ITS SECURITY THROUGH THE DOOR: X carried its ticker over the rig's days, so X@<a later day> is a name kept for X -
        # the ask's door (dataset_query.own_id, a security's parameter) makes it X's own id and own_series answers X's path; asked below the door, it is refused in
        # words naming X, never answered as a name with no prices
        w7 = dq._load()
        w7["by_t"]["X"]["labels"] = [["X", rig_days[0], rig_days[-1]]]
        w7["recs"] = list(w7["by_t"].values())
        kept7 = "X@" + rig_days[5]
        door7 = "/candles?ticker=" + dq.own_id(kept7, w7) + "&res=1D"
        try:
            below7 = own_series(kept7, "rspy", day_sz)
        except dq.NoSuchSecurity as ex7:
            below7 = str(ex7)
        chk("A KEPT NAME READS ITS SECURITY THROUGH THE DOOR: the ask by X@<a day X carried X> is the ask by X, its path X's own; below the door the kept name is refused in words naming X",
            door7 == "/candles?ticker=X&res=1D" and own_series(door7.split("=")[1].split("&")[0], "rspy", day_sz)["px"] == r7["px"] and below7 == kept7 + " is now X", str((door7, below7)))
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
    chk("world lineage: r.0 continues p.0 (6 shared, mutual), r.1 does NOT (p.0's largest overlap is r.0), r.2 is born",
        lin.get("r.0") == "p.0" and "r.1" not in lin and "r.2" not in lin and len(lin) == 1)
    # (7d) events on hand-built maps: a split (r.1 born out of p.0), a merge (p.9 ended in r.3, which continues p.5), a plain birth
    bc, bp, sh = _wt_best_matches({"r.0": list("ABCDEF"), "r.1": list("GH"), "r.2": list("XYZ"), "r.3": list("MNOQRS")},
                                  {"p.0": list("ABCDEFGH"), "p.9": list("QRS"), "p.5": list("MNO")})
    mm = {c: pp for c, pp in bc.items() if bp.get(pp) == c}
    chk("events relation: r.0<->p.0 mutual, r.1's best is p.0 (a fragment), r.3<->p.5 mutual on the tie by id, p.9's best is r.3 (ended in it), r.2 matches nothing",
        mm == {"r.0": "p.0", "r.3": "p.5"} and bc.get("r.1") == "p.0" and bp.get("p.9") == "r.3" and "r.2" not in bc)
    # (8) same-shape rigs never share a memo: identical names/N, different prices -> different universe keys
    chk("rig universes keyed by CONTENT (three rigs sharing names+N, differing in prices)",
        len({_u_key(_rig_universe(names + ["S"], PXl + [S5])), _u_key(_rig_universe(names + ["S"], PX5 + [S5])), _u_key(_rig_universe(names + ["S"], [[100.0] * N] * 24 + [S5]))}) == 3)
    # (9) A TREE BY HAND AND WHICH CIRCLE IS INSIDE WHICH: hand_tree nests circles as their ids do, each name among its own circle's atoms;
    # circle_parents names each circle's own parent (the root's id under the root), never an ancestor further up
    ht = hand_tree({"A": "r.0", "B": "r.0.1", "C": "r.0.1", "D": "r.1", "E": "r.0.1.2"})
    nodes = {}

    def _walk(nd, up):
        nodes[nd["id"]] = (up, sorted(nd.get("atoms") or []), sorted(c["id"] for c in nd.get("children") or []))
        for c in nd.get("children") or []:
            _walk(c, nd["id"])
    _walk(ht["root"], None)
    chk("(9) hand_tree: circles nest as their ids do ('r.0.1.2' inside 'r.0.1' inside 'r.0' inside the root), each name among its own circle's atoms alone, the root 'r'",
        nodes == {"r": (None, [], ["r.0", "r.1"]), "r.0": ("r", ["A"], ["r.0.1"]), "r.0.1": ("r.0", ["B", "C"], ["r.0.1.2"]),
                  "r.0.1.2": ("r.0.1", ["E"], []), "r.1": ("r", ["D"], [])} and ht["root"]["id"] == "r", str(nodes))
    cp = circle_parents(ht)
    chk("(9) circle_parents: each circle's own parent - the root's id under the root, the circle it sits in below it; the root itself names none",
        cp == {"r.0": "r", "r.0.1": "r.0", "r.0.1.2": "r.0.1", "r.1": "r"}, str(cp))
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails




# ================================================================ territory scores ===================
# A cluster is a financial instrument, tiled by the same strategy as the names inside it: every treemap
# territory is an INSTRUMENT scored by the SAME metric as the tiles inside it. Membership is FROZEN at the
# clustering window (snapshot tier — no lineage yet); the metric evaluates at any (i, w) the map asks.
_GS = Memo(64)                                         # the territory scores per structure, kind, metric and window (memo.py: the request threads share it)


def _territories(S, kind):
    """{territoryKey: [member ids]} for one grouping of the structure's names. kind "sector" = the GICS partition (the window plays
    no part); kind "tree" = EVERY node of world_tree(S) keyed by its id (the root included), members = the subtree's measured atoms
    (the treemap draws the tree, so every node is a territory and an instrument at once - the same score law at
    every depth); "own" = every circle's DIRECT atoms. Unclustered/other is NOT emitted for sectors: a grab bag is a container, not an
    instrument (the hdrAvg precedent)."""
    if kind == "sector":
        out = {}
        facts = S.facts()
        for t in S.ids:
            sec = (facts.get(t) or {}).get("sector")
            if sec:
                out.setdefault(sec, []).append(t)
        return out
    if kind not in ("tree", "own"):
        raise ValueError(f"unknown territory kind {kind!r} (sector|tree|own)")
    tree = world_tree(S)
    root = tree["root"]["id"]
    out = {}
    for nid, (own, whole) in held(S).items():                     # THE NAMES THE CIRCLE HOLDS AT ITS MOMENT (circle_names): a name that left the set scores no territory
        ids = whole if kind == "tree" else (own if nid != root else [])
        if ids:
            out[nid] = ids
    return out


def _composite_ret(CL):
    """The territory-as-instrument return over the candles of a closes block (name x candle, the candle before the window first):
    equal-weight member returns, REBALANCED EVERY CANDLE (the same composite the ⌀ header-click charts), compounded. >= 2 contributors
    at EVERY candle of the window, else None - a thin candle inside the window is a gap, the same no-gap honesty as the name-level
    return measure."""
    if CL.shape[1] < 2 or CL.shape[0] == 0:
        return None
    A, B = CL[:, :-1], CL[:, 1:]
    with np.errstate(invalid="ignore", divide="ignore"):
        ok = np.isfinite(A) & np.isfinite(B) & (A > 0) & (B > 0)
        R = np.where(ok, B / np.where(ok, A, 1.0) - 1.0, 0.0)
    cnt = ok.sum(axis=0)
    if (cnt < 2).any():
        return None
    rbar = _seqsum(R, axis=0) / cnt
    return float(np.prod(1.0 + rbar) - 1.0)


def _take_of(metric):
    """How a territory takes a measure that is a line of the language (a preset's spec, a custom spec): rules.group_take's 'sum' or 'mean';
    None for a line it does not take from its members (one read from prices alone) or a measure that is no line of the language."""
    import derivations
    import facts as _f
    import lines as _sl
    import rules as _rl
    if metric in derivations._METRICS or metric in derivations._WHOLE:
        return None                                                   # a measure with its own code (not yet a line of the language): no territory meaning by this rule
    spec = _sl.usual(metric) if _sl.holds(metric) else derivations.MEASURE_LINES[metric].replace("{n}", "2") if metric in derivations.MEASURE_LINES else (metric if _f.value_spec(metric) else None)   # a saved line at its usual numbers, an indicator itself at any (how a group takes it is no number's)
    if spec is None:
        return None
    try:
        how = _rl.group_take(spec)
    except ValueError:
        return None
    return how if how in ("sum", "mean") else None


def group_scores(S, kind, metric, am, bm, res=None):
    """{territoryKey: value|None} for the treemap's instrument hierarchy over the structure S, each territory measured over the stretch
    [am, bm) (the tiling or colour window) at the size `res` (the structure's when none), or {"_undef": True} for a metric with no
    declared cluster-level meaning yet (the browser then falls back to member-sum areas AND SAYS SO - honest nulls, never a silent
    pretend). Defined:
      return   - on the composite (instrument view, never mean-of-member-returns over the window)
      rsrsp    - (1 + composite return) / (1 + RSP's return over the same stretch) - 1
      marketcap - the sum of the SAME per-name values /derive serves (parity by construction)
      a line of the language (a preset or a custom measure) that reads whole candles - its members' values taken as the line says (rules.group_take):
      an amount's sum (net flow, dollar volume), a rate's mean"""
    import lines as _sl
    am, bm, res = int(am), int(bm), res or S.res
    key = (S.key if kind != "sector" else f"{S.kind}|{S.floor!r}|sector|{hashlib.sha1('|'.join(S.ids).encode()).hexdigest()[:16]}", kind, _sl.stamp(metric), am, bm, res, _c.known_by(bm))   # the reply the window's candles past the final moment were read from (2026-11-01)
    hit = _GS.get(key)
    if hit is not None:
        return hit
    how = "composite" if metric in ("return", "rsrsp") else "sum" if metric == "marketcap" else _take_of(metric)
    if how not in ("composite", "sum", "mean"):                         # no territory meaning -> undef BEFORE the partition: a Price score must never cost a world tree (2026-09-06)
        return _GS.put(key, {"_undef": True})
    out = {"_how": how}                                                 # HOW THE TERRITORY TOOK IT (2026-11-03: the legend said "mean of the atoms" for a sum): the composite, the members' sum or their mean - the legend's word is this one
    terr = _territories(S, kind)
    if metric in ("return", "rsrsp"):
        rb = None
        if metric == "rsrsp":
            rsp = S.bench("RSP", am, bm, res)
            if rsp is not None and len(rsp) >= 2 and np.isfinite(rsp[-1]) and rsp[0] > 0:
                rb = float(rsp[-1] / rsp[0] - 1.0)
        for k2, ids in terr.items():
            rc = _composite_ret(S.measure(ids, am, bm, res))
            if metric == "return":
                out[k2] = rc
            else:
                out[k2] = ((1 + rc) / (1 + rb) - 1.0) if (rc is not None and rb is not None and rb > -1) else None
    else:
        import derivations
        vals = derivations.compute(metric, S.kind, S.floor, res, am, bm, eth=S.eth, ds=S.world if S.world is not None else dq._load())["values"]   # the structure's own world; a rig's hand structure reads the world as it stands
        for k2, ids in terr.items():
            got = [vals.get(t) for t in ids]
            got = [v for v in got if isinstance(v, (int, float))]
            out[k2] = (float(sum(got)) if how == "sum" else float(sum(got)) / len(got)) if got else None
    return _GS.put(key, out)


# ================================================================ THE WORLD TREE =====================
# world_hierarchy.md: the world as ONE measured hierarchy of co-moving money. A recursive divisive tree:
# at the ROOT, every atom of the world universe clusters on RAW correlations; WITHIN each node, members
# re-cluster on residuals vs the NODE's own equal-weight composite (recursive parent-residual — inside
# equities the equity tide is removed, recovering today's S&P behaviour; inside tech, the tech tide; one
# law at every level). ZOOM = a frontier of this tree cut client-side at ~N nodes; uniform level-of-detail
# is a construction guarantee. Cached per (universe, wa, wb) in memory + disk like the pane structures.
_WTREE = Memo(4)                                       # the trees in memory, by key (memo.py: the request threads share it)
WT_MIN_RECURSE = 6                                 # a node smaller than this stays a leaf cluster
WT_MAX_DEPTH = 6


def _wt_corr(RF, idx, remove_mkt, gated=True):
    """One level's correlation matrix over the atoms in idx (rows of RF = (R, fin): the tree's log returns, made once from its closes, and each row's finite count) that pass
    the window's coverage gate (gated=False: every row, for a leaf mass's COORDINATES only - the cut never sees an ungated matrix).
    -> (C, rows): C = the level's Float32 correlation matrix over rows (None under 2 rows), rows = the kept rows in idx order. Raw
    when remove_mkt is False (the root); else each member less the candle-mean of THIS level's members (the parent-composite factor,
    the recursive one-law residual)."""
    R, fin = RF[0][idx], RF[1][idx]                                  # the level takes its rows of the tree's returns: a return is its own name's, whichever level reads it
    T = RF[0].shape[1]
    gate = max(CMV_MIN_OVERLAP, min(126, math.floor(T * 0.8)))   # the correlation's floor of returns, said once (CMV_MIN_OVERLAP); a window too short for it is refused before the build (world_tree) and greyed on the page (/fit)
    keepm = (fin >= gate) if gated else np.ones(len(idx), dtype=bool)
    rows = [i for i, k in zip(idx, keepm) if k]
    if len(rows) < 2:
        return None, rows
    Z, NF = _zscores(R[keepm], remove_mkt=remove_mkt)
    return _f32(_corr_matrix(Z, NF, CMV_MIN_OVERLAP)), rows


def _wt_cluster(RF, idx, remove_mkt):
    """One level: cluster the atoms in idx (rows of RF, the tree's returns) over the window's candles. -> (groups, loose, C, rows).
    groups = lists of LOCAL indices into rows (each >= CLU_MIN_GROUP); loose = local indices that
    joined no group; C = the level's correlation matrix over rows (for medoid + cohesion)."""
    C, rows = _wt_corr(RF, idx, remove_mkt)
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
    point (every relationship is caught, an inverse one too); a strong negative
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


def _wt_node(RF, tk, dv, idx, nid, depth, remove_mkt):
    """Build one tree node over the atom rows idx. Children = the level's clusters (recursed while big
    enough) + loose atoms as direct leaves. Cohesion (set by the parent on each child) = mean pairwise
    corr among the child's members AT THE PARENT LEVEL's frame — the zoom expands the LOOSEST node
    first: the least-glued aggregate splits first."""
    import derivations as _dv
    _dv.check()                                        # the asking job's cancellation ends the build at this node
    node = {"id": nid, "n": len(idx), "depth": depth}
    if len(idx) < WT_MIN_RECURSE or depth >= WT_MAX_DEPTH:   # a leaf mass: no cut, every member an atom, no agg, no edges - exactly as before; only its COORDINATES come from an (ungated) matrix of its members, for the blob's arrangement
        groups, loose, C, rows = [], list(range(len(idx))), None, list(idx)
        Cxy, _rows = _wt_corr(RF, idx, remove_mkt, gated=False)
    else:
        groups, loose, C, rows = _wt_cluster(RF, idx, remove_mkt)
        Cxy = C
    kids = []
    for ci, g in enumerate(groups):
        _dv.check()                                    # between the level's clusters too
        rowsg = [rows[k] for k in g]
        child = _wt_node(RF, tk, dv, rowsg, nid + "." + str(ci), depth + 1, True)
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
    """{node id: its OWN atoms} for every non-root node of the tree - the circle's own dots in the pane (the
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


def cached_tree(key):
    """THE TREE A STRUCTURE KEY NAMES, FROM THE CACHES ALONE (2026-10-29): memory, else disk; None when it must be built (world_tree(S)
    then). A table walking every slot of the cut reads its trees this way - the key from its own matrix (groups._slot_key), no world
    built at the slot."""
    k = key + "|" + wtree()
    hit = _WTREE.get(k)
    if hit is not None:
        return hit
    fpath = CACHE_DIR / ("wtree_" + hashlib.sha1(k.encode()).hexdigest()[:16] + ".json")
    if DISK_CACHE and fpath.exists():
        try:
            out = dict(fileio.read_json(fpath), key=k)
            return _WTREE.put(k, out)
        except Exception:
            return None
    return None


def world_tree(S):
    """The full measured hierarchy of the structure's set over its window's candles; cached (memory + disk), built ONCE per key per
    process (concurrent askers wait for the build in progress and read the cache)."""
    key = S.key + "|" + wtree()   # the last versions written by hand - wtree14 (2026-10-26): co-movement = how often the same move, the share its own scale (wtree13 carried it on a sine map, briefly); wtree12: over the candles of a window at a size (step 3; wtree11 carried xy: fixed-start deflated subspace iteration, Rayleigh-scaled, cohesion-weighted masses, centred, unit RMS)
    hit = _WTREE.get(key)
    if hit is not None:
        return hit
    import derivations as _dv
    with _dv.one_build(("tree", key)):              # ONE BUILD PER KEY (derivations.one_build)
        hit = _WTREE.get(key)                    # built by whoever held the lock before us
        if hit is not None:
            return hit
        return _world_tree_build(S, key)


def wtree():
    """THE TREE'S IDENTITY (2026-11-05, in place of a version written by hand, wtree1 to wtree14): the code that makes a tree. Every registry that describes a tree carries it."""
    if "id" not in _WTREE_ID:
        import kept as KP
        _WTREE_ID["id"] = KP.code_id(_world_tree_build, follow=True)
    return _WTREE_ID["id"]


def _world_tree_build(S, key):
    """The disk read or the build itself - under the key's build lock only."""
    fpath = CACHE_DIR / ("wtree_" + hashlib.sha1(key.encode()).hexdigest()[:16] + ".json")
    if DISK_CACHE and fpath.exists():
        try:
            out = dict(fileio.read_json(fpath), key=key)          # the tree's identity is the ask's, whichever store answers (a file written before trees carried their key)
            return _WTREE.put(key, out)
        except Exception:
            pass
    t0 = time.time()
    if S.j1 - S.j0 - 1 < CMV_MIN_OVERLAP:                # the returns inside the window (its candles less one): fewer than the correlation's floor cluster nothing - said, never an empty tree
        raise ValueError("clustering over %s of %s candles: %d returns inside the window, the correlation needs %d - a longer window, or finer candles" % (S.win, S.res, max(0, S.j1 - S.j0 - 1), CMV_MIN_OVERLAP))
    CL = S.closes
    tk = list(S.ids)
    with np.errstate(invalid="ignore"):
        dv = np.nan_to_num(CL[:, 1:]).sum(axis=1)        # crude window activity for the topdv fallback name
    root = _wt_node(_log_returns_of(CL), tk, dv, list(range(len(tk))), "r", 0, False)   # ROOT: remove_mkt=False — RAW correlations; there is nothing above the world (every node checks the asking job)
    out = {"a": S.a // 1_000_000, "b": S.b // 1_000_000, "win": S.win, "res": S.res, "N": len(tk), "root": root, "ms": round((time.time() - t0) * 1000), "key": key}   # key: THE TREE'S IDENTITY (2026-10-26) - the hash of what it is made of; a circle is (this key, a node id), and a recipe naming another key names another tree
    if DISK_CACHE:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            fileio.write_json(fpath, out)
        except Exception:
            pass
    return _WTREE.put(key, out)


# ================================================================ CLUSTER TRACKING BY CONTINUITY =====================
# ONE identification rule: a circle in one frame IS the circle in the other with the MUTUAL largest member overlap - symmetric,
# direction-free, no thresholds (a cluster is identified from any two frames, the step forward or backward alike). Hung on it, all presentational (the tree is untouched, nothing flows back):
#   NAMES by continuity - a matched node keeps its name while the bearer is still a member (a cluster can't be named with a kid
#     who isn't in it), else its leader; a newborn is named by its leader = the member with the largest market cap at the cursor
#     (price x shares, free), the medoid when no member has a cap (funds); ties by ticker. The rule is ONE declared function.
#   A CHAIN id per lineage (a newborn starts one, a continued node inherits it) - the client keeps a lineage's place by it.
#   EVENTS from the same best-match relation: continues / born / split (other current nodes were born out of my predecessor) /
#     merged (other previous nodes ended in me).
# The names live in a REGISTRY per tree (memory + disk, keyed by the tree's cache key, so a dataset rebuild resets it with the
# trees): the FIRST arrival at a window fixes its names, so stepping back and forth never renames anything; a scrub across
# years matches little and starts fresh where it must - the same rule, honestly failing. Two scopes per node: own = over the
# node's own atoms (the all-clusters box), all = over its whole membership (a mass header, the pane's ring).
LEADER_RULE = "marketcap"
_NAMES = Memo(256)                                   # the name registries in memory, by structure (memo.py: the request threads share it, bounded; on disk by content)


def _leader_marketcap(S, ids):
    """{id: market cap at the window's end (the last close inside x shares)} for the names that have both."""
    facts = S.facts()
    last = S.closes[:, -1]
    row = {t: i for i, t in enumerate(S.ids)}
    out = {}
    for t in ids:
        sh = (facts.get(t) or {}).get("shares")
        i = row.get(t)
        if i is not None and sh and np.isfinite(last[i]):
            out[t] = float(last[i]) * float(sh)
    return out


_LEADER_RULES = {"marketcap": _leader_marketcap}


def _wt_best_matches(cur_mem, prev_mem):
    """(best_c, best_p, shared): best_c[cid] = the previous node with the largest overlap with cid, best_p the same the other way,
    shared[(cid, pid)] = the shared count. The overlap is the share of the union (Jaccard), not the raw count: an ancestor holds
    every member of its descendants, so by raw count a circle would tie with, or lose to, the parent mass above it - by share it
    is its own predecessor's twin (9 of 11 beats 10 of 100). Ties by the node id. A node sharing no member has no best."""
    where = {}
    for pid, mem in prev_mem.items():
        for t in mem:
            where.setdefault(t, []).append(pid)
    shared = {}
    for cid, mem in cur_mem.items():
        for t in mem:
            for pid in where.get(t, ()):
                shared[(cid, pid)] = shared.get((cid, pid), 0) + 1
    jac = {(cid, pid): n / float(len(cur_mem[cid]) + len(prev_mem[pid]) - n) for (cid, pid), n in shared.items()}
    best_c, best_p = {}, {}
    for (cid, pid), j in jac.items():
        bc = best_c.get(cid)
        if bc is None or j > jac[(cid, bc)] or (j == jac[(cid, bc)] and pid < bc):
            best_c[cid] = pid
        bp = best_p.get(pid)
        if bp is None or j > jac[(bp, pid)] or (j == jac[(bp, pid)] and cid < bp):
            best_p[pid] = cid
    return best_c, best_p, shared


def _wt_lineage_match(cur_mem, prev_mem):
    """THE IDENTIFICATION RULE: {curId: prevId} for the MUTUAL largest overlaps between two trees' {nodeId: [members]} maps -
    a node continues the previous node it overlaps most (as a share of the union), if that node's own largest overlap is it.
    Symmetric, threshold-free, one-to-one by construction; a split's larger fragment keeps the seat, the smaller is born."""
    best_c, best_p, _ = _wt_best_matches(cur_mem, prev_mem)
    return {cid: pid for cid, pid in best_c.items() if best_p.get(pid) == cid}


def world_events(S, prev_b):
    """{curId: {prev, shared, ofCur, ofPrev, split, merged}} between the structure's tree and the same window's tree ending at prev_b -
    the same best-match relation the identification reads: split = other current nodes were born out of my predecessor; merged =
    other previous nodes ended in me (their largest overlap is me, not mutually)."""
    if prev_b is None or int(prev_b) == S.b:
        return {}
    cur = _wt_members(world_tree(S)["root"])
    prev = _wt_members(world_tree(S.prev(prev_b))["root"])
    best_c, best_p, shared = _wt_best_matches(cur, prev)
    match = {cid: pid for cid, pid in best_c.items() if best_p.get(pid) == cid}
    out = {}
    for cid in cur:
        pid = match.get(cid)
        ev = {"prev": pid, "shared": shared.get((cid, pid), 0) if pid else 0, "ofCur": len(cur[cid]), "ofPrev": len(prev[pid]) if pid else 0}
        ev["split"] = bool(pid) and any(c2 != cid and best_c.get(c2) == pid for c2 in cur)
        ev["absorbed"] = [p2 for p2 in prev if p2 != pid and best_p.get(p2) == cid]   # the previous nodes whose largest overlap is me without my choosing them: they ended in me (a merge) - the follow rides this
        ev["merged"] = bool(ev["absorbed"])
        out[cid] = ev
    return out


_CHAIN_ALIAS = {}


def _chain_aliases(S):
    """{younger chain id: older chain id} for this set at this size and window (memory + disk) - never the dataset's mtime, so
    cluster continuity outlives every rebuild (2026-09-09; before, it restarted from the leaders every data day)."""
    key = S.chain_key
    hit = _CHAIN_ALIAS.get(key)
    if hit is not None:
        return hit
    out = {}
    fpath = _chains_path(key)
    if DISK_CACHE and fpath.exists():
        try:
            out = fileio.read_json(fpath)
        except Exception:
            out = {}
    _CHAIN_ALIAS[key] = out
    return out


def _chain_save(S):
    if not DISK_CACHE:
        return
    key = S.chain_key
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        fpath = _chains_path(key)
        fileio.write_json(fpath, _CHAIN_ALIAS.get(key) or {})
    except Exception:
        pass


def _chain_resolve(alias, ch):
    seen = 0
    while ch in alias and seen < 1000:
        ch = alias[ch]
        seen += 1
    return ch


def _chain_birth(ch):
    try:
        return int(str(ch).split(":", 1)[0])
    except Exception:
        return 1 << 30


def _chain_merge_ok(young, old, cur_chains, prev_chains):
    """THE ONE-NODE LAW at the seam (2026-09-09): merging two ids is a contradiction when, in either frame at hand, more than one
    node would then carry the merged id - the two are distinct lineages there (a split's fragment beside its parent), not one
    lineage reached from two directions. `cur_chains` / `prev_chains` = the frames' RESOLVED chains per node."""
    pair = (young, old)
    return sum(1 for c in cur_chains.values() if c in pair) <= 1 and sum(1 for c in prev_chains.values() if c in pair) <= 1


def _chain_unique(raw, alias, size):
    """THE ONE-NODE LAW in a frame (2026-09-09; a suite's all-clusters order fell on it: a parent and its child both resolved to
    one chain, so two boxes shared a slot): resolve every node's chain through the aliases; where two nodes land on one id, the
    id stays with its DIRECT bearer (the node the forward identification gave it to), else with the larger membership (a split's
    larger fragment keeps the seat), and each other node's last alias link into that id is CUT, so it resolves to the identity it
    had before the wrong merge. Returns ({nid: chain}, cut) - `cut` says the registry changed and wants saving."""
    cut = False
    for _ in range(10000):
        res = {nid: _chain_resolve(alias, r["chain"]) for nid, r in raw.items()}
        by = {}
        for nid, ch in res.items():
            by.setdefault(ch, []).append(nid)
        dup = [(ch, nids) for ch, nids in by.items() if len(nids) > 1]
        if not dup:
            return res, cut
        made = False
        for ch, nids in dup:
            direct = [n for n in nids if raw[n]["chain"] == ch]
            keep = direct[0] if direct else max(nids, key=lambda n: (size.get(n, 0), n))
            for n in nids:
                if n == keep:
                    continue
                c0, prev, hops = raw[n]["chain"], None, 0
                while c0 in alias and c0 != ch and hops < 1000:
                    prev, c0 = c0, alias[c0]
                    hops += 1
                if prev is not None and alias.get(prev) == ch:
                    del alias[prev]
                    cut = made = True
                elif raw[n]["chain"] in alias:                 # a one-hop path straight into ch
                    del alias[raw[n]["chain"]]
                    cut = made = True
        if not made:                                           # a duplicate with no alias behind it (a raw registry written by older code): nothing to cut - serve it as it is rather than spin
            return res, cut
    return {nid: _chain_resolve(alias, r["chain"]) for nid, r in raw.items()}, cut


def cluster_names_resolved(S, prev_b=None):
    """The registry's names for the structure with every chain RESOLVED through the aliases - and, when the previously shown
    window's registry exists, the two windows RECONCILED first: matched nodes carrying two different chains alias the younger
    (born later) to the older, so a lineage reached from two directions ends up with one id (the seam a follow fell through,
    2026-09-07)."""
    raw = cluster_names(S, prev_b)
    import derivations as _dv
    with _dv.one_build(("chains", S.chain_key)):               # THE CONTINUITY'S MEMORY IS EDITED IN ONE TRANSACTION (2026-10-31): the aliases are read, reconciled, cut and saved by one ask at a time per window - two asks at once had edited the one dict while the other walked or wrote it
        return _names_resolved(S, prev_b, raw)


def _names_resolved(S, prev_b, raw):
    """cluster_names_resolved's edit of the aliases - under the window's chains lock only."""
    alias = _chain_aliases(S)
    changed = False
    if prev_b is not None and int(prev_b) != S.b:
        Sp = S.prev(prev_b)
        prev_names = _NAMES.get(_names_key(Sp, world_tree(Sp)))
        if prev_names:
            for cid, pid in world_lineage(S, prev_b).items():
                a, b = raw.get(cid), prev_names.get(pid)
                if not a or not b:
                    continue
                ca, cb = _chain_resolve(alias, a["chain"]), _chain_resolve(alias, b["chain"])
                if ca != cb:
                    young, old = (ca, cb) if (_chain_birth(ca), ca) > (_chain_birth(cb), cb) else (cb, ca)
                    cur_ch = {n: _chain_resolve(alias, r["chain"]) for n, r in raw.items()}
                    prev_ch = {n: _chain_resolve(alias, r["chain"]) for n, r in prev_names.items()}
                    if not _chain_merge_ok(young, old, cur_ch, prev_ch):
                        continue                               # two lineages side by side in a frame at hand: not one lineage reached twice
                    alias[young] = old
                    changed = True
    size = {nid: len(m) for nid, m in _wt_members(world_tree(S)["root"]).items()}
    res, cut = _chain_unique(raw, alias, size)
    if changed or cut:
        _chain_save(S)
    return {nid: dict(r, chain=res[nid]) for nid, r in raw.items()}


def _nodes_of(root):
    """[(node, depth)] of the tree, the root included at depth 0."""
    out = []

    def walk(nd, d):
        out.append((nd, d))
        for c in nd.get("children") or []:
            walk(c, d + 1)
    walk(root, 0)
    return out


def _tree_shape(tree):
    """WHAT A NAME REGISTRY NAMES: the tree's nodes, each with its depth and the names directly under it, hashed - never the code that made it. A tree made
    again by other code that cuts the same circles has the same shape, so its registry is the same memory; a tree that cuts other circles another shape."""
    h = hashlib.sha1()
    for nd, d in _nodes_of(tree["root"]):
        h.update(("%s|%d|%s\n" % (nd["id"], d, ",".join(nd.get("atoms") or []))).encode())
    return h.hexdigest()[:16]


def _names_key(S, tree):
    """A NAME REGISTRY IS MEMORY, KEYED BY WHAT IT NAMES: the structure (its set, window, size, moment and the closes it is made of), the leader rule and the
    tree's shape - never the builder's code, for a registry cannot be made again from a key (names3: names2 carried the tree's code identity)."""
    return S.key + "|names3|" + LEADER_RULE + "|" + _tree_shape(tree)


def _names_path(key):
    return CACHE_DIR / ("names_" + hashlib.sha1(key.encode()).hexdigest()[:16] + ".json")


def _chains_path(key):
    return CACHE_DIR / (KEPT_MEMORY + hashlib.sha1(key.encode()).hexdigest()[:16] + ".json")


def carry_memory(folders, was, log=print):
    """THE MEMORY CARRIED TO ITS KEYS (the one fill of the new location, names3 and chains3): the name registries and chains written under the tree builder's code
    identity `was` (the identity of the code answering before), each written again under the key of what it is - a registry under its structure and its tree's
    shape (read from the kept tree of that structure and identity, which holds its own key), a chain under its clustering. SAFE TO RUN TWICE AND WHOLE ON THE
    SECOND RUN (before the push, and once the old version has stopped writing): a registry is added where its key holds none (a registry is fixed at its first
    arrival, so adding it is whole, and one the new side made is kept); a chain is merged - what the old side holds now, with every alias the new side wrote
    itself over it. -> {"trees": read, "names": added, "chains": written}."""
    out = {"trees": 0, "names": 0, "chains": 0}
    for folder in folders:
        folder = Path(folder)
        if not folder.is_dir():
            continue
        clusterings = set()
        for nm in os.listdir(folder):
            if not nm.startswith("wtree_"):
                continue
            try:
                t = fileio.read_json(folder / nm)
            except (OSError, ValueError):
                continue
            key = t.get("key") or ""
            if not key.endswith("|" + was) or "root" not in t:
                continue
            out["trees"] += 1
            skey = key[:-len(was) - 1]
            old = folder / ("names_" + hashlib.sha1((skey + "|names2|" + LEADER_RULE + "|" + was).encode()).hexdigest()[:16] + ".json")
            new = folder / ("names_" + hashlib.sha1((skey + "|names3|" + LEADER_RULE + "|" + _tree_shape(t)).encode()).hexdigest()[:16] + ".json")
            if old.exists() and not new.exists():
                fileio.write_bytes(new, old.read_bytes())
                out["names"] += 1
            clusterings.add("|".join(skey.split("|")[:4]))
        for c in sorted(clusterings):
            old = folder / (KEPT_MEMORY + hashlib.sha1((c + "|chains2|" + was).encode()).hexdigest()[:16] + ".json")
            new = folder / (KEPT_MEMORY + hashlib.sha1((c + "|chains3").encode()).hexdigest()[:16] + ".json")
            if not old.exists():
                continue
            have = fileio.read_json(new) if new.exists() else {}
            merged = dict(fileio.read_json(old), **have)            # what the old side holds now, and every alias the new side wrote itself over it
            if merged != have:
                fileio.write_json(new, merged)
                out["chains"] += 1
        log("the memory carried in %s from the identity %s: %d trees read, %d name registries, %d chains" % (folder, was, out["trees"], out["names"], out["chains"]))
    return out


def in_the_set(S):
    """The names in the set at the structure's last candle (its membership there): what a clustering in force at its moment is made of, what a circle's name and a lineage's members are read from."""
    member = np.asarray(S.M.member, dtype=bool)
    j = min(max(int(S.j1) - 1, 0), member.shape[1] - 1)
    return {t for t, ok in zip(list(S.M.ids), member[:, j]) if ok}


def circle_names(tree, inside):
    """THE NAMES A CIRCLE HOLDS AT ITS STRUCTURE'S MOMENT, over a tree and the names in its set there (in_the_set): {node id: (its own names,
    every name under it)} for every node, the root's own the map's "other". A name that left the set sits in the tree's matrix because it
    traded once; it is in no circle a person can hold, so it is in neither list. The tree's own members (_wt_members) less these are the
    clustered names that left the set - the tree's fact, said beside the count. The one reading of a circle's names: the cluster recipe's
    members, the lineage table's periods, the territories' scores and the counts and tiles of the map's boxes."""
    whole = _wt_members(tree["root"])
    out = {}

    def walk(nd):
        out[nd["id"]] = ([t for t in (nd.get("atoms") or []) if t in inside], [t for t in whole[nd["id"]] if t in inside])
        for c in nd.get("children") or []:
            walk(c)
    walk(tree["root"])
    return out


def circle_groups(names):
    """WHICH CIRCLES ARE GROUPS, over circle_names' answer: {node id: {"own": its own names are a group, "whole": every name under it is}} - by
    the one rule of a group (group_line.is_group). A circle of one name is a circle of the tree and a box on the map; it is no group, so it has
    no line and nothing offers one. The one reading: the tree's reply, by which the page offers a circle's chart."""
    import group_line as _gl
    return {nid: {"own": _gl.is_group(len(own)), "whole": _gl.is_group(len(whole))} for nid, (own, whole) in names.items()}


def circle_parents(tree):
    """WHICH CIRCLE IS INSIDE WHICH, the tree's own fact served beside circle_names: {node id: the id of the circle it sits in} for every node
    under the root - the root's id for a circle under the root. With circle_names, all a grouping reads of a tree (groups.py)."""
    out = {}

    def walk(nd):
        for c in nd.get("children") or []:
            out[c["id"]] = nd["id"]
            walk(c)
    walk(tree["root"])
    return out


def hand_tree(marks):
    """A TREE BUILT BY HAND (rigs): {name: the id of its own circle} -> a tree whose circles nest as their ids do ('r.0.1' inside 'r.0'), each
    name among its own circle's atoms, the root 'r'. The rigs' one way to write a tree that groups and the lineage table both read."""
    nodes = {"r": {"id": "r", "atoms": [], "children": []}}

    def node(nid):
        if nid not in nodes:
            up = node(nid.rsplit(".", 1)[0])
            nodes[nid] = {"id": nid, "atoms": [], "children": []}
            up["children"].append(nodes[nid])
        return nodes[nid]
    for t, nid in marks.items():
        node(nid)["atoms"].append(t)
    return {"key": "hand|" + repr(sorted(marks.items())), "root": nodes["r"]}


def held(S):
    """circle_names of the structure's tree at its moment."""
    return circle_names(world_tree(S), in_the_set(S))


def distinct_names(circles):
    """A CIRCLE HAS ONE NAME, A NAME ONE CIRCLE (2026-11-03: a circle and the circle inside it both read NVDA). circles = {node id: (age,
    the name it kept or None, its members, best first)}, the smallest age the eldest. A circle is named by its largest member not already bearing another
    circle's name, the eldest first: where two could claim one bearer the older lineage keeps it and the younger takes its next member. A name is taken only
    while every younger circle inside that holds it can still be named (three circles nested whose inner two hold the same two names: the middle one passes
    over the name the innermost needs), and k circles nested in a tree hold at least k + 1 names, so every circle gets one - a circle with none is not a case
    this can express. -> {node id: name}."""
    members = {c: set(r[2]) for c, r in circles.items()}
    free = {c: set(m) for c, m in members.items()}
    inside = {c: [d for d in members if d != c and members[d] <= members[c]] for c in members}
    waiting, out = set(members), {}

    def spare(d, t):
        return t not in free[d] or len(free[d]) - 1 >= 1 + sum(1 for e in inside[d] if e in waiting)

    def take(c, t):
        if t not in free[c] or not all(spare(d, t) for d in inside[c] if d in waiting):
            return False
        out[c] = t
        waiting.discard(c)
        for f in free.values():
            f.discard(t)
        return True
    eldest = sorted(circles, key=lambda c: (circles[c][0], c))
    for c in eldest:                                           # a name kept first: a bearer that left never takes the name another circle bears
        if circles[c][1] is not None:
            take(c, circles[c][1])
    for c in eldest:
        if c not in out:
            next(t for t in circles[c][2] if take(c, t))
    return out


def cluster_names(S, prev_b=None):
    """THE NAME REGISTRY for the structure's tree: {nodeId: {"name": t, "chain": str}} for every non-root node - fixed at the first arrival (memory + disk),
    computed then by continuity from the registered names at the previously shown window when there are any (the matched node keeps its name while the bearer
    is still inside and no older circle bears it; the chain is inherited), else by the largest market cap - distinct_names: one name a circle, none on two."""
    tree = world_tree(S)
    key = _names_key(S, tree)
    hit = _NAMES.get(key)
    if hit is not None:
        return hit
    fpath = _names_path(key)
    if DISK_CACHE and fpath.exists():
        try:
            out = fileio.read_json(fpath)
            _NAMES.put(key, out)
            return out
        except Exception:
            pass
    mem = _wt_members(tree["root"])
    by_t = {t: i for i, t in enumerate(S.ids)}
    known = sorted({t for atoms in mem.values() for t in atoms if t in by_t})
    score = _LEADER_RULES[LEADER_RULE](S, known)
    last = S.closes[:, -1]
    in_set = in_the_set(S)
    alive = {t for t in known if np.isfinite(last[by_t[t]]) and t in in_set}

    def ranked(nd, atoms):                                     # a circle's members, the one its name should be first: the names trading in the set before the rest, then the largest market cap, then its medoid
        md = nd.get("medoid")
        return sorted(atoms, key=lambda t: (t not in alive, -(score.get(t) or 0), t != md, t))
    prev_names, match = {}, {}
    if prev_b is not None and int(prev_b) != S.b:
        Sp = S.prev(prev_b)
        pkey = _names_key(Sp, world_tree(Sp))
        prev_names = _NAMES.get(pkey) or {}
        if not prev_names and DISK_CACHE:
            pf = _names_path(pkey)
            if pf.exists():
                try:
                    prev_names = fileio.read_json(pf)
                except Exception:
                    prev_names = {}
        if prev_names:
            match = world_lineage(S, prev_b)
    chains, circles = {}, {}
    for nd, depth in _nodes_of(tree["root"]):
        if depth == 0:
            continue
        nid = nd["id"]
        inherited = (prev_names.get(match.get(nid)) if match.get(nid) else None) or {}
        chains[nid] = inherited.get("chain") or f"{S.b // 1_000_000}:{nid}"   # a chain born here: the moment (epoch ms) and the node
        atoms = mem.get(nid) or []
        circles[nid] = ((_chain_birth(chains[nid]), -len(atoms)), inherited.get("name"), ranked(nd, atoms))   # the older lineage first; born together, the larger circle
    names = distinct_names(circles)
    out = {nid: {"name": names[nid], "chain": chains[nid]} for nid in circles}
    if DISK_CACHE:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            fileio.write_json(fpath, out)
        except Exception:
            pass
    _NAMES.put(key, out)
    return out


_WLIN = Memo(16)                                       # {curNodeId: prevNodeId} per structure and previous window (memo.py: the request threads share it)


def world_lineage(S, prev_b):
    """{curNodeId: prevNodeId} between the structure's tree and the SAME window's tree ending at prev_b (the previously shown
    window). Memoized per pair; both trees come from world_tree's own cache."""
    if prev_b is None or int(prev_b) == S.b:
        return {}
    key = S.key + "|lin|" + str(int(prev_b))
    hit = _WLIN.get(key)
    if hit is not None:
        return hit
    cur = _wt_members(world_tree(S)["root"])
    prev = _wt_members(world_tree(S.prev(prev_b))["root"])
    out = _wt_lineage_match(cur, prev)
    return _WLIN.put(key, out)


LENSES = ("raw", "world", "parent")                # the pane's colour lens: what a node's return is measured against - the numeraire (dollars), the root's composite, its parent's


def _wt_parents(root):
    """{id: parent id} for every non-root node AND every atom (an atom's parent is the node that OWNS it; the root's own atoms
    are the root's)."""
    out = {}

    def walk(nd):
        for t in nd.get("atoms") or []:
            out[t] = nd["id"]
        for c in nd.get("children") or []:
            out[c["id"]] = nd["id"]
            walk(c)
    walk(root)
    return out


def world_node_values(S, ids, am, bm, res=None, lens="raw"):
    """{nodeId: return over the stretch [am, bm) at the size `res` (the structure's when none)} for the requested frontier nodes - the
    colour channel at node grain, the same composite law as group_scores (equal-weight, rebalanced every candle, >=2 contributors); a
    single-atom node's composite IS the atom, served as its own return (its last close inside over the close before). THE LENS (the
    conservation picture): "raw" measures against the numeraire (dollars), "world" against the root's composite,
    "parent" against the parent's - (1+r)/(1+ref)-1, the chart's ÷ form. The root's reference is the numeraire in every lens (raw at
    the root, relative within: the tree's own law), a "+" union's parent is its parts' parent, and a reference without a value leaves
    the node without one."""
    if lens not in LENSES:
        raise ValueError(f"unknown colour lens {lens!r}")
    am, bm, res = int(am), int(bm), res or S.res
    tree = world_tree(S)
    root_id = tree["root"]["id"]
    mem = {nid: whole for nid, (_own, whole) in held(S).items()}   # the names each circle holds at its moment (circle_names)
    par = _wt_parents(tree["root"]) if lens != "raw" else {}
    by_t = set(S.ids)
    memo = {}

    def raw(nid):
        if nid in memo:
            return memo[nid]
        names = []
        for part in nid.split("+"):                # composite ids ("a+b+BIL"): a zoom-out frontier object ABOVE a node's own children - the client cuts the served agg merge order and asks for the union of node ids + loose atoms
            names += mem.get(part) or ([part] if part in by_t else [])
        ids_ = [t for t in names if t in by_t]
        CL = S.measure(ids_, am, bm, res) if ids_ else None
        if len(ids_) >= 2:
            v = _composite_ret(CL)
        elif len(ids_) == 1 and CL is not None and CL.shape[0] == 1 and CL.shape[1] >= 2:   # a name absent from the measure stretch (not a member over it) has no value
            c0, c1 = CL[0, 0], CL[0, -1]
            v = float(c1 / c0 - 1.0) if (np.isfinite(c1) and c0 > 0) else None
        else:
            v = None
        memo[nid] = v
        return v

    def ref(nid):
        if lens == "raw" or nid == root_id:
            return None
        if lens == "world":
            return root_id
        return par.get(nid.split("+")[0])

    out = {}
    for nid in ids:
        v, r = raw(nid), ref(nid)
        if r is None:
            out[nid] = v
            continue
        vr = raw(r)
        out[nid] = ((1.0 + v) / (1.0 + vr) - 1.0) if (v is not None and vr is not None and vr > -1.0) else None
    return out


def struct_of(q):
    """A STRUCTURE FROM ITS LINE ({"set", "floor", "res", "win", "b"}): the one way a structure named as data is built - the walker's own and its helpers'."""
    return Struct(q["set"], q["floor"], q["res"], q["win"], int(q["b"]))


def make_trees(lines, out):
    """THE TREE'S OWN MAKING, ONE STRUCTURE A LINE (a walker's helper, lineage.Ahead): each line names a structure - {"set", "floor", "res",
    "win", "b"}, and whether its walker may ask for what is not held ("asks", asking) - whose tree is made and kept (world_tree, by its structure's key) and said back on its own line, "TREE " and the moment with
    its key or its refusal. Nothing is named, matched or written beside the tree: the walker alone does that, in its order. Ends when the
    walker's pipe closes (the walker gone, its helpers go)."""
    for line in lines:
        q = json.loads(line)
        try:
            with asking.within(q["asks"]):
                said = {"b": q["b"], "key": world_tree(struct_of(q))["key"]}
        except ValueError as e:
            said = {"b": q["b"], "refused": str(e)}
        out.write("TREE " + json.dumps(said) + "\n")
        out.flush()


if __name__ == "__main__":
    import sys
    if "--make-trees" in sys.argv:                   # A WALKER'S HELPER: the library's own module makes the trees (never this file as __main__)
        import comove as _self
        _self.make_trees(sys.stdin, sys.stdout)
        sys.exit(0)
    if "--carry-memory" in sys.argv:                  # THE ONE FILL: python comove.py --carry-memory <the code identity the answering version's trees carry>, over every kept root of the machine
        import paths as _paths
        carry_memory([Path(r) / CACHE_DIR.name for r in _paths.KEPT_ROOTS], sys.argv[sys.argv.index("--carry-memory") + 1])
        sys.exit(0)
    if "--time" in sys.argv:                         # real-data timings: the tree over the last 126/504 sessions, the two lenses on MSFT
        U = E.universe(); N = len(U["dates"])
        for w in (126, 504):
            t0 = time.time(); s = world_tree(Struct(U["kind"], U["floor"], dq.SIZE, w, int(dq._load()["matrix"]["ends"][-1]))); print(f"world_tree({N - w},{N - 1}): N={s['N']} root masses={len(s['root'].get('children', []))} {time.time() - t0:.2f}s (compute {s['ms']}ms)")
        for k in OWN_KINDS:
            t0 = time.time(); r = own_series("MSFT", k, dq.SIZE); print(f"MSFT {k}: first={r.get('first')} betas={r.get('betas')} none={r.get('none')} {time.time() - t0:.2f}s")
            t0 = time.time(); rows = _c.candles("MSFT", "1W", own=k); print(f"  candles(MSFT, 1W, own={k}): {len(rows)} rows (memo hit) {time.time() - t0:.2f}s · last v={rows[-1]['v'] if rows else None}")
        sys.exit(0)
    sys.exit(0 if _selftest() else 1)
