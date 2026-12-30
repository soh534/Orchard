"""THE TIMELINE (the engine steps through time, so a read of anything not yet known at that time is refused by the function asked).
The engine's time and its ONE DOOR to prices - one rule at every candle size (a candle is one concept;
its size is only a parameter value).

  Time      a moment is a whole nanosecond since the epoch (UTC) - the exchange calendar's own unit (exchange_time).
  Clock     "now"; it only moves forward.
  Door      the only way a strategy or an indicator reads prices: door.candles(name, size) - the candles of that size that have ENDED by
            now and that the data reaches, at every size alike (a 1-day candle ends at the midnight after its trading day, a week at the
            midnight after its last one, a 15-minute candle at its end; the data reaches a candle when every trading day it spans was
            seen up to its end - candles.Record.seen); door.so_far(name, size) - the candle holding now, from the stored candles that
            ended by now. A read past what is known raises LookAhead, inside the function, whatever the caller meant.
  Source    the full data, the engine's own and never handed to a strategy: each series' RECORDS - its stored candles of each stored size
            (candles.Record: the store's StoreRecord, a broker's ticker's NamedRecord, a rig's or a line's Rows) - from which every size is
            built by the candle layer's one rule (candles.cover: the largest stored candles that lie inside and hold the day, and how far
            each day is seen; candles.reduce: the one reducer). StoreSource the candle store by permanent id; TickerSource by the tickers
            the broker and the ledger say; TapeSource hand-built candles; Truncated the data as it stood at a moment.
  causal_series  runs a series function on the data cut at k and on the full data: the first k values must agree - a leak is caught.

Run: python timeline.py"""
import functools
import bisect
import sys

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import answered
import exchange_time as XT


class LookAhead(Exception):
    """A read of information that is not known at the clock's now."""


class IllegalOrder(Exception):
    """An order no exchange would accept at the moment it is placed."""


class NoData(Exception):
    """Data the engine or a strategy needs does not exist in the source."""


class NotKnownYet(Exception):
    """INFORMATION NOT KNOWN YET: a fact asked of a moment whose data has not been asked far enough - each of `unknown` a dict {name, size,
    known: the moment its data of that size is known through, asked: the moment asked}. Not an error and not a guess: the same question
    asked once the data is seen answers it. Several put together are one (NotKnownYet.of)."""

    def __init__(self, unknown):
        self.unknown = list(unknown)
        super().__init__(self.words())

    @staticmethod
    def of(errors):
        """Several put together, one."""
        return NotKnownYet([u for e in errors for u in e.unknown])

    def words(self, first=3):
        names = sorted({str(u["name"]) for u in self.unknown})
        least = min((u["known"] for u in self.unknown), default=None)
        asked = max((u["asked"] for u in self.unknown), default=None)
        return "%d name%s not known yet at %s (%s%s), known through %s" % (
            len(names), "" if len(names) == 1 else "s", XT.wall(int(asked)) if asked is not None else "?", ", ".join(names[:first]),
            " ..." if len(names) > first else "", XT.wall(int(max(least, 0))) if least is not None else "?")


def _c():
    import candles
    return candles


SESSION = (False, True, False)                       # the engine trades the regular session: the part of the trading day it reads


class Source:
    """The full data - the engine's own, never handed to a strategy."""

    def records(self, name):
        """The series' records (candles.Record), the largest size first - what every size is built from."""
        raise NotImplementedError

    def reach(self, name, k, size, t):
        """THE MOMENT THE SERIES' DATA REACHES ON TRADING DAY k FOR A READER OF CANDLES OF `size` THROUGH THE MOMENT t (calendar index; A REACH HAS A READER): the
        door's own rule (candles.seen_of - what its candles' `ok` is read from): the record that holds the day, the largest that serves the
        size first, says how far it is seen; a day none holds, the furthest a serving record has seen it - candles.WHOLE for a day the series
        did not live in, candles.NEVER for one whose data has not come. Two answers about one day (a name's 1-minute candles, the whole
        market's 1-day candles) are asked at different moments: how far a day is seen has no answer without the candles read."""
        return int(_c().seen_of(self.records(name), size, XT.Calendar.xnys(), k, k, _c().taken_through(t, SESSION))[0])

    def reached(self, name, t, size):
        """THE MOMENT THE SERIES' DATA OF CANDLES OF `size` REACHES BY THE MOMENT t (the calendar's one walk, exchange_time.reached_by, over
        reach for that size - the same walk the served candles' known_by is): the day holding t seen through t, every day before it through
        its end; a day seen short holds the reach at what it saw - what a run or a candle of that size as of t can be built from."""
        return XT.reached_by(XT.Calendar.xnys(), lambda k: self.reach(name, k, size, t), list, t)[0]

    def latest(self):
        """The latest moment any data could exist (None: none beyond what the records hold) - the wall clock for a source with a feed;
        the trading day it falls in is the session under way."""
        return None

    def horizon(self):
        """The last moment the data reaches as a whole (None: all of it) - the moment a Truncated source was cut at."""
        return None

    def born(self, name):
        """THE MOMENT THE SERIES EXISTS (model the world, then make wrong impossible): the moment from which
        `name` is information at all - a basket chosen at a close exists from that close (library/selection.py: its members are a
        fact born there); None: always. The door refuses it before then, as it refuses a candle not ended; the run loop decides only
        from then (simulate). Its past, read from then on, is ordinary history."""
        return None

    def closes_only(self, name):
        """True for a series that has its closes alone (a cluster's line - library/basket_strategy.py)."""
        return False

    def ended(self, name):
        """THE MOMENT A SERIES' LIFE ENDED (a held instrument that stops trading is cash
        at its last close): the end of the last trading day `name` lived - a listing gone inactive (world.facts life), a lifelong cluster
        ended by a re-forming - or None while it lives. Every source answers for itself, no default: a source that could not say would
        hold a dead name's slot to the run's end at a frozen price (the 2026-10-05 book bug). The run closes a position held at it
        (simulate.Run, matcher.life_end)."""
        raise NotImplementedError("%s does not say when a series' life ended" % type(self).__name__)

    def finest(self, name):
        """The size of the finest prices there are (candles.FINEST - a fact of the world, not of the records this source holds: a source
        without them cannot settle what only they can tell)."""
        return _c().FINEST

    def held(self, name, size, t0, t1):
        """THE WORLD WHERE IT HOLDS THE CANDLE (2026-11-06, THE NEWEST CANDLE HAS ONE VERSION, read by the engine too): `name`'s candles of `size`
        in [t0, t1) that the world holds - (columns, the end of the last slot they cover) as world.held_rows answers - or None where it holds
        none; the series builds the rest from the records. A source of hand-made records holds nothing of the world's."""
        return None

    def tail(self, name, size, t=None):
        """THE CANDLE UNDER WAY FROM THE MARKET'S ONE REPLY (candles.tail): (its columns, the first trading day it spans, how far each of its
        days is seen) as of the moment `t`, or None where the reply lands on no candle of `size` - the series builds it from the records. A
        source of hand-made records holds no reply."""
        return None

    def held_read(self, name, size):
        """WHAT THE WORLD HOLDS OF `name` AT `size`, AS ONE IDENTITY (world.held_read): (the end of what it holds, the digest of its cells
        through it) - what a series built from it is kept by - or None where it holds none (the series is built from the records)."""
        return None

    def first(self, name, size):
        """The calendar index of the first trading day candles of `size` can be built from for the series (None: none) - the first a record
        whose candles lie inside them holds (candles.Record.first): a series of a size begins where candles of that size exist."""
        cal = XT.Calendar.xnys()
        got = [r.first() for r in self.records(name) if _c().serves(r, size, cal)]
        got = [k for k in got if k is not None]
        return min(got) if got else None


class TapeSource(Source):
    """Hand-built candles: records = {name: [(size, [candle, ...]), ...]} - each candle {t: its start (a moment) or date: its trading day,
    o h l c v vw n} laid out by the one cut (candles.Rows.of); closes_only = the names that have their closes alone; born = {name: the
    moment it exists from}; ended = {name: the moment its life ended}."""

    def __init__(self, records=None, closes_only=(), born=None, ended=None):
        cal = XT.Calendar.xnys()
        C = _c()
        self._r = {}
        for name, by in (records or {}).items():
            got = [C.Rows.of(size, rows, cal).named(name) for size, rows in by if rows]
            order = C.largest_first(cal, [g.size for g in got])
            self._r[name] = sorted(got, key=lambda g: order.index(g.size))
        self._co = set(closes_only)
        self._born = dict(born or {})
        self._ended = dict(ended or {})

    def records(self, name):
        return self._r.get(name, [])

    def closes_only(self, name):
        return name in self._co

    def born(self, name):
        return self._born.get(name)

    def ended(self, name):
        return self._ended.get(name)

    @classmethod
    def of_records(cls, records):
        """Hand-built records, {name: [candles.Record, ...]} (a rig's records as a vendor answered them: rig_asked_rows)."""
        src = cls()
        order = lambda rs: _c().largest_first(XT.Calendar.xnys(), [r.size for r in rs])
        src._r = {name: sorted([r.named(name) for r in rs], key=lambda r, o=order(rs): o.index(r.size)) for name, rs in records.items()}
        return src


