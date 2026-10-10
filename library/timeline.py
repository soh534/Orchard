"""THE TIMELINE (2026-09-30). The engine's time and its ONE DOOR to prices.

  Calendar  the exchange's sessions from ONE source, the exchange_calendars package (XNYS): each session's open and close, early closes
            included. An instant is a whole minute counted from the epoch in UTC; `wall` shows it in exchange time.
  Clock     "now"; it only moves forward.
  Door      the only way a strategy or an indicator reads prices. It hands out candles of any size that have CLOSED by now: a daily candle
            exists from its session's close, a minute candle from the end of its minute, an N-minute candle from the end of its block
            (blocks aligned to the session open), a week or a month from the close of the last session of that week or month. A read
            past now raises LookAhead, inside the function, whatever the caller meant. A session that has not begun has no minutes yet:
            asking for them is asking for the future.
  Source    the full data, the engine's own and never handed to a strategy: the day store's settled daily candles and the minute store's
            regular-session minutes (StoreSource), hand-built tapes for the rigs (TapeSource), and the data cut at an instant for the
            causality check (Truncated).
  causal_series  runs a series function on the data cut at k and on the full data: the first k values must agree - a leak is caught.

Run: python timeline.py"""
import bisect
import datetime as dt
import functools
import sys

import numpy as np

import exchange_time as XT

class LookAhead(Exception):
    """A read of information that is not known at the clock's now."""


class IllegalOrder(Exception):
    """An order no exchange would accept at the moment it is placed."""


class NoData(Exception):
    """Data the engine or a strategy needs does not exist in the source."""


_BAR_FIELDS = ("o", "h", "l", "c", "v", "vw")


