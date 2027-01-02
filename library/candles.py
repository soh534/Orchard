"""The ONE candle service: OHLCV+VWAP at any resolution, computed on the server.

[[server-computes-client-renders]] applied to candles. The browser asks for (ticker, window,
resolution) and receives bars already bucketed at that resolution; it renders whatever it gets and
aggregates NOTHING. This replaces the browser's four render forks (intraday / daily / weekly-monthly
/ sectors), each of which re-sourced and re-bucketed candles differently — the divergence that let
bugs live in one fork while another looked fine.

ONE ACCESSOR FOR EVERY SIZE (a candle is one concept; its size is only a parameter value): rows() builds a
security's candles of any size from the candle store (every stored candle the same row: its start and end in nanoseconds, its numbers)
- each candle from the largest stored candles that lie inside it and are held for its days, the session under way from the feed - and
candles() hands them on as the same dict at every size; a line (a basket's, an own-moves path) is records of its own built by the same
reducer (line_records, line_candles); a group's line is library/group_line.py (the world matrix, one rule at every size).
"""

import bisect
import contextlib
import contextvars
import datetime as dt
import hashlib
import json
import math
import sys
import os
import threading
import time
from memo import Memo
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import answered
import asking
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
    dataset_query.resolve for what a person types, the asks and the build for Polygon's names). The world's own index (by_t: each
    record under its id, exactly) - a scan of the 24,772 records four times a name made a set's live row 2.8 s of its 4.3 s (2026-10-13)."""
    return ds["by_t"].get(ticker)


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

FINEST = FEED_SIZE                                   # THE FINEST PRICES THERE ARE in our world: Polygon's 1-minute candles (below them unknown) - a fact of
                                                     # the world, whatever records a source holds: a candle above them proves only its opening print and its extremes


WHOLE = np.iinfo(np.int64).max                       # a trading day seen whole: nothing of it is still to come
NEVER = -1                                           # a trading day not seen at all: its data has not come


class Record:
    """THE STORED CANDLES OF ONE SERIES AT ONE SIZE (2026-10-11): what every other size is built from. `size`; held(k0, k1) - the trading
    days (calendar indexes) in k0..k1 it holds (a day held with no candle: the series did not trade then), what the read lacks asked first - `takes`
    the last moment the read takes prices at (taken_through), stated by every reader: nothing after it is asked for; read(k0, k1) - its candles of
    those days as columns {start, end (nanoseconds), o h l c v vw n, fed}, in time order; seen(k0, k1, held) - HOW FAR EACH DAY IS SEEN
    (2026-10-11, the one release rule's second half: a candle is known once its end has passed AND the data reaches it): for each day
    k0..k1, the moment up to which the record has seen it - WHOLE for a day the series did not live in (nothing to see), NEVER for one of
    its days whose data has not come; `held` the days it holds there (the caller has asked). Each AS OF `at` (2026-11-06): the moment the
    read is as of (cover's end) - a record of the market's reply reads the reply that moment names (candle_store.reply), None the newest.
    The store's (StoreRecord), a ticker's as the broker says it (NamedRecord) and candles kept in memory - a rig's, a basket's line (Rows).
    `name`: the series a record kept in memory is read as, set by the source that hands it out (named) - its answers are written under it."""
    name = None

    def named(self, name):
        """This record, read as the series `name` (a record kept in memory answers under it: answered.line)."""
        self.name = name
        return self
    size = None

    def held(self, k0, k1, takes, want=None, at=None):
        raise NotImplementedError

    def holds(self, k0, k1, want=None, at=None):
        """The trading days k0..k1 it holds now, asking nothing (held asks first for what it lacks)."""
        raise NotImplementedError

    def read(self, k0, k1, at=None):
        raise NotImplementedError

    def seen(self, k0, k1, held, at=None):
        raise NotImplementedError

    def tail_reach(self, k, at=None):
        """How far the record's tail has reached (epoch ns) when trading day k is its tail - the candle under way as the feed reports it (its
        end ahead of the clock, its values the feed's own as of its reach): the one candle a stretch may hold past its end, when the end lies
        at or past that reach. None otherwise; kept candles have no tail."""
        return None

    def unread(self, k0, k1):
        """THE FEED'S FAILED ASK OF THE SESSION UNDER WAY (2026-12-15): when this record's session under way lies in the trading days k0..k1
        and the feed's last word on it was a failure (candle_store.unread_of) - [{name, size, session, asked, words, k (its calendar index)}],
        one for each name it reads the day under. [] otherwise; candles kept in memory ask no feed."""
        return []

    def first(self):
        """The calendar index of the first trading day it holds (None: none) - of the days it has, no price of a day under way."""
        ks = self.held(0, XT.begun_by(_cal(), XT.now_ns()), NEVER)
        return min(ks) if ks else None

    def reads(self, cut):
        """WHAT A RUN READ OF THIS RECORD BEFORE THE CUT (2026-11-04; one fact since 2026-12-16): an id a kept run or a kept stage read it under
        and compares when it is continued (kept.line_id - every reader asks it there). `cut` is the build's own (timeline.Cut: a series of
        cut.size built to the moment cut.at reads the stored candles of the trading days cut.k0..cut.k1, none ending past cut.t1). The answer
        is the record's, from where its candles are born; this one is for a record with no cheaper truth: the cover a build reads of it alone,
        its candles begun before the moment and each one's seen capped (before) - every value it holds there, digested. A record of the
        store's answers what no other clock holds (StoreRecord: its stored candles are held by the store's own clock)."""
        if cut.k1 < cut.k0:
            return read_id(*before(Cover(_empty_rows(), np.empty(0, dtype=np.int64), 0), cut, cut.cal))
        return read_id(*before(cover([self], cut.size, cut.cal, cut.k0, cut.k1, NEVER, cut.t1), cut, cut.cal))   # an identity: of what the record holds, nothing asked of the feed for it


def _security_read(m, upto):
    """WHO A SECURITY IS THROUGH THE MOMENT upto, as an id: whether it holds its ticker, the tickers it carried up to then and every split (a split applied moves every price before it, whenever it
    lands). A stretch still running reaches upto and moves no further; a stretch begun after upto is not read."""
    return hashlib.blake2b(json.dumps([bool(m["holder"]), [[lab, a, min(b, upto)] for lab, a, b in m["stretches"] if a < upto], m["split_moments"]], separators=(",", ":")).encode(), digest_size=16).hexdigest()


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

    def held(self, k0, k1, takes, want=None, at=None):
        return self.holds(k0, k1, want, at)

    def holds(self, k0, k1, want=None, at=None):
        return set(np.unique(self._days[(self._days >= k0) & (self._days <= k1)]).tolist())

    def read(self, k0, k1, at=None):
        out = _take(self.cols, (self._days >= k0) & (self._days <= k1))
        if len(out["start"]):                                  # CANDLES KEPT IN MEMORY ANSWERED, under the series they are read as (answered.py)
            answered.line(self.name, self.size, int(out["start"][0]), int(out["end"][-1]))
        return out

    def seen(self, k0, k1, held, at=None):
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


_PASS = contextvars.ContextVar("the pass this thread reads in", default=None)   # a Pass, None outside one


class Pass:
    """ONE PASS OF READS OVER MANY NAMES AND ITS ONE LOOK AT THE STORE (candle_store.Look): what is asked ahead and the reads it goes before ask each fact of the store's files once
    (_found), not once each. A LOOK SHOWS NOTHING WRITTEN AFTER IT, so whoever asks the vendor in the pass has it look again (_held, _live: they alone write for a reader): no
    read of the pass stands on a look older than what the pass brought in, whichever name asked."""

    def __init__(self):
        self.again()

    def again(self):
        import candle_store as cs
        self.look = cs.Look()

    @contextlib.contextmanager
    def reads(self):
        """What this thread reads inside is of this pass."""
        tok = _PASS.set(self)
        try:
            yield self
        finally:
            _PASS.reset(tok)


def _found(key, find):
    """A fact of the store: `find()`, asked once in a pass's look, every time outside a pass. THE KEY HOLDS ALL THE FACT DEPENDS ON THAT CAN DIFFER IN ONE LOOK (_keys_selftest). What
    every key leaves out is one for the look: the files (written by an ask, which has the pass look again, or by another process, which the next pass finds), the one calendar
    (_cal) and the trading day the feed's reach lies in, which every name of a pass is read by alike.
    A kept size's source and the one size the archive is asked for name by name ("source of", "sessions") differ with the size the day Polygon's published sizes are more than the two of
    polygon_fetch.SIZES: their keys hold it, and no rig line can."""
    on = _PASS.get()
    return find() if on is None else on.look.once(key, find)


def _look_again():
    """The vendor was asked: the pass under way, if any, looks at the store again."""
    on = _PASS.get()
    if on is not None:
        on.again()


_MARKET_DAYS = {}                                    # size -> (the whole-market state's held sessions, their calendar indexes)


def _scope_days(asz, scope, cal):
    """The calendar indexes of the sessions the archive holds for `scope` at `asz` - its index's own arrays (candles_archive.by_session,
    kept by the archive until frames are added)."""
    k0, held, _asked = arc.by_session(asz, scope, None, cal)
    return frozenset((np.flatnonzero(held >= 0) + k0).tolist())


NOTHING_READ = 0                                     # a reading's word for a trading day no record held
_SALTS = {}                                          # (size, scope) -> the number a file's identities are mixed with


def _read_ids(size, scope, rd, firsts):
    """ONE IDENTITY A DAY OF WHAT A RECORD READ: the store's reading `rd` (candle_store.reading: [n, 2], a session's first moment and its
    identity) of the file of `size` and `scope`, for the days beginning at `firsts` - each the session's identity (one answered with no
    row: the store's word for none) mixed with the file it was read from, so a day read from another file is another identity."""
    import candle_store as cs
    salt = _SALTS.get((size, scope))
    if salt is None:
        salt = _SALTS[(size, scope)] = int.from_bytes(hashlib.blake2b(("%s|%s" % (size, scope)).encode(), digest_size=8).digest(), "little")
    ident = np.full(len(firsts), cs._NONE_HELD, dtype=np.int64)
    if len(rd) and len(firsts):
        at = np.searchsorted(firsts, rd[:, 0])
        ok = (at < len(firsts)) & (np.asarray(firsts)[np.minimum(at, len(firsts) - 1)] == rd[:, 0])
        ident[at[ok]] = rd[ok, 1]
    return (ident.view(np.uint64) ^ np.uint64(salt)).view(np.int64)