def rig_asked_rows(size, rows, asked, through):
    """A RIG'S RECORD AS THE VENDOR ANSWERED IT AT A MOMENT (A REACH HAS A READER): candles of `size` given as TapeSource's are, holding
    every trading day through the date `through` (a day of them without a candle: the series did not trade then), each seen as far as
    the answer was asked - `asked`, the moment of the ask less the feed's delay: a day it ended before is seen whole, the day it falls in
    up to it; the days after `through` not seen. The store's own rule (candles.StoreRecord.seen), in memory."""
    C = _c()
    cal = XT.Calendar.xnys()
    post = XT.day_parts(cal)[3]
    last = cal.index(through)

    class Asked(C.Rows):
        def holds(self, k0, k1, want=None, at=None):
            return set(range(k0, min(k1, last) + 1))

        def held(self, k0, k1, takes, want=None, at=None):
            return self.holds(k0, k1, want, at)

        def seen(self, k0, k1, held, at=None):
            ks = np.arange(k0, k1 + 1)
            return np.where(ks > last, C.NEVER, np.where(post[np.clip(ks, 0, len(post) - 1)] <= int(asked), C.WHOLE, int(asked))).astype(np.int64)

    return Asked.of(size, rows, cal)


class StoreSource(Source):
    """The app's candle store by permanent id (candles.store_records): each security's records under the names it carried, its splits
    applied, the feed's candles of the session under way."""

    def __init__(self):
        self._recs = {}

    def records(self, name):
        if name not in self._recs:
            self._recs[name] = _c().store_records(name)
        return self._recs[name]

    def latest(self):
        return XT.inst(XT.now())

    def held(self, name, size, t0, t1):
        import dataset_query as dq
        import world as W_
        return W_.held_rows(dq._load(), name, size, t0, t1, SESSION)

    def tail(self, name, size, t=None):
        return _c().tail([name], size, t, SESSION).get(name)

    def held_read(self, name, size):
        import dataset_query as dq
        import world as W_
        return W_.held_read(dq._load(), name, size)

    def ended(self, name):
        return _c().life_end(name)                                  # a security's life as the world states it


class TickerSource(StoreSource):
    """THE BROKER'S AND THE LEDGER'S TICKERS (2026-10-11): a name is a ticker as IBKR says it, read each trading day as the security it named
    that day (candles.named_records - the ledger is kept in the broker's words; every price read for it asks which security it named)."""

    def records(self, name):
        if name not in self._recs:
            self._recs[name] = _c().named_records(name)
        return self._recs[name]

    def held(self, name, size, t0, t1):
        return None                                                 # a ticker as the broker says it is no security the world holds: its candles are its records'

    def tail(self, name, size, t=None):
        return None                                                 # ...nor one the market's reply is read for by its id

    def ended(self, name):
        """None: a ticker as the broker says it is no security (a later one may carry it) - what became of a holding is the account's own
        word (the ledger), never the store's."""
        return None


class _Cut:
    """A record as it stood at the moment `cut`: its candles begun before then - the one straddling the cut among them, for the cover
    to judge as it judges every record's (a record whose candle straddles the end leaves the day to the finer record; the finest keeps
    the candle as of its last whole one), never a strategy's to see; a trading day it holds, once that day has ended - or, on the day
    the cut falls in, when its candles lie inside the day (they can end before it does); no day seen past the cut. (2026-10-31: a kept
    record of the asked size, cut mid-candle, used to hide its straddling candle, claim the day and leave the candle under way as
    nothing - the basket's sells at 15 minutes went unfilled.)"""

    def __init__(self, r, cut, cal):
        self.r, self.cut, self.cal, self.size = r, cut, cal, r.size
        pre = XT.day_parts(cal)[0]
        self._k = int(np.searchsorted(pre, cut, side="right")) - 1    # the trading day the cut falls in (or the last one before it)
        sp = XT.span(cal, cut, r.size)
        self._partial = sp is not None and self._k >= 0 and sp[0] > int(pre[self._k])

    def held(self, k0, k1, takes, want=None, at=None):
        takes = min(takes, _c().taken_through(self.cut, SESSION))   # nothing after the cut is taken, whatever the read over it asks
        if k1 < self._k:                                      # days wholly before the cut's day: as they are
            return self.r.held(k0, k1, takes, want, at)
        post = XT.day_parts(self.cal)[3]
        out = set()
        for k in self.r.held(k0, min(k1, self._k), takes, want, at):
            if int(post[k]) <= self.cut or (k == self._k and self._partial):
                out.add(k)
        return out

    def read(self, k0, k1, at=None):
        got = self.r.read(k0, k1, at)
        if k1 < self._k:                                      # days wholly before the cut's day ended before it
            return got
        return {f: v[got["start"] < self.cut] for f, v in got.items()}   # the candles begun before the cut: the straddling one is the cover's to judge (see the class)

    def seen(self, k0, k1, held, at=None):
        return np.minimum(self.r.seen(k0, k1, held, at), self.cut)

    def tail_reach(self, k, at=None):
        """The record's tail as it stood at the cut: the feed's candle under way only when its reach lies at or before the cut (its values
        then are what was known by the cut); a reach past the cut holds what came after it - no tail (the cover judges the candle as any)."""
        rc = self.r.tail_reach(k, at) if hasattr(self.r, "tail_reach") else None
        return rc if rc is not None and rc <= self.cut else None

    def first(self):
        k = self.r.first()
        return k if k is not None and k <= self._k else None

    def reads(self, cut):
        """The record's answer (candles.Record.reads) through its own cut: nothing past it read (the cut's moment lies at or before it)."""
        return self.r.reads(cut.until(self.cut))


class Truncated(Source):
    """The data as it stood at the moment `cut`: every record's candles that had ended by then, no day seen past it."""

    def __init__(self, src, cal, cut):
        self._s, self._cal, self._cut = src, cal, cut
        self._recs = {}

    def records(self, name):
        if name not in self._recs:
            self._recs[name] = [_Cut(r, self._cut, self._cal) for r in self._s.records(name)]
        return self._recs[name]

    def held(self, name, size, t0, t1):
        return self._s.held(name, size, t0, self._cut if t1 is None else min(int(t1), self._cut))   # the world's candles ended by the cut

    def tail(self, name, size, t=None):
        return self._s.tail(name, size, self._cut if t is None else min(int(t), self._cut))   # the reply as of the cut

    def held_read(self, name, size):
        hr = self._s.held_read(name, size)
        return hr if hr is not None and hr[0] <= self._cut else None     # what the world holds, when all of it had ended by the cut

    def latest(self):
        lt = self._s.latest()
        return None if lt is None else min(lt, self._cut)

    def horizon(self):
        return self._cut

    def closes_only(self, name):
        return self._s.closes_only(name)

    def born(self, name):
        return self._s.born(name)

    def ended(self, name):
        e = self._s.ended(name)
        return e if (e is not None and e <= self._cut) else None             # a life that ended after the cut was alive at it

    def first(self, name, size):
        return self._s.first(name, size)

    def finest(self, name):
        return self._s.finest(name)


class Clock:
    """Now. It only moves forward."""

    def __init__(self, now):
        self.now = now

    def advance(self, t):
        if t < self.now:
            raise ValueError("the clock does not go back: %s -> %s" % (XT.wall(self.now, True), XT.wall(t, True)))
        self.now = t


def _dict(cols, i, cal, days_s, days_e):
    """Candle i of the columns as the engine's dict: t, t_end (its start and end - moments), date / dateStart (the trading days it ends
    / starts in), o h l c, v (millions of shares - the candle service's one unit), vw, n; a value it does not have is None."""
    nn = lambda x: None if x != x else float(x)
    return {"t": int(cols["start"][i]), "t_end": int(cols["end"][i]), "date": cal.dates[int(days_e[i])], "dateStart": cal.dates[int(days_s[i])],
            "o": nn(cols["o"][i]), "h": nn(cols["h"][i]), "l": nn(cols["l"][i]), "c": nn(cols["c"][i]),
            "v": None if cols["v"][i] != cols["v"][i] else float(cols["v"][i]) / 1e6, "vw": nn(cols["vw"][i]), "n": 0 if cols["n"][i] != cols["n"][i] else int(cols["n"][i])}


class CandleView:
    """The candles of one series that are known: index, slice, iterate - within the known; any reach past it is LookAhead."""

    __slots__ = ("_s", "_n", "_what")

    def __init__(self, series, n, what):
        self._s, self._n, self._what = series, n, what

    def __len__(self):
        return self._n

    def _past(self, i):
        return LookAhead("%s: candle %d of %d known - not known yet" % (self._what, i, self._n))

    def __getitem__(self, i):
        n = self._n
        if isinstance(i, slice):
            a, b, _s = i.start, i.stop, i.step
            if b is not None and ((b >= 0 and b > n) or (b < 0 and b + n > n)):
                raise self._past(b)
            if a is not None and a >= 0 and a > n:
                raise self._past(a)
            return [self._s.row(k) for k in range(n)[i]]
        if i < 0:
            i += n
            if i < 0:
                raise IndexError("%s: index before the first candle" % self._what)
        if i >= n:
            raise self._past(i)
        return self._s.row(i)

    def __iter__(self):
        for k in range(self._n):
            yield self._s.row(k)

    def last(self):
        if self._n == 0:
            raise IndexError("%s: no candle known yet" % self._what)
        return self._s.row(self._n - 1)

    def at(self, date):
        """The first candle ending in the trading day `date`. Not yet known: LookAhead. Known and absent: KeyError (the name did not trade)."""
        k = self._s.by_date(date)
        if k is not None and k >= self._n:
            raise LookAhead("%s: the candle of %s is not known yet" % (self._what, date))
        if k is None:
            if self._s.unknown_day(date, self._n):
                raise LookAhead("%s: the candle of %s is not known yet" % (self._what, date))
            raise KeyError("%s: no candle for %s" % (self._what, date))
        return self._s.row(k)

    def between(self, t0, t1):
        """The known candles that begin at or after t0 and end by t1."""
        a = int(np.searchsorted(self._s.cols["start"][:self._n], t0, side="left"))
        b = int(np.searchsorted(self._s.cols["end"][:self._n], t1, side="right"))
        return [self._s.row(k) for k in range(a, max(a, b))]


