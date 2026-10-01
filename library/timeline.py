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
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
MOC_CUTOFF = 10          # minutes before the close: NYSE's market-on-close cutoff (15:50, 12:50 on an early close); Nasdaq's is 15:55, so 15:50 is legal on both
PRE_START, POST_END = "04:00", "20:00"                      # the extended-hours parts of a day (only an extended-hours chart shows them)


class LookAhead(Exception):
    """A read of information that is not known at the clock's now."""


class IllegalOrder(Exception):
    """An order no exchange would accept at the moment it is placed."""


class NoData(Exception):
    """Data the engine or a strategy needs does not exist in the source."""


def inst(t):
    """A whole minute since the epoch (UTC), from an aware datetime or a tz-aware pandas Timestamp."""
    if hasattr(t, "value") and hasattr(t, "tz_convert"):
        return int(t.value // 60_000_000_000)
    return int((t - EPOCH).total_seconds() // 60)


def wall(i):
    """An instant in exchange time, 'YYYY-MM-DD HH:MM'."""
    return (EPOCH + dt.timedelta(minutes=i)).astimezone(ET).strftime("%Y-%m-%d %H:%M")


def et(date, hhmm):
    """The instant of an exchange-time wall clock on a date: et('2025-11-28', '12:50')."""
    y, m, d = map(int, date.split("-"))
    hh, mm = map(int, hhmm.split(":"))
    return inst(dt.datetime(y, m, d, hh, mm, tzinfo=ET))


class Calendar:
    """The exchange's sessions: dates (ISO), open and close instants, in order."""

    def __init__(self, rows):
        rows = sorted(rows)
        self.dates = [r[0] for r in rows]
        self.opens = [r[1] for r in rows]
        self.closes = [r[2] for r in rows]
        self._ix = {d: k for k, d in enumerate(self.dates)}
        self._period_last = {}
        self._parts = {}

    @staticmethod
    @functools.lru_cache(maxsize=1)
    def xnys():
        """The New York Stock Exchange's sessions from 2000 (the exchange_calendars package: holidays and early closes)."""
        import exchange_calendars as xc
        cal = xc.get_calendar("XNYS", start="2000-01-01")
        sch = cal.schedule
        return Calendar([(s.strftime("%Y-%m-%d"), inst(r["open"]), inst(r["close"])) for s, r in sch.iterrows()])

    def has(self, date):
        return date in self._ix

    def index(self, date):
        k = self._ix.get(date)
        if k is None:
            raise KeyError("not a session: %s" % date)
        return k

    def open(self, date):
        return self.opens[self.index(date)]

    def close(self, date):
        return self.closes[self.index(date)]

    def moc_cutoff(self, date):
        return self.close(date) - MOC_CUTOFF

    def overlapping(self, t0, t1):
        """The indices of the sessions with market events in (t0, t1]: those that have not closed by t0 and have opened by t1."""
        k = bisect.bisect_right(self.closes, t0)
        out = []
        while k < len(self.dates) and self.opens[k] <= t1:
            out.append(k)
            k += 1
        return out

    def first_open_after(self, t):
        """The index of the first session whose open is after t."""
        return bisect.bisect_right(self.opens, t)

    def first_cutoff_at_or_after(self, t):
        """The index of the first session whose market-on-close cutoff is not yet past at t."""
        return bisect.bisect_left(self.closes, t + MOC_CUTOFF)

    def parts(self, date):
        """A session day's parts as instants: (the pre-market's start, the open, the close, the after-hours' end) - early closes included."""
        if date not in self._parts:
            self._parts[date] = (et(date, PRE_START), self.open(date), self.close(date), et(date, POST_END))
        return self._parts[date]

    def session_at(self, t):
        """The index of the session in progress at t (open <= t < close), else None."""
        k = bisect.bisect_right(self.opens, t) - 1
        return k if k >= 0 and t < self.closes[k] else None

    def period_last(self, date, res):
        """The last session of the week ('1W', ISO week) or the month ('1M') holding date: its close is when that candle exists."""
        key = (res, _period(date, res))
        if key not in self._period_last:
            for d in self.dates:
                self._period_last[(res, _period(d, res))] = d
        return self._period_last[key]


def cut(cal, t, n):
    """THE ONE CUT: the n-minute candle a minute belongs to, (start, end) in whole minutes since the epoch. A candle
    is n minutes counted from the start of its part of the day - the session from its OPEN, the pre-market from 04:00, the after-hours
    from the close (an early close included) - and the part's end cuts its last candle short; no candle spans two parts or two days. The
    chart's intraday candles (library/candles.py) and the engine's (Door.candles) are this one cut. None for a minute on a day with no
    session."""
    k = cal.session_at(t)
    if k is not None:
        a, b = cal.opens[k], cal.closes[k]
    else:
        date = wall(t)[:10]
        if not cal.has(date):
            return None
        pre, op, cl, post = cal.parts(date)
        a, b = (cl, post) if t >= cl else (pre, op)
    s = a + ((t - a) // n) * n
    return s, min(s + n, b)


def _period(date, res):
    if res == "1W":
        y, w, _ = dt.date.fromisoformat(date).isocalendar()
        return (y, w)
    return date[:7]


class Source:
    """The full data - the engine's own, never handed to a strategy."""

    def daily(self, name):
        raise NotImplementedError

    def minutes(self, name, date):
        raise NotImplementedError

    def sessions(self, name):
        """The sessions the name trades in - the run loop's schedule. The full data: every session with a daily candle."""
        return [r["date"] for r in self.daily(name)]

    def horizon(self):
        """The last instant the data reaches (None: all of it)."""
        return None


class TapeSource(Source):
    """Hand-built data: daily = {name: [candle, ...]}, minutes = {(name, date): [minute, ...]} (a minute's t = its first instant)."""

    def __init__(self, daily=None, minutes=None):
        self._d = daily or {}
        self._m = minutes or {}

    def daily(self, name):
        return self._d.get(name, [])

    def minutes(self, name, date):
        return self._m.get((name, date))


class StoreSource(Source):
    """The app's stores: the day store's settled daily candles and the minute store's regular-session minutes (a month fetched and
    cached on its first ask), read under the ticker the security carried on each day (candles.label_stretches: an ended security
    under a reused ticker, T~YEAR, and a renamed one are fetched by the label they traded under). A session with no minutes is None -
    absent data, never an empty day."""

    def __init__(self):
        self._d = {}
        self._m = {}

    def daily(self, name):
        if name not in self._d:
            import candles as _c
            self._d[name] = [{"date": b["date"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b.get("v"), "vw": b.get("vw")}
                             for b in _c.candles(name, "1D") if not b.get("forming") and b.get("c") is not None and b.get("o") is not None]
        return self._d[name]

    def minutes(self, name, date):
        key = (name, date[:7])
        if key not in self._m:
            import calendar as _cal
            import candles as _c
            import polygon_minute as _pm
            y, m = int(date[:4]), int(date[5:7])
            rows = []
            for lab, a_, b_ in _c.label_stretches(name, "%04d-%02d-01" % (y, m), "%04d-%02d-%02d" % (y, m, _cal.monthrange(y, m)[1])):
                rows += _pm.bars_range(lab, a_, b_, rth=True)       # by the ticker the security carried on each day (the identity ledger)
            by = {}
            for r in rows:
                t = int(r["t"] // 60000)
                d = wall(t)[:10]
                by.setdefault(d, []).append({"t": t, "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"], "v": r.get("v"), "vw": r.get("vw")})
            self._m[key] = by
        rows = self._m[key].get(date)
        return rows if rows else None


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

    def horizon(self):
        return self._cut

    def minutes(self, name, date):
        if self._cal.open(date) >= self._cut:
            return None
        rows = self._s.minutes(name, date)
        if rows is None:
            return None
        rows = [r for r in rows if r["t"] + 1 <= self._cut]
        return rows or None


class Clock:
    """Now. It only moves forward."""

    def __init__(self, now):
        self.now = now

    def advance(self, t):
        if t < self.now:
            raise ValueError("the clock does not go back: %s -> %s" % (wall(self.now), wall(t)))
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
        if res == "1D":
            rows, known = self._daily_of(name)
            return CandleView(rows, bisect.bisect_right(known, now), "%s 1D" % name, self._known_date)
        if res in ("1W", "1M"):
            if (name, res) not in self._periods:
                import polygon_minute as _pm
                rows, _ = self._daily_of(name)
                span = {}
                for r in rows:
                    p = _period(r["date"], res)
                    span.setdefault(p, [r["date"], r["date"]])[1] = r["date"]
                out = [{"_p": c["key"], "date": span[c["key"]][0], "last": span[c["key"]][1], "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": c["v"], "vw": c["vw"]}
                       for c in _pm.bucket_ohlc(rows, lambda r: _period(r["date"], res))]   # THE ONE REDUCER - the chart's weeks and months (candles._resample)
                known = [self._cal.close(self._cal.period_last(c["date"], res)) for c in out]
                self._periods[(name, res)] = (out, known)
            out, known = self._periods[(name, res)]
            return CandleView(out, bisect.bisect_right(known, now), "%s %s" % (name, res))
        n_min = _res_minutes(res)
        if day is None:
            raise ValueError("an intraday candle needs its session: candles(name, %r, day=...)" % res)
        op = self._cal.open(day)
        if op >= now:
            raise LookAhead("%s %s: the session of %s has not begun at %s" % (name, res, day, wall(now)))
        key = (name, res, day)
        if key not in self._blocks:
            rows = self._src.minutes(name, day)
            if rows is None:
                raise NoData("%s: no minutes for %s" % (name, day))
            if n_min == 1:
                blocks = [dict(r, t_end=r["t"] + 1) for r in rows]
            else:
                import polygon_minute as _pm
                ends = {}
                for r in rows:
                    a_, b_ = cut(self._cal, r["t"], n_min)
                    ends[a_] = b_
                blocks = [{"t": c["key"], "t_end": ends[c["key"]], "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": c["v"], "vw": c["vw"]}
                          for c in _pm.bucket_ohlc(rows, lambda r: cut(self._cal, r["t"], n_min)[0])]   # THE ONE CUT and THE ONE REDUCER - the chart's
            self._blocks[key] = (blocks, [b["t_end"] for b in blocks])
        blocks, known = self._blocks[key]
        return CandleView(blocks, bisect.bisect_right(known, now), "%s %s %s" % (name, res, day))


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

    cal = Calendar.xnys()
    chk("the calendar: 2018-05-09 opens 09:30 and closes 16:00 exchange time; 2025-11-28 closes early at 13:00 and its market-on-close cutoff is 12:50; 2025-12-25 is no session",
        wall(cal.open("2018-05-09")) == "2018-05-09 09:30" and wall(cal.close("2018-05-09")) == "2018-05-09 16:00" and wall(cal.close("2025-11-28")) == "2025-11-28 13:00"
        and wall(cal.moc_cutoff("2025-11-28")) == "2025-11-28 12:50" and not cal.has("2025-12-25"))
    rng = random.Random(3)
    dates = cal.dates[cal.index("2024-01-02"):cal.index("2024-01-02") + 8]       # Tue 2 .. Thu 11 January 2024
    daily = []; mins = {}; px = 100.0
    for d in dates:
        dy, mm = _synth_day(cal, d, px, rng)
        daily.append(dy); mins[("T", d)] = mm; px = dy["c"]
    src = TapeSource({"T": daily}, mins)
    clock = Clock(et("2024-01-04", "11:00")); door = Door(clock, src, cal)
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
    chk("at 11:00 today's minutes known are 09:30 .. 10:59 (90 of them)", len(vm) == 90 and wall(vm[-1]["t"]) == "2024-01-04 10:59")
    chk("ILLEGAL: reading the 11:00 minute or the 11:01 minute at 11:00 raises LookAhead", raises(lambda: vm[90]) and raises(lambda: vm[91]))
    v5 = door.candles("T", "5m", day="2024-01-04")
    chk("five-minute candles aligned to the open: 18 have ended by 11:00, the last spans 10:55-11:00", len(v5) == 18 and wall(v5[-1]["t"]) == "2024-01-04 10:55" and wall(v5[-1]["t_end"]) == "2024-01-04 11:00")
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
    ce = Clock(et("2025-11-28", "12:59")); de = Door(ce, TapeSource({"E": early}), cal)
    n_before = len(de.candles("E", "1D")); ce.advance(et("2025-11-28", "13:00"))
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
    hm = lambda ab: (wall(ab[0])[11:], wall(ab[1])[11:])
    c60 = [hm(x) for x in sorted({cut(cal, t, 60) for t in range(op1, cl1)})]
    c120 = [hm(x) for x in sorted({cut(cal, t, 120) for t in range(op1, cl1)})]
    ope, cle = cal.open("2025-11-28"), cal.close("2025-11-28")
    e60 = [hm(x) for x in sorted({cut(cal, t, 60) for t in range(ope, cle)})]
    chk("THE ONE CUT BY HAND: an hour candle is counted from the open - 09:30-10:30 ... 14:30-15:30, then 15:30-16:00 cut by the close; two hours 09:30-11:30 ... 15:30-16:00; an early close ends 12:30-13:00; the pre-market is cut from 04:00 (its last 09:00-09:30), the after-hours from the close; a day with no session has none",
        c60 == [("09:30", "10:30"), ("10:30", "11:30"), ("11:30", "12:30"), ("12:30", "13:30"), ("13:30", "14:30"), ("14:30", "15:30"), ("15:30", "16:00")]
        and c120 == [("09:30", "11:30"), ("11:30", "13:30"), ("13:30", "15:30"), ("15:30", "16:00")] and e60[-1] == ("12:30", "13:00") and len(e60) == 4
        and hm(cut(cal, op1 - 1, 60)) == ("09:00", "09:30") and hm(cut(cal, et(d1, "04:00"), 60)) == ("04:00", "05:00") and hm(cut(cal, cl1 + 5, 60)) == ("16:00", "17:00")
        and hm(cut(cal, cle + 5, 60)) == ("13:00", "14:00") and cut(cal, et("2024-03-02", "10:00"), 60) is None, str((c60, c120, e60)))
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

    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