class StoreRecord(Record):
    """A SECURITY'S STORED CANDLES OF ONE SIZE IN THE CANDLE STORE: under the names it carried (label_stretches), its splits applied (before
    a split's first session prices x factor, volume / factor), the data's own law checked; a record kept as whole-market replies holds a
    session for every security once its reply is held; another asks the archive for the days it lacks (the on-demand ask, _held); the
    feed's candles of the session under way when the security carries its ticker today (the record of the feed's size) - asked of the feed
    for the moments a read takes that no answer has seen (held, _live)."""

    AHEAD = 64                                       # trading days read at once when a few are asked (the matcher asks a session at a time)

    def __init__(self, sid, size, ds, cal, progress=None):
        import candle_store as cs
        self.sid, self.size, self.ds, self.cal, self.progress = sid, size, ds, cal, progress
        self.kept = _found(("keepable", size), lambda: cs.keepable(size))   # A KEPT SIZE (2026-10-31): its file reduced from its source's, made at the first read; it serves asks of its own size alone
        self.exact = self.kept
        self.src = size if not self.kept else _found(("source of", size), lambda: cs.source_of(size, cal))   # the published size its sessions come from: the archive's facts (held, asked, the on-demand ask) are the source's
        self.m = _rec(ds, sid)
        self.marks = _split_marks(sid, ds)
        self._window = None                                  # (k0, k1, its columns, each row's day, (the reply's day, the reply) when they hold the session under way): the last days read, kept for the asks inside them
        self._dcache = {}                                    # scope -> the calendar indexes of the sessions held for it, as first read in this record's life
        self.failed = False                                  # an ask it made, of the archive or the feed, was not answered (held)

    def _labels(self, k0, k1):
        cal = self.cal
        for lab, a, b in _carried(self.sid, cal, k0, k1, self.ds):
            lo = k0 if a is None else max(k0, bisect.bisect_left(cal.dates, a))
            hi = k1 if b is None else min(k1, bisect.bisect_right(cal.dates, b) - 1)
            if lo <= hi:
                yield lab, lab.replace("-", "."), lo, hi

    def _under_way(self, lab=None):
        """The calendar index of the trading day under way - the one the feed's reach (now less its delay) lies in, None when it lies in none -
        and of `lab`, only when it belongs to this record under it (the security carries `lab` now)."""
        if lab is not None and (self.m is None or dq.ticker_now(self.m) != lab):
            return None
        k = _found("under way", lambda: _reached_now(self.cal))
        return k if k >= 0 else None

    def _market(self, size):
        """Whether the store keeps `size` as whole-market replies."""
        import candle_store as cs
        return _found(("market", size), lambda: cs.market(size))

    def files(self):
        import candle_store as cs
        out = set()
        for size in ([self.size, self.src] if self.kept else [self.size]):   # A KEPT RECORD NAMES ITS SOURCE (2026-10-31): a fix of the source invalidates what was built on the kept file
            if cs.market(size):
                out.add((size, pf.MARKET))                     # every security's file of a whole-market size is the market's
            else:
                out |= {(size, scope) for _lab, scope, _lo, _hi in self._labels(0, len(self.cal.dates) - 1)}
        return out

    def reads(self, cut):
        return _security_read(self.m, cut.at)

    def first(self):
        """The security's first trading day in the data - where its record can begin (asked without reading: a finer record is filled on
        demand as it is read)."""
        first = next(self._labels(0, len(self.cal.dates) - 1), None)
        return None if first is None else first[2]

    def seen(self, k0, k1, held, at=None):
        """A stored session is seen up to the moment the archive last asked it less the feed's delay (candle_store.asked: what traded
        later had not reached the feed); a session read from the feed as far as it was seen, by its reply or by the archive before it (candle_store.tails_of);
        a day of the security's life not held is not seen; a day outside its life (no ticker of it covers the day) is whole."""
        import candle_store as cs
        out = np.full(k1 - k0 + 1, WHOLE, dtype=np.int64)
        for lab, scope, lo, hi in self._labels(k0, k1):
            ks = np.arange(lo, hi + 1)
            a = _found(("asked", self.size, scope), lambda: cs.asked(self.size, scope))[ks]
            have = np.isin(ks, np.fromiter(held, dtype=np.int64, count=len(held))) if held else np.zeros(len(ks), dtype=bool)
            out[lo - k0:hi - k0 + 1] = np.where(have & (a != cs.NEVER), a - arc.FEED_DELAY, NEVER)
            fed = {fk: reach for fk, reach in self._fed(scope, at) if lo <= fk <= hi and fk in held}
            for fk, reach in fed.items():
                out[fk - k0] = reach
            lost = have & (a == cs.NEVER) & ~np.isin(ks, list(fed))
            if lost.any():
                k = int(ks[np.flatnonzero(lost)[0]])
                raise ValueError("%s %s %s: a session held with no moment it was asked" % (self.sid, self.size, self.cal.dates[k]))
        return out

    def _tail_k(self, scope, tl):
        """The calendar index of a tail's session, None without one."""
        return self.cal.index(tl[0]) if (tl is not None and self.cal.has(tl[0])) else None

    def _fed(self, scope, at=None):
        """The trading days whose source's candles are the feed's (candle_store.tails_of), each with how far it is seen: [(its calendar index, the reach)]."""
        import candle_store as cs
        return [(k, int(tl[1])) for tl in _found(("fed", self.src, scope, at), lambda: cs.tails_of(self.src, scope, at=at)) for k in [self._tail_k(scope, tl)] if k is not None]

    def tail_reach(self, k, at=None):
        """How far trading day k is seen when this record reads it from the feed (candle_store.tails_of), else None."""
        if self.kept:
            return None                                      # a day read from the feed is its source's to serve (_days)
        return next((reach for _lab, scope, _lo, _hi in self._labels(k, k) for fk, reach in self._fed(scope, at) if fk == k), None)

    def unread(self, k0, k1):
        import candle_store as cs
        if self.kept:
            return []                                        # a kept file's session under way is its source's to serve (held)
        out = []
        for lab, scope, lo, hi in self._labels(k0, k1):
            k = self._under_way(lab)
            if k is not None and lo <= k <= hi:
                un = cs.unread_of(self.size, scope)
                if un is not None and self._tail_k(scope, (un["session"],)) == k:   # the failure stands for the tail of day k: read as a tail's session is
                    out.append(dict(un, name=lab, size=self.size, k=k))
        return out

    def _market_sessions(self, size):
        """The calendar indexes of the sessions the store has taken in from the whole market's pack (the state the same object while its
        file is unchanged; the refresh's process brings it up, a reader reads it: candle_store.refresh)."""
        import candle_store as cs
        held = cs.market_state(size)["held"]
        hit = _MARKET_DAYS.get(size)
        if hit is None or hit[0] is not held:
            hit = _MARKET_DAYS[size] = (held, frozenset(self.cal.index(d) for d in held if self.cal.has(d)))
        return hit[1]

    def _days(self, scope):
        """The calendar indexes of the sessions the store holds for `scope` - a size kept as whole-market replies: the market's; a kept
        size: every session its source holds settled, read through the file or reduced in memory where the file lacks it (candle_store.read: A READER NEVER WRITES A NAME'S FILE, 2026-11-04) - as first
        read in this record's life (a record is one run's view of the data)."""
        import candle_store as cs
        got = self._dcache.get(scope)
        if got is None:
            got = self._market_sessions(self.src) if self._market(self.src) else _found(("sessions", self.src, scope), lambda: _scope_days(cs.archive_size(self.src), scope, self.cal))   # the sessions the source holds settled (a published size is its own source)
            if self.kept:
                out = {fk for fk, _reach in self._fed(scope)}              # A SESSION THE FEED MAY STILL SAY MORE OF IS THE SOURCE'S TO SERVE, a kept file being made of what the archive holds: one read from the feed, and the trading day the feed's reach lies in - the source asks it (held); were it this record's, no one would
                if not XT.frozen():                                        # a frozen instance has no feed: every session is as the archive holds it
                    out.add(self._under_way())
                got = got - out
            self._dcache[scope] = got
        return got

    def _unheld(self, scope, lo, hi, want=None):
        """The settled sessions of lo..hi (of `want`) the archive is to be asked for on demand: none of a whole-market size, nor of a kept record, which
        holds what its source holds settled - what is missing is the source record's to ask (it follows in the cover)."""
        if self._market(self.size) or self.kept:
            return []
        have = self._days(scope)
        done = min(hi, bisect.bisect_right(self.cal.closes, XT.inst(XT.now()) - arc.SETTLED_AFTER) - 1)   # the last session settled by now (candles_archive.settled_at's rule)
        return [k for k in range(lo, done + 1) if k not in have and (want is None or k in want)]

    def _archive_ask(self, scope, need):
        """The one ask of the archive for the sessions `need`, as it is made: (the size asked, the scope, its first session, its last) - of the days wanted only what the archive lacks."""
        import candle_store as cs
        return cs.archive_size(self.size), scope, self.cal.dates[need[0]], self.cal.dates[need[-1]]

    def _archive_work(self, scope, need):
        """How many asks of the archive the sessions `need` are, now (ingest.candle_work: one a month): none for a session it is never asked for."""
        import ingest
        size, scope, first, last = self._archive_ask(scope, need)
        return len(ingest.candle_work(size, [(scope, first, last)], kinds=("missing",)))

    def asks(self, rest, takes):
        """What held would ask for now of the trading days `rest`, for a read taking prices through `takes`, by held's own rules (_unheld, _unseen), nothing asked
        and no row read: (those of them, how many asks of the archive they are)."""
        out, made = set(), 0
        for lab, scope, lo, hi in self._labels(min(rest), max(rest)):
            need = self._unheld(scope, lo, hi, rest)
            n = self._archive_work(scope, need) if need else 0
            need, made = need if n else [], made + n
            k = None if self.kept else self._under_way(lab)
            out.update(need, [k] if k is not None and lo <= k <= hi and k in rest and _unseen_found(self.size, scope, takes) is not None else [])
        return out, made

    def held(self, k0, k1, takes, want=None, at=None):
        """The trading days k0..k1 it holds, the archive and the feed asked first for what it lacks. `takes`: the last moment the read takes
        prices at (taken_through; NEVER: none the feed could say) - the feed is asked for no moment after it. `want` (calendar indexes): the days
        actually wanted - only a wanted day the archive lacks is asked for (2026-10-12: a 1-day read whose stretch merely spanned a security's
        life asked its whole life of minutes, since the days left after the market's record lay on both sides of the life and the finer record
        was asked across it). What it holds once asked is holds()'s answer."""
        import derivations as _dv
        _dv.check()                                    # a store read on the way to an answer stops the instant the ask is cancelled
        import candle_store as cs
        for lab, scope, lo, hi in self._labels(k0, k1):
            need = self._unheld(scope, lo, hi, want)
            if need:
                _held(*self._archive_ask(scope, need), self.progress)
                self._dcache.pop(scope, None)
                if self._unheld(scope, lo, hi, want):
                    self.failed = self._archive_work(scope, need) > 0 or self.failed
                    q = _lack()
                    if q is not None:
                        q.lacked = True                              # a noting read: a session wanted is still missing after the ask
            k = None if self.kept else self._under_way(lab)   # the session under way is the source's to serve, never a kept file's
            if k is not None and lo <= k <= hi and (want is None or k in want):   # THE TRADING DAY THE FEED'S REACH LIES IN, whether or not the archive holds its close: candles may still come into it - asked of the feed for the moments the read takes that no answer has seen (_live: the reply written into the store, read like any rows)
                self.failed = _live(self.size, scope, takes) is not None or self.failed
        return self.holds(k0, k1, want, at)

    def holds(self, k0, k1, want=None, at=None):
        """THE TRADING DAYS k0..k1 IT HOLDS NOW, ASKING NOTHING (2026-11-07, the reach read from the records - reached_through): the sessions
        the store holds for each of its tickers' stretches, and the session under way where the file's tail is the feed's reply for the
        trading day the feed's reach lies in (as of `at`)."""
        import candle_store as cs
        out = set()
        for lab, scope, lo, hi in self._labels(k0, k1):
            have = self._days(scope)
            out |= {k for k in range(lo, hi + 1) if k in have} if hi - lo < len(have) else {k for k in have if lo <= k <= hi}
            k = None if self.kept else self._under_way(lab)
            if k is not None and lo <= k <= hi and k not in out and (want is None or k in want):
                if any(fk == k for fk, _reach in self._fed(scope, at)):   # the feed's reply is for the trading day under way
                    out.add(k)
        return out

    def read(self, k0, k1, at=None):
        import candle_store as cs
        w = self._window
        if w is not None and w[4] is not None and w[0] <= k0 and k1 <= w[1] and k1 >= w[4][0] and cs.market_tail(self.size, at=at) != w[4][1]:
            w = None                                          # the days kept hold the session under way from another reply than the one as of `at` (candle_store.reply): read again
        if w is None or not (w[0] <= k0 and k1 <= w[1]):
            a, b = k0, k1
            if k1 - k0 < self.AHEAD:
                b = min(k0 + self.AHEAD - 1, XT.begun_by(self.cal, XT.now_ns()))
                b = max(b, k1)
            import derivations as _dv
            _dv.check()
            rk = cs.market_tail(self.size, at=at) if cs.market(self.size) else None   # the reply the session under way is read from, asked before the read: a newer one landing meanwhile reads again next time, never the other way
            kr = self._tail_k(None, rk)
            cols, held_end = self._read(a, b, at)             # the world's cells where it holds them, the store's rows after (candle_store.read)
            w = self._window = (a, b, cols, XT.days_of(self.cal, cols["start"]), (kr, rk) if kr is not None and a <= kr <= b else None, held_end)   # each row's trading day, once (rows in time order); the reply's day and the reply, when the days kept hold it
        if (w[0], w[1]) == (k0, k1):
            out = w[2]
        else:
            i0, i1 = int(np.searchsorted(w[3], k0, side="left")), int(np.searchsorted(w[3], k1, side="right"))
            out = {f: v[i0:i1] for f, v in w[2].items()}
        mine = out["start"] >= w[5]                            # THE STORE ANSWERED the rows past the world's held end, from these files (answered.py: written by the answerer)
        if mine.any():
            answered.store(self.sid, self.size, int(out["start"][mine][0]), int(out["end"][mine][-1]), self.files())
        return out

    def reading(self, k0, k1, at=None):
        """WHAT ITS READ OF TRADING DAYS k0..k1 IS MADE OF NOW, ASKED WITHOUT READING A ROW: one identity a day (_read_ids over the store's
        reading of each of its tickers' stretches - candle_store.reading)."""
        import candle_store as cs
        firsts, ends = _days(self.cal, k0, k1)
        out = np.full(k1 - k0 + 1, NOTHING_READ, dtype=np.int64)
        for _lab, scope, lo, hi in self._labels(k0, k1):
            out[lo - k0:hi - k0 + 1] = _read_ids(self.size, scope, cs.reading(self.size, scope, int(firsts[lo - k0]), int(ends[hi - k0]), at=at), firsts[lo - k0:hi - k0 + 1])
        return out

    def read_reading(self, k0, k1, at=None):
        """Its candles of trading days k0..k1 and what they were made of, one identity a day, of the same reads (candle_store.read_reading).
        A reading is of the store's rows: a world holding cells of these days would answer them, and is refused (the laying reads through
        a world of records alone, world._cells_of)."""
        cols, held_end, ids = self._read(k0, k1, at, True)
        mine = cols["start"] >= held_end
        if mine.any():
            answered.store(self.sid, self.size, int(cols["start"][mine][0]), int(cols["end"][mine][-1]), self.files())
        return cols, ids

    def _read(self, k0, k1, at=None, reading=False):
        """The candles of trading days k0..k1 and where the world's held stretch ends: A CANDLE THE WORLD HOLDS IS READ FROM THE WORLD
        (an execution walking a record's candles read the store's rows of the very candle the decision read from the world's
        cells - two versions of one candle between a correction and its laying): the world's cells through its held end (world.held_rows,
        the one accessor), the store's rows after it. `reading`: also one identity a day of what the store's reads answered (read_reading)."""
        import candle_store as cs
        import world as W_
        firsts, ends = _days(self.cal, k0, k1)
        got = W_.held_rows(self.ds, self.sid, self.size, int(firsts[0]), int(ends[-1]), EVERY_PART)
        held_end = int(firsts[0]) if got is None else got[1]
        if reading and got is not None:
            raise ValueError("%s %s: a reading is of the store's rows, and the world holds cells of these days" % (self.sid, self.size))
        ids = np.full(k1 - k0 + 1, NOTHING_READ, dtype=np.int64) if reading else None
        parts = []
        for lab, scope, lo, hi in self._labels(k0, k1):
            a_ = max(int(firsts[lo - k0]), held_end)                 # the store read from the world's held end: what the world answered is never read twice
            if a_ < int(ends[hi - k0]):
                if reading:
                    p_, rd = cs.read_reading(self.size, scope, a_, int(ends[hi - k0]), at=at)
                    ids[lo - k0:hi - k0 + 1] = _read_ids(self.size, scope, rd, firsts[lo - k0:hi - k0 + 1])
                    parts.append(p_)
                else:
                    parts.append(cs.read(self.size, scope, a_, int(ends[hi - k0]), at=at))   # the file's rows, its tail (the session under way) among them
        parts = [p for p in parts if len(p["start"])]
        out = _empty_rows() if not parts else {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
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
        if got is not None:                                  # the world's candles through its held end, the store's after it
            hc = got[0]
            after = out["start"] >= held_end
            out = {k: np.concatenate([np.asarray(hc[k], dtype=out[k].dtype), out[k][after]]) for k in out}
        if reading:
            return out, held_end, ids
        return out, held_end


class NamedRecord(Record):
    """A TICKER AS THE BROKER AND THE LEDGER SAY IT, AT ONE SIZE (2026-10-11): each trading day, the stored candles of the security the
    ticker named that day (dataset_query.named_stretches - the edge from the broker's words to the ids); a ticker another security took
    later is never read as the first one's. A day the ticker named nobody is outside its life."""

    def __init__(self, ticker, size, ds, cal, progress=None):
        self.ticker, self.size, self.ds, self.cal, self.progress = ticker, size, ds, cal, progress
        self._recs = {}

    def _parts(self, k0, k1):
        for a, b, sid in dq.named_stretches(self.ticker, self.ds):
            lo = max(k0, bisect.bisect_left(self.cal.dates, a))
            hi = k1 if b is None else min(k1, bisect.bisect_right(self.cal.dates, b) - 1)
            if lo <= hi:
                if sid not in self._recs:
                    self._recs[sid] = StoreRecord(sid, self.size, self.ds, self.cal, self.progress)
                yield self._recs[sid], lo, hi

    def held(self, k0, k1, takes, want=None, at=None):
        out = set()
        for r, lo, hi in self._parts(k0, k1):
            out |= r.held(lo, hi, takes, want, at)
        return out

    def tail_reach(self, k, at=None):
        return next((rc for rc in (r.tail_reach(k, at) for r, _lo, _hi in self._parts(k, k)) if rc is not None), None)

    def unread(self, k0, k1):
        return [un for r, lo, hi in self._parts(k0, k1) for un in r.unread(lo, hi)]

    def read(self, k0, k1, at=None):
        parts = [r.read(lo, hi, at) for r, lo, hi in self._parts(k0, k1)]
        parts = [p for p in parts if len(p["start"])]
        if not parts:
            return _empty_rows()
        out = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
        return _take(out, np.argsort(out["start"], kind="stable"))

    def seen(self, k0, k1, held, at=None):
        out = np.full(k1 - k0 + 1, WHOLE, dtype=np.int64)
        for r, lo, hi in self._parts(k0, k1):
            out[lo - k0:hi - k0 + 1] = r.seen(lo, hi, {k for k in held if lo <= k <= hi}, at)
        return out

    def first(self):
        got = [max(lo, r.first() if r.first() is not None else lo) for r, lo, _hi in self._parts(0, len(self.cal.dates) - 1)]
        return min(got) if got else None

    def _every_part(self):
        return self._parts(0, len(self.cal.dates) - 1)

    def reads(self, cut):
        return "+".join(str(r.reads(cut)) for r, _lo, _hi in self._every_part())


_LARGEST = {}                                        # (the calendar, the sizes) -> their order: a pure function of the two, read for every name


def largest_first(cal, sizes):
    """Stored sizes in the order candles are built from them: a size others lie inside (exchange_time.nests) before them; sizes neither of
    which lies inside the other in their written order (the same order every run)."""
    sizes = sorted(sizes)
    ck = (id(cal), tuple(sizes))
    hit = _LARGEST.get(ck)
    if hit is None or hit[0] is not cal:
        hit = _LARGEST[ck] = (cal, sorted(sizes, key=lambda r: sum(1 for q in sizes if q != r and XT.nests(cal, q, r)), reverse=True))
    return list(hit[1])


def store_records(sid, ds=None, cal=None, progress=None, size=None):
    """A security's records in the candle store, the largest size first: the published sizes, the kept ones (candle_store.kept_sizes),
    and `size` when it is asked and not published - THE SIZE ASKED IS KEPT (2026-10-31): its record exists before its file does; the
    first read makes the file."""
    import candle_store as cs
    cal = cal or _cal()
    ds = ds or dq._load()
    if _rec(ds, sid) is None:
        raise dq.NoSuchSecurity(sid, ds)
    szs = lambda: set(cs.sizes()) | set(cs.kept_sizes()) | ({size} if size is not None and cs.keepable(size) else set())
    return [StoreRecord(sid, s, ds, cal, progress) for s in _found(("records of", size), lambda: largest_first(cal, szs()))]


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
        out["seen"] = np.empty(0, dtype=np.int64)
        out["ok"] = np.empty(0, dtype=bool)
    return out


class Cover:
    """The best stored candles for the trading days k0..k1 (`cols`, in time order) and how far each of those days is seen (`seen[k - k0]`,
    Record.seen: of the record that gave the day's candles; of a day none holds, the furthest any record whose candles fit has seen it)."""

    def __init__(self, cols, seen, k0):
        self.cols, self.seen, self.k0 = cols, seen, k0


def walk(records, size, cal, rest, t1, holds, rows=None):
    """WHICH RECORD SERVES WHICH TRADING DAYS, THE ONE WALK (cover, uncovered, seen_of, _held_reading and _to_ask take it): of the records whose candles lie inside candles of `size`
    (serves), the largest first, each takes those of the days `rest` that it holds - `holds(r, a, b)`, asked of the days left, a the first and b the last - but the days a candle of it
    ending after the stretch's end `t1` lies over, which are left to the next (_past_end); the smallest leaves none. -> each record tried, with the days it takes. `rest` (a set of calendar
    indexes) is taken from as the walk goes: the days a record may take while it is looked at, the days nobody took once the walk is done. `rows(r, have, late, below)`: where the caller
    reads, the candles it reads anyway; None where the caller need not know whether the days `late` are left (`below`: the smaller records); not given, the record's candles of `late` alone."""
    import derivations as _dv
    fit = [r for r in records if serves(r, size, cal)]
    for i, r in enumerate(fit):
        _dv.check()                                         # each record asked on the way to an answer: the asking job checked
        if not rest:
            return
        have = holds(r, min(rest), max(rest)) & rest
        if t1 is not None and r is not fit[-1]:
            have -= _past_end(r, have, cal, int(t1), lambda late: _looked_at(r, late, t1) if rows is None else rows(r, have, late, fit[i + 1:]))
        yield r, have
        rest -= have


def _looked_at(r, ks, t1):
    """A record's candles of the trading days `ks`, read to learn whether they are there: a look, in nobody's record of who was answered (answered.py)."""
    return answered.within((), r.read, min(ks), max(ks), t1)


def _tail_ended(r, k, t1):
    """Whether trading day k is the record's tail and the moment t1 lies at or past its reach: the feed's candle under way, its values the feed's own as of a moment by t1, though its end is ahead."""
    reach = r.tail_reach(k, t1)
    return reach is not None and reach <= t1


def _past_end(r, have, cal, t1, rows):
    """THE DAYS OF `have` THAT A CANDLE OF THE RECORD ENDING AFTER t1 LIES OVER, but its tail's (_tail_ended). The calendar says which days can have one, the record's own candles whether one is there: a day
    without one is served as it stands, so a security that did not trade is asked of no smaller record. `rows(late)`: the record's candles of the days `late`, None where the caller need not know (they are left)."""
    if not have:
        return set()
    k0, sp = min(have), XT.span(cal, t1, r.size)
    firsts, ends = _days(cal, k0, max(have))
    k_ = k0 + int(np.searchsorted(ends, t1 if sp is None else int(sp[0]), side="right"))   # the first day that ends after the candle holding t1 begins
    late = {k for k in have if k >= k_ and not _tail_ended(r, k, t1)}
    if not late:
        return late
    got = rows(late)
    if got is None:
        return late
    on = got["end"] > t1
    a, b = got["start"][on], got["end"][on]
    return {k for k in late if ((a < ends[k - k0]) & (b > firsts[k - k0])).any()}


def _record_seen(r, a, b, rest, t1, seen, k0, takes):
    """One record's word on how far the days a..b of `rest` are seen, written into `seen` (indexed from k0): a day it holds is seen as far
    as it says; a day it does not hold, as far as the furthest record has seen it. -> the days of `rest` it holds: what it lacks of what the
    read `takes` asked first (held); None, what it holds now (holds)."""
    hd = r.holds(a, b, rest, t1) if takes is None else r.held(a, b, takes, rest, t1)
    have = hd & rest
    ks = np.arange(a, b + 1)
    sn = r.seen(a, b, hd, t1)
    open_ = np.isin(ks, np.fromiter(rest, dtype=np.int64, count=len(rest)))
    mine = np.isin(ks, np.fromiter(have, dtype=np.int64, count=len(have)))
    seg = seen[a - k0:b - k0 + 1]
    seen[a - k0:b - k0 + 1] = np.where(mine, sn, np.where(open_, np.maximum(seg, sn), seg))   # a day no record holds: the furthest any has seen it
    return have


def seen_of(records, size, cal, k0, k1, takes, asked=None):
    """HOW FAR EACH TRADING DAY k0..k1 IS SEEN, AS cover FINDS IT FOR `size`, WITHOUT READING A CANDLE (2026-11-06: a candle the world holds
    is read from the world; how far its data reaches stays the records' word): the record that holds a day, the largest first, says how far
    it is seen; a day none holds, the furthest any has seen it. `takes`: the last moment the reader takes prices at (taken_through), asked for where
    nothing has seen it; None: by what the records hold now, nothing asked (reached_through). `asked`: a list the sizes of the records asked are
    written to, in order - the days of no other record were looked at."""
    rest = set(range(k0, k1 + 1))
    seen = np.full(max(0, k1 - k0 + 1), NEVER, dtype=np.int64)
    for r, _have in walk(records, size, cal, rest, None, lambda r, a, b: _record_seen(r, a, b, rest, None, seen, k0, takes)):
        if asked is not None:
            asked.append(r.size)
    return seen


def cover(records, size, cal, k0, k1, takes, t1=None, ids=None):
    """THE BEST STORED CANDLES FOR EACH TRADING DAY k0..k1: of the records whose candles lie inside candles of `size` (exchange_time.nests),
    for each day the largest that holds it (a week from its 1-day candles, today from its 1-minute ones while no 1-day candle of it is held).
    `records` the largest first. A Cover: the columns {start, end, o h l c v vw n, fed}, in time order, and how far each day is seen.
    THE CANDLE HOLDING THE STRETCH'S END IS BUILT AS IT STANDS THERE (2026-10-14): with `t1`, a record serves the day holding t1 only with
    candles that have ended by t1 - a record whose candle straddles t1 leaves that day to the next, down to the smallest, whose candles
    ending after t1 are dropped (the candle as of the last whole one) - except the record's own tail, the feed's candle under way, when
    t1 lies at or past its reach (before it the tail straddles t1 like any other). A candle has ended by t1 when its end has passed - one
    rule, whatever parts are shown (2026-10-15: a shortcut that called a candle complete at its last shown part's end is deleted).
    `takes`: the last moment the read takes prices at (taken_through; NEVER: none the feed could say): what the feed is asked for.
    `ids` (int64, one a day k0..k1): written with what each day's candles were made of, of the very reads that gave them (read_reading)."""
    rest = set(range(k0, k1 + 1))
    parts = []
    seen = np.full(max(0, k1 - k0 + 1), NEVER, dtype=np.int64)
    noting, tried = _UNREAD.get() is not None, []      # THE FEED'S FAILED ASKS OF THE SESSION UNDER WAY the records tried met (Record.unread), when the read notes them: said by the record that showed the day, or by every one tried when none did
    for r, have in walk(records, size, cal, rest, t1, lambda r, a, b: _record_seen(r, a, b, rest, t1, seen, k0, takes),
                        rows=None if ids is not None else lambda r, have, _late, _below: r.read(min(have), max(have), t1)):   # judged by the very read that serves the days: the record keeps it
        uns = [un for un in r.unread(min(rest), max(rest)) if un["k"] in rest] if noting else []
        if not have:
            tried += uns
            continue
        lo = min(have)
        if ids is None:
            got = r.read(lo, max(have), t1)
        else:
            got, rid = r.read_reading(lo, max(have), t1)
        dk = XT.days_of(cal, got["start"])
        on = np.isin(dk, np.fromiter(have, dtype=np.int64))
        if t1 is not None:                              # a candle ending after the end is no part of what is built there: the smallest record's (any other left the day), and never the tail's whose reach the end lies at or past
            past = on & (got["end"] > int(t1))
            for d in set(dk[past].tolist()):
                if not _tail_ended(r, d, int(t1)):
                    on &= ~((dk == d) & past)
        parts.append(_take(got, on))
        if ids is not None:
            mine = np.fromiter(have, dtype=np.int64, count=len(have))
            ids[mine - k0] = rid[mine - lo]
        for un in uns:
            if un["k"] in have:
                _note_unread([un], r.tail_reach(un["k"], t1))   # the day shown by this record, as far as its feed's last answer reached (None: its settled rows, never a tail)
            else:
                tried.append(un)
    _note_unread([un for un in tried if un["k"] in rest], None)   # the day no record could show
    parts = [p for p in parts if len(p["start"])]
    if not parts:
        return Cover(_empty_rows(), seen, k0)
    out = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    return Cover(_take(out, np.argsort(out["start"], kind="stable")), seen, k0)


def serves(record, size, cal):
    """May `record` serve candles of `size`? A record of prices when its candles lie inside them (exchange_time.nests - a week from its
    1-day candles); A RECORD EXACT TO ITS SIZE (a universe's line, breadth 2026-10-20: the share at one size is not made of the share at a
    finer one) only candles of its own size."""
    return record.size == size if getattr(record, "exact", False) else XT.nests(cal, record.size, size)


def uncovered(records, size, cal, k0, k1, takes):
    """The trading rest k0..k1 the series has candles in that no record whose candles lie inside candles of `size` holds - its candles of
    `size` those rest cannot be built (the data they need does not exist; a day it did not trade is not one of them). `takes`: the last
    moment the read it is asked for takes prices at, as cover's."""
    rest = set(range(k0, k1 + 1))
    for _r, _have in walk(records, size, cal, rest, None, lambda r, a, b: r.held(a, b, takes, rest)):
        pass
    out = set()
    if rest:
        for r in records:
            if getattr(r, "exact", False):                 # a record exact to another size says nothing about this one (a universe's line has no value before its average)
                continue
            if not serves(r, size, cal):
                got = r.read(min(rest), max(rest))
                out |= set(XT.days_of(cal, got["start"]).tolist()) & rest
    return out


KEYS_PIECE = 32_768                                   # moments the one cut is asked at once between two checks of the asking job


def _keys(cal, start, end, size, parts, pool):
    """Each stored candle's place: (the candle of `size` it lies in - start, end - and whether it is kept). A stored candle that lies
    inside one part of its trading day is kept only when that part is; one spanning parts (a whole trading day) always. `pool`: a
    stored candle inside the pre-market or the after-hours belongs to that part's one candle of the day."""
    pre, op, cl, post = XT.day_parts(cal)
    k = np.clip(XT.days_of(cal, start), 0, None)
    in_pre, in_post = end <= op[k], start >= cl[k]
    in_ses = (start >= op[k]) & (end <= cl[k])
    keep = np.where(in_pre, parts[0], np.where(in_post, parts[2], np.where(in_ses, parts[1], True)))
    import derivations as _dv
    _dv.check()                                        # the one cut over every candle read: the asking job checked before it and between its pieces (2026-10-14: a warm two-year read of minutes spent 1.7 s inside one cut with no check - the contract's profile case on the gate's server)
    if len(start) <= KEYS_PIECE:
        s, e = XT.span_many(cal, start, size)
    else:
        ss, ee = [], []
        for i in range(0, len(start), KEYS_PIECE):
            s_i, e_i = XT.span_many(cal, start[i:i + KEYS_PIECE], size)
            ss.append(s_i); ee.append(e_i)
            _dv.check()
        s, e = np.concatenate(ss), np.concatenate(ee)
    if pool:
        s = np.where(in_pre, pre[k], np.where(in_post, cl[k], s))
        e = np.where(in_pre, op[k], np.where(in_post, post[k], e))
    return s, e, keep & (s >= 0)


def reduce(cov, size, cal, t0=None, t1=None, parts=SESSION, pool=False):
    """THE ONE REDUCER: the candles of `size` overlapping [t0, t1) (nanoseconds; None = open) from the stored candles of `cov` (cover's) -
    each by the rule: the first open, the highest high, the lowest low, the last close, the volume and trades summed, the VWAP weighted by
    volume over the candles that carry one (none when none does); a stored candle with no close is passed over; the parts of the trading day
    `parts` allows (`pool`: the pre-market and the after-hours one candle each a day). A series with its closes alone (a basket's line) has
    no open, high, low or VWAP: none comes out. Columns {start, end, o h l c v vw n, fed, seen, ok} - `seen`: how far its data is seen
    (candle_seen_of, the cover's word); `ok`: THE DATA REACHES ITS END, its seen at or past it - a candle is known once its end has passed
    and it is ok."""
    out = reduce_rows(cov.cols, size, cal, t0, t1, parts, pool)
    out["seen"] = candle_seen_of(cov, cal, out["start"], out["end"])
    out["ok"] = out["seen"] >= out["end"]
    return out


def reduce_rows(got, size, cal, t0=None, t1=None, parts=SESSION, pool=False):
    """The one reducer over stored candles given as columns (reduce's rule), without the reach: what the store keeps a size by
    (candle_store._refresh_kept, 2026-10-31) and what reduce adds `ok` to."""
    t0 = -1 if t0 is None else int(t0)
    t1 = np.iinfo(np.int64).max if t1 is None else int(t1)
    s, e, keep = _keys(cal, got["start"], got["end"], size, parts, pool)
    keep &= ~np.isnan(got["c"])                              # a stored candle with no close is no candle
    keep &= (e > t0) & (s < t1)
    idx = np.flatnonzero(keep)
    if not len(idx):
        return _empty_rows()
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
    return {"start": S[first], "end": E[first], "o": got["o"][idx][first], "c": got["c"][idx][last],
            "h": np.maximum.reduceat(got["h"][idx], first), "l": np.minimum.reduceat(got["l"][idx], first),
            "v": np.where(hasv, np.add.reduceat(v, first), np.nan), "vw": np.where(wvol > 0, wsum / np.where(wvol > 0, wvol, 1.0), np.nan),
            "n": np.add.reduceat(np.nan_to_num(got["n"][idx], nan=0.0), first)}


def _reaches(cov, cal, S, E):
    """For candles [S, E): does the data reach each one's end - its seen (candle_seen) at or past it?"""
    return candle_seen_of(cov, cal, S, E) >= np.asarray(E, dtype=np.int64)


def candle_seen(r_starts, r_ends, r_seens, S, E):
    """HOW FAR THE DATA OF EACH CANDLE [S, E) IS SEEN, FROM THE REPLIES IT IS MADE OF (2026-11-14, by moments): of the replies whose
    stretch meets the candle's, the least seen among those seen short of their stretch's end - a reply seen whole limits nothing - else
    the last one's seen; NEVER where none meets it. The replies in order, their stretches apart; whatever stretch a reply covers (a
    session, a part of one, two), the one rule. Moments, numpy."""
    rs, re_, rv = (np.asarray(x, dtype=np.int64) for x in (r_starts, r_ends, r_seens))
    S, E = np.asarray(S, dtype=np.int64), np.asarray(E, dtype=np.int64)
    out = np.full(len(S), NEVER, dtype=np.int64)
    if not len(rs) or not len(S):
        return out
    lo = np.searchsorted(re_, S, side="right")                 # the first reply ending after the candle begins
    hi = np.searchsorted(rs, E, side="left")                   # past the last one beginning before it ends
    has = hi > lo
    if not has.any():
        return out
    limit = np.where(rv < re_, rv, WHOLE)                       # a reply seen short of its end limits a candle at its seen
    m = _range_min(limit, lo[has], hi[has])
    out[has] = np.where(m < WHOLE, m, rv[hi[has] - 1])
    return out


def _range_min(a, lo, hi):
    """The least of a[lo_i:hi_i] for each i (hi_i > lo_i), by a sparse table: numpy."""
    levels = [a]
    while (1 << len(levels)) <= len(a):
        half = 1 << (len(levels) - 1)
        levels.append(np.minimum(levels[-1][:-half], levels[-1][half:]))
    k = np.floor(np.log2(hi - lo)).astype(np.int64)
    out = np.empty(len(lo), dtype=a.dtype)
    for j in np.unique(k):
        on = k == j
        out[on] = np.minimum(levels[j][lo[on]], levels[j][hi[on] - (1 << int(j))])
    return out


def candle_seen_of(cov, cal, S, E):
    """candle_seen over a cover's word (cover's seen: how far each trading day it holds is seen, the record's own word) - each of its days
    the stretch one reply covers."""
    n = len(cov.seen)
    if not n:
        return np.full(len(S), NEVER, dtype=np.int64)
    pre, _op, _cl, post = XT.day_parts(cal)
    return candle_seen(pre[cov.k0:cov.k0 + n], post[cov.k0:cov.k0 + n], cov.seen, S, E)


def capped(seen, ends, at):
    """THE ONE SEEN CAP: how far each candle was seen, capped at its own end and at the moment `at`. Exact for what a run read before
    `at`: it only ever compared a candle's seen with moments inside it and at or before its own moment, so past both every comparison it
    made has the same answer (timeline.seen_through, before)."""
    return np.minimum(np.asarray(seen, dtype=np.int64), np.minimum(np.asarray(ends, dtype=np.int64), int(at)))


def before(cov, cut, cal):
    """WHAT A COVER HOLDS BEFORE THE CUT, AS A BUILD TO cut.at READS IT: the stored candles of the candles of cut.size begun before the
    moment (one in no trading day is in no candle) and how far each such candle was seen, by the build's own rule (candle_seen_of) with
    the one cap (capped). One definition: every record's answer (Record.reads) and the series' records together (timeline.records_read).
    -> (the stored candles' columns, each candle's capped seen in the order of their starts)."""
    S, E = XT.span_many(cal, cov.cols["start"], cut.size)
    on = (S >= 0) & (S < cut.at)
    S, first = np.unique(S[on], return_index=True)
    E = E[on][first]
    return {f: v[on] for f, v in cov.cols.items()}, capped(candle_seen_of(cov, cal, S, E), E, cut.at)


def read_id(cols, seen):
    """A READ AS ONE ID: every column's bytes under its name, in the names' order, and the seen - the same in every process."""
    h = hashlib.blake2b(digest_size=16)
    for f in sorted(cols):
        h.update(f.encode("utf-8"))
        h.update(np.ascontiguousarray(cols[f]).tobytes())
    h.update(np.ascontiguousarray(seen, dtype=np.int64).tobytes())
    return h.hexdigest()


def _days(cal, k0, k1):
    """THE BOUNDS OF TRADING DAYS k0..k1: each one's first moment and its end, as moments (the calendar's own arrays, cut to the stretch) -
    what a record's read is cut by and what a reading's days begin at."""
    pre, _op, _cl, post = XT.day_parts(cal)
    return np.asarray(pre[k0:k1 + 1], dtype=np.int64), np.asarray(post[k0:k1 + 1], dtype=np.int64)


def _reached_now(cal):
    """The calendar index of the trading day the feed's reach (now less its delay) lies in, -1 when it lies in none."""
    return int(XT.days_of(cal, np.array([XT.now_ns() - arc.FEED_DELAY], dtype=np.int64))[0])


def _carried(sid, cal, k0, k1, ds):
    """The tickers a security carried over the trading days k0..k1 (label_stretches)."""
    return label_stretches(sid, cal.dates[k0], cal.dates[k1], ds)


def days_for(cal, size, t0=None, t1=None):
    """The trading days (k0, k1) the candles of `size` overlapping [t0, t1) are read from: the candle holding t0 whole from its start, and
    every day begun before t1. A READ CUT AT A MOMENT READS NO DAY BEGUN AFTER IT: the candle holding t1 is built as it stands there, and
    nothing of a day whose first part begins at or after t1 has ended by t1 - such a day was read whole and dropped, and on the way the
    session under way, which the market's reply did not reach as of t1, fell to each name's own record and was asked of the feed for
    candles the cut then dropped (a group's line over a week cut at the world's last day: 17.4 s on the feed). No candle exists after today."""
    pre, _op, _cl, post = XT.day_parts(cal)
    t0 = 0 if t0 is None else int(t0)
    t1 = int(post[-1]) if t1 is None else int(t1)
    k0 = int(np.searchsorted(post, t0, side="right"))
    k1 = int(np.searchsorted(pre, t1, side="left")) - 1
    if k1 < k0:
        return k0, k1
    a = XT.span(cal, max(t0, int(pre[k0])), size)            # the candle holding the stretch's start, read whole from its start
    if a is not None:
        k0 = min(k0, int(XT.days_of(cal, [a[0]])[0]))
    return k0, min(k1, XT.begun_by(cal, XT.now_ns()))


def taken_through(t1, parts):
    """THE LAST MOMENT A READ TAKES PRICES AT, of what the feed can say now: a read to the moment t1 (None: open) of the `parts` of the trading day
    takes them through the latest moment the market traded in those parts by t1 and by the feed's reach (the calendar's one answer,
    exchange_time.latest_traded). WHAT A READ ASKS THE FEED FOR IS THIS MOMENT AGAINST WHAT THE NAME'S ANSWERS HAVE SEEN (_live): derived where the
    read is born, from its own end and its own parts, never said for it."""
    reach = XT.now_ns() - arc.FEED_DELAY
    return XT.latest_traded(_cal(), reach if t1 is None else min(int(t1), reach), parts)


def taken_past(t1, parts, to):
    """What a read asks the feed for (taken_through) of a name held through `to`: NEVER where every moment the stretch takes is held."""
    takes = taken_through(t1, parts)
    return NEVER if takes <= to else takes


def rows(sid, size, t0=None, t1=None, parts=SESSION, pool=False, flow=False, progress=None, world=None):
    """THE ONE ACCESSOR (a candle is one concept at every size): a security's candles of `size` overlapping the
    moments [t0, t1) (nanoseconds; None = open), each built whole by the one reducer from the best stored candles for its days (cover: the
    security's records in the store - its names, its splits; the session under way is the store's own tail, the feed's reply added to
    the one format - 2026-10-13). Columns {start, end (nanoseconds), o h l c, v (shares), vw, n}; `flow`: also mfv, lit (shares) - the
    money-flow volume and the volume of the candle's own FLOW_SIZE candles with a range, NaN where it has none. `world`: whose records
    say the security's tickers and splits - the loaded world (every reader), or the facts a build is making (dataset_query.identity_of,
    world.build_matrix). THE NEWEST CANDLE HAS ONE VERSION (2026-11-04): a reader is answered by the world wherever the world holds the candle (world.held_rows), and the store and the feed's reply answer what comes after it; only the laying, which names
    the facts it builds, reads the store for a candle the world will hold. So chart, map and engine cannot read two versions of one candle."""
    import derivations as _dv
    _dv.check()                                        # THE ONE ACCESSOR checks the asking job: every read on the way to an answer stops the instant the ask is cancelled
    cal = _cal()
    ds = dq._load() if world is None else world
    held = None
    if world is None and not pool:
        import world as W                                # (world imports this module: resolved lazily, never at import time)
        held = W.held_rows(ds, sid, size, t0, t1, parts)
    if held is not None and not flow and t1 is not None and held[1] >= int(t1):
        return held[0]                                   # the world's whole answer
    to = NEVER if (world is not None or pool) else W.holds_to(ds, size)(sid)   # HOW FAR THE WORLD HOLDS WHAT IS READ: the laying's candles and a pooled ask's are none of the world's; of any other the feed is asked for no moment the world holds
    if held is None:
        return _stored(sid, ds, cal, size, t0, t1, parts, pool, flow, progress, to) if (flow or world is not None) else _past_held(sid, ds, cal, size, t0, t1, parts, pool, progress, to)
    out, after = held
    if t1 is None or after < int(t1):
        more = _past_held(sid, ds, cal, size, after, t1, parts, pool, progress, to)
        out = {k: np.concatenate([out[k], more[k]]) for k in out}
    if flow:                                           # the flow columns are the candle's own FLOW_SIZE candles', on the candles the world holds
        fl = _stored(sid, ds, cal, size, t0, t1, parts, pool, True, progress, to)
        at = np.searchsorted(fl["start"], out["start"])
        on = at < len(fl["start"])
        on[on] = fl["start"][at[on]] == out["start"][on]
        for k in ("mfv", "lit"):
            out[k] = np.full(len(out["start"]), np.nan)
            out[k][on] = fl[k][at[on]]
    return out


_TAIL = {}                                         # (size, parts, pool) -> (the reply's moment asked, the world it read names by, {sid: (its candle under way, the answers it was made from)}): the newest reply's table, names added as asked (tail)
_TAIL_LOCK = threading.Lock()


def tail(sids, size, t, parts=SESSION, pool=False):
    """THE CANDLE UNDER WAY OF EVERY NAME ASKED, FROM THE MARKET'S ONE REPLY (A CANDLE IS THE SUM OF ITS RECORDS; THE SERVED FACTS ARE THE
    REPLY'S): the reply as of the moment `t` (candle_store.reply) holds one record per name, its stretch the session so far; it lands on the
    candle of `size` that holds that whole stretch (serves: the record's candles lie inside it) and on no other. -> {sid: the candle's
    columns as reduce answers them, `seen` and `ok` among them - candle_seen over the replies it is made of}: its records the name's candles ended inside it before the session (the one accessor: the world
    where it holds them) and the reply's record, as the name's own record reads it - the ticker it carries that day, its splits, how far the
    reply reached for it (StoreRecord) - summed by the one reducer. {} when the reply as of `t` lands on no candle of `size` (a candle that
    does not hold the session's stretch is summed from the name's own records: rows) or there is none (no session under way; a frozen
    instance). A name with no record in the reply is not in it. Read once per reply for every name: the reply decoded once
    (candle_store.reply_columns), the table kept with the reply it read and the world whose names, tickers and splits it read, names added
    as they are asked; a reply as of an earlier moment is answered and not kept. A candle kept carries the record of the answers it was made from, and who
    reads it has them in its own (answered.taken), whoever it was made for."""
    import candle_store as cs
    cal = _cal()
    msz = _market_size(cal, size)
    rp = None if msz is None else cs.reply(msz, at=None if t is None else int(t))
    if rp is None:
        return {}
    ds = dq._load()
    ck = (size, tuple(parts), bool(pool))
    with _TAIL_LOCK:
        hit = _TAIL.get(ck)
        keep = hit is None or rp["asked"] >= hit[0]                   # the newest reply read so far is kept; one as of an earlier moment is answered, not kept
        if keep and (hit is None or hit[0] != rp["asked"] or hit[1] is not ds):
            hit = _TAIL[ck] = (rp["asked"], ds, {})
        table = hit[2] if keep else {}
        want = [s_ for s_ in sids if s_ not in table]
    if want:
        made = _tail_made(want, size, msz, rp, ds, cal, parts, pool)
        with _TAIL_LOCK:
            table.update(made)
    out = {}
    for s_ in sids:
        if table.get(s_) is not None:
            out[s_], rec = table[s_]
            answered.taken(rec)
    return out


def _market_size(cal, size):
    """The store's whole-market record whose stretch a candle of `size` holds (tail reads the session under way from its one reply), or None."""
    import candle_store as cs
    return next((sz for sz in cs.sizes() if cs.market(sz) and XT.nests(cal, sz, size)), None)


def _note_market_unread(sid, ds, size, shown):
    """A candle under way read from the market's one reply (tail) while the feed's last ask of that reply failed: the failure noted by the read
    under way, if one notes (unread_noted), with how far the candle is seen."""
    import candle_store as cs
    if _UNREAD.get() is None:
        return
    msz = _market_size(_cal(), size)
    un, mt = cs.unread_of(msz, pf.MARKET), cs.market_tail(msz)
    if un is not None and mt is not None and un["session"] == mt[0]:
        m = _rec(ds, sid)
        _note_unread([dict(un, name=dq.ticker_now(m) if m is not None else sid, size=msz)], shown)


def _tail_made(sids, size, msz, rp, ds, cal, parts, pool):
    """tail's candles for `sids`, each with the record of the answers it was made from (answered.py), from the reply `rp` of the store's size `msz` (None for a name with no record in it), in moments: the
    reply's record is the session under way's when its stretch - the market's candle holding where it begins (rp["since"]) - holds now less
    the feed's delay, and a name's record in it is filed under the ticker the security carries now; the candle of `size` holding it is that
    record summed with the name's candles before it inside the candle, as the one accessor answers them; its seen (candle_seen) is over
    those candles, each with the seen the accessor answers, and the reply's own record, seen to its reach."""
    import candle_store as cs
    since = int(rp["since"])                                      # where the reply's record begins
    rsp, sp = XT.span(cal, since, msz), XT.span(cal, since, size)   # the stretch it covers; the candle of `size` holding it
    under = XT.now_ns() - arc.FEED_DELAY                          # the moment the feed's reach lies at
    if rsp is None or sp is None or not int(rsp[0]) <= under < int(rsp[1]):
        return dict.fromkeys(sids)                                # no session under way is the reply's: no candle of it is under way
    s0, e0, r_end = int(sp[0]), int(sp[1]), int(rsp[1])
    cols = cs.reply_columns(rp)
    reach_all = rp["asked"] - arc.FEED_DELAY
    out = {}
    for sid in sids:
        m = _rec(ds, sid)
        lab = dq.ticker_now(m) if m is not None else None          # the ticker it carries now: its record's name in the reply
        at = rp["index"].get(lab.replace("-", ".")) if lab else None
        if at is None:
            out[sid] = None
            continue
        rec = {f: v[at[0]:at[1]] for f, v in cols.items()}
        marks = _split_marks(sid, ds)
        if marks:                                                 # its splits as its own record applies them (StoreRecord._read)
            f_ = np.ones(len(rec["start"]))
            for tm, fac in marks:
                f_[rec["start"] < tm] *= fac
            rec = dict(rec, **{c: rec[c] * f_ for c in ("o", "h", "l", "c", "vw")}, v=rec["v"] / f_)
        reach = min(reach_all, int(np.max(rec["end"]))) if len(rec["end"]) else reach_all   # how far the reply reached for it (candle_store.tail_of)
        with answered.recording() as read_:
            before = rows(sid, msz, s0, since, EVERY_PART, False) if s0 < since else _empty_rows(ok=True)   # the candle began before the record: its candles there, as the one accessor answers them
        got = reduce_rows({f: np.concatenate([before[f], rec[f]]) for f in rec} if len(before["start"]) else rec, size, cal, s0, e0, parts, pool)
        got["seen"] = candle_seen(np.r_[before["start"], since], np.r_[before["end"], r_end], np.r_[before["seen"], reach], got["start"], got["end"])
        got["ok"] = got["seen"] >= got["end"]
        out[sid] = got, read_
    return out


def _past_held(sid, ds, cal, size, t0, t1, parts, pool, progress, to):
    """A security's candles of `size` over [t0, t1) the world does not answer: the candle the market's one reply lands on read from its
    table (tail - the session under way's record, every name's at once), every other from the store (_stored). `to`: how far the world holds
    the name's candles (world.holds_to)."""
    tb = tail([sid], size, t1, parts, pool).get(sid)
    s0 = _stored_to(tb, t0, t1)
    if s0 == t1:
        return _stored(sid, ds, cal, size, t0, t1, parts, pool, False, progress, to)
    _note_market_unread(sid, ds, size, int(tb["seen"][-1]))
    before = _stored(sid, ds, cal, size, t0, s0, parts, pool, False, progress, to) if (t0 is None or int(t0) < s0) else _empty_rows(ok=True)
    return {k: np.concatenate([before[k], tb[k]]) for k in before}


def _stored_to(tb, t0, t1):
    """Where the store's part of [t0, t1) ends for a name whose candle the market's one reply answers (`tb`, tail's columns of it): that candle's start; t1 where
    the reply answers no candle of the stretch."""
    if tb is not None and len(tb["start"]) and (t0 is None or int(t0) < int(tb["end"][0])) and (t1 is None or int(t1) > int(tb["start"][0])):
        return int(tb["start"][0])
    return t1


def read_reading(sid, size, t0, t1, parts, world):
    """THE ONE ACCESSOR'S READ AND WHAT IT WAS MADE OF (the laying's read, world._cells_of): the candles rows answers for the records of
    `world` alone, and (k0, firsts, ids) - for each trading day k0.. of the read (beginning at the moments `firsts`) one identity of what its candles were made of, of the very reads
    that gave them: the store's reading of the file the day's record read it from (cover's choice: the largest record that holds the day;
    candle_store.read_reading), mixed with that file (_read_ids); NOTHING_READ for a day no record held. A change of any row of any session
    of a file a day reads moves that day's identity and no other's; the session under way is candle_store.UNDER_WAY's."""
    rd = {"rows": True}
    cols = _stored(sid, world, _cal(), size, t0, t1, parts, False, False, None, NEVER, rd)
    return cols, (rd["k0"], rd["firsts"], rd["ids"])


def reading(sid, size, t0, t1, world):
    """WHAT read_reading WOULD ANSWER NOW, WITHOUT READING WHAT IT IS MADE OF: (k0, firsts, ids) of the same days, each day the record the one walk gives
    it to now (walk, as cover takes it; holds: nothing asked) and the store's reading of its file (candle_store.reading - the tables, no row where they are bound).
    Equal to read_reading's day for day when nothing moved: a keeper compares the two to know what to read again. A stretch ending at the
    end of a candle of `size` (a cube's reach) is the one asked; inside a day whose later candles a record holds, that day is looked at alone (_past_end). A READING
    IS EXACT OR REFUSED: a stretch ending anywhere else is refused, naming it - never answered approximately."""
    return _reading(sid, size, t0, t1, world)


def _reading(sid, size, t0, t1, world, asked=None):
    """reading, the sizes of the records asked written to `asked` (_held_reading)."""
    cal = _cal()
    sp = None if t1 is None else XT.span(cal, int(t1) - 1, size)
    if sp is None or sp[1] != int(t1):
        raise ValueError("%s %s: no reading of the stretch ending %s - it ends at no candle's end of the size, and a reading is exact or not "
                         "answered" % (sid, size, "at no moment" if t1 is None else XT.wall(int(t1), True)))
    rd = {"rows": False, "asked": asked}
    _stored(sid, world, cal, size, t0, t1, None, False, False, None, NEVER, rd)
    return rd["k0"], rd["firsts"], rd["ids"]


def version(sid, size, t0, t1, ds):
    """WHAT THE STORE ANSWERS A SECURITY'S CANDLES OF `size` OVER [t0, t1) FROM, LOOKED AT WITHOUT READING A ROW: (the words, whether the
    stretch reaches a session the feed is still filling), or None while a file of it is being written. Every record that serves the size
    has its words (_words), so whichever of them cover takes a day from, the same words are the same candles. A look, cheaper
    than a reading and wider: words that moved say only that the reading is to be asked (reading: exact, session by session)."""
    got = _read_words(sid, size, t0, t1, ds)
    return None if got is None else ((got[0],) + got[1], got[2])


def _read_words(sid, size, t0, t1, ds, look=None, n=None):
    """_words of the trading days a read of [t0, t1) takes, as the read itself chooses them (_stored)."""
    rd = {"look": look, "n": n}
    _stored(sid, ds, _cal(), size, t0, t1, None, False, False, None, NEVER, rd)
    return rd["words"]


def _words(sid, size, k0, k1, at, ds, look, n=None):
    """WHAT THE RECORDS OF `size` ANSWER THE TRADING DAYS k0..k1 OF A SECURITY FROM, THE ONE DEFINITION (version, and what is kept under it - _kept_under):
    (the words every record shares, each record's own - the first `n` of them, the largest first; None all -, whether the feed is still
    filling a session of them), or None while a file is being written. Shared: the days, the tickers it carried over them and the day under way
    when it is one of them (the clock's: a tail is held for it, holds). A record's: its size and candle_store.version of its file under each ticker,
    read as of `at` - by `look` (candle_store.Look: many names at once; None: each file opened)."""
    import candle_store as cs
    cal = _cal()
    if k1 < k0:
        return (k0, k1), (), False
    files = look or cs.Look()                                # what is the same for every name asked, found once a look
    sizes = files.once(("records", size), lambda: [r.size for r in store_records(sid, ds, cal, size=size) if serves(r, size, cal)])
    t0, t1 = files.once(("bounds", k0, k1), lambda: [int(x) for x in (_days(cal, k0, k0)[0][0], _days(cal, k1, k1)[1][0])])
    under = files.once("under way", lambda: _reached_now(cal))
    labels = tuple(_carried(sid, cal, k0, k1, ds))
    shared = (k0, k1), labels, (under, dq.ticker_now(_rec(ds, sid))) if k0 <= under <= k1 else None
    each, filling = [], False
    for z in sizes[:n]:
        own = [z]
        for lab, _a, _b in labels:
            got = cs.version(z, lab.replace("-", "."), t0, t1, at=at, look=look)
            if got is None:
                return None
            own.append(got[0])
            filling = filling or got[1]
        each.append(tuple(own))
    return shared, tuple(each), filling


_STOOD = Memo(1 << 16)                               # (what was asked, of whom) -> (the words it was answered from, the answer): _kept_under. A few hundred bytes each


def _kept_under(key, words, make):
    """AN ANSWER OF THE RECORDS, KEPT UNDER WHAT IT WAS ANSWERED FROM, by this process: `make()` -> (the answer, how many records it asked, the
    largest first); `words(n)` -> the words of the first n records now (None: of all), None while they cannot be said. Kept with the words of the records it asked and of no
    other: a record is asked for the days those before it lack, so while their words stand no other is asked. The words are found
    before the answer is made, so what moves meanwhile is another word at the next look. A process's first ask makes every answer."""
    hit = _STOOD.get(key)
    if hit is not None and words(len(hit[0][1])) == hit[0]:
        return hit[1]
    was = words(None)
    got, n = make()
    if was is not None:
        _STOOD.put(key, ((was[0], was[1][:n]), got))
    return got


def reading_moved(sid, size, t0, t1, world, held, look):
    """A KEEPER'S QUESTION (world._to_read_again): does `reading` answer now what the keeper's row read? None where it does; else the first moment of the
    first trading day answered otherwise, either way. `held(k0, n)`: the row's own identities of the n trading days from k0. The answer's digest is kept
    under what it was answered from (_kept_under), so a name nothing was written of costs its words and no file is opened; what the row holds is
    compared every time, so a row whose own reading was lost is told like one whose candles moved."""
    digest = lambda ids: hashlib.blake2b(np.ascontiguousarray(ids, dtype=np.int64).tobytes(), digest_size=16).digest()
    made = []

    def words(n):
        got = _read_words(sid, size, t0, t1, world, look, n)
        return None if got is None else got[:2]

    def make():
        asked = []
        made.append(_reading(sid, size, t0, t1, world, asked))
        return (made[0][0], len(made[0][2]), digest(made[0][2])), len(asked)
    k0, n_, said = _kept_under(("reading", look.place, sid, size, t0, t1), words, make)
    mine = held(k0, n_)
    if said == digest(mine):
        return None
    _k0, firsts, ids = made[0] if made else reading(sid, size, t0, t1, world)
    differ = np.flatnonzero(mine != ids)
    return int(firsts[differ[0]]) if len(differ) else None


def _seen_now(sid, size, k0, k1, ds, look):
    """seen_of's word of a security's records for the trading days k0..k1, nothing asked of the archive or the feed - kept under what it was answered from
    (_kept_under), the packs' frames among it: an ask that confirmed what was held moves how far a session is seen and no candle."""
    def words(n):
        got = _words(sid, size, k0, k1, None, ds, look, n)
        return None if got is None else (got[0], tuple((own, tuple(look.pack(own[0], lab.replace("-", "."))[0] for lab, _a, _b in got[0][1])) for own in got[1]))

    def make():
        asked = []
        return seen_of(store_records(sid, ds, _cal(), size=size), size, _cal(), k0, k1, None, asked), len(asked)
    return _kept_under(("seen", look.place, sid, size, k0, k1), words, make)


def _held_reading(recs, size, cal, k0, k1, t1, ids, asked=None):
    """reading's choice: for each day the record the walk gives it to, of what is held now - the largest serving `size` that holds it and has no candle ending after `t1` over it (walk) -, its reading written into `ids`. `asked`: as seen_of's."""
    rest = set(range(k0, k1 + 1))
    for r, have in walk(recs, size, cal, rest, t1, lambda r, a, b: r.holds(a, b, rest, t1)):
        if asked is not None:
            asked.append(r.size)
        if not have:
            continue
        lo = min(have)
        got = r.reading(lo, max(have), t1)
        mine = np.fromiter(have, dtype=np.int64, count=len(have))
        ids[mine - k0] = got[mine - lo]


def _stored(sid, ds, cal, size, t0, t1, parts, pool, flow, progress, to, rd=None):
    """The security's candles of `size` over [t0, t1) from the store and the feed's reply (see rows). `rd`: a reading asked
    (read_reading, reading) - its days' first index and their identities written into it; {"rows": False} reads no row, the records asked written to its "asked";
    with a "look", what it is answered from alone is written, its "words" (_read_words); with "asks", what the read would ask alone is added to it, a cover each: (the records,
    the size, the moment prices are taken through, the end, _to_ask's three). `to`: how far the world holds these candles (world.holds_to; NEVER: none of
    them) - the feed is asked for the moments the stretch takes past it alone."""
    k0, k1 = days_for(cal, size, t0, t1)
    ids = None
    if rd is not None and "look" in rd:
        rd["words"] = _words(sid, size, k0, k1, t1, ds, rd["look"], rd["n"])
        return None
    if rd is not None and "rows" in rd:
        ids = rd["ids"] = np.full(max(0, k1 - k0 + 1), NOTHING_READ, dtype=np.int64)
        rd["k0"], rd["firsts"] = k0, _days(cal, k0, k0 + len(ids) - 1)[0]
        if not rd["rows"]:
            if k1 >= k0:
                _held_reading(store_records(sid, ds, cal, progress, size), size, cal, k0, k1, t1, ids, rd["asked"])
            return None
    if k1 < k0:
        return _empty_rows(flow, ok=True)
    recs = store_records(sid, ds, cal, progress, size)
    takes = taken_past(t1, parts, to)
    if rd is not None and "asks" in rd:
        for z in (size, FLOW_SIZE) if flow else (size,):
            ask = _to_ask(recs, z, cal, k0, k1, takes, t1)
            if ask is not None:
                rd["asks"].append((recs, z, takes, t1) + ask)
        return None
    out = reduce(cover(recs, size, cal, k0, k1, takes, t1, ids), size, cal, t0, t1, parts, pool)
    if flow:
        out = dict(out)
        fl = cover(recs, FLOW_SIZE, cal, k0, k1, takes, t1).cols    # the candle's own FLOW_SIZE candles, whichever stored candles built its prices
        fs, _fe, fkeep = _keys(cal, fl["start"], fl["end"], size, parts, pool)
        h_, l_, c_, v_ = fl["h"], fl["l"], fl["c"], fl["v"]
        fm = fkeep & ~(np.isnan(h_) | np.isnan(l_) | np.isnan(c_) | np.isnan(v_)) & (v_ > 0) & (h_ > l_)
        n_ = len(out["start"])
        at = np.searchsorted(out["start"], fs[fm])
        ok = (at < n_) & (out["start"][np.clip(at, 0, max(n_ - 1, 0))] == fs[fm]) if n_ else np.zeros(int(fm.sum()), dtype=bool)
        mfv_ = mfm(h_[fm], l_[fm], c_[fm]) * v_[fm]
        mfv = np.bincount(at[ok], weights=mfv_[ok], minlength=n_)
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
    got = cover(list(reversed(recs)), size, cal, k0, k1, taken_through(t1, parts)).cols
    _s, _e, keep = _keys(cal, got["start"], got["end"], size, parts, False)
    lo = -1 if t0 is None else int(t0)
    hi = np.iinfo(np.int64).max if t1 is None else int(t1)
    return _take(got, keep & (got["end"] > lo) & (got["start"] < hi) & ~np.isnan(got["c"]))



def first_moment(sid, size, parts=SESSION, pool=False):
    """A SECURITY'S FIRST CANDLE OF A SIZE (2026-10-28, the drag's left wall): the start (epoch ms) of the first candle of `size`, over
    the parts of the day shown, that its records can build - the record that holds the security's earliest day (Record.first: its own
    days, inside the security's life - a reused ticker's file holds earlier rows that are not this security's), that day's stored rows
    read whole (Record.read), the candles of `size` over their moments through the one accessor, the first one's start; a first day
    whose candles all lie outside the parts shown yields nothing, so the next held days are tried. A fact of the security and the size,
    the same whatever stretch a chart shows (the reply's `empty` slots end at the stretch's first row, which is this candle only when
    the stretch reaches it). None when none."""
    cal = _cal()
    recs = [r for r in store_records(sid, dq._load(), cal, None) if serves(r, size, cal)]
    firsts = [(r.first(), r) for r in recs if r.first() is not None]
    if not firsts:
        return None
    k, r = min(firsts, key=lambda x: x[0])
    for kk in sorted(r.held(k, k + 5, taken_through(None, parts)))[:5]:
        got = r.read(kk, kk)
        if not len(got["start"]):
            continue
        out = rows(sid, size, int(got["start"][0]), int(got["end"][-1]), parts, pool)
        if len(out["start"]):
            return int(out["start"][0]) // 1_000_000
    return None


def candles(ticker, res="1D", t0=None, t1=None, eth="0", flow=False, progress=None, own=None, forming=True):
    """A SECURITY'S CANDLES OF ANY SIZE for the chart, the indicators, the engine (2026-10-11: one path for every size): the one
    accessor's candles over the moments [t0, t1) (nanoseconds; None = open) as dicts, the same at every size - t, tEnd (start and end,
    the chart's epoch-ms), key (its start), date / dateStart (the trading day it ends / starts in), di / diStart (their index in the
    dataset's calendar, None where it has none), o h l c, v (millions of shares - the candle service's one unit), vw, n, label, forming
    (A CANDLE UNDER WAY: dicts - drawn with what is known so far and updated until nothing more can come into it,
    IBKR's way); `flow`: mfv, lit (millions) and offExchFrac (1 - lit / v: the off-exchange share). eth: the parts of the trading day (parts_of_eth). forming=False: THE SETTLED READ - never the feed, and only the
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
    out = dicts(rows(ticker, res, t0, t1, parts, pool, flow, progress=progress), parts, t1, cal, flow)
    if not forming:
        out = [c for c in out if c["di"] is not None]
    return out


def _split_marks(sid, ds=None):
    """The security's splits as [(the moment its first session's trading day begins - nanoseconds, factor)] - from its dataset record
    (build_dataset). An id the dataset lacks is refused (label_stretches)."""
    ds = ds or dq._load()
    m = ds["by_t"].get(sid)
    if m is None:
        raise dq.NoSuchSecurity(sid, ds)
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


def dicts(cols, parts, end, cal=None, flow=False, dates=None):
    """THE ONE CANDLE AS A DICT, at every size (the chart's, the indicators', a line's): t, tEnd (its start and end, epoch-ms - the
    browser's clock), key (its start), date / dateStart (the trading days it ends / starts in), di / diStart (their index in the dataset's
    calendar, None where it has none), o h l c, v (millions of shares - the candle service's one unit), vw, n, label (the moment it
    starts, New York time, 'YYYY-MM-DD HH:MM' - what a person reads), forming (A CANDLE UNDER WAY, 2026-11-04: the amber words
    on QQQ's candle with the market shut, its slot's end at midnight read as the data still coming: the market still has trading to come into it
    in the parts it holds, as far as the market's data reaches - words' FORMING over known_by's reach,
    whatever its numbers came from and whatever its size), seen (a candle under way only: that reach, epoch-ms - how far its data has
    come, the moment it is read through; candles.through). A VIEW IS THE WORLD AS KNOWN AT ITS END: `end` (nanoseconds; None = open) is
    the end of the stretch the candles were cut to, and the reach is the market's data's as far as that end (min(known_by(now), end)) - a
    candle the view's end cuts is served as far as it was cut, so it is under way there and read through its cut, never through its end
    (a week cut at its Monday holds Monday's close, not the week's); `flow`: mfv, lit (millions) and offExchFrac
    (1 - lit / v: the off-exchange share). A value the candle does not have is None - a line of closes alone has no open, high, low,
    volume or VWAP."""
    cal = cal or _cal()
    di = _day_index(dates)
    ks = XT.days_of(cal, cols["start"]).tolist()
    ke = XT.days_of(cal, cols["end"] - 1).tolist()
    st_ns, t_, te_ = cols["start"].tolist(), (cols["start"] // 1_000_000).tolist(), (cols["end"] // 1_000_000).tolist()
    o_, h_, l_, c_, vw_ = (cols[k].tolist() for k in ("o", "h", "l", "c", "vw"))
    v_, n_ = (cols["v"] / 1e6).tolist(), np.nan_to_num(cols["n"]).astype(np.int64).tolist()
    kb = known_by(XT.now_ns())[0] if end is None else min(int(known_by(XT.now_ns())[0]), int(end))
    ends_ns = cols["end"].tolist()
    if flow:
        mf_, li_ = cols["mfv"].tolist(), cols["lit"].tolist()
    nn = lambda x: None if x != x else x
    dates = cal.dates
    out = []
    import derivations as _dv
    for j in range(len(t_)):
        if j % 8192 == 0:
            _dv.check()                                    # a cancelled ask stops inside the dicts too (two years of minutes are 196,000 of them: 1.3 s with no check - the contract's profile case, 2026-10-14)
        d0, d1 = dates[ks[j]], dates[ke[j]]
        c = {"t": t_[j], "tEnd": te_[j], "key": t_[j], "date": d1, "dateStart": d0, "di": di.get(d1), "diStart": di.get(d0),
             "o": nn(o_[j]), "h": nn(h_[j]), "l": nn(l_[j]), "c": nn(c_[j]), "v": nn(v_[j]), "vw": nn(vw_[j]), "n": n_[j],
             "label": XT.wall(st_ns[j])}
        if under_way(ends_ns[j], kb, parts, cal):
            c["forming"] = True
            c["seen"] = kb // 1_000_000                    # how far its data has come when it is served: what it is read through, never its end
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


def through(c):
    """THE MOMENT A SERVED CANDLE IS READ THROUGH - ONE FACT, ONE OWNER: every reader on a pane asks it (known_index placing one series
    on another's candles, the chart's strategies' runs and what they draw and say). A candle that has ended is read through its end; a
    candle under way (forming) through what the market's data has seen of it when it was served (its `seen`, known_by's reach), never
    through its end - so no reader takes a candle that has not ended for one that has, and every reader of one view reads one moment.
    Epoch-ms, as the candle's own moments."""
    return c["seen"] if c.get("forming") else c["tEnd"]


