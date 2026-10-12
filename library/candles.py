"""The ONE candle service: OHLCV+VWAP at any resolution, computed on the server.

[[server-computes-client-renders]] applied to candles. The browser asks for (ticker, window,
resolution) and receives bars already bucketed at that resolution; it renders whatever it gets and
aggregates NOTHING. This replaces the browser's four render forks (intraday / daily / weekly-monthly
/ sectors), each of which re-sourced and re-bucketed candles differently — the divergence that let
bugs live in one fork while another looked fine.

ONE ACCESSOR FOR EVERY SIZE (2026-10-11: a candle is one concept; its size is only a parameter value): rows() builds a
security's candles of any size from the candle store (every stored candle the same row: its start and end in nanoseconds, its numbers)
- each candle from the largest stored candles that lie inside it and are held for its days, the session under way from the feed - and
candles() hands them on as the same dict at every size; a line (a basket's, an own-moves path) is records of its own built by the same
reducer (line_records, line_candles).
"""

import bisect
import datetime as dt
import math
import sys
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

import dataset_query as dq

import candles_archive as arc
import exchange_time as XT
import polygon_fetch as pf


# resolution -> how many CALENDAR units the daily bucketer groups by. Only daily-sourced res here;
# intraday res (1m/5m/15m/1h/2h/4h) are added in L0.2 and bucket the minute source instead.


def _rec(ds, ticker):
    """The record a ticker names - EXACTLY, as the dataset spells it (2026-10-08: Polygon's tickers are case-sensitive - CpN is
    Citigroup's preferred N, CPN was Calpine - so nothing inside re-spells one; text becomes a ticker only at the edges:
    dataset_query.resolve for what a person types, the asks and the build for Polygon's names)."""
    for m in ds["recs"]:
        if m["t"] == ticker:
            return m
    return None


SESSION = (False, True, False)                       # the parts of a trading day a candle may lie in (pre-market, session, after-hours)
EVERY_PART = (True, True, True)
FLOW_SIZE = "1m"                                     # money flow is a minute's (each minute's money-flow multiplier x its volume): the candles it is summed from


def parts_of_eth(eth):
    """The page's extended-hours switch as (the parts of a trading day a candle may lie in, pooled): "0" the session alone; "1" every
    part; "collapse" every part, the pre-market and the after-hours each one candle a day."""
    if eth == "collapse":
        return EVERY_PART, True
    return (EVERY_PART if eth == "1" else SESSION), False


FEED_SIZE = arc.FEED_SIZE                            # the size of the candles Polygon's feed sends for the session under way (the raw layer's fact)
FEED_LEN = arc.FEED_LEN                              # its length: a tail asked longer ago than this may lack the feed's next candle, and is asked again

FINEST = FEED_SIZE
                                                     # the world, whatever records a source holds: a candle above them proves only its opening print and its extremes


WHOLE = np.iinfo(np.int64).max                       # a trading day seen whole: nothing of it is still to come
NEVER = -1                                           # a trading day not seen at all: its data has not come


class Record:
    """THE STORED CANDLES OF ONE SERIES AT ONE SIZE (2026-10-11): what every other size is built from. `size`; held(k0, k1) - the trading
    days (calendar indexes) in k0..k1 it holds (a day held with no candle: the series did not trade then); read(k0, k1) - its candles of
    those days as columns {start, end (nanoseconds), o h l c v vw n, fed}, in time order; seen(k0, k1, held) - HOW FAR EACH DAY IS SEEN
    (2026-10-11, the one release rule's second half: a candle is known once its end has passed AND the data reaches it): for each day
    k0..k1, the moment up to which the record has seen it - WHOLE for a day the series did not live in (nothing to see), NEVER for one of
    its days whose data has not come; `held` the days it holds there (the caller has asked). The store's (StoreRecord), a ticker's as the
    broker says it (NamedRecord) and candles kept in memory - a rig's, a basket's line (Rows)."""
    size = None

    def held(self, k0, k1, want=None):
        raise NotImplementedError

    def read(self, k0, k1):
        raise NotImplementedError

    def seen(self, k0, k1, held):
        raise NotImplementedError

    def first(self):
        """The calendar index of the first trading day it holds (None: none)."""
        ks = self.held(0, bisect.bisect_right(_cal().dates, XT.today()) - 1)
        return min(ks) if ks else None

    def files(self):
        """The candle store's files it reads, as the fix log names them - {(size, scope)} (none for candles kept in memory)."""
        return set()


def _take(cols, keep):
    return {k: v[keep] for k, v in cols.items()}


class Rows(Record):
    """Stored candles kept in memory: columns {start, end, o h l c v vw n} (any missing field NaN); the trading days with a candle are the
    days it holds."""

    def __init__(self, size, cols, cal):
        n = len(cols["start"])
        self.size = size
        self.cols = {"start": np.asarray(cols["start"], dtype=np.int64), "end": np.asarray(cols["end"], dtype=np.int64)}
        for f in FIELDS:
            self.cols[f] = np.asarray(cols[f], dtype=np.float64) if cols.get(f) is not None else np.full(n, np.nan)
        order = np.argsort(self.cols["start"], kind="stable")
        self.cols = _take(self.cols, order)
        self._days = XT.days_of(cal, self.cols["start"])

    @classmethod
    def of(cls, size, rows, cal):
        """Candles given one by one - {t: its start (nanoseconds) or date: its trading day, o h l c v vw n (None = no value)} - laid out
        by the one cut: each candle the one of `size` holding its start."""
        pre = XT.day_parts(cal)[0]
        t = np.array([int(r["t"]) if r.get("t") is not None else int(pre[cal.index(r["date"])]) for r in rows], dtype=np.int64)
        s, e = XT.span_many(cal, t, size)
        if len(t) and (s < 0).any():
            raise ValueError("a candle of %s starting in no trading day: %s" % (size, XT.wall(int(t[np.flatnonzero(s < 0)[0]]))))
        col = lambda f: np.array([np.nan if r.get(f) is None else float(r[f]) for r in rows], dtype=np.float64)
        return cls(size, dict({f: col(f) for f in FIELDS}, start=s, end=e), cal)

    def held(self, k0, k1, want=None):
        return set(np.unique(self._days[(self._days >= k0) & (self._days <= k1)]).tolist())

    def read(self, k0, k1):
        return _take(self.cols, (self._days >= k0) & (self._days <= k1))

    def seen(self, k0, k1, held):
        """Kept candles are the data there is: every day up to the newest whole (a day without a candle - the series did not trade), the
        newest up to the end of its last candle (kept candles can stop inside a day), the days after it not seen."""
        out = np.full(k1 - k0 + 1, WHOLE, dtype=np.int64)
        if not len(self._days):
            return out
        last = int(self._days[-1])
        if k0 <= last <= k1:
            out[last - k0] = int(self.cols["end"][self._days == last].max())
        if last < k1:
            out[max(0, last + 1 - k0):] = NEVER
        return out


_MARKET_DAYS = {}                                    # size -> (the whole-market state's held sessions, their calendar indexes)
_SCOPE_DAYS = OrderedDict()                          # (archive size, its pack's path) -> (the pack's bytes, the calendar indexes of the sessions it holds)


def _scope_days(asz, scope, cal):
    """The calendar indexes of the sessions the archive holds for `scope` at `asz`, kept while its pack is unchanged (append-only: its
    length says whether it changed)."""
    path = arc.path_of(asz, scope)
    try:
        key = os.path.getsize(path)
    except OSError:
        key = None
    ck = (asz, str(path))
    hit = _SCOPE_DAYS.get(ck)
    if hit is not None and hit[0] == key:
        _SCOPE_DAYS.move_to_end(ck)
        return hit[1]
    days = frozenset(cal.index(d) for d in arc.held(asz, scope) if cal.has(d))
    _SCOPE_DAYS[ck] = (key, days)
    while len(_SCOPE_DAYS) > 2048:
        _SCOPE_DAYS.popitem(last=False)
    return days


class StoreRecord(Record):
    """A SECURITY'S STORED CANDLES OF ONE SIZE IN THE CANDLE STORE: under the names it carried (label_stretches), its splits applied (before
    a split's first session prices x factor, volume / factor), the data's own law checked; a record kept as whole-market replies holds a
    session for every security once its reply is held; another asks the archive for the days it lacks (the on-demand ask, _held); the
    feed's candles of the session under way when `live` and the security carries its ticker today (the record of the feed's size)."""

    AHEAD = 64                                       # trading days read at once when a few are asked (the matcher asks a session at a time)

    def __init__(self, sid, size, ds, cal, progress=None):
        self.sid, self.size, self.ds, self.cal, self.progress = sid, size, ds, cal, progress
        self.m = _rec(ds, sid)
        self.marks = _split_marks(sid, ds)
        self._window = None                                  # (k0, k1, its columns, each row's day): the last days read, kept for the asks inside them
        self._dcache = {}                                    # scope -> the calendar indexes of the sessions held for it, as first read in this record's life

    def _labels(self, k0, k1):
        cal = self.cal
        for lab, a, b in label_stretches(self.sid, cal.dates[k0], cal.dates[k1], self.ds):
            lo = k0 if a is None else max(k0, bisect.bisect_left(cal.dates, a))
            hi = k1 if b is None else min(k1, bisect.bisect_right(cal.dates, b) - 1)
            if lo <= hi:
                yield lab, lab.replace("-", "."), lo, hi

    def _under_way(self, lab):
        """The calendar index of the trading day under way - the one the feed's reach (now less its delay) lies in - when it belongs to
        this record under `lab` (the security carries `lab` now), else None."""
        if self.m is None or dq.ticker_now(self.m) != lab:
            return None
        k = int(XT.days_of(self.cal, np.array([XT.now_ns() - arc.FEED_DELAY], dtype=np.int64))[0])
        return k if k >= 0 else None

    def files(self):
        import candle_store as cs
        if cs.market(self.size):
            return {(self.size, pf.MARKET)}                    # every security's file of a whole-market size is the market's
        return {(self.size, scope) for _lab, scope, _lo, _hi in self._labels(0, len(self.cal.dates) - 1)}

    def first(self):
        """The security's first trading day in the data - where its record can begin (asked without reading: a finer record is filled on
        demand as it is read)."""
        first = next(self._labels(0, len(self.cal.dates) - 1), None)
        return None if first is None else first[2]

    def seen(self, k0, k1, held):
        """A stored session is seen up to the moment the archive last asked it less the feed's delay (candle_store.asked: what traded
        later had not reached the feed); the session under way - the file's tail - as far as the feed's reply reached (candle_store.tail);
        a day of the security's life not held is not seen; a day outside its life (no ticker of it covers the day) is whole."""
        import candle_store as cs
        out = np.full(k1 - k0 + 1, WHOLE, dtype=np.int64)
        for lab, scope, lo, hi in self._labels(k0, k1):
            ks = np.arange(lo, hi + 1)
            a = cs.asked(self.size, scope)[ks]
            have = np.isin(ks, np.fromiter(held, dtype=np.int64, count=len(held))) if held else np.zeros(len(ks), dtype=bool)
            out[lo - k0:hi - k0 + 1] = np.where(have & (a != cs.NEVER), a - arc.FEED_DELAY, NEVER)
            tl = cs.tail_of(self.size, scope)
            fk = self.cal.index(tl[0]) if (tl is not None and self.cal.has(tl[0])) else None
            if fk is not None and lo <= fk <= hi and fk in held:      # the session under way: as far as the feed's reply reached
                out[fk - k0] = tl[1]
            lost = have & (a == cs.NEVER) & (ks != (fk if fk is not None else -1))
            if lost.any():
                k = int(ks[np.flatnonzero(lost)[0]])
                raise ValueError("%s %s %s: a session held with no moment it was asked" % (self.sid, self.size, self.cal.dates[k]))
        return out

    def _days(self, scope):
        """The calendar indexes of the sessions the store holds for `scope` - a size kept as whole-market replies: the market's - as first
        read in this record's life (a record is one run's view of the data)."""
        import candle_store as cs
        got = self._dcache.get(scope)
        if got is None:
            if cs.market(self.size):
                cs.refresh_market(self.size)                               # the store brought up to the archive first: what it holds is what the archive holds
                held = cs.market_state(self.size)["held"]                  # the store's state, the same object while its file is unchanged
                hit = _MARKET_DAYS.get(self.size)
                if hit is None or hit[0] is not held:
                    hit = _MARKET_DAYS[self.size] = (held, frozenset(self.cal.index(d) for d in held if self.cal.has(d)))
                got = hit[1]
            else:
                got = _scope_days(cs.archive_size(self.size), scope, self.cal)
            self._dcache[scope] = got
        return got

    def held(self, k0, k1, want=None):
        """The trading days k0..k1 it holds. `want` (calendar indexes): the days actually wanted - only a wanted day the archive lacks is
        asked for (2026-10-12: a 1-day read whose stretch merely spanned a security's life asked its whole life of minutes, since the
        days left after the market's record lay on both sides of the life and the finer record was asked across it)."""
        import candle_store as cs
        out = set()
        for lab, scope, lo, hi in self._labels(k0, k1):
            days = self._days(scope)
            if not cs.market(self.size):
                done = min(hi, bisect.bisect_right(self.cal.closes, XT.inst(XT.now()) - arc.FEED_DELAY) - 1)   # the last session settled by now
                need = [k for k in range(lo, done + 1) if k not in days and (want is None or k in want)]
                if need:
                    _held(cs.archive_size(self.size), scope, self.cal.dates[need[0]], self.cal.dates[need[-1]], self.progress)   # ask only what the archive lacks, of the days wanted
                    self._dcache.pop(scope, None)
                    days = self._days(scope)
            out |= {k for k in range(lo, hi + 1) if k in days} if hi - lo < len(days) else {k for k in days if lo <= k <= hi}
            k = self._under_way(lab)
            if k is not None and lo <= k <= hi and k not in out and (want is None or k in want):   # THE SESSION UNDER WAY: the file's tail - asked of the feed when it has none, or one older than the feed's candle length (_live: the reply written into the store, read like any rows)
                ny = _live(self.size, scope)                          # the tail asked when it has none of the trading day under way, or a stale one
                tl = cs.tail_of(self.size, scope)
                if tl is not None and tl[0] == ny:
                    out.add(k)
        return out

    def read(self, k0, k1):
        w = self._window
        if w is None or not (w[0] <= k0 and k1 <= w[1]):
            a, b = k0, k1
            if k1 - k0 < self.AHEAD:
                b = min(k0 + self.AHEAD - 1, bisect.bisect_right(self.cal.dates, XT.today()) - 1)
                b = max(b, k1)
            cols = self._read(a, b)
            w = self._window = (a, b, cols, XT.days_of(self.cal, cols["start"]))   # each row's trading day, once (rows in time order)
        if (w[0], w[1]) == (k0, k1):
            return w[2]
        i0, i1 = int(np.searchsorted(w[3], k0, side="left")), int(np.searchsorted(w[3], k1, side="right"))
        return {f: v[i0:i1] for f, v in w[2].items()}

    def _read(self, k0, k1):
        import candle_store as cs
        pre, _op, _cl, post = XT.day_parts(self.cal)
        parts = []
        for lab, scope, lo, hi in self._labels(k0, k1):
            cs.refresh(self.size, scope)
            parts.append(cs.read(self.size, scope, int(pre[lo]), int(post[hi])))   # the file's rows, its tail (the session under way) among them
        parts = [p for p in parts if len(p["start"])]
        if not parts:
            return _empty_rows()
        out = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
        out = _take(out, np.argsort(out["start"], kind="stable"))
        if self.marks:
            f = np.ones(len(out["start"]))
            for tm, fac in self.marks:
                f[out["start"] < tm] *= fac
            for k in ("o", "h", "l", "c", "vw"):
                out[k] = out[k] * f
            out["v"] = out["v"] / f
        broken = ~np.isnan(out["c"]) & (np.isnan(out["o"]) | np.isnan(out["h"]) | np.isnan(out["l"]))
        if broken.any():                                     # THE DATA'S OWN LAW at every size: a close comes with its open, high and low (0 of 488 million stored rows break it)
            k = int(np.flatnonzero(broken)[0])
            raise ValueError("%s %s: a close without its open, high or low - never a flat candle" % (self.sid, XT.wall(int(out["start"][k]), True)))
        return out