class _Built:
    """A name's series as built from what the world holds, through its held end (_Series._keep_built): its candles without `ok` (how far
    their days are seen is read fresh by whoever reads it), each one's trading days, the days its records could not build, and the end."""

    __slots__ = ("cols", "ds", "de", "missing", "to", "__weakref__")

    def __init__(self, cols, ds, de, missing, to):
        self.cols, self.ds, self.de, self.missing, self.to = cols, ds, de, missing, to


_BUILT = __import__("weakref").WeakValueDictionary()           # ("series", name, size, the moment asked from, the world's held_read) -> _Built: while a run that read it is kept
_BUILT_LOCK = __import__("threading").Lock()                   # the makings' threads share it: every touch under this lock


def begins(src, name, size, cal, since=None):
    """THE MOMENT A SERIES OF `name` AT `size` IS BUILT FROM: the start of the candle holding its first trading day (Source.first), or
    with `since` the first candle starting at or after it - None where the series has no candle of `size`. One definition: every build
    (_Series) and what a build reads of its records (records_read)."""
    if since is None:
        k = src.first(name, size)
        sp = None if k is None else XT.span(cal, int(XT.day_parts(cal)[0][k]), size)
        return None if sp is None else sp[0]
    sp = XT.span(cal, since, size)
    return int(since) if sp is None else (sp[0] if sp[0] >= since else sp[1])


class _Series:
    """THE CANDLES OF ONE SERIES AT ONE SIZE, built from its records chunk by chunk as far as the clock needs (each chunk ends at the start
    of a candle of that size, so no candle is cut in two): columns {start, end, o h l c v vw n}, in time order, from `since` (a moment;
    None: the series' first trading day)."""

    CHUNK = 260                                          # trading days a chunk reads at least

    def __init__(self, src, name, size, cal, since=None):
        self.src, self.name, self.size, self.cal = src, name, size, cal
        C = _c()
        self.cols = dict(C._empty_rows(ok=True), seen=np.empty(0, dtype=np.int64))   # each candle's seen beside it (candles.candle_seen)
        self.to = begins(src, name, size, cal, since)
        self._ds = self._de = np.empty(0, dtype=np.int64)
        self._until = built_until(src, cal)                   # the session under way: its day is read only when the moment asked reaches into it (its feed costs a call)
        self._last = XT.begun_by(cal, self._until - 1)
        self.missing = set()                                  # traded days whose candles of this size cannot be built (candles.uncovered)
        self._reach = None                                    # (candles built, the first the data does not reach)
        self._row_at, self._row = None, None                  # the candle last read, as its dict
        self._from = self.to                                  # where it was asked from: part of what a built series is kept by (_adopt)
        self._asked, self._bkey = False, None
        self._rec, self._ver, self._gave = answered.Record(), 0, (None, -1)   # the answers its candles were built from, and to whom they were last given (_give)

    def _adopt(self):
        """A SERIES BUILT FROM WHAT THE WORLD HOLDS IS ONE FACT OF THE NAME (2026-11-14: a continued run built each name's whole series again,
        a second of a run over the S&P): its candles through the world's held end are kept once in memory under what they read (the world's
        held_read: the cells' identity) and the moment it was asked from - every series of that name, size and start reads them, whichever run
        asks - held by the runs that read them (kept.hold). How far each of their days is seen is the records' word, read fresh here, never
        kept: a day seen further since is known now (seen_of in the trading days it holds, as the held candles read it). -> whether it was read."""
        import kept as KP
        hr = self.src.held_read(self.name, self.size)
        if hr is None:
            return False
        self._bkey = ("series", self.name, self.size, self._from, hr)
        with _BUILT_LOCK:
            got = _BUILT.get(self._bkey)
        if got is None:
            return False
        KP.hold(self._bkey, got)
        C = _c()
        cseen = np.empty(0, dtype=np.int64)
        if len(got.cols["start"]):
            ka = int(got.ds[0])
            sn = C.seen_of(self.src.records(self.name), self.size, self.cal, ka, int(got.de[-1]), C.taken_through(int(got.cols["end"][-1]), SESSION))   # HOW FAR THE DATA REACHES IS THE RECORDS' WORD, read now
            cseen = C.candle_seen_of(C.Cover(None, sn, ka), self.cal, got.cols["start"], got.cols["end"])
        self.cols = dict(got.cols, seen=cseen, ok=cseen >= got.cols["end"])
        self._ds, self._de = got.ds, got.de
        self.missing = set(got.missing)
        self.to = got.to
        KP.counted("series read")
        return True

    def _keep_built(self, upto):
        """The series through `upto`, the world's held end, kept under what it read (_adopt), held by the making that built it."""
        import kept as KP
        hr = self._bkey[4] if self._bkey is not None else None
        if hr is None or upto != hr[0]:
            return
        n = int(np.searchsorted(self.cols["start"], upto, side="left"))
        b = _Built({f: v[:n] for f, v in self.cols.items() if f not in ("ok", "seen")}, self._ds[:n], self._de[:n], frozenset(self.missing), upto)
        with _BUILT_LOCK:
            b = _BUILT.setdefault(self._bkey, b)
        KP.hold(self._bkey, b)

    def extend(self, t):
        """Build until the candles ending by t are all there. A SERIES READ AGAIN CARRIES WHAT IT WAS BUILT FROM: one series is
        shared by every piece of a making (series_of) - a name's candles built while one piece ran are read by the next, whose record would
        hold nothing of them. Every answer its building is given is kept with it (its own record, beside the making's), and every reader
        through here is handed them (_give): what a piece read is in its record however many pieces read the series before it."""
        if self._asked and (self.to is None or self.to >= t):
            self._give()
            return
        answered.within(answered.on() + (self._rec,), self._extend, t)
        self._ver += 1
        self._give()

    def _give(self):
        """The answers this series was built from, added to every record collecting here - once per record and per building (a reader
        asking again at the next moment costs one comparison)."""
        on_ = answered.on()
        if self._gave[0] is on_ and self._gave[1] == self._ver:
            return
        for r in on_:
            r.add(self._rec)
        self._gave = (on_, self._ver)

    def _extend(self, t):
        C = _c()
        pre, _op, _cl, post = XT.day_parts(self.cal)
        if not self._asked:
            self._asked = True
            if not self._adopt() and self._bkey is not None:
                import kept as KP
                KP.counted("series built")
        while self.to is not None and self.to < t:
            k_from = int(np.searchsorted(post, self.to, side="right"))
            if k_from > self._last:
                self.to = None
                break
            cap = self._last + 1 if t > int(pre[self._last]) else self._last   # today's day is read only when the moment asked reaches into it
            k_to = min(max(k_from + self.CHUNK, int(np.searchsorted(pre, t, side="right"))), cap)
            if k_to <= k_from:
                break
            last_chunk = k_to - 1 >= self._last
            end = self._until if last_chunk else int(pre[k_to])
            if not last_chunk:
                sp = XT.span(self.cal, end, self.size)
                if sp is not None:
                    if sp[0] > self.to:
                        end = sp[0]                                  # the chunk ends where a candle begins
                    elif sp[1] <= t or cap > self._last:
                        end = sp[1]
                    else:
                        break                                        # the next candle has not ended by t: nothing more to build yet
            frm = self.to
            held = self.src.held(self.name, self.size, self.to, end)   # THE WORLD WHERE IT HOLDS THE CANDLE (Source.held): read from it; the records build only what comes after
            if held is not None:
                hc, after = held
                hc = {f: v[(hc["start"] >= self.to) & (hc["start"] < end)] for f, v in hc.items() if f in self.cols}
                if len(hc["start"]):
                    n_ = len(hc["start"])
                    self._add(hc)
                    ka, kb = int(self._ds[-n_]), int(self._de[-1])
                    sn = C.seen_of(self.src.records(self.name), self.size, self.cal, ka, kb, C.taken_through(int(hc["end"][-1]), SESSION))   # HOW FAR THE DATA REACHES IS THE RECORDS' WORD, NEVER THE WORLD'S: the world holds what a candle is, not that the
                    cs_ = C.candle_seen_of(C.Cover(None, sn, ka), self.cal, hc["start"], hc["end"])   # vendor is done with it (laid_through) - a day seen into its evening leaves its candle unknown to a run
                    self.cols["seen"][-n_:] = cs_
                    self.cols["ok"][-n_:] = cs_ >= hc["end"]
                frm = max(frm, min(int(after), end))
                self._keep_built(int(after))                             # all the world holds of it built (after is its held end): kept for every series of it
            tb = self.src.tail(self.name, self.size) if (frm < end and last_chunk) else None   # THE CANDLE UNDER WAY FROM THE MARKET'S ONE REPLY (candles.tail), every name's read at once; the records build what comes before it
            upto = end
            if tb is not None and len(tb["start"]) and frm <= int(tb["start"][0]) < end:
                upto = int(tb["start"][0])
            else:
                tb = None
            cov = _stored(self.src, self.name, self.size, self.cal, frm, upto)
            if cov is not None:
                self.missing |= C.uncovered(self.src.records(self.name), self.size, self.cal, cov.k0, cov.k0 + len(cov.seen) - 1, C.taken_through(upto, SESSION))
                got = C.reduce(cov, self.size, self.cal, frm, upto, SESSION)
                self._add({f: v[(got["start"] >= frm) & (got["start"] < upto)] for f, v in got.items()})
            if tb is not None:
                on_ = (tb["start"] >= frm) & (tb["start"] < end)
                self._add({f: v[on_] for f, v in tb.items()})
            self.to = None if last_chunk else end

    def _add(self, got):
        """Candles built, in time order after the ones before."""
        if len(got["start"]):
            self.cols = {f: np.concatenate([self.cols[f], got[f]]) for f in self.cols}
            self._ds = XT.days_of(self.cal, self.cols["start"])
            self._de = XT.days_of(self.cal, self.cols["end"] - 1)

    def seens(self):
        """How far each candle's data is seen (numpy; candles.candle_seen)."""
        return self.cols["seen"]

    def known(self, now):
        """How many candles are known at `now`: those that have ended by now and that the data reaches, up to the first that it does not."""
        n = bisect.bisect_right(self.cols["end"].data, now)       # a bisect over the ends column itself (its buffer, no copy): the build's own fact, the same for every clock that asks it; a column that is not contiguous has no buffer and raises - loud, never wrong
        if self._reach is None or self._reach[0] != len(self.cols["ok"]):          # the first candle the data does not reach, once per build
            short = np.flatnonzero(~self.cols["ok"])
            self._reach = (len(self.cols["ok"]), int(short[0]) if len(short) else len(self.cols["ok"]))
        return min(n, self._reach[1])

    def days_end(self):
        """The calendar index of the trading day each candle ends in."""
        return self._de

    def row(self, i):
        """Candle i as the engine's dict: one dict, however many of a rule's lines read it in a row (read only, as every reader treats a candle)."""
        if self._row_at != i:
            self._row_at, self._row = i, _dict(self.cols, i, self.cal, self._ds, self._de)
        return self._row

    def by_date(self, date):
        if not self.cal.has(date):
            return None
        k = self.cal.index(date)
        i = int(np.searchsorted(self._de, k, side="left"))
        return i if i < len(self._de) and int(self._de[i]) == k else None

    def unknown_day(self, date, n):
        """Is `date` a trading day after the known candles (no candle of it can be known yet)?"""
        if not self.cal.has(date):
            return False
        return n == 0 or self.cal.index(date) > int(self._de[n - 1])