def under_way(end, kb, parts=EVERY_PART, cal=None):
    """A CANDLE ENDING AT `end` IS UNDER WAY when the market's data reaches `kb` (both epoch ns): its end not come and the market still trading
    into it in the parts shown (words' FORMING) - the one rule a served candle is marked by (forming, its seen) and run_reach reads."""
    return int(end) > int(kb) and words(end, kb, parts, cal)[0]


def run_reach(size, parts, t):
    """THE MOMENT A RUN'S DATA REACHES (2026-11-13): the moment the newest candle of `size` holding a trade in `parts` is read through
    (through), as the market's data reaches by the moment t (known_by) - a candle under way through what its data has seen, an ended one
    through its end. What a run over many names is cut at and read through, the moment every chart reader reads its newest candle through:
    never the calendar's slot end where no data has come, so a run never reads past its clock, and a slot begun with no trade in it is
    nothing read. Epoch ns."""
    cal = _cal()
    kb = int(known_by(t)[0])
    s = XT.slot_at(cal, XT.latest_traded(cal, kb, parts) - 1, size, parts)
    if s is None:
        raise ValueError("no candle of %s holds a trade by %s" % (XT.words(size), XT.wall(kb)))
    c = {"tEnd": int(s[1]) // 1_000_000}
    if under_way(s[1], kb, parts, cal):
        c["forming"], c["seen"] = True, kb // 1_000_000
    return through(c) * 1_000_000


def known_index(src, dst):
    """READING ONE SERIES AT ANOTHER'S CANDLES (an indicator on SPY or QQQ, or on another candle size, drawn on the
    chart): for each candle of `dst`, the index of the last candle of `src` that ended by the moment it is read through (through: its
    end; a candle under way, what its data has seen) - None while none has. One rule at every size: a candle is complete at its end (a
    week at the midnight after its last trading day), and a candle of `src` still under way is known at none of `dst`'s."""
    ends = [c["tEnd"] for c in src]
    out, j = [], -1
    for c in dst:
        at = through(c)
        while j + 1 < len(ends) and ends[j + 1] <= at:
            j += 1
        out.append(j if j >= 0 else None)
    return out


def mfm(h, l, c):
    """THE MONEY-FLOW MULTIPLIER (2026-11-04, one definition - the chart's CMF, the List's, the money flow of a candle, the minutes' sums): where the close sits in the candle's range, +1
    at the high, -1 at the low. Of a candle with a range (h > l): what a candle without one means is each reader's to say. Numbers or arrays alike."""
    return ((c - l) - (h - c)) / (h - l)


def dollars_of(bar, where=""):
    """A CANDLE'S DOLLAR VOLUME (2026-10-15, one place): its volume (millions of shares, the dataset's unit) at its own VWAP, in millions of
    dollars; None for a candle with no trades. The VWAP's law is vwap_of's."""
    v = bar.get("v")
    if v is None or v != v:
        return None
    px = vwap_of(bar.get("vw"), v, where)
    return None if px is None else v * px


def vwap_of(vw, v, where=""):
    """A CANDLE'S VWAP IS ITS TRADES' OR NOTHING: the value when the candle has one; None
    for a candle with no trades (it is passed over); a candle that traded and has no VWAP breaks the data's own law - raised, never
    filled in by its close (none in the dataset: 0 of 24,584 records, 2026-10-03). `where` names the reader in the message."""
    if vw is not None and not (isinstance(vw, float) and math.isnan(vw)):
        return vw
    if v is not None and not (isinstance(v, float) and math.isnan(v)) and v > 0:
        raise ValueError("a candle that traded (volume %s) has no VWAP%s - the data's own law is broken; its close never stands in" % (v, (" - " + where) if where else ""))
    return None


DATASET_SIZE = XT.size_named(1, "day")              # the dataset holds one value per security per trading day: a line built from it is a record of this size


def line_records(levels, dates, cal=None, vols=None):
    """A LINE AS RECORDS (2026-10-11: an own-moves line is built at every size by the one reducer, as a security is): its value each
    trading day - `levels` [(the dataset's day index, level)], `vols` its volume per day index (None: none) - a record of the dataset's
    size, closes alone."""
    cal = cal or _cal()
    rows_ = [{"date": dates[di], "c": lvl, "v": None if vols is None else vols[di]} for di, lvl in levels if cal.has(dates[di])]
    return [Rows.of(DATASET_SIZE, rows_, cal)]


class LineRecord(Record):
    """A LINE'S CANDLES OF ONE SIZE, WORKED OUT FOR THE TRADING DAYS ASKED (2026-10-13, a group's line: group_line.columns) and kept per
    day: `make(t0, t1)` -> its columns over the moments [t0, t1); `first_start` the moment its first candle begins (None: none). The
    days with a candle are the days it holds; a day it has none in is one the line did not trade (its members did not); the candle under
    way is seen to the end of its last candle. A LINE'S MAKING IS ITS OWN: it answers its reader under its name, by its own
    identity (reads) - the candles its making read (its members') are answered to no reader's record (answered.py), so a reader is keyed
    by the line and never by what the line was made from."""

    AHEAD = 16                                           # trading days worked out at once when a stretch is asked (a run asks ahead)

    def __init__(self, size, make, cal, first_start, exact=False, table_read=None):
        """`table_read(at)`: WHAT THE LINE'S TABLE READ THROUGH THE CANDLE HOLDING THE MOMENT at, as an id - its maker's word, given only by a
        maker whose line is a table stepped in order (rank.record, breadth.record: facts.read_through); None, a maker that cannot say it (a
        group's fact, a group's line): what a run read of the line is then its candles' own digest (reads)."""
        self.size, self.make_, self.cal, self._first_start, self.exact, self.table_read = size, make, cal, first_start, exact, table_read
        self._by_day = {}

    def _make(self, t0, t1):
        """Its columns over [t0, t1), made with what its making is answered kept from every reader's record."""
        return answered.within((), self.make_, t0, t1)

    def _ensure(self, k0, k1):
        missing = [k for k in range(k0, k1 + 1) if k not in self._by_day]
        if not missing:
            return
        pre, _op, _cl, post = XT.day_parts(self.cal)
        start = 0
        for i in range(1, len(missing) + 1):                  # ONE ASK PER CONTIGUOUS STRETCH (2026-11-04, a kept run continued: its door reads a rank's whole past, and asked it 126 times, 16 days at a time)
            if i == len(missing) or missing[i] != missing[i - 1] + 1:
                chunk = missing[start:i]
                r = Rows(self.size, self._make(int(pre[chunk[0]]), int(post[chunk[-1]])), self.cal)
                lo, hi = np.searchsorted(r._days, chunk, side="left").tolist(), np.searchsorted(r._days, chunk, side="right").tolist()   # its days in order: each day a slice of the one read
                for k, a, b in zip(chunk, lo, hi):
                    self._by_day[k] = {f: v[a:b] for f, v in r.cols.items()}
                start = i

    def held(self, k0, k1, takes, want=None, at=None):
        self._ensure(k0, k1)
        return {k for k in range(k0, k1 + 1) if len(self._by_day[k]["start"])}

    def read(self, k0, k1, at=None):
        self._ensure(k0, k1)
        parts = [self._by_day[k] for k in range(k0, k1 + 1) if len(self._by_day[k]["start"])]
        if not parts:
            return _empty_rows()
        out = {f: np.concatenate([p[f] for p in parts]) for f in parts[0]}
        answered.line(self.name, self.size, int(out["start"][0]), int(out["end"][-1]))   # A LINE KEPT IN MEMORY ANSWERED, under the series it is read as
        return out

    def first(self):
        return None if self._first_start is None else int(XT.days_of(self.cal, [self._first_start])[0])

    def reads(self, cut):
        """WHAT A RUN READ OF THE LINE BEFORE THE CUT, FROM WHERE IT IS BORN (Record.reads): its candles as the maker gives them - the trading
        days the cover reads, whole, in ONE making (no day kept, no candle remade per day: a rank's or a breadth's columns are its table's row,
        a group's its line's columns: the candles themselves, their opens and the finer candles inside past days among them) -
        read as the cover reads this record (a candle ending past cut.t1 is no part of the stretch: no tail, kept candles have none), each
        day seen by the line's one rule (line_seen), and before the moment as every record's answer is (before). The same id the cover over
        this record alone gives (a rig holds them equal), without its days.
        A LINE MADE FROM A TABLE STEPPED IN ORDER IS ITSELF A DERIVATION (2026-12-16): its values in the candles begun before the moment are
        fixed by what its table read through the candle holding it, so a maker that can say that (table_read) is answered by it - the table's
        read, never the values hashed again - and by how far the line's candles under way at the clock were seen, capped (only the days whose
        end has not passed: none in a cut of the past)."""
        if cut.k1 < cut.k0:
            return Record.reads(self, cut)
        if self.table_read is not None:
            return self._read_by_table(cut)
        return self._read_whole(cut, cut.k0)

    def _read_whole(self, cut, k0):
        """The line's candles of the trading days k0..cut.k1 in ONE making, read as the cover reads them, each day seen by line_seen, before
        the moment (before) - digested."""
        a, b = _days(self.cal, k0, cut.k1)
        r = Rows(self.size, self._make(int(a[0]), int(b[-1])), self.cal)
        on = (r._days >= k0) & (r._days <= cut.k1)
        seen = line_seen(self.cal, k0, cut.k1, r._days[on], lambda k: r.cols["end"][r._days == k])
        on &= r.cols["end"] <= int(cut.t1)
        return read_id(*before(Cover(_take(r.cols, on), seen, k0), cut, self.cal))

    def _read_by_table(self, cut):
        """What a run read of a table's line before the cut: the table's read through the candle holding cut.at (its maker's word), and the
        line's candles from the one holding the first moment under way at the clock, read whole as every line's are (_read_whole: the one
        rule, line_seen, capped by before) - nothing where every day of the cut has ended."""
        h = hashlib.blake2b(self.table_read(int(cut.at)).encode("utf-8"), digest_size=16)
        pre, post = _days(self.cal, cut.k0, cut.k1)
        under = np.flatnonzero(post > XT.now_ns())
        if len(under):
            t_u = int(pre[int(under[0])])
            sp = XT.span(self.cal, t_u, self.size)                         # the candle holding the first moment under way: whole, from where it begins
            i_u = int(under[0]) if sp is None else min(int(under[0]), int(np.searchsorted(post, int(sp[0]), side="right")))
            h.update(self._read_whole(cut, cut.k0 + i_u).encode("utf-8"))
        return h.hexdigest()

    def seen(self, k0, k1, held, at=None):
        return line_seen(self.cal, k0, k1, held, lambda k: (self._by_day.get(k) or {}).get("end"))


def line_seen(cal, k0, k1, held, ends_of):
    """HOW FAR EACH TRADING DAY k0..k1 OF A LINE MADE IN MEMORY IS SEEN, the one rule (LineRecord.seen, LineRecord.reads): a day whose end
    has passed is seen whole (a day without a candle: the line did not trade); the day under way at the clock up to the end of its last
    candle (ends_of(k): the ends of its candles that day, or None); a day not begun not seen. `held`: the days with a candle (a set or
    an array of days). Only a day whose end has not passed is asked of its candles - one or two, whatever the stretch's length."""
    pre, post = _days(cal, k0, k1)
    now = XT.now_ns()
    out = np.where(pre > now, NEVER, WHOLE).astype(np.int64)
    for k in (k0 + np.flatnonzero(post > now)).tolist():
        if k not in held:
            continue
        e = ends_of(k)
        out[k - k0] = int(np.max(e)) if e is not None and len(e) else int(pre[k - k0])
    return out


def line_candles(records, size, cal=None, t0=None, t1=None, dates=None):
    """A line's candles of `size` over the moments [t0, t1) (nanoseconds; None: open) as the one candle dict, closes alone."""
    cal = cal or _cal()
    k0, k1 = days_for(cal, size, t0, t1)
    if k1 < k0:
        return []
    return dicts(reduce(cover(records, size, cal, k0, k1, NEVER), size, cal, t0, t1, EVERY_PART), EVERY_PART, t1, cal, dates=dates)   # a line kept in memory has no feed


def closes_candles(dates, levels, size, t0=None, t1=None, vols=None):
    """CLOSES-ONLY candles for a derived series kept one value a trading day (an own-moves residual path): levels = [(di, level)] on the
    dataset calendar - a derived close has no open, high, low or VWAP (unknown, not zero and not "= close": the client draws a line);
    `vols` (per day index, None allowed) its volume - an own-moves path is one stock's sessions and their traded volume is a raw fact.
    Built at `size` by the one reducer (line_records, line_candles); a group's line is library/group_line.py (the world matrix, one rule at every size)."""
    return line_candles(line_records(levels, dates, vols=vols), size, t0=t0, t1=t1, dates=dates)


def label_stretches(sid, start, end, ds=None):
    """A security (its permanent id) + a date range -> [(the ticker Polygon knows it by, from, to)], in time order: the record's
    `labels` (build_dataset: the ticker the security carried, and when) clipped to the range. A security's candles begin on its first day
    in the data (2026-10-11: nothing before it exists in our world - a read with no start asked Polygon for every day back to 2000); the
    last label of a LIVING security that HOLDS its ticker runs on past the dataset's last session (today's candles are its own); one whose
    ticker another took does not, and neither does one whose life ended (2026-11-10: 10,343 securities delisted long ago still hold their
    tickers - AABA since 2019 - and read as alive today, so the days after their lives held the 1h and 4h reach at Friday 16:00 all Monday,
    their minutes of Monday never asked). An id the dataset lacks is refused - a ticker is never read in its place (2026-10-08)."""
    ds = ds or dq._load()
    m = ds["by_t"].get(sid)
    if m is None:
        raise dq.NoSuchSecurity(sid, ds)
    out = []
    labels = m["labels"]; holds = open_to_the_right(m)
    for k, (lab, a, b) in enumerate(labels):
        hi = None if (holds and k == len(labels) - 1) else b     # the holder's last label is open to the right
        s_ = start if (start is not None and start > a) else a
        e_ = end if (hi is None or (end is not None and end < hi)) else hi
        if s_ is not None and e_ is not None and s_ > e_:
            continue
        out.append((lab, s_, e_))
    return out


def open_to_the_right(m):
    """WHETHER A SECURITY'S LAST LABEL IS OPEN TO THE RIGHT, the one rule (label_stretches reads by it; a cube's row inputs, world._inputs_of, leave
    the end of an open label out by it): the holder's last label, while it lives. `m`: its record (holder, life)."""
    return bool(m.get("holder")) and m["life"][1] is None


def life_end(name, ds=None):
    """A SECURITY'S LIFE'S END (world.facts life): the end of its last trading day once its listing is inactive or a later security
    carries its ticker; None while it lives, or for a series that is no security (a group's line)."""
    m = (ds or dq._load())["by_t"].get(name) if name else None
    return None if (m is None or m["life"][1] is None) else int(m["life"][1])


def series_clock(name, ds=None):
    """THE CLOCK OF A SERIES (2026-10-13, after a 6M window of Sealed Air - taken private in April - was laid from the market's newest slot
    and held its last week alone): the moment a series' time has reached, which its newest candle is laid from. A security whose listing
    is active runs on the wall clock (its newest candle is the slot under way, filled by the delayed feed); one whose life has ended
    (world.facts life: the listing inactive in its reference record, or its ticker carried by a later security) stopped at the end of its
    life - its newest candle is its last. A series that is no security (a group's line) runs on the clock. Nanoseconds."""
    now = XT.now_ns()
    end = life_end(name, ds)
    return now if end is None else min(now, end)


# ---------------------------------------------------------------- A SECURITY'S MINUTES - the one door (2026-10-02)


FIELDS = ("o", "h", "l", "c", "v", "vw", "n")
_ASKING = {}                                    # (size, scope) -> the lock its on-demand asks are made under: two requests for one cold name ask once
_ASKING_GUARD = threading.Lock()


_LACK = threading.local()


class lacking:
    """A READ THAT NOTES WHAT THE ARCHIVE LACKS (2026-11-03, the universes' cube): inside the block this thread's reads ask the archive and the
    feed as any read does, and `lacked` says whether a settled session wanted was still missing from the archive after the ask (the data
    worker's lay leaves such a name unlaid and reads it again next time)."""

    def __enter__(self):
        self.lacked = False
        _LACK.on = self
        return self

    def __exit__(self, *_):
        _LACK.on = None


def _lack():
    return getattr(_LACK, "on", None)


_UNREAD = contextvars.ContextVar("candles.unread", default=None)


class unread_noted:
    """WHAT A READ COULD NOT READ OF THE SESSION UNDER WAY, NOTED BY THE READ THAT MET IT (2026-12-15, a chart of ANT three days stale with
    no word): inside the block, a read whose session under way met the feed's failed ask (Record.unread) notes it - of the record that showed
    the day, with how far what it shows reaches; of every record tried when none could show it (cover; the market's reply's table: _past_held).
    A READ THAT MAY NOT ASK FOR WHAT IS NOT HELD (asking) notes what it did not ask for, beside the failures: the session under way it read no
    further, and - `in_part`, for a read whose answer is kept nowhere - the sessions the archive lacks, its candles the ones held.
    `said()`: the facts and their words (unread_said), for the reply of the ask that read them. Outside a block a read notes nothing and reads
    as it always did."""

    def __init__(self, in_part=False):
        self.in_part = in_part

    def __enter__(self):
        self.notes, self.unasked, self._lock = {}, {}, threading.Lock()
        self._tok = _UNREAD.set(self)
        return self

    def __exit__(self, *_):
        _UNREAD.reset(self._tok)

    def note(self, un, shown):
        with self._lock:
            self.notes.setdefault((un["name"], un["size"], un["session"], un["asked"]), dict(un, shown=shown))

    def not_asked(self, name, size, session, shown):
        with self._lock:
            self.unasked[(name, size, session)] = shown

    def said(self):
        return unread_said(list(self.notes.values())) + unasked_said(self.unasked)


def _note_unread(uns, shown):
    """The failures `uns` (Record.unread's) noted by the read under way, if one notes (unread_noted); `shown` how far the day is shown, None: not at all."""
    on = _UNREAD.get()
    if on is not None:
        for un in uns:
            on.note(un, shown)


def unread_said(notes):
    """THE SESSION UNDER WAY NOT READ, IN WORDS A PERSON READS (the server says them, the page shows them at the pane that asked): one sentence
    for each failure - its session, how far it is shown (not at all, or through the moment the feed's last answer reached), whose ask failed
    and when (New York time), and the failure's own words, untouched; several names failing alike are one sentence. -> [{session, shown,
    asked, words, names, said}]; shown and asked epoch ms."""
    groups = {}
    for n in sorted(notes, key=lambda n: (n["session"], n["name"])):
        g = groups.setdefault((n["session"], n["shown"], n["size"], n["words"]), {"session": n["session"], "shown": n["shown"], "asked": n["asked"], "words": n["words"], "size": n["size"], "names": []})
        g["names"].append(n["name"])
        g["asked"] = max(g["asked"], n["asked"])
    out = []
    for g in groups.values():
        who = g["names"][0] + ("'s" if len(g["names"]) == 1 else " and %d more names'" % (len(g["names"]) - 1))
        how = "is not shown" if g["shown"] is None else "is shown only through %s" % XT.wall(g["shown"])[11:]
        out.append({"session": g["session"], "shown": None if g["shown"] is None else g["shown"] // 1_000_000, "asked": g["asked"] // 1_000_000, "words": g["words"], "names": g["names"],
                    "said": "%s under way %s: the feed's ask for %s %s candles at %s New York failed - %s" % (g["session"], how, who, XT.words(g["size"]), XT.wall(g["asked"])[11:], g["words"])})
    return out


def unasked_said(unasked):
    """WHAT A READ THAT MAY NOT ASK FOR MORE DID NOT SHOW, IN WORDS (asking): `unasked` {(name, size, the sessions in words): the moment they are shown
    through, None: not at all} -> [{session, shown, names, said}], one sentence for the names alike; shown epoch ms, as unread_said's."""
    groups = {}
    for (name, size, session), shown in sorted(unasked.items(), key=lambda x: (x[0][2], x[0][0])):
        groups.setdefault((session, size, shown), []).append(name)
    out = []
    for (session, size, shown), names in groups.items():
        who = names[0] + ("'s" if len(names) == 1 else " and %d more names'" % (len(names) - 1))
        how = "are not shown" if shown is None else "are shown only through %s" % XT.wall(shown)[11:]
        out.append({"session": session, "shown": None if shown is None else shown // 1_000_000, "names": names,
                    "said": "%s %s candles of %s %s: %s" % (who, XT.words(size), session, how, asking.NOT_YET)})
    return out


def _not_asked(size, scope, session, shown=None):
    """What this read does not ask for is noted by the read under way, if one notes (unread_noted). -> whether one did."""
    on = _UNREAD.get()
    if on is None:
        return False
    on.not_asked(scope, size, session, shown)
    return True


def _held(size, scope, a, b, progress=None):
    """THE ON-DEMAND ASK (2026-10-08): the sessions a..b of `scope` the archive does not hold settled, asked of Polygon now and kept as
    sent (ingest.sync_candles - one ask per month, several at once); a name in the kept set is already there and asks nothing. Only what is
    MISSING: asking again (the periodic check) is the data worker's, never a reader's wait. A READ THAT MAY NOT ASK (asking) is served what is
    held only where it says what it lacks and its answer is kept nowhere (unread_noted, in_part); any other stops here, in words: a making from
    candles that are not all there would be kept as if they were, and read as whole by whoever asks next."""
    if XT.frozen():
        return                                              # THE FROZEN WORLD: nothing is asked of the archive
    import ingest
    if not asking.allowed():
        if ingest.candle_work(size, [(scope, a, b)], kinds=("missing",)):
            import candle_store as cs
            z, which = next(x for x in cs.sizes() if cs.archive_size(x) == size), a if a == b else "%s to %s" % (a, b)
            on = _UNREAD.get()
            if on is None or not on.in_part:
                raise asking.NotRead("%s's %s candles of %s" % (scope, XT.words(z), which))
            _not_asked(z, scope, which)
        return
    with _ASKING_GUARD:
        lk = _ASKING.setdefault((size, scope), threading.Lock())
    with __import__('derivations').named(lk, "a cold name's ask"):
        try:
            if ingest.candle_work(size, [(scope, a, b)], kinds=("missing",)):
                import derivations as _dv
                prog = (lambda k, n, ph: progress(k, n)) if progress is not None else (lambda k, n, ph: _dv.tick(k, n))   # a cold ask reports to the asking job and stops with it
                ingest.sync_candles(size, [(scope, a, b)], progress=prog, budget=10 ** 9, kinds=("missing",))
        finally:
            _look_again()                                   # this ask's answer, or one that came while the lock was waited for


def _unseen(size, scope, takes):
    """WHETHER THE FEED IS TO BE ASKED for what a read takes, through `takes`, of the trading day its reach lies in: a moment of the day no answer has
    seen, and no answer within the feed's candle length (_live's rule, asked by it and by who asks ahead). -> that day as the store labels it (the
    calendar's one rule), None when nothing is to be asked."""
    import candle_store as cs
    now = XT.now_ns()
    if XT.frozen() or cs.market(size):
        return None                                         # THE FROZEN WORLD: nothing is asked of the feed; the market's reply: nothing is asked by a reader
    day = XT.parts_at(_cal(), now - arc.FEED_DELAY)
    if day is None or takes <= day[0]:
        return None                                         # the read takes no moment of the day
    ny = _cal().session_of(now - arc.FEED_DELAY)[0]
    un, kept = cs.unread_of(size, scope), int(cs.asked(size, scope)[_reached_now(_cal())])
    said = [(reach, asked) for d, reach, asked in cs.tails_of(size, scope) if d == ny] + ([(kept - arc.FEED_DELAY, kept)] if kept != cs.NEVER else [])
    failed = [un["asked"]] if un is not None and un["session"] == ny else []
    if any(takes <= reach for reach, _asked in said) or any(now - asked <= FEED_LEN for asked in failed + [a for _r, a in said]):
        return None
    return ny


def _unseen_found(size, scope, takes):
    """_unseen, as the pass under way found it: by `takes` too, which moves with the clock while the pass runs where the stretch ends ahead of the feed's reach (taken_through)."""
    return _found(("unseen", size, scope, takes), lambda: _unseen(size, scope, takes))


def _live(size, scope, takes):
    """THE TRADING DAY THE FEED'S REACH LIES IN, ASKED FOR WHAT A READ TAKES OF IT THAT NO ANSWER HAS SEEN (2026-10-13; by the read's own moment since 2026-12-30): the feed's reply for
    the day's candles is written into the store as its tail (ingest.live_tail) when `takes` - the last moment the read takes prices at (taken_through) - lies inside the day and after
    what the name's answers have seen of it (a reply through its reach, the archive's ask through its moment less the feed's delay: what StoreRecord.seen says), and the last of them is older than the
    feed's candle length; one ask per record at a time. So once the archive was asked for the closed session, a read of the session's prices, or one ending before what is seen, asks nothing at any hour, and one that shows
    the evening asks as the evening goes on. AN ASK'S ANSWER STANDS
    FOR THE FEED'S CANDLE LENGTH, WHOEVER ASKED AND WHATEVER CAME (2026-12-15): the feed's reply, its failure (candle_store.unread, kept beside the tail - the tail stands as it was, and the read says
    the failure: noted), or the archive's own ask of the settled session - asked again once it is that old, never at every read in between. ONE RULE UNTIL THE FEED'S REACH LEAVES THE DAY: a session the archive holds
    has its close, and candles still come into it until the day ends. A record kept as whole-market replies asks nothing: the refresh keeps the market's one reply current (ingest.live_feed) and this name's session under way is a slice of it.
    -> the Unread when the feed was asked and its answer is a failure, else None."""
    import candle_store as cs
    import ingest
    ny = _unseen_found(size, scope, takes)
    if ny is None:
        return None
    if not asking.allowed():                                # A READ THAT MAY NOT ASK is served the session as far as it was read, and says how far where it notes
        _not_asked(size, scope, ny, max((reach for d, reach, _asked in cs.tails_of(size, scope) if d == ny), default=None))
        return None
    with _ASKING_GUARD:
        lk = _ASKING.setdefault(("live", size, scope), threading.Lock())
    with __import__('derivations').named(lk, "a name's live tail"):
        try:
            if _unseen(size, scope, takes) is not None:
                got = ingest.live_tail(size, scope, _cal())     # its answer, a failure among them, is the store's: the read notes it (cover, Record.unread)
                return got if isinstance(got, cs.Unread) else None
        finally:
            _look_again()                                   # this ask's answer, or one that came while the lock was waited for
    return None


_MSEEN = {}                                        # the whole market's seen, by day: kept while the packs' asked moments are the same arrays (the store keeps one per pack version)


def known_by(t):
    """WHAT THE MARKET'S DATA REACHES BY THE MOMENT t, AND THE REPLY IT WAS READ FROM (a live tile's numbers: a pane valued
    as the market comes in, never blank while the feed is behind it): (reach, stamp), nanoseconds. ONE FACT, THE RECORDS' SEEN (2026-11-09:
    the whole-market pack's 'settled' was a second answer beside the records' - Friday called whole at Saturday 00:00 while
    its last ask, 23:37, had seen it through 23:07 - and is deleted): each trading day is seen, by the whole-market packs' own records
    (StoreRecord.seen's rule), up to the moment the archive last asked it less the feed's delay, and - the session under way - as far as the
    market's reply for it reached (its ask less the feed's delay). The reach is the latest moment up to t the data is seen through: the day
    holding t (the last begun by it) seen through t, or through its end when t lies past it, and every day before it seen through its end -
    a day seen short of its end holds the reach at what it saw, back to the latest day seen whole; the day holding t never asked, at its start;
    a day never asked behind it holds nothing back (the lay's to ask, as in reached_through) - so with no whole-market records the reach is
    the start of the day holding t. Its stamp: the moment the reply was asked, when the day the reach
    lies in is seen by its reply rather than the archive (None otherwise: the store's candles there are the archive's). timeline.Source.reached's
    rule, for the market's records: everything as of a moment is read as of this (world.matrix, a structure's end, a measure's stretch, a
    candle's words - words) and kept by the stamp. The reply is the newest, or - t a reply's reach - that reply (candle_store.reply,
    2026-11-06): a moment cut here says the same reach and stamp however many replies land after it, and a read as of it reads the reply it was
    cut by."""
    import candle_store as cs
    t = XT.by_now(t)                                                     # A MOMENT AFTER THIS INSTANCE'S NOW IS ITS NOW: what the data reaches is known through now, never past it
    cal = _cal()
    packs = [sz for sz in cs.sizes() if cs.market(sz)]
    asked = tuple(cs.asked(sz, pf.MARKET) for sz in packs)              # each pack's moments, kept by the store per its version
    hit = _MSEEN.get("seen")
    if hit is None or len(hit[0]) != len(asked) or any(x is not y for x, y in zip(hit[0], asked)):
        seen = None                                                      # held: each day seen up to its last ask less the feed's delay
        for a in asked:
            s_ = np.where(a != cs.NEVER, a - arc.FEED_DELAY, np.iinfo(np.int64).min // 2)
            seen = s_ if seen is None else np.maximum(seen, s_)
        hit = (asked, seen)
        _MSEEN["seen"] = hit
    seen = hit[1]
    return XT.reached_by(cal, None if seen is None else (lambda k: seen[k]), lambda: [(tl[0], tl[1] - arc.FEED_DELAY, tl[1]) for tl in (cs.market_tail(sz, at=t) for sz in packs) if tl is not None], t)   # under way: as far as its reply reached


def words(end, kb, parts=EVERY_PART, cal=None):
    """THE TWO WORDS OF A CANDLE, AS FAR AS THE DATA REACHES (two facts, two words, each from the one fact -
    known_by - and the calendar, never the wall clock): FORMING (the market still has trading to come into it) while
    the data reaches short of the candle's last trading moment in the parts shown; WHOLE (its end has passed AND
    the records' seen reaches it) once the data reaches its calendar end - what the engine steps and the seam holds the served candles to.
    Between the two - after its last trade, before its end is seen - neither. `end` the candle's end and `kb` known_by's reach, epoch ns.
    -> (forming, whole)"""
    cal = cal or _cal()
    end, kb = int(end), int(kb)
    return kb < end and kb < XT.latest_traded(cal, end - 1, parts), kb >= end


def last_ended(size, parts=EVERY_PART):
    """THE END OF THE LAST CANDLE OF `size` ENDED BY NOW, by the calendar at the one cut over `parts` (epoch ns): the clock's own fact that
    reached_through reads - no candle after it can be reached, and its passing moves what the records reach with no file moved."""
    for t0, sl, first in _ended_windows(_cal(), XT.now_ns(), size, parts):
        if sl:
            return int(sl[-1][1])
        if first:
            return int(t0)


def _ended_windows(cal, now, size, parts):
    """THE CANDLES OF `size` ENDED BY `now`, LOOKED AT FROM NOW BACK, ONE WALK FOR EVERY READER OF THEM (last_ended, reached_through): 4 candles back,
    then four times as many, ... -> each window's (t0, its candles [(start, end)] ended by now, whether t0 is the calendar's first slot - the last window)."""
    n, t_was = 4, None
    while True:
        t0 = XT.back(cal, now, n, size, parts)
        yield t0, [(s_, e_) for s_, e_ in XT.slots(cal, t0, now, size, parts) if e_ <= now], t0 == t_was
        if t0 == t_was:
            return
        t_was, n = t0, n * 4


def reached_through(size, sids, ds=None, parts=EVERY_PART, look=None):
    """THE END OF THE LAST CANDLE OF `size` THE RECORDS REACH (a candle ends, and is readable, at its calendar end - a
    1-day candle at the next 00:00 - and is a fact once its data has been seen through that end): of the candles of `size` ended by now (the
    slots of the one cut over `parts`), the end of the latest one every name of `sids` has been seen through - each trading day of it before
    its last seen whole, its last up to the candle's end (_reaches) - as each name's records say by what they hold now, nothing asked
    (seen_of: the moment the archive asked a session less the feed's delay, the feed's reach for the session under way); a day outside a
    name's life is whole. A day a name's records never asked, behind that candle, holds nothing back: the lay reads that name through the
    accessor, which asks the archive for it (keep_cube's lacking names). The calendar's first slot's start when no candle is reached.
    Read by what the world lays at a size and how far (world.keep_cube, world.build_matrix) - so the frozen moment, the end of the world's
    last candle, is the end of the last candle the records reached when it was laid. Each name's word is kept under what it was answered from and
    asked again only when that moved (_seen_now), by one look at the store (`look`, candle_store.Look: the caller's, or its own). Epoch ns."""
    import candle_store as cs
    cal = _cal()
    ds = ds or dq._load()
    look = look or cs.Look()
    now = XT.now_ns()
    for t0, sl, first in _ended_windows(cal, now, size, parts):            # the candles looked at: from now back, more when none of them is reached
        if not sl:
            return int(t0)
        k0, k1 = days_for(cal, size, t0, int(sl[-1][1]))                   # the trading days those candles are read from: none begun after the last of them ended
        seen = np.full(max(0, k1 - k0 + 1), WHOLE, dtype=np.int64)
        for sid in sids:
            __import__('derivations').check()
            if k1 < k0 or not _carried(sid, cal, k0, k1, ds):
                continue                                                   # no ticker of it covers these days: they lie outside its life, whole
            seen = np.minimum(seen, _seen_now(sid, size, k0, k1, ds, look))
        S = np.array([s_ for s_, _e in sl], dtype=np.int64)
        E = np.array([e_ for _s, e_ in sl], dtype=np.int64)
        hit = np.flatnonzero(_reaches(Cover(None, seen, k0), cal, S, E))
        if len(hit):
            return int(E[hit[-1]])
        if first:
            return int(S[0])                                               # back to the calendar's first slot: no candle reached


def _to_ask(records, size, cal, k0, k1, takes, t1):
    """WHAT cover OF THE TRADING DAYS k0..k1 WOULD ASK NOW: (the first of them that asks, the last, how many asks of the archive they
    are), None when it would ask nothing. Of each record the walk (walk) asks, what it would ask for of the days left to it (StoreRecord.asks); no row is read, but of a day the end t1 cuts that a smaller record
    would ask for: whether it is left to it is then the larger one's candles' to say (_past_end)."""
    rest, out, made = set(range(k0, k1 + 1)), set(), [0]

    def holds(r, a, b):
        asked, n = r.asks(rest, takes)
        out.update(asked)
        made[0] += n
        return r.holds(a, b, rest, t1)
    for _r, _have in walk(records, size, cal, rest, t1, holds, lambda r, _have, late, below: _looked_at(r, late, t1) if any(q.asks(late, takes)[0] for q in below) else None):
        pass
    return (min(out), max(out), made[0]) if out else None


def live_ahead(sids, size, t0, t1, parts, flow=False, workers=16):
    """WHAT A READ OF MANY NAMES WILL ASK, ASKED AHEAD, `workers` asks at once - 500 names cost seconds rather than an ask apiece in turn. THE READ IS THE ONE
    ACCESSOR'S (rows) of [t0, t1), of `parts`, with its `flow`: for each name the stretch rows leaves to the store - past what the world holds (world.held_end), before the candle
    the market's one reply answers (_stored_to), the whole of it where the flow is read - is looked at without reading a row (_stored's "asks"), and the days that will ask
    are covered here by the read's own rule (cover), so what is asked is what the read would have asked, of the archive or the feed, and the read finds it
    answered. No rule here is by the clock or of a record's choice: a pass that took each name's largest record found the whole market's once the session was
    filed, asked nothing, and every name fell to its minutes and asked in turn, two minutes a read; one that looked at the day the feed's reach lies in alone
    left the same asks to the reads once the reach had left that day. A name that will ask nothing costs the look alone.
    HOW MANY AT ONCE: an ask of the archive is one a month (ingest.candle_work) and a name's go out together, so a name takes as many of the `workers` as it has asks.
    AN ASK THAT FAILS IS THE READ'S TO SAY, and ends nothing here but a storm: after ingest.ABORT_AFTER names in a row whose asks failed, no more are
    begun - a vendor refusing for rate is asked no further at this width, and the names left are asked by their own reads, in turn."""
    if not sids or XT.frozen() or not asking.allowed():
        return                                              # no name; THE FROZEN WORLD, and a read that may not ask: nothing is asked - each name's own read says what it lacks
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
    import derivations as _dv
    import ingest
    import world as W
    cal, ds = _cal(), dq._load()
    to = W.holds_to(ds, size)
    known = [sid for sid in sids if _rec(ds, sid) is not None]
    shown = {} if flow else answered.within((), tail, known, size, t1, parts)   # a look: what the reply's candles were made from is the record of who reads them, and nobody has yet
    jobs = []
    for sid in known:
        _dv.check()
        a, b = t0, t1
        if not flow:
            held = W.held_end(ds, sid, size, t0, t1)
            a = t0 if held is None else held
            b = _stored_to(shown.get(sid), a, t1)
            if a is not None and b is not None and int(a) >= int(b):
                continue
        _stored(sid, ds, cal, size, a, b, parts, False, flow, lambda *_: _dv.check(), to(sid), {"asks": jobs})
    if not jobs:
        return
    job = _dv.current()
    failed, room, free = [0], threading.Condition(), [workers]   # the names in a row whose asks failed; the asks that may still go out

    def one(recs, z, takes, b, k0, k1, n):                  # the asking job on this thread too: a cancelled ask takes no more names
        n = min(workers, max(1, n))
        with room:
            room.wait_for(lambda: free[0] >= n)
            free[0] -= n
        _dv.bind(job)
        try:
            _dv.check()
            if failed[0] < ingest.ABORT_AFTER:
                cover(recs, z, cal, k0, k1, takes, b)
                bad = any(r.failed for r in recs)
                with room:
                    failed[0] = failed[0] + 1 if bad else 0
        finally:
            _dv.bind(None)
            with room:
                free[0] += n
                room.notify_all()
    ex = ThreadPoolExecutor(max_workers=workers, initializer=_PASS.set, initargs=(_PASS.get(),))   # in the pass this thread reads in: what an ask brings in, the pass looks for again
    began = time.perf_counter()
    try:
        for f in [ex.submit(one, *j) for j in jobs]:
            while True:
                try:
                    f.result(timeout=0.2)
                    break
                except FutureTimeout:
                    _dv.check()
    finally:
        ex.shutdown(wait=False, cancel_futures=True)        # a cancelled ask waits for no name: one under way ends by itself
        _dv.waited("the names' asks", time.perf_counter() - began)


def _accessor_selftest(chk):
    """THE ONE ACCESSOR on a world built by hand (2026-10-11): a temporary archive and store, Polygon's replies written as it sends
    them, the dataset faked - rows() and candles() read it through every real step. Answers worked out by hand."""
    import json
    import scratch
    import candle_store as cs
    import paths as _p
    cal = _cal()
    td = Path(scratch.folder(prefix="orchard-accessor-"))
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], XT.now, globals()["_live"])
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
        __import__("candle_store").refresh_market(XT.size_named(1, "day"))   # the refresh's process takes the market's sessions in: a reader never writes them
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
        noon = XT.et(week[2], "12:00")
        wedm = [r for r in days_t[2] if r["t"] * MS < noon]                     # Wednesday's minutes ended by noon
        part = candles("T", "1W", wk[0], noon)
        want_p = (50.0, max(60.0, 61.0, max(r["h"] for r in wedm)), min(40.0, 41.0, min(r["l"] for r in wedm)), wedm[-1]["c"])
        chk("a week from the largest stored candles that lie inside it: Monday to Thursday's day records and Friday's minutes - one candle, "
            "Monday 00:00 to Saturday 00:00; ASKED TO WEDNESDAY NOON IT IS THE WEEK AS IT STANDS THERE (2026-10-14): Monday's and Tuesday's day records and "
            "Wednesday's minutes to noon - the day record that straddles noon left to the minutes - the one candle's start and end its slot's",
            len(w1) == 1 and near(vals(w1[0])[:4], want_w) and abs(w1[0]["v"] - (sum(1_000_000.0 + i for i in range(4)) + sum(r["v"] for r in fri)) / 1e6) < 1e-9
            and (w1[0]["t"], w1[0]["tEnd"]) == (stretch_of[0][0], stretch_of[4][1])
            and len(part) == 1 and near(vals(part[0])[:4], want_p) and abs(part[0]["v"] - (1_000_000.0 + 1_000_001.0 + sum(r["v"] for r in wedm)) / 1e6) < 1e-9
            and (part[0]["t"], part[0]["tEnd"]) == (stretch_of[0][0], stretch_of[4][1]),
            (len(part), part and vals(part[0])[:4], want_p))
        q = candles("T", "15m", *XT.stretch(cal, week[0], week[0]))
        mon = days_t[0]
        cell6 = lambda t: t[:5] + (round(t[5], 6),)                 # a kept size's VWAP is the store's cell: six decimals (2026-10-31)
        chk("15-minute candles from the minutes, counted from the open: 26 in the session, each the reducer's rule over its 15 minutes (by hand); read from the kept file, its VWAP the cell's six decimals",
            len(q) == 26 and all(near(vals(q[j]), cell6(by_hand(mon[15 * j:15 * j + 15]))) for j in range(26))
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
        nr = NamedRecord("CPN", "1D", dq._load(), cal)                                 # THE BROKER'S TICKER (the trader's and the mirror's read, 2026-10-14): the security it named each day
        sr = StoreRecord("CPN@x", "1D", dq._load(), cal)
        kw = cal.dates.index(week[0])                                                   # the week's trading days in the calendar's own indexes
        chk("A TICKER AS THE BROKER SAYS IT reads the record of the security it named (NamedRecord = StoreRecord row for row over its stretch; held and first alike)",
            all(np.array_equal(nr.read(kw, kw + 3)[k], sr.read(kw, kw + 3)[k]) for k in sr.read(kw, kw + 3)) and len(nr.read(kw, kw + 3)["start"]) == 4
            and nr.held(kw, kw + 4, NEVER) == sr.held(kw, kw + 4, NEVER) and nr.held(kw, kw + 3, NEVER) == {kw, kw + 1, kw + 2, kw + 3} and nr.first() == sr.first() == kw,
            (len(nr.read(kw, kw + 3)["start"]), len(sr.read(kw, kw + 3)["start"]), sorted(nr.held(kw, kw + 4, NEVER)), sorted(sr.held(kw, kw + 4, NEVER)), nr.first(), sr.first(), kw))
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
        __import__("candle_store").refresh_market(XT.size_named(1, "day"))
        recs["F"] = {"t": "F", "label": "F", "holder": True, "labels": [["F", week[0], week[3]]], "first": 0, "last": 3, "splits": [], "life": [0, None]}   # a living holder: today's candle its own
        XT.now = lambda: XT.moment(XT.et(week[4], "11:00"))
        asked = []
        feed = [bar(week[4], "08:00", 99.0)] + session(week[4], 80.0)[:90]      # a pre-market minute, then the session to 10:59

        day_rec = []                                                   # F's record of the day so far, as the market's one reply holds it (live_stub)

        def live_stub(size, scope, takes):                                # THE FEED'S REPLY INTO THE STORE'S TAIL, in the archive's two shapes: the market's one reply (F's candle of the day so far, as Polygon's day record would read it) or the name's own minutes; a fresh tail asks nothing (_live's rule)
            if any(day == week[4] for day, _reach, _asked in cs.tails_of(size, scope)):
                return week[4]
            asked.append((size, scope))
            sess = feed[1:]
            if cs.market(size):
                vwap = sum(x["vw"] * x["v"] for x in sess) / sum(x["v"] for x in sess)
                day = [{"T": scope, "t": feed[0]["t"], "o": sess[0]["o"], "h": max(x["h"] for x in sess), "l": min(x["l"] for x in sess), "c": sess[-1]["c"], "v": float(sum(x["v"] for x in sess)), "vw": vwap, "n": sum(x["n"] for x in sess)}]
                day_rec[:] = day
                cs.put_reply(size, week[4], XT.parts_ns(cal, week[4])[0], XT.now_ns(), [scope], cs.encode(day, size, "rig", cal))
                return week[4]
            cs.tail(size, scope, week[4], XT.parts_ns(cal, week[4])[0], cs.encode(feed, size, "rig", cal), XT.now_ns() - arc.FEED_DELAY, XT.now_ns())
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
            "minutes (the pre-market minute is not the session's) and the file's tail holds them - at 11:00 a candle ending past what the feed's data reaches is still under way, one ended by it is not",
            n_live == 1 and asked[0][1] == "F" and cs.market(asked[0][0]) and live[-1]["date"] == week[4] and live[-1].get("forming") is True and near(vals(live[-1]), by_hand(feed[1:]))
            and [c["date"] for c in sett] == week[:4] and n_sett == n_live and lw[-1]["c"] == feed[-1]["c"] and lw[-1].get("forming") is True
            and asked[-1][1] == "F" and not cs.market(asked[-1][0]) and len(f1) == 6 and f1[0]["o"] == feed[1]["o"] and f1[-1].get("forming") is True and not f1[0].get("forming") and all((c.get("forming") is True) == (c["tEnd"] * 1_000_000 > known_by(XT.now_ns())[0]) for c in f1) and [day for day, _reach, _asked in cs.tails_of("1m", "F")] == [week[4]],
            (asked, len(f1)))
        # ONE TABLE FOR THE CANDLE UNDER WAY (candles.tail): the market's one reply read once for every name - the chart's candle (the one
        # accessor), the matrix's live row (the table's row where its stretch begins at the candle, the accessor's elsewhere) and the engine's
        # (its door's source) are the same numbers; a moment inside the candle reads the reply it stood on; a candle the reply's record does
        # not land on is summed from the name's own records, through the same reader, the same for each
        import timeline as TL_
        import candles as C_e                                          # the module the engine reads (this rig may run as __main__): its asks the rig's stand-ins
        e_was = (C_e._held, C_e._live, C_e.tail, globals()["tail"])
        C_e._held, C_e._live = globals()["_held"], globals()["_live"]
        table_to = []                                                  # who asked the table and was answered with F's candle: what ran, not only what came out

        def counted(who, fn):
            return lambda sids, *a, **k: (lambda r: (table_to.append(who) if r.get("F") is not None else None, r)[1])(fn(sids, *a, **k))
        one_module = C_e.__dict__ is globals()                         # imported, not run: the engine's module and this one are one - one count for both
        C_e.tail = counted("engine", e_was[2])
        if not one_module:
            globals()["tail"] = counted("accessor", e_was[3])
        now_a = XT.now_ns()
        post4 = int(XT.parts_ns(cal, week[4])[3])

        def newest(cols):
            return {f: v[-1:] for f, v in cols.items()}

        def engine_newest(size, cut):                                  # the engine's newest candle of F, its door's source cut at `cut`
            s_ = TL_._Series(TL_.Truncated(TL_.StoreSource(), cal, cut), "F", size, cal)
            s_.extend(post4)
            return newest(s_.cols)

        def one(*cs_):
            return all(len(c_["start"]) == 1 for c_ in cs_) and all(np.array_equal(np.asarray(cs_[0][f], dtype=float), np.asarray(c_[f], dtype=float), equal_nan=True)
                                                                        for c_ in cs_[1:] for f in ("start", "end", "o", "h", "l", "c", "v", "vw", "n", "ok"))
        import world as W_e
        msz = next(z_ for z_ in cs.sizes() if cs.market(z_))              # the store's whole-market record
        fine_z = next(z_ for z_ in cs.sizes() if not cs.market(z_))         # the name's own records
        since_e = int(cs.reply(msz)["since"])
        days_rec = cs.columns(cs.encode([official("F", d_, 300 + i_) for i_, d_ in enumerate(week[:4])] + [day_rec[0]], msz, "rig", cal))   # F's records of the market, Monday to Friday so far
        own_rec = cs.columns(cs.encode(feed[1:], fine_z, "rig", cal))     # F's own minutes of the session so far
        by_rule, sizes_one, tabled = {}, [], []
        for z_ in sorted(W_e.name_sizes(), key=str):                      # EVERY SIZE THE SYSTEM HOLDS: the expected candle from the rule itself
            s0_, e0_ = XT.span(cal, now_a - 1, z_)
            lands = XT.nests(cal, msz, z_)                               # the market's record lands on a candle that holds its whole stretch
            src_ = days_rec if lands else own_rec
            on_ = (src_["start"] >= s0_) & (src_["start"] < e0_)
            want_ = reduce_rows({f: v[on_] for f, v in src_.items()}, z_, cal, s0_, e0_, SESSION)
            tab_ = e_was[3](["F"], z_, now_a).get("F")
            chart_ = rows("F", z_, s0_, now_a)
            eng_ = engine_newest(z_, now_a)
            fs_ = ("start", "end", "o", "h", "l", "c", "v", "vw", "n")
            got_one = one(newest(chart_), eng_) and all(np.array_equal(np.asarray(want_[f], dtype=float)[-1:], np.asarray(newest(chart_)[f], dtype=float), equal_nan=True) for f in fs_)
            if lands:
                got_one = got_one and tab_ is not None and one(tab_, newest(chart_))
                tabled.append(z_)
            else:
                got_one = got_one and tab_ is None
            by_rule[z_] = got_one
        sizes_one = sorted(z_ for z_, ok_ in by_rule.items() if not ok_)
        tab_d = e_was[3](["F"], msz, now_a).get("F")
        read_it = (table_to.count("accessor") >= 1 and table_to.count("engine") >= 1) if not one_module else len(table_to) >= 2
        # A CANDLE UNDER WAY KEPT IN THE TABLE CARRIES THE ANSWERS IT WAS MADE FROM (answered.py): F's week is its day records Monday to Thursday, which
        # the store answers, and the reply's. Whoever reads it is answered by them, the table's maker and a later reader alike; the ahead pass reads nothing
        week_z, now_w, wrote_ = XT.size_named(1, "week"), XT.now_ns(), []
        since_w = int(XT.span(cal, now_w - 1, week_z)[0])
        load_w, one_w = dq._load, dq._load()
        dq._load = lambda: one_w                                       # one world, as a server holds it: the table is kept under it
        for who_ in (lambda: live_ahead(["F"], week_z, since_w, now_w, SESSION), lambda: tail(["F"], week_z, now_w), lambda: tail(["F"], week_z, now_w), lambda: (_TAIL.clear(), tail(["F"], week_z, now_w))):
            if not wrote_:
                _TAIL.clear()
            with answered.recording() as rec_:
                who_()
            wrote_.append(rec_.snapshot())
        dq._load = load_w
        chk("A CANDLE KEPT IN THE TABLE CARRIES ITS ANSWERS: F's week under way, the table empty - the ahead pass fills it and is answered by nothing; a reader of the kept candle has the "
            "store's answer of Monday to Thursday in its record, twice the same, and the same as one the candle is made for",
            wrote_[0] == ({}, {}, {}, frozenset()) and wrote_[1] == wrote_[2] == wrote_[3] and list(wrote_[1][1]) == [("F", msz)] and not wrote_[1][0], wrote_)
        first_reach = int(cs.market_tail(msz)[1]) - arc.FEED_DELAY
        XT.now = lambda: XT.moment(XT.et(week[4], "11:30"))             # a newer reply: the day's record moved on
        asked2 = XT.now_ns()
        moved = {"T": "F", "t": feed[0]["t"], "o": float(tab_d["o"][0]), "h": float(tab_d["h"][0]) + 1.0, "l": float(tab_d["l"][0]), "c": float(tab_d["c"][0]) + 0.5,
                 "v": float(tab_d["v"][0]) + 5000.0, "vw": float(tab_d["vw"][0]), "n": float(tab_d["n"][0]) + 10}
        cs.put_reply(msz, week[4], since_e, asked2, ["F"], cs.encode([moved], msz, "rig", cal))
        try:
            now_b = XT.now_ns()
            tab_b = tail(["F"], msz, now_b).get("F")
            as_of = tail(["F"], msz, first_reach).get("F")
            newer_one = tab_b is not None and one(tab_b, newest(rows("F", msz, since_e, now_b)), engine_newest(msz, now_b)) and float(tab_b["c"][0]) == moved["c"]
            stood_one = as_of is not None and one(as_of, tab_d, newest(rows("F", msz, since_e, first_reach)), engine_newest(msz, first_reach))
        finally:
            cs._REPLIES.clear()                                        # what maps the newer reply's rows let go first: a mapped file is not removed
            cs._KEPT_REPLIES.clear()
            cs._KEPT_ASKED.clear()
            _TAIL.clear()
            C_e._TAIL.clear()
            import gc as _gc
            _gc.collect()
            for ext_ in (".json", ".bin"):
                cs._reply_path(msz, None).with_name("@reply~%d%s" % (asked2, ext_)).unlink(missing_ok=True)
            XT.now = lambda: XT.moment(XT.et(week[4], "11:00"))
        C_e._held, C_e._live, C_e.tail, globals()["tail"] = e_was
        chk("ONE TABLE FOR THE CANDLE UNDER WAY (candles.tail, the market's one reply read once for every name): at every size the system holds the newest candle is the rule's - "
            "the market's record where the candle holds its whole stretch (with the name's records before it), from the table, the chart's accessor and the engine's door alike, each answered by the table; "
            "where it does not, in no table and the sum of the name's own records, the chart's and the engine's alike; a newer reply moves all three, and a moment at the first reply's reach reads the candle as it stood",
            not sizes_one and len(tabled) >= 2 and len(by_rule) > len(tabled) and read_it and newer_one and stood_one, (sizes_one, tabled, sorted(by_rule), read_it, newer_one, stood_one))
        # THE MARKET'S REPLY STAMPED; WHAT A MOMENT'S DATA REACHES (2026-11-01): the whole market's reply asked once a feed candle, its
        # moment stamped in the store; inside Friday's session (not held) the data reaches the ask less the feed's delay, never past the moment
        import ingest as _ingm
        mk_asks = []

        def mk_fetch(sz, sc):
            mk_asks.append((sz, sc))
            t_ = XT.now_ns() / XT.NS
            return {"size": sz, "scope": sc, "url": "rig", "asked": {"from": week[4], "to": week[4]}, "asked_at": t_, "got_at": t_,
                    "pages": [json.dumps({"results": [official("T", week[4], 9)]}).encode()]}
        pieces_ = []                                               # the feed's work under way, as its caller would keep it (refresh.doing): begun and ended

        @contextlib.contextmanager
        def piece_(work):
            pieces_.append(("begun", work, len(mk_asks)))
            try:
                yield None
            finally:
                pieces_.append(("ended", work, len(mk_asks)))
        cs._REPLIES.clear()
        cs._reply_path("1D", None).unlink()                       # the reply the stand-in laid for the reads above: the feed's own ask from here
        g1_ = _ingm.live_market("1D", cal, mk_fetch, piece_)
        asked_pieces = list(pieces_)
        g2_ = _ingm.live_market("1D", cal, mk_fetch, piece_)
        stamp_ = cs.market_tail("1D")
        t_op = int(XT.parts_ns(cal, week[4])[1])
        kb_ = [known_by(XT.now_ns()), known_by(t_op + 5 * M1), known_by(int(XT.parts_ns(cal, week[3])[1]) + 3_600 * XT.NS)]
        chk("THE MARKET'S REPLY STAMPED, WHAT A MOMENT'S DATA REACHES (2026-11-01): the whole market's reply asked once a feed candle, its moment stamped in "
            "the store; inside Friday's session - not held - the data reaches the ask less the feed's delay, its stamp the ask; five minutes after the open, "
            "before every reply's reach: nothing of the day known through it, its start and no stamp (2026-11-07: a reader reads the market's kept word through its moment, never the feed); Thursday, held: the moment itself and no stamp",
            len(mk_asks) == 1 and g1_[1] == g2_[1] and stamp_ == (week[4], g1_[1])
            and kb_ == [(g1_[1] - arc.FEED_DELAY, g1_[1]), (int(XT.parts_ns(cal, week[4])[0]), None), (int(XT.parts_ns(cal, week[3])[1]) + 3_600 * XT.NS, None)],
            (mk_asks, g1_ and g1_[1], stamp_, kb_))
        real[5]("1D", "T", XT.now_ns())
        slice_ = list(cs.read("1D", "T", int(XT.parts_ns(cal, week[4])[0]), 2 ** 62)["c"])
        fed_ = _ingm.live_feed(cal, mk_fetch, piece_)
        chk("A PIECE OF THE FEED'S WORK IS BORN WHERE THE VENDOR IS ASKED: an ask is one piece, begun before it and ended after its reply is laid; a look that finds the reply current - "
            "the market's or the feed's step - asks nothing and begins no piece (so it writes nothing of the work under way)",
            asked_pieces == [("begun", "the market's reply", 0), ("ended", "the market's reply", 1)] and pieces_ == asked_pieces, (asked_pieces, pieces_))
        chk("...A READER ASKS NOTHING: a name's read and known_by reach the feed never; its session under way is its slice of the one reply; the feed's step within the candle length asks nothing either",
            len(mk_asks) == 1 and slice_ == [official("T", week[4], 9)["c"]] and list(fed_.values()) == [stamp_], (mk_asks, slice_, fed_))
        t_later, was_now_ = XT.moment(XT.now_ns() + 61 * XT.NS), XT.now
        XT.now = lambda: t_later
        fed2_ = _ingm.live_feed(cal, mk_fetch, piece_)
        stamp2_ = cs.market_tail("1D")
        t_fail = XT.moment(XT.now_ns() + 61 * XT.NS)
        XT.now = lambda: t_fail

        def fails_(sz, sc):
            mk_asks.append((sz, sc))
            raise RuntimeError("the vendor refused (rigged)")
        msz_f = list(fed2_)[0]                                          # the size the feed just asked
        failed_ = _ingm.live_market(msz_f, cal, fails_, piece_)
        kept_f = cs.unread_of(msz_f, "T")                               # every name's reader reads the market's failure
        again_f = _ingm.live_market(msz_f, cal, fails_, piece_)         # within the failure's candle length: its answer stands, nothing asked
        XT.now = was_now_
        chk("...an ask is a piece again once the reply is older than its length, and A PIECE WHOSE ASK FAILS IS ENDED: begun and ended around each ask; THE FAILURE IS THE FEED'S ANSWER (2026-12-15) - "
            "its words untouched, kept beside the reply for every reader, never raised, and standing for the feed's candle length (asked again only then)",
            pieces_[2:] == [("begun", "the market's reply", 1), ("ended", "the market's reply", 2), ("begun", "the market's reply", 2), ("ended", "the market's reply", 3)]
            and isinstance(failed_, cs.Unread) and failed_["words"] == "RuntimeError: the vendor refused (rigged)" and kept_f == failed_ and again_f == failed_ and len(mk_asks) == 3,
            (pieces_, failed_, kept_f, again_f, mk_asks))
        del mk_asks[2:]
        chk("...a reply older than the feed's candle length asked again by the feed, the new moment the stamp", len(mk_asks) == 2 and list(fed2_.values()) == [stamp2_] and stamp2_[1] > g1_[1], (mk_asks, fed2_, stamp2_))
        # A REPLY'S REACH NAMES IT (2026-11-06, the sector map stalled an hour): a stretch cut at one reply's reach and read after a newer
        # reply landed reads the reply it was cut by - its candle, never the name's minutes - and known_by says the same there however many land
        since_ = int(XT.parts_ns(cal, week[4])[0])
        cut_, newer_ = stamp2_[1] + 61 * XT.NS, stamp2_[1] + 122 * XT.NS
        cs.put_reply("1D", week[4], since_, cut_, ["F"], cs.encode([official("F", week[4], 9)], "1D", "rig", cal))
        r_cut = cut_ - arc.FEED_DELAY
        kb_cut = known_by(r_cut)
        cs.put_reply("1D", week[4], since_, newer_, ["F"], cs.encode([official("F", week[4], 50)], "1D", "rig", cal))
        n_asked = len(asked)
        at_cut, at_now = candles("F", "1D", since_, r_cut), candles("F", "1D", since_, known_by(XT.now_ns())[0])
        chk("A REPLY'S REACH NAMES IT (2026-11-06): a stretch cut at a reply's reach and read after a newer reply landed takes that reply's candle, not the name's minutes, and asks no feed; known_by says that reach and moment there before and after; the reach now reads the newest",
            len(asked) == n_asked and [c["c"] for c in at_cut] == [official("F", week[4], 9)["c"]] and known_by(r_cut) == kb_cut == (r_cut, cut_)
            and [c["c"] for c in at_now] == [official("F", week[4], 50)["c"]] and known_by(XT.now_ns())[1] == newer_,
            (asked[n_asked:], [c["c"] for c in at_cut], [c["c"] for c in at_now], kb_cut, known_by(r_cut), cut_))
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load = real[0], real[1], real[2]
        globals()["_held"], XT.now, globals()["_live"] = real[3], real[4], real[5]