class Bars:
    """A STRETCH OF CANDLES AS COLUMNS (2026-10-08, step 4 - the engine on the one read): t (whole minutes since the epoch, each candle's
    first instant), o h l c v vw (float64; NaN = no value) - the one accessor's columns (candles.rows), sliced, never a Python object per
    candle. A source hands a session's 1-minute candles this way; the matcher reads a block's extremes from slices and makes a row only for
    a candle it resolves alone (row); the door assembles larger candles from them by the one assembler (candles.assemble)."""
    __slots__ = ("t",) + _BAR_FIELDS

    def __init__(self, t, o, h, l, c, v=None, vw=None):
        n = len(t)
        self.t = np.asarray(t, dtype=np.int64)
        col = lambda x: np.full(n, np.nan) if x is None else np.asarray(x, dtype=np.float64)
        self.o, self.h, self.l, self.c, self.v, self.vw = (col(x) for x in (o, h, l, c, v, vw))

    @classmethod
    def of(cls, cols):
        """The one accessor's columns (candles.rows: start and end in nanoseconds) as the engine's bars. STEP 4 OWES THIS: the engine still
        counts time in whole minutes (t) - the door through the accessor counts it in the accessor's own moments."""
        return cls(cols["start"] // (60 * XT.NS), cols["o"], cols["h"], cols["l"], cols["c"], cols["v"], cols["vw"])

    @classmethod
    def from_rows(cls, rows):
        """Rows of {t, o, h, l, c[, v, vw]} (a tape, a basket's line, a rig) as columns; None is NaN."""
        f = lambda k: np.array([np.nan if r.get(k) is None else float(r[k]) for r in rows], dtype=np.float64)
        return cls([int(r["t"]) for r in rows], f("o"), f("h"), f("l"), f("c"), f("v"), f("vw"))

    def __len__(self):
        return len(self.t)

    def take(self, i, j):
        """The candles i..j-1 (views of the same columns)."""
        b = Bars.__new__(Bars)
        b.t = self.t[i:j]
        for k in _BAR_FIELDS:
            setattr(b, k, getattr(self, k)[i:j])
        return b

    def between(self, lo, hi):
        """The 1-minute candles that begin at or after lo and end by hi (whole minutes: a candle at t ends at t + 1)."""
        i = int(np.searchsorted(self.t, lo, side="left"))
        j = int(np.searchsorted(self.t, hi - 1, side="right"))
        return self.take(i, max(i, j))

    def row(self, i):
        """One candle as a dict (None = no value) - made only where one candle is resolved alone."""
        nn = lambda x: None if x != x else float(x)
        return {"t": int(self.t[i]), "o": nn(self.o[i]), "h": nn(self.h[i]), "l": nn(self.l[i]), "c": nn(self.c[i]), "v": nn(self.v[i]), "vw": nn(self.vw[i])}

    def cols_ms(self):
        """The candle layer's column form (t in epoch-ms): candles.assemble's input."""
        return {"t": self.t * 60000, **{k: getattr(self, k) for k in _BAR_FIELDS}}


class Source:
    """The full data - the engine's own, never handed to a strategy."""

    def daily(self, name):
        raise NotImplementedError

    def minutes(self, name, date):
        """The session's regular 1-minute candles as Bars (in time order); None when the name has none that session - absent data,
        never an empty session."""
        raise NotImplementedError

    def sessions(self, name):
        """The settled sessions the name traded in: every session with a daily candle. The session under way is the run loop's to add
        (simulate._live: under_way, asked when the strategy decides inside a session)."""
        return [r["date"] for r in self.daily(name)]

    def under_way(self, name):
        """THE SESSION UNDER WAY (2026-10-09): (its date, the instant the name's data of it reaches - the end of the last minute held) for
        a session the name has minutes in and no settled day yet; None when everything it holds is settled. Polygon's feed sends a
        session's minutes in time order, so every minute before the last one held has arrived: a candle of that session is known once
        it has ended AND the data reaches its end (the door), never a candle the feed has not finished."""
        return None

    def horizon(self):
        """The last instant the data reaches (None: all of it)."""
        return None

    def born(self, name):
        """THE MOMENT THE SERIES EXISTS (2026-10-08: model the world, then make wrong impossible): the instant from which
        `name` is information at all - a basket chosen at a close exists from that close (library/selection.py: its members are a
        fact born there); None: always. The door refuses it before then, as it refuses a candle not closed; the run loop decides only
        from then (simulate). Its past, read from then on, is ordinary history."""
        return None

    def closes_only(self, name):
        """True for a series that has its closes alone (a cluster's line - library/basket_strategy.py): its weeks and months are
        assembled from the closes (candles.period_candles closes_only)."""
        return False


class TapeSource(Source):
    """Hand-built data: daily = {name: [candle, ...]}, minutes = {(name, date): [minute, ...]} (a minute's t = its first instant);
    closes_only = the names that have their closes alone."""

    def __init__(self, daily=None, minutes=None, closes_only=(), born=None):
        self._d = daily or {}
        self._m = minutes or {}
        self._mb = {}                                      # (name, date) -> the session's rows as Bars, made once
        self._uw = {}                                      # name -> its session under way (under_way), worked out once
        self._co = set(closes_only)
        self._born = dict(born or {})                      # name -> the instant it exists from

    def closes_only(self, name):
        return name in self._co

    def born(self, name):
        return self._born.get(name)

    def daily(self, name):
        return self._d.get(name, [])

    def minutes(self, name, date):
        k = (name, date)
        if k not in self._mb:
            rows = self._m.get(k)
            self._mb[k] = Bars.from_rows(rows) if rows else None
        return self._mb[k]

    def under_way(self, name):
        """A session the tape gives minutes and no daily candle, after its last daily candle: the session under way, as far as its minutes
        go."""
        if name not in self._uw:
            ds = [r["date"] for r in self.daily(name)]
            later = sorted(d for (n, d) in self._m if n == name and self._m[(n, d)] and (not ds or d > ds[-1]))
            self._uw[name] = (later[-1], int(self.minutes(name, later[-1]).t[-1]) + 1) if later else None
        return self._uw[name]


class StoreSource(Source):
    """The app's stores: the day store's settled daily candles and the security's regular-session 1-minute candles (the one
    accessor, candles.rows - a month read on its first ask), under the ticker the security carried on each day (an ended security under a reused
    ticker, T~YEAR, and a renamed one are read by the label they traded under). A session with no minutes is None - absent data, never
    an empty day."""

    def __init__(self):
        self._d = {}
        self._m = {}
        self._uw = {}

    def daily(self, name):
        if name not in self._d:
            import candles as _c
            self._d[name] = [{"date": b["date"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b.get("v"), "vw": b.get("vw")}
                             for b in _c.candles(name, "1D", forming=False) if b.get("c") is not None and b.get("o") is not None]   # THE SETTLED READ: the feed is never asked for today
        return self._d[name]

    def minutes(self, name, date):
        key = (name, date[:4])
        if key not in self._m:
            import candles as _c
            y = date[:4]
            cal = XT.Calendar.xnys()
            cols = _c.rows(name, "1m", *XT.stretch(cal, y + "-01-01", y + "-12-31"))   # THE SECURITY's 1-minute candles of the session - the one accessor, a year at a time (identity, splits)
            by = {}
            if len(cols["start"]):
                ks = XT.days_of(cal, cols["start"])
                whole = Bars.of(cols)
                starts = np.flatnonzero(np.r_[True, ks[1:] != ks[:-1]])
                for a, b in zip(starts.tolist(), np.r_[starts[1:], len(ks)].tolist()):
                    by[cal.dates[ks[a]]] = whole.take(a, b)   # a session: a slice of the year's columns
            self._m[key] = by
        return self._m[key].get(date)

    def under_way(self, name):
        """Today's session when the name has minutes in it (the feed's, candles.today_minutes) and its day has not settled in the store."""
        if name not in self._uw:                       # as read by this source (one run): the feed's minutes at that moment - the feed alone, never the archive (no month is asked for it)
            import candles as _c
            today, cal = XT.today(), XT.Calendar.xnys()
            ds = self.daily(name)
            last = None
            if cal.has(today) and not (ds and ds[-1]["date"] >= today):
                op, cl = cal.open(today), cal.close(today)
                ts = [int(r["t"]) // 60000 for r in _c.today_minutes(name) if r.get("t") is not None]
                ts = [t for t in ts if op <= t < cl]                   # the regular session's minutes, as the source's minutes are
                last = max(ts) if ts else None
            self._uw[name] = (today, last + 1) if last is not None else None
        return self._uw[name]


class Truncated(Source):
    """The data as it stood at an instant: daily candles closed by then, minutes ended by then."""

    def __init__(self, src, cal, cut):
        self._s, self._cal, self._cut = src, cal, cut

    def daily(self, name):
        return [r for r in self._s.daily(name) if self._cal.close(r["date"]) <= self._cut]

    def sessions(self, name):
        """The sessions the name has traded in by the cut: the one under way at the cut included - its minutes so far are known, its
        daily candle is not."""
        return [r["date"] for r in self._s.daily(name) if self._cal.open(r["date"]) < self._cut]

    def under_way(self, name):
        """The session under way at the cut: a settled day the cut falls inside (its minutes ended by the cut), or the source's own session
        under way - its data reaching the earlier of its last minute and the cut."""
        u = self._s.under_way(name)
        if u is not None and self._cal.open(u[0]) < self._cut:
            return u[0], min(u[1], self._cut)
        return None

    def horizon(self):
        return self._cut

    def closes_only(self, name):
        return self._s.closes_only(name)

    def born(self, name):
        return self._s.born(name)

    def minutes(self, name, date):
        if self._cal.open(date) >= self._cut:
            return None
        bars = self._s.minutes(name, date)
        if bars is None:
            return None
        bars = bars.take(0, int(np.searchsorted(bars.t, self._cut - 1, side="right")))   # the minutes ended by the cut
        return bars if len(bars) else None


class Clock:
    """Now. It only moves forward."""

    def __init__(self, now):
        self.now = now

    def advance(self, t):
        if t < self.now:
            raise ValueError("the clock does not go back: %s -> %s" % (XT.wall(self.now), XT.wall(t)))
        self.now = t


class CandleView:
    """The candles of one series that have closed by now. Index, slice, iterate - within the known; any reach past it is LookAhead."""

    __slots__ = ("_rows", "_n", "_what", "_by_date", "_known_of")

    def __init__(self, rows, n, what, known_of=None):
        self._rows, self._n, self._what = rows, n, what
        self._by_date = None
        self._known_of = known_of                               # date -> the instant that candle exists (for at())

    def __len__(self):
        return self._n

    def _past(self, i):
        return LookAhead("%s: candle %d of %d known - not known yet" % (self._what, i, self._n))

    def __getitem__(self, i):
        n = self._n
        if isinstance(i, slice):
            a, b, s = i.start, i.stop, i.step
            if b is not None and ((b >= 0 and b > n) or (b < 0 and b + n > n)):
                raise self._past(b)
            if a is not None and a >= 0 and a > n:
                raise self._past(a)
            return self._rows[:n][i]
        if i < 0:
            i += n
            if i < 0:
                raise IndexError("%s: index before the first candle" % self._what)
        if i >= n:
            raise self._past(i)
        return self._rows[i]

    def __iter__(self):
        for k in range(self._n):
            yield self._rows[k]

    def last(self):
        if self._n == 0:
            raise IndexError("%s: no candle known yet" % self._what)
        return self._rows[self._n - 1]

    def at(self, date):
        """The candle of a session date. Not yet closed: LookAhead. Closed but absent: KeyError (the name did not trade)."""
        if self._by_date is None:
            self._by_date = {r.get("date"): k for k, r in enumerate(self._rows)}
        k = self._by_date.get(date)
        if k is not None and k >= self._n:
            raise LookAhead("%s: the candle of %s is not closed yet" % (self._what, date))
        if k is None:
            if self._known_of is not None and self._known_of(date) is not None and self._known_of(date) > self._known_of(None):
                raise LookAhead("%s: the candle of %s is not closed yet" % (self._what, date))
            raise KeyError("%s: no candle for %s" % (self._what, date))
        return self._rows[k]


def _res_minutes(res):
    if res.endswith("m") and res[:-1].isdigit() and int(res[:-1]) >= 1:
        return int(res[:-1])
    raise ValueError("a candle size is 1D, 1W, 1M or Nm: %r" % res)


class Door:
    """The only way to read prices: candles closed by the clock's now."""

    def __init__(self, clock, source, cal):
        self._clock, self._src, self._cal = clock, source, cal
        self._daily = {}
        self._periods = {}
        self._blocks = {}

    def now(self):
        return self._clock.now

    def calendar(self):
        """The exchange calendar (session times are known in advance; no price comes through it)."""
        return self._cal

    def _daily_of(self, name):
        if name not in self._daily:
            rows = self._src.daily(name)
            self._daily[name] = (rows, [self._cal.close(r["date"]) for r in rows])
        return self._daily[name]

    def _known_date(self, date):
        """The instant a session's candle exists; None for the clock (at's comparison)."""
        if date is None:
            return self._clock.now
        return self._cal.close(date) if self._cal.has(date) else None

    def candles(self, name, res="1D", day=None):
        now = self._clock.now
        b = self._src.born(name)
        if b is not None and now < b:
            raise LookAhead("%s does not exist yet at %s: it exists from %s (the close its members were chosen at)" % (name, XT.wall(now), XT.wall(b)))
        if res == "1D":
            rows, known = self._daily_of(name)
            return CandleView(rows, bisect.bisect_right(known, now), "%s 1D" % name, self._known_date)
        if res in ("1W", "1M"):
            if (name, res) not in self._periods:
                import candles as _c
                rows, _ = self._daily_of(name)
                out = _c.period_candles(rows, res, closes_only=self._src.closes_only(name))   # THE ONE PERIOD ASSEMBLER - the chart's weeks and months (dateStart .. date)
                known = [self._cal.close(self._cal.period_last(c["date"], res)) for c in out]   # a week exists at the close of the calendar's last session of it, not of the name's last bar
                self._periods[(name, res)] = (out, known)
            out, known = self._periods[(name, res)]
            return CandleView(out, bisect.bisect_right(known, now), "%s %s" % (name, res))
        n_min = _res_minutes(res)
        if day is None:
            raise ValueError("an intraday candle needs its session: candles(name, %r, day=...)" % res)
        op = self._cal.open(day)
        if op >= now:
            raise LookAhead("%s %s: the session of %s has not begun at %s" % (name, res, day, XT.wall(now)))
        key = (name, res, day)
        if key not in self._blocks:
            bars = self._src.minutes(name, day)
            if bars is None:
                raise NoData("%s: no minutes for %s" % (name, day))
            if n_min == 1:
                blocks = [dict(bars.row(i), t_end=int(bars.t[i]) + 1) for i in range(len(bars))]
            else:
                import candles as _c
                blocks = _c.assemble(bars.cols_ms(), n_min, closes_only=self._src.closes_only(name))   # THE ONE MINUTE ASSEMBLER - the chart's (the source's minutes are whole minutes)   # THE ONE CUT and THE ONE REDUCER - the chart's
            self._blocks[key] = (blocks, [b["t_end"] for b in blocks])
        blocks, known = self._blocks[key]
        u = self._src.under_way(name)
        lim = min(now, u[1]) if u is not None and u[0] == day else now     # the session under way: a candle is known once the data reaches its end
        return CandleView(blocks, bisect.bisect_right(known, lim), "%s %s %s" % (name, res, day))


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


def _synth_day(cal, date, start, rng, step=0.0015, gaps=False):
    """A session of hand-made minutes (a random walk; gapless: each minute opens at the last close) and its daily candle."""
    op, cl = cal.open(date), cal.close(date)
    px = start; mins = []
    for t in range(op, cl):
        o = px * (1 + rng.gauss(0, step * 3)) if (gaps and rng.random() < 0.02) else px
        c = o * (1 + rng.gauss(0, step))
        h = max(o, c) * (1 + abs(rng.gauss(0, step / 2))); l = min(o, c) * (1 - abs(rng.gauss(0, step / 2)))
        mins.append({"t": t, "o": o, "h": h, "l": l, "c": c, "v": 100, "vw": (h + l + c) / 3})   # a hand-made minute's VWAP: inside its range
        px = c
    day = {"date": date, "o": mins[0]["o"], "h": max(m["h"] for m in mins), "l": min(m["l"] for m in mins), "c": mins[-1]["c"], "v": 100 * len(mins),
           "vw": sum(m["vw"] * m["v"] for m in mins) / sum(m["v"] for m in mins)}
    return day, mins


def _selftest():
    import random
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    cal = XT.Calendar.xnys()
    rng = random.Random(3)
    dates = cal.dates[cal.index("2024-01-02"):cal.index("2024-01-02") + 8]       # Tue 2 .. Thu 11 January 2024
    daily = []; mins = {}; px = 100.0
    for d in dates:
        dy, mm = _synth_day(cal, d, px, rng)
        daily.append(dy); mins[("T", d)] = mm; px = dy["c"]
    src = TapeSource({"T": daily}, mins)
    clock = Clock(XT.et("2024-01-04", "11:00")); door = Door(clock, src, cal)
    v = door.candles("T", "1D")

    def raises(fn, exc=LookAhead):
        try:
            fn()
        except exc:
            return True
        return False

    chk("at 11:00 on 2024-01-04 the daily candles known are those of the 2nd and the 3rd; the last is the 3rd",
        len(v) == 2 and v[-1]["date"] == "2024-01-03" and [r["date"] for r in v] == ["2024-01-02", "2024-01-03"])
    chk("ILLEGAL: reading today's daily candle at 11:00 raises LookAhead - by date, by index and by a slice reaching it",
        raises(lambda: v.at("2024-01-04")) and raises(lambda: v[2]) and raises(lambda: v[0:3]) and raises(lambda: v[-1:5]))
    vm = door.candles("T", "1m", day="2024-01-04")
    chk("at 11:00 today's minutes known are 09:30 .. 10:59 (90 of them)", len(vm) == 90 and XT.wall(vm[-1]["t"]) == "2024-01-04 10:59")
    chk("ILLEGAL: reading the 11:00 minute or the 11:01 minute at 11:00 raises LookAhead", raises(lambda: vm[90]) and raises(lambda: vm[91]))
    v5 = door.candles("T", "5m", day="2024-01-04")
    chk("five-minute candles aligned to the open: 18 have ended by 11:00, the last spans 10:55-11:00", len(v5) == 18 and XT.wall(v5[-1]["t"]) == "2024-01-04 10:55" and XT.wall(v5[-1]["t_end"]) == "2024-01-04 11:00")
    clock.advance(cal.close("2024-01-04"))
    v = door.candles("T", "1D")
    chk("at the close (16:00) today's daily candle exists, equal to its minutes gathered", v.at("2024-01-04")["h"] == max(m["h"] for m in mins[("T", "2024-01-04")]) and len(v) == 3)
    chk("ILLEGAL: reading tomorrow's candle at today's close raises LookAhead; so does asking for tomorrow's minutes (its session has not begun)",
        raises(lambda: v.at("2024-01-05")) and raises(lambda: door.candles("T", "1m", day="2024-01-05")))
    chk("the clock does not go back", raises(lambda: clock.advance(clock.now - 1), ValueError))
    w = door.candles("T", "1W")
    clock.advance(cal.close("2024-01-05"))
    w2 = door.candles("T", "1W")
    chk("the week of 2 .. 5 January is one candle, not known at Thursday's close, known at Friday's (its last session)",
        len(w) == 0 and len(w2) == 1 and w2[0]["o"] == daily[0]["o"] and w2[0]["c"] == daily[3]["c"] and w2[0]["h"] == max(r["h"] for r in daily[:4]))
    early = [{"date": "2025-11-28", "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0}]
    ce = Clock(XT.et("2025-11-28", "12:59")); de = Door(ce, TapeSource({"E": early}), cal)
    n_before = len(de.candles("E", "1D")); ce.advance(XT.et("2025-11-28", "13:00"))
    chk("an early close: the day after Thanksgiving's candle exists at 13:00, not at 12:59", n_before == 0 and len(de.candles("E", "1D")) == 1)
    tr = Truncated(src, cal, cal.close("2024-01-04"))
    chk("the data as it stood at the 4th's close: three daily candles; the 4th's minutes whole; the 5th's none",
        len(tr.daily("T")) == 3 and len(tr.minutes("T", "2024-01-04")) == 390 and tr.minutes("T", "2024-01-05") is None)
    closes = [r["c"] for r in daily]
    trailing = lambda rows: [None if i < 2 else sum(r["c"] for r in rows[i - 2:i + 1]) / 3 for i in range(len(rows))]
    centered = lambda rows: [None if (i < 1 or i + 1 >= len(rows)) else sum(r["c"] for r in rows[i - 1:i + 2]) / 3 for i in range(len(rows))]
    chk("the causality check passes a trailing 3-day average", causal_series(trailing, daily, range(1, len(daily) + 1)) == [])
    bad = causal_series(centered, daily, range(1, len(daily) + 1))
    chk("ILLEGAL: the causality check catches a centered 3-day average (it reads tomorrow's close)", len(bad) > 0, str(bad[:1]))
    d1 = "2024-03-04"
    op1, cl1 = cal.open(d1), cal.close(d1)
    hm = lambda ab: (XT.wall(ab[0])[11:], XT.wall(ab[1])[11:])
    mh = [{"t": t, "o": 100 + j * 0.01, "h": 100.5 + j * 0.01, "l": 99.5 + j * 0.01, "c": 100.2 + j * 0.01, "v": 100 + (j % 3) * 50, "vw": 100.1 + j * 0.01}
          for j, t in enumerate(range(op1, cl1))]
    dayH = {"date": d1, "o": mh[0]["o"], "h": max(r["h"] for r in mh), "l": min(r["l"] for r in mh), "c": mh[-1]["c"], "v": sum(r["v"] for r in mh)}
    vH = Door(Clock(cl1 + 1), TapeSource({"T": [dayH]}, {("T", d1): mh}), cal).candles("T", "60m", day=d1)
    b0, bl = vH[0], vH[len(vH) - 1]
    w0 = sum(r["vw"] * r["v"] for r in mh[:60]) / sum(r["v"] for r in mh[:60])
    chk("THE ENGINE'S HOUR CANDLES ARE THE CUT AND THE ONE REDUCER: 7 candles, the first 09:30-10:30 (open of its first minute, high and low of its 60, close of its last, volume summed, VWAP = the volume-weighted VWAP of its minutes), the last 15:30-16:00",
        len(vH) == 7 and hm((b0["t"], b0["t_end"])) == ("09:30", "10:30") and abs(b0["o"] - 100) < 1e-12 and abs(b0["h"] - (100.5 + 0.59)) < 1e-9
        and abs(b0["c"] - (100.2 + 0.59)) < 1e-9 and b0["v"] == sum(r["v"] for r in mh[:60]) and abs(b0["vw"] - w0) < 1e-12 and hm((bl["t"], bl["t_end"])) == ("15:30", "16:00"),
        str((len(vH), hm((b0["t"], b0["t_end"])), b0["vw"], w0)))

    # THE SEAM (2026-10-02, rigs at the seams): the chart's candles and the engine's are ONE assembly - weeks, months and hour candles on
    # the same bars, field for field (candles.period_candles / minute_candles both sides; a fork on either side fails here)
    import candles as _cndl
    rng2 = random.Random(9)
    dd = cal.dates[cal.index("2024-02-26"):cal.index("2024-02-26") + 12]          # across a week and a month boundary
    daily2, mins2, px2 = [], {}, 100.0
    for d in dd:
        dy, mm = _synth_day(cal, d, px2, rng2)
        daily2.append(dy); mins2[("T", d)] = mm; px2 = dy["c"]
    door2 = Door(Clock(cal.close(dd[-1]) + 1), TapeSource({"T": daily2}, mins2), cal)
    pick = lambda c, ks: tuple(round(c[k], 9) if isinstance(c.get(k), float) else c.get(k) for k in ks)
    K = ("dateStart", "date", "o", "h", "l", "c", "v", "vw")
    def seam_period(res):                                                       # the engine hands out only the candles CLOSED by now (the week of the 11th and March are not): those are the chart's, field for field
        eng = [pick(a, K) for a in door2.candles("T", res)]
        cht = [pick(b, K) for b in _cndl.period_candles(daily2, res)]
        return len(eng) >= 1 and eng == cht[:len(eng)] and len(cht) == len(eng) + 1
    seam_p = seam_period("1W") and seam_period("1M")
    chart_h = _cndl.minute_candles([dict(r, t=r["t"] * 60000) for r in mins2[("T", dd[3])]], 60)            # the chart reads Polygon's epoch-ms
    eng_h = list(door2.candles("T", "60m", day=dd[3]))
    KH = ("t", "t_end", "o", "h", "l", "c", "v", "vw")
    seam_m = [pick(a, KH) for a in eng_h] == [pick(b, KH) for b in chart_h] and len(eng_h) == 7
    chk("THE SEAM: on the same bars every week, month and hour candle the engine hands out is the chart's, field for field (one assembly: candles.period_candles / minute_candles); the one still open is the chart's alone",
        seam_p and seam_m, str((seam_p, seam_m, len(eng_h), len(chart_h))))
    # THE SESSION UNDER WAY (2026-10-09, after an intraday strategy decided nothing in the session whose candles the chart drew): a session
    # with minutes and no settled day is in the schedule, as far as its data reaches - and the door never reads a candle the data has not finished
    d7 = dates[7]
    reach = XT.et(d7, "11:03")                                                    # the feed holds the minutes through 11:02
    mins_uw = dict(mins)
    mins_uw[("T", d7)] = [m for m in mins[("T", d7)] if m["t"] < reach]
    uw = TapeSource({"T": daily[:7]}, mins_uw)
    tr = Truncated(uw, cal, XT.et(d7, "12:30"))
    chk("a session with minutes and no settled day is the session under way, its data reaching the end of its last minute (11:03) - beside the settled days, which are the sessions; cut at 12:30 the same, cut at 10:00 the cut; a tape whose every session settled has none",
        uw.sessions("T") == dates[:7] and uw.under_way("T") == (d7, reach) and tr.under_way("T") == (d7, reach)
        and Truncated(uw, cal, XT.et(d7, "10:00")).under_way("T") == (d7, XT.et(d7, "10:00")) and TapeSource({"T": daily}, mins).under_way("T") is None
        and TapeSource({"T": daily}, mins).sessions("T") == dates, (uw.sessions("T")[-2:], uw.under_way("T")))

    class Unaware(Truncated):                                                     # the door as it was: no session under way
        def under_way(self, name):
            return None
    v5 = Door(Clock(XT.et(d7, "12:30")), tr, cal).candles("T", "5m", day=d7)
    v5u = Door(Clock(XT.et(d7, "12:30")), Unaware(uw, cal, XT.et(d7, "12:30")), cal).candles("T", "5m", day=d7)
    chk("THE DOOR AT THE DATA'S EDGE: at 12:30 the session under way's 5-minute candles are known through 10:55 - 11:00; the 11:00 candle holds three of its five minutes and is not read (a door blind to the session under way reads it as closed, its close 11:02's)",
        len(v5) == 18 and v5[-1]["t_end"] == XT.et(d7, "11:00") and len(v5u) == 19 and v5u[-1]["t_end"] == XT.et(d7, "11:05"), (len(v5), len(v5u)))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