def _stored(src, name, size, cal, t0, t1):
    """THE STORED CANDLES A BUILD OF THE CANDLES OF `size` OVER [t0, t1) READS: cover's (candles.cover, the one rule of which record serves
    a trading day) over the trading days candles.days_for names, t1 its end - a Cover, or None where no day is read. One read of a series'
    records: every stretch a series builds (_Series._extend) and what a build to a moment reads of them (records_read)."""
    k0, k1 = _read_span(cal, size, t0, t1)
    if k1 < k0:
        return None
    return _c().cover(src.records(name), size, cal, k0, k1, _c().taken_through(t1, SESSION), t1)


def _read_span(cal, size, t0, t1):
    """The trading days (k0, k1) a build of the candles of `size` over [t0, t1) reads (candles' rule), (0, -1) for none: _stored, Cut."""
    return _c().days_for(cal, size, t0, t1) if t0 is not None and t0 < t1 else (0, -1)


class WithLines(Source):
    """A SOURCE WITH THE UNIVERSES' LINES BESIDE ITS SECURITIES (breadth, 2026-10-20): a universe's line under its own name
    ('breadth:50~usp500') answers with the world's records of it (breadth.records), made once - its closes alone, born always, first and
    reach the records' own; every other name is the inner source's, every other question too. The door wraps every source in this, so a
    line of the world is read the same from a tape in a rig and from the store live."""

    def __init__(self, inner):
        self._in, self._lines = inner, {}

    @staticmethod
    @functools.lru_cache(maxsize=None)
    def _line(name):
        """A universe's line under its own name (breadth), or a security's rank in a universe under the rank's spec tagged with the
        security ('rank~usp500(sma:50(dollars))~sAAPL@2018-01-02', 2026-10-21). A pure reading of the string, memoized (2026-10-24: it
        was re-read at every candle fetch of every source - 8 million times in a cold mix run)."""
        import breadth as _br
        import group_facts as _gf
        import indicators as _ind
        import rank as _rk
        if not isinstance(name, str) or ("~u" not in name and "~g" not in name):
            return False
        name, end = _gf.series_end(name)                                     # a place read from its bottom end: the same chip, its other series
        if _br.is_spec(name):
            return end == "top"
        base, tk, _sres = _ind.split_source(name)
        if "~g" in name:                                                     # a group fact, read for a security (2026-10-23): its base tagged with the security
            import group_facts as _gf
            return bool(tk) and _gf.line_of(base) is not None and not _gf.line_of(base)[0]
        return bool(tk) and _rk.is_spec(base)

    def records(self, name):
        if self._line(name):
            if name not in self._lines:
                import breadth as _br
                import indicators as _ind
                import rank as _rk
                import group_facts as _gf
                bare, end = _gf.series_end(name)
                if _br.is_spec(bare):
                    got = _br.records(bare)
                elif "~g" in bare:
                    base, tk, _sres = _ind.split_source(bare)
                    got = _gf.records(base, tk, end)
                else:
                    base, tk, _sres = _ind.split_source(bare)
                    got = _rk.records(base, tk, end)
                self._lines[name] = [r.named(name) for r in got]       # each answers under the series it is read as
            return self._lines[name]
        return self._in.records(name)

    def born(self, name):
        return None if self._line(name) else self._in.born(name)

    def held(self, name, size, t0, t1):
        return None if self._line(name) else self._in.held(name, size, t0, t1)

    def tail(self, name, size, t=None):
        return None if self._line(name) else self._in.tail(name, size, t)

    def held_read(self, name, size):
        return None if self._line(name) else self._in.held_read(name, size)

    def ended(self, name):
        return None if self._line(name) else self._in.ended(name)

    def closes_only(self, name):
        return True if self._line(name) else self._in.closes_only(name)

    def first(self, name, size):
        return Source.first(self, name, size) if self._line(name) else self._in.first(name, size)

    def reach(self, name, k, size, t):
        return Source.reach(self, name, k, size, t) if self._line(name) else self._in.reach(name, k, size, t)

    def finest(self, name):
        return self._in.finest(name)

    def latest(self):
        return self._in.latest()

    def horizon(self):
        return self._in.horizon()


def built_until(src, cal):
    """THE MOMENT NO BUILD OF A SERIES OF `src` READS PAST: the end of the trading day holding its latest moment (the wall clock's, for a
    source with none) - between two trading days the latest moment itself (no candle ends between it and the day before's end). One
    definition: every build's last stretch (_Series) and what a build reads of its records (records_read)."""
    lt = src.latest()
    t = int(lt if lt is not None else XT.now_ns())
    p = XT.parts_at(cal, t)
    return t if p is None else p[3]


def seen_through(s_, at):
    """WHAT A RUN READ OF A SECURITY'S SERIES BEFORE THE MOMENT `at`, AS FAR AS IT WAS SEEN (rule_strategy.Reads._seen_read: a piece's
    identity of its names): the series built to `at`, the candles begun before it, and each one's seen capped (candles.capped). -> (the
    mask of those candles, their capped seen)."""
    at = int(at)
    s_.extend(at)
    on = s_.cols["start"] < at
    return on, _c().capped(s_.cols["seen"][on], s_.cols["end"][on], at)


class Cut:
    """THE ONE CUT: what a series of `name` at `size` built from `src` to the moment `at` reads of its records - the stored candles of the
    trading days k0..k1 that _stored reads from the series' first candle (t0: begins) through the candle holding the last moment before
    `at`, whole, never past built_until (the build's own bound) nor past `bound` (a record cut at a moment: _Cut) - t1, none of them ending
    after it. Each bound is derived when a record asks it (a security's record asks only the moment). What every record answers a read by
    (candles.Record.reads) and what the records together hold (records_read)."""

    def __init__(self, src, name, size, cal, at, bound=None):
        self._src, self.name, self.size, self.cal, self.at, self._bound = src, name, size, cal, int(at), bound

    @functools.cached_property
    def t0(self):
        return begins(self._src, self.name, self.size, self.cal)

    @functools.cached_property
    def t1(self):
        sp = XT.span(self.cal, self.at - 1, self.size)                 # the candle holding the last moment before `at`, whole
        t = min(self.at if sp is None else max(self.at, int(sp[1])), built_until(self._src, self.cal))
        return t if self._bound is None else min(t, int(self._bound))

    @functools.cached_property
    def _ks(self):
        return _read_span(self.cal, self.size, self.t0, self.t1)

    @property
    def k0(self):
        return self._ks[0]

    @property
    def k1(self):
        return self._ks[1]

    def until(self, t):
        """The same cut, no stored candle read past the moment t."""
        return Cut(self._src, self.name, self.size, self.cal, self.at, t if self._bound is None else min(int(t), int(self._bound)))