def _reach_selftest(chk):
    """THE END OF THE LAST CANDLE THE RECORDS REACH (a candle ends, and is readable, at its calendar end) on a hand
    store - the whole market's day records and two names' minutes, each reply asked at a moment of the rig's - read at a moment of the rig's."""
    import scratch
    import paths as _p
    import candle_store as cs
    cal = _cal()
    td = Path(scratch.folder(prefix="orchard-reach-"))
    week = ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08"]          # Monday .. Friday
    MS = 1_000_000
    et = XT.et
    end_of = lambda d: int(XT.parts_ns(cal, d)[3])                                         # a trading day's end: the next 00:00

    def rep(size, scope, frm, to, results, at):                                             # a reply of the days frm..to, asked at the moment `at`
        t = at // XT.NS
        return {"size": size, "scope": scope, "url": "rig", "asked": {"from": frm, "to": to}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": results}).encode()]}

    def rec_day(T, d):
        return {"T": T, "t": XT.parts_ns(cal, d)[2] // MS, "o": 10.0, "h": 11.0, "l": 9.0, "c": 10.5, "v": 1000.0, "vw": 10.2, "n": 10}

    def bars_at(d, *hhmms):
        return [{"t": et(d, hm) // MS, "o": 10.0, "h": 10.5, "l": 9.5, "c": 10.0, "v": 10.0, "vw": 10.0, "n": 1} for hm in hhmms]
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, XT.now_ns, XT.frozen, globals()["_held"], globals()["_live"])
    asks = []
    got, kbs, said, eng = {}, {}, {}, {}
    past_now = ((None, None), (None, None))
    import timeline as TL

    class _Hand(TL.StoreSource):                                                            # the engine's source over the hand store: nothing of the world's held
        def held(self, name, size, t0, t1):
            return None

        def ended(self, name):
            return None

        def latest(self):
            return None

    def engine_at(w_, t):                                                                   # THE ENGINE AT t: whether it knows Wednesday's day candle of A, and its reach
        import candles as C_                                                                # the module the engine reads (this rig may run as __main__)
        was = (XT.now_ns, C_._held, C_._live)
        try:
            XT.now_ns = lambda: t
            C_._held = C_._live = lambda *a, **k: None                                      # the engine's own asks of what it lacks: the lay's, not this check's
            src = _Hand()
            d1_ = "1D"                                                                      # the size the engine reads A at: its reach is asked of the same
            view = TL.Door(TL.Clock(t), src, cal).candles("A", "1D")
            eng[w_] = (any(int(view[i]["t_end"]) == end_of(week[2]) for i in range(len(view))), int(src.reached("A", t, d1_)))
        finally:
            XT.now_ns, C_._held, C_._live = was
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        globals()["_held"] = lambda *a, **k: asks.append(("the archive",) + a)
        globals()["_live"] = lambda *a, **k: asks.append(("the feed",) + a)
        XT.frozen = lambda: False
        life = lambda t, a, b, holds=False, ended=None: {"t": t, "label": t, "holder": holds, "labels": [[t, a, b]], "first": 0, "last": 4, "splits": [], "life": [int(XT.parts_ns(cal, a)[0]), ended]}
        recs = {"A": life("A", week[0], week[4]), "B": life("B", week[0], week[0], ended=end_of(week[0])), "C": life("C", week[0], week[4]),
                "D": life("D", week[0], week[0], holds=True, ended=end_of(week[0]))}           # D still holds its ticker; its life ended Monday
        dq._load = lambda: {"dates": week, "by_t": recs, "recs": list(recs.values())}
        for d in week[:2]:                                                                  # Monday's and Tuesday's day records, asked Wednesday 01:00
            arc.add(rep("1day", pf.MARKET, d, d, [rec_day("A", d), rec_day("C", d)] + ([rec_day("B", d)] if d == week[0] else []), et(week[2], "01:00")))
        arc.add(rep("1day", pf.MARKET, week[2], week[2], [rec_day("A", week[2]), rec_day("C", week[2])], et(week[2], "23:36")))   # Wednesday's, asked Wednesday 23:36
        arc.add(rep("1minute", "A", week[0], week[1], bars_at(week[0], "09:30") + bars_at(week[1], "15:59"), et(week[2], "01:00")))   # A's minutes of Monday and Tuesday, asked Wednesday 01:00: both seen whole
        arc.add(rep("1minute", "A", week[2], week[2], bars_at(week[2], "09:30", "15:59", "16:05"), et(week[2], "16:31")))         # A's of Wednesday, asked 16:31
        arc.add(rep("1minute", "C", week[1], week[1], bars_at(week[1], "09:30", "15:59"), et(week[1], "16:31")))                  # C's of Tuesday alone, asked 16:31: its Monday never asked
        cs.refresh_market("1D")
        cs.rig_aged(td / "derived")                                                         # the files have stood a while: what is read of them is kept under their words
        XT.now_ns = lambda: et(week[3], "05:00")                                            # Thursday 05:00
        reach_of_all = lambda: reached_through("1D", ["A", "B", "C"])
        got["day"] = reach_of_all()
        seen_real = seen_of
        globals()["seen_of"] = lambda *a, **k: asks.append(("a reach asked again", a[0][0].sid)) or seen_real(*a, **k)
        try:
            got["day_kept"] = reach_of_all()
        finally:
            globals()["seen_of"] = seen_real
        got["hour"] = reached_through("1h", ["A"])
        got["hour_c"] = reached_through("1h", ["A", "C"])
        got["hour_s"] = reached_through("1h", ["A"], parts=SESSION)
        wed_end = end_of(week[2])                                                           # Wednesday's day candle ends Thursday 00:00; its last trade in the session, 16:00
        def kb_at(t):                                                                       # WHAT THE DATA REACHES AS AN INSTANCE STANDING AT t KNOWS IT: a moment after an instance's now is its now (exchange_time.by_now)
            was_ = XT.now_ns
            try:
                XT.now_ns = lambda: t
                return known_by(t)
            finally:
                XT.now_ns = was_
        kbs = {"under way": kb_at(et(week[2], "14:00")), "past its last trade": kb_at(et(week[2], "20:30")), "past its end, seen short": kb_at(et(week[3], "00:10"))}
        for w_, hm in (("under way", (week[2], "14:00")), ("past its last trade", (week[2], "20:30")), ("past its end, seen short", (week[3], "00:10"))):
            engine_at(w_, et(*hm))
        arc.add(rep("1day", pf.MARKET, week[2], week[2], [rec_day("A", week[2]), rec_day("C", week[2])], et(week[3], "00:45")))   # Wednesday asked again, 00:45
        cs.refresh_market("1D")
        kbs["seen past its end"] = kb_at(et(week[3], "00:20"))
        kbs["a day never asked behind"] = kb_at(et(week[4], "10:00"))
        XT.now_ns = lambda: et(week[3], "05:00")                                            # THE INSTANCE'S MOMENT BOUNDS EVERY READ: on a clock at Thursday 05:00, Friday 10:00 asked is Thursday 05:00
        past_now = (known_by(et(week[4], "10:00")), known_by(et(week[3], "05:00")))                  # Friday 10:00: Friday nothing asked, Thursday never asked, Wednesday seen whole
        engine_at("seen past its end", et(week[3], "00:20"))
        engine_at("a day never asked behind", et(week[4], "10:00"))
        said = {w_: words(wed_end, kb_[0], SESSION) for w_, kb_ in kbs.items()}
        got["day_again"] = reach_of_all()
        got["day_b"] = reached_through("1D", ["B"])
        got["hour_d"] = reached_through("1h", ["A", "D"])
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load, XT.now_ns, XT.frozen, globals()["_held"], globals()["_live"] = real
    chk("THE END OF THE LAST CANDLE THE RECORDS REACH (2026-11-07): at Thursday 05:00 Wednesday's day candle - its records asked 23:36, seen to 23:06 - is short of its end at "
        "Thursday 00:00, so the day candles reach Tuesday's end, asked again of no name's records while nothing was written; once Wednesday is asked again at 00:45, answered by the very same candles, they reach its end; a name whose life ended Monday holds nothing back - "
        "one that still holds its ticker neither (2026-11-10: the hour candles of a living name beside one whose life ended Monday reach as far as the living one's alone)",
        got.get("day") == got.get("day_kept") == end_of(week[1]) and got.get("day_again") == end_of(week[2]) and got.get("day_b") == end_of(week[2])
        and got.get("hour_d") is not None and got.get("hour_d") == got.get("hour"), {k: XT.wall(v) for k, v in got.items()})
    chk("THE TWO WORDS, FROM THE ONE FACT: Wednesday's day candle in the session - at 14:00 forming, not whole; at 20:30, "
        "past its last trade and seen past it (asked 23:36), neither; at Thursday 00:10, its end passed but its records seen only to 23:06, neither - what the "
        "market's data reaches is held there, not the day begun since; once asked again at 00:45, seen past its end: whole; on Friday at 10:00, Friday nothing asked and "
        "Thursday never asked, the reach is Friday's start - a day never asked behind holds nothing back",
        said.get("under way") == (True, False) and said.get("past its last trade") == (False, False) and said.get("past its end, seen short") == (False, False)
        and kbs.get("past its end, seen short") == (et(week[2], "23:36") - arc.FEED_DELAY, None) and said.get("seen past its end") == (False, True)
        and kbs.get("a day never asked behind") == (end_of(week[3]), None),
        ({w_: (XT.wall(kb_[0]), kb_[1]) for w_, kb_ in kbs.items()}, said))
    chk("A MOMENT AFTER NOW IS NOW (known_by): on a clock at Thursday 05:00, what the data reaches by Friday 10:00 is what it reaches by Thursday 05:00",
        past_now[0] == past_now[1] and past_now[0][0] is not None, [(XT.wall(r_), s_) for r_, s_ in past_now] if past_now[0][0] is not None else past_now)
    chk("THE ENGINE STEPS EXACTLY THE SERVED CANDLES THAT ARE WHOLE: at each state the engine - a Door over the same records - "
        "knows Wednesday's day candle exactly when the served words call it whole, and its reach is the served one (known_by): at Thursday 00:10, Wednesday seen to "
        "23:06, both 23:06 - the engine's reach no longer the day begun since (it said Thursday 00:00)",
        set(eng) == set(said) and all(eng[w_][0] == said[w_][1] and eng[w_][1] == kbs[w_][0] for w_ in said),
        {w_: (eng.get(w_, (None, 0))[0], said[w_][1], XT.wall(eng.get(w_, (None, 0))[1]), XT.wall(kbs[w_][0])) for w_ in said})
    chk("...THE SAME RULE AT EVERY SIZE: A's minutes of Wednesday asked 16:31 reach the session's last hour (to 16:00), never the after-hours hour from 16:00 - the session's "
        "parts alone the same 16:00; with C's minutes asked through Tuesday 16:31, Tuesday's 16:00 - the least of the names, C's never-asked Monday behind it holding nothing "
        "back (the lay's to ask); and nothing is asked of the archive or the feed",
        got.get("hour") == got.get("hour_s") == et(week[2], "16:00") and got.get("hour_c") == et(week[1], "16:00") and asks == [],
        ({k: XT.wall(v) for k, v in got.items()}, asks))


@__import__("contextlib").contextmanager
def _rig_world(names, n, held, laid, first="2024-01-02", seed=7):
    """A SCRATCH STORE AND WORLD, for rigs (`with _rig_world(names, n, held, laid) as R:`): `n` trading days of hand day records for
    every name, written as the vendor's replies into a scratch archive and brought into a scratch store by the store's own code
    (candle_store.refresh_market); a dataset of those securities; and a world laid from the store's own answers - the names `held`, through
    their first `laid` days, each cell the record's own candle and the digests the world's (world._digests). R.ds the world, R.cells its
    cube (move a cell, then R.relay(), as a laying does), R.starts / R.ends its slots, R.k0 the first day's calendar index, R.day(i) the
    i-th day's (start, end), R.date(i) its date, R.alone(name) the record's candles as the store alone answers them. Every archive and
    feed ask raises: the store holds it all."""
    import json
    import random
    import scratch
    import types
    import paths as _p
    import candle_store as cs
    import ingest
    import world as W
    cal = _cal()
    R = types.SimpleNamespace(names=list(names), n=n, held=list(held), laid=laid, cal=cal, k0=cal.index(first))
    R.dates = cal.dates[R.k0:R.k0 + n]
    R.td = Path(scratch.folder(prefix="orchard-world-"))
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], ingest.live_tail)

    def asked(*a, **k):
        raise RuntimeError("a rig's store asked the archive or the feed: %r" % (a,))

    def relay():                                                 # the world's digests laid again over the cells as they stand (a laying)
        R.ds["matrix"]["digests"] = W._digests(R.cells, R.starts, W.FIELDS)

    def alone(nm):                                               # the record's candles over every day as the store alone answers them
        ds0 = {k: v for k, v in R.ds.items() if k != "matrix"}
        return StoreRecord(nm, DATASET_SIZE, ds0, cal).read(R.k0, R.k0 + n - 1)

    def day(i):
        sp = XT.stretch(cal, R.dates[i], R.dates[i])
        return int(sp[0]), int(sp[1])
    R.relay, R.alone, R.day, R.date = relay, alone, day, (lambda i: R.dates[i])
    try:
        _p.ARCHIVE, _p.DERIVED = R.td / "archive", R.td / "derived"
        globals()["_held"], ingest.live_tail = asked, asked
        rng = random.Random(seed)
        px = {nm: 100.0 + 10 * i for i, nm in enumerate(R.names)}
        ms = 1_000_000
        for d in R.dates:
            rows = []
            for nm in R.names:
                o = px[nm] * (1 + rng.gauss(0, 0.006))
                c = o * (1 + rng.gauss(0, 0.018))
                rows.append({"T": nm, "t": XT.parts_ns(cal, d)[2] // ms, "o": o, "h": max(o, c) * 1.004, "l": min(o, c) * 0.996, "c": c,
                             "v": 1000.0 + rng.randint(0, 500), "vw": (o + c) / 2, "n": 100})
                px[nm] = c
            at = int(XT.parts_ns(cal, d)[3]) // XT.NS + 3600
            arc.add({"size": cs.archive_size(DATASET_SIZE), "scope": pf.MARKET, "url": "rig", "asked": {"from": d, "to": d}, "asked_at": at, "got_at": at,
                     "pages": [json.dumps({"results": rows}).encode()]})
        cs.refresh_market(DATASET_SIZE)
        life0, end_n = int(XT.parts_ns(cal, R.dates[0])[0]), int(XT.parts_ns(cal, R.dates[-1])[3])
        recs = {nm: {"t": nm, "label": nm, "holder": True, "labels": [[nm, R.dates[0], R.dates[-1]]], "first": 0, "last": n - 1, "splits": [], "life": [life0, None],
                     "stretches": [[nm, life0, end_n]], "split_moments": []} for nm in R.names}
        R.ds = {"dates": R.dates, "by_t": recs, "recs": list(recs.values())}
        dq._load = lambda: R.ds
        lay = [alone(nm) for nm in R.held]
        R.starts, R.ends = lay[0]["start"][:laid].copy(), lay[0]["end"][:laid].copy()
        R.cells = np.stack([np.stack([np.asarray(r[f][:laid], dtype=np.float64) for f in W.FIELDS], axis=1) for r in lay])
        R.ds["matrix"] = {"size": DATASET_SIZE, "row": {nm: i for i, nm in enumerate(R.held)}, "starts": R.starts, "ends": R.ends, "cube": R.cells}
        relay()
        yield R
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], ingest.live_tail = real


