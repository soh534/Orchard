"""THE EXCHANGE'S TIME (2026-10-02, split out of timeline.py: the bottom layer every other one reads - the candle layer, the engine, the
stores, the trader, the server). ONE source for every exchange-time fact:

  Calendar      the New York Stock Exchange's sessions from the exchange_calendars package (XNYS): each session's open and close,
                early closes, holidays; the market-on-close cutoff; the parts of a day (pre-market, session, after-hours); the session
                under way at an instant; the last session closed by an instant; the last session of a week or a month.
  inst / wall / et   an instant (a whole minute since the epoch, UTC) from a datetime, shown in exchange time, from an exchange-time
                wall clock.
  at_ms / now / today   a Polygon timestamp (epoch milliseconds) in exchange time; now in exchange time; today's exchange-time date.
  cut           THE ONE CUT: the n-minute candle a minute belongs to.
  period        THE ONE KEY of a week or a month.

Nothing else in the code may compute an exchange-time offset, a session's hours, a holiday, a week or a month key (the 2026-10-02 rule:
the layer that owns a fact is extended, never copied beside).

Run: python exchange_time.py"""
import bisect
import datetime as dt
import functools
import sys
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
MOC_CUTOFF = 10          # minutes before the close: NYSE's market-on-close cutoff (15:50, 12:50 on an early close); Nasdaq's is 15:55, so 15:50 is legal on both
PRE_START = "00:00"
                        # the pre-market from midnight to the open, the after-hours from the close to the next midnight - every trade Polygon
                        # reports on a date belongs to it (prints at 03:59 and 20:00-20:12 exist: 39 of 9.9 million minutes)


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
        self._part_arrays = None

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
            nxt = (dt.date.fromisoformat(date) + dt.timedelta(days=1)).isoformat()
            self._parts[date] = (et(date, PRE_START), self.open(date), self.close(date), et(nxt, PRE_START))
        return self._parts[date]

    def part_arrays(self):
        """Every session day's parts at once (2026-10-08): numpy arrays of the pre-market's start, the open, the close and the after-hours'
        end - parts() for each date, in date order, kept."""
        if self._part_arrays is None:
            import numpy as np
            self._part_arrays = tuple(np.array(x, dtype=np.int64) for x in zip(*[self.parts(d) for d in self.dates]))
        return self._part_arrays

    def last_opened(self, t):
        """The index of the last session whose open is before t (the session under way at t, or the last one if none is), else None."""
        k = bisect.bisect_left(self.opens, t) - 1
        return k if k >= 0 else None

    def last_closed(self, t):
        """The index of the last session whose close is at or before t, else None."""
        k = bisect.bisect_right(self.closes, t) - 1
        return k if k >= 0 else None

    def schedule(self, k0, k1):
        """Sessions k0 .. k1-1 as the page needs them (epoch milliseconds): date, the pre-market's start, the open, the close and the
        after-hours' end - early closes included. The browser reads its sessions from this, never from a calendar of its own."""
        out = []
        for k in range(max(0, k0), min(len(self.dates), k1)):
            pre, op, cl, post = self.parts(self.dates[k])
            out.append({"date": self.dates[k], "pre": pre * 60000, "open": op * 60000, "close": cl * 60000, "post": post * 60000})
        return out

    def session_at(self, t):
        """The index of the session in progress at t (open <= t < close), else None."""
        k = bisect.bisect_right(self.opens, t) - 1
        return k if k >= 0 and t < self.closes[k] else None

    def period_last(self, date, res):
        """The last session of the week ('1W', ISO week) or the month ('1M') holding date: its close is when that candle exists."""
        key = (res, period(date, res))
        if key not in self._period_last:
            for d in self.dates:
                self._period_last[(res, period(d, res))] = d
        return self._period_last[key]