def records_read(source, name, size, cal, at):
    """WHAT A SERIES' RECORDS HOLD OF IT BEFORE THE MOMENT `at`, AS A SERIES BUILT TO `at` READS THEM - BUILDING NONE: the meaning every
    record's own answer (candles.Record.reads, asked by kept.line_id) holds to, and the rigs' oracle for it. A line's candles are its
    records in the one candle format and nothing else (every source that serves a line - WithLines, basket_strategy's LineSource and
    Served, lineage's - holds none of the world's candles for it and no reply: held and tail are None), and how far each is seen is the
    records' word (cover's seen). So its identity before `at` is its records': the stored candles of the one cut (Cut, read by _stored)
    its candles begun before `at` are made of, each whole, and how far each candle they make was seen, by the build's own rule with the
    one cap (candles.before). Each candle a series built to `at` holds begun before it is reduced from exactly these stored candles, and
    its capped seen is one of these, so whatever moves such a candle moves this; a stored candle of a later candle, or a day seen past the
    cap, moves nothing. It is FINER than the built candles where the reducer passes a stored candle over (outside the session, no close: a
    candle of only such is not built; one's open inside a longer candle) and where the build leaves out a candle under way that reaches
    past the day the series is built through, asked before that day began: conservative, a stage falls where it might have stood.
    -> (the stored candles' columns, each candle's capped seen in the order of their starts)."""
    C = _c()
    src = lines_of(source)
    cut = Cut(src, name, size, cal, at)
    cov = None if cut.t0 is None else _stored(src, name, size, cal, cut.t0, cut.t1)
    if cov is None:
        return C._empty_rows(), np.empty(0, dtype=np.int64)
    return C.before(cov, cut, cal)


def lines_of(source):
    """THE MAKING'S ONE READ OF A SOURCE WITH ITS LINES (WithLines): one per source in a making (kept.making_memo) - every series it builds
    and every line's key it asks (kept.line_id) read the same records, made once; outside a making, one of its own."""
    import kept as KP
    memo = KP.making_memo()
    mk = ("lines", id(source))
    got = memo.get(mk) if memo is not None else None
    if got is None:
        got = WithLines(source)
        if memo is not None:
            memo[mk] = got
    return got


def series_of(source, name, size, cal, since=None):
    """THE SERIES A RUN READS OF `name` AT `size` FROM `source` (its lines the world's: lines_of): one per making (kept.making_memo) - the
    door every piece of the making reads it through and the identity of what a stage read (rule_strategy.Reads) take the one series, so
    how far its candles are seen is read once; outside a making, a series of its own."""
    import kept as KP
    memo = KP.making_memo()
    mk = ("series", id(source), name, size, since)
    got = memo.get(mk) if memo is not None else None
    if got is None:
        got = _Series(lines_of(source), name, size, cal, since)
        if memo is not None:
            memo[mk] = got
    return got


class Door:
    """The only way to read prices: candles that have ended by the clock's now and that the data reaches - one rule at every size."""

    def __init__(self, clock, source, cal):
        self._viewed, self._viewed_at = {}, None             # ONE READ AT A MOMENT (2026-11-04): what is known of a series at a moment is one fact, however many of a rule's lines ask it (a book of six lines asked seven times a decision, 9.26 million reads for 1.32 million decisions)
        self._clock, self._src, self._cal = clock, WithLines(source), cal   # A UNIVERSE'S LINE is the world's, whatever source a run reads its securities from (2026-10-20)
        self._source = source
        self._series = {}
        self._lived = set()                                  # the names whose birth this door's clock has passed (_born)

    def now(self):
        return self._clock.now

    def calendar(self):
        """The exchange calendar (session times are known in advance; no price comes through it)."""
        return self._cal

    def _born(self, name):
        """A name read before it exists is a read of the future. Once this door's clock has passed its birth it is never asked again: the
        clock is this door's alone and only moves forward (Clock), so what it has passed stays passed - the memory is the door's, never a
        series' or a source's, which another run's clock may read."""
        if name in self._lived:
            return
        now = self._clock.now
        b = self._src.born(name)
        if b is not None and now < b:
            raise LookAhead("%s does not exist yet at %s: it exists from %s (the close its members were chosen at)" % (name, XT.wall(now), XT.wall(b)))
        self._lived.add(name)

    def ended(self, name):
        """The moment a name's life ended, once it has by now (Source.ended); None while it lives: a life's end is no fact before it."""
        e = self._src.ended(name)
        return e if e is not None and e <= self._clock.now else None

    def series(self, name, size, since=None):
        """The engine's own build of a series at a size (the run loop's schedule reads it; a strategy reads it only through candles): the
        one its source's making reads (series_of)."""
        key = (name, size, since)
        if key not in self._series:
            self._series[key] = series_of(self._source, name, size, self._cal, since)
        return self._series[key]

    def candles(self, name, size, since=None):
        """The candles of `size` that have ended by now and that the data reaches (from `since`, a moment, when given)."""
        now = self._clock.now
        key = (name, size, since)
        if self._viewed_at != now:
            self._viewed, self._viewed_at = {}, now
        else:
            hit = self._viewed.get(key)
            if hit is not None:
                return hit
        self._born(name)
        s = self.series(name, size, since)
        s.extend(now)
        pre = XT.day_parts(self._cal)[0]
        miss = [k for k in s.missing if int(pre[k]) < now]
        if miss:                                              # NO DATA, NO RESULT: a traded day whose candles of this size cannot be built
            raise NoData("%s %s: no candles of %s can be built - the stored candles they need do not exist" % (name, self._cal.dates[min(miss)], size))
        view = self._viewed[key] = CandleView(s, s.known(now), "%s %s" % (name, size))
        return view

    def so_far(self, name, size):
        """THE CANDLE HOLDING NOW, SO FAR: built by the one reducer from the series' stored candles that had ended by now (the data as it
        stood - a 1-day candle's own record is not there before its end, its 1-minute candles are); None when nothing of it is known yet.
        Its t_end is now, t_close the moment its price ends (the close of its last session, or its own end when that comes first)."""
        self._born(name)
        C = _c()
        now = self._clock.now
        sp = XT.span(self._cal, now, size)
        if sp is None or sp[0] >= now:                                 # a candle begun at or after now: nothing of it is known, whatever the data reaches
            return None
        lim = self._src.reached(name, now, size)                       # as far as the data of the candles read reaches into the trading day holding now
        recs = [_Cut(r, lim, self._cal) for r in self._src.records(name)]
        k0, k1 = C.days_for(self._cal, size, sp[0], now)
        if k1 < k0:
            return None
        got = C.reduce(C.cover(recs, size, self._cal, k0, k1, C.taken_through(now, SESSION), now), size, self._cal, sp[0], now, SESSION)
        i = np.flatnonzero(got["start"] == sp[0])
        if not len(i):
            return None
        c = _dict(got, int(i[0]), self._cal, XT.days_of(self._cal, got["start"]), XT.days_of(self._cal, got["end"] - 1))
        c["date"] = self._cal.session_of(now - 1)[0]
        c["t_end"] = now
        c["t_close"] = XT.price_end(self._cal, sp[1])
        return c

    def finest(self, name):
        """The size of the finest prices there are (Source.finest: below them unknown)."""
        return self._src.finest(name)


def _same(a, b):
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, float) or isinstance(b, float):
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    return a == b


def causal_series(fn, rows, cuts):
    """A series function (rows -> one value per row) run on rows[:k] and on all rows: the first k values must agree. Returns the
    disagreements [(k, index, value on the full data, value on the cut data)] - a causal function has none."""
    full = fn(rows)
    bad = []
    for k in cuts:
        part = fn(rows[:k])
        for i in range(k):
            if not _same(full[i], part[i]):
                bad.append((k, i, full[i], part[i]))
                break
    return bad


def synth_day(cal, date, start, rng, step=0.0015, gaps=False, size="1m"):
    """A session of hand-made candles of `size` (a random walk; gapless: each opens at the last close) and the candle of its whole trading
    day - laid out by the one cut over the regular session (an early close's included)."""
    pts = XT.spans(cal, cal.open(date), cal.close(date), size, SESSION)
    px = start
    out = []
    for s, _e in pts:
        o = px * (1 + rng.gauss(0, step * 3)) if (gaps and rng.random() < 0.02) else px
        c = o * (1 + rng.gauss(0, step))
        h = max(o, c) * (1 + abs(rng.gauss(0, step / 2)))
        l = min(o, c) * (1 - abs(rng.gauss(0, step / 2)))
        out.append({"t": s, "o": o, "h": h, "l": l, "c": c, "v": 100, "vw": (h + l + c) / 3})   # a hand-made candle's VWAP: inside its range
        px = c
    whole = {"date": date, "o": out[0]["o"], "h": max(m["h"] for m in out), "l": min(m["l"] for m in out), "c": out[-1]["c"], "v": 100 * len(out),
             "vw": sum(m["vw"] * m["v"] for m in out) / sum(m["v"] for m in out)}
    return whole, out