class NamedRecord(Record):
    """A TICKER AS THE BROKER AND THE LEDGER SAY IT, AT ONE SIZE (2026-10-11): each trading day, the stored candles of the security the
    ticker named that day (dataset_query.named_stretches - the edge from the broker's words to the ids); a ticker another security took
    later is never read as the first one's. A day the ticker named nobody is outside its life."""

    def __init__(self, ticker, size, ds, cal, progress=None):
        self.ticker, self.size, self.ds, self.cal, self.live, self.progress = ticker, size, ds, cal, live, progress
        self._recs = {}

    def _parts(self, k0, k1):
        for a, b, sid in dq.named_stretches(self.ticker, self.ds):
            lo = max(k0, bisect.bisect_left(self.cal.dates, a))
            hi = k1 if b is None else min(k1, bisect.bisect_right(self.cal.dates, b) - 1)
            if lo <= hi:
                if sid not in self._recs:
                    self._recs[sid] = StoreRecord(sid, self.size, self.ds, self.cal, self.live, self.progress)
                yield self._recs[sid], lo, hi

    def held(self, k0, k1, want=None):
        out = set()
        for r, lo, hi in self._parts(k0, k1):
            out |= r.held(lo, hi, want)
        return out

    def read(self, k0, k1):
        parts = [r.read(lo, hi) for r, lo, hi in self._parts(k0, k1)]
        parts = [p for p in parts if len(p["start"])]
        if not parts:
            return _empty_rows()
        out = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
        return _take(out, np.argsort(out["start"], kind="stable"))

    def seen(self, k0, k1, held):
        out = np.full(k1 - k0 + 1, WHOLE, dtype=np.int64)
        for r, lo, hi in self._parts(k0, k1):
            out[lo - k0:hi - k0 + 1] = r.seen(lo, hi, {k for k in held if lo <= k <= hi})
        return out

    def first(self):
        got = [max(lo, r.first() if r.first() is not None else lo) for r, lo, _hi in self._parts(0, len(self.cal.dates) - 1)]
        return min(got) if got else None

    def files(self):
        out = set()
        for r, _lo, _hi in self._parts(0, len(self.cal.dates) - 1):
            out |= r.files()
        return out


def largest_first(cal, sizes):
    """Stored sizes in the order candles are built from them: a size others lie inside (exchange_time.nests) before them; sizes neither of
    which lies inside the other in their written order (the same order every run)."""
    sizes = sorted(sizes)
    return sorted(sizes, key=lambda r: sum(1 for q in sizes if q != r and XT.nests(cal, q, r)), reverse=True)


def store_records(sid, ds=None, cal=None, progress=None):
    """A security's records in the candle store, the largest size first."""
    import candle_store as cs
    cal = cal or _cal()
    ds = ds or dq._load()
    if _rec(ds, sid) is None:
        raise LookupError("%s: no such security in the dataset" % sid)
    return [StoreRecord(sid, s, ds, cal, progress) for s in largest_first(cal, cs.sizes())]


def named_records(ticker, ds=None, cal=None, progress=None):
    """A ticker's records as the broker and the ledger say it (NamedRecord), the largest size first."""
    import candle_store as cs
    cal = cal or _cal()
    ds = ds or dq._load()
    return [NamedRecord(ticker, s, ds, cal, progress) for s in largest_first(cal, cs.sizes())]


def _empty_rows(flow=False, ok=False):
    out = {"start": np.empty(0, dtype=np.int64), "end": np.empty(0, dtype=np.int64)}
    for f in FIELDS + (("mfv", "lit") if flow else ()):
        out[f] = np.empty(0)
    if ok:
        out["ok"] = np.empty(0, dtype=bool)
    return out


class Cover:
    """The best stored candles for the trading days k0..k1 (`cols`, in time order) and how far each of those days is seen (`seen[k - k0]`,
    Record.seen: of the record that gave the day's candles; of a day none holds, the furthest any record whose candles fit has seen it)."""

    def __init__(self, cols, seen, k0):
        self.cols, self.seen, self.k0 = cols, seen, k0


def cover(records, size, cal, k0, k1):
    """THE BEST STORED CANDLES FOR EACH TRADING DAY k0..k1: of the records whose candles lie inside candles of `size` (exchange_time.nests),
    for each day the largest that holds it (a week from its 1-day candles, today from its 1-minute ones while no 1-day candle of it is held).
    `records` the largest first. A Cover: the columns {start, end, o h l c v vw n, fed}, in time order, and how far each day is seen."""
    rest = set(range(k0, k1 + 1))
    parts = []
    seen = np.full(max(0, k1 - k0 + 1), NEVER, dtype=np.int64)
    for r in records:
        if not rest:
            break
        if not XT.nests(cal, r.size, size):
            continue
        a, b = min(rest), max(rest)
        hd = r.held(a, b, rest)
        have = hd & rest
        ks = np.arange(a, b + 1)
        sn = r.seen(a, b, hd)
        open_ = np.isin(ks, np.fromiter(rest, dtype=np.int64, count=len(rest)))
        mine = np.isin(ks, np.fromiter(have, dtype=np.int64, count=len(have)))
        seg = seen[a - k0:b - k0 + 1]
        seen[a - k0:b - k0 + 1] = np.where(mine, sn, np.where(open_, np.maximum(seg, sn), seg))   # a day no record holds: the furthest any has seen it
        if not have:
            continue
        got = r.read(min(have), max(have))
        parts.append(_take(got, np.isin(XT.days_of(cal, got["start"]), np.fromiter(have, dtype=np.int64))))
        rest -= have
    parts = [p for p in parts if len(p["start"])]
    if not parts:
        return Cover(_empty_rows(), seen, k0)
    out = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    return Cover(_take(out, np.argsort(out["start"], kind="stable")), seen, k0)


def uncovered(records, size, cal, k0, k1):
    """The trading rest k0..k1 the series has candles in that no record whose candles lie inside candles of `size` holds - its candles of
    `size` those rest cannot be built (the data they need does not exist; a day it did not trade is not one of them)."""
    rest = set(range(k0, k1 + 1))
    for r in records:
        if not rest:
            break
        if XT.nests(cal, r.size, size):
            rest -= r.held(min(rest), max(rest), rest)
    out = set()
    if rest:
        for r in records:
            if not XT.nests(cal, r.size, size):
                got = r.read(min(rest), max(rest))
                out |= set(XT.days_of(cal, got["start"]).tolist()) & rest
    return out


def _keys(cal, start, end, size, parts, pool):
    """Each stored candle's place: (the candle of `size` it lies in - start, end - and whether it is kept). A stored candle that lies
    inside one part of its trading day is kept only when that part is; one spanning parts (a whole trading day) always. `pool`: a
    stored candle inside the pre-market or the after-hours belongs to that part's one candle of the day."""
    pre, op, cl, post = XT.day_parts(cal)
    k = np.clip(XT.days_of(cal, start), 0, None)
    in_pre, in_post = end <= op[k], start >= cl[k]
    in_ses = (start >= op[k]) & (end <= cl[k])
    keep = np.where(in_pre, parts[0], np.where(in_post, parts[2], np.where(in_ses, parts[1], True)))
    s, e = XT.span_many(cal, start, size)
    if pool:
        s = np.where(in_pre, pre[k], np.where(in_post, cl[k], s))
        e = np.where(in_pre, op[k], np.where(in_post, post[k], e))
    return s, e, keep & (s >= 0)