def cut(cal, t, n):
    """THE ONE CUT: the n-minute candle a minute belongs to, (start, end) in whole minutes since the epoch. A candle
    is n minutes counted from the start of its part of the day - the session from its OPEN, the pre-market from midnight, the after-hours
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


def cut_many(cal, t, n, pool=False):
    """THE ONE CUT FOR MANY MINUTES AT ONCE (2026-10-08: the candles of any size built from minute columns): numpy arrays (start, end,
    session index) - cut()'s answer for every minute of `t` (whole minutes since the epoch), rigged equal; a minute outside every part of
    every session day gets index -1 (cut() says None). pool=True: the pre-market and the after-hours are one candle each (the chart's
    collapse)."""
    import numpy as np
    t = np.asarray(t, dtype=np.int64)
    pre, op, cl, post = cal.part_arrays()
    k = np.searchsorted(pre, t, side="right") - 1
    kk = np.clip(k, 0, None)
    inside = (k >= 0) & (t < post[kk])
    early, late = t < op[kk], t >= cl[kk]
    a = np.where(early, pre[kk], np.where(late, cl[kk], op[kk]))
    b = np.where(early, op[kk], np.where(late, post[kk], cl[kk]))
    s = a + ((t - a) // n) * n
    e = np.minimum(s + n, b)
    if pool:
        ext = early | late
        s, e = np.where(ext, a, s), np.where(ext, b, e)
    return s, e, np.where(inside, k, -1)


def period(date, res):
    """THE ONE KEY of a week ('1W': its ISO year and week, '2024-W01' - Monday to Friday) or a month ('1M': '2024-01') holding a date: a
    scalar, so the browser can match two series' candles by it."""
    if res == "1W":
        y, w, _ = dt.date.fromisoformat(date).isocalendar()
        return "%04d-W%02d" % (y, w)
    return date[:7]

NS = 1_000_000_000                                         # nanoseconds in a second: every moment below is a whole nanosecond since the epoch (UTC)
_SIZE_RX = None


class Unit:
    """ONE UNIT OF THE EXCHANGE'S TIME (2026-10-11: a candle's size is only a parameter value - the units are defined here and
    nowhere else). A unit is either a fixed length counted inside a part of the trading day (`length` nanoseconds) or a stretch of the
    calendar made of whole trading days (`days`: which trading days belong to one unit). `within`: the stretch an n-unit candle's count
    starts from - n units are counted from its start and its end cuts the last one short."""

    def __init__(self, name, word, length=None, days=None, within=None):
        self.name, self.word, self.length, self.days, self.within = name, word, length, days, within


def _iso_week(date):
    y, w, _ = dt.date.fromisoformat(date).isocalendar()
    return y * 100 + w


def _iso_year(date):
    return dt.date.fromisoformat(date).isocalendar()[0]


UNITS = {   # the letter a size value ends with -> the unit (a size value is a count and a letter: 10s, 15m, 1h, 1D, 1W, 1M)
    "s": Unit("second", "second", length=NS, within="part"),
    "m": Unit("minute", "minute", length=60 * NS, within="part"),
    "h": Unit("hour", "hour", length=3600 * NS, within="part"),
    "D": Unit("trading day", "day", days=lambda d: d, within=_iso_week),
    "W": Unit("week", "week", days=_iso_week, within=_iso_year),
    "M": Unit("month", "month", days=lambda d: d[:7], within=lambda d: d[:4]),
}   # `word`: the unit as Polygon names a candle's timespan (its aggregates' `timespan`)


def size_named(count, word):
    """The size value of `count` units named by their word (Polygon's timespan: 'minute', 'day'): (1, 'minute') -> '1m'."""
    letter = next((k for k, u in UNITS.items() if u.word == word), None)
    if letter is None:
        raise ValueError("no unit is named %r" % (word,))
    return "%d%s" % (int(count), letter)


def named(size):
    """A size value as (count, its unit's word): '1m' -> (1, 'minute')."""
    n, unit = size_of(size)
    return n, unit.word