def _answerers_selftest(chk):
    """THE ANSWERERS WRITE WHAT THEY ANSWER, over a scratch store and world (no stand-in): a stored record held by the world through its
    first 25 of 30 days, and one the world does not hold - each read whole; the world's held_read and held_rows asked alone. Each check is
    the answer one line writes (answered.py): removed, its check fails."""
    import world as W
    DAY = DATASET_SIZE
    with _rig_world(["A", "B"], 30, ["A"], 25) as R:
        held_end = int(R.ends[-1])
        k0, k1 = R.k0, R.k0 + R.n - 1
        sa, sb = StoreRecord("A", DAY, R.ds, R.cal), StoreRecord("B", DAY, R.ds, R.cal)
        alone_a = R.alone("A")
        with answered.recording() as ra:
            got_a = sa.read(k0, k1)
        with answered.recording() as rb:
            got_b = sb.read(k0, k1)
        wa, sta, la, ka = ra.snapshot()
        wb, stb, lb, kb = rb.snapshot()
        past = alone_a["start"] >= held_end
        chk("THE ANSWERERS WRITE WHAT THEY ANSWER - a stored record the world holds through its 25th day, read whole: the world answered it through "
            "its held end (world.held_rows), the store exactly the five candles after it, from the record's own files(); nothing else",
            wa == {("A", DAY): held_end} and set(sta) == {("A", DAY)} and sta[("A", DAY)] == (int(alone_a["start"][past][0]), int(alone_a["end"][-1]), frozenset(sa.files()))
            and int(past.sum()) == 5 and not la and not ka and all(np.array_equal(got_a[f], alone_a[f]) for f in alone_a),
            (wa, sta, la, ka, int(past.sum())))
        chk("...a stored record the world does not hold: the store answered every candle, from its files(); the world nothing",
            not wb and stb == {("B", DAY): (int(got_b["start"][0]), int(got_b["end"][-1]), frozenset(sb.files()))} and not lb and len(got_b["start"]) == 30, (wb, stb))
        with answered.recording() as rh:
            hr = W.held_read(R.ds, "A", DAY)
            none_b = W.held_read(R.ds, "B", DAY)
        chk("...world.held_read writes its answer: the world through its held end, for the name it holds alone",
            hr is not None and hr[0] == held_end and none_b is None and rh.snapshot()[0] == {("A", DAY): held_end} and not rh.snapshot()[1], rh.snapshot()[:2])
        with answered.recording() as rr:
            rows_ = W.held_rows(R.ds, "A", DAY, None, None, EVERY_PART)
        chk("...world.held_rows writes its answer: the world through the end of the candles it gave",
            rows_ is not None and rr.snapshot()[0] == {("A", DAY): int(rows_[1])} and int(rows_[1]) == held_end and len(rows_[0]["start"]) == 25, rr.snapshot()[0])