def _selftest():
    import random
    import candles as _cndl
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    def raises(fn, exc=LookAhead):
        try:
            fn()
        except exc:
            return True
        return False

    cal = XT.Calendar.xnys()
    rng = random.Random(3)
    DAY, FINE = XT.size_named(1, "day"), XT.size_named(1, "minute")            # the rigs' stored sizes: a trading day's record and Polygon's finest
    dates = cal.dates[cal.index("2024-01-02"):cal.index("2024-01-02") + 8]       # Tue 2 .. Thu 11 January 2024
    days, fine, px = [], [], 100.0
    for d in dates:
        dy, mm = synth_day(cal, d, px, rng)
        days.append(dy)
        fine += mm
        px = dy["c"]
    per = {d: len([m for m in fine if XT.label_at(cal, m["t"]) == d]) for d in dates}
    src = TapeSource({"T": [(DAY, days), (FINE, fine)]})
    midnight = lambda d: XT.stretch(cal, d, d)[1]                                 # the end of trading day d: the next midnight
    clock = Clock(XT.et("2024-01-04", "11:00"))
    door = Door(clock, src, cal)
    v = door.candles("T", DAY)
    chk("at 11:00 on 2024-01-04 the trading-day candles known are those of the 2nd and the 3rd (each ended at the midnight after its day)",
        [r["date"] for r in v] == ["2024-01-02", "2024-01-03"])
    chk("ILLEGAL: reading today's candle at 11:00 raises LookAhead - by date, by index and by a slice reaching it",
        raises(lambda: v.at("2024-01-04")) and raises(lambda: v[2]) and raises(lambda: v[0:3]) and raises(lambda: v[-1:5]))
    vm = door.candles("T", FINE)
    today_m = [r for r in vm if r["date"] == "2024-01-04"]
    chk("at 11:00 the finest candles known run through the 2nd and the 3rd whole and today 09:30 .. 10:59",
        len(vm) == per["2024-01-02"] + per["2024-01-03"] + len(today_m) and XT.wall(today_m[0]["t"]) == "2024-01-04 09:30" and XT.wall(vm[-1]["t"]) == "2024-01-04 10:59", str(len(vm)))
    chk("ILLEGAL: reading past the known finest candles at 11:00 raises LookAhead", raises(lambda: vm[len(vm)]) and raises(lambda: vm[len(vm) + 1]))
    v5 = [r for r in door.candles("T", "5m") if r["date"] == "2024-01-04"]
    chk("5-minute candles counted from the open: 18 of today's have ended by 11:00, the last 10:55-11:00",
        len(v5) == 18 and XT.wall(v5[-1]["t"]) == "2024-01-04 10:55" and XT.wall(v5[-1]["t_end"]) == "2024-01-04 11:00")
    sf = door.so_far("T", DAY)
    tm = [m for m in fine if XT.label_at(cal, m["t"]) == "2024-01-04" and m["t"] < XT.et("2024-01-04", "11:00")]
    chk("the trading day's candle so far at 11:00: built from today's finest candles ended by now (its own record is not there before its end) - the first open, the highest high, the last close",
        sf is not None and abs(sf["o"] - tm[0]["o"]) < 1e-12 and abs(sf["h"] - max(m["h"] for m in tm)) < 1e-12 and abs(sf["c"] - tm[-1]["c"]) < 1e-12
        and sf["t_end"] == clock.now and sf["t_close"] == cal.close("2024-01-04"), str(sf and (sf["o"], sf["c"])))
    # A KEPT RECORD OF THE ASKED SIZE BESIDE THE FINEST (2026-10-31): the candle under way is the finest record's to give
    Q = XT.size_named(15, "minute")
    by15 = {}
    for m in fine:
        s15 = int(XT.span(cal, int(m["t"]), Q)[0])
        by15.setdefault(s15, []).append(m)
    q15 = [{"t": s15, "o": ms[0]["o"], "h": max(x["h"] for x in ms), "l": min(x["l"] for x in ms), "c": ms[-1]["c"], "v": sum(x["v"] for x in ms)} for s15, ms in sorted(by15.items())]   # the rig's minutes carry prices and volume
    src2 = TapeSource({"T": [(DAY, days), (Q, q15), (FINE, fine)]})
    for rec2 in src2.records("T"):
        if rec2.size == Q:
            rec2.exact = True                                                          # a kept record serves asks of its own size alone (candles.StoreRecord)
    clock2 = Clock(XT.et("2024-01-04", "11:07"))
    door2 = Door(clock2, src2, cal)
    sf15 = door2.so_far("T", Q)
    tm15 = [m for m in fine if XT.et("2024-01-04", "11:00") <= m["t"] < XT.et("2024-01-04", "11:07")]
    v15 = [r for r in door2.candles("T", Q) if r["date"] == "2024-01-04"]
    chk("a kept record of the asked size beside the finest: at 11:07 the candle under way (11:00-11:15) is built from the finest candles ended by now - never nothing because the kept record holds the day; the candles known end at 11:00 and are the kept record's own",
        sf15 is not None and abs(sf15["o"] - tm15[0]["o"]) < 1e-12 and abs(sf15["c"] - tm15[-1]["c"]) < 1e-12 and abs(sf15["h"] - max(m["h"] for m in tm15)) < 1e-12
        and len(v15) == 6 and XT.wall(v15[-1]["t"]) == "2024-01-04 10:45" and abs(v15[-1]["c"] - by15[int(XT.et("2024-01-04", "10:45"))][-1]["c"]) < 1e-12, str(sf15 and (sf15["o"], sf15["c"], len(v15))))
    reads = []
    was_reached = src2.reached
    src2.reached = lambda name_, t_: (reads.append(name_), was_reached(name_, t_))[1]
    door5 = Door(Clock(XT.et("2024-01-04", "11:15")), src2, cal)
    chk("A CANDLE BEGUN AT OR AFTER NOW IS NOTHING KNOWN: at the moment one candle ends, the next one holds now; its candle so far is None, and nothing is asked of how far any data reaches to say so",
        door5.so_far("T", Q) is None and reads == [], reads)
    src2.reached = was_reached
    reads_d = []
    was_known = _Series.known
    _Series.known = lambda self_, now_: (reads_d.append(now_), was_known(self_, now_))[1]
    try:
        clock_o = Clock(XT.et("2024-01-04", "11:15"))
        door_o = Door(clock_o, src2, cal)
        v1, v2 = door_o.candles("T", Q), door_o.candles("T", Q)
        one_read = v1 is v2 and len(reads_d) == 1
        row_same = len(v1) > 0 and v1[len(v1) - 1] is v2[len(v2) - 1]
        n_before = len(v1)
        clock_o.advance(XT.et("2024-01-04", "11:30"))
        v3 = door_o.candles("T", Q)
        chk("ONE READ AT A MOMENT: however many lines ask, what is known of a series at a moment is read once and the same candle is one dict; the clock moved, it is read again and holds the candle that has ended since",
            one_read and row_same and v3 is not v1 and len(reads_d) == 2 and len(v3) == n_before + 1, (one_read, row_same, len(reads_d), n_before, len(v3)))
    finally:
        _Series.known = was_known
    clock.advance(cal.close("2024-01-04"))
    chk("at the session's close (16:00) today's trading-day candle is still not known - it ends at midnight",
        raises(lambda: door.candles("T", DAY).at("2024-01-04")))
    clock.advance(midnight("2024-01-04"))
    v = door.candles("T", DAY)
    chk("at midnight it is known, its record's own numbers", v.at("2024-01-04")["h"] == days[2]["h"] and len(v) == 3)
    chk("ILLEGAL: reading tomorrow's candle at midnight raises LookAhead", raises(lambda: v.at("2024-01-05")))
    chk("the clock does not go back", raises(lambda: clock.advance(clock.now - 1), ValueError))
    clock.advance(cal.close("2024-01-05"))
    w = door.candles("T", "1W")
    clock.advance(midnight("2024-01-05"))
    w2 = door.candles("T", "1W")
    chk("the week of 2 .. 5 January is one candle, not known at Friday's close, known at the midnight after it",
        len(w) == 0 and len(w2) == 1 and w2[0]["o"] == days[0]["o"] and w2[0]["c"] == days[3]["c"] and w2[0]["h"] == max(r["h"] for r in days[:4]))
    _e0, em = synth_day(cal, "2025-11-28", 1.0, random.Random(1))
    ce = Clock(XT.et("2025-11-28", "12:59"))
    de = Door(ce, TapeSource({"E": [(FINE, em)]}), cal)
    n_before = len(de.candles("E", "15m"))
    ce.advance(XT.et("2025-11-28", "13:00"))
    chk("an early close: the session's last 15-minute candle (12:45 - 13:00, cut by the close) is known at 13:00, not at 12:59",
        n_before == 13 and len(de.candles("E", "15m")) == 14 and XT.wall(de.candles("E", "15m").last()["t_end"]) == "2025-11-28 13:00", str(n_before))
    tr = Truncated(src, cal, cal.close("2024-01-04"))
    dtr = Door(Clock(cal.close("2024-01-04")), tr, cal)
    chk("the data as it stood at the 4th's close: the trading-day candles of the 2nd and 3rd; every finest candle of the 4th; nothing of the 5th",
        [r["date"] for r in dtr.candles("T", DAY)] == ["2024-01-02", "2024-01-03"] and len([r for r in dtr.candles("T", FINE) if r["date"] == "2024-01-04"]) == per["2024-01-04"]
        and not [r for r in dtr.candles("T", FINE) if r["date"] == "2024-01-05"] and tr.reach("T", cal.index("2024-01-04"), FINE, cal.close("2024-01-04")) == cal.close("2024-01-04")
        and tr.reach("T", cal.index("2024-01-05"), FINE, cal.close("2024-01-05")) < cal.open("2024-01-05"))
    trailing = lambda rows: [None if i < 2 else sum(r["c"] for r in rows[i - 2:i + 1]) / 3 for i in range(len(rows))]
    centered = lambda rows: [None if (i < 1 or i + 1 >= len(rows)) else sum(r["c"] for r in rows[i - 1:i + 2]) / 3 for i in range(len(rows))]
    chk("the causality check passes a trailing 3-day average", causal_series(trailing, days, range(1, len(days) + 1)) == [])
    bad = causal_series(centered, days, range(1, len(days) + 1))
    chk("ILLEGAL: the causality check catches a centered 3-day average (it reads tomorrow's close)", len(bad) > 0, str(bad[:1]))
    d1 = "2024-03-04"
    mh = [{"t": s, "o": 100 + j * 0.01, "h": 100.5 + j * 0.01, "l": 99.5 + j * 0.01, "c": 100.2 + j * 0.01, "v": 100 + (j % 3) * 50, "vw": 100.1 + j * 0.01}
          for j, (s, _e) in enumerate(XT.spans(cal, cal.open(d1), cal.close(d1), FINE, SESSION))]
    vH = Door(Clock(midnight(d1)), TapeSource({"T": [(FINE, mh)]}), cal).candles("T", "1h")
    b0, bl = vH[0], vH[len(vH) - 1]
    first_hour = [r for r in mh if r["t"] < b0["t_end"]]
    w0 = sum(r["vw"] * r["v"] for r in first_hour) / sum(r["v"] for r in first_hour)
    hm = lambda a, b: (XT.wall(a)[11:], XT.wall(b)[11:])
    chk("THE ENGINE'S HOUR CANDLES ARE THE ONE CUT AND THE ONE REDUCER: 7 candles, the first 09:30-10:30 (the open of its first stored candle, the high and low of all of them, the close of its last, volume summed, VWAP = the volume-weighted VWAP of its candles), the last 15:30-16:00",
        len(vH) == 7 and hm(b0["t"], b0["t_end"]) == ("09:30", "10:30") and abs(b0["o"] - 100) < 1e-12 and abs(b0["h"] - max(r["h"] for r in first_hour)) < 1e-9
        and abs(b0["c"] - first_hour[-1]["c"]) < 1e-9 and abs(b0["v"] * 1e6 - sum(r["v"] for r in first_hour)) < 1e-6 and abs(b0["vw"] - w0) < 1e-12 and hm(bl["t"], bl["t_end"]) == ("15:30", "16:00"),
        str((len(vH), b0["vw"], w0)))
    # THE SEAM (rigs at the seams): the door's candles and the candle layer's are one build - weeks, months and hours on the same records,
    # field for field (candles.cover + candles.reduce, the chart's own)
    rng2 = random.Random(9)
    dd = cal.dates[cal.index("2024-02-26"):cal.index("2024-02-26") + 12]          # across a week and a month boundary
    days2, fine2, px2 = [], [], 100.0
    for d in dd:
        dy, mm = synth_day(cal, d, px2, rng2)
        days2.append(dy)
        fine2 += mm
        px2 = dy["c"]
    src2 = TapeSource({"T": [(DAY, days2), (FINE, fine2)]})
    door2 = Door(Clock(midnight(dd[-1])), src2, cal)
    K = ("t", "t_end", "o", "h", "l", "c", "v", "vw")
    pick = lambda c: tuple(round(c[k], 9) if isinstance(c.get(k), float) else c.get(k) for k in K)
    seam = True
    for size in ("1W", "1M", "1h", "15m"):
        k0, k1 = cal.index(dd[0]), cal.index(dd[-1])
        lay = _cndl.reduce(_cndl.cover(src2.records("T"), size, cal, k0, k1, _cndl.NEVER), size, cal, None, None, SESSION)
        want = [pick(_dict(lay, i, cal, XT.days_of(cal, lay["start"]), XT.days_of(cal, lay["end"] - 1))) for i in range(len(lay["start"])) if int(lay["end"][i]) <= midnight(dd[-1])]
        seam &= [pick(c) for c in door2.candles("T", size)] == want and len(want) > 0
    chk("THE SEAM: on the same records every week, month, hour and 15-minute candle the door hands out is the candle layer's, field for field; the ones not ended are the layer's alone", seam)
    # THE SESSION UNDER WAY (2026-10-09; one rule 2026-10-11): the data reaches the end of its newest candle - the door never reads a candle
    # the data has not finished
    d7 = dates[7]
    reach = XT.et(d7, "11:03")                                                    # the feed holds the finest candles through 11:02
    uw = TapeSource({"T": [(DAY, days[:7]), (FINE, [m for m in fine if m["t"] < reach])]})
    k7 = cal.index(d7)
    e7 = int(XT.day_parts(cal)[3][k7])
    chk("the data reaches the end of its newest candle: 11:03 for a session whose finest candles run through 11:02; cut at 10:00, the cut; the days before it whole",
        uw.reach("T", k7, FINE, e7) == reach and Truncated(uw, cal, XT.et(d7, "10:00")).reach("T", k7, FINE, e7) == XT.et(d7, "10:00") and uw.reach("T", k7 - 1, FINE, e7) == _cndl.WHOLE
        and uw.reach("T", k7 + 1, FINE, e7) == _cndl.NEVER)
    # THE REACH AND THE DOOR NEVER DISAGREE (A REACH HAS A READER): over a grid of the two records' ask moments (the 1-day record asked
    # 4 min 25 s short of the day's end or past it; the finest asked short of its last candle's end or past the day's end), and a day held
    # with no candle, for each reader size: reach >= the day's end exactly when the door at that end knows the day's last candle of that
    # size, or the day is known to hold none
    last_fine = [{"t": XT.et(d7, "15:59"), "o": days[7]["c"], "h": days[7]["c"], "l": days[7]["c"], "c": days[7]["c"]}]
    grid, agree = [], True
    for aD in (e7 - 265 * 10 ** 9, e7 + 60 * 10 ** 9):
        for aF in (XT.et(d7, "15:59") + 30 * 10 ** 9, e7 + 60 * 10 ** 9):
            for held_none in (False, True):
                src7 = TapeSource.of_records({"T": [rig_asked_rows(DAY, days[:7] if held_none else days[:8], aD, d7), rig_asked_rows(FINE, [] if held_none else last_fine, aF, d7)]})
                for size in (DAY, FINE):
                    got = Door(Clock(e7), src7, cal).candles("T", size)
                    lastc = got.last() if len(got) else None
                    knows = (lastc is not None and lastc["date"] == d7) or (held_none and {DAY: aD, FINE: aF}[size] > e7)   # by construction: the record that holds the day for that reader, asked past its end
                    said = src7.reach("T", k7, size, e7) >= e7
                    grid.append((aD > e7, aF > e7, held_none, size, said, lastc is not None and lastc["date"] == d7))
                    agree &= said == knows and (held_none or said == (lastc is not None and lastc["date"] == d7))
    chk("THE REACH HAS A READER - THE SEAM: over the ask moments x reader sizes x a day held with no candle, the reach for a size says the day whole exactly when the door at its end knows that size's last candle of it (or it holds none); the 11-21 case - the finest seen past the end, the 1-day short - whole for the finest reader, short for the 1-day one",
        agree and (False, True, False, DAY, False, False) in grid and (False, True, False, FINE, True, True) in grid, str(grid))
    v5 =[r for r in Door(Clock(XT.et(d7, "12:30")), uw, cal).candles("T", "5m") if r["date"] == d7]

    class _Blind:                                                                 # a record blind to the data's edge: every day seen whole
        def __init__(self, r):
            self.r, self.size = r, r.size

        def held(self, k0, k1, takes, want=None, at=None):
            return self.r.held(k0, k1, takes, want, at)

        def read(self, k0, k1, at=None):
            return self.r.read(k0, k1, at)

        def seen(self, k0, k1, held, at=None):
            return np.full(k1 - k0 + 1, _cndl.WHOLE, dtype=np.int64)

        def first(self):
            return self.r.first()

    class Blind(TapeSource):
        def records(self, name):
            return [_Blind(r) for r in TapeSource.records(self, name)]
    blind = Blind({"T": [(DAY, days[:7]), (FINE, [m for m in fine if m["t"] < reach])]})
    v5b = [r for r in Door(Clock(XT.et(d7, "12:30")), blind, cal).candles("T", "5m") if r["date"] == d7]
    chk("THE DOOR AT THE DATA'S EDGE: at 12:30 the session under way's 5-minute candles are known through 10:55 - 11:00; the 11:00 candle holds three of its five finest candles and is not read (a door blind to the edge reads it as ended, its close 11:02's)",
        len(v5) == 18 and v5[-1]["t_end"] == XT.et(d7, "11:00") and len(v5b) == 19 and v5b[-1]["t_end"] == XT.et(d7, "11:05"), (len(v5), len(v5b)))
    # A DAY NOT SEEN WHOLE (2026-10-11): a trading day's record asked before its end holds the day, seen only up to the moment it was asked
    # - its candle has ended at midnight but is not known until the data reaches its end; a week over a day never seen is not known either
    class _Asked:
        def __init__(self, r, k, at):
            self.r, self.size, self.k, self.at = r, r.size, k, at

        def held(self, k0, k1, takes, want=None, at=None):
            return self.r.held(k0, k1, takes, want, at)

        def read(self, k0, k1, at=None):
            return self.r.read(k0, k1, at)

        def seen(self, k0, k1, held, at=None):
            out = self.r.seen(k0, k1, held, at)
            if k0 <= self.k <= k1:
                out[self.k - k0] = min(int(out[self.k - k0]), self.at)
            return out

        def first(self):
            return self.r.first()

    class Asked(TapeSource):
        def __init__(self, recs, k, at):
            TapeSource.__init__(self, recs)
            self.k, self.at = k, at

        def records(self, name):
            return [_Asked(r, self.k, self.at) for r in TapeSource.records(self, name)]
    k3 = cal.index(dates[3])
    half_hour = XT.et(dates[3], "16:30") - cal.close(dates[3])
    early = Asked({"T": [(DAY, days[:4])]}, k3, cal.close(dates[3]) + half_hour)                 # day 4's record seen up to 16:30
    late = Asked({"T": [(DAY, days[:4])]}, k3, midnight(dates[3]) + half_hour)                   # seen again after its midnight
    at_noon = Clock(XT.et(dates[4], "12:00"))
    chk("A DAY NOT SEEN WHOLE: its trading-day candle, ended at midnight, is not known while its record was seen only up to 16:30; known once seen past its end",
        [r["date"] for r in Door(at_noon, early, cal).candles("T", DAY)][-1] == dates[2] and [r["date"] for r in Door(Clock(at_noon.now), late, cal).candles("T", DAY)][-1] == dates[3])
    gap = TapeSource({"T": [(DAY, days[:2] + days[3:5])]})                         # 2 January .. 5 January with the 4th never come
    wk = Door(Clock(midnight(dates[3]) + 7 * 24 * 3600 * XT.NS), Asked({"T": [(DAY, days[:2])]}, k3, 0), cal).candles("T", "1W")
    chk("a week whose last days the data never reached is not known, its end long past", len(wk) == 0 and len(Door(Clock(midnight(dates[4])), gap, cal).candles("T", "1W")) == 1)
    # THE ENGINE READS THE WORLD WHEREVER IT HOLDS THE CANDLE; HOW FAR THE DATA REACHES STAYS THE RECORDS' WORD (2026-11-06, THE NEWEST CANDLE HAS ONE
    # VERSION): a hand world holding the first four trading days at other numbers (the tape's + 1000: a rewrite the world took and the records did not),
    # its records the tape's - the fourth seen up to 16:30 (early) or past its midnight (late)
    import basket_strategy as BS_
    base_ = _Series(TapeSource({"T": [(DAY, days)]}), "T", DAY, cal)
    base_.extend(midnight(dates[-1]))
    wcols = {f: base_.cols[f][:4].copy() for f in base_.cols}
    for f in ("o", "h", "l", "c"):
        wcols[f] = wcols[f] + 1000.0
    wcols["ok"] = np.ones(4, dtype=bool)

    class Held(Asked):
        def held(self, name, size, t0, t1):
            on = (wcols["start"] >= (wcols["start"][0] if t0 is None else int(t0))) & (wcols["end"] <= (wcols["end"][-1] if t1 is None else int(t1)))
            return ({f: v[on] for f, v in wcols.items()}, int(wcols["end"][on][-1])) if on.any() else None
    seen_late = lambda: Held({"T": [(DAY, days)]}, k3, midnight(dates[3]) + half_hour)
    end_all = midnight(dates[-1])
    s_w = _Series(seen_late(), "T", DAY, cal)
    s_w.extend(end_all)
    chk("THE ENGINE READS THE WORLD WHEREVER IT HOLDS THE CANDLE: the four days the world holds are its numbers, the days after them the records'",
        s_w.cols["c"][:4].tolist() == wcols["c"].tolist() and s_w.cols["c"][4:].tolist() == base_.cols["c"][4:].tolist(), s_w.cols["c"].tolist())
    knew = lambda src_: [r["date"] for r in Door(Clock(at_noon.now), src_, cal).candles("T", DAY)][-1]
    chk("...AND HOW FAR THE DATA REACHES STAYS THE RECORDS' WORD: the fourth day held by the world, its record seen only to 16:30 - at noon the next day a run knows the third day last, as the records alone say; seen past its midnight, the fourth",
        knew(Held({"T": [(DAY, days)]}, k3, cal.close(dates[3]) + half_hour)) == dates[2] and knew(seen_late()) == dates[3])
    wrapped = (("with lines", WithLines(seen_late())), ("a basket's line beside", BS_.LineSource(seen_late(), "LINE", [])), ("served", BS_.Served(seen_late(), {})),
               ("cut at a moment", Truncated(seen_late(), cal, end_all)))
    differ = []
    for label, src_ in wrapped:
        s_ = _Series(src_, "T", DAY, cal)
        s_.extend(end_all)
        if s_.cols["c"].tolist() != s_w.cols["c"].tolist() or s_.cols["ok"].tolist() != s_w.cols["ok"].tolist():
            differ.append(label)
    chk("...through every source a run is given: with lines, a basket's line beside, served, cut at a moment - the same candles", not differ, differ)
    # A NAME'S BUILT SERIES IS ONE FACT, KEPT BY WHAT IT READ (2026-11-14): built once from what the world holds, the next series of that name
    # reads it while a run that read it is kept; the world's cells moved, it is built again; how far its days are seen is read fresh every time
    import gc as gc_
    import kept as KP_

    class HeldRead(Held):
        cells = "the cells as laid"

        def held_read(self, name, size):
            return int(wcols["end"][-1]), self.cells

    def build(src_):
        t_ = KP_.tally()
        s_ = _Series(src_, "T", DAY, cal)
        s_.extend(end_all)
        return s_, (t_["series read"], t_["series built"])
    seen_at = lambda at_: HeldRead({"T": [(DAY, days)]}, k3, at_)
    late_at, early_at = midnight(dates[3]) + half_hour, cal.close(dates[3]) + half_hour
    with KP_.holding() as run_holds:                                         # a run made from the series, kept
        b1, n1 = build(seen_at(late_at))
    b2, n2 = build(seen_at(late_at))
    moved = seen_at(late_at)
    moved.cells = "a cell laid again"
    b3, n3 = build(moved)
    b4, n4 = build(seen_at(early_at))                                        # the fourth day's record seen only to 16:30 now, the cells as laid
    del run_holds
    gc_.collect()
    b5, n5 = build(seen_at(late_at))                                         # no run holds it any more
    same = lambda a_, b_, fs: all(a_.cols[f].tolist() == b_.cols[f].tolist() for f in fs)
    k4 = int(np.flatnonzero(b1.cols["start"] < wcols["end"][-1])[-1])         # the fourth day: the last the world holds
    chk("A NAME'S BUILT SERIES IS ONE FACT, KEPT BY WHAT IT READ: built once from what the world holds (built 1); the next series of it reads it (read 1) - the same candles and the same word on what is known; "
        "the world's cells moved under it, built again; read while a run that read it is kept, built again once none is",
        n1 == (0, 1) and n2 == (1, 0) and same(b1, b2, ("start", "c", "ok")) and n3 == (0, 1) and n5 == (0, 1) and same(b1, s_w, ("start", "c", "ok")),
        (n1, n2, n3, n5))
    chk("...HOW FAR ITS DAYS ARE SEEN IS READ FRESH: the cells as laid and the fourth day's record now seen only to 16:30, the series is read (read 1), its candles the same and the fourth day not known - never the word kept with it",
        n4 == (1, 0) and same(b1, b4, ("start", "c")) and bool(b1.cols["ok"][k4]) and not bool(b4.cols["ok"][k4]), (n4, bool(b1.cols["ok"][k4]), bool(b4.cols["ok"][k4])))
    # A SERIES READ AGAIN CARRIES WHAT IT WAS BUILT FROM: two pieces of one making read one series; the second, which builds
    # nothing of it, holds in its record the answers the first was given building it - at the next moment too, and only what it read of
    tape_ = TapeSource({"T": [(DAY, days)], "U": [(DAY, days)]})
    with KP_.holding():
        with answered.recording() as ra_:
            sa_ = series_of(tape_, "T", DAY, cal)
            sa_.extend(end_all)
        with answered.recording() as rb_:
            sb_ = series_of(tape_, "T", DAY, cal)
            sb_.extend(end_all)
            sb_.extend(end_all)
        with answered.recording() as rc_:
            series_of(tape_, "U", DAY, cal).extend(end_all)
    chk("A SERIES READ AGAIN CARRIES WHAT IT WAS BUILT FROM: one series for both pieces of a making; the second built nothing and holds the answers the first was given; a piece reading another name holds that name's alone",
        sa_ is sb_ and ("T", DAY) in ra_.line and rb_.line == ra_.line and set(rc_.line) == {("U", DAY)}, (sa_ is sb_, ra_.line, rb_.line, rc_.line))
    # TWO CLOCKS OVER ONE SERIES: a series is shared by every piece of a making (series_of), so two runs - the second from an earlier start -
    # read one build. What each knows is its own clock's: the later run's reads leave nothing on the series or the source that the earlier
    # one's view reads as known; and a name the later clock has seen born is still unborn to the earlier one
    born_at = XT.stretch(cal, dates[3], dates[3])[0]                             # T exists from the start of the fourth trading day
    tape2_ = TapeSource({"T": [(DAY, days)]}, born={"T": born_at})
    with KP_.holding():
        late_ = Door(Clock(midnight(dates[6])), tape2_, cal)
        early_ = Door(Clock(midnight(dates[3])), tape2_, cal)
        unborn_ = Door(Clock(midnight(dates[1])), tape2_, cal)
        v_late = late_.candles("T", DAY)
        v_early = early_.candles("T", DAY)
        shared = late_.series("T", DAY) is early_.series("T", DAY)
        n_late, n_early = len(v_late), len(v_early)
        past_early = raises(lambda: v_early[n_early]) and raises(lambda: v_early.at(dates[4])) and raises(lambda: v_early[0:n_early + 1])
        late_.candles("T", DAY)                                                  # the later clock read again: nothing it read moves the earlier view's bound
        again_early = len(early_.candles("T", DAY)) == n_early and [r["date"] for r in v_early][-1] == dates[3]
        unborn = raises(lambda: unborn_.candles("T", DAY))
    chk("TWO CLOCKS OVER ONE SERIES: a run at the seventh day's end and one at the fourth's read one shared build - each view bounded by its own moment (7 candles and 4), a read past the earlier one's bound LookAhead by index, by date and by a slice, read again after the later clock still 4; the name the later clock has seen born is unborn to a door at the second day (LookAhead)",
        shared and n_late == 7 and n_early == 4 and past_early and again_early and unborn, (shared, n_late, n_early, past_early, again_early, unborn))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