def reduce(cov, size, cal, t0=None, t1=None, parts=SESSION, pool=False):
    """THE ONE REDUCER: the candles of `size` overlapping [t0, t1) (nanoseconds; None = open) from the stored candles of `cov` (cover's) -
    each by the rule: the first open, the highest high, the lowest low, the last close, the volume and trades summed, the VWAP weighted by
    volume over the candles that carry one (none when none does); a stored candle with no close is passed over; the parts of the trading day
    `parts` allows (`pool`: the pre-market and the after-hours one candle each a day). A series with its closes alone (a basket's line) has
    no open, high, low or VWAP: none comes out. Columns {start, end, o h l c v vw n, fed, ok} - `ok`: THE DATA REACHES ITS END (every
    trading day it spans seen whole, its last one up to the candle's end: cov.seen) - a candle is known once its end has passed and it is ok."""
    got = cov.cols
    t0 = -1 if t0 is None else int(t0)
    t1 = np.iinfo(np.int64).max if t1 is None else int(t1)
    s, e, keep = _keys(cal, got["start"], got["end"], size, parts, pool)
    keep &= ~np.isnan(got["c"])                              # a stored candle with no close is no candle
    keep &= (e > t0) & (s < t1)
    idx = np.flatnonzero(keep)
    if not len(idx):
        return _empty_rows(ok=True)
    S, E = s[idx], e[idx]
    first = np.flatnonzero(np.r_[True, S[1:] != S[:-1]])
    last = np.r_[first[1:], len(idx)] - 1
    vraw = got["v"][idx]
    v = np.nan_to_num(vraw, nan=0.0)
    vw = got["vw"][idx]
    hasw = ~np.isnan(vw) & (v > 0)
    wsum = np.add.reduceat(np.where(hasw, vw * v, 0.0), first)
    wvol = np.add.reduceat(np.where(hasw, v, 0.0), first)
    hasv = np.add.reduceat((~np.isnan(vraw)).astype(np.int64), first) > 0   # a volume none of its candles carries is unknown, never 0
    return {"ok": _reaches(cov, cal, S[first], E[first]), "start": S[first], "end": E[first], "o": got["o"][idx][first], "c": got["c"][idx][last],
            "h": np.maximum.reduceat(got["h"][idx], first), "l": np.minimum.reduceat(got["l"][idx], first),
            "v": np.where(hasv, np.add.reduceat(v, first), np.nan), "vw": np.where(wvol > 0, wsum / np.where(wvol > 0, wvol, 1.0), np.nan),
            "n": np.add.reduceat(np.nan_to_num(got["n"][idx], nan=0.0), first)}


def _reaches(cov, cal, S, E):
    """For candles [S, E): does the data reach each one's end - every trading day before its last seen whole, its last up to E?"""
    post = XT.day_parts(cal)[3]
    n = len(cov.seen)
    if not n:
        return np.zeros(len(S), dtype=bool)
    ks = np.clip(XT.days_of(cal, S) - cov.k0, 0, n - 1)
    ke = np.clip(XT.days_of(cal, E - 1) - cov.k0, 0, n - 1)
    whole = cov.seen >= post[cov.k0:cov.k0 + n]
    short = np.r_[0, np.cumsum(~whole)]                        # days not seen whole, counted up to each day
    return (short[ke] - short[ks] == 0) & (cov.seen[ke] >= E)


def days_for(cal, size, t0=None, t1=None):
    """The trading days (k0, k1) the candles of `size` overlapping [t0, t1) are read whole from: the days of the stretch, widened to the
    whole candles at its ends; no candle exists after today."""
    pre, _op, _cl, post = XT.day_parts(cal)
    t0 = 0 if t0 is None else int(t0)
    t1 = int(post[-1]) if t1 is None else int(t1)
    k0 = int(np.searchsorted(post, t0, side="right"))
    k1 = int(np.searchsorted(pre, t1, side="left")) - 1
    if k1 < k0:
        return k0, k1
    a = XT.span(cal, max(t0, int(pre[k0])), size)            # the candles overlapping the stretch, each read whole
    z = XT.span(cal, min(t1, int(post[k1])) - 1, size)
    if a is not None:
        k0 = min(k0, int(XT.days_of(cal, [a[0]])[0]))
    if z is not None:
        k1 = max(k1, int(XT.days_of(cal, [z[1] - 1])[0]))
    return k0, min(k1, bisect.bisect_right(cal.dates, XT.today()) - 1)


def rows(sid, size, t0=None, t1=None, parts=SESSION, pool=False, flow=False, progress=None):
    """THE ONE ACCESSOR (2026-10-11: a candle is one concept at every size): a security's candles of `size` overlapping the
    moments [t0, t1) (nanoseconds; None = open), each built whole by the one reducer from the best stored candles for its days (cover: the
    security's records in the store - its names, its splits; the session under way is the store's own tail, the feed's reply added to
    the one format - 2026-10-13). Columns {start, end (nanoseconds), o h l c, v (shares), vw, n}; `flow`: also mfv, lit (shares) - the
    money-flow volume and the volume of the candle's own FLOW_SIZE candles with a range, NaN where it has none."""
    cal = _cal()
    ds = dq._load()
    recs = store_records(sid, ds, cal, progress)
    k0, k1 = days_for(cal, size, t0, t1)
    if k1 < k0:
        return _empty_rows(flow, ok=True)
    out = reduce(cover(recs, size, cal, k0, k1), size, cal, t0, t1, parts, pool)
    if flow:
        out = dict(out)
        fl = cover(recs, FLOW_SIZE, cal, k0, k1).cols        # the candle's own FLOW_SIZE candles, whichever stored candles built its prices
        fs, _fe, fkeep = _keys(cal, fl["start"], fl["end"], size, parts, pool)
        h_, l_, c_, v_ = fl["h"], fl["l"], fl["c"], fl["v"]
        fm = fkeep & ~(np.isnan(h_) | np.isnan(l_) | np.isnan(c_) | np.isnan(v_)) & (v_ > 0) & (h_ > l_)
        n_ = len(out["start"])
        at = np.searchsorted(out["start"], fs[fm])
        ok = (at < n_) & (out["start"][np.clip(at, 0, max(n_ - 1, 0))] == fs[fm]) if n_ else np.zeros(int(fm.sum()), dtype=bool)
        mfm = ((c_[fm] - l_[fm]) - (h_[fm] - c_[fm])) / (h_[fm] - l_[fm]) * v_[fm]
        mfv = np.bincount(at[ok], weights=mfm[ok], minlength=n_)
        lit = np.bincount(at[ok], weights=v_[fm][ok], minlength=n_)
        has = np.bincount(at[ok], minlength=n_) > 0
        out["mfv"], out["lit"] = np.where(has, mfv, np.nan), np.where(has, lit, np.nan)
    return out


def under(sid, size, t0=None, t1=None, parts=SESSION, progress=None):
    """THE FINEST CANDLES UNDER A SECURITY'S CANDLES OF `size` over the moments [t0, t1) (2026-10-12, the profile column's one rule): for
    each trading day the finest record that fits inside candles of `size` and holds the day (cover over the records finest first: the
    minutes where they exist, else the day's own candle; a day the store lacks asked as the accessor asks), its splits applied, the parts of
    the day asked - the candles themselves, never assembled. Columns as cover's."""
    cal = _cal()
    recs = store_records(sid, dq._load(), cal, progress)
    k0, k1 = days_for(cal, size, t0, t1)
    if k1 < k0:
        return _empty_rows()
    got = cover(list(reversed(recs)), size, cal, k0, k1).cols
    _s, _e, keep = _keys(cal, got["start"], got["end"], size, parts, False)
    lo = -1 if t0 is None else int(t0)
    hi = np.iinfo(np.int64).max if t1 is None else int(t1)
    return _take(got, keep & (got["end"] > lo) & (got["start"] < hi) & ~np.isnan(got["c"]))