def _cut_selftest(chk):
    """A READ CUT AT A MOMENT READS NO DAY BEGUN AFTER IT, at every size, on a hand store: the whole market's day records of Monday and
    Tuesday and a name's minutes of the same days, Wednesday's session under way at 14:00. Cut at Wednesday 00:00 - Tuesday's end, where a
    world laid through Tuesday ends - the candle holding the cut is read as it stands there, from the days begun before it, the same before
    and after Wednesday's records arrive (the market's reply, the name's own minutes), and neither the feed nor the archive is asked."""
    import scratch
    import paths as _p
    import candle_store as cs
    import ingest
    cal = _cal()
    td = Path(scratch.folder(prefix="orchard-cut-"))
    week = ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08"]          # Monday .. Friday
    MS = 1_000_000
    et = XT.et
    start_of = lambda d: int(XT.parts_ns(cal, d)[0])                                     # a trading day's first part begins

    def rep(size, scope, frm, to, results, at):
        t = at // XT.NS
        return {"size": cs.archive_size(size), "scope": scope, "url": "rig", "asked": {"from": frm, "to": to}, "asked_at": t, "got_at": t,
                "pages": [json.dumps({"results": results}).encode()]}

    def rec_day(T, d, v):
        return {"T": T, "t": XT.parts_ns(cal, d)[2] // MS, "o": 10.0, "h": 11.0, "l": 9.0, "c": 10.5, "v": v, "vw": 10.2, "n": 10}

    def bars_at(d, *hhmms):
        return [{"t": et(d, hm) // MS, "o": 10.0, "h": 10.5, "l": 9.5, "c": 10.0, "v": 10.0, "vw": 10.0, "n": 1} for hm in hhmms]
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen, globals()["_held"], ingest.live_tail)
    asks, got, sizes = [], {}, []
    cut = int(XT.parts_ns(cal, week[1])[3])                                              # Wednesday 00:00: Tuesday's end, where a world laid through Tuesday ends
    now = et(week[2], "14:00")                                                            # Wednesday 14:00: its session under way
    reach = now - arc.FEED_DELAY

    def read_all():                                                                       # at every size, the candle holding the cut as it stands there
        n = len(asks)
        out = {}
        for z in sizes:
            sp = XT.span(cal, cut - 1, z)
            r = rows("A", z, sp[0], cut, SESSION, world=ds)
            out[z] = (r["start"].tolist(), r["v"].tolist())
        return out, asks[n:]
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        globals()["_held"] = lambda *a, **k: asks.append(("the archive",) + a)
        ingest.live_tail = lambda size, scope, *a, **k: asks.append(("the feed", size, scope))   # the feed's ask itself: a record kept as the market's replies asks none
        XT.frozen = lambda: False
        recs = {"A": {"t": "A", "label": "A", "holder": True, "labels": [["A", week[0], week[4]]], "first": 0, "last": 4, "splits": [], "life": [start_of(week[0]), None]}}   # A holds its ticker: its session under way is the feed's
        ds = {"dates": week, "by_t": recs, "recs": list(recs.values())}
        dq._load = lambda: ds
        for d, v in ((week[0], 1000.0), (week[1], 2000.0)):                              # Monday's and Tuesday's day records, asked Wednesday 01:00
            arc.add(rep(DATASET_SIZE, pf.MARKET, d, d, [rec_day("A", d, v)], et(week[2], "01:00")))
        arc.add(rep(FINEST, "A", week[0], week[1], bars_at(week[0], "09:30") + bars_at(week[1], "15:59"), et(week[2], "01:00")))
        cs.refresh_market(DATASET_SIZE)
        sizes[:] = [z for z in (XT.size_named(1, u.word) for u in XT.UNITS.values()) if any(XT.nests(cal, p_, z) for p_ in cs.sizes())]   # one size of every unit the calendar knows that a stored record can build
        XT.now = lambda: XT.moment(now)
        got["days"] = {z: days_for(cal, z, XT.span(cal, cut - 1, z)[0], cut)[1] for z in sizes}
        got["days_reach"] = {z: days_for(cal, z, XT.span(cal, reach - 1, z)[0], reach)[1] for z in sizes}
        got["none"] = read_all()                                                          # nothing of Wednesday stored
        cs.put_reply(DATASET_SIZE, week[2], start_of(week[2]), now, ["A"], cs.encode([rec_day("A", week[2], 500.0)], DATASET_SIZE, "rig", cal))   # the market's reply for Wednesday, asked 14:00: its reach is past the cut
        got["reply"] = read_all()
        cs.tail(FINEST, "A", week[2], start_of(week[2]), cs.encode(bars_at(week[2], "09:30", "13:00"), FINEST, "rig", cal), reach, now)   # A's own minutes of Wednesday, asked 14:00
        got["minutes"] = read_all()
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen, globals()["_held"], ingest.live_tail = real
    states = [got.get(k, ({}, None)) for k in ("none", "reply", "minutes")]
    longest = max(sizes, key=lambda z: (lambda sp: sp[1] - sp[0])(XT.span(cal, cut - 1, z))) if sizes else None
    chk("A READ CUT AT A MOMENT READS NO DAY BEGUN AFTER IT, at every size: the candle holding Wednesday 00:00 is read from the days begun "
        "before it, Monday and Tuesday, and nothing is asked of the feed or the archive - with nothing of Wednesday stored, with the market's "
        "reply asked at 14:00 (its reach past the cut), and with the name's own minutes of Wednesday",
        set(got.get("days", {}).values()) == {cal.index(week[1])} and all(st[1] == [] for st in states),
        {"days": got.get("days"), "asks": [st[1] for st in states]})
    chk("...the same candles before and after Wednesday's records arrive, the longest holding Monday's and Tuesday's day records, 3,000 shares",
        states[0][0] == states[1][0] == states[2][0] and states[0][0].get(longest, (None, None))[1] == [3000.0],
        {"longest": states[0][0].get(longest), "same": [st[0] == states[0][0] for st in states]})
    chk("...a day begun before the cut is read: cut at the reply's reach, Wednesday is the last day read at every size",
        set(got.get("days_reach", {}).values()) == {cal.index(week[2])}, got.get("days_reach"))


def _evening_selftest(chk):
    """THE HOLDER ASKED LAST IS THE ONE READ, THROUGH THE ONE ACCESSOR, on a hand store: a name's Wednesday kept by the archive half an hour after its close, then read through the
    evening - its candles as they form, the archive's own asks in between - and over the day's turn. The vendor is a stand-in: a reply at a moment holds the candles the feed had by it."""
    import scratch
    import paths as _p
    import ingest
    import candle_store as cs
    cal = _cal()
    td = Path(scratch.folder(prefix="orchard-evening-"))
    tue, wed, thu = "2024-03-05", "2024-03-06", "2024-03-07"
    MS, five = 1_000_000, XT.size_named(5, "minute")
    trades = [(wed, h) for h in ("09:30", "15:59", "16:10", "16:40", "17:20", "18:05", "19:59")] + [(thu, "04:01"), (thu, "09:31")]
    said = {XT.et(d, h): float(k + 2) for k, (d, h) in enumerate(trades)}
    clock, asks, real_lt = {"now": 0}, [], ingest.live_tail

    def reply(day):
        """The vendor's reply for `day` asked now: the candles ended by now less its delay."""
        now = clock["now"]
        bars = [{"t": t // MS, "o": c, "h": c, "l": c, "c": c, "v": 10.0, "vw": c, "n": 1} for t, c in said.items() if cal.session_of(t)[0] == day and t + FEED_LEN <= now - arc.FEED_DELAY]
        return {"size": cs.archive_size(FINEST), "scope": "T", "url": "rig", "asked": {"from": day, "to": day}, "asked_at": now / XT.NS, "got_at": now / XT.NS, "pages": [json.dumps({"results": bars}).encode()]}

    def feed(asz, scope):
        asks.append(clock["now"])
        return reply(cal.session_of(clock["now"] - arc.FEED_DELAY)[0])

    def read(day, hhmm, size):
        """The chart's read of Wednesday and Thursday at a moment: its closes, and how many asks of the feed it made."""
        clock["now"] = XT.et(day, hhmm)
        n = len(asks)
        got = candles("T", size, int(XT.parts_ns(cal, wed)[0]), clock["now"], eth="1")
        return [c["c"] for c in got], len(asks) - n

    def pack(day, hhmm, of):
        clock["now"] = XT.et(day, hhmm)
        arc.add(reply(of))

    def seen(size):
        """How far Wednesday is seen for candles of `size` by what the records hold now."""
        k = cal.index(wed)
        return int(seen_of(store_records("T", dq._load(), cal, size=size), size, cal, k, k, None)[0])
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], XT.now, XT.frozen)
    got, reach = {}, []
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        XT.frozen = lambda: False
        globals()["_held"] = lambda *a, **k: None                       # the archive is asked by this rig's hand alone
        XT.now = lambda: XT.moment(clock["now"])
        ingest.live_tail = lambda size, scope, cal_=None, fetch=None: real_lt(size, scope, cal_, feed)
        rec = {"t": "T", "label": "T", "holder": True, "labels": [["T", tue, wed]], "life": [1, None], "first": 0, "last": 0, "splits": []}
        dq._load = lambda: {"dates": [tue], "by_t": {"T": rec}, "recs": [rec]}
        pack(wed, "16:31", wed)
        cs.refresh(FINEST, "T")
        cs.refresh(five, "T")                                            # the 5-minute file kept, Wednesday in it
        for size in (FINEST, five):
            got[size, "just asked"] = read(wed, "16:31", size)
        steps = [("16:56", None), ("16:56", None), ("17:36", None), ("17:40", "pack"), ("17:42", None), ("18:21", None), ("18:40", "pack"), ("18:40", None), ("18:45", None)]
        for n, (at, what) in enumerate(steps):
            if what == "pack":
                pack(wed, at, wed)
                if n == 6:
                    cs.bring_up(lambda *_: None)
            else:
                for size in ((FINEST, five) if n == 2 else (five, FINEST)):
                    got[size, n] = read(wed, at, size)
            reach.append((seen(FINEST), seen(five), clock["now"]))
        got["last"] = read(wed, "23:59", five)
        got["turn"] = [read(thu, "00:16", z)[0] for z in (five, FINEST)]
        before = (seen(FINEST), seen(five))
        got["both"] = [day for day, _r, _a in cs.tails_of(FINEST, "T")]
        got["thursday"] = [read(thu, "04:30", z)[0] for z in (five, FINEST)]
        n_turn = len(asks)
        pack(thu, "04:31", wed)
        got["whole"] = [read(thu, "04:31", z)[0] for z in (five, FINEST)]
        after = (seen(FINEST), seen(five))
        cs.bring_up(lambda *_: None)
        got["brought"] = [read(thu, "04:31", z)[0] for z in (five, FINEST)] + [[day for day, _r, _a in cs.tails_of(FINEST, "T")], len(asks) - n_turn]
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], XT.now, XT.frozen = real
        ingest.live_tail = real_lt
    day = [2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    want = {0: 4, 1: 4, 2: 5, 4: 5, 5: 6, 7: 6, 8: 6}
    chk("THE EVENING, AS IT FORMS: a name kept by the archive at 16:31 and read after, at the finest candles and at the kept 5-minute ones - each read holds every candle the feed had by then, once, whether the feed or the archive was asked last, and none is ever lost again",
        all(got[z, "just asked"] == (day[:3], 0) for z in (FINEST, five)) and all(got[z, n][0] == day[:v] for n, v in want.items() for z in (FINEST, five)), got)
    chk("...an answer stands for the feed's candle length whoever asked: a second read asks nothing, nor one within it of the archive's own ask; past it the feed is asked once, by whichever size read first",
        [sum(got[z, n][1] for z in (FINEST, five)) for n in (0, 1, 2, 4, 5, 7, 8)] == [1, 0, 1, 1, 1, 0, 1], got)
    chk("HOW FAR THE DAY IS SEEN never steps back through an evening of asks, is the same for both sizes, and never passes the asking moment less the feed's delay",
        [x[:2] for x in reach] == sorted(x[:2] for x in reach) and all(a == b <= now - arc.FEED_DELAY for a, b, now in reach) and reach[0][0] >= XT.et(wed, "16:16"), reach)
    chk("THE DAY'S TURN: at 00:16 the feed's reach is in Thursday, whose reply takes nothing of Wednesday - both read from the feed until the archive is asked, every candle of both once",
        got["last"][0] == day and got["turn"] == [day, day] and got["both"] == [wed, thu] and got["thursday"] == [day + [9.0]] * 2, got)
    end = int(XT.parts_ns(cal, wed)[3])
    chk("...Wednesday is seen whole by the archive's first ask past its end and the delay, at both sizes, and not by the feed's last before it; the refresh takes its tail down and the candles stand",
        max(before) < end and min(after) >= end and got["whole"] == [day + [9.0]] * 2 and got["brought"] == [day + [9.0]] * 2 + [[thu], 0], (before, after, end, got["whole"], got["brought"]))


def _taken_selftest(chk):
    """THE FEED IS ASKED FOR THE MOMENTS A READ TAKES THAT NO ANSWER HAS SEEN, on a hand archive and store over one Friday and the weekend after it, the feed a stand-in
    with a candle every minute it traded: the session's prices and every part of the day, each read through the one accessor and asked ahead for many names, each
    of them a name of its own so no read is another's answer; a name that last traded at 15:30; the archive's ask of the closed session at 16:31."""
    import scratch
    import paths as _p
    import candle_store as cs
    import ingest
    cal, MS = _cal(), 1_000_000
    td = Path(scratch.folder(prefix="orchard-taken-"))
    thu, fri, sat, mon = "2024-03-07", "2024-03-08", "2024-03-09", "2024-03-11"
    reads = {"S": (SESSION, False), "E": (EVERY_PART, False), "SA": (SESSION, True), "EA": (EVERY_PART, True), "Q": (SESSION, False)}   # name -> (the parts read, asked ahead)
    opens, ends = XT.et(fri, "04:00"), {nm: XT.et(fri, "15:31" if nm == "Q" else "20:00") for nm in reads}
    clock, asks, real_lt = {"now": 0}, [], ingest.live_tail

    def reply(nm, day):
        """The vendor's reply for `day` asked now: a candle of every minute ended by now less its delay."""
        now = clock["now"]
        bars = [{"t": t // MS, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 10.0, "vw": 1.0, "n": 1} for t in range(opens, min(ends[nm], now - arc.FEED_DELAY - FEED_LEN + 1), FEED_LEN)] if day == fri else []
        return {"size": cs.archive_size(FINEST), "scope": nm, "url": "rig", "asked": {"from": day, "to": day}, "asked_at": now / XT.NS, "got_at": now / XT.NS, "pages": [json.dumps({"results": bars}).encode()]}

    def feed(asz, scope):
        asks.append(scope)
        return reply(scope, cal.session_of(clock["now"] - arc.FEED_DELAY)[0])

    def asked(nm, to=None):
        """How many times the feed is asked by the name's read from Thursday to `to` (None: now), and whether the rule held against what the records said was seen before it."""
        parts, ahead = reads[nm]
        to, n = clock["now"] if to is None else to, len(asks)
        takes, day = taken_through(to, parts), XT.parts_at(cal, clock["now"] - arc.FEED_DELAY)
        k = None if day is None else int(XT.days_of(cal, np.array([day[0]], dtype=np.int64))[0])
        seen = NEVER if k is None else int(seen_of(store_records(nm, dq._load(), cal), FINEST, cal, k, k, None)[0])
        if ahead:
            live_ahead([nm], FINEST, int(XT.parts_ns(cal, thu)[0]), to, parts)
        else:
            rows(nm, FINEST, int(XT.parts_ns(cal, thu)[0]), to, parts)
        n = len(asks) - n
        lacks = day is not None and takes > max(int(day[0]), seen)
        agree.append((nm, XT.wall(clock["now"], True), n, lacks) if (n > 0 and not lacks) or n > 1 else None)
        return n
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], XT.now, XT.frozen)
    got, agree, sooner = {nm: [] for nm in reads}, [], []
    steps = [(fri, "08:00", 0), (fri, "09:40", 0), (fri, "09:46", 0), (fri, "12:00", 0), (fri, "12:00", 30), (fri, "12:02", 0), (fri, "16:14", 0), (fri, "16:16", 0), (fri, "16:20", 0), (fri, "16:31", 0),
             (fri, "16:35", 0), (fri, "18:00", 0), (sat, "00:10", 0), (sat, "12:00", 0), (mon, "00:20", 0)]
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        XT.frozen = lambda: False
        globals()["_held"] = lambda *a, **k: None                       # the archive is asked by this rig's hand alone
        XT.now = lambda: XT.moment(clock["now"])
        ingest.live_tail = lambda size, scope, cal_=None, fetch=None: real_lt(size, scope, cal_, feed)
        recs = {nm: {"t": nm, "label": nm, "holder": True, "labels": [[nm, thu, fri]], "life": [1, None], "first": 0, "last": 0, "splits": []} for nm in reads}
        dq._load = lambda: {"dates": [thu], "by_t": recs, "recs": list(recs.values())}
        clock["now"] = XT.et(fri, "02:00")
        for nm in reads:
            arc.add(reply(nm, thu))                                     # the archive holds Thursday, on which none of them traded
        for day, hhmm, ss in steps:
            clock["now"] = XT.et(day, hhmm, ss)
            if (day, hhmm) == (fri, "16:31"):
                for nm in reads:
                    arc.add(reply(nm, fri))
            if (day, hhmm) in ((fri, "12:02"), (fri, "18:00")):          # a stretch ending at 11:30, long seen, its last answer grown old
                sooner.append([asked(nm, XT.et(fri, "11:30")) for nm in reads])
            for nm in reads:
                got[nm].append(asked(nm))
        by_hand = [(taken_through(t, p), w) for t, p, w in ((None, SESSION, XT.et(fri, "16:00")), (None, EVERY_PART, XT.et(mon, "00:05")), (XT.et(fri, "11:30"), SESSION, XT.et(fri, "11:30")),
                                                             (XT.et(fri, "08:00"), SESSION, XT.et(thu, "16:00")), (XT.et(sat, "12:00"), EVERY_PART, XT.et(sat, "00:00")))]
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], XT.now, XT.frozen = real
        ingest.live_tail = real_lt
    session, every = [0, 0, 1, 1, 0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0], [1, 1, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1, 1, 0, 1]
    chk("THE LAST MOMENT A READ TAKES PRICES AT, by hand: at Monday 00:20 the session's end on Friday, or the feed's reach with every part shown; a read to 11:30, 11:30; the session's prices to Friday 08:00, Thursday's close; every part to Saturday noon, Friday's end",
        all(a == b for a, b in by_hand), [(XT.wall(a), XT.wall(b)) for a, b in by_hand])
    chk("A READ OF THE SESSION'S PRICES asks while the session's moments are unseen and never else: not before the open has reached the feed, once a candle length until the close is seen, then not again - before the archive's ask, after it, over the weekend, nor before Monday's session",
        got["S"] == session, dict(zip(["%s %s" % x[:2] for x in steps], zip(got["S"], session))))
    chk("...A READ OF EVERY PART OF THE DAY asks whenever the feed's reach has gone on: before the open, in the session, through the evening after the archive's ask, to the day's end and into Monday - never on a Saturday noon, nor within a candle length of an answer, the archive's among them",
        got["E"] == every, dict(zip(["%s %s" % x[:2] for x in steps], zip(got["E"], every))))
    chk("...asked ahead for many names, the same rule at every moment", got["SA"] == session and got["EA"] == every, (got["SA"], got["EA"]))
    chk("...a name that last traded at 15:30 is seen to there, and is asked until the archive's ask sees its session whole", got["Q"] == [0, 0, 1, 1, 0, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0], got["Q"])
    chk("A STRETCH ENDING BEFORE WHAT IS SEEN ASKS NOTHING, its answers grown old, in the session and in the evening", sooner == [[0] * len(reads)] * 2, sooner)
    chk("...and no read asked for a moment the records themselves said was seen, or asked twice", not any(agree), [a for a in agree if a])


@contextlib.contextmanager
def rig_short():
    """A NAME THE MACHINE HOLDS SHORT OF WHAT A READ WANTS, on a hand archive and store at Friday 11:00 of one week: its finest candles of Wednesday held, of
    Thursday never asked, of the session under way read at 10:00 and no further - the archive and the feed stand-ins that answer, each ask of them in `asks`.
    The whole market's candles are held through Thursday, as the world's are, and the name announced earnings on Wednesday.
    -> (the name, asks, [Wednesday, Thursday, Friday] as their days' moments)."""
    import scratch
    import paths as _p
    import candle_store as cs
    import ingest
    cal, MS, nm = _cal(), 1_000_000, "ZZHELD"
    td = Path(scratch.folder(prefix="orchard-short-"))
    wed, thu, fri = days = ["2024-03-06", "2024-03-07", "2024-03-08"]
    clock, asks, real_lt, real_sc = {"now": XT.et(fri, "10:00")}, [], ingest.live_tail, ingest.sync_candles

    def reply(day, scope):
        """The vendor's reply for `day` asked now: a candle of every minute of its first hours ended by now less the feed's delay."""
        op, now = XT.et(day, "09:30"), clock["now"]
        bars = [{"t": t // MS, "o": 1.0, "h": 1.5, "l": 0.5, "c": 1.0, "v": 10.0, "vw": 1.0, "n": 1} for t in range(op, min(op + 200 * FEED_LEN, now - arc.FEED_DELAY - FEED_LEN + 1), FEED_LEN)]
        return {"size": cs.archive_size(FINEST), "scope": scope, "url": "rig", "asked": {"from": day, "to": day}, "asked_at": now / XT.NS, "got_at": now / XT.NS, "pages": [json.dumps({"results": bars}).encode()]}

    def feed(asz, scope):
        asks.append("the feed")
        return reply(fri, scope)

    def archive(size, stretches, **_k):
        asks.append("the archive")
        for scope, a, b in stretches:
            for d in [d for d in days if a <= d <= b]:
                arc.add(reply(d, scope))
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, dq._load_full, XT.now, XT.frozen)
    try:
        _p.ARCHIVE, _p.DERIVED = ingest.ARCHIVE, ingest.DERIVED = td / "archive", td / "derived"   # the ingest's own names of them too: read at its import
        XT.frozen = lambda: False
        XT.now = lambda: XT.moment(clock["now"])
        ingest.live_tail = lambda size, scope, cal_=None, fetch=None: real_lt(size, scope, cal_, feed)
        ingest.sync_candles = archive
        since = "2023-11-01"                                         # far enough back for a tree
        held = XT.slots(cal, int(XT.parts_ns(cal, since)[0]), int(XT.parts_ns(cal, thu)[3]), dq.SIZE, EVERY_PART)      # the slots the world holds: through Thursday's
        dates = [XT.wall(int(p[0]))[:10] for p in held]
        rec = {"t": nm, "label": nm, "holder": True, "labels": [[nm, since, fri]], "life": [1, None], "first": 0, "last": len(held) - 1, "splits": [], "split_moments": [],
               "stretches": [[nm, int(held[0][0]), int(XT.parts_ns(cal, fri)[3])]], "sp": [[int(held[0][0]), int(XT.parts_ns(cal, fri)[3])]], "earn": [XT.et(wed, "09:30")], "row": 0}
        bench = dict(rec, t="SPY", label="SPY", labels=[["SPY", since, fri]], stretches=[["SPY"] + rec["stretches"][0][1:]], sp=[], earn=[], row=1)     # the name every gain is held against
        mx = {"size": dq.SIZE, "row": {nm: 0, "SPY": 1}, "starts": np.array([p[0] for p in held], dtype=np.int64), "ends": np.array([p[1] for p in held], dtype=np.int64), "cut": False,
              "cube": np.array([[[1.0, 1.5, 0.5, 1.0 + 0.1 * ((k * (row + 3)) % 7), 2000.0, 1.0, 200.0] for k in range(len(held))] for row in range(2)])}
        dq._load = lambda: {"mtime": 0.0, "dates": dates, "ends": mx["ends"], "by_t": {nm: rec, "SPY": bench}, "recs": [rec, bench], "matrix": mx}
        dq._load_full = dq._load                                     # one world, whichever way it is read
        arc.add(reply(wed, nm))
        for d in dates:
            day = [{"T": nm, "t": XT.parts_ns(cal, d)[2] // MS, "o": 1.0, "h": 1.5, "l": 0.5, "c": 1.0, "v": 2000.0, "vw": 1.0, "n": 200}]
            arc.add(dict(reply(d, pf.MARKET), size=cs.archive_size(dq.SIZE), pages=[json.dumps({"results": day}).encode()]))
        cs.refresh_market(dq.SIZE)
        ingest.live_tail(FINEST, nm, cal)
        del asks[:]
        clock["now"] = XT.et(fri, "11:00")
        yield nm, asks, [int(XT.parts_ns(cal, d)[0]) for d in days]
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load, dq._load_full, XT.now, XT.frozen = real
        ingest.ARCHIVE, ingest.DERIVED = real[:2]
        ingest.live_tail, ingest.sync_candles = real_lt, real_sc


def _not_asked_selftest(chk):
    """A READ THAT MAY NOT ASK FOR WHAT IS NOT HELD (asking), on a name held short (rig_short): what it is served, what it says, where it stops - and the
    same reads free to ask, which ask: the rig sees an ask where there is one."""
    import candle_store as cs
    with rig_short() as (nm, asks, days):
        day_of = lambda got: sorted({XT.days_of(_cal(), got["start"]).tolist()[i] for i in range(len(got["start"]))})
        with asking.within(False):
            with unread_noted(in_part=True) as un:
                part = rows(nm, FINEST, days[0], XT.now_ns(), SESSION)
            said = [u["said"] for u in un.said()]
            stopped = {}
            for what, read in (("a read that says nothing", contextlib.nullcontext), ("a read that says only what is under way", unread_noted)):
                try:
                    with read():
                        rows(nm, FINEST, days[0], XT.now_ns(), SESSION)
                    stopped[what] = None
                except asking.NotRead as ex:
                    stopped[what] = str(ex)
            with unread_noted() as un2:
                under = rows(nm, FINEST, days[2], XT.now_ns(), SESSION)
            live_ahead([nm], FINEST, days[0], XT.now_ns(), SESSION)
            wanted = dict(cs.WANTED_FILES)
            cs.want_file("a size", "a name")
            wanted = cs.WANTED_FILES == wanted
        none = list(asks)
        whole = rows(nm, FINEST, days[0], XT.now_ns(), SESSION)
        free = list(asks)
    ks = [int(XT.days_of(_cal(), np.array([d], dtype=np.int64))[0]) for d in days]
    to = XT.wall(int(under["end"].max()))[11:] if len(under["end"]) else None
    chk("A READ THAT MAY NOT ASK ASKS NOTHING: no session of the archive, no session under way of the feed, for one name or ahead for many, no file of the refresh - and the same read free to ask asks both", none == [] and wanted
        and sorted(set(free)) == ["the archive", "the feed"], (none, wanted, free))
    chk("...IT IS SERVED WHAT IS HELD: Wednesday and Friday to where it was read, Thursday absent; the read free to ask has all three and Friday further", day_of(part) == [ks[0], ks[2]] and day_of(whole) == ks
        and int(whole["end"].max()) > int(part["end"].max()), (day_of(part), day_of(whole)))
    chk("...AND SAYS WHAT IT LACKS, each in one sentence: the day never read, the session under way and how far it is shown", said == [
        "%s's %s candles of 2024-03-07 are not shown: %s" % (nm, XT.words(FINEST), asking.NOT_YET), "%s's %s candles of 2024-03-08 are shown only through %s: %s" % (nm, XT.words(FINEST), to, asking.NOT_YET)], said)
    chk("...A READ THAT CANNOT SAY IT STOPS, in the same words: a making from candles that are not all there would be kept as if they were", set(stopped.values()) == {"%s's %s candles of 2024-03-07: %s" % (nm, XT.words(FINEST), asking.NOT_YET)}, stopped)


def _walk_selftest(chk):
    """ONE WALK OF A NAME'S RECORDS, whoever asks (walk), on records kept in memory over a week - the trading days' own candles, those of a part of a day and the finest, each told which days it
    holds: what every record is asked for and what it serves is the same for the read (cover), its reading (_held_reading) and the look (_to_ask), at every end."""
    cal, week = _cal(), ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07"]
    ks = [cal.index(d) for d in week]
    P = [XT.parts_ns(cal, d) for d in week]
    DAY, part = dq.SIZE, XT.size_named(4, "hour")
    asked = []

    class Told(Rows):
        """Kept candles, and the days it holds without one (the series did not trade); whoever asks for the days left to it is noted."""
        def __init__(self, place, size, rows_, quiet=(), tail_=None):
            super().__init__(size, Rows.of(size, rows_, cal).cols, cal)
            self.place, self.quiet, self.tail_ = place, set(quiet), tail_ or {}

        def tail_reach(self, k, at=None):
            return self.tail_.get(k)

        def holds(self, k0, k1, want=None, at=None):
            asked.append((self.place, tuple(sorted(want))))
            return super().holds(k0, k1) | {k for k in self.quiet if k0 <= k <= k1}

        def asks(self, rest, takes):
            return set(rest), 1

        def reading(self, k0, k1, at=None):
            return np.full(k1 - k0 + 1, self.place, dtype=np.int64)

        def read_reading(self, k0, k1, at=None):
            return self.read(k0, k1, at), self.reading(k0, k1, at)
    price = lambda t: {"t": t, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 1.0, "vw": 1.0, "n": 1}
    slots_ = lambda size, ps: [price(s_) for p in ps for s_, _e in XT.slots(cal, p[1], p[2], size, SESSION)]
    days_, parts_, fine_ = [price(p[0]) for p in P[:3]], slots_(part, P[1:3]), slots_(FINEST, P[:3])   # the last day of the week: held by the day's record with no candle
    noon, slot = XT.et(week[2], "12:00"), XT.slots(cal, P[2][1], P[2][2], part, SESSION)[0][1]
    ends = {"the day's end": P[2][3], "inside the day": noon, "a candle's end of the day's part": slot, "before the day's first candle": XT.et(week[2], "08:00"), "after its last": XT.et(week[2], "17:00"),
            "inside a day without a candle": XT.et(week[3], "12:00"), "open": None}
    took, same = {}, {}
    for what, t1 in ends.items():
        for size in (DAY, part):
            k1 = ks[3] if t1 is None else int(XT.days_of(cal, [t1 - 1])[0])
            n, got, by = k1 - ks[0] + 1, [], []
            for who in ("cover", "reading", "look"):
                recs = [Told(1, DAY, days_, [ks[3]]), Told(2, part, parts_), Told(3, FINEST, fine_)]
                ids = np.full(n, NOTHING_READ, dtype=np.int64)
                del asked[:]
                if who == "cover":
                    cv = cover(recs, size, cal, ks[0], k1, NEVER, t1, ids)
                    plain = cover(recs, size, cal, ks[0], k1, NEVER, t1)
                    first = asked[:len(asked) // 2]
                    got.append(first if first == asked[len(first):] and read_id(cv.cols, cv.seen) == read_id(plain.cols, plain.seen) else None)
                elif who == "reading":
                    _held_reading(recs, size, cal, ks[0], k1, t1, ids)
                    got.append(list(asked))
                else:
                    _to_ask(recs, size, cal, ks[0], k1, NEVER, t1)
                    got.append(list(asked))
                by.append(ids.tolist())
            took[what, size], same[what, size] = by[0], got[0] is not None and got[0] == got[1] == got[2] and by[0] == by[1]
            if t1 is None:
                for whole_ in (lambda: seen_of(recs, size, cal, ks[0], k1, NEVER), lambda: uncovered(recs, size, cal, ks[0], k1, NEVER)):
                    del asked[:]
                    whole_()
                    same[what, size] = same[what, size] and asked == got[0]
    want = {("the day's end", DAY): [1, 1, 1], ("inside the day", DAY): [1, 1, 3], ("a candle's end of the day's part", DAY): [1, 1, 3], ("before the day's first candle", DAY): [1, 1, 3], ("after its last", DAY): [1, 1, 2],
            ("inside a day without a candle", DAY): [1, 1, 1, 1], ("open", DAY): [1, 1, 1, 1], ("the day's end", part): [3, 2, 2], ("inside the day", part): [3, 2, 3], ("a candle's end of the day's part", part): [3, 2, 3],
            ("before the day's first candle", part): [3, 2, 3], ("after its last", part): [3, 2, 2], ("inside a day without a candle", part): [3, 2, 2, 0], ("open", part): [3, 2, 2, 0]}
    chk("EACH DAY FROM THE LARGEST RECORD THAT HOLDS IT, BUT ONE WHOSE CANDLE ENDS AFTER THE STRETCH'S END, which leaves the day to the next - by hand, at every end and two sizes; a day it holds without a candle is its to serve, wherever the end falls in it",
        took == want, {k: (v, want.get(k)) for k, v in took.items() if v != want.get(k)})
    chk("...ONE WALK: the read, its reading and the look ask every record for the same days, and the reading names the record the read was served by; with no end, how far each day is seen and what no record holds ask the same too",
        all(same.values()), [k for k, v in same.items() if not v])
    reach, under = XT.et(week[3], "12:00"), {}
    for t1 in (reach - 3_600 * XT.NS, reach, reach + 3_600 * XT.NS):
        whole = Told(1, DAY, days_ + [price(P[3][0])], tail_={ks[3]: reach})     # Thursday under way: its candle as the feed reported it at noon, its end ahead
        both, ids = [whole, Told(3, FINEST, fine_ + slots_(FINEST, P[3:]))], np.full(4, NOTHING_READ, dtype=np.int64)
        cover(both, DAY, cal, ks[0], ks[3], NEVER, t1, ids)
        alone = cover([whole], DAY, cal, ks[0], ks[3], NEVER, t1).cols["start"]
        under[t1 - reach] = int(ids[3]), int(alone[-1]) == P[3][0]
    chk("...BUT THE FEED'S CANDLE UNDER WAY, whose end is ahead of every moment: it serves a stretch that ends at its reach or after, and one that ends before it is left to the minutes - or, no smaller record there, to nothing",
        list(under.values()) == [(3, False), (1, True), (1, True)], under)


def _turn_selftest(chk):
    """WHAT A READING IS KEPT UNDER HOLDS THE DAY UNDER WAY (_words): on a hand store, a name whose Wednesday is held by the feed's reply alone, asked again with nothing written."""
    import scratch
    import paths as _p
    import candle_store as cs
    cal, MS = _cal(), 1_000_000
    td = Path(scratch.folder(prefix="orchard-turn-"))
    tue, wed, thu = "2024-03-05", "2024-03-06", "2024-03-07"
    clock = {"now": 0}
    bar = lambda day, hhmm: {"t": XT.et(day, hhmm) // MS, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 1.0, "vw": 1.0, "n": 1}
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen)
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        XT.frozen, XT.now = (lambda: False), (lambda: XT.moment(clock["now"]))
        rec = {"t": "T", "label": "T", "holder": True, "labels": [["T", tue, thu]], "life": [1, None], "first": 0, "last": 0, "splits": []}
        ds = {"dates": [tue], "by_t": {"T": rec}, "recs": [rec]}
        dq._load = lambda: ds
        clock["now"] = at = XT.et(wed, "01:00")
        arc.add({"size": cs.archive_size(FINEST), "scope": "T", "url": "rig", "asked": {"from": tue, "to": tue}, "asked_at": at / XT.NS, "got_at": at / XT.NS, "pages": [json.dumps({"results": [bar(tue, "10:00")]}).encode()]})
        cs.refresh(FINEST, "T")
        clock["now"] = at = XT.et(wed, "18:00")
        cs.tail(FINEST, "T", wed, int(XT.parts_ns(cal, wed)[0]), cs.encode([bar(wed, "10:00")], FINEST, "rig", cal), at - arc.FEED_DELAY, at)
        cs.rig_aged(td)                                                # written long enough ago for the folder's word to be each file's own
        t0, t1 = int(XT.parts_ns(cal, tue)[0]), XT.et(wed, "17:00")
        k0, _firsts, was = reading("T", FINEST, t0, t1, ds)
        moved = lambda: reading_moved("T", FINEST, t0, t1, ds, lambda k, n: was[k - k0:k - k0 + n], cs.Look())
        files = lambda: [cs.version(FINEST, "T", t0, t1, look=cs.Look())]
        said, stood = [moved(), moved()], files()
        clock["now"] = XT.et(thu, "04:30")
        said.append(moved())
        now = reading("T", FINEST, t0, t1, ds)[2]
        stood = stood == files()
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen = real
    chk("THE CLOCK MOVES WHAT A NAME'S RECORDS ANSWER, WITH NO FILE WRITTEN: Wednesday held by the feed's reply alone is answered while it is under way, and by nothing once the feed's reach lies in Thursday - a keeper told nothing moved on Wednesday "
        "is told Wednesday on Thursday", was.tolist()[1] != NOTHING_READ and now.tolist()[1] == NOTHING_READ and stood and said == [None, None, int(XT.parts_ns(cal, wed)[0])], (was.tolist(), now.tolist(), stood, said))


def _keys_selftest(chk):
    """WHAT A PASS'S LOOK KEEPS IS KEPT UNDER ALL IT DEPENDS ON (_found), on a hand store: Wednesday under way, the market's one reply of it taken twice and a name's own minutes read from the feed; the vendor a stand-in."""
    import scratch
    import paths as _p
    import candle_store as cs
    import ingest
    cal, MS = _cal(), 1_000_000
    td = Path(scratch.folder(prefix="orchard-keys-"))
    mon, tue, wed, thu = "2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07"
    clock, asks = {"now": 0}, []
    bar = lambda t, c, **k: dict({"t": t // MS, "o": 1.0, "h": 9.0, "l": 1.0, "c": c, "v": 1.0, "vw": 1.0, "n": 1}, **k)
    said = lambda size, scope, day, bars, since=None: {"size": cs.archive_size(size), "scope": scope, "url": "rig", "asked": {"from": since or day, "to": day}, "asked_at": clock["now"] / XT.NS, "got_at": clock["now"] / XT.NS, "pages": [json.dumps({"results": bars}).encode()]}
    first = {d: int(XT.parts_ns(cal, d)[0]) for d in (tue, wed, thu)}

    def feed(size, scope, cal_=None, fetch=None):
        """The name's minutes of Wednesday as the feed has them now: one at 10:00, one at 12:00."""
        asks.append(("the feed", scope))
        reach = clock["now"] - arc.FEED_DELAY
        cs.tail(size, scope, wed, first[wed], cs.encode([bar(t, c) for t, c in ((XT.et(wed, "10:00"), 1.0), (XT.et(wed, "12:00"), 5.0)) if t < reach], size, "rig", cal), reach, clock["now"])
    real = (_p.ARCHIVE, _p.DERIVED, ingest.ARCHIVE, ingest.DERIVED, dq._load, XT.now, XT.frozen, ingest.live_tail, ingest.sync_candles)
    try:
        _p.ARCHIVE, _p.DERIVED = ingest.ARCHIVE, ingest.DERIVED = td / "archive", td / "derived"
        XT.frozen, XT.now = (lambda: False), (lambda: XT.moment(clock["now"]))
        ingest.live_tail, ingest.sync_candles = feed, lambda *a, **k: asks.append(("the archive", a))
        recs = {nm: {"t": nm, "label": nm, "holder": True, "labels": [[nm, mon, thu]], "life": [1, None], "first": 0, "last": 0, "splits": []} for nm in ("T", "U")}
        ds = {"dates": [tue], "by_t": recs, "recs": list(recs.values())}
        dq._load = lambda: ds
        clock["now"] = XT.et(tue, "18:00")
        arc.add(said(FINEST, "T", tue, [bar(XT.et(tue, "10:00"), 1.0)]))
        clock["now"] = XT.et(tue, "20:00")
        arc.add(said(FINEST, "U", tue, [bar(XT.et(d, "10:00"), 1.0) for d in (mon, tue)], mon))
        clock["now"] = XT.et(wed, "01:00")
        arc.add(said(dq.SIZE, pf.MARKET, tue, [bar(int(XT.parts_ns(cal, tue)[2]), 1.0, T="T")]))
        cs.refresh_market(dq.SIZE)
        for nm in recs:
            cs.refresh(FINEST, nm)
        k0, k1 = cal.index(mon), cal.index(tue)
        word = lambda nm, size: next((sorted(x - k0 for x in q.holds(k0, k1)), int(q.seen(k1, k1, {k1})[0])) for q in store_records(nm, ds, cal, size=size) if q.size == size)
        records = [("T", dq.SIZE), ("T", FINEST), ("U", FINEST)]
        by_record = [word(*x) for x in records]
        kept = [XT.size_named(n, "minute") for n in (15, 30)]
        of_size = lambda: [[q.size for q in store_records("T", ds, cal, size=z)] for z in kept]
        each = of_size()
        with Pass().reads():
            together, both = [word(*x) for x in records], of_size()
        for hhmm, c in (("11:00", 2.0), ("12:00", 3.0)):
            clock["now"] = XT.et(wed, hhmm)
            ingest.live_market(dq.SIZE, cal, lambda _size, _scope: said(dq.SIZE, pf.MARKET, wed, [bar(clock["now"], c, T="T")]))
        feed(FINEST, "T")
        asks.clear()
        early, late = (XT.et(wed, h) - arc.FEED_DELAY for h in ("11:00", "12:00"))
        as_of = lambda t: read_reading("T", dq.SIZE, first[tue], t, EVERY_PART, ds)[0]["c"].tolist()
        alone = as_of(late), as_of(early)
        with Pass().reads():
            one = as_of(late), as_of(early)
        with Pass().reads():
            other = as_of(early), as_of(late)
        of_replies, by_moment = list(asks), (one, other)
        asks.clear()
        whole = lambda nm="T": rows(nm, FINEST, first[wed], first[thu], EVERY_PART, world=ds)["c"].tolist()
        with Pass().reads():
            names = whole("T"), whole("U")
        by_name = list(asks)
        asks.clear()
        with Pass().reads():
            before, quiet = whole(), list(asks)
            clock["now"] = XT.et(wed, "12:30")
            after = whole()
    finally:
        _p.ARCHIVE, _p.DERIVED, ingest.ARCHIVE, ingest.DERIVED, dq._load, XT.now, XT.frozen, ingest.live_tail, ingest.sync_candles = real
    chk("A PASS KEEPS WHAT A RECORD HOLDS, AND THE MOMENT EACH SESSION WAS ASKED, BY THE RECORD: a name's 1-day candle and its minutes, and another name's minutes, each asked at a moment of its own and one of them for a day more - read in one pass, each says what it says alone",
        together == by_record == [([1], XT.et(wed, "01:00") - arc.FEED_DELAY), ([1], XT.et(tue, "18:00") - arc.FEED_DELAY), ([0, 1], XT.et(tue, "20:00") - arc.FEED_DELAY)], (by_record, together))
    chk("...and a name's records by the size asked: two sizes no file is kept of yet, asked in one pass - each has its own record among them", both == each == [[dq.SIZE, z, FINEST] for z in kept], (each, both))
    chk("A PASS KEEPS THE FEED'S WORD BY THE MOMENT IT IS OF: Wednesday under way read to the reach of each of the market's two replies of it, in one pass and in either order - each read has its own reply's candle, as a read alone, and nothing is asked",
        alone == ([1.0, 3.0], [1.0, 2.0]) and one == alone and other == alone[::-1] and of_replies == [], (alone, by_moment, of_replies))
    chk("A PASS KEEPS WHETHER THE FEED IS TO BE ASKED BY THE NAME: one answered a moment ago and one never asked, read in one pass - the second alone is asked, and its candle read", names == ([1.0], [1.0]) and by_name == [("the feed", "U")], (names, by_name))
    chk("A PASS KEEPS WHETHER THE FEED IS TO BE ASKED BY THE LAST MOMENT A READ TAKES: a stretch to Wednesday's end, the feed answered a moment ago - nothing asked; the clock moves on within the pass, and the same stretch takes later moments - asked once, its new candle read",
        (before, quiet) == ([1.0], []) and after == [1.0, 5.0] and asks == [("the feed", "T")], (before, quiet, after, asks))


def _ahead_selftest(chk):
    """WHAT A READ OF MANY NAMES WILL ASK IS ASKED AHEAD, on a hand archive, store and world: Friday filed in the whole market's pack at 16:31 while the world
    is laid through Thursday, so a 1-day candle as it stands at the data's reach falls to each name's minutes. The archive and the feed are stand-ins that count
    every ask and by whom it was made: the ahead pass (its own threads) or the read itself (this one)."""
    import collections
    import io
    import scratch
    import paths as _p
    import candle_store as cs
    import ingest
    import world as W
    cal, MS, thu, fri, mon = _cal(), 1_000_000, "2024-03-07", "2024-03-08", "2024-03-11"
    names = ["N%02d" % i for i in range(24)]
    day_end = {d: int(XT.parts_ns(cal, d)[3]) for d in (thu, fri)}
    friday, sat_noon, four = XT.et(fri, "00:00"), XT.et("2024-03-09", "12:00"), XT.size_named(4, "hour")
    Seen = collections.namedtuple("Seen", "ahead itself width got said looked spans wrote glanced twice stood")

    def run(hhmm, parts, ahead, fails=(), laid=thu, again=None, at=None, size=dq.SIZE, since=friday, to=None, flow=False, born=thu, filed=True, told=False, replied=False):
        """Friday filed at `hhmm` and read then, or at the later moment `at`, nothing asked in between: every name's candles of `size` from `since` to `to` (None: what
        the market's data reaches, known_by) read as a matrix reads them - asked ahead first, or not - the asks of `fails` refused; `again`: read a second time at that
        moment, nothing asked ahead, the asks answered; `born`: each name's first trading day, no minute held of one before Thursday; `filed` False: of Thursday the
        machine holds the world's candle alone; `told`: the ahead pass asked itself and the names read in the same pass (Pass), not by a matrix's read; `replied`: Friday is under way, the market's one reply of it taken at `hhmm`. -> what was asked ahead and by the
        reads, the most asks at once, the candles, the failures said, the store's rows the ahead pass read, the archive's sessions asked, what the ahead pass left in its asker's record, the records whose session under way it looked at, and the most often one fact of a name's files was looked for by the pass and its reads together, and whether its reads stood on the look the asks left them."""
        td = Path(scratch.folder(prefix="orchard-ahead-"))
        clock, by, lock = {"now": XT.et(thu, "23:00"), "ok": False}, {"ahead": [], "itself": []}, threading.Lock()
        busy, here, looked, spans, wrote, glanced, glanced_, facts, stood, real_read, real_tails, real_sd = [0, 0], threading.current_thread(), [], set(), [], [], [], collections.Counter(), [None], cs.read, cs.tails_of, globals()["_scope_days"]

        def reply(nm, day, size=FINEST, last=None):
            """The vendor's reply asked now: the name's minutes of the trading days `day` to `last` ended by now less its delay (one an hour before Thursday), or the market's one candle of `day`."""
            i, now, res = names.index(nm) if nm in names else 0, clock["now"], []
            bar = lambda t, j: {"t": t // MS, "o": 10.0 + i, "h": 11.0 + i + j / 1000, "l": 9.0 + i, "c": 10.0 + i + j / 1000, "v": 10.0 + i, "vw": 10.0 + i, "n": 1 + i}
            for d in [d for d in cal.dates[cal.index(day):] if d <= (last or day)]:
                a, step = XT.et(d, "09:30"), FEED_LEN if d >= thu else 60 * FEED_LEN
                mins = range(a, min(a + 600 * FEED_LEN, now - arc.FEED_DELAY - FEED_LEN + 1), step)
                res += [bar(t, j) for j, t in enumerate(mins)] if size == FINEST else [dict(bar(int(XT.parts_ns(cal, d)[2]), len(mins) - 1), T=x) for x in names]
            return {"size": cs.archive_size(size), "scope": nm, "url": "rig", "asked": {"from": day, "to": last or day}, "asked_at": now / XT.NS, "got_at": now / XT.NS, "pages": [json.dumps({"results": res}).encode()]}

        def asked(who, nm, answer, n=1):
            with lock:
                by["itself" if threading.current_thread() is here else "ahead"].append((who, nm))
                busy[0] += n
                busy[1] = max(busy)
            time.sleep(0.01)
            with lock:
                busy[0] -= n
            if nm in fails and not clock["ok"]:
                raise RuntimeError("429 (rigged)")
            return answer()

        def archive(size, stretches, **_k):
            for nm, a, b in stretches:
                spans.add((a, b))
                try:
                    arc.add(asked("the archive", nm, lambda: reply(nm, a, FINEST, b), len(ingest.candle_work(size, [(nm, a, b)], kinds=("missing",)))))
                except RuntimeError:
                    pass                                                     # as ingest.sync_candles: a failed ask keeps nothing and is its report's
        real = (_p.ARCHIVE, _p.DERIVED, dq._load, dq._load_full, XT.now, XT.frozen, ingest.ARCHIVE, ingest.DERIVED, ingest.live_tail, ingest.sync_candles)
        try:
            _p.ARCHIVE, _p.DERIVED = ingest.ARCHIVE, ingest.DERIVED = td / "archive", td / "derived"
            XT.frozen = lambda: False
            XT.now = lambda: XT.moment(clock["now"])
            ingest.live_tail = lambda size, scope, cal_=None, fetch=None: real[8](size, scope, cal_, lambda asz, sc: asked("the feed", sc, lambda: reply(sc, cal.session_of(clock["now"] - arc.FEED_DELAY)[0])))
            ingest.sync_candles = archive
            slots = XT.slots(cal, int(XT.parts_ns(cal, thu)[0]), day_end[laid], dq.SIZE, EVERY_PART)
            recs = {nm: {"t": nm, "label": nm, "holder": True, "labels": [[nm, born, mon]], "life": [1, None], "first": 0, "last": len(slots) - 1, "splits": [], "split_moments": [], "row": i} for i, nm in enumerate(names)}
            mx = {"size": dq.SIZE, "row": {nm: i for i, nm in enumerate(names)}, "starts": np.array([p[0] for p in slots], dtype=np.int64), "ends": np.array([p[1] for p in slots], dtype=np.int64), "cut": False,
                  "cube": np.ones((len(names), len(slots), 7))}
            world = {"mtime": 0.0, "dates": [thu, fri][:len(slots)], "ends": mx["ends"], "by_t": recs, "recs": list(recs.values()), "matrix": mx}
            dq._load = dq._load_full = lambda: world
            clock["now"] = day_end[thu] + XT.NS * 3_600
            arc.add(reply("ANOTHER", thu))                                   # minutes are a size the store keeps, whoever of the names has any
            if filed:
                for nm in names:
                    arc.add(reply(nm, thu))
                arc.add(reply(pf.MARKET, thu, dq.SIZE))
            clock["now"] = XT.et(fri, hhmm)
            if hhmm > "16:31":                                               # the session's minutes asked of the archive once it had settled, and not since
                clock["now"] = XT.et(fri, "16:31")
                for nm in names:
                    arc.add(reply(nm, fri))
                clock["now"] = XT.et(fri, hhmm)
            if replied:
                ingest.live_market(dq.SIZE, cal, lambda size, scope: reply(pf.MARKET, fri, dq.SIZE))
            else:
                arc.add(reply(pf.MARKET, fri, dq.SIZE))                      # Friday filed, and no reply of it stands any more
            cs.refresh_market(dq.SIZE)
            if at is not None:
                clock["now"] = at

            def read(ahead_):
                end, got = known_by(XT.now_ns())[0] if to is None else to, {}
                out, real_days = io.StringIO(), globals()["_scope_days"]
                with contextlib.redirect_stdout(out):
                    if ahead_:
                        cs.read = lambda z, scope, *a, **k: looked.append(scope) or real_read(z, scope, *a, **k)
                        cs.tails_of = lambda z, scope, *a, **k: glanced.append(scope) or facts.update([("the feed's", z, scope, tuple(k.items()))]) or real_tails(z, scope, *a, **k)
                        globals()["_scope_days"] = lambda z, scope, c: facts.update([("the archive's", z, scope)]) or real_days(z, scope, c)
                        on = XT.slots(cal, since, end, size, parts)
                        with answered.recording() as rec:
                            if told:
                                one = Pass()
                                with one.reads():
                                    live_ahead(names, size, since, end, parts, flow)
                                left = one.look
                            else:
                                W._NameReads(world, None, names, size, since, end, parts, np.array([x[0] for x in on], dtype=np.int64), np.array([x[1] for x in on], dtype=np.int64), flow)   # a matrix's read, as it begins: the ahead pass told the read it goes before
                        wrote[:] = rec.snapshot()
                        cs.read = real_read
                        glanced_[:] = glanced
                    with unread_noted() as un, one.reads() if told and ahead_ else contextlib.nullcontext():   # `told`: the names read in the same pass
                        for nm in names:
                            got[nm] = rows(nm, size, since, end, parts, flow=flow)
                    cs.tails_of, globals()["_scope_days"] = real_tails, real_days
                    stood[0] = one.look is left if told and ahead_ else None
                return got, [(u["names"], u["words"]) for u in un.said()]
            got, said = read(ahead)
            first = Seen(list(by["ahead"]), list(by["itself"]), busy[1], got, said, list(looked), sorted(spans), list(wrote), list(glanced_), max(facts.values(), default=0), stood[0])
            if again is None:
                return first
            by["ahead"].clear()
            by["itself"].clear()
            clock.update(now=again, ok=True)
            got, said = read(False)
            return first, Seen(list(by["ahead"]), list(by["itself"]), busy[1], got, said, list(looked), sorted(spans), list(wrote), list(glanced_), max(facts.values(), default=0), stood[0])
        finally:
            cs.read, cs.tails_of, globals()["_scope_days"] = real_read, real_tails, real_sd
            (_p.ARCHIVE, _p.DERIVED, dq._load, dq._load_full, XT.now, XT.frozen, ingest.ARCHIVE, ingest.DERIVED, ingest.live_tail, ingest.sync_candles) = real

    def same(A, B, but=()):
        return all(len(A[nm]["start"]) and A[nm].keys() == B[nm].keys() and all(np.array_equal(A[nm][f], B[nm][f], equal_nan=A[nm][f].dtype.kind == "f") for f in A[nm] if f not in but) for nm in names)
    once = lambda r, who: sorted(r.ahead) == [(who, nm) for nm in names] and r.itself == [] and 4 <= r.width <= 16
    for what, who, how in (("each name's candle falling to its minutes at 16:31", "the archive", dict(hhmm="16:31", parts=SESSION)),
                           ("...at 18:00, its minutes held through the close", "the feed", dict(hhmm="18:00", parts=EVERY_PART)),
                           ("the minutes never asked, read on Saturday, when the feed's reach lies in no trading day", "the archive", dict(hhmm="16:31", parts=SESSION, at=sat_noon)),
                           ("...read on Monday before the open, when it lies in another", "the archive", dict(hhmm="16:31", parts=SESSION, at=XT.et(mon, "08:00"))),
                           ("read as it stood at 16:16 once the world holds the day whole", "the archive", dict(hhmm="16:31", parts=SESSION, at=sat_noon, laid=fri)),
                           ("4-hour candles the world holds none of, read from a month of three before what it holds", "the archive", dict(hhmm="16:31", parts=SESSION, at=sat_noon, size=four, since=XT.et("2024-01-16", "00:00"), born="2024-01-16")),
                           ("the money flow of a day whose candle the machine holds", "the archive", dict(hhmm="16:31", parts=SESSION, at=sat_noon, to=day_end[fri], flow=True))):
        with_, (without, twice) = run(ahead=True, **how), run(ahead=False, again=how.get("at") or XT.et(fri, how["hhmm"]), **how)
        chk("WHAT A READ WILL ASK IS ASKED AHEAD, AT ONCE: Friday filed, %s - %s is asked once a name by the ahead pass, several at once and never more than its width, and by no read" % (what, who),
            once(with_, who), (with_.ahead[:3], len(with_.ahead), with_.itself[:3], with_.width))
        chk("...THE SAME ASKS, THE SAME CANDLES as with no ahead pass: there each read asks its own in turn, one name at a time; every column of every name equal, how far each is seen that of the same read made again (a read that asks says it of what it read first)",
            sorted(without.itself) == sorted(with_.ahead) and without.ahead == [] and without.width <= 3 and same(with_.got, without.got, ("seen",)) and same(with_.got, twice.got) and twice.itself == [] and with_.said == without.said == [], (len(without.itself), without.width, with_.said))
    late = run("16:31", SESSION, True, at=XT.et(mon, "10:30"), size=four, since=XT.et(mon, "00:00"), to=XT.et(mon, "10:15"))
    chk("NOTHING IS ASKED FOR WHAT THE READ DOES NOT TAKE: Monday's 4-hour candle read, the world laid through Thursday - Monday's feed is asked ahead, Friday's minutes by nobody",
        once(late, "the feed"), (late.ahead[:3], len(late.ahead), late.itself[:3]))
    whole = run("16:31", SESSION, True, at=sat_noon, to=day_end[fri])
    chk("A NAME THAT WILL ASK NOTHING COSTS THE LOOK ALONE: Friday's candle held whole and its minutes never asked - nothing asked, and no record read by the ahead pass",
        whole.ahead == whole.itself == whole.looked == [], (whole.ahead[:3], whole.itself[:3], len(whole.looked)))
    live_ = run("12:00", SESSION, True, replied=True)
    chk("...and a candle the market's one reply answers is not looked for in any record: Friday under way at 12:00, every name's candle the reply's - nothing asked, and no record of a name looked at by the ahead pass",
        live_.ahead == live_.itself == live_.looked == live_.glanced == [] and late.glanced and all(len(live_.got[nm]["start"]) == 1 for nm in names), (live_.ahead[:3], live_.itself[:3], len(live_.looked), len(live_.glanced), len(late.glanced)))
    past = run("16:31", SESSION, True, since=XT.et(thu, "00:00"), to=XT.et(fri, "16:16"), filed=False)
    chk("...and of a stretch the world holds the beginning of, what comes after alone is asked: Thursday's candle the world's, the archive without it - Friday asked, never Thursday",
        once(past, "the archive") and past.spans == [(fri, fri)], (past.spans, len(past.ahead), past.itself[:3]))
    cut_ = run("16:31", SESSION, True)
    chk("...A LOOK IS NO ANSWER: what the ahead pass learns of where the world's part ends is in no record of the making it goes before (answered.py) - the world and the store answered nobody yet; nor does the candle looked at to learn whether a day the end cuts is left to the minutes",
        past.wrote == cut_.wrote == [{}, {}, {}, frozenset()] and cut_.looked != [], [list(w)[:2] for w in past.wrote + cut_.wrote])
    for what, who, how in (("minutes the archive answers", "the archive", dict(hhmm="16:31", parts=SESSION)), ("the session under way the feed answers", "the feed", dict(hhmm="18:00", parts=EVERY_PART))):
        one_look, apart = run(ahead=True, told=True, **how), run(ahead=False, again=XT.et(fri, how["hhmm"]), **how)[1]
        chk("A PASS'S LOOK HIDES NOTHING THE PASS BROUGHT IN, %s: asked ahead and then read by the same look, every column of every name is that of a read which looks for itself, and no read asks or has to look again" % what,
            once(one_look, who) and one_look.stood and same(one_look.got, apart.got), (len(one_look.ahead), one_look.itself[:3], {nm: one_look.got[nm]["v"].tolist() for nm in names[:2]}, {nm: apart.got[nm]["v"].tolist() for nm in names[:2]}))
    still = run("18:00", SESSION, True, told=True)
    chk("ONE LOOK FOR THE PASS AND ITS READS: at 18:00 every name's candle falls to its minutes, the session seen and nothing to ask - each fact of a name's files, what the archive holds and what the feed answered, is looked for once for both",
        still.ahead == still.itself == [] and still.twice == 1 and all(len(still.got[nm]["start"]) for nm in names), (still.ahead[:3], still.itself[:3], still.twice))
    bad = names[7]
    one_, later = run("18:00", EVERY_PART, True, fails=(bad,), again=XT.et(fri, "18:02"))
    plain = run("18:00", EVERY_PART, False, fails=(bad,))
    chk("A NAME THE FEED FAILED FOR IN THE AHEAD PASS IS READ AND SAID: its stored candle answered with the failure's own words, as with no ahead pass; not asked twice within the feed's candle length; asked by its own read after it",
        one_.itself == [] and [n_ for n_, _w in one_.said] == [[bad]] and "429 (rigged)" in one_.said[0][1] and one_.said == plain.said and same(one_.got, plain.got)
        and ("the feed", bad) in later.itself and later.said == [], (one_.itself, one_.said, plain.said, later.itself[:3], later.said))
    arch_ = run("16:31", SESSION, True, fails=(bad,))
    chk("...one the archive failed for is asked again by its own read", ("the archive", bad) in arch_.ahead and {nm for _w, nm in arch_.itself} == {bad}, (len(arch_.ahead), arch_.itself))
    storm = run("18:00", EVERY_PART, True, fails=tuple(names))
    chk("A VENDOR REFUSING EVERY ASK IS NOT STORMED: the ahead pass begins no more once %d names in a row failed, and no name is asked twice" % ingest.ABORT_AFTER,
        ingest.ABORT_AFTER <= len(storm.ahead) <= ingest.ABORT_AFTER + 15 and len(storm.ahead + storm.itself) == len(names) == len(set(storm.ahead + storm.itself)), (len(storm.ahead), len(storm.itself)))
    held = run("18:00", EVERY_PART, True, laid=fri, told=True)
    chk("NOTHING IS ASKED FOR WHAT THE MACHINE HOLDS: the world laid through Friday, no ask ahead and none by a read", held.ahead == [] and held.itself == [], (held.ahead[:3], held.itself[:3]))


def _pass_selftest(chk):
    """A MATRIX'S READ IS ONE PASS (world._NameReads), AND A DIGEST KEPT UNDER WHAT THE STORE SAYS IS OF A READ NO OLDER (world._NameReads.ids): a name held short (rig_short), Thursday written by another after the pass had looked."""
    import collections
    import candle_store as cs
    import ingest
    import world as W
    with rig_short() as (nm, asks, days):
        cal, MS = _cal(), 1_000_000
        size, day = XT.size_named(15, "minute"), XT.wall(days[1])[:10]
        on = XT.slots(cal, days[0], days[2], size, SESSION)
        real, real_tails = ingest.sync_candles, cs.tails_of
        ingest.sync_candles = lambda *a, **k: asks.append("the archive")     # the vendor answers this pass nothing
        try:
            ids = lambda R: R.ids().tobytes()
            reads = lambda: W._NameReads(dq._load(), None, [nm], size, days[0], days[2], SESSION, np.array([x[0] for x in on], dtype=np.int64), np.array([x[1] for x in on], dtype=np.int64), False)
            first = reads()
            at = XT.now_ns() / XT.NS
            bars = [{"t": (XT.et(day, "09:30") + j * FEED_LEN) // MS, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.0, "v": 1.0 + j, "vw": 1.0 + j / 7, "n": 1} for j in range(60)]
            arc.add({"size": cs.archive_size(FINEST), "scope": nm, "url": "rig", "asked": {"from": day, "to": day}, "asked_at": at, "got_at": at, "pages": [json.dumps({"results": [dict(b, vw=round(b["vw"], 6)) for b in bars]}).encode()]})
            kept = ids(first)
            W._READ_AS.clear()
            anew = ids(reads())
            looked, n_asks = collections.Counter(), len(asks)
            cs.tails_of = lambda z, scope, *a, **k: looked.update([(z, scope, tuple(k.items()))]) or real_tails(z, scope, *a, **k)
            R, row = reads(), np.full((len(on), 7), np.nan)
            R.read(nm, row)
        finally:
            ingest.sync_candles, cs.tails_of = real, real_tails
            W._READ_AS.clear()
    chk("A DIGEST IS OF WHAT THE STORE SAYS WHEN IT IS KEPT: Thursday written after the pass looked and before its reads - the digest is the one a pass begun now makes", kept == anew and "the archive" in asks, (kept == anew, asks))
    chk("A MATRIX'S READ IS ONE PASS: with nothing to ask, each fact of the feed's answers is looked for once for what it asks ahead and its name's read", looked and max(looked.values()) == 1 and len(asks) == n_asks and np.isfinite(row[:, 3]).any(), (looked, asks[n_asks:]))


def _feed_said_selftest(chk):
    """THE FEED'S REPLY CUT BY THE ONE RULE, AND ITS FAILURE SAID (2026-12-15), on a hand store over the real calendar's week of 2024-03-04 (a
    Monday), the feed a stand-in: (a) the reply for Monday begins Sunday 21:00, as the vendor's has since 2026-12-06 - Monday's session under
    way is laid from it and read, the Sunday evening's candles (in no trading day) left out; (b) the feed's ask raises - the read answers the
    stored candles and with them the fact, the failure's words untouched, one log line for the ask, asked again only after the feed's candle
    length, gone at the next answer; (c) the settled path and the feed's lay the same candles from the same reply."""
    import io
    import scratch
    import candle_store as cs
    import ingest
    import paths as _p
    cal = _cal()
    td = Path(scratch.folder(prefix="orchard-feedsaid-"))
    MS = 1_000_000
    fri, sun, mon = "2024-03-01", "2024-03-03", "2024-03-04"

    def bar(day, hhmm, c):
        return {"t": XT.et(day, hhmm) // MS, "o": c, "h": c + 0.5, "l": c - 0.5, "c": c, "v": 10.0, "vw": c, "n": 1}

    def reply(day, results, asked):
        return {"size": cs.archive_size(FINEST), "scope": "T", "url": "rig", "asked": {"from": day, "to": day}, "asked_at": asked / XT.NS, "got_at": asked / XT.NS,
                "pages": [json.dumps({"results": results}).encode()]}
    evening = [bar(sun, "21:00", 1.0), bar(sun, "23:59", 2.0)]          # the evening before, stamped on a Sunday: in no trading day
    monday = [bar(mon, "04:00", 3.0), bar(mon, "09:30", 4.0), bar(mon, "10:30", 5.0)]
    clock = {"now": XT.et(mon, "10:00"), "fails": True}
    asks, real_lt = [], ingest.live_tail

    def feed(asz, scope):                                                # the vendor's reply for Monday as it now comes, or its refusal
        asks.append(clock["now"])
        if clock["fails"]:
            raise RuntimeError("the vendor refused (rigged)")
        return reply(mon, evening + monday, clock["now"])

    def read():                                                           # the chart's read: Friday's start to now, its unread noted
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unread_noted() as un:
            got = candles("T", FINEST, int(XT.parts_ns(cal, fri)[0]), clock["now"], eth="1")
        return [c["c"] for c in got], un.said(), out.getvalue()
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], XT.now, XT.frozen)
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        XT.frozen = lambda: False
        globals()["_held"] = lambda *a, **k: None                       # nothing asked of the archive: it holds what was written
        XT.now = lambda: XT.moment(clock["now"])
        ingest.live_tail = lambda size, scope, cal_=None, fetch=None: real_lt(size, scope, cal_, feed)
        arc.add(reply(fri, [bar(fri, "10:00", 9.0)], arc.settled_at(fri, cal) + XT.NS))   # Friday, settled
        rec = {"t": "T", "label": "T", "holder": True, "labels": [["T", fri, mon]], "life": [1, None], "first": 0, "last": 0, "splits": []}
        dq._load = lambda: {"dates": [fri], "by_t": {"T": rec}, "recs": [rec]}
        none_c, none_u, none_log = read()                                 # 10:00: Monday's first ask refused
        clock.update(now=XT.et(mon, "11:00"), fails=False)
        a_c, a_u, _ = read()                                              # 11:00: the reply, beginning Sunday 21:00
        tf_ = cs._tail_files(FINEST, "T")
        tail_rows = np.array(tf_[-1][1]["rows"]) if tf_ else np.empty((0, len(cs.FIELDS)), dtype=np.int64)   # none: the reply was not laid
        clock.update(now=XT.et(mon, "11:02"), fails=True)
        b_c, b_u, b_log = read()                                          # 11:02: refused, the 11:00 reply standing
        clock["now"] += 10 * XT.NS
        n_asks = len(asks)
        b2_c, b2_u, _ = read()                                            # ten seconds on: the failure stands for the feed's candle length, nothing asked
        b2_asks = len(asks) - n_asks
        clock.update(now=XT.et(mon, "11:04"), fails=False)
        c_c, c_u, _ = read()                                              # answered again: the failure gone
        gone = cs.unread_of(FINEST, "T") is None and not cs._unread_path(FINEST, "T", None).exists()
        clock["now"] = arc.settled_at(mon, cal) + XT.NS                  # Monday settled: the same reply kept by the archive, laid by the settled path
        arc.add(reply(mon, evening + monday, clock["now"]))
        cs.refresh(FINEST, "T")
        settled = cs.read(FINEST, "T", int(XT.parts_ns(cal, mon)[0]), int(XT.parts_ns(cal, mon)[3]))
        fed = cs.columns(tail_rows)
    finally:
        _p.ARCHIVE, _p.DERIVED, dq._load, globals()["_held"], XT.now, XT.frozen = real
        ingest.live_tail = real_lt
    words = "RuntimeError: the vendor refused (rigged)"
    chk("THE FEED'S REPLY FOR MONDAY BEGINS SUNDAY 21:00 (since 2026-12-06): Monday's session under way is laid from it and read - Friday's settled candle, then Monday's "
        "04:00, 09:30 and 10:30, the Sunday evening's two (in no trading day) left out by the archive's one rule, and nothing unread",
        a_c == [9.0, 3.0, 4.0, 5.0] and a_u == [], (a_c, a_u))
    chk("A FEED THAT FAILS IS SAID WITH THE READ: Monday's first ask refused - the read answers the stored candles (Friday's) and the fact, 'not shown', the words untouched; "
        "one log line for the ask",
        none_c == [9.0] and [(u["session"], u["shown"], u["words"], u["names"]) for u in none_u] == [(mon, None, words, ["T"])]
        and "is not shown" in none_u[0]["said"] and words in none_u[0]["said"] and none_log.count(words) == 1, (none_c, none_u, none_log))
    chk("...a later ask refused with a reply standing: the read answers that reply's candles and the fact 'shown only through 10:31' (how far the standing reply reached); "
        "one log line; within the feed's candle length the failure is the answer and nothing is asked; at the next answer the fact is gone and so is its record",
        b_c == a_c and [(u["shown"], u["words"]) for u in b_u] == [((XT.et(mon, "10:31")) // MS, words)] and "is shown only through 10:31" in b_u[0]["said"]
        and b_log.count(words) == 1 and b2_c == a_c and b2_u == b_u and b2_asks == 0 and c_c == a_c and c_u == [] and gone,
        (b_c, b_u, b_log, b2_u, b2_asks, c_u, gone))
    chk("THE SETTLED PATH AND THE FEED'S AGREE ON ONE REPLY: Monday's reply laid as the session under way (the feed's tail) and the same reply kept by the archive and laid "
        "settled (the store's file) are the same candles - the Sunday evening's left out by both",
        len(fed["start"]) == 3 and np.array_equal(settled["start"], fed["start"]) and np.array_equal(settled["c"], fed["c"]) and np.array_equal(settled["v"], fed["v"]),
        (fed["start"].tolist(), settled["start"].tolist()))


def _run_reach_selftest(chk):
    """THE MOMENT A RUN'S DATA REACHES (2026-11-13), on the calendar of a real week, the market's reach stubbed: the moment the newest candle
    holding a trade is read through, as a served candle of that slot is (dicts, through) - one rule for a chart and a run - and what it is at
    a midnight, before the session, inside it and after it."""
    import numpy as np
    was_n, was_k = XT.now_ns, globals()["known_by"]
    cal_r = _cal()
    day = XT.size_named(1, "day")
    hour = 3_600 * XT.NS
    days = [d for d in cal_r.dates if d.startswith("2026-06-")][:5]
    p2, p3 = cal_r.parts(days[2]), cal_r.parts(days[3])
    wed, thu = XT.span(cal_r, p2[1], day), XT.span(cal_r, p3[1], day)

    def both(now, reach, size, parts):
        XT.now_ns = lambda: int(now)
        globals()["known_by"] = lambda t: (int(reach), None)
        s_ = XT.slot_at(cal_r, XT.latest_traded(cal_r, reach, parts) - 1, size, parts)
        nan_ = np.full(1, np.nan)
        served = dicts({"start": np.array([s_[0]], dtype=np.int64), "end": np.array([s_[1]], dtype=np.int64), "o": nan_, "h": nan_, "l": nan_, "c": nan_, "v": nan_, "vw": nan_, "n": np.zeros(1)}, parts, None, cal_r, dates=[days[2]])[0]
        return through(served) * 1_000_000, run_reach(size, parts, now)
    try:
        cases = [("at a midnight, the day before seen whole", both(thu[0], thu[0], day, SESSION), wed[1]),
                 ("before the session, its pre-market seen: the day begun holds no trade in the session's parts", both(p3[0] + hour, p3[0] + hour, day, SESSION), wed[1]),
                 ("an hour into the session", both(p3[1] + hour, p3[1] + hour, day, SESSION), p3[1] + hour),
                 ("its close passed and the feed there", both(p3[2] + 2 * hour, p3[2] + 2 * hour, day, SESSION), thu[1]),
                 ("at four hours, between its candles", both(p3[1] - hour, p3[1] - hour, XT.size_named(4, "hour"), SESSION), p2[2])]
    finally:
        XT.now_ns = was_n
        globals()["known_by"] = was_k
    chk("THE MOMENT A RUN'S DATA REACHES IS THE ONE ITS NEWEST CANDLE IS READ THROUGH: a served candle of that slot and the run read one moment - at a midnight the day before's end (never the next day's), before the session the same, an hour into it what the data has seen, its close passed the day's end, at another size alike",
        all(a == b == want for _w, (a, b), want in cases), [(w, a, b, want) for w, (a, b), want in cases if not (a == b == want)])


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
    fake = {"by_t": {"AA": {"t": "AA", "label": "AA", "holder": True, "labels": [["AX0", "2019-01-02", "2021-01-25"], ["AA", "2021-01-26", "2026-09-18"]], "life": [1, None]},
                     "GP~2020": {"t": "GP~2020", "label": "GP", "holder": False, "labels": [["GP", "2018-01-02", "2020-11-25"]], "life": [1, 2]},
                     "DD": {"t": "DD", "label": "DD", "holder": True, "labels": [["DD", "2018-01-02", "2019-10-02"]], "life": [1, 2]}}}
    chk("label stretches: a range across a rename is asked in two parts, each under its own label", label_stretches("AA", "2021-01-20", "2021-02-01", fake) == [("AX0", "2021-01-20", "2021-01-25"), ("AA", "2021-01-26", "2021-02-01")])
    # A LINE'S SEEN ASKS ONLY THE DAYS UNDER WAY (line_seen): ~2,000 held days, the clock inside the last one - its candles asked once,
    # every other day whole without being asked, a set and an array of days the same answer
    cal_ = XT.Calendar.xnys()
    k0_, k1_ = cal_.index("2018-01-02"), cal_.index("2026-01-02")
    pre_, post_ = _days(cal_, k1_, k1_)
    real_now_ = XT.now_ns
    asked_ = []
    try:
        XT.now_ns = lambda: int(pre_[0]) + 3600 * 10 ** 9
        ends_ = lambda k: asked_.append(k) or np.array([int(pre_[0]) + 1800 * 10 ** 9])
        class Counted(set):                                       # the days held, counting what is read of them
            looked = [0, 0]

            def __iter__(self):
                for k in set.__iter__(self):
                    self.looked[0] += 1
                    yield k

            def __contains__(self, k):
                self.looked[1] += 1
                return set.__contains__(self, k)
        by_set = line_seen(cal_, k0_, k1_, Counted(range(k0_, k1_ + 1)), ends_)
        by_arr = line_seen(cal_, k0_, k1_, np.arange(k0_, k1_ + 1), ends_)
    finally:
        XT.now_ns = real_now_
    chk("a line's seen asks only the days under way: %d days held, %d walked and %d looked up, the candles asked %d times (once per call), every past day whole" % (k1_ - k0_ + 1, Counted.looked[0], Counted.looked[1], len(asked_)),
        Counted.looked == [0, 1] and asked_ == [k1_, k1_] and (by_set == by_arr).all() and (by_set[:-1] == WHOLE).all() and int(by_set[-1]) == int(pre_[0]) + 1800 * 10 ** 9, (asked_, by_set[-3:]))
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
    chk("label stretches: A LIFE THAT ENDED ENDS ITS LABELS (2026-11-10, AABA delisted in 2019 still holding its ticker, read as alive on Monday): a security that holds its ticker "
        "but whose life ended is asked under its label up to its end, never past it; a range after its end asks nothing",
        label_stretches("DD", "2019-09-01", "2026-12-31", fake) == [("DD", "2019-09-01", "2019-10-02")] and label_stretches("DD", "2026-11-05", "2026-11-09", fake) == [],
        (label_stretches("DD", "2019-09-01", "2026-12-31", fake), label_stretches("DD", "2026-11-05", "2026-11-09", fake)))
    chk("label stretches: a security whose ticker another took is asked under its old label and never past its end; a range after its end asks nothing", label_stretches("GP~2020", "2020-11-01", "2021-06-01", fake) == [("GP", "2020-11-01", "2020-11-25")] and label_stretches("GP~2020", "2021-01-01", "2021-06-01", fake) == [])
    _accessor_selftest(chk)                                 # THE ONE ACCESSOR (2026-10-11): candles of every size, one path
    try:
        label_stretches("ZZZ", "2020-01-01", "2020-02-01", fake)
        chk("label stretches: an id the dataset lacks is refused - a ticker is never read in its place", False)
    except LookupError:
        chk("label stretches: an id the dataset lacks is refused - a ticker is never read in its place", True)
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
    # THE FROZEN WORLD (2026-10-31): pinned (a proving instance), a reader asks nothing of the archive or the feed
    asked_ = []
    real_lt, was, real_dql = _ing.live_tail, XT._PINNED, dq._load

    class _Reached(Exception):
        pass

    def _no_world():                                       # a reach for the world past the guard is an ask on its way: recorded, and stopped there
        asked_.append("world")
        raise _Reached()
    try:
        _ing.candle_work = lambda *a, **k: asked_.append("missing") or [("X", "2025-01-02", "2025-01-02")]
        _ing.sync_candles = lambda *a, **k: asked_.append("sync") or {}
        _ing.live_tail = lambda *a, **k: asked_.append("tail")
        XT._PINNED = str(XT.et("2025-01-02", "12:00") // 1_000_000)
        _held("1minute", "X", "2025-01-02", "2025-01-03")
        _live("1m", "X", XT.now_ns())
        dq._load = _no_world
        try:
            live_ahead(["X"], "1m", XT.now_ns() - XT.NS * 3_600, XT.now_ns(), EVERY_PART)
        except _Reached:
            pass
    finally:
        _ing.candle_work, _ing.sync_candles, _ing.live_tail = real_cw, real_sc, real_lt
        XT._PINNED, dq._load = was, real_dql
    chk("THE FROZEN WORLD: pinned, a reader asks nothing - no missing session of the archive, no session under way of the feed, for one name or many",
        asked_ == [], asked_)
    _reach_selftest(chk)                                    # THE END OF THE LAST CANDLE THE RECORDS REACH (2026-11-07)
    _cut_selftest(chk)                                      # A READ CUT AT A MOMENT READS NO DAY BEGUN AFTER IT
    _answerers_selftest(chk)                                # THE ANSWERERS WRITE WHAT THEY ANSWER, over a scratch store and world
    _evening_selftest(chk)                                  # THE HOLDER ASKED LAST IS THE ONE READ, through an evening and the day's turn
    _taken_selftest(chk)                                    # THE FEED IS ASKED FOR THE MOMENTS A READ TAKES THAT NO ANSWER HAS SEEN
    _not_asked_selftest(chk)                                # A READ THAT MAY NOT ASK FOR WHAT IS NOT HELD
    _walk_selftest(chk)                                     # WHICH RECORD SERVES WHICH DAYS IS ONE WALK, WHOEVER ASKS
    _turn_selftest(chk)                                     # THE CLOCK MOVES WHAT A NAME'S RECORDS ANSWER
    _keys_selftest(chk)
    _ahead_selftest(chk)                                    # WHAT A READ WILL ASK IS ASKED AHEAD, AT ONCE, BY COVER'S ONE RULE
    _pass_selftest(chk)                                     # A DIGEST IS OF WHAT THE STORE SAYS WHEN IT IS KEPT
    _feed_said_selftest(chk)                                # THE FEED'S REPLY CUT BY THE ONE RULE, AND ITS FAILURE SAID
    import candle_store as _cs
    cal_s = _cal()
    dd = [d for d in cal_s.dates if d >= "2025-01-06"][:3]                          # Monday .. Wednesday
    was_k, was_n2 = known_by, XT.now_ns
    try:
        cal_u = _cal()
        dd_u = [d for d in cal_u.dates if d.startswith("2026-06-")][:5]
        day_u = dd_u[2]
        pu = cal_u.parts(day_u)
        hour_u = 3_600 * XT.NS
        day_slot = XT.span(cal_u, pu[1], "1D")
        week_slot = XT.span(cal_u, pu[1], "1W")

        def served_u(now, reach, slot, parts, end=None):
            XT.now_ns = lambda: int(now)
            globals()["known_by"] = lambda t: (min(int(t), int(reach)), None)   # the data seen through every moment up to its reach
            nan_u = np.full(1, np.nan)
            return dicts({"start": np.array([slot[0]], dtype=np.int64), "end": np.array([slot[1]], dtype=np.int64), "o": nan_u, "h": nan_u, "l": nan_u, "c": nan_u, "v": nan_u, "vw": nan_u, "n": np.zeros(1)}, parts, end, cal_u, dates=[day_u])[0]
        under_u = lambda now, reach, slot, parts, end=None: served_u(now, reach, slot, parts, end).get("forming") is True
        delay_u = arc.FEED_DELAY
        saturday_u = week_slot[1] + 12 * hour_u
        cases_u = [("an hour into the session", under_u(pu[1] + hour_u, pu[1] + hour_u - delay_u, day_slot, SESSION), True),
                   ("its close passed, the feed not there yet", under_u(pu[2] + delay_u // 2, pu[2] - delay_u // 2, day_slot, SESSION), True),
                   ("its close passed and the feed there, the slot's end hours ahead", under_u(pu[2] + 2 * hour_u, pu[2] + 2 * hour_u, day_slot, SESSION), False),
                   ("the same moment with the after-hours shown: more can come", under_u(pu[2] + 2 * hour_u, pu[2] + 2 * hour_u, day_slot, EVERY_PART), True),
                   ("its week midweek", under_u(pu[1] + hour_u, pu[1] + hour_u, week_slot, SESSION), True),
                   ("its week with the market shut for the weekend", under_u(saturday_u, saturday_u, week_slot, SESSION), False)]
        cut_u = served_u(saturday_u, saturday_u, week_slot, SESSION, pu[3])   # the week, its data whole, served to a view ending with this day
        cases_cut = [("the week a view's end cuts midweek is under way there, read through that end", (cut_u.get("forming"), through(cut_u)), (True, pu[3] // 1_000_000)),
                     ("the same week to a view ending past it is ended, read through its end", under_u(saturday_u, saturday_u, week_slot, SESSION, saturday_u), False),
                     ("a view ending past the clock is the clock's", under_u(pu[1] + hour_u, pu[1] + hour_u, week_slot, SESSION, saturday_u), True)]
        edge_u = XT.latest_traded(cal_u, pu[2] + 2 * hour_u, SESSION)
    finally:
        XT.now_ns = was_n2
        globals()["known_by"] = was_k
    chk("A CANDLE IS UNDER WAY WHILE THE MARKET STILL HAS TRADING TO COME INTO IT, AS FAR AS ITS DATA REACHES: the same rule at each size, the parts shown, the feed; with the market shut none is, and the live edge stands at the close the candle stopped at",
        all(got == want for _w, got, want in cases_u) and edge_u == pu[2], [(w, got) for w, got, want in cases_u if got != want])
    chk("A VIEW IS THE WORLD AS KNOWN AT ITS END: the candles served to a view ending at a moment are read as of the market's data's reach by then - a candle that moment cuts is under way there and read through the cut, never through its end, however far the data has come since",
        all(got == want for _w, got, want in cases_cut), [(w, got) for w, got, want in cases_cut if got != want])
    _run_reach_selftest(chk)                                # THE MOMENT A RUN'S DATA REACHES IS THE ONE ITS NEWEST CANDLE IS READ THROUGH
    # WHAT A MOMENT'S DATA REACHES (2026-11-01) when the market's reply is another day's, or there is none: the day's start, nothing of it known
    was_f, was_sz, was_mk, was_ms, was_mt = XT.frozen, _cs.sizes, _cs.market, _cs.asked, _cs.market_tail
    kb = []
    try:
        XT.frozen = lambda: False
        whole = "the whole market's size"
        _cs.sizes, _cs.market = (lambda arch=None: [whole]), (lambda size, arch=None: size is whole)
        mon_seen = np.full(len(cal_s.dates), _cs.NEVER, dtype=np.int64)
        mon_seen[cal_s.index(dd[0])] = int(cal_s.parts(dd[0])[3]) + arc.FEED_DELAY + 3_600 * XT.NS   # Monday asked an hour past its end and the feed's delay: seen whole
        _cs.asked = lambda size, scope, arch=None, root=None: mon_seen
        t_tue = int(cal_s.open(dd[1])) + 3_600 * XT.NS
        _cs.market_tail = lambda size, root=None, at=None: (dd[0], int(cal_s.parts(dd[0])[3]))     # Monday's reply: Tuesday has none
        kb.append(known_by(t_tue))
        _cs.market_tail = lambda size, root=None, at=None: None
        kb.append(known_by(t_tue))
    finally:
        XT.frozen, _cs.sizes, _cs.market, _cs.asked, _cs.market_tail = was_f, was_sz, was_mk, was_ms, was_mt
    chk("...a day the market's reply is not of, or with no reply: the day's start - nothing of it known - and no stamp",
        kb == [(int(cal_s.parts(dd[1])[0]), None)] * 2, kb)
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
    op_, half_ = cal_.open(tue) // 1_000_000, 1_800_000
    halves_ = [{"t": op_ + k * half_, "tEnd": op_ + (k + 1) * half_} for k in range(4)]                     # four candles, the last ending two of the other's later
    pair_ = [{"t": op_, "tEnd": op_ + 2 * half_}, {"t": op_ + 2 * half_, "tEnd": op_ + 4 * half_, "forming": True, "seen": op_ + 3 * half_ + 600_000}]
    chk("THE MOMENT A CANDLE IS READ THROUGH: a candle under way reads the other series through what its data has seen - the candle ended "
        "inside it, never the one still under way, whose end lies inside its own; ended, it reads all four; through() is its end, or its seen",
        known_index(halves_, pair_) == [1, 2] and known_index(halves_, [pair_[0], {"t": pair_[1]["t"], "tEnd": pair_[1]["tEnd"]}]) == [1, 3]
        and through(pair_[1]) == pair_[1]["seen"] and through(pair_[0]) == pair_[0]["tEnd"], (known_index(halves_, pair_), through(pair_[1])))
    o0 = cal_.open(wk1[0])
    one = [{"t": a, "c": float(v)} for v, (a, _b) in enumerate(XT.spans(cal_, o0, o0 + 1800 * XT.NS, FINEST, SESSION))]
    cm = line_candles([Rows.of(FINEST, one, cal_)], "15m", None, *XT.stretch(cal_, wk1[0], wk1[0]), dates=[])
    chk("closes only, through the one reducer: two 15-minute candles, each its last minute's close, no open, high, low or volume",
        [(c_["c"], c_["o"], c_["h"], c_["v"]) for c_ in cm] == [(14.0, None, None, None), (29.0, None, None, None)], [(c_["c"], c_["o"]) for c_ in cm])
    # A CANDLE'S SEEN BY MOMENTS (candle_seen): replies of any stretch - a session's, a session cut at its open, two sessions in one -
    # each candle's seen the least seen among the replies meeting it that are seen short of their end, else the last one's
    c_ = _cal()
    d1, d2, d3, d4 = c_.dates[c_.index("2024-03-04"):c_.index("2024-03-04") + 4]
    P = {d: XT.parts_ns(c_, d) for d in (d1, d2, d3, d4)}             # (pre, open, close, post) of each session
    r_st = [P[d1][0], P[d2][0], P[d2][1], P[d3][0]]                   # four replies: session 1; session 2 cut at its open; the rest of session 2; sessions 3 and 4 in one
    r_en = [P[d1][3], P[d2][1], P[d2][3], P[d4][3]]
    r_sv = [P[d2][3], P[d3][3], P[d2][2], P[d4][1]]                   # session 1 and session 2's early part seen whole; the rest of session 2 seen to its close; the pair seen to session 4's open
    cs_S = [P[d1][0], P[d1][0], P[d2][0], P[d2][1], P[d3][0], P[d4][0], P[d4][3]]
    cs_E = [P[d1][3], P[d2][3], P[d2][1], P[d2][2], P[d3][3], P[d4][3], P[d4][3] + (P[d4][3] - P[d4][0])]
    want_s = [P[d2][3], P[d2][2], P[d3][3], P[d2][2], P[d4][1], P[d4][1], NEVER]
    got_s = candle_seen(r_st, r_en, r_sv, cs_S, cs_E).tolist()
    known_s = (np.asarray(got_s) >= np.asarray(cs_E)).tolist()
    chk("A CANDLE'S SEEN BY MOMENTS, whatever stretch a reply covers: a session seen whole - known, the reply's seen; two sessions, the second's later part seen to its close - that close, not known; "
        "a session's part before its open, seen whole - known; its part from open to close, seen to its close - known; a session inside a reply spanning two, seen into the next session - known; "
        "that next session - not known; a candle no reply meets - never seen",
        got_s == want_s and known_s == [True, False, True, True, True, False, False], (got_s, known_s))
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