def days_of(cal, t):
    """The calendar index of the trading day (a session's whole date in New York time) holding each moment of `t` (nanoseconds), -1 for none - numpy."""
    import numpy as np
    pre, _op, _cl, post = _day_arrays(cal)
    t = np.asarray(t, dtype=np.int64)
    k = np.searchsorted(pre, t, side="right") - 1
    kk = np.clip(k, 0, None)
    return np.where((k >= 0) & (t < post[kk]), k, -1)


def size_of(size):
    """A size value as (count, unit): '15m' -> (15, the minute). Anything else is refused, naming it."""
    global _SIZE_RX
    if _SIZE_RX is None:
        import re
        _SIZE_RX = re.compile(r"([1-9][0-9]*)([A-Za-z])")
    m = _SIZE_RX.fullmatch(size or "")
    if not m or m.group(2) not in UNITS:
        raise ValueError("a candle size is a count and a unit (%s): %r" % (", ".join(sorted(UNITS)), size))
    return int(m.group(1)), UNITS[m.group(2)]


def ns_et(date, hhmm, ss=0):
    """The moment (nanoseconds) of an exchange-time wall clock on a date: ns_et('2025-11-28', '12:50')."""
    return et(date, hhmm) * 60 * NS + ss * NS


def wall_ns(t):
    """A moment (nanoseconds) in exchange time, 'YYYY-MM-DD HH:MM:SS'."""
    return (EPOCH + dt.timedelta(microseconds=t // 1000)).astimezone(ET).strftime("%Y-%m-%d %H:%M:%S")


def _day_arrays(cal):
    """Every trading day's parts in nanoseconds (the pre-market's start, the open, the close, the after-hours' end), kept on the calendar."""
    if getattr(cal, "_ns", None) is None:
        import numpy as np
        pre, op, cl, post = cal.part_arrays()
        cal._ns = tuple(np.asarray(a, dtype=np.int64) * (60 * NS) for a in (pre, op, cl, post))
        cal._ns_groups = {}
    return cal._ns


def parts_ns(cal, date):
    """A trading day's parts as moments (nanoseconds): (the pre-market's start, the open, the close, the after-hours' end)."""
    k = cal.index(date)
    return tuple(int(a[k]) for a in _day_arrays(cal))


def day_parts(cal):
    """Every trading day's parts as numpy arrays of moments (nanoseconds), in calendar order: (the pre-market's start, the open, the
    close, the after-hours' end)."""
    return _day_arrays(cal)


def stretch(cal, first=None, last=None):
    """THE EDGE WHERE A DATE BECOMES TIME: the moments (t0, t1) from the start of the trading day `first` (an ISO date - the next trading
    day when it is none) to the end of the trading day `last` (the one before when it is none); an absent end is open (None). The only
    door from a person's dates (the page's, a ledger's) into moments."""
    import bisect as _b
    pre, _op, _cl, post = _day_arrays(cal)
    t0 = t1 = None
    if first is not None:
        k = _b.bisect_left(cal.dates, first)
        t0 = int(pre[k]) if k < len(cal.dates) else int(post[-1])
    if last is not None:
        k = _b.bisect_right(cal.dates, last) - 1
        t1 = int(post[k]) if k >= 0 else int(pre[0])
    return t0, t1


def _groups(cal, unit, n):
    """For a unit made of trading days: each trading day's candle number for n units counted from the start of the stretch holding them
    (kept), and each candle's first and last trading day."""
    key = (unit.name, n)
    if key not in cal._ns_groups:
        import numpy as np
        own = [unit.days(d) for d in cal.dates]
        within = [unit.within(d) for d in cal.dates]
        number, first, last = np.empty(len(cal.dates), dtype=np.int64), [], []
        count, prev_own, prev_within = -1, None, None
        for k in range(len(cal.dates)):
            if within[k] != prev_within:
                count = -1                                   # a new stretch: the count starts again from its first unit
                prev_own = None
            if own[k] != prev_own:
                count += 1
                if count % n == 0:
                    first.append(k)
                    last.append(k)
                prev_own = own[k]
            prev_within = within[k]
            last[-1] = k
            number[k] = len(first) - 1
        cal._ns_groups[key] = (number, np.asarray(first, dtype=np.int64), np.asarray(last, dtype=np.int64))
    return cal._ns_groups[key]


def nests(cal, inner, outer):
    """Whether every candle of size `inner` lies inside one candle of size `outer` - the candles a larger one can be built from. Two
    fixed lengths counted from the start of a part: when the outer is a whole number of inner ones; a fixed length inside a size made of
    trading days: always (a part of the day lies inside its trading day); trading days inside a fixed length: never; two sizes made of
    trading days: when no inner candle's trading days fall in two outer candles over the whole calendar (a week inside a month: no)."""
    ni, ui = size_of(inner)
    no, uo = size_of(outer)
    if ui.length is not None and uo.length is not None:
        return (no * uo.length) % (ni * ui.length) == 0
    if ui.length is not None:
        return True
    if uo.length is not None:
        return False
    _day_arrays(cal)
    num_o = _groups(cal, uo, no)[0]
    _num_i, first_i, last_i = _groups(cal, ui, ni)
    return bool((num_o[first_i] == num_o[last_i]).all())


def span_many(cal, t, size):
    """THE ONE CUT (2026-10-11 - one rule for every candle size, time in nanoseconds): for each moment of `t` (nanoseconds since the
    epoch), the candle of `size` holding it as numpy arrays (start, end); start = end = -1 for a moment in no trading day (a session's
    whole date). A unit of fixed length is counted from the start of its part of the day (the pre-market from midnight, the session from its
    open, the after-hours from the close) and the part's end cuts the last candle short; a unit of trading days is the whole trading day,
    its whole date, midnight to midnight - a week or a month from its first trading day's midnight to the midnight after its last; n units are counted from the start of
    the stretch holding them."""
    import numpy as np
    n, unit = size_of(size)
    pre, op, cl, post = _day_arrays(cal)
    t = np.asarray(t, dtype=np.int64)
    k = np.searchsorted(pre, t, side="right") - 1
    kk = np.clip(k, 0, None)
    inside = (k >= 0) & (t < post[kk])
    if unit.length is not None:
        early, late = t < op[kk], t >= cl[kk]
        a = np.where(early, pre[kk], np.where(late, cl[kk], op[kk]))
        b = np.where(early, op[kk], np.where(late, post[kk], cl[kk]))
        w = n * unit.length
        s = a + ((t - a) // w) * w
        e = np.minimum(s + w, b)
    else:
        number, first, last = _groups(cal, unit, n)
        g = number[kk]
        s, e = pre[first[g]], post[last[g]]
    return np.where(inside, s, -1), np.where(inside, e, -1)


def span(cal, t, size):
    """The candle of `size` holding the moment t (nanoseconds): (start, end), or None in no trading day - span_many for one moment."""
    s, e = span_many(cal, [t], size)
    return None if int(s[0]) < 0 else (int(s[0]), int(e[0]))


def spans(cal, t0, t1, size, parts=(True, True, True)):
    """Every candle of `size` from the one holding t0 to the one holding the moment before t1, in order: [(start, end)]. `parts`: which
    parts of the day (pre-market, session, after-hours) a candle of fixed length may lie in - a candle made of trading days spans them all."""
    import numpy as np
    n, unit = size_of(size)
    pre, op, cl, post = _day_arrays(cal)
    k0 = max(0, int(np.searchsorted(post, t0, side="right")))
    k1 = int(np.searchsorted(pre, t1, side="left"))
    out = []
    if unit.length is not None:
        w = n * unit.length
        for k in range(k0, k1):
            for on, a, b in zip(parts, (pre[k], op[k], cl[k]), (op[k], cl[k], post[k])):
                s = int(a)
                while on and s < b:
                    e = min(s + w, int(b))
                    if e > t0 and s < t1:
                        out.append((s, e))
                    s = e
        return out
    number, first, last = _groups(cal, unit, n)
    for g in range(int(number[k0]) if k0 < len(number) else 0, (int(number[k1 - 1]) + 1) if k1 > 0 else 0):
        s, e = int(pre[first[g]]), int(post[last[g]])
        if e > t0 and s < t1:
            out.append((s, e))
    return out


def session_on_or_before(date, cal=None):
    """The last session at or before a date (ISO), else None."""
    cal = cal or Calendar.xnys()
    k = bisect.bisect_right(cal.dates, date) - 1
    return cal.dates[k] if k >= 0 else None


def monthly_expiration(y, m, cal=None):
    """The month's standard options expiration: its third Friday, or the session before it when that Friday is not a session (a
    holiday - Good Friday). ISO date."""
    cal = cal or Calendar.xnys()
    d = dt.date(y, m, 1)
    d = d + dt.timedelta(days=(4 - d.weekday()) % 7 + 14)
    while not cal.has(d.isoformat()):
        d -= dt.timedelta(days=1)
    return d.isoformat()


def at_ms(t_ms):
    """A Polygon timestamp (milliseconds since the epoch, UTC) as an exchange-time datetime - daylight saving by the zone's rules."""
    return dt.datetime.fromtimestamp(t_ms / 1000.0, tz=dt.timezone.utc).astimezone(ET)


def now():
    """Now, in exchange time."""
    return dt.datetime.now(ET)


def moment(i):
    """An instant (a whole minute since the epoch) as an exchange-time datetime."""
    return (EPOCH + dt.timedelta(minutes=i)).astimezone(ET)


def stamp(d):
    """An aware datetime as the exchange-time stamp IBKR stamps its executions with - YYYYMMDD-HH:MM:SS - the one form the ledger
    records a moment in (a fill's `at`, an orders record's `at`)."""
    return d.astimezone(ET).strftime("%Y%m%d-%H:%M:%S")


def stamped(s):
    """A ledger stamp (YYYYMMDD-HH:MM:SS, exchange time) as the instant of its minute: 09:30:20 is the 09:30 minute - an order
    placed in it is after that minute's opening print."""
    return et("%s-%s-%s" % (s[0:4], s[4:6], s[6:8]), s[9:14])


def today():
    """Today's date in exchange time (ISO) - a calendar date, not a session: on a holiday or a weekend it is that day."""
    return now().date().isoformat()


def _selftest():
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    cal = Calendar.xnys()
    chk("the calendar: 2018-05-09 opens 09:30 and closes 16:00 exchange time; 2025-11-28 closes early at 13:00 and its market-on-close cutoff is 12:50; 2025-12-25 is no session",
        wall(cal.open("2018-05-09")) == "2018-05-09 09:30" and wall(cal.close("2018-05-09")) == "2018-05-09 16:00" and wall(cal.close("2025-11-28")) == "2025-11-28 13:00"
        and wall(cal.moc_cutoff("2025-11-28")) == "2025-11-28 12:50" and not cal.has("2025-12-25"))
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
    # THE ONE CUT FOR MANY MINUTES: cut_many equals cut() for every minute of three days (an early close and a daylight-saving change among
    # them) from 04:00 to 20:00, at five sizes; a weekend minute is outside every part
    import numpy as np
    mins_ = [m for d in ("2024-03-08", "2024-03-11", "2025-11-28") for m in range(et(d, "04:00"), et(d, "20:00"))]
    ok_many = True
    for n_ in (1, 5, 15, 60, 240):
        s_, e_, k_ = cut_many(cal, mins_, n_)
        want = [cut(cal, m, n_) for m in mins_]
        ok_many &= all(int(k_[j]) >= 0 and (int(s_[j]), int(e_[j])) == want[j] for j in range(len(mins_)))
    s_, e_, k_ = cut_many(cal, [et("2024-03-09", "12:00")], 15)
    ok_many &= int(k_[0]) == -1
    chk("THE ONE CUT FOR MANY MINUTES: equal to cut() for every minute of three days 04:00-20:00 at 1, 5, 15, 60 and 240 minutes; a weekend minute outside every part", ok_many)
    # THE TIMESTAMP IN EXCHANGE TIME, DAYLIGHT SAVING BY THE RULES: 2026-03-06 15:00 UTC is 10:00 EST; 2026-03-09 14:00 UTC is 10:00 EDT
    a1 = at_ms(int(dt.datetime(2026, 3, 6, 15, 0, tzinfo=dt.timezone.utc).timestamp() * 1000))
    a2 = at_ms(int(dt.datetime(2026, 3, 9, 14, 0, tzinfo=dt.timezone.utc).timestamp() * 1000))
    a3 = at_ms(int(dt.datetime(2026, 11, 2, 15, 0, tzinfo=dt.timezone.utc).timestamp() * 1000))
    chk("a Polygon timestamp in exchange time, daylight saving by the zone's rules: 10:00 EST before 2026-03-08, 10:00 EDT after it, 10:00 EST again after 2026-11-01",
        a1.strftime("%Y-%m-%d %H:%M") == "2026-03-06 10:00" and a2.strftime("%Y-%m-%d %H:%M") == "2026-03-09 10:00" and a3.strftime("%Y-%m-%d %H:%M") == "2026-11-02 10:00",
        str((a1, a2, a3)))
    chk("the last session opened before an instant: at 11:00 on 2025-11-28 that day; at 09:30 sharp the day before (not yet opened); on Thanksgiving the 26th",
        cal.dates[cal.last_opened(et("2025-11-28", "11:00"))] == "2025-11-28" and cal.dates[cal.last_opened(et("2025-11-28", "09:30"))] == "2025-11-26"
        and cal.dates[cal.last_opened(et("2025-11-27", "12:00"))] == "2025-11-26")
    k = cal.last_closed(et("2025-11-28", "13:00"))
    k2 = cal.last_closed(et("2025-11-28", "12:59"))
    chk("the last session closed by an instant: at 13:00 on the day after Thanksgiving it is that day (an early close); a minute earlier, the day before Thanksgiving",
        cal.dates[k] == "2025-11-28" and cal.dates[k2] == "2025-11-26", str((cal.dates[k], cal.dates[k2])))
    chk("a week's and a month's key: 2024-01-05 is ISO 2024 week 1, 2024-12-30 is ISO 2025 week 1; the month key is YYYY-MM",
        period("2024-01-05", "1W") == "2024-W01" and period("2024-12-30", "1W") == "2025-W01" and period("2024-12-30", "1M") == "2024-12")
    chk("today and now are exchange time", now().tzinfo is ET and today() == now().date().isoformat())
    chk("a moment as the ledger stamps it: the close of 2026-03-06 is 20260306-16:00:00 (EST), of 2026-03-09 20260309-16:00:00 (EDT); a Polygon minute the same form",
        stamp(moment(cal.close("2026-03-06"))) == "20260306-16:00:00" and stamp(moment(cal.close("2026-03-09"))) == "20260309-16:00:00" and stamp(a2) == "20260309-10:00:00"
        and moment(et("2025-11-28", "12:50")).strftime("%H:%M") == "12:50")
    chk("a stamp read back is its minute: 20260309-09:30:20 is the 09:30 instant (EDT), 20260306-16:00:00 the close (EST)",
        stamped("20260309-09:30:20") == cal.open("2026-03-09") and stamped("20260306-16:00:00") == cal.close("2026-03-06") and stamped(stamp(moment(cal.open("2026-03-09")))) == cal.open("2026-03-09"))
    chk("the monthly options expiration: the third Friday (2026-01-16), or the session before it when the Friday is a holiday (2025-04-18 Good Friday -> 2025-04-17)",
        monthly_expiration(2026, 1, cal) == "2026-01-16" and monthly_expiration(2025, 4, cal) == "2025-04-17" and monthly_expiration(2024, 3, cal) == "2024-03-15",
        str((monthly_expiration(2026, 1, cal), monthly_expiration(2025, 4, cal), monthly_expiration(2024, 3, cal))))
    chk("the session on or before: a Saturday is its Friday, Thanksgiving is the Wednesday before, a session is itself",
        session_on_or_before("2025-11-29", cal) == "2025-11-28" and session_on_or_before("2025-11-27", cal) == "2025-11-26" and session_on_or_before("2025-11-26", cal) == "2025-11-26")
    sch = cal.schedule(cal.index("2025-11-26"), cal.index("2025-11-26") + 3)
    chk("the page's schedule: 2025-11-26, then 2025-11-28 closing early at 13:00 (Thanksgiving skipped), then 2025-12-01; instants in milliseconds",
        [x["date"] for x in sch] == ["2025-11-26", "2025-11-28", "2025-12-01"] and wall(sch[1]["close"] // 60000) == "2025-11-28 13:00" and wall(sch[0]["pre"] // 60000) == "2025-11-26 00:00",
        str([(x["date"], wall(x["close"] // 60000)) for x in sch]))
    # THE ONE CUT IN NANOSECONDS (2026-10-11): one rule for every size
    M = 60 * NS
    hms = lambda ab: None if ab is None else (wall_ns(ab[0]), wall_ns(ab[1]))
    seam = True
    for n_ in (1, 5, 15, 60, 240):
        s_, e_, k_ = cut_many(cal, mins_, n_)
        s2, e2 = span_many(cal, np.asarray(mins_, dtype=np.int64) * M, "%dm" % n_)
        seam &= bool(np.array_equal(np.where(k_ >= 0, s_ * M, -1), s2) and np.array_equal(np.where(k_ >= 0, e_ * M, -1), e2))
    t_ = np.asarray(mins_, dtype=np.int64) * M
    hours = all(np.array_equal(span_many(cal, t_, a)[0], span_many(cal, t_, b)[0]) and np.array_equal(span_many(cal, t_, a)[1], span_many(cal, t_, b)[1])
                for a, b in (("1h", "60m"), ("4h", "240m"), ("60s", "1m")))
    chk("THE ONE CUT IN NANOSECONDS, SEAM: equal to the minute cut for every minute of three days 04:00-20:00 at 1, 5, 15, 60 and 240 minutes; an hour is 60 minutes, 4 hours 240, 60 seconds a minute",
        seam and hours)
    op_ = ns_et("2024-03-04", "09:30")
    cl_ = ns_et("2024-03-04", "16:00")
    chk("seconds by hand: a 10-second candle at 09:30:05 is 09:30:00-09:30:10; 7-second candles from the open, the close cutting the last: 23,400 seconds are 3,342 whole candles and 6 seconds, so 15:59:54-16:00:00 holds 15:59:59; the pre-market's first from 00:00:00",
        hms(span(cal, op_ + 5 * NS, "10s")) == ("2024-03-04 09:30:00", "2024-03-04 09:30:10")
        and hms(span(cal, cl_ - NS, "7s")) == ("2024-03-04 15:59:54", "2024-03-04 16:00:00")
        and hms(span(cal, ns_et("2024-03-04", "00:00", 3), "7s")) == ("2024-03-04 00:00:00", "2024-03-04 00:00:07"),
        str((hms(span(cal, op_ + 5 * NS, "10s")), hms(span(cal, cl_ - NS, "7s")))))
    day = ("2024-03-04 00:00:00", "2024-03-05 00:00:00")
    chk("a trading day by hand - its whole date in New York time: 00:00, 03:59:59, 20:00 and 23:59:59 lie in 2024-03-04 00:00 - 03-05 00:00; the next midnight in the next day; a Saturday in none; the early close of 2025-11-28 still its whole date",
        all(hms(span(cal, ns_et("2024-03-04", hh, ss), "1D")) == day for hh, ss in (("00:00", 0), ("03:59", 59), ("20:00", 0), ("23:59", 59)))
        and hms(span(cal, ns_et("2024-03-05", "00:00"), "1D")) == ("2024-03-05 00:00:00", "2024-03-06 00:00:00")
        and span(cal, ns_et("2024-03-02", "12:00"), "1D") is None
        and hms(span(cal, ns_et("2025-11-28", "12:00"), "1D")) == ("2025-11-28 00:00:00", "2025-11-29 00:00:00"))
    chk("weeks and months by hand: Thanksgiving week 2025-11-24 00:00 - 11-29 00:00; a week across a month end 2024-01-29 - 02-03 00:00; an ISO week across a year end 2024-12-30 - 2025-01-04 00:00; February 2024 from 02-01 00:00 to 03-01 00:00",
        hms(span(cal, ns_et("2025-11-26", "12:00"), "1W")) == ("2025-11-24 00:00:00", "2025-11-29 00:00:00")
        and hms(span(cal, ns_et("2024-01-31", "12:00"), "1W")) == ("2024-01-29 00:00:00", "2024-02-03 00:00:00")
        and hms(span(cal, ns_et("2024-12-31", "12:00"), "1W")) == ("2024-12-30 00:00:00", "2025-01-04 00:00:00")
        and hms(span(cal, ns_et("2024-02-15", "12:00"), "1M")) == ("2024-02-01 00:00:00", "2024-03-01 00:00:00"))
    two = lambda d: hms(span(cal, ns_et(d, "12:00"), "2D"))
    chk("two trading days counted from the week's start: Mon-Tue, Wed-Thu, then Fri alone; in Thanksgiving week (no Thursday) Mon-Tue, then Wed with Fri",
        two("2024-03-04") == two("2024-03-05") == ("2024-03-04 00:00:00", "2024-03-06 00:00:00") and two("2024-03-07") == ("2024-03-06 00:00:00", "2024-03-08 00:00:00")
        and two("2024-03-08") == ("2024-03-08 00:00:00", "2024-03-09 00:00:00") and two("2025-11-28") == ("2025-11-26 00:00:00", "2025-11-29 00:00:00"),
        str((two("2024-03-04"), two("2024-03-07"), two("2024-03-08"), two("2025-11-28"))))
    a0, a1 = ns_et("2024-02-26", "04:00"), ns_et("2024-03-16", "00:00")
    every = np.arange(a0, a1, M, dtype=np.int64)
    lay = True
    for sz in ("15m", "1h", "1D", "1W", "1M"):
        s_, e_ = span_many(cal, every, sz)
        want = sorted({(int(a), int(b)) for a, b in zip(s_, e_) if a >= 0})
        lay &= spans(cal, a0, a1, sz) == want
    s_, e_ = span_many(cal, every, "15m")
    reg = sorted({(int(a), int(b)) for a, b in zip(s_, e_) if a >= 0 and a >= cal.open(wall_ns(int(a))[:10]) * M and b <= cal.close(wall_ns(int(a))[:10]) * M})
    lay &= spans(cal, a0, a1, "15m", parts=(False, True, False)) == reg
    chk("the candles laid out over three weeks (spans) are exactly the ones holding each minute in them, at 15 minutes, an hour, a trading day, a week and a month; the session alone keeps the candles inside it", lay)
    refused = 0
    for bad in ("15x", "0m", "m", "1d", "", "1.5h"):
        try:
            size_of(bad)
        except ValueError:
            refused += 1
    chk("a size value that is not a count and a unit is refused, naming it", refused == 6)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