def empty_before(first_ms, size, t0, eth="0"):
    """THE TIME BEFORE A SERIES' FIRST CANDLE, LAID OUT AS ITS CANDLES ARE (2026-10-12, after a drag measured empty time in a
    guessed candle length and stretched the window): the one cut's stretches of `size` from the moment t0 (ns) to the first candle's start
    (epoch ms), over the parts of the day the chart shows, pooled as the candles are - the chart's empty slots. [(start ms, end ms)], in
    order; none when t0 is open or not before the first candle."""
    if t0 is None or first_ms is None:
        return []
    first = int(first_ms) * 1_000_000
    if int(t0) >= first:
        return []
    cal = _cal()
    parts, pool = parts_of_eth(eth)
    sp = XT.spans(cal, int(t0), first, size, parts)
    if not sp:
        return []
    st = np.array([a for a, _b in sp], dtype=np.int64)
    en = np.array([b for _a, b in sp], dtype=np.int64)
    s, e, keep = _keys(cal, st, en, size, parts, pool)
    return sorted({(int(a) // 1_000_000, int(b) // 1_000_000) for a, b, k in zip(s.tolist(), e.tolist(), keep.tolist()) if k and b <= first})


def candles(ticker, res="1D", t0=None, t1=None, eth="0", flow=False, progress=None, own=None, forming=True):
    """A SECURITY'S CANDLES OF ANY SIZE for the chart, the indicators, the engine (2026-10-11: one path for every size): the one
    accessor's candles over the moments [t0, t1) (nanoseconds; None = open) as dicts, the same at every size - t, tEnd (start and end,
    the chart's epoch-ms), key (its start), date / dateStart (the trading day it ends / starts in), di / diStart (their index in the
    dataset's calendar, None where it has none), o h l c, v (millions of shares - the candle service's one unit), vw, n, label, forming
    (A CANDLE UNDER WAY: its end still ahead of the clock - drawn with what is known so far and updated until its end passes, the
    2026-10-12 call, IBKR's way); `flow`: mfv, lit (millions) and offExchFrac (1 - lit / v: the off-exchange share). eth: the parts of the trading day (parts_of_eth). forming=False: THE SETTLED READ - never the feed, and only the
    candles whose last trading day the dataset's calendar holds (the engine, the trader and the picks decide on these alone).
    own=rspy|rall|rclu|rpair: the security's OWN-MOVES path under that lens (comove.py) - closes-only candles carrying its raw volume."""
    cal = _cal()
    if own is not None:
        import comove                                          # (comove imports this module: resolved lazily, never at import time)
        out = comove.own_candles(ticker, own, res, t0, t1, progress)
        if flow and out:
            raw = {c["t"]: c for c in candles(ticker, res, t0, t1, eth, True, progress, forming=False)}
            for c in out:
                r = raw.get(c["t"]) or {}
                c["mfv"], c["lit"], c["offExchFrac"] = r.get("mfv"), r.get("lit"), r.get("offExchFrac")
        return out
    parts, pool = parts_of_eth(eth)
    out = dicts(rows(ticker, res, t0, t1, parts, pool, flow, progress=progress), cal, flow)
    if not forming:
        out = [c for c in out if c["di"] is not None]
    return out


def session_flow(ticker, start, end, rth=True, progress=None):
    """A SECURITY's money flow per trading day over the dates [start, end]: [{d, mfv, vol}] - each day's candle's flow (rows() with flow:
    the money-flow volume and the volume of its own minutes), the security's splits applied. Dates come in (the treemap's measures)."""
    t0, t1 = XT.stretch(_cal(), start, end)
    out = []
    for c in candles(ticker, "1D", t0, t1, "0" if rth else "1", True, progress, forming=False):
        if c.get("lit") is not None:
            out.append({"d": c["date"], "mfv": c["mfv"] * 1e6, "vol": c["lit"] * 1e6})
    return out


def _split_marks(sid, ds=None):
    """The security's splits as [(the moment its first session's trading day begins - nanoseconds, factor)] - from its dataset record
    (build_dataset). An id the dataset lacks is refused (label_stretches)."""
    m = (ds or dq._load())["by_t"].get(sid)
    if m is None:
        raise LookupError("%s: no such security in the dataset" % sid)
    cal = _cal()
    return [(XT.stretch(cal, first, None)[0], float(f)) for first, f in (m.get("splits") or [])]


def _cal():
    return XT.Calendar.xnys()


_DI = {}


def _day_index(dates=None):
    """{date: its index in the dataset's calendar (`dates`; None: the loaded dataset's)}, kept while it is the same object."""
    dates = dq._load()["dates"] if dates is None else dates
    if _DI.get("of") is not dates:
        _DI["of"], _DI["map"] = dates, {d: k for k, d in enumerate(dates)}
    return _DI["map"]


def dicts(cols, cal=None, flow=False, dates=None):
    """THE ONE CANDLE AS A DICT, at every size (the chart's, the indicators', a line's): t, tEnd (its start and end, epoch-ms - the
    browser's clock), key (its start), date / dateStart (the trading days it ends / starts in), di / diStart (their index in the dataset's
    calendar, None where it has none), o h l c, v (millions of shares - the candle service's one unit), vw, n, label (the moment it
    starts, New York time, 'YYYY-MM-DD HH:MM' - what a person reads), forming (A CANDLE UNDER WAY: its end still ahead of the clock,
    whatever its numbers came from - the month on a weekend as much as the minute at 10:07); `flow`: mfv, lit (millions) and offExchFrac
    (1 - lit / v: the off-exchange share). A value the candle does not have is None - a line of closes alone has no open, high, low,
    volume or VWAP."""
    cal = cal or _cal()
    di = _day_index(dates)
    ks = XT.days_of(cal, cols["start"]).tolist()
    ke = XT.days_of(cal, cols["end"] - 1).tolist()
    st_ns, t_, te_ = cols["start"].tolist(), (cols["start"] // 1_000_000).tolist(), (cols["end"] // 1_000_000).tolist()
    o_, h_, l_, c_, vw_ = (cols[k].tolist() for k in ("o", "h", "l", "c", "vw"))
    v_, n_ = (cols["v"] / 1e6).tolist(), np.nan_to_num(cols["n"]).astype(np.int64).tolist()
    clock = XT.now_ns() // 1_000_000
    if flow:
        mf_, li_ = cols["mfv"].tolist(), cols["lit"].tolist()
    nn = lambda x: None if x != x else x
    dates = cal.dates
    out = []
    for j in range(len(t_)):
        d0, d1 = dates[ks[j]], dates[ke[j]]
        c = {"t": t_[j], "tEnd": te_[j], "key": t_[j], "date": d1, "dateStart": d0, "di": di.get(d1), "diStart": di.get(d0),
             "o": nn(o_[j]), "h": nn(h_[j]), "l": nn(l_[j]), "c": nn(c_[j]), "v": nn(v_[j]), "vw": nn(vw_[j]), "n": n_[j],
             "label": XT.wall(st_ns[j])}
        if te_[j] > clock:
            c["forming"] = True
        if flow:
            mf, li = mf_[j], li_[j]
            c["mfv"], c["lit"] = (None, None) if li != li else (mf / 1e6, li / 1e6)
            c["offExchFrac"] = None if (li != li or not c["v"]) else max(0.0, 1.0 - min(1.0, (li / 1e6) / c["v"]))
        out.append(c)
    return out


def known_before(src, dst):
    """The index of the last candle of `src` that ended by the time the first candle of `dst` begins (-1: none) - what lies before the
    chart. Every candle carries its own start and end."""
    if not dst:
        return -1
    j = -1
    for k, c in enumerate(src):
        if c["tEnd"] > dst[0]["t"]:
            break
        j = k
    return j


def known_index(src, dst):
    """READING ONE SERIES AT ANOTHER'S CANDLES (2026-10-06: an indicator on SPY or QQQ, or on another candle size, drawn on the
    chart): for each candle of `dst`, the index of the last candle of `src` that ended by its end - None while none has. One rule at every
    size: a candle is complete at its end (a week at the midnight after its last trading day)."""
    ends = [c["tEnd"] for c in src]
    out, j = [], -1
    for c in dst:
        while j + 1 < len(ends) and ends[j + 1] <= c["tEnd"]:
            j += 1
        out.append(j if j >= 0 else None)
    return out


def vwap_of(vw, v, where=""):
    """A CANDLE'S VWAP IS ITS TRADES' OR NOTHING (one place, 2026-10-03): the value when the candle has one; None
    for a candle with no trades (it is passed over); a candle that traded and has no VWAP breaks the data's own law - raised, never
    filled in by its close (none in the dataset: 0 of 24,584 records, 2026-10-03). `where` names the reader in the message."""
    if vw is not None and not (isinstance(vw, float) and math.isnan(vw)):
        return vw
    if v is not None and not (isinstance(v, float) and math.isnan(v)) and v > 0:
        raise ValueError("a candle that traded (volume %s) has no VWAP%s - the data's own law is broken; its close never stands in" % (v, (" - " + where) if where else ""))
    return None


DATASET_SIZE = XT.size_named(1, "day")              # the dataset holds one value per security per trading day: a line built from it is a record of this size


def group_index(ds, tickers, set_kind="sp500", floor=dq.FLOOR, hold=False, start=None):
    """The equal-weight, daily-rebalanced index of a GROUP of names (a treemap sector / co-move
    cluster header): base 100, over the dataset calendar. Each member's series is read through
    the universe mask (dq.umask — a name contributes only on days it is IN the universe: point-in-
    time, the same membership the treemap and every derivation use). Per date: the mean of member
    returns px[i]/px[i-1]-1 over members priced on both days; < 2 contributors is an honest null gap
    (compounding pauses and resumes from the held level, never a 1-stock "average"); the base bar
    (100) is the first date with >= 2 contributors. Returns [(di, level)] for dates with a level.
    Bit-for-bit the rule the old browser chartGroupAvg applied (its parity target).
    BOUGHT AND HELD (2026-10-04: the basket's actual value) when `hold`: equal dollars of every member priced and in the
    universe on the first day - `start`'s first date with >= 2 such members, else the first such date - and never a trade after:
    the level is 100 x the mean of each member's close / its close that day; a member that later leaves the universe is still held
    (its own closes), one that stops trading keeps its last close, one that lists later is not bought."""
    if hold:
        return _held_index(ds, tickers, set_kind, floor, start)
    D = len(ds["dates"])
    series = list(dq.member_closes(ds, tickers, set_kind, floor).values())
    out = []
    if len(series) < 2:
        return out
    P = np.vstack(series)                                        # members x dates
    prev, cur = P[:, :-1], P[:, 1:]
    ok = (prev > 0) & (cur > 0)
    with np.errstate(invalid="ignore", divide="ignore"):
        rets = np.where(ok, cur / prev - 1.0, np.nan)
    cnt = ok.sum(axis=0)
    mean = np.where(cnt > 0, np.nansum(np.where(ok, rets, 0.0), axis=0) / np.maximum(cnt, 1), np.nan)
    v = None
    for i in range(1, D):
        if cnt[i - 1] >= 2:
            if v is None:
                v = 100.0
                out.append((i - 1, 100.0))                     # base bar
            v *= 1.0 + float(mean[i - 1])
            out.append((i, v))
    return out


def basket_session(names, ref, mins, slots, lvl_prev=None, base=None, close_level=None):
    """ONE SESSION OF A BASKET, CANDLE BY CANDLE (pure, 2026-10-07; in moments 2026-10-11): [(start, value)] for the session's candles
    starting at `slots` (in order). A member's price at a candle is its last trade by then - `mins[member]` = [(the start of the stored
    candle it traded in, close)] chronological - and before its first trade of the session `ref[member]` (its last price before the
    session). Equal-weight (`base` None): `lvl_prev` (the line at the previous close) x the mean of price / ref over the members with a
    ref - fewer than 2: no value, the trading day's rule; bought and held (`base` = {member: its purchase price}): 100 x the mean of price
    / base over them. Nothing after a candle is read for it. The values end at the last candle a member traded in (a session under way has
    nothing after now); `close_level` (the members' official closes, known at the close) is the session's last candle when given."""
    names = [n for n in names if ref.get(n) is not None and ref[n] > 0]
    if (base is None and (len(names) < 2 or lvl_prev is None)) or (base is not None and not names) or not slots:
        return []
    px = {n: ref[n] for n in names}
    seq = sorted((m, n, c) for n in names for (m, c) in mins.get(n, []) if slots[0] <= m <= slots[-1] and c is not None and c > 0)
    top = slots[-1] if close_level is not None else (seq[-1][0] if seq else None)
    if top is None:
        return []
    out, j = [], 0
    for m in slots:
        if m > top:
            break
        while j < len(seq) and seq[j][0] <= m:
            px[seq[j][1]] = seq[j][2]
            j += 1
        if base is None:
            out.append((m, lvl_prev * sum(px[n] / ref[n] for n in names) / len(names)))
        else:
            out.append((m, 100.0 * sum(px[n] / base[n] for n in names) / len(names)))
    if close_level is not None and out and out[-1][0] == slots[-1]:
        out[-1] = (slots[-1], close_level)
    return out


def group_finest(ds, tickers, set_kind, floor, base, start, end, hold=False):
    """THE BASKET'S VALUE AT EACH OF ITS MEMBERS' STORED CANDLES OF THE FINEST SIZE (2026-10-07; one record 2026-10-11): (that size, columns
    {start, end, c}) over the regular sessions from `start` to `end` (dates) after the group's base close, on its line's own scale
    (group_levels from `base`): each session by basket_session - equal-weight from the previous close's level over the members priced (and
    in the universe) that close, bought and held over the members bought at the base close (each from its last close before the session) -
    every member read once through the one accessor (its names, its splits, the regular session), the session's last candle its trading
    day's point."""
    cal = _cal()
    size = FINEST                                             # the members' finest prices (a fact of the world)
    dates = ds["dates"]
    empty = (size, {"start": np.empty(0, dtype=np.int64), "end": np.empty(0, dtype=np.int64), "c": np.empty(0)})
    levels = group_levels(ds, tickers, set_kind, floor, hold, base)
    if not levels:
        return empty
    lv = {dates[di]: v for di, v in levels}
    first = base or next((d for d in cal.dates if d > dates[levels[0][0]]), None)   # inside the day the line runs from its base day's open (2026-10-11), a line with no base from the session after its first close
    sess = [d for d in cal.dates if first is not None and d >= first and start <= d <= end]
    if not sess:
        return empty
    di = {d: k for k, d in enumerate(dates)}
    prev_di = lambda d: (lambda k: k if k >= 0 else None)(bisect.bisect_left(dates, d) - 1)   # the last dataset session before d
    t0, t1 = XT.stretch(cal, sess[0], sess[-1])
    mins = {t: {} for t in tickers}
    for t in tickers:
        cols = rows(t, size, t0, t1, SESSION)                 # the regular session's: every candle inside one
        for m, k, c in zip(cols["start"].tolist(), XT.days_of(cal, cols["start"]).tolist(), cols["c"].tolist()):
            mins[t].setdefault(cal.dates[k], []).append((m, None if c != c else c))
    if hold:
        hb = _held_basket(ds, tickers, set_kind, floor, base)
        if hb is None:
            return empty
        _t0, bought, basepx, own = hb
    inside = dq.member_closes(ds, tickers, set_kind, floor)
    out = []
    for d in sess:
        p = prev_di(d)
        if p is None:
            continue
        slots = [s for s, _e in XT.spans(cal, cal.open(d), cal.close(d), size, SESSION)]
        if hold and base and d >= base:                   # held from the base day's open on; before it the past's equal-weight rule (group_levels)
            ref = {}
            for t in bought:
                ks = [k for k in range(p, -1, -1) if own[t][k] > 0][:1]
                ref[t] = float(own[t][ks[0]]) if ks else None
            vals = basket_session(bought, ref, {t: mins[t].get(d, []) for t in bought}, slots, base=basepx, close_level=lv.get(d) if d in di else None)
        else:
            ref = {t: float(inside[t][p]) for t in tickers if inside[t][p] > 0}
            vals = basket_session(list(ref), ref, {t: mins[t].get(d, []) for t in ref}, slots, lvl_prev=lv.get(dates[p]), close_level=lv.get(d) if d in di else None)
        out += vals
    if not out:
        return empty
    s = np.array([m for m, _v in out], dtype=np.int64)
    return size, {"start": s, "end": XT.span_many(cal, s, size)[1], "c": np.array([v for _m, v in out], dtype=np.float64)}


class _LineFinest(Record):
    """A basket's line at its members' finest stored size, worked out on first ask for the days asked (group_finest) and kept per day: the
    trading days with a value are the days it holds - inside the dataset's days only those the line has a day value on (`days`, calendar
    indexes: the members it averages are the same - fewer than two priced, no value either way), and past them the session under way."""

    def __init__(self, ds, tickers, set_kind, floor, base, hold, cal, days):
        self.args = (ds, tickers, set_kind, floor, base)
        self.hold, self.cal = hold, cal
        self.size = FINEST                                    # the members' finest prices (a fact of the world)
        k_from = bisect.bisect_left(cal.dates, base) if base else (min(days) + 1 if days else 0)   # its base day (bought at the open: group_finest), a line with no base from the session after its first close
        self._days = {k for k in days if k >= k_from}
        self._after = bisect.bisect_right(cal.dates, ds["dates"][-1]) if ds["dates"] else 0   # the first trading day past the dataset's
        self._by_day = {}                                     # calendar index -> its columns (empty: no value that day)

    def _ensure(self, k0, k1):
        missing = [k for k in range(k0, k1 + 1) if k not in self._by_day and (k in self._days or k >= self._after)]
        if not missing:
            return
        ds, tickers, set_kind, floor, base = self.args
        _size, cols = group_finest(ds, tickers, set_kind, floor, base, self.cal.dates[missing[0]], self.cal.dates[missing[-1]], self.hold)
        r = Rows(self.size, cols, self.cal)
        for k in missing:
            self._by_day[k] = r.read(k, k)

    def held(self, k0, k1, want=None):
        self._ensure(k0, k1)
        return {k for k in range(k0, k1 + 1) if k in self._by_day and len(self._by_day[k]["start"])}

    def read(self, k0, k1):
        self._ensure(k0, k1)
        parts = [self._by_day[k] for k in range(k0, k1 + 1) if k in self._by_day and len(self._by_day[k]["start"])]
        if not parts:
            return _empty_rows()
        return {f: np.concatenate([p[f] for p in parts]) for f in parts[0]}

    def first(self):
        return min(self._days) if self._days else (self._after if self._after < len(self.cal.dates) else None)

    def files(self):
        """Its members' files: the line inside the day is worked out from their candles."""
        ds, tickers = self.args[0], self.args[1]
        out = set()
        for t in tickers:
            for r in store_records(t, ds, self.cal):
                out |= r.files()
        return out

    def seen(self, k0, k1, held):
        """Worked out from its members' candles: a day the dataset holds whole; the session under way (after the dataset's last day) up
        to the end of its last candle."""
        out = np.full(k1 - k0 + 1, WHOLE, dtype=np.int64)
        last = self.args[0]["dates"][-1]
        for k in held:
            got = self._by_day.get(k)
            if self.cal.dates[k] > last and got is not None and len(got["start"]):
                out[k - k0] = int(got["end"].max())
        return out


def line_records(levels, dates, cal=None, finest=None, vols=None):
    """A LINE AS RECORDS (2026-10-11: a basket's or an own-moves line is built at every size by the one reducer, as a security is): its
    value each trading day - `levels` [(the dataset's day index, level)], `vols` its volume per day index (None: none) - a record of the
    dataset's size, closes alone; `finest`, when given, its record inside the trading day (a basket's: _LineFinest)."""
    cal = cal or _cal()
    rows_ = [{"date": dates[di], "c": lvl, "v": None if vols is None else vols[di]} for di, lvl in levels if cal.has(dates[di])]
    recs = [Rows.of(DATASET_SIZE, rows_, cal)]
    return recs + ([finest] if finest is not None else [])


def line_candles(records, size, cal=None, t0=None, t1=None, dates=None):
    """A line's candles of `size` over the moments [t0, t1) (nanoseconds; None: open) as the one candle dict, closes alone."""
    cal = cal or _cal()
    k0, k1 = days_for(cal, size, t0, t1)
    if k1 < k0:
        return []
    return dicts(reduce(cover(records, size, cal, k0, k1), size, cal, t0, t1, EVERY_PART), cal, dates=dates)


def closes_candles(dates, levels, size, t0=None, t1=None, vols=None):
    """CLOSES-ONLY candles for a derived series kept one value a trading day (an own-moves residual path): levels = [(di, level)] on the
    dataset calendar - a derived close has no open, high, low or VWAP (unknown, not zero and not "= close": the client draws a line);
    `vols` (per day index, None allowed) its volume - an own-moves path is one stock's sessions and their traded volume is a raw fact.
    Built at `size` by the one reducer (line_records, line_candles)."""
    return line_candles(line_records(levels, dates, vols=vols), size, t0=t0, t1=t1, dates=dates)


def group_records(ds, tickers, set_kind, floor, hold=False, base=None):
    """A group's line as records: its value each trading day with its past (group_levels) and, inside the trading day, its value at the
    members' finest stored candles from the session after its base close (built when asked)."""
    cal = _cal()
    levels = group_levels(ds, tickers, set_kind, floor, hold, base)
    days = {cal.index(ds["dates"][di]) for di, _v in levels if cal.has(ds["dates"][di])}
    return line_records(levels, ds["dates"], cal, finest=_LineFinest(ds, tickers, set_kind, floor, base, hold, cal, days))


def group_candles(ds, tickers, set_kind, floor, res, t0=None, t1=None, hold=False, base=None):
    """Candles for a group index, closes only, at any size: re-based at 100 on `base`'s close (a cluster chart
    begins the day after its clustering window, the first day the membership was knowable), where the bought-and-held basket (`hold`)
    is bought; the moments [t0, t1) the window, as for a stock - built from the group's records by the one reducer."""
    return line_candles(group_records(ds, tickers, set_kind, floor, hold, base), res, t0=t0, t1=t1, dates=ds["dates"])


def _held_basket(ds, tickers, set_kind, floor, start):
    """THE BOUGHT-AND-HELD PURCHASE (one definition - the daily line and its minutes): (t0 - the purchase session's index, the members
    bought - opened, priced and in the universe that day, their purchase prices - THE SESSION'S OPENS (a basket is
    bought at the open of the candle after the last one it was chosen from) - every member's own closes after it) or None."""
    D = len(ds["dates"])
    inside = dq.member_closes(ds, tickers, set_kind, floor)          # who is in the universe, priced, on the purchase day
    opens = dq.member_opens(ds, tickers, set_kind, floor)
    own = dq.member_closes(ds, tickers, "full", floor)               # every member's own closes after it (held whatever the universe does)
    k0 = 0 if start is None else next((k for k, d in enumerate(ds["dates"]) if d >= start), D)
    for k in range(k0, D):
        priced = [t for t, px in inside.items() if px[k] > 0 and opens[t][k] > 0]
        if len(priced) >= 2:
            return k, priced, {t: opens[t][k] for t in priced}, own
    return None


def _held_index(ds, tickers, set_kind, floor, start):
    """The bought-and-held basket (group_index's `hold`): [(di, level)] from its purchase day."""
    D = len(ds["dates"])
    hb = _held_basket(ds, tickers, set_kind, floor, start)
    if hb is None:
        return []
    t0, bought, base, own = hb
    last = dict(base)
    out = []
    for k in range(t0, D):
        for t in bought:
            v = own[t][k]
            if v > 0:
                last[t] = v
        out.append((k, 100.0 * sum(last[t] / base[t] for t in bought) / len(bought)))
    return out


def group_levels(ds, tickers, set_kind, floor, hold=False, base=None):
    """A GROUP'S LINE WITH ITS PAST (2026-10-08: the prices and swings before a basket existed are not forward-looking - only
    trading there would be): [(di, level)] at each trading day's close over the whole calendar - the equal-weight index of the members'
    moves - reading 100 AT `base`'s OPEN (2026-10-11: the open of the candle after the last one it was chosen from): bought and
    held (`hold`) at that open, the past before it the equal-weight index meeting it at the first close; rebalanced, scaled so its value
    at that open - the previous close's level times the mean of the members' open / previous close, the rule its candles inside the day
    follow (basket_session) - is 100. Nothing of the past is traded: the engine refuses the group before the moment its members were
    chosen (timeline.Source.born)."""
    eq = group_index(ds, tickers, set_kind, floor, hold=False)
    if not base:
        return eq
    dates = ds["dates"]
    k0 = bisect.bisect_left(dates, base)
    if hold:
        held = group_index(ds, tickers, set_kind, floor, hold=True, start=base)
        if not held:
            return []
        ref = dict(eq).get(held[0][0])
        past = [(di, v * held[0][1] / ref) for di, v in eq if di < held[0][0]] if ref else []   # the past meets the bought line at its first close
        return past + held
    lv = dict(eq)
    b = next((di for di, _v in eq if di >= k0), None)
    if b is None:
        return eq
    at_open = lv[b]
    if b - 1 in lv:                                         # the line's value at the base day's open: the previous close's level x the mean of open / previous close
        cl, op = dq.member_closes(ds, tickers, set_kind, floor), dq.member_opens(ds, tickers, set_kind, floor)
        r = [op[t][b] / cl[t][b - 1] for t in cl if cl[t][b - 1] > 0 and op[t][b] > 0 and cl[t][b] > 0]
        if len(r) >= 2:
            at_open = lv[b - 1] * sum(r) / len(r)
    return [(di, 100.0 * (v / at_open)) for di, v in eq]


def label_stretches(sid, start, end, ds=None):
    """A security (its permanent id) + a date range -> [(the ticker Polygon knows it by, from, to)], in time order: the record's
    `labels` (build_dataset: the ticker the security carried, and when) clipped to the range. A security's candles begin on its first day
    in the data (2026-10-11: nothing before it exists in our world - a read with no start asked Polygon for every day back to 2000); the
    last label of a security that HOLDS its ticker runs on past the dataset's last session (today's candles are its own); one whose
    ticker another took does not. An id the dataset lacks is refused - a ticker is never read in its place (2026-10-08)."""
    ds = ds or dq._load()
    m = ds["by_t"].get(sid)
    if m is None:
        raise LookupError("%s: no such security in the dataset" % sid)
    out = []
    labels = m["labels"]; holds = bool(m.get("holder"))
    for k, (lab, a, b) in enumerate(labels):
        hi = None if (holds and k == len(labels) - 1) else b     # the holder's last label is open to the right
        s_ = start if (start is not None and start > a) else a
        e_ = end if (hi is None or (end is not None and end < hi)) else hi
        if s_ is not None and e_ is not None and s_ > e_:
            continue
        out.append((lab, s_, e_))
    return out


def series_clock(name, ds=None):
    """THE CLOCK OF A SERIES (2026-10-13, after a 6M window of Sealed Air - taken private in April - was laid from the market's newest slot
    and held its last week alone): the moment a series' time has reached, which its newest candle is laid from. A security whose listing
    is active runs on the wall clock (its newest candle is the slot under way, filled by the delayed feed); one whose life has ended
    (world.facts life: the listing inactive in its reference record, or its ticker carried by a later security) stopped at the end of its
    life - its newest candle is its last. A series that is no security (a group's line) runs on the clock. Nanoseconds."""
    now = XT.now_ns()
    m = (ds or dq._load())["by_t"].get(name) if name else None
    end = m["life"][1] if m is not None else None
    return now if end is None else min(now, int(end))


# ---------------------------------------------------------------- A SECURITY'S MINUTES - the one door (2026-10-02)


FIELDS = ("o", "h", "l", "c", "v", "vw", "n")
_ASKING = {}                                    # (size, scope) -> the lock its on-demand asks are made under: two requests for one cold name ask once
_ASKING_GUARD = threading.Lock()


def _held(size, scope, a, b, progress=None):
    """THE ON-DEMAND ASK (2026-10-08): the sessions a..b of `scope` the archive does not hold settled, asked of Polygon now and kept as
    sent (ingest.sync_candles - one ask per month, several at once); a name in the kept set is already there and asks nothing. Only what is
    MISSING: asking again (the periodic check) is the data worker's, never a reader's wait."""
    import ingest
    with _ASKING_GUARD:
        lk = _ASKING.setdefault((size, scope), threading.Lock())
    with lk:
        if ingest.candle_work(size, [(scope, a, b)], kinds=("missing",)):
            prog = (lambda k, n, ph: progress(k, n)) if progress is not None else None
            ingest.sync_candles(size, [(scope, a, b)], progress=prog, budget=10 ** 9, kinds=("missing",))


def _live(size, scope):
    """THE SESSION UNDER WAY ASKED (2026-10-13): when the record's file has no tail of the trading day under way, or one asked longer ago
    than the feed's candle length, the feed's reply for that day's candles of the record - a name's own, or the whole market's one reply -
    is written into the store as the file's tail (ingest.live_tail); one ask per record at a time. A feed error leaves the tail as it
    was (the reader reads what the store holds). Returns the trading day under way as the store labels it."""
    import candle_store as cs
    import ingest
    ny = XT.wall(XT.now_ns() - arc.FEED_DELAY)[:10]                  # the trading day the feed's reach lies in
    fresh = lambda: (lambda tl: tl is not None and tl[0] == ny and XT.now_ns() - tl[2] <= FEED_LEN)(cs.tail_of(size, scope))
    if fresh():
        return ny
    with _ASKING_GUARD:
        lk = _ASKING.setdefault(("live", size, scope), threading.Lock())
    with lk:
        if not fresh():
            try:
                ingest.live_tail(size, scope, _cal())
            except Exception:
                pass
    return ny


def live_ahead(sids, size, workers=16):
    """THE SESSION UNDER WAY FOR MANY NAMES AT ONCE (2026-10-13): for each name, the record a read of `size` will take the day from (the
    largest whose size nests in it) has its tail asked, several at once - a set's matrix over a stretch reaching now asks this first, so
    500 names cost seconds rather than a feed ask apiece in turn. Names kept as whole-market replies share the market's one reply."""
    from concurrent.futures import ThreadPoolExecutor
    import candle_store as cs
    ds = dq._load()
    cal = _cal()
    sizes = largest_first(cal, cs.sizes())
    jobs = []
    for sid in sids:
        m = _rec(ds, sid)
        lab = dq.ticker_now(m) if m is not None else None
        if not lab:
            continue
        for r_size in sizes:
            if XT.nests(cal, r_size, size):
                jobs.append((r_size, lab.replace("-", ".")))
                break
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(lambda j: _live(*j), jobs))


def _accessor_selftest(chk):
    """THE ONE ACCESSOR on a world built by hand (2026-10-11): a temporary archive and store, Polygon's replies written as it sends
    them, the dataset faked - rows() and candles() read it through every real step. Answers worked out by hand."""
    import json
    import tempfile
    import candle_store as cs
    import paths as _p
    cal = _cal()
    td = Path(tempfile.mkdtemp(prefix="orchard-accessor-"))
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], XT.today, XT.now, globals()["_live"])
    week = ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08"]
    one = XT.span(cal, XT.parts_ns(cal, week[0])[1], "1m")
    M1 = one[1] - one[0]                                      # a minute, as the one cut measures it
    MS = 1_000_000

    def session(day, base, scope_rows=None):                  # a session's minutes: a cent up a minute from base, volume 100 + k, VWAP inside
        _pre, op, cl, _post = XT.parts_ns(cal, day)
        out, k, t = [], 0, op
        while t < cl:
            o = round(base + 0.01 * k, 6)
            out.append({"t": t // MS, "o": o, "h": round(o + 0.02, 6), "l": round(o - 0.02, 6), "c": round(o + 0.01, 6), "v": 100.0 + k, "vw": round(o + 0.005, 6), "n": 2})
            t += M1
            k += 1
        return out

    def bar(day, hhmm, c, h=None):                           # one minute at a wall-clock time
        return {"t": XT.et(day, hhmm) // MS, "o": c, "h": (c + 0.5) if h is None else h, "l": c - 0.5, "c": c, "v": 10.0, "vw": c, "n": 1}

    def rep(size, scope, frm, to, results):
        t = arc.settled_at(XT.session_on_or_before(to, cal), cal) // XT.NS + 60 + 7 * 24 * 3600   # asked (epoch seconds) a week after its last session: every one it covers settled
        return {"size": size, "scope": scope, "url": "rig", "asked": {"from": frm, "to": to}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": results}).encode()]}

    def official(T, day, i):                                   # Polygon's day record: numbers of its own (the auctions, the full volume)
        return {"T": T, "t": XT.parts_ns(cal, day)[2] // MS, "o": 50.0 + i, "h": 60.0 + i, "l": 40.0 + i, "c": 55.0 + i, "v": 1_000_000.0 + i, "vw": 52.0 + i, "n": 1000}

    def by_hand(rs):                                           # the reducer's rule over Polygon dicts
        v = sum(r["v"] for r in rs)
        return (rs[0]["o"], max(r["h"] for r in rs), min(r["l"] for r in rs), rs[-1]["c"], v / 1e6, sum(r["vw"] * r["v"] for r in rs) / v)

    def vals(c):
        return (c["o"], c["h"], c["l"], c["c"], c["v"], c["vw"])

    def near(a, b):
        return len(a) == len(b) and all(abs(x - y) <= 1e-9 * max(1.0, abs(y)) for x, y in zip(a, b))
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        globals()["_held"] = lambda size, scope, a, b, progress=None: None     # nothing asked of Polygon: the world is what was written
        fri = session(week[4], 70.0)
        days_t = [session(d, 30.0 + 2 * i) for i, d in enumerate(week[:4])]
        early_late = [bar(week[0], "03:59", 29.0), bar(week[0], "20:05", 31.0)]   # inside the trading day, outside the session
        arc.add(rep("1minute", "T", "2024-03-01", "2024-03-31", sorted(sum(days_t, []) + fri + early_late, key=lambda r: r["t"])))
        for i, d in enumerate(week[:4]):                       # the whole market's day records Monday to Thursday; Friday's not yet held
            arc.add(rep("1day", pf.MARKET, d, d, [official("T", d, i), official("CPN", d, 100 + i), official("CpN", d, 200 + i)]))
        rec = {"t": "T", "label": "T", "holder": False, "labels": [["T", week[0], week[4]]], "first": 0, "last": 3, "splits": []}
        recs = {"T": rec,
                "CPN@x": {"t": "CPN@x", "label": "CPN", "holder": False, "labels": [["CPN", week[0], week[3]]], "first": 0, "last": 3, "splits": []},
                "CpN@x": {"t": "CpN@x", "label": "CpN", "holder": False, "labels": [["CpN", week[0], week[3]]], "first": 0, "last": 3, "splits": []}}
        dq._load = lambda: {"dates": week[:4], "by_t": recs, "recs": list(recs.values())}
        wk = XT.stretch(cal, week[0], week[4])
        d1 = candles("T", "1D", *wk)
        stretch_of = [(XT.parts_ns(cal, d)[0] // MS, XT.parts_ns(cal, d)[3] // MS) for d in week]
        chk("THE ONE ACCESSOR, a trading day: Monday to Thursday Polygon's own day records (numbers of their own), Friday - no day record held - "
            "its session's minutes by the reducer's rule; each candle its whole date (00:00 to the next 00:00); volume in millions",
            [c["date"] for c in d1] == week and all(near(vals(d1[i]), (50.0 + i, 60.0 + i, 40.0 + i, 55.0 + i, (1_000_000.0 + i) / 1e6, 52.0 + i)) for i in range(4))
            and near(vals(d1[4]), by_hand(fri)) and [(c["t"], c["tEnd"]) for c in d1] == stretch_of and [c["di"] for c in d1] == [0, 1, 2, 3, None])
        asks = []
        globals()["_held"] = lambda size, scope, a, b, progress=None: asks.append((size, scope, a, b))
        c1 = candles("CPN@x", "1D", *XT.stretch(cal, "2024-02-26", "2024-03-15"))
        chk("A DAY'S READ ASKS NO MINUTES (2026-10-12): CPN's 1-day candles over a stretch wider than its life come from the market's day records and ask the "
            "archive for nothing - a finer record is asked only for wanted days the coarser does not hold (the read had asked a thin name's whole life of minutes)",
            len(c1) == 4 and asks == [], asks)
        globals()["_held"] = lambda size, scope, a, b, progress=None: None
        w1 = candles("T", "1W", *wk)
        want_w = (50.0, max(63.0, max(r["h"] for r in fri)), min(40.0, min(r["l"] for r in fri)), fri[-1]["c"])
        part = candles("T", "1W", XT.et(week[2], "12:00"), XT.et(week[2], "13:00"))
        chk("a week from the largest stored candles that lie inside it: Monday to Thursday's day records and Friday's minutes - one candle, "
            "Monday 00:00 to Saturday 00:00; asked from Wednesday noon it is the same whole week, never the part asked",
            len(w1) == 1 and near(vals(w1[0])[:4], want_w) and abs(w1[0]["v"] - (sum(1_000_000.0 + i for i in range(4)) + sum(r["v"] for r in fri)) / 1e6) < 1e-9
            and (w1[0]["t"], w1[0]["tEnd"]) == (stretch_of[0][0], stretch_of[4][1]) and part == w1)
        q = candles("T", "15m", *XT.stretch(cal, week[0], week[0]))
        mon = days_t[0]
        chk("15-minute candles from the minutes, counted from the open: 26 in the session, each the reducer's rule over its 15 minutes (by hand)",
            len(q) == 26 and all(near(vals(q[j]), by_hand(mon[15 * j:15 * j + 15])) for j in range(26))
            and (q[0]["t"], q[0]["tEnd"]) == (XT.parts_ns(cal, week[0])[1] // MS, XT.parts_ns(cal, week[0])[1] // MS + 15 * M1 // MS)
            and q[-1]["tEnd"] == XT.parts_ns(cal, week[0])[2] // MS)
        qa = candles("T", "15m", *XT.stretch(cal, week[0], week[0]), eth="1")
        qp = candles("T", "15m", *XT.stretch(cal, week[0], week[0]), eth="collapse")
        chk("extended hours: the 03:59 and the 20:05 minutes their own 15-minute candles (03:45, 20:00) beside the session's; pooled, the "
            "pre-market one candle from midnight to the open and the after-hours one from the close to the next midnight",
            len(qa) == 28 and XT.wall(qa[0]["t"] * MS)[11:16] == "03:45" and XT.wall(qa[-1]["t"] * MS)[11:16] == "20:00"
            and len(qp) == 28 and (qp[0]["t"], qp[0]["tEnd"]) == (XT.parts_ns(cal, week[0])[0] // MS, XT.parts_ns(cal, week[0])[1] // MS)
            and (qp[-1]["t"], qp[-1]["tEnd"]) == (XT.parts_ns(cal, week[0])[2] // MS, XT.parts_ns(cal, week[0])[3] // MS))
        chk("every candle the same shape at every size", len({tuple(sorted(c)) for c in (d1[0], w1[0], q[0], qa[0])}) == 1)
        mins = sorted(sum(days_t, []) + fri, key=lambda r: r["t"])
        u = under("T", "1W", *wk)
        uc = under("CPN@x", "1W", *wk)
        ua = under("T", "1W", *wk, parts=EVERY_PART)
        uq = under("T", "15m", *XT.stretch(cal, week[0], week[0]))
        chk("THE FINEST CANDLES UNDER (the profile column's read): under T's week every session minute as stored - never assembled, never the "
            "day records that also hold Monday to Thursday; under Calpine's week (no minutes) its four day records; with every part of the day "
            "the 03:59 and 20:05 minutes too; under Monday's 15-minute candles Monday's 390 minutes",
            (u["start"] // MS).tolist() == [r["t"] for r in mins] and near(u["c"].tolist(), [r["c"] for r in mins]) and near(u["v"].tolist(), [r["v"] for r in mins])
            and uc["c"].tolist() == [155.0, 156.0, 157.0, 158.0] and len(ua["start"]) == len(mins) + 2
            and (uq["start"] // MS).tolist() == [r["t"] for r in mon] and near(uq["h"].tolist(), [r["h"] for r in mon]))
        fl1 = candles("T", "1D", *XT.stretch(cal, week[0], week[0]), flow=True)[0]
        flq = candles("T", "15m", *XT.stretch(cal, week[0], week[0]), flow=True)[0]
        mfm = lambda rs: sum(((r["c"] - r["l"]) - (r["h"] - r["c"])) / (r["h"] - r["l"]) * r["v"] for r in rs)
        chk("money flow from a candle's own minutes at every size: Monday's (a day record's prices) and its first 15 minutes - mfv and lit by hand",
            abs(fl1["lit"] - sum(r["v"] for r in mon) / 1e6) < 1e-12 and abs(fl1["mfv"] - mfm(mon) / 1e6) < 1e-12
            and abs(flq["lit"] - sum(r["v"] for r in mon[:15]) / 1e6) < 1e-12 and abs(flq["mfv"] - mfm(mon[:15]) / 1e6) < 1e-12)
        recs["T"] = dict(rec, splits=[[week[2], 2.0]])
        ds_ = candles("T", "1D", *wk)
        qs = candles("T", "15m", *XT.stretch(cal, week[0], week[0]))
        us = under("T", "1W", *wk)
        chk("a split applied on the read at every size: before its first session prices x 2 and volume / 2, from it nothing moves",
            near(vals(ds_[0])[:4], (100.0, 120.0, 80.0, 110.0)) and abs(ds_[0]["v"] - 1_000_000.0 / 2e6) < 1e-12 and near(vals(ds_[2])[:4], (52.0, 62.0, 42.0, 57.0))
            and abs(qs[0]["o"] - 2 * mon[0]["o"]) < 1e-9 and abs(us["o"][0] - 2 * mon[0]["o"]) < 1e-9 and abs(us["v"][0] - mon[0]["v"] / 2) < 1e-9
            and abs(us["o"][-1] - fri[-1]["o"]) < 1e-9)
        recs["T"] = rec
        chk("a ticker is exact: CpN reads Citigroup's preferred N, CPN Calpine - never one for the other",
            [c["c"] for c in candles("CpN@x", "1D", *wk)] == [255.0, 256.0, 257.0, 258.0] and [c["c"] for c in candles("CPN@x", "1D", *wk)] == [155.0, 156.0, 157.0, 158.0])
        arc.add(rep("1minute", "B", "2024-03-01", "2024-03-31", [bar(week[4], "10:00", 5.0), dict(bar(week[4], "10:01", 5.0), h=None)]))
        recs["B"] = {"t": "B", "label": "B", "holder": False, "labels": [["B", week[0], week[4]]], "first": 0, "last": 3, "splits": []}
        said = []
        for size in ("15m", "1D"):
            try:
                candles("B", size, *wk)
            except ValueError as ex:
                said.append(str(ex))
        chk("THE DATA'S OWN LAW at every size: a stored close without its high is refused naming the security and the moment, at 15 minutes and at a day (Friday from its minutes)",
            len(said) == 2 and all("B 2024-03-08 10:01" in x for x in said), said)
        late = "2025-11-28"
        arc.add(rep("1minute", "E", "2025-11-01", "2025-11-30", [bar(late, "12:59", 1.0), bar(late, "13:00", 2.0), bar(late, "15:30", 3.0)]))
        recs["E"] = {"t": "E", "label": "E", "holder": False, "labels": [["E", late, late]], "first": 0, "last": 0, "splits": []}
        ses = [c["c"] for c in candles("E", "1m", *XT.stretch(cal, late, late))]
        allp = [c["c"] for c in candles("E", "1m", *XT.stretch(cal, late, late), eth="1")]
        chk("the session is the calendar's: on the early close of 2025-11-28 the 12:59 minute is the session's, 13:00 and 15:30 the after-hours'", ses == [1.0] and allp == [1.0, 2.0, 3.0])
        # THE SESSION UNDER WAY: F's day records Monday to Thursday, its minutes asked to Thursday; "now" Friday 11:00 - Friday from the feed
        arc.add(rep("1minute", "F", "2024-03-01", week[3], sum([session(d, 20.0) for d in week[:4]], [])))
        for i, d in enumerate(week[:4]):
            arc.add(rep("1day", pf.MARKET, d, d, [official("T", d, i), official("CPN", d, 100 + i), official("CpN", d, 200 + i), official("F", d, 300 + i)]))
        recs["F"] = {"t": "F", "label": "F", "holder": True, "labels": [["F", week[0], week[3]]], "first": 0, "last": 3, "splits": []}
        XT.today = lambda: week[4]
        XT.now = lambda: XT.moment(XT.et(week[4], "11:00"))
        asked = []
        feed = [bar(week[4], "08:00", 99.0)] + session(week[4], 80.0)[:90]      # a pre-market minute, then the session to 10:59

        def live_stub(size, scope):                                # THE FEED'S REPLY INTO THE STORE'S TAIL, in the archive's two shapes: the market's one reply (F's candle of the day so far, as Polygon's day record would read it) or the name's own minutes; a fresh tail asks nothing (_live's rule)
            tl = cs.tail_of(size, scope)
            if tl is not None and tl[0] == week[4]:
                return week[4]
            asked.append((size, scope))
            sess = feed[1:]
            if cs.market(size):
                vwap = sum(x["vw"] * x["v"] for x in sess) / sum(x["v"] for x in sess)
                day = [{"T": scope, "t": feed[0]["t"], "o": sess[0]["o"], "h": max(x["h"] for x in sess), "l": min(x["l"] for x in sess), "c": sess[-1]["c"], "v": float(sum(x["v"] for x in sess)), "vw": vwap, "n": sum(x["n"] for x in sess)}]
                rows_ = cs.encode(day, size, "rig", cal)
            else:
                rows_ = cs.encode(feed, size, "rig", cal)
            cs.tail(size, scope, week[4], XT.parts_ns(cal, week[4])[0], rows_, XT.now_ns() - arc.FEED_DELAY, XT.now_ns())
            return week[4]
        globals()["_live"] = live_stub
        live = candles("F", "1D", *XT.stretch(cal, week[0], week[4]))
        n_live = len(asked)
        sett = candles("F", "1D", *XT.stretch(cal, week[0], week[4]), forming=False)
        n_sett = len(asked)
        lw = candles("F", "1W", *XT.stretch(cal, week[0], week[4]))
        f1 = candles("F", "15m", *XT.stretch(cal, week[4], week[4]))
        chk("THE SESSION UNDER WAY IS THE STORE'S TAIL (2026-10-13): Friday's candle from the market's one reply (F's record of the day so far), written as the 1D file's tail, "
            "marked forming; the week takes it in; the settled read asks nothing (the tail is fresh) and returns the days the dataset holds; a 15-minute read asks the name's own "
            "minutes (the pre-market minute is not the session's) and the file's tail holds them - at 11:00 the 10:45 candle has just ended, nothing is under way at that size",
            n_live == 1 and asked[0][1] == "F" and cs.market(asked[0][0]) and live[-1]["date"] == week[4] and live[-1].get("forming") is True and near(vals(live[-1]), by_hand(feed[1:]))
            and [c["date"] for c in sett] == week[:4] and n_sett == n_live and lw[-1]["c"] == feed[-1]["c"] and lw[-1].get("forming") is True
            and asked[-1][1] == "F" and not cs.market(asked[-1][0]) and len(f1) == 6 and f1[0]["o"] == feed[1]["o"] and not f1[-1].get("forming") and cs.tail_of("1m", "F") is not None and cs.tail_of("1m", "F")[0] == week[4],
            (asked, len(f1)))
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load = real[0], real[1], real[2]
        globals()["_held"], XT.today, XT.now, globals()["_live"] = real[3], real[4], real[5], real[6]


def _selftest():
    """Rigged group-index construction (answers known by construction; no dataset needed): two
    members with returns mean(+10%,+30%)=+20% then mean(+20%,-20%)=0 -> the index reads 100->120->120
    from a base bar of 100, and a NULL (never a 1-stock 'average') where only one member has data;
    plus a late joiner and a mid-history null. Run: python candles.py --test"""
    import numpy as np
    fails = []
    def chk(name, cond, note=""):
        fails.append(name) if not cond else None
        print(("PASS " if cond else "FAIL "), name, "" if cond else "  -- %s" % (note,))
    # LABEL STRETCHES (2026-09-22): a joined record asks each stretch under the label it carried; an ended one stops at its end
    fake = {"by_t": {"AA": {"t": "AA", "label": "AA", "holder": True, "labels": [["AX0", "2019-01-02", "2021-01-25"], ["AA", "2021-01-26", "2026-09-18"]]},
                     "GP~2020": {"t": "GP~2020", "label": "GP", "holder": False, "labels": [["GP", "2018-01-02", "2020-11-25"]]}}}
    chk("label stretches: a range across a rename is asked in two parts, each under its own label", label_stretches("AA", "2021-01-20", "2021-02-01", fake) == [("AX0", "2021-01-20", "2021-01-25"), ("AA", "2021-01-26", "2021-02-01")])
    # THE CLOCK OF A SERIES (2026-10-13): the wall clock for a living security and for a series that is no security; the end of its life for an ended one
    world = {"by_t": {"LIVE": {"t": "LIVE", "life": [1_000_000_000_000_000_000, None]}, "GONE": {"t": "GONE", "life": [1_000_000_000_000_000_000, 1_700_000_000_000_000_000]}}}
    real_now = XT.now_ns
    try:
        XT.now_ns = lambda: 1_770_000_000_000_000_000
        chk("the clock of a series: a living security's is the wall clock, an ended one's the end of its life, a group's the clock",
            series_clock("LIVE", world) == 1_770_000_000_000_000_000 and series_clock("GONE", world) == 1_700_000_000_000_000_000
            and series_clock("\u2300 a group", world) == 1_770_000_000_000_000_000 and series_clock("", world) == 1_770_000_000_000_000_000)
    finally:
        XT.now_ns = real_now
    chk("label stretches: a security's candles begin on its first day in the data - a range from before it, or with no start, begins there",
        label_stretches("AA", "2018-06-01", "2019-03-01", fake) == [("AX0", "2019-01-02", "2019-03-01")] and label_stretches("AA", None, "2019-03-01", fake) == [("AX0", "2019-01-02", "2019-03-01")]
        and label_stretches("AA", "2018-06-01", "2018-12-31", fake) == [])
    chk("label stretches: the last label of a security that holds its ticker runs past the dataset's last session (today's bars are its own)", label_stretches("AA", "2026-09-01", "2026-12-31", fake) == [("AA", "2026-09-01", "2026-12-31")])
    chk("label stretches: a security whose ticker another took is asked under its old label and never past its end; a range after its end asks nothing", label_stretches("GP~2020", "2020-11-01", "2021-06-01", fake) == [("GP", "2020-11-01", "2020-11-25")] and label_stretches("GP~2020", "2021-01-01", "2021-06-01", fake) == [])
    _accessor_selftest(chk)                                 # THE ONE ACCESSOR (2026-10-11): candles of every size, one path
    try:
        label_stretches("ZZZ", "2020-01-01", "2020-02-01", fake)
        chk("label stretches: an id the dataset lacks is refused - a ticker is never read in its place", False)
    except LookupError:
        chk("label stretches: an id the dataset lacks is refused - a ticker is never read in its place", True)
    orig_cells, orig_umask = dq._cells, dq.umask
    gd = _cal().dates[_cal().index("2024-04-01"):_cal().index("2024-04-01") + 6]   # the rigs' dataset days: real trading days (a line lies on the calendar)
    try:
        def rec(t, first, vals):
            return {"t": t, "first": first, "last": first + len(vals) - 1, "_vals": vals, "splits": []}
        # (a) the selftest.js construction: T1 = 50,100,110,132,132 ; T2 = -,100,130,104,104
        ds = {"dates": gd[:5], "null": -1, "scales": {"px": 1, "o": 1},
              "recs": [rec("T1", 0, [50, 100, 110, 132, 132]), rec("T2", 1, [100, 130, 104, 104])]}
        dq._cells = lambda ds_, m, f: np.array(m["_vals"], dtype=np.float64)     # the matrix read, rigged: the record's values in real units
        dq.umask = lambda ds_, m, kind, floor: np.ones(m["last"] - m["first"] + 1, dtype=bool)
        out = dict(group_index(ds, ["T1", "T2"], "sp500", 0))
        chk("d0 has ONE priced member -> no index (null, never a 1-stock average)", 0 not in out)
        chk("base 100 at d1 (first date with 2 contributors on the NEXT step), 120 at d2, 120 at d3, 120 at d4",
            out.get(1) == 100.0 and abs(out[2] - 120) < 1e-9 and abs(out[3] - 120) < 1e-9 and abs(out[4] - 120) < 1e-9)
        # (b) late joiner + a mid-history null in one member
        ds = {"dates": gd[:6], "null": -1, "scales": {"px": 1, "o": 1},
              "recs": [rec("A", 0, [10, 11, 12, 12, 13, 14]), rec("B", 0, [20, 22, 22, 24, -1, 30]), rec("C", 3, [5, 5, 6])]}
        out = dict(group_index(ds, ["A", "B", "C"], "sp500", 0))
        exp = {0: 100.0, 1: 110.0}
        exp[2] = exp[1] * (1 + (1 / 11 + 0) / 2); exp[3] = exp[2] * (1 + (0 + 2 / 22) / 2)
        exp[4] = exp[3] * (1 + (1 / 12 + 0) / 2); exp[5] = exp[4] * (1 + (1 / 13 + 1 / 5) / 2)   # d4: B null -> A,C ; d5: B's prev null -> A,C
        chk("late joiner + mid-history null: hand-computed compounding at every date", all(abs(out[k] - v) < 1e-9 for k, v in exp.items()) and len(out) == 6)
        chk("a single member -> no index at all", group_index(ds, ["A"], "sp500", 0) == [])
        cw = group_candles(ds, ["A", "B", "C"], "sp500", 0, "1D", t1=XT.stretch(_cal(), None, gd[5])[1])
        chk("group candles are CLOSES ONLY: o/h/l/v/vw null, c present", all(c["o"] is None and c["h"] is None and c["v"] is None and c["c"] is not None for c in cw))
        # (c) THE LINE'S PAST, REBASED: a group charted from a start date reads 100 at its base day's open (here each member opens where it
        # closed the day before, so the base close reads 100 too)
        ds = {"dates": gd[:6], "null": -1, "scales": {"px": 1, "o": 1},
              "recs": [rec("A", 0, [171, 353, 328, 116, 239, 359]), rec("B", 0, [292, 370, 347, 83, 360, 56])]}
        lv = dict(group_index(ds, ["A", "B"], "sp500", 0))
        cs = group_candles(ds, ["A", "B"], "sp500", 0, "1D", t1=XT.stretch(_cal(), None, gd[5])[1], base=gd[5])
        c3 = group_candles(ds, ["A", "B"], "sp500", 0, "1D", t1=XT.stretch(_cal(), None, gd[5])[1], base=gd[3])
        cw4 = group_candles(ds, ["A", "B"], "sp500", 0, "1D", *XT.stretch(_cal(), gd[4], gd[5]), base=gd[3])
        chk("a group's line carries its past and reads 100 at its base day's OPEN (2026-10-11; these members open where they closed the day before, so at the base close too): based at d5 the bars d0 .. d5, every bar the levels' ratio to d5's; based at d3 the same past",
            [c_["date"] for c_ in cs] == gd[:6] and abs(cs[5]["c"] - 100.0) < 1e-9
            and all(abs(c_["c"] - 100.0 * lv[i] / lv[5]) < 1e-9 for i, c_ in enumerate(cs))
            and [c_["date"] for c_ in c3] == gd[:6] and abs(c3[3]["c"] - 100.0) < 1e-9 and all(abs(c_["c"] - 100.0 * lv[i] / lv[3]) < 1e-9 for i, c_ in enumerate(c3)))
        chk("the window apart from the base: from d4 the bars of the line based at d3 - the same levels",
            [(c_["date"], c_["c"]) for c_ in cw4] == [(c_["date"], c_["c"]) for c_ in c3[4:]])
        # (d) BOUGHT AND HELD (2026-10-04): A doubles and returns, B flat, C leaves the universe on d2 and triples, D stops trading after d2
        # at half, E lists on d3 - held from d0: 100, 125, 137.5, 137.5, 137.5; the daily-rebalanced index on d2 reads 125 x (1 + (-0.5 + 0
        # - 0.5) / 3): C is out of the universe on d2, so its tripling never enters the daily average
        ds = {"dates": gd[:5], "null": -1, "scales": {"px": 1, "o": 1},
              "recs": [rec("A", 0, [10, 20, 10, 10, 10]), rec("B", 0, [50, 50, 50, 50, 50]), rec("C", 0, [10, 10, 30, 30, 30]),
                       rec("D", 0, [40, 40, 20]), rec("E", 3, [5, 6])]}
        dq.umask = lambda ds_, m, kind, floor: (np.array([True, True, False, False, False]) if (m["t"] == "C" and kind != "full")
                                                else np.ones(m["last"] - m["first"] + 1, dtype=bool))
        held = dict(group_index(ds, ["A", "B", "C", "D", "E"], "sp500", 0, hold=True))
        rebal = dict(group_index(ds, ["A", "B", "C", "D", "E"], "sp500", 0))
        chk("bought and held: equal dollars on d0, then no trade - 100, 125, 137.5, 137.5, 137.5 (C held after it leaves the universe, D kept at its last close, E never bought)",
            [round(held[k], 9) for k in range(5)] == [100.0, 125.0, 137.5, 137.5, 137.5])
        chk("the daily-rebalanced index is a different line on the same members: 125 on d1, 125 x (1 + (-0.5 + 0 - 0.5) / 3) on d2",
            abs(rebal[1] - 125.0) < 1e-9 and abs(rebal[2] - 125.0 * (1 - 1.0 / 3)) < 1e-9)
        h1 = group_candles(ds, ["A", "B", "C", "D", "E"], "sp500", 0, "1D", t1=XT.stretch(_cal(), None, gd[4])[1], base=gd[1], hold=True)
        chk("bought on the line's first day at its opens (here equal to the closes): from d1 100, 125, 125, 125; before it its past, the equal-weight index meeting it at d1's close (d0: 100 x 100 / 125 = 80)",
            [(c_["date"], round(c_["c"], 9)) for c_ in h1] == [(gd[0], 80.0), (gd[1], 100.0), (gd[2], 125.0), (gd[3], 125.0), (gd[4], 125.0)])
        # 16; B closes 50 opening d1 at 40. Held from d1: bought at 16 and 40 - d1's close 100 x (20/16 + 50/40) / 2 = 125, d2 100 x (10/16 +
        # 50/40) / 2 = 93.75, d0 the past meeting d1's close: 100 x 125 / 150. Rebalanced: its value at d1's open is d0's level x the mean of
        # open / previous close = 100 x (16/10 + 40/50) / 2 = 120 -> scaled to 100 there: d0 83.33, d1 150 / 1.2 = 125, d2 112.5 / 1.2 = 93.75
        dq._cells = lambda ds_, m, f: np.array(m["_open"] if f == "o" and "_open" in m else m["_vals"], dtype=np.float64)
        dq.umask = lambda ds_, m, kind, floor: np.ones(m["last"] - m["first"] + 1, dtype=bool)
        ds = {"dates": gd[:3], "null": -1, "scales": {"px": 1, "o": 1},
              "recs": [dict(rec("A", 0, [10, 20, 10]), _open=[10, 16, 20]), dict(rec("B", 0, [50, 50, 50]), _open=[50, 40, 50])]}
        ho = [round(v, 9) for _d, v in group_levels(ds, ["A", "B"], "sp500", 0, hold=True, base=gd[1])]
        ew = [round(v, 9) for _d, v in group_levels(ds, ["A", "B"], "sp500", 0, base=gd[1])]
        chk("BOUGHT AT THE OPEN of the candle after the last one it was chosen from: held 83.333.., 125, 93.75 (bought at 16 and 40, not at the closes 20 and 50); rebalanced 100 at that open - 83.333.., 125, 93.75",
            ho == [round(100 * 125 / 150, 9), 125.0, 93.75] and ew == [round(100 * 100 / 120, 9), 125.0, 93.75], (ho, ew))
    finally:
        dq._cells, dq.umask = orig_cells, orig_umask
    dly_ = [{"date": "2024-03-04", "o": 10, "h": 11, "l": 9, "c": 10, "v": 2.0, "vw": 10.2}, {"date": "2024-03-05", "o": 10, "h": 10, "l": 10, "c": 10, "v": 0.0, "vw": None},
            {"date": "2024-03-06", "o": 10, "h": 12, "l": 10, "c": 11, "v": 6.0, "vw": 11.4}]
    wk_ = line_candles([Rows.of(DATASET_SIZE, dly_, _cal())], "1W", None, *XT.stretch(_cal(), "2024-03-04", "2024-03-08"), dates=[])
    chk("A WEEK'S VWAP = its days' VWAPs weighted by their volume; a day with no trades (no VWAP, no volume) counts for nothing - the one reducer",
        len(wk_) == 1 and abs(wk_[0]["vw"] - (10.2 * 2 + 11.4 * 6) / 8) < 1e-12 and wk_[0]["o"] == 10 and wk_[0]["c"] == 11 and wk_[0]["h"] == 12)
    # A READER ASKS ONLY WHAT IS MISSING (2026-10-08): asking again is the data worker's - a chart never waits on a periodic check
    import ingest as _ing
    seen_k = []
    real_cw, real_sc = _ing.candle_work, _ing.sync_candles
    try:
        _ing.candle_work = lambda size, st, *a, **k: seen_k.append(k.get("kinds")) or [("X", "2025-01-02", "2025-01-02")]
        _ing.sync_candles = lambda size, st, **k: seen_k.append(k.get("kinds")) or {}
        _held("1minute", "X", "2025-01-02", "2025-01-03")
    finally:
        _ing.candle_work, _ing.sync_candles = real_cw, real_sc
    chk("a reader asks only what is missing: the on-demand ask names the missing kind alone, never the periodic re-check", seen_k == [("missing",), ("missing",)])
    # READING ONE SERIES AT ANOTHER'S CANDLES (2026-10-06): a week is known at its last session's close, a day at its close
    cal_ = _cal()
    wk1 = [d for d in cal_.dates if "2025-11-17" <= d <= "2025-11-21"]                  # Mon .. Fri
    wk2 = [d for d in cal_.dates if "2025-11-24" <= d <= "2025-11-28"]                  # Thanksgiving week: Mon, Tue, Wed, (Thu shut), Fri half day
    end_ms = lambda d: XT.stretch(cal_, d, d)[1] // 1_000_000                       # a trading day's candle ends at the midnight after it
    days_ = [{"t": XT.stretch(cal_, d, d)[0] // 1_000_000, "tEnd": end_ms(d)} for d in wk1 + wk2]
    weeks_ = [{"t": days_[0]["t"], "tEnd": end_ms(wk1[-1])}, {"t": days_[5]["t"], "tEnd": end_ms(wk2[-1])}]
    chk("known_index: a weekly value is known from its week's end - Mon..Thu read nothing of a week not over, Friday (its candle ending with the week) reads its own week; the next week's days read the week before until its own last day (the half-day Friday)",
        known_index(weeks_, days_) == [None, None, None, None, 0, 0, 0, 0, 1])
    tue = wk1[1]
    hours_ = [{"t": cal_.open(tue) // 1_000_000, "tEnd": cal_.open(tue) // 1_000_000 + 3_600_000}, {"t": cal_.close(tue) // 1_000_000 - 1_800_000, "tEnd": cal_.close(tue) // 1_000_000}]
    chk("known_index: Tuesday's hour candles read Monday's day - even the session's last, ending at its close: Tuesday's own day ends at its midnight",
        known_index(days_[:2], hours_) == [0, 0])
    # ONE SESSION OF A BASKET, MINUTE BY MINUTE (2026-10-07): minutes 0..5; A from 10, B from 20 (their last prices before the session)
    mA, mB = [(1, 11.0), (4, 9.0)], [(2, 22.0), (3, 24.0)]
    slots_ = [0, 1, 2, 3, 4, 5]
    ew = basket_session(["A", "B"], {"A": 10.0, "B": 20.0}, {"A": mA, "B": mB}, slots_, lvl_prev=200.0)
    chk("a basket's minute, equal-weight: 200 x the mean of price / its last close - 200, 210, 220, 230, 210 - ending at the last minute a member traded (4), nothing past it",
        [(m, round(v, 9)) for m, v in ew] == [(0, 200.0), (1, 210.0), (2, 220.0), (3, 230.0), (4, 210.0)])
    ew2 = basket_session(["A", "B"], {"A": 10.0, "B": 20.0}, {"A": mA, "B": mB + [(5, 99.0)]}, slots_, lvl_prev=200.0)
    chk("...nothing after a minute reaches it: B's price at minute 5 changes minute 5 alone", ew2[:5] == ew and len(ew2) == 6)
    ho = basket_session(["A", "B"], {"A": 10.0, "B": 20.0}, {"A": mA, "B": mB}, slots_, base={"A": 5.0, "B": 40.0}, close_level=123.0)
    chk("bought and held: 100 x the mean of price / purchase price (A bought at 5, B at 40) - 125, 135, 137.5, 140, 120 - and the session's last minute the daily point, given",
        [(m, round(v, 9)) for m, v in ho] == [(0, 125.0), (1, 135.0), (2, 137.5), (3, 140.0), (4, 120.0), (5, 123.0)])
    chk("equal-weight with fewer than 2 members priced at the last close: no value (the daily rule)",
        basket_session(["A", "B"], {"A": 10.0}, {"A": mA}, slots_, lvl_prev=200.0) == [])
    o0 = cal_.open(wk1[0])
    one = [{"t": a, "c": float(v)} for v, (a, _b) in enumerate(XT.spans(cal_, o0, o0 + 1800 * XT.NS, FINEST, SESSION))]
    cm = line_candles([Rows.of(FINEST, one, cal_)], "15m", None, *XT.stretch(cal_, wk1[0], wk1[0]), dates=[])
    chk("closes only, through the one reducer: two 15-minute candles, each its last minute's close, no open, high, low or volume",
        [(c_["c"], c_["o"], c_["h"], c_["v"]) for c_ in cm] == [(14.0, None, None, None), (29.0, None, None, None)], [(c_["c"], c_["o"]) for c_ in cm])
    print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
    return not fails


if __name__ == "__main__":   # smoke, or --test for the rigged group-index cases
    import sys
    if "--test" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    tk = dq.resolve(sys.argv[1] if len(sys.argv) > 1 else "AAPL")
    size = sys.argv[2] if len(sys.argv) > 2 else XT.size_named(1, "day")
    cs = candles(tk, size, *XT.stretch(_cal(), "2026-01-01", None))
    print(f"{tk} {size}: {len(cs)} candles" + (f"  last={cs[-1]}" if cs else ""))
