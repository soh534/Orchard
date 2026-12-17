"""Server-side DERIVATIONS - THE MEASURES OVER A STRETCH (the world program's step 2, 2026-10-13).

A measure is A FUNCTION OVER THE CANDLES OF A SET AT A SIZE INSIDE A STRETCH OF MOMENTS [a, b), as of b - computed on the world
matrix (world.matrix: the set's names x the slots of the one cut, every cell the one accessor's), the same function at every candle
size: a return is the last close inside the stretch over the close of the candle before it; a dollar volume the sum over the candles
inside; a beta the slope of the name's candle returns on SPY's over them. A window a person picks is the calendar's own unit counted
back from b (the server lays it by the one cut: /derive takes the moments); a window a definition fixes - the vol regime's 21 and 252
trading days, 12-1 momentum's months, leader age's blocks of 21 trading days, the crowd's look-back - is laid by the cut in that unit
from b and read over whatever candles the matrix holds. A measure declares how far before a it reads (REACH); the matrix is built over
that reach, so nothing is cut short. Every derived quantity is computed HERE, cached and versioned to the world; the browser renders.
"""

import math

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
import indicators as _ind
import lines as _sl
import world as _world
from memo import Memo

_cache = Memo(256)   # (name, kind, floor, res, a, b, ...) -> {id: value|None} (memo.py: the request threads share it, bounded)

# Server-reported COMPUTE PROGRESS. A slow derivation writes (done, total) here keyed by a client-
# supplied job id as it loops; the concurrent /progress endpoint (serve.py, ThreadingHTTPServer) serves
# it so the browser fills a REAL progress bar — never a faked fraction — while a cold compute runs.
# Cleared when the compute finishes. Single-key dict writes are safe enough under CPython threading.
_PROGRESS = {}
class JobCancelled(BaseException):
    """Raised INSIDE a computation when its job was cancelled (a newer client state superseded it). Carries the moment the cancel was
    received (`at`): the aborted reply says how long after it the computation stopped (after_ms) - THE CONTRACT'S NUMBER, the server's
    own, never inflated by the page's connections. A BaseException, not an Exception:
    no handler's `except Exception` on the way out may swallow it - the cancellation reaches the request's one catch (serve._get).
    Every slow loop already reports through _prog, so the check lives there ONCE and every
    progress-reporting computation becomes cancellable for free — no per-loop plumbing."""

    def __init__(self, job, at=None):
        super().__init__(job)
        self.job, self.at = job, at

    def after_ms(self):
        """Milliseconds from the cancel's arrival to now - the server's own measure of how long a computation took to stop."""
        return None if self.at is None else int(round((_time.time() - self.at) * 1000))


def cancel_job(job):
    if job:
        now = _time.time()
        for j, t in list(_CANCELLED.items()):      # hygiene on every cancel: entries whose job never showed up expire (a cancel racing a compute that already finished, or a client gone away) — the set must never hold grudges against reused ids
            if now - t > 60:
                _CANCELLED.pop(j, None)
        _CANCELLED[job] = now
        _PROGRESS.pop(job, None)
        _PACE.pop(job, None)


_CANCELLED = {}                                    # job -> cancel time (TTL 60s, purged in cancel_job)
import time as _time


def _prog(job, done, total):
    if job:
        if job in _CANCELLED:
            raise JobCancelled(job, _CANCELLED.get(job))   # carries its moment; a cancel stands until its ask ends (_progdone): a pool's thread that sees it first does not take it from the ask (2026-11-04: a cancel seen first by a helper left the ask working 290 s)
        _PROGRESS[job] = (int(done), int(total), None)
        paced(job, done, total)


def note(job, done, total, at=None):
    """Progress that stops nothing (2026-10-11): a computation shared by several jobs - a strategy's run - reports to the job that
    asked, which may have gone; `at` the moment it has reached (nanoseconds)."""
    if job:
        _PROGRESS[job] = (int(done), int(total), at)
        paced(job, done, total)


def current():
    """The job bound to this thread (bind), or None."""
    return getattr(_TL, "job", None)


def _progdone(job):
    if job:
        _PROGRESS.pop(job, None)
        _PACE.pop(job, None)
        _CANCELLED.pop(job, None)                  # a job that finished before its cancel landed must not poison a reused id
    if getattr(_TL, "job", None) == job:
        _TL.job = None


import threading as _threading
_TL = _threading.local()                           # THE ROUTE'S JOB, BOUND TO ITS THREAD (2026-09-26): bind(job) at the route, tick(done, total) anywhere below it -
                                                   # an indicator walk, a stop walk, the backtest's day loop - reports and is cancellable with no plumbing through the calls


def waits_into(d):
    """THE ASK'S WAITS, BY NAME (2026-11-04, the machine's map): what this thread's ask waited for from here on, added into `d`; None: nothing kept."""
    _TL.waits = d


RUN_MADE = "the engine's run being made"          # an ask waiting on the making of the run it needs (strategy._shared_run)
RUN_TURN = "a turn among the strategies being made"   # ... while that making waits for its turn among the makings on the machine (strategy._turn: "waiting for N strategies being made before it")
RUN_ELSEWHERE = "a run another ask is making"     # a kept run another ask makes (kept.go)
BOOK_ELSEWHERE = "a book another ask is making"   # a book another ask makes (strategy.book_fills)
MAKING_WAITS = (RUN_MADE, RUN_TURN, RUN_ELSEWHERE, BOOK_ELSEWHERE)   # THE WAITS THAT ARE A RUN BEING MADE, named once - the engine writes these names and no others: the ask's waits under them are the making of what the ask needs, which the server says at the pane (get_progress) and does not count against the standard (serve.py)


def waited(name, seconds):
    d = getattr(_TL, "waits", None)
    if d is not None and seconds >= 0.001:
        d[name] = d.get(name, 0.0) + seconds


class waiting:
    """A WAIT ON ANOTHER'S WORK, BY NAME (2026-11-04, another machine's; a kept build another thread or process is making, kept.one): in the ask's log line under `name`, and what its pane says meanwhile (`said`, beside its count: get_progress), never a frozen count alone."""

    def __init__(self, name, said):
        self.name, self.said = name, said

    def __enter__(self):
        self.job, self.t0 = current(), _time.perf_counter()
        if self.job:
            _SAID[self.job] = self.said
        return self

    def __exit__(self, *a):
        if self.job:
            _SAID.pop(self.job, None)
        waited(self.name, _time.perf_counter() - self.t0)


_SAID = {}                                         # job -> what it waits on, in a pane's words


import fileio as _fileio
_fileio.WAITED = waited
_fileio.WIRE = waiting


class named:
    """A lock an ask may wait long for, its wait under a name in the ask's log line and cancellable (a cancelled ask stops waiting at once)."""

    def __init__(self, lock, name):
        self.lock, self.name = lock, name

    def __enter__(self):
        t0 = _time.perf_counter()
        try:
            while not self.lock.acquire(timeout=0.2):
                check()
        finally:
            waited(self.name, _time.perf_counter() - t0)
        return self

    def __exit__(self, *a):
        self.lock.release()


class one_build:
    """ONE BUILD PER KEY PER PROCESS, its wait cancellable (2026-09-06 in the co-move module; one definition since 2026-10-31 for the measures,
    the trees, the chain aliases and the groupings' tables): the key's lock, taken with the asking job's cancel checked while it waits (a
    waiter whose ask was cancelled stops at once - the build goes on for whoever asked it), its entry gone once nobody holds or waits for
    it. A caller reads its cache, takes this, reads again, and builds only when still missing."""
    _guard = _threading.Lock()
    _locks = {}                                         # key -> [its lock, how many hold or wait for it]

    def __init__(self, key):
        self.key = key
        self.ent = None

    def __enter__(self):
        with one_build._guard:
            ent = one_build._locks.setdefault(self.key, [_threading.Lock(), 0])
            ent[1] += 1
        self.ent = ent
        t0 = _time.perf_counter()
        try:
            while not ent[0].acquire(timeout=0.2):
                check()
        except BaseException:
            self._leave()
            raise
        finally:
            waited(self.key[0] if isinstance(self.key, tuple) else self.key, _time.perf_counter() - t0)
        return self

    def __exit__(self, *a):
        self.ent[0].release()
        self._leave()
        return False

    def _leave(self):
        with one_build._guard:
            self.ent[1] -= 1
            if self.ent[1] == 0 and one_build._locks.get(self.key) is self.ent:
                del one_build._locks[self.key]


def bind(job):
    _TL.job = job
    _TL.counted = False


def count(done, total):
    """THE LONG LOOP'S OWN COUNT (2026-11-03: 677/678 -> 646/818 -> 53/678: each instrument's nested pass wrote over the run's number): the outer loop owns the job's
    number once it counts; a tick below it still stops on a cancel and leaves the number alone."""
    _TL.counted = True
    _prog(getattr(_TL, "job", None), done, total)


def counting():
    """Does a long loop on this thread own the job's number (count)? A wait below it says nothing over that number."""
    return getattr(_TL, "counted", False)


def tick(done, total):
    """A checkpoint inside any long loop: progress for the bar, and the raise when the bound job was cancelled. Nothing bound = nothing. Under a loop that counts (count) the number stays that loop's."""
    if getattr(_TL, "counted", False):
        check()
        return
    _prog(getattr(_TL, "job", None), done, total)


def check():
    """A checkpoint that reports no progress (a loop whose count means nothing to a bar): the raise alone when the bound job was cancelled."""
    job = getattr(_TL, "job", None)
    if job and job in _CANCELLED:
        raise JobCancelled(job, _CANCELLED.get(job))


def cancelled_at(job):
    """When this process took the job's cancel (epoch seconds), or None: the moment its asker stopped waiting."""
    return _CANCELLED.get(job) if job else None


def is_cancelled(job):
    """Whether a job was cancelled - asked without consuming the cancellation (a run shared by several asks reads every waiter's)."""
    return bool(job) and job in _CANCELLED


_PACE = {}                                         # a making's first reading of its current count: key -> (monotonic seconds, done, total)


def paced(key, done, total, now=None):
    """THE TIME LEFT IS THE SERVER'S, AT THE PACE MEASURED: a making's count read again -> the seconds left at the pace it kept since its
    first reading of this total, or None while no step has been seen (a new total is a new stretch of work, measured afresh)."""
    now = _time.monotonic() if now is None else now
    done, total = int(done), int(total)
    p = _PACE.get(key)
    if p is None or p[2] != total or done < p[1]:
        _PACE[key] = (now, done, total)
        return None
    if done <= p[1] or now <= p[0]:
        return None
    return max(0.0, (total - done) * (now - p[0]) / (done - p[1]))


def get_progress(job):
    """A JOB'S WAIT AS ITS PANE DRAWS IT: how far (done of total), the moment a run has reached (at), what it waits on (said) and the
    seconds left at the pace measured (left; None until a step is seen) - the page computes none of them."""
    p = _PROGRESS.get(job)
    return {"done": p[0], "total": p[1], "at": None if p[2] is None else p[2] // 1_000_000, "said": _SAID.get(job), "left": paced(job, p[0], p[1])} if p else None   # at: epoch ms, the browser's clock


# ---------------------------------------------------------------- the stretch, the reach, the context -----------------------------
def _cal():
    return XT.Calendar.xnys()


def _units_back(cal, b, n, unit, parts):
    """The start of the window of n whole units of `unit` ending by b, laid by the one cut."""
    return XT.back(cal, int(b), n, unit, parts)


def _whole_start(ds):
    """Where every series begins: the kept matrix's first slot (a measure reading its whole history - an EMA ladder, an effort
    series - reads from here)."""
    return int(ds["matrix"]["starts"][0])


def _size(s):
    """A size string ('6M', '21D', '1W') -> (n, '1<unit>'): how many of the calendar's unit; refused naming it when it is no size."""
    n, _unit = XT.size_of(s)
    return n, "1" + s[len(str(n)):]


def _reach_one(cal, a, b, res, parts, cw):
    return XT.back(cal, int(a), 1, res, parts)                         # the candle before the window: a base close, the first return


def _reach_asof(cal, a, b, res, parts, cw):
    return int(a)                                                      # the window's own candles alone


def _reach_units(n, unit="1D"):
    """n units of `unit` before b, and the candle before that."""
    return lambda cal, a, b, res, parts, cw: XT.back(cal, XT.back(cal, int(b), n, unit, parts), 1, res, parts)


def _reach_crowd(cal, a, b, res, parts, cw):
    """The crowd's look-back `cw` = (a count of candles, their size - absent, the measure's) counted back from the start of the last candle,
    and the candle before it."""
    n, unit = cw if cw else (CROWD_WINDOW, res)
    unit = unit or res
    last = XT.back(cal, int(b), 1, res, parts)                         # the last candle's start
    return XT.back(cal, XT.back(cal, last, int(n), unit, parts), 1, res, parts)


CROWD_WINDOW = 126                                                     # the crowd window's default - 126 candles of the measure's size (no fixed crowd definition - the dropdown's default alone)

REACH = {                                                              # how far before `a` a measure reads (None: from the series' first candle)
    "rsrsp": _reach_one, "rsdown": _reach_one, "rsup": _reach_one, "beta": _reach_one, "ownvol": _reach_one,
    "pocdist": _reach_one, "pocpct": _reach_asof,
    "marketcap": _reach_asof, "price": _reach_asof, "pe": _reach_asof,
    "cluster": _reach_one,                                                 # the clustering's returns: each candle over the one before
    "leadage": _reach_units(24 * 21),
    "rscrowd": _reach_crowd, "dvspike": None, "align": None, "alignvel": None, "alignacc": None,
    "rankrows": None, "marketrows": _reach_one, "offexrows": _reach_one,
}


class _Ctx:
    """What a measure may read beside the matrix: the calendar, the stretch, the size and parts, the benchmarks (raw closes over the
    same slots, never masked - a name is measured AGAINST the whole index series)."""

    def __init__(self, cal, kind, floor, res, parts, a, b, M, cw=None, cwres=None, *, ds):
        self.cal, self.kind, self.floor, self.res, self.parts, self.a, self.b, self.M, self.cw, self.cwres = cal, kind, floor, res, parts, int(a), int(b), M, cw, cwres
        self.ds = ds                                              # THE WORLD the measures read (2026-10-26): handed in by the entry that owns the moment; a rig's hand context passes None and reads no world

    def bench(self, ticker, j0, j1):
        """The benchmark's closes over the matrix's slots [j0, j1), or None when the world has no such security."""
        sid = dq.holder_of(ticker, self.ds)
        if sid is None:
            return None
        B = _world.matrix(self.ds, "full", 0.0, self.res, self.M.a, self.M.b, self.parts, ids=[sid])
        if not B.ids:
            return None
        return B.vals("c", j0, j1, masked=False)[0]


def _at_end(M, j1):
    """Each name's reason at the window's last candle, or None where it has a close there: not in the set on it, or no candle on it."""
    c = M.col("c", j1 - 1, masked=False)
    mem = np.asarray(M.member, dtype=bool)[:, j1 - 1]
    return [_facts().NOT_IN_SET if not mem[i] else _facts().NO_CANDLE if not np.isfinite(c[i]) else None for i in range(M.n)]


def _facts():
    import facts
    return facts


def _named(ids, v, why):
    """A per-name measure's values (NaN unknown) and its reasons (aligned to the names) as a reading's two maps."""
    return {t: (None if np.isnan(v[i]) else float(v[i])) for i, t in enumerate(ids)}, {t: why[i] for i, t in enumerate(ids) if why[i] is not None}


def _no_return(c):
    """Why a window's endpoints give a name no return: its close at the end, else a close before the window."""
    return _facts().NO_CANDLE if not np.isfinite(c[-1]) else "no close before the window"


def _rets(M, j0, j1, X):
    """Consecutive-candle returns over the slots [j0, j1) - each candle's close over the close before it (NaN unless both exist and the
    base is positive) - for every name, and SPY's over the same slots (None without SPY)."""
    c = M.vals("c", j0 - 1, j1)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where(np.isfinite(c[:, 1:]) & (c[:, :-1] > 0), c[:, 1:] / c[:, :-1] - 1.0, np.nan)
    spy = X.bench("SPY", j0 - 1, j1)
    if spy is None:
        return r, None
    with np.errstate(invalid="ignore", divide="ignore"):
        sr = np.where(np.isfinite(spy[1:]) & (spy[:-1] > 0), spy[1:] / spy[:-1] - 1.0, np.nan)
    return r, sr


def _endpoints(c):
    """The window return from a closes block whose first column is the candle before the window: last / first - 1 where the last
    exists and the first is positive (no gap guard - the RS measures' reading)."""
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(np.isfinite(c[:, -1]) & (c[:, 0] > 0), c[:, -1] / c[:, 0] - 1.0, np.nan)


def _vwap(vw, v, what):
    """candles.vwap_of's rule over arrays (never the close standing in): a traded candle without a VWAP refuses the whole read, naming it."""
    bad = np.isfinite(v) & (v > 0) & ~np.isfinite(vw)
    if bad.any():
        _c.vwap_of(float("nan"), 1.0, what)
    return vw


# ---------------------------------------------------------------- the per-name measures: fn(M, j0, j1, X) -> value per name ----------
def _m_price(M, j0, j1, X):
    return M.col("c", j1 - 1), _at_end(M, j1)


def _m_marketcap(M, j0, j1, X):
    """shares x the last close; a sibling CLASS of a multi-class issuer carries nothing on a trading day its PRIMARY listing trades (one
    tile per company), and carries the company's cap itself when the primary is not in this view that day (compute's second pass)."""
    ds = X.ds
    px = M.col("c", j1 - 1)
    k = int(M.kept[j1 - 1]) if 0 <= j1 - 1 < M.m else None
    out, why = np.full(M.n, np.nan), _at_end(M, j1)
    for i, t in enumerate(M.ids):
        if why[i] is not None:
            continue
        m = ds["by_t"][t]
        sh = m.get("shares")
        if not sh:                                                     # UNKNOWN share count (a delisted name, no reference record) -> unknown, never a real 0.0
            why[i] = "no share count on record"
            continue
        ip = m.get("issuer_primary")
        if ip and ip != t and k is not None:
            pm = ds["by_t"].get(ip)
            if pm is not None and dq.value(ds, pm, "px", k) is not None:   # the primary's RAW close on the trading day exists (membership does not matter: the question is whether it trades)
                why[i] = "a class of %s, whose listing carries the company's value" % (pm.get("label") or ip)
                continue
        out[i] = float(sh * px[i])
    return out, why


def _m_rsrsp(M, j0, j1, X):
    """RS vs RSP: (1 + the name's window return) / (1 + RSP's) - 1, endpoints only."""
    rsp = X.bench("RSP", j0 - 1, j1)
    if rsp is None:
        return np.full(M.n, np.nan), ["RSP has no candles here"] * M.n
    c = M.vals("c", j0 - 1, j1)
    rs = _endpoints(c)
    rb = _endpoints(rsp[None, :])[0]
    if not np.isfinite(rb) or rb <= -1:
        return np.full(M.n, np.nan), ["RSP has no return over the window"] * M.n
    return (1.0 + rs) / (1.0 + rb) - 1.0, [_no_return(c[i]) if np.isnan(rs[i]) else None for i in range(M.n)]


def _m_excess(M, j0, j1, X, down):
    """Mean EXCESS return (the name's candle return minus SPY's) over the window's SPY-down candles (SPY's return <= -0.5%) or SPY-up
    ones (>= +0.5%); unknown unless 3 such candles."""
    r, sr = _rets(M, j0, j1, X)
    if sr is None:
        return np.full(M.n, np.nan), ["SPY has no candles here"] * M.n
    pick = (sr <= -0.005) if down else (sr >= 0.005)
    ok = np.isfinite(r) & np.isfinite(sr)[None, :] & pick[None, :]
    n = ok.sum(axis=1)
    s = np.where(ok, r - sr[None, :], 0.0).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        v = np.where(n >= 3, s / np.maximum(n, 1), np.nan)
    return v, [None if n[i] >= 3 else "fewer than 3 candles where SPY %s 0.5 %% or more and it has a return of its own" % ("fell" if down else "rose") for i in range(M.n)]


def _m_rsdown(M, j0, j1, X):
    return _m_excess(M, j0, j1, X, True)


def _m_rsup(M, j0, j1, X):
    return _m_excess(M, j0, j1, X, False)


def _pairs(M, j0, j1, X):
    """The window's (SPY return, name return) pairs where both sides have consecutive closes - the one shared sample of beta and
    own-news vol: (sr, r, ok) with ok name x candle."""
    r, sr = _rets(M, j0, j1, X)
    if sr is None:
        return None, None, None
    ok = np.isfinite(r) & np.isfinite(sr)[None, :]
    return sr, r, ok


PAIRS_MIN = 10                                     # the slope's floor of return pairs (beta, own-news volatility): a name with fewer inside a window is unknown, never zero; a WINDOW with fewer returns than this can give no name a value and is refused by name (the rule raises where it lives)


def _window_pairs(M, j0, j1, X, what):
    """The returns a window of candles holds (its candles less one); fewer than PAIRS_MIN: the measure refuses the window, naming the counts."""
    n = max(0, j1 - j0 - 1)
    if n < PAIRS_MIN:
        raise ValueError("%s over %s .. %s of %s candles: %d returns inside the window, the slope needs %d - a longer window, or finer candles" % (what, XT.wall(X.a)[:16], XT.wall(X.b)[:16], XT.words(X.res), n, PAIRS_MIN))


def _m_beta(M, j0, j1, X):
    """Beta vs SPY over the window: the slope of the name's candle returns on SPY's (covariance / SPY's variance) over the pairs where both
    sides have consecutive closes; unknown unless PAIRS_MIN pairs (too gappy to regress = unknown, never zero)."""
    _window_pairs(M, j0, j1, X, "beta")
    sr, r, ok = _pairs(M, j0, j1, X)
    out = np.full(M.n, np.nan)
    if sr is None:
        return out, ["SPY has no candles here"] * M.n
    why = [None] * M.n
    for i in range(M.n):
        k = ok[i]
        if k.sum() < PAIRS_MIN:
            why[i] = "fewer than %d candle returns beside SPY's over the window" % PAIRS_MIN
            continue
        x, y = sr[k], r[i, k]
        vx = float(((x - x.mean()) ** 2).sum())
        if vx <= 0:
            why[i] = "SPY did not move over the window"
            continue
        out[i] = float(((x - x.mean()) * (y - y.mean())).sum() / vx)
    return out, why


def _m_ownvol(M, j0, j1, X):
    """OWN-NEWS volatility: the std of the beta-regression residuals over the window's pairs - the part of the name's movement not imported
    from the market; unknown unless 10 pairs."""
    _window_pairs(M, j0, j1, X, "own-news volatility")
    sr, r, ok = _pairs(M, j0, j1, X)
    out = np.full(M.n, np.nan)
    if sr is None:
        return out, ["SPY has no candles here"] * M.n
    why = [None] * M.n
    for i in range(M.n):
        k = ok[i]
        if k.sum() < PAIRS_MIN:
            why[i] = "fewer than %d candle returns beside SPY's over the window" % PAIRS_MIN
            continue
        x, y = sr[k], r[i, k]
        vx = float(((x - x.mean()) ** 2).mean())
        vy = float(((y - y.mean()) ** 2).mean())
        if vx <= 0:
            out[i] = float(np.sqrt(vy))                                 # SPY flat in the window: nothing imported - all own
            continue
        bt = float(((x - x.mean()) * (y - y.mean())).mean() / vx)
        out[i] = float(np.sqrt(max(0.0, vy - bt * bt * vx)))
    return out, why


_POC_BIN = np.log(1.025)
_POC_FEW = "fewer than 3 candles with volume and a VWAP over the window"


def _poc_node(v, vw):
    """The point of control per name: the window's volume-at-price profile from (vwap, $ volume) in 2.5% log bins, the heaviest bin's
    centre; NaN unless 3 profiled candles."""
    out = np.full(v.shape[0], np.nan)
    ok = np.isfinite(v) & np.isfinite(vw) & (v > 0) & (vw > 0)
    for i in range(v.shape[0]):
        k = ok[i]
        if k.sum() < 3:
            continue
        bins_ = np.floor(np.log(vw[i, k]) / _POC_BIN).astype(np.int64)
        w = v[i, k] * vw[i, k]
        acc = {}
        for bb, ww in zip(bins_.tolist(), w.tolist()):
            acc[bb] = acc.get(bb, 0.0) + ww
        out[i] = float(np.exp((max(acc.items(), key=lambda kv: kv[1])[0] + 0.5) * _POC_BIN))
    return out


def _m_pocdist(M, j0, j1, X):
    """Distance from the point of control in the name's own candle-return vols: log(close / node) / std of the window's candle returns;
    unknown unless 3 profiled candles, 3 returns and a positive vol (a short window serves its coarse answer)."""
    px = M.col("c", j1 - 1)
    node = _poc_node(M.vals("v", j0, j1), M.vals("vw", j0, j1))
    r, _ = _rets(M, j0, j1, X)
    out, why = np.full(M.n, np.nan), _at_end(M, j1)
    for i in range(M.n):
        if why[i] is not None:
            continue
        if not px[i] > 0:
            why[i] = "a close of zero or less"
            continue
        if not np.isfinite(node[i]):
            why[i] = _POC_FEW
            continue
        rr = r[i][np.isfinite(r[i])]
        if len(rr) < 3:
            why[i] = "fewer than 3 candle returns over the window"
            continue
        sd = float(np.std(rr))
        if sd <= 0:
            why[i] = "its close did not move over the window"
            continue
        out[i] = float(np.log(px[i] / node[i]) / sd)
    return out, why


def _m_pocpct(M, j0, j1, X):
    """Distance from the point of control in raw log points (no vol divisor)."""
    px = M.col("c", j1 - 1)
    node = _poc_node(M.vals("v", j0, j1), M.vals("vw", j0, j1))
    ok = np.isfinite(px) & (px > 0) & np.isfinite(node)
    with np.errstate(invalid="ignore", divide="ignore"):
        v = np.where(ok, np.log(np.where(ok, px / np.where(ok, node, 1.0), 1.0)), np.nan)
    end = _at_end(M, j1)
    return v, [end[i] if end[i] is not None else "a close of zero or less" if not px[i] > 0 else _POC_FEW if not np.isfinite(node[i]) else None for i in range(M.n)]


def _effort_rows(arr, j0=0):
    """Each candle from the slot j0 on: its value / the median of the prior <= 20 existing candles (needs 8 prior) - the chart's effort
    tint, name x candle; NaN where unknown and before j0 (2026-11-04: a window's surge counted every candle of the name's whole history, 6
    of the List's 8 seconds at each moment, and read 21 of them). The median is the upper middle of the sorted prior values (the browser's
    a[len>>1])."""
    n, L = arr.shape
    out = np.full((n, L), np.nan)
    for i in range(n):
        check()
        idx = np.flatnonzero(np.isfinite(arr[i]))
        x = arr[i, idx]
        for p in range(max(8, int(np.searchsorted(idx, j0))), len(x)):
            buf = x[max(0, p - 20):p]
            med = float(np.sort(buf)[len(buf) // 2])
            if med > 0:
                out[i, idx[p]] = x[p] / med
    return out


def _dollar_series(M, j0, j1):
    """Dollar volume per candle ($ millions): volume x (vwap, else the close, else 0); NaN where the volume is missing."""
    v, vw, c = M.vals("v", j0, j1), M.vals("vw", j0, j1), M.vals("c", j0, j1)
    mult = np.where(np.isfinite(vw), vw, np.where(np.isfinite(c), c, 0.0))
    return np.where(np.isfinite(v), v * mult / 1e6, np.nan)


def _peaks(eff, j0, j1):
    """The loudest candle of [j0, j1) on the effort scale per name: (ratio, slot index), NaN / -1 where none; ties go to the earliest."""
    win = eff[:, j0:j1]
    n = win.shape[0]
    if win.shape[1] == 0:
        return np.full(n, np.nan), np.full(n, -1, dtype=np.int64)
    has = np.isfinite(win).any(axis=1)
    arg = np.argmax(np.where(np.isfinite(win), win, -np.inf), axis=1)
    pk = np.where(has, win[np.arange(n), arg], np.nan)
    return pk, np.where(has, arg + j0, -1)


def _m_dvspike(M, j0, j1, X):
    """The window's loudest single candle's DOLLAR volume vs the name's own prior-20-candle median (the List's surge, one definition)."""
    pk, _at = _peaks(_effort_rows(_dollar_series(M, 0, j1), j0), j0, j1)
    return pk, [None if np.isfinite(pk[i]) else "no candle in the window with 8 traded candles before it to measure its dollar volume against" for i in range(M.n)]


_METRICS = {                                                           # per-name: fn(M, j0, j1, X) -> (value per name, NaN unknown; the reason per name, None where it has a value)
    "dvspike": _m_dvspike,
    "marketcap": _m_marketcap,
    "price": _m_price,
    "rsdown": _m_rsdown,
    "rsup": _m_rsup,
    "beta": _m_beta,
    "ownvol": _m_ownvol,
    "pocdist": _m_pocdist,
    "pocpct": _m_pocpct,
    "rsrsp": _m_rsrsp,
}                                                                      # NOT here: "cmw" (co-move weight) — the ego frame's per-member share (ego_neighbors -> list[].c, served by /ego)


# ---------------------------------------------------------------- the whole-set measures: fn(M, j0, j1, X, job) -> {id: value} -------
def _pe(M, j0, j1, X, job=None):
    """P/E: the last close / TTM eps (eps > 0, a close present); colour = log2(pe / the sector's median P/E) - a sector's median needs 5
    positive-P/E members (close > 0), the upper middle of the sorted list. ({id: {"v", "c"} or None where undefined}, the reasons)."""
    ds = X.ds
    px = M.col("c", j1 - 1)
    by_sector = {}
    rows = []
    for i, t in enumerate(M.ids):
        m = ds["by_t"][t]
        eps = m.get("eps")
        rows.append((m, eps, px[i]))
        if eps is not None and eps > 0 and np.isfinite(px[i]) and px[i] > 0:
            by_sector.setdefault(m["sector"], []).append(px[i] / eps)
    med = {}
    for sec, arr in by_sector.items():
        if len(arr) >= 5:
            srt = sorted(arr)
            med[sec] = srt[len(srt) // 2]
    out, why = {}, {}
    end = _at_end(M, j1)
    for i, (m, eps, pxi) in enumerate(rows):
        if end[i] is not None:
            out[m["t"]], why[m["t"]] = None, end[i]
        elif eps is not None and eps > 0:
            v = float(pxi / eps)
            sm = med.get(m["sector"])
            out[m["t"]] = {"v": v, "c": math.log2(v / sm)} if (sm is not None and sm > 0) else {"v": v, "c": None, "cwhy": "fewer than 5 names of its sector have a positive P/E"}   # the colour's own reason beside its P/E
        else:
            out[m["t"]], why[m["t"]] = None, "no positive earnings on record"
    return out, why


_PAIR_CUT, _CLU_MIN_OVERLAP, _LENS_MIN_PEERS = 0.38, 30, 3


def _ego(M, j1, X, look):
    """The crowd / correlation CORE shared by rscrowd and ego_neighbors: the names' candle returns over the crowd window - `look` (a
    size: n units) counted back from the start of the last candle inside the stretch, so the crowd is defined before the candle being
    judged - their validity, and the per-candle sum / count over all names (the leave-self-out market). None when the window has no
    candle before it. THE CROWD WINDOW HAS ITS OWN CANDLE SIZE (X.cwres: every window has one): the crowd is then
    read over a matrix of that size and its rows aligned to M's names (a name without candles there has no returns)."""
    size = X.cwres or M.size
    if size != M.size:
        a0 = _reach_crowd(X.cal, X.b, X.b, size, X.parts, look)
        C = _world.matrix(X.ds, X.kind, X.floor, size, a0, X.b, X.parts)
        eg = _ego(C, C.slots(a0, X.b)[1], _Ctx(X.cal, X.kind, X.floor, size, X.parts, a0, X.b, C, look, ds=X.ds), look)
        if eg is None:
            return None
        idx = np.array([C.row.get(t, -1) for t in M.ids], dtype=np.int64)
        R = np.full((M.n, eg["R"].shape[1]), np.nan)
        has = idx >= 0
        R[has] = eg["R"][idx[has]]
        validR = ~np.isnan(R)
        return {"R": R, "validR": validR, "S": eg["S"], "Cnt": eg["Cnt"], "hi": eg["hi"], "lo": eg["lo"], "over": C}   # S / Cnt: the leave-self-out market over the crowd matrix's own names
    last = int(M.starts[j1 - 1]) if 0 < j1 <= M.m else X.b
    lo = M.slots(XT.back(X.cal, last, int(look or CROWD_WINDOW), M.size, X.parts), last)[0]   # the crowd window: a count of candles of the matrix's size back from the last candle's start
    hi = j1 - 2
    if lo < 1 or hi < lo:
        return None
    PX = M.vals("c", lo - 1, hi + 1)
    p0, p1 = PX[:, :-1], PX[:, 1:]
    with np.errstate(invalid="ignore", divide="ignore"):
        R = np.where((p0 > 0) & (p1 > 0), p1 / np.where(p0 > 0, p0, 1.0) - 1.0, np.nan)
    validR = ~np.isnan(R)
    return {"R": R, "validR": validR, "S": np.where(validR, R, 0.0).sum(axis=0), "Cnt": validR.sum(axis=0), "hi": hi, "lo": lo}


def _focal_corr(eg, ti):
    """Correlation of focal ti's market-residualized (leave-self-out) returns vs every candidate over the crowd window; also the per-pair
    overlap count n. corr[ti] is self (ignore)."""
    R, validR, S, Cnt = eg["R"], eg["validR"], eg["S"], eg["Cnt"]
    den = Cnt - validR[ti].astype(np.int64)
    with np.errstate(invalid="ignore"):
        mkt = np.where(den > 0, (S - np.where(validR[ti], R[ti], 0.0)) / np.where(den > 0, den, 1), 0.0)
    rself = np.where(validR[ti], R[ti] - mkt, np.nan)
    Y = np.where(validR, R - mkt[None, :], np.nan)
    ov = (~np.isnan(rself))[None, :] & (~np.isnan(Y))
    n = ov.sum(axis=1).astype(np.float64)
    x = np.where(ov, rself[None, :], 0.0)
    y = np.where(ov, Y, 0.0)
    sx, sy = x.sum(axis=1), y.sum(axis=1)
    sxx, syy, sxy = (x * x).sum(axis=1), (y * y).sum(axis=1), (x * y).sum(axis=1)
    cov, vx, vy = n * sxy - sx * sy, n * sxx - sx * sx, n * syy - sy * sy
    with np.errstate(invalid="ignore", divide="ignore"):
        corr = np.where((vx > 1e-18) & (vy > 1e-18), cov / np.sqrt(np.where((vx > 1e-18) & (vy > 1e-18), vx * vy, 1.0)), 0.0)
    return corr, n


def ego_neighbors(kind, floor, ticker, res, b, look=None, eth="0", *, ds):
    """One focal name's neighbourhood as of b: peers with corr >= PAIR_CUT over >= CLU_MIN_OVERLAP shared candles of the crowd window
    (`look`, a size - the map's crowd window), sorted by corr desc. `at` / `lo`: the window's last candle's end and first candle's start
    (epoch ms)."""
    cal = _cal()
    parts, _pool = _c.parts_of_eth(eth)
    b = XT.by_now(b)                                                   # A MOMENT AFTER NOW IS NOW: the crowd window is laid back from what this instance can know, never from a moment past it
    a0 = _reach_crowd(cal, b, b, res, parts, (int(look), res) if look else None)
    M = _world.matrix(ds, kind, float(floor), res, a0, b, parts)
    j1 = M.slots(a0, b)[1]
    eg = _ego(M, j1, _Ctx(cal, kind, floor, res, parts, a0, b, M, look, ds=ds), look)
    if eg is None or ticker not in M.row:
        return {"focus": ticker, "list": []}
    idx = M.row[ticker]
    if not eg["validR"][idx].any():
        return {"focus": ticker, "at": int(M.ends[eg["hi"]]) // 1_000_000, "list": []}
    corr, n = _focal_corr(eg, idx)
    out = [{"t": M.ids[k], "c": float(corr[k])}
           for k in range(M.n) if k != idx and n[k] >= _CLU_MIN_OVERLAP and corr[k] >= _PAIR_CUT]
    out.sort(key=lambda x: -x["c"])
    return {"focus": ticker, "at": int(M.ends[eg["hi"]]) // 1_000_000, "lo": int(M.starts[eg["lo"]]) // 1_000_000, "list": out}


def _rscrowd(M, j0, j1, X, job=None):
    """RS vs crowd: the crowd's window return is the corr-weighted mean of the focal's neighbours' window returns (endpoints);
    rscrowd = (1 + the name's) / (1 + the crowd's) - 1; unknown unless LENS_MIN_PEERS. `X.cw` = the crowd window (who the peers are)."""
    eg = _ego(M, j1, X, X.cw)
    out = {t: None for t in M.ids}
    if eg is None:
        return out, {t: "no crowd: the crowd window has no candle before the window" for t in M.ids}
    c = M.vals("c", j0 - 1, j1)
    rswin = _endpoints(c) if j1 - j0 >= 1 else np.full(M.n, np.nan)
    end = _at_end(M, j1)
    why = {}
    for ti in range(M.n):
        if (ti & 63) == 0:
            _prog(job, ti, M.n)
        t = M.ids[ti]
        if end[ti] is not None:                                        # a focal with no close at the cursor is skipped
            why[t] = end[ti]
            continue
        if not eg["validR"][ti].any():
            why[t] = "no crowd: no candle return over the crowd window"
            continue
        corr, n = _focal_corr(eg, ti)
        peers = (n >= _CLU_MIN_OVERLAP) & (corr >= _PAIR_CUT)
        peers[ti] = False
        pk = np.where(peers)[0]
        if pk.size < _LENS_MIN_PEERS:
            why[t] = "no crowd: fewer than %d names moved its way over the crowd window" % _LENS_MIN_PEERS
            continue
        pk = pk[np.argsort(-corr[pk])]
        sw = sr = 0.0
        for k in pk:
            r = rswin[k]
            if not np.isnan(r):
                sw += corr[k]
                sr += corr[k] * r
        if sw <= 0:
            why[t] = "no crowd: none of the %d names that moved its way has a return over the window" % int(pk.size)
            continue
        cr = sr / sw
        rt = rswin[ti]
        if np.isnan(rt):
            why[t] = _no_return(c[ti])
            continue
        if cr <= -1:
            why[t] = "its crowd lost everything over the window"
            continue
        out[t] = float((1 + rt) / (1 + cr) - 1.0)
    return out, why


_align_cache = {}
_ALIGN_STEP = 1                                                        # the slope / concavity scale: INSTANTANEOUS, candle over candle (a slope spans one candle, not five days)


def _align_matrix(X, wmax, job=None):
    """The whole [name, candle] spectrum-alignment matrix of the set over its whole history at the size, ladder max period wmax: the
    fraction of the ladder's C(n,2) EMA pairs with the faster STRICTLY above the slower (SMA seed over the first p candles, missing
    candles carry, NaN until EVERY EMA is seeded). Built once per (set, size, ladder, world) and cached - align and its slope /
    concavity readers share it. -> (the matrix of the whole history, al[name, candle])."""
    import indicators as I
    ds = X.ds
    key = (X.kind, float(X.floor), X.res, tuple(X.parts), wmax, ds["mtime"])
    if key not in _align_cache:
        W = _world.matrix(ds, X.kind, X.floor, X.res, _whole_start(ds), int(ds["matrix"]["ends"][-1]), X.parts)
        PX = W.vals("c", 0, W.m)
        N, T = PX.shape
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
        _align_cache.clear()                                           # one ladder matrix at a time; a new ladder / set / world replaces it
        _align_cache[key] = (W, al)
    return _align_cache[key]


def _align_col(W, v, j, few):
    """The ladder's reading at the candle j (-1: none before the moment): each name's value, or why it has none - `few` the words for a name
    whose EMAs are not all seeded there."""
    if j < 0:
        return {t: None for t in W.ids}, {t: "no candle before the moment" for t in W.ids}
    vals = {t: (None if np.isnan(v[k]) else float(v[k])) for k, t in enumerate(W.ids)}
    return vals, {t: few for t, x in vals.items() if x is None}


def _align(M, j0, j1, X, job=None):
    """Spectrum ALIGNMENT per name as of b (the LEVEL, 0..1); the ladder's max period = the window's count of candles."""
    import indicators as I
    W, al = _align_matrix(X, max(2, j1 - j0), job)
    j = W.before(X.b)
    return _align_col(W, al[:, j] if j >= 0 else None, j, "too few candles for the ladder: its longest EMA (%d) is not seeded" % max(I.spectrum_periods(max(2, j1 - j0))))


def _alignvel(M, j0, j1, X, job=None):
    """Alignment SLOPE as of b: the last candle's change of the level; unknown unless both points exist."""
    import indicators as I
    W, al = _align_matrix(X, max(2, j1 - j0), job)
    j, s = W.before(X.b), _ALIGN_STEP
    return _align_col(W, (al[:, j] - al[:, j - s]) if j >= s else np.full(W.n, np.nan), j,
                      "too few candles for the ladder: its longest EMA (%d) is not seeded at this candle or the one before" % max(I.spectrum_periods(max(2, j1 - j0))))


def _alignacc(M, j0, j1, X, job=None):
    """Alignment CONCAVITY as of b: the last change minus the one before; unknown unless all three points exist."""
    import indicators as I
    W, al = _align_matrix(X, max(2, j1 - j0), job)
    j, s = W.before(X.b), _ALIGN_STEP
    return _align_col(W, (al[:, j] - 2.0 * al[:, j - s] + al[:, j - 2 * s]) if j >= 2 * s else np.full(W.n, np.nan), j,
                      "too few candles for the ladder: its longest EMA (%d) is not seeded at this candle or the two before" % max(I.spectrum_periods(max(2, j1 - j0))))


def _leadage(M, j0, j1, X, job=None):
    """LEADER AGE: how many CONSECUTIVE trailing blocks of 21 trading days (newest first, ending at b) the name ranked in the TOP QUINTILE
    of the set by the block's return (the close at the block's end over the close at its start). 0 = not a leader now; unknown for a
    name with no return in the newest block (never 0); a missing endpoint ends the streak."""
    N = M.n
    ages = np.zeros(N, np.int64)
    alive = np.ones(N, bool)
    known = np.zeros(N, bool)
    for blk in range(24):                                              # cap at ~two years of streak
        e = X.b if blk == 0 else _units_back(X.cal, X.b, 21 * blk, "1D", X.parts)
        s = _units_back(X.cal, X.b, 21 * (blk + 1), "1D", X.parts)
        pe_, ps_ = M.col("c", M.before(e)), M.col("c", M.before(s))
        with np.errstate(invalid="ignore", divide="ignore"):
            r = np.where((ps_ > 0) & np.isfinite(pe_), pe_ / np.where(ps_ > 0, ps_, 1.0) - 1.0, np.nan)
        valid = ~np.isnan(r)
        if valid.sum() < 25:
            if blk == 0:
                return {t: None for t in M.ids}, {t: "fewer than 25 names have a return over the newest 21 trading days" for t in M.ids}
            break
        cut = np.nanpercentile(r[valid], 80)
        if blk == 0:
            known = valid
        top = valid & (r >= cut)
        ages[alive & top] += 1
        alive &= top
        if not alive.any():
            break
    return {t: (int(ages[k]) if known[k] else None) for k, t in enumerate(M.ids)}, {t: "no return over the newest 21 trading days" for k, t in enumerate(M.ids) if not known[k]}


def _composite(M, j0, j1, X, job=None):
    """THE LEDGER COMPOSITE: z(12-1 momentum) - z(the last 5 candles' return) - z(vol regime) - z(price vs the VWAP of 126 candles), cross-sectional z-scores clipped +-3; the two core terms
    required, the modifiers neutral (0) when unknown; empty under 25 names. ITS PARTS ARE THE LANGUAGE'S LINES (2026-11-04), one definition each, read at the cursor: a count of candles at the
    pane's size, as every line."""
    import facts as _f

    def col(spec):
        got = _f.at(spec, X.kind, X.res, X.b, X.parts)
        return np.array([np.nan if got["values"].get(t) is None else got["values"][t] for t in M.ids], dtype=np.float64), got["why"]
    (mom, why_m), (st, why_s), (vr, _w3), (vx, _w4) = col("$mom121"), col("ret:5"), col("$volregime"), col("$vwapdist:126")
    keep = np.isfinite(mom) & np.isfinite(st)
    if keep.sum() < 25:
        return {t: None for t in M.ids}, {t: "fewer than 25 names have both 12-1 momentum and a return over their last 5 candles" for t in M.ids}

    def z(arr):
        fin = np.isfinite(arr)
        mu = arr[fin].mean()
        sd = arr[fin].std()
        out = np.zeros(len(arr))
        if sd > 0:
            out[fin] = np.clip((arr[fin] - mu) / sd, -3.0, 3.0)
        return out

    score = z(mom[keep]) - z(st[keep]) - z(vr[keep]) - z(vx[keep])
    out = {t: None for t in M.ids}
    out.update({t: float(score[k]) for k, t in enumerate(np.array(M.ids, dtype=object)[keep])})
    why = {}
    for i, t in enumerate(M.ids):
        if not keep[i]:
            why[t] = ("no 12-1 momentum: " + why_m.get(t, "")) if not np.isfinite(mom[i]) else ("no return over its last 5 candles: " + why_s.get(t, ""))   # the core term's own reason, carried
    return out, why


MEASURE_LINES = {"return": "ret:{n}", "cmf": "cmf:{n}"}             # THE MAP'S MEASURES THAT ARE AN INDICATOR ITSELF, over the window's n candles: the same entry the menus offer (one entry, the indicator's), read through the language as a saved line is
_WHOLE = {                                                             # cross-sectional: fn(M, j0, j1, X, job) -> ({id: value or None}, {id: the reason it has none})
    "pe": _pe,
    "rscrowd": _rscrowd,
    "align": _align,
    "alignvel": _alignvel,
    "alignacc": _alignacc,
    "leadage": _leadage,
    "composite": _composite,
}


def _reach(name, cal, a, b, res, parts, cw, ds):
    r = REACH.get(name, _reach_one)
    return _whole_start(ds) if r is None else r(cal, int(a), int(b), res, parts, cw)


def compute(name, kind="sp500", floor=dq.FLOOR, res="1D", a=None, b=None, job=None, cw=None, eth="0", cwres=None, *, ds):
    """A named derivation for every name of the set over [a, b) (epoch ns) at the candle size `res`, cached + versioned to the world: a
    reading (facts.reading) - {"values": {id: value or None}, "why": {id: the reason it has none}}.
    `cw` = the crowd window (a size; rscrowd alone: who the peers are) and `cwres` its candle size; `eth` the parts of the trading day
    the candles lie in. `ds`: THE WORLD it is computed in (2026-10-26) - the world as it stands (dataset_query._load()) or as known at a
    moment (world_at) - handed in by the caller that owns the moment, never fetched here."""
    cal = _cal()
    a, b = int(a), int(b)
    parts, _pool = _c.parts_of_eth(eth)
    key = (_sl.stamp(name), kind, float(floor), res, a, b, (cw, cwres) if name == "rscrowd" else None, eth, ds["mtime"], _c.known_by(b))   # the reply the candles past the final moment were read from; a measure that is a saved line by what it reads now (lines.stamp)
    cw_ = (int(cw), cwres or res) if cw else None                 # the crowd window: a count of candles of its own size
    hit = _cache.get(key)
    if hit is not None:
        return hit
    with one_build(("measure",) + key):                              # ONE BUILD PER KEY (2026-10-31): a second ask of a cold measure waits for the first's
        hit = _cache.get(key)
        if hit is not None:
            return hit
        return _compute(name, kind, floor, res, a, b, job, cw, eth, cwres, ds, cal, parts, key, cw_)


def _compute(name, kind, floor, res, a, b, job, cw, eth, cwres, ds, cal, parts, key, cw_):
    """compute's work for a missing measure - under its key's one build only."""
    if _sl.holds(name) or name in MEASURE_LINES:                       # A MEASURE THAT IS A LINE OF THE LANGUAGE - a saved line (library/lines.py, 2026-11-04) or an indicator itself (MEASURE_LINES): over a window of n candles, its table over the set, the column at the cursor
        import facts as _f
        n = XT.count(cal, a, b, res, parts)
        if n < 1:
            raise ValueError("%s over %s .. %s of %s candles: no candle lies inside the window" % (name, XT.wall(a)[:16], XT.wall(b)[:16], XT.words(res)))
        return _cache.put(key, _f.at(_sl.over_window(name, n) if _sl.holds(name) else MEASURE_LINES[name].replace("{n}", str(n)), kind, res, b, parts))   # a reading: the values and the reasons (facts.reading)
    if name not in _WHOLE and name not in _METRICS:
        import facts as _f
        if _f.value_spec(name):                                        # A CUSTOM MEASURE: any value line of the language, its numbers inside it, at the cursor
            return _cache.put(key, _f.at(name, kind, res, b, parts))
        import breadth as _br
        if _br.is_spec(name):
            raise ValueError("breadth is one number for the whole universe: it would colour every name the same - colour by each name's own distance above its SMA instead, the share of green is the breadth")
    if name not in _WHOLE and name not in _METRICS:
        raise ValueError(f"unknown derivation {name!r}")
    try:
        M = _world.matrix(ds, kind, floor, res, _reach(name, cal, a, b, res, parts, cw_, ds), b, parts)
        j0, j1 = M.slots(a, b)
        if j1 <= j0:                                           # THE RULE WHERE IT LIVES (the layer that cannot honour an input raises, the message travels up untouched): a measure over a window no candle of its size lies inside has no value - said, never an empty answer
            raise ValueError("%s over %s .. %s of %s candles: no candle lies inside the window" % (name, XT.wall(a)[:16], XT.wall(b)[:16], XT.words(res)))
        X = _Ctx(cal, kind, floor, res, parts, a, b, M, cw, cwres, ds=ds)
        if name in _WHOLE:
            vals, why = _WHOLE[name](M, j0, j1, X, job)
        else:
            _prog(job, 0, M.n)
            v, why = _METRICS[name](M, j0, j1, X)
            if name == "marketcap":                                    # ONE tile per company WITHIN THIS VIEW: a sibling class whose primary listing is not in the view that day carries the company's cap itself
                px = M.col("c", j1 - 1)
                for i, t in enumerate(M.ids):
                    m = ds["by_t"][t]
                    ip = m.get("issuer_primary")
                    if ip and ip != t and np.isnan(v[i]) and (ip not in M.row or np.isnan(v[M.row[ip]])) and m.get("shares") and np.isfinite(px[i]):
                        v[i], why[i] = float(m["shares"] * px[i]), None
            vals, why = _named(M.ids, v, why)
        out = _facts().reading(vals, why)                                  # ONE SHAPE FOR EVERY READING: a name without a value carries its reason, made here with the value
    finally:
        _progdone(job)
    return _cache.put(key, out)


def bench_ret(ticker, res, a, b, eth="0", *, ds):
    """A benchmark's plain window return - the last close inside [a, b) over the close before a, minus one (the legend's "SPY +x%"
    beside the return measure); None without the security or a close."""
    cal = _cal()
    parts, _pool = _c.parts_of_eth(eth)
    sid = dq.holder_of(ticker, ds)
    if sid is None:
        return None
    a, b = int(a), int(b)
    B = _world.matrix(ds, "full", 0.0, res, _reach_one(cal, a, b, res, parts, None), b, parts, ids=[sid])
    if not B.ids:
        return None
    j0, j1 = B.slots(a, b)
    if j1 - j0 < 1:
        return None
    r = _endpoints(B.vals("c", j0 - 1, j1, masked=False))[0]
    return None if np.isnan(r) else float(r)


def drawdowns(thresh=0.10, *, ds):
    """SPY drawdown episodes (peak -> trough, where the decline reaches >= thresh) over SPY's whole history of 1-day candles - the
    timeline's bands. [{s, t, dep}] = the moment the peak's candle starts and the moment the trough's ends (epoch ms), the trough depth
    (negative, 3dp). `ds`: the world (handed in, 2026-10-26)."""
    key = ("drawdowns", float(thresh), ds["mtime"])
    hit = _cache.get(key)
    if hit is not None:
        return hit
    mx = ds["matrix"]
    sid = dq.holder_of("SPY", ds)
    eps = []
    if sid is not None:
        W = _world.matrix(ds, "full", 0.0, "1D", int(mx["starts"][0]), int(mx["ends"][-1]), XT.EVERY_PART, ids=[sid])
        spy = W.vals("c", 0, W.m, masked=False)[0] if W.ids else None
        if spy is not None:
            cmax = None
            in_ep = False
            last_peak = 0
            start = 0
            trough = 0.0
            trough_i = 0
            for i in range(len(spy)):
                v = spy[i]
                if not np.isfinite(v) or v <= 0:
                    continue
                if cmax is None or v > cmax:
                    cmax = v
                d = v / cmax - 1.0
                if d >= -1e-9:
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
            eps = [{"s": int(W.starts[a_]) // 1_000_000, "t": int(W.ends[b_]) // 1_000_000, "dep": round(float(c_), 3)} for a_, b_, c_ in eps]
    return _cache.put(key, eps)


# ---------------------------------------------------------------- the List: rank rows, market rows, off-exchange rows ----------------
_rankrows_cache = Memo(64)                          # the List's rows and pages, bounded (memo.py: the request threads share them)
_list_cache = Memo(64)
CAP_TIERS = {"nano": (0.0, 50e6), "micro": (50e6, 300e6), "small": (300e6, 2e9), "large": (2e9, math.inf)}   # [lo, hi) $ market cap
OFFEX_TIER_N = 150   # off-exchange% on a cap tier ranks the TOP-N most-liquid names: per-name minutes bound the count, and thin names are noise anyway (the VCX lesson)


def _red_count(sr):
    """The window's SPY-down candles (return <= -0.5%) - the RS-red-days gate's count."""
    return int((np.isfinite(sr) & (sr <= -0.005)).sum()) if sr is not None else 0


def _label(M, j):
    """A candle as a person reads it: the moment it starts, New York time."""
    return XT.wall(int(M.starts[j]))[5:16]


def _rank_spike(x_all, good, j0, j1, P, w):
    """This window's per-candle average (of `x_all`: dollar or share volume) vs every same-length rolling window inside the P candles
    before it (complete windows only): {pct: below / pool x 100, ratio: x / median}; None with too little history."""
    xs = x_all[j0:j1][good[j0:j1]]
    if not len(xs):
        return None
    x = float(xs.mean())
    base = j0 - 1
    t0 = max(0, base - P - w + 1)
    mm = base - t0 + 1
    if mm < w + 30:
        return None
    add = np.where(good[t0:base + 1], x_all[t0:base + 1], 0.0)
    cs = np.concatenate([[0.0], np.cumsum(add)])
    ck = np.concatenate([[0], np.cumsum(good[t0:base + 1].astype(np.int64))])
    e = np.arange(w, mm + 1)
    full = (ck[e] - ck[e - w]) == w
    pool = ((cs[e] - cs[e - w]) / w)[full]
    if len(pool) < 30:
        return None
    pool = np.sort(pool)
    med = float(pool[len(pool) >> 1])
    below = int((pool <= x).sum())
    return {"pct": below / len(pool) * 100.0, "ratio": (x / med) if med > 0 else None}


def _shift_val(sp):
    """The sortable dshift/vshift value: pct + min(ratio||0, 999)/1e5 (ratio breaks percentile ties)."""
    if sp is None:
        return None
    r = sp["ratio"] or 0.0
    return sp["pct"] + min(r, 999) / 1e5


def _rankrows(M, j0, j1, X, job=None):
    """The rank / List panel's general per-name row over the window [a, b): {ret, dvol, vol, impact, depth, cmf, rsred, rsup, dshift,
    vshift, dsurge, vsurge} for every name with a close at both ends (the base positive) and a traded candle inside."""
    c = M.vals("c", 0, j1)
    o, h, l = M.vals("o", j0, j1), M.vals("h", j0, j1), M.vals("l", j0, j1)
    v, vw = M.vals("v", 0, j1), M.vals("vw", 0, j1)
    own = {f: M.vals(f, j0, j1, masked=False) for f in ("h", "l", "c", "v")}   # a name's CMF is of its own candles, a mid-window joiner's too: the line it is on its chart and the map (indicators.cmf_of)
    spy = X.bench("SPY", j0 - 1, j1)
    cw_ = c[:, j0:j1]
    good = np.isfinite(v) & (v > 0) & np.isfinite(c)                 # a traded candle with a close, over the whole history
    _vwap(np.where(good, vw, np.nan), np.where(good, v, np.nan), "window sums")
    dv_all = np.where(good, v * vw, np.nan) / 1e6                      # $ millions per candle
    v_all = v / 1e6
    with np.errstate(invalid="ignore", divide="ignore"):
        prev = c[:, j0 - 1:j1 - 1]
        r = np.where(np.isfinite(cw_) & (prev > 0), cw_ / np.where(prev > 0, prev, 1.0) - 1.0, np.nan)
        sr = np.where(np.isfinite(spy[1:]) & (spy[:-1] > 0), spy[1:] / np.where(spy[:-1] > 0, spy[:-1], 1.0) - 1.0, np.nan) if spy is not None else None
    P = (j0 - 1) - M.slots(_units_back(X.cal, int(M.starts[j0 - 1]), 250, "1D", X.parts), X.b)[0] if j0 >= 1 else 0   # the candles of the 250 trading days before the base candle
    w = j1 - j0
    dser = _dollar_series(M, 0, j1)
    pk_d, at_d = _peaks(_effort_rows(dser, j0), j0, j1)
    pk_v, at_v = _peaks(_effort_rows(v_all, j0), j0, j1)
    out = {}
    base = c[:, j0 - 1] if j0 >= 1 else np.full(M.n, np.nan)
    for i, t in enumerate(M.ids):
        if (i & 31) == 0:
            _prog(job, i, M.n)
        if not (np.isfinite(base[i]) and np.isfinite(c[i, j1 - 1]) and base[i] > 0):
            continue
        g = good[i, j0:j1]
        nv = int(g.sum())
        if nv == 0:
            continue
        dvm, svm = float(dv_all[i, j0:j1][g].sum()), float(v_all[i, j0:j1][g].sum())
        cc, vv, ww = cw_[i], v[i, j0:j1], vw[i, j0:j1]
        oo = o[i]
        imp_ok = g & np.isfinite(oo) & (oo > 0) & (ww * vv > 0)
        imps = np.sort(np.abs(cc[imp_ok] / oo[imp_ok] - 1.0) / (ww[imp_ok] * vv[imp_ok] / 1e6)) if imp_ok.any() else np.zeros(0)
        impact = float(imps[len(imps) // 2] * 1e6) if len(imps) >= 3 else None
        rsred = rsup = None
        if sr is not None:
            both = np.isfinite(r[i]) & np.isfinite(sr)
            ex = r[i] - sr
            dn, up = both & (sr <= -0.005), both & (sr >= 0.005)
            rsred = float(ex[dn].mean()) if dn.sum() >= 3 else None
            rsup = float(ex[up].mean()) if up.sum() >= 3 else None
        dsp = _rank_spike(dv_all[i], good[i], j0, j1, P, w)
        vsp = _rank_spike(v_all[i], good[i], j0, j1, P, w)
        out[t] = {
            "ret": float(c[i, j1 - 1] / base[i] - 1.0),
            "dvol": dvm / nv,
            "vol": svm / nv,
            "impact": impact,
            "depth": (1.0 / impact) if (impact is not None and impact > 0) else None,
            "cmf": _ind.cmf_of(own["h"][i], own["l"][i], own["c"][i], own["v"][i]),
            "rsred": rsred,
            "rsup": rsup,
            "dshift": _shift_val(dsp), "dshR": (dsp["ratio"] if dsp else None),
            "vshift": _shift_val(vsp), "vshR": (vsp["ratio"] if vsp else None),
            "dsurge": {"r": float(pk_d[i]), "d": _label(M, int(at_d[i])), "v": float(dser[i, int(at_d[i])])} if np.isfinite(pk_d[i]) else None,
            "vsurge": {"r": float(pk_v[i]), "d": _label(M, int(at_v[i])), "v": float(v_all[i, int(at_v[i])])} if np.isfinite(pk_v[i]) else None,
        }
    return out


def rankrows(kind="sp500", floor=dq.FLOOR, res="1D", a=None, b=None, names=None, job=None, eth="0", *, ds):
    """The rank / List panel rows over [a, b) at `res` - a universe (kind / floor) or an explicit `names` list (the watchlist: the names'
    own cells, unmasked; [] = an empty list, never the universe). {"rows": {id: row}, "red": the window's SPY-down candles}. `ds`: the
    world (handed in, 2026-10-26)."""
    cal = _cal()
    a, b = int(a), int(b)
    parts, _pool = _c.parts_of_eth(eth)
    key = ("rankrows", tuple(sorted(names)) if names is not None else kind, float(floor), res, a, b, eth, ds["mtime"], _c.known_by(b))
    hit = _rankrows_cache.get(key)
    if hit is not None:
        return hit
    try:
        M = _world.matrix(ds, kind, floor, res, _whole_start(ds), b, parts, ids=names)
        j0, j1 = M.slots(a, b)
        X = _Ctx(cal, kind, floor, res, parts, a, b, M, ds=ds)
        rows = _rankrows(M, j0, j1, X, job) if j1 - j0 >= 1 and j0 >= 1 else {}
        _r, sr = _rets(M, j0, j1, X) if j1 - j0 >= 1 else (None, None)
    finally:
        _progdone(job)
    out = {"rows": rows, "red": _red_count(sr)}
    _rankrows_cache.put(key, out)
    return out


def marketrows(res="1D", a=None, b=None, tier=None, eth="0", *, ds):
    """The whole US market (optionally one cap tier) over [a, b): every name with a close at both ends, >= $2 and >= $2M traded in the
    last candle, ret / dvol / volD / impact / depth from the two end candles. Cap tiers are STOCK tiers (CS / ADRC), cap = shares x the
    last close (the treemap's market cap, one definition). `ds`: the world (handed in, 2026-10-26)."""
    cal = _cal()
    a, b = int(a), int(b)
    parts, _pool = _c.parts_of_eth(eth)
    if tier and tier not in CAP_TIERS:
        raise ValueError(f"unknown cap tier {tier!r}")
    key = ("marketrows", res, a, b, tier or "", eth, ds["mtime"], _c.known_by(b))
    hit = _list_cache.get(key)
    if hit is not None:
        return hit
    lo, hi = CAP_TIERS[tier] if tier else (0.0, math.inf)
    M = _world.matrix(ds, "full", 0.0, res, _reach_one(cal, a, b, res, parts, None), b, parts)
    j0, j1 = M.slots(a, b)
    c, c0 = M.col("c", j1 - 1), M.col("c", j0 - 1)
    v, vw = M.col("v", j1 - 1), M.col("vw", j1 - 1)
    rows = []
    for i, t in enumerate(M.ids):
        m = ds["by_t"][t]
        if not (np.isfinite(c0[i]) and c0[i] > 0 and np.isfinite(c[i]) and c[i] >= 2 and np.isfinite(v[i]) and v[i] > 0 and np.isfinite(vw[i]) and vw[i] > 0):
            continue
        dv = v[i] * vw[i] / 1e6                                        # $ millions traded in the last candle
        if dv < 2:
            continue
        if tier:
            if m.get("type") not in ("CS", "ADRC"):
                continue
            sh = m.get("shares")
            if not sh:
                continue
            mc = sh * c[i]
            if mc < lo or mc >= hi:
                continue
        ret = float(c[i] / c0[i] - 1.0)
        ar = abs(ret)
        rows.append({"t": t, "label": m.get("label"), "name": m.get("name") or m.get("label"), "ret": ret, "dvol": float(dv), "volD": float(v[i] / 1e6),
                     "impact": ar / dv * 1e6, "depth": (dv / ar / 1e6) if ar > 1e-4 else None})
    out = {"rows": rows, "n": len(rows), "a": XT.wall(a)[:16], "b": XT.wall(b - 1)[:16]}
    _list_cache.put(key, out)
    return out


def offexrows(kind="sp500", floor=dq.FLOOR, res="1D", a=None, b=None, names=None, tier=None, job=None, eth="0", *, ds):
    """OFF-EXCHANGE share over [a, b), each name against itself: sum max(0, volume - lit) / sum volume over its traded candles, lit = the
    volume of the candle's own 1-minute candles (the accessor's flow columns; a candle without them counts in the denominator alone).
    The S&P, the watchlist, or a cap tier's TOP-N most-liquid names (the tier's market rows). `ds`: the world (handed in, 2026-10-26)."""
    cal = _cal()
    a, b = int(a), int(b)
    parts, _pool = _c.parts_of_eth(eth)
    if tier and tier not in CAP_TIERS:
        raise ValueError(f"unknown cap tier {tier!r}")
    key = ("offexrows", ("tier", tier) if tier else (tuple(sorted(names)) if names is not None else kind), float(floor), res, a, b, eth, ds["mtime"], _c.known_by(b))
    hit = _list_cache.get(key)
    if hit is not None:
        return hit
    try:
        ids = names
        if tier:
            top = sorted(marketrows(res, a, b, tier, eth, ds=ds)["rows"], key=lambda r: -r["dvol"])[:OFFEX_TIER_N]
            ids = [r["t"] for r in top]
        M = _world.matrix(ds, kind, floor, res, _reach_one(cal, a, b, res, parts, None), b, parts, ids=ids, flow=True)
        j0, j1 = M.slots(a, b)
        c = M.vals("c", j0 - 1, j1)
        v, vw, lit = M.vals("v", j0, j1), M.vals("vw", j0, j1), M.vals("lit", j0, j1)
        rows = []
        _prog(job, 0, M.n)
        for i, t in enumerate(M.ids):
            if not (np.isfinite(c[i, 0]) and c[i, 0] > 0 and np.isfinite(c[i, -1])):
                continue
            g = np.isfinite(v[i]) & (v[i] > 0) & np.isfinite(c[i, 1:])
            if not g.any():
                continue
            _vwap(np.where(g, vw[i], np.nan), np.where(g, v[i], np.nan), "flow")
            tot = float(v[i][g].sum())
            dv = float((v[i][g] * vw[i][g]).sum() / 1e6)
            has = g & np.isfinite(lit[i])
            off = float(np.maximum(0.0, v[i][has] - lit[i][has]).sum())
            m = ds["by_t"][t]
            rows.append({"t": t, "label": m.get("label"), "name": m.get("name") or m.get("label"), "offex": off / tot, "dvol": dv / int(g.sum()),
                         "ret": float(c[i, -1] / c[i, 0] - 1.0)})
            _prog(job, i + 1, M.n)
        out = {"rows": rows, "n": M.n, "failed": 0, "a": XT.wall(a)[:16], "b": XT.wall(b - 1)[:16]}
    finally:
        _progdone(job)
    _list_cache.put(key, out)
    return out


if __name__ == "__main__":   # THE MEASURES BY HAND on a matrix built in memory (no world): two names x four candles, the window the last three
    import sys
    import world as _w
    starts = np.arange(4, dtype=np.int64) * 10 + 100
    ends = starts + 10
    cube = np.full((2, 4, len(_w.FIELDS)), np.nan)
    for k, r in enumerate([(9.5, 10.5, 9.0, 10.0, 1e6, 10.0, 5), (10.5, 11.5, 10.0, 11.0, 1e6, 11.0, 5), (11.5, 12.5, 11.0, 12.0, 1e6, 12.0, 5), (12.5, 13.5, 12.0, 13.0, 1e6, 13.0, 5)]):
        cube[0, k] = r                                                 # A: a close a dollar up each candle, a million shares each
    for k, r in enumerate([(20, 21, 19, 20, 2e6, 20, 5), (20, 22, 19, 21, 2e6, 21, 5), None, (20, 24, 19, 23, 2e6, 23, 5)]):
        if r is not None:
            cube[1, k] = r                                             # B: no candle in the third slot
    M = _w.Matrix("full", 0.0, "1D", (True, True, True), 100, 140, ["A", "B"], starts, ends, _w.FIELDS, cube, None, 0, np.ones((2, 4), dtype=bool), np.arange(4), False)
    X = _Ctx(None, "full", 0.0, "1D", (True, True, True), 110, 140, M, ds=None)   # the rig's hand context reads no world
    fails = []

    def chk(cond, msg):
        print(("  ok    " if cond else "  FAIL  ") + msg)
        if not cond:
            fails.append(msg)

    j0, j1 = M.slots(110, 140)
    px, _why_px = _m_price(M, j0, j1, X)
    chk((j0, j1) == (1, 4) and M.before(110) == 0 and M.before(111) == 1 and M.before(120) == 1 and M.slots(110, 135) == (1, 4), "the slots of a stretch are those begun at or after its start and ended by its end, and the candle it ends in as it stands there (2026-10-14); the slot before a moment the last ended by it")
    chk(px[0] == 13.0 and px[1] == 23.0, "price: the last close inside")
    # THE LIST'S CMF IS THE LINE'S (2026-11-04, the seam): over a hand name, the machine stepped candle by candle and the array reading agree - a window, a candle with no range and one with no volume passed over, a too-short window unknown
    H_, L_, C_, V_ = [np.array(x, dtype=float) for x in ([10.5, 11.5, 12.0, 13.5, 14.5, 15.5, 16.5], [9.0, 10.0, 12.0, 12.0, 13.0, 14.0, 15.0], [10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0], [1e6, 1e6, 1e6, 0.0, 2e6, 3e6, 1e6])]

    def stepped(h_, l_, c_, v_, n_):
        m_, _k, o_ = _ind.line_machine("cmf:%d" % n_)
        out_ = None
        for x_ in zip(h_, l_, c_, v_):
            out_ = m_.step({"h": x_[0], "l": x_[1], "c": x_[2], "v": x_[3]})[o_]
        return out_
    seam = [(n_, stepped(H_[-n_:], L_[-n_:], C_[-n_:], V_[-n_:], n_), _ind.cmf_of(H_[-n_:], L_[-n_:], C_[-n_:], V_[-n_:])) for n_ in (1, 2, 3, 4, 5, 6, 7)]
    none_ = stepped(H_[:1] * np.nan, L_[:1] * np.nan, C_[:1] * np.nan, V_[:1] * np.nan, 1), _ind.cmf_of(H_[:1] * np.nan, L_[:1] * np.nan, C_[:1] * np.nan, V_[:1] * np.nan)
    chk(all((a_ is None and b_ is None) or (a_ is not None and b_ is not None and abs(a_ - b_) < 1e-12) for _n, a_, b_ in seam) and all(b_ is not None for _n, _a, b_ in seam) and none_ == (None, None), "the List's CMF and the line's agree over every window of a hand name; a window with no valid candle is unknown in both: %s" % (seam,))
    a_cmf = _ind.cmf_of(M.vals("h", j0, j1, masked=False)[0], M.vals("l", j0, j1, masked=False)[0], M.vals("c", j0, j1, masked=False)[0], M.vals("v", j0, j1, masked=False)[0])
    chk(abs(a_cmf - 1.0 / 3.0) < 1e-12, "money flow: ((c-l)-(h-c))/(h-l) per candle, volume-weighted over the window, a third by hand on A's candles: %s" % (a_cmf,))
    chk(abs(_endpoints(M.vals("c", j0 - 1, j1))[1] - 0.15) < 1e-12, "an endpoints-only return ignores the gap: B 23/20-1 = +15%")
    # ONE BUILD PER KEY (2026-10-31): eight askers of one missing key - one build; a waiter whose ask is cancelled stops waiting while the
    # build goes on; the key's entry gone once nobody holds or waits for it
    import threading as _th2
    import time as _t2
    built, got, kept_ = [], [], {}

    def ask():
        with one_build(("rig", 1)):
            if "v" not in kept_:
                built.append(1)
                _t2.sleep(0.2)
                kept_["v"] = object()
            got.append(kept_["v"])
    ts = [_th2.Thread(target=ask) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    chk(len(built) == 1 and len(got) == 8 and all(g is got[0] for g in got) and ("rig", 1) not in one_build._locks,
        "one build per key: eight askers at once, one build, every asker the same value; the key's entry gone after")
    arr_ = np.array([[1.0, 2, 3, 4, 5, 6, np.nan, 8, 9, 10, 11, 12, 13, 14], [2.0, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, np.nan, 4, 8]])
    chk(np.array_equal(_effort_rows(arr_, 10)[:, 10:], _effort_rows(arr_)[:, 10:], equal_nan=True) and np.isnan(_effort_rows(arr_, 10)[:, :10]).all() and np.isfinite(_effort_rows(arr_)[:, :10]).any(),
        "a window's surge: the candles from the window's first slot read the prior candles of the whole history, the same values as counting every candle, nothing before them counted")
    bind("rig-standing")
    cancel_job("rig-standing")
    seen = 0
    for _ in range(2):
        try:
            check()
        except JobCancelled:
            seen += 1
    _progdone("rig-standing")
    still = False
    try:
        bind("rig-standing")
        check()
        still = True
    finally:
        bind(None)
    chk(seen == 2 and still, "a cancel stands until its ask ends: every thread of the ask sees it, however many saw it first; the ask's end clears it, so the id may come again")
    bind("rig-wire")
    _PROGRESS["rig-wire"] = (5, 672, None)
    waits_ = {}
    waits_into(waits_)
    with waiting("the feed", "waiting for the market's reply"):
        during = get_progress("rig-wire")
    after = get_progress("rig-wire")
    waits_into(None)
    bind(None)
    _PROGRESS.pop("rig-wire", None)
    chk(during["said"] == "waiting for the market's reply" and during["done"] == 5 and after["said"] is None,
        "a wait on another machine: the ask's count stands and says what it waits on, and says nothing once it ends")
    _PACE.pop("rig-pace", None)
    first = paced("rig-pace", 10, 110, now=100.0)
    same = paced("rig-pace", 10, 110, now=101.0)
    at30 = paced("rig-pace", 30, 110, now=104.0)             # 20 steps in 4 s: 80 left -> 16 s
    anew = paced("rig-pace", 5, 40, now=105.0)               # a new total: a new stretch of work, measured afresh
    _PACE.pop("rig-pace", None)
    chk(first is None and same is None and at30 is not None and abs(at30 - 16.0) < 1e-9 and anew is None,
        "the time left is the server's, at the pace measured: none before a step is seen, the steps since the first reading of a total over the seconds they took, a new total measured afresh")
    stopped, holding = [], _th2.Event()

    def builder():
        with one_build(("rig", 2)):
            holding.set()
            _t2.sleep(1.0)

    def waiter():
        bind("rig-waiter")
        try:
            with one_build(("rig", 2)):
                stopped.append("built")
        except JobCancelled:
            stopped.append("cancelled")
        finally:
            _progdone("rig-waiter")
    tb = _th2.Thread(target=builder); tb.start(); holding.wait(5)
    tw = _th2.Thread(target=waiter); tw.start(); _t2.sleep(0.1)
    cancel_job("rig-waiter")
    t_c = _t2.time(); tw.join(5); waited = _t2.time() - t_c
    tb.join(5)
    chk(stopped == ["cancelled"] and waited < 0.6 and ("rig", 2) not in one_build._locks,
        "a waiter whose ask is cancelled stops within a checkpoint while the build goes on; the key's entry gone after (%s, %.2f s)" % (stopped, waited))
    # AN ABSENT VALUE CARRIES ITS REASON FROM WHERE IT IS MADE: every reading that can be unknown, over a hand world of three names on the
    # calendar's first sixteen sessions of 2025 - A trades every one, B not on the last, C only on the last three (A's sector alone has a
    # P/E; C has no share count and no earnings) - and SPY and RSP by hand. Each unknown comes with its reason, in the reading's words, and
    # no value without one (facts.reading refuses a reading that drops one: shown broken on purpose last).
    import facts as _fx
    cal_r = XT.Calendar.xnys()
    d0 = cal_r.index("2025-01-02")
    sp_r = XT.stretches(cal_r, [(d, d) for d in cal_r.dates[d0:d0 + 16]])
    st_r, en_r = np.array([x for x, _e in sp_r], dtype=np.int64), np.array([e for _x, e in sp_r], dtype=np.int64)
    cube_r = np.full((3, 16, len(_w.FIELDS)), np.nan)
    for k in range(16):
        a_ = 10.0 + k + (0.5 if k % 2 else 0.0)
        cube_r[0, k] = (a_, a_ + 1, a_ - 1, a_, 1e6 * (1 + k % 3), a_, 5)
        if k < 15:
            b_ = 20.0 + (k % 4)
            cube_r[1, k] = (b_, b_ + 1, b_ - 1, b_, 2e6, b_, 5)
        if k >= 13:
            c_ = 30.0 + k
            cube_r[2, k] = (c_, c_ + 1, c_ - 1, c_, 3e6, c_, 5)
    M_r = _w.Matrix("full", 0.0, M.size, (True, True, True), int(st_r[0]), int(en_r[-1]), ["A", "B", "C"], st_r, en_r, _w.FIELDS, cube_r, None, 0, np.ones((3, 16), dtype=bool), np.arange(16), False)
    spy_r = np.array([100.0 * (1.01 if k % 2 else 0.99) ** k for k in range(16)])
    rsp_r = np.array([50.0 + 0.1 * k for k in range(16)])

    class _HandCtx(_Ctx):
        def bench(self, ticker, j0, j1):
            src = {"SPY": spy_r, "RSP": rsp_r}.get(ticker)
            if src is None:
                return None
            out = np.full(max(0, j1 - j0), np.nan)
            lo, hi = max(0, j0), min(16, j1)
            out[lo - j0:hi - j0] = src[lo:hi]
            return out
    ds_r = {"by_t": {"A": {"t": "A", "shares": 1e6, "eps": 1.0, "sector": "S"}, "B": {"t": "B", "shares": 2e6, "eps": 2.0, "sector": "S"}, "C": {"t": "C", "sector": "T"}}}
    X_r = _HandCtx(cal_r, "full", 0.0, M.size, (True, True, True), int(st_r[4]), int(en_r[-1]), M_r, 5, None, ds=ds_r)
    j0r, j1r = M_r.slots(int(st_r[4]), int(en_r[-1]))
    NC = _fx.NO_CANDLE
    want_r = {
        "price": {"B": NC},
        "marketcap": {"B": NC, "C": "no share count on record"},
        "rsrsp": {"B": NC, "C": "no close before the window"},
        "rsdown": {"C": None},
        "rsup": {"C": None},
        "beta": {"C": "fewer than 10 candle returns beside SPY's over the window"},
        "ownvol": {"C": "fewer than 10 candle returns beside SPY's over the window"},
        "pocdist": {"B": NC, "C": "fewer than 3 candle returns over the window"},
        "pocpct": {"B": NC},
        "dvspike": {"C": "no candle in the window with 8 traded candles before it to measure its dollar volume against"},
    }
    got_r = {}
    for nm_, fn_ in _METRICS.items():
        v_, why_ = fn_(M_r, j0r, j1r, X_r)
        got_r[nm_] = _fx.reading(*_named(M_r.ids, v_, why_))
    for nm_, fn_ in (("pe", _pe), ("rscrowd", _rscrowd), ("leadage", _leadage)):
        got_r[nm_] = _fx.reading(*fn_(M_r, j0r, j1r, X_r))
    want_r["pe"] = {"B": NC, "C": "no positive earnings on record"}
    want_r["rscrowd"] = {"A": "no crowd: fewer than 3 names moved its way over the crowd window", "B": NC, "C": "no crowd: fewer than 3 names moved its way over the crowd window"}
    want_r["leadage"] = {t: "fewer than 25 names have a return over the newest 21 trading days" for t in ("A", "B", "C")}
    al_v, al_w = _align_col(M_r, np.array([0.5, np.nan, np.nan]), 3, "too few candles for the ladder: its longest EMA (8) is not seeded")
    got_r["align"] = _fx.reading(al_v, al_w)
    got_r["align before the first candle"] = _fx.reading(*_align_col(M_r, None, -1, "unused"))
    want_r["align"] = {"B": "too few candles for the ladder: its longest EMA (8) is not seeded", "C": "too few candles for the ladder: its longest EMA (8) is not seeded"}
    want_r["align before the first candle"] = {t: "no candle before the moment" for t in ("A", "B", "C")}
    at_was = _fx.at
    _fx.at = lambda spec, kind, res, b, parts: _fx.reading({"A": 1.0, "B": None, "C": None}, {"B": NC, "C": "too few candles for its window of 126"})
    try:
        got_r["composite"] = _fx.reading(*_composite(M_r, j0r, j1r, X_r))
    finally:
        _fx.at = at_was
    want_r["composite"] = {t: "fewer than 25 names have both 12-1 momentum and a return over their last 5 candles" for t in ("A", "B", "C")}
    bad_r = []
    for nm_, want_ in want_r.items():
        rd_ = got_r[nm_]
        for t_, w_ in want_.items():
            if rd_["values"].get(t_) is not None or (w_ is not None and rd_["why"].get(t_) != w_) or (w_ is None and not rd_["why"].get(t_, "").startswith("fewer than 3 candles where SPY")):
                bad_r.append((nm_, t_, rd_["values"].get(t_), rd_["why"].get(t_), w_))
        if "A" not in want_ and rd_["values"].get("A") is None:
            bad_r.append((nm_, "A", None, rd_["why"].get("A"), "a value"))
    chk(not bad_r, "AN ABSENT VALUE CARRIES ITS REASON: every reading that can be unknown (the ten per-name measures, P/E, RS vs crowd, leader age, alignment, the composite) gives each name with no value its reason in its own words - no candle at the moment, no share count, no close before the window, too few returns beside SPY's, no crowd - and A, which has every candle, a value: %s" % (bad_r[:4],))
    pe_c = got_r["pe"]["values"]["A"]
    chk(pe_c["c"] is None and pe_c["cwhy"] == "fewer than 5 names of its sector have a positive P/E", "P/E's colour carries its own reason beside the P/E (A's sector has two names): %s" % (pe_c,))
    # ...AND THROUGH compute ITSELF, the one door every reply comes through: the hand world handed to it in place of the world's matrix
    import derivations as _door                                        # the module as the server loads it (this file's run rebinds names of its own above)
    mx_was, kb_was, bench_was = _world.matrix, _c.known_by, _door._Ctx.bench
    _world.matrix = lambda *a_, **k_: M_r
    _c.known_by = lambda t_: (int(t_), None)
    _door._Ctx.bench = _HandCtx.bench
    ds_r["mtime"] = "hand"
    door = {}
    try:
        for nm_ in ("price", "marketcap", "beta", "pe", "rscrowd"):
            _door._cache.clear()
            try:
                door[nm_] = _door.compute(nm_, "full", 0.0, M.size, int(st_r[4]), int(en_r[-1]), cw=5, ds=ds_r)
            except Exception as e_:
                door[nm_] = "%s: %s" % (type(e_).__name__, e_)
    finally:
        _world.matrix, _c.known_by, _door._Ctx.bench = mx_was, kb_was, bench_was
        _door._cache.clear()
    chk(all(isinstance(door[k_], dict) and door[k_] == got_r[k_] for k_ in door), "compute serves each reading whole - its values and its reasons, the same as the measure made them: %s" % ({k_: (v_ if isinstance(v_, str) else v_["why"]) for k_, v_ in door.items() if not (isinstance(v_, dict) and v_ == got_r[k_])},))
    try:
        _fx.reading({"A": 1.0, "B": None}, {})
        dropped = "taken"
    except RuntimeError as e_:
        dropped = str(e_)
    try:
        _fx.reading({"A": 1.0}, {"A": NC})
        stray = "taken"
    except RuntimeError as e_:
        stray = str(e_)
    chk("no reason for B" in dropped and "a reason beside a value for A" in stray, "broken on purpose: a reading that drops a name's reason, or gives one beside a value, is refused where it is made (%s / %s)" % (dropped, stray))
    # THE INSTANCE'S MOMENT BOUNDS EVERY READ (ego_neighbors): a moment asked past the instance's now lays the crowd window from now - what
    # the crowd and the matrix are asked for, on a clock at 130, for b at 10 000 and at 130
    laid_, real_ = [], (globals()["_reach_crowd"], _w.matrix, globals()["_ego"], XT.now_ns)
    try:
        globals()["_reach_crowd"] = lambda cal_, a_, b_, res_, parts_, cw_: laid_.append(("crowd", int(b_))) or 100
        _w.matrix = lambda ds_, kind_, floor_, res_, a_, b_, parts_, ids=None, flow=False: laid_.append(("matrix", int(b_))) or M
        globals()["_ego"] = lambda *a_, **k_: None
        XT.now_ns = lambda: 130
        ego_neighbors("full", 0.0, "A", M.size, 10_000, ds=None)
        past_ = list(laid_)
        laid_.clear()
        ego_neighbors("full", 0.0, "A", M.size, 130, ds=None)
    finally:
        globals()["_reach_crowd"], _w.matrix, globals()["_ego"], XT.now_ns = real_
    chk(past_ == laid_ == [("crowd", 130), ("matrix", 130)], "a moment after now is now (ego_neighbors): asked at 10 000 on a clock at 130, the crowd window and the matrix are laid from 130, as asked at 130: %s %s" % (past_, laid_))
    print("PASS" if not fails else f"FAIL ({len(fails)})")
    sys.exit(1 if fails else 0)
