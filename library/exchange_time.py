"""THE EXCHANGE'S TIME (2026-10-02, split out of timeline.py: the bottom layer every other one reads - the candle layer, the engine, the
stores, the trader, the server). ONE source for every exchange-time fact:

  Calendar      the New York Stock Exchange's sessions from the exchange_calendars package (XNYS): each session's open and close,
                early closes, holidays; the market-on-close cutoff; the parts of a day (pre-market, session, after-hours); the session
                under way at an instant; the last session closed by an instant.
  slots / count / back / forward / window / pick   THE SLOTS OF A SIZE - the cut's candles counted and walked: a window of n slots
                ending at, starting at or around a moment; the automatic size by the real count over a window.
  latest_traded   the latest moment the market was trading in the parts shown (a window reaching it is live).
  next_session / session_at / session_for_close / parts_at / now_ns   THE SESSIONS AS MOMENTS (2026-10-12, the world program's step 0):
                the first session opening after a moment, the one in progress at it, the one whose market-on-close cutoff is not yet
                past, the parts of the trading day holding it - (open, close) pairs, never an index or a date; the clock as a moment.
                The calendar's date handles (index, open, close, dates) stay inside this module and the edges a person's date enters at.
  newest_window   the window through the newest candle: the slot under way (begun, its end ahead of the clock) and n slots, or with
                `whole` the slot under way plus n whole slots before it (a period button).
  inst / wall / et   a moment (a whole nanosecond since the epoch, UTC - the exchanges' own unit, 2026-10-11) from a datetime, shown in
                exchange time, from an exchange-time wall clock.
  at_ms / now / today   a Polygon timestamp (epoch milliseconds) in exchange time; now in exchange time; today's exchange-time date.
  stretch / stretches   THE ONE DOOR where a person's or an outside source's date becomes a stretch of moments (a trading day's start to
                a trading day's end) - one pair, or many at once.
  span / spans  THE ONE CUT: the candle of any size holding a moment (a week's or a month's stretch is the candle holding it).
  shares / share   A CANDLE'S SHARE OF THE CANDLES OF A SIZE (the trading minutes it holds of each it overlaps, added up): for many
                candles at once, and for the candle holding one moment, read from the calendar's own table (each candle computed once).
  words         a size as a person says it ('15m' -> '15 minutes').

Nothing else in the code may compute an exchange-time offset, a session's hours, a holiday, a week or a month (the
layer that owns a fact is extended, never copied beside).

Run: python exchange_time.py"""
import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import bisect
import datetime as dt
import os
import sys
import threading
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
NS = 1_000_000_000      # nanoseconds in a second: every moment is a whole nanosecond since the epoch (UTC)
MOC_CUTOFF = 600 * NS   # ten minutes before the close: NYSE's market-on-close cutoff (15:50, 12:50 on an early close); Nasdaq's is 15:55, so 15:50 is legal on both


def inst(t):
    """A moment - a whole nanosecond since the epoch (UTC) - from an aware datetime or a tz-aware pandas Timestamp."""
    if hasattr(t, "value") and hasattr(t, "tz_convert"):
        return int(t.value)
    d = t - EPOCH
    return (d.days * 86400 + d.seconds) * NS + d.microseconds * 1000


def wall(t, seconds=False):
    """A moment in exchange time, 'YYYY-MM-DD HH:MM' ('YYYY-MM-DD HH:MM:SS' with `seconds`)."""
    return moment(t).strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")


def et(date, hhmm, ss=0):
    """The moment of an exchange-time wall clock on a date: et('2025-11-28', '12:50')."""
    y, m, d = map(int, date.split("-"))
    hh, mm = map(int, hhmm.split(":"))
    return inst(dt.datetime(y, m, d, hh, mm, ss, tzinfo=ET))


_XNYS, _XNYS_LOCK = [], threading.Lock()          # the process's one New York calendar (Calendar.xnys), and the lock its one build is made under


class Calendar:
    """The exchange's trading days, in order: each its label (an ISO date) and its four moments (nanoseconds) - its start, its open, its
    close, its end (THE CALENDAR OWNS THE DAY, 2026-12-15: a day's moments are the calendar's, per day, handed in by whoever knows the
    exchange's hours - xnys(), or a rig's hand calendar; nothing here or outside derives a day's start or end from a clock)."""

    def __init__(self, rows):
        rows = sorted(rows)
        self.dates = [r[0] for r in rows]
        self.opens = [r[2] for r in rows]
        self.closes = [r[3] for r in rows]
        self._parts = {r[0]: tuple(r[1:5]) for r in rows}
        self._ix = {d: k for k, d in enumerate(self.dates)}
        self._part_arrays = None

    @staticmethod
    def xnys():
        """The New York Stock Exchange's sessions from 2000 (the exchange_calendars package: holidays and early closes). ONE BUILD PER PROCESS
        (2026-11-07: a new release's compute child took the page's three first asks at once and each built its own - a functools cache does
        not hold a second caller while the first builds - 1.1 to 1.9 s of the package's own work apiece with no cancellation point in it, so
        their cancels waited 5.6 s): the first caller builds it under the lock and every other waits for that build. A serving process builds
        it at its start (serve._warm_world), never inside an ask."""
        with _XNYS_LOCK:
            if not _XNYS:
                import exchange_calendars as xc
                sch = xc.get_calendar("XNYS", start="2000-01-01").schedule
                rows = []
                for s, r in sch.iterrows():
                    date = s.strftime("%Y-%m-%d")
                    nxt = (dt.date.fromisoformat(date) + dt.timedelta(days=1)).isoformat()
                    rows.append((date, et(date, "00:00"), inst(r["open"]), inst(r["close"]), et(nxt, "00:00")))   # A TRADING DAY IS ITS WHOLE DATE IN NEW YORK TIME (a 1-day candle's data is there at 00:00:00 the next day): the pre-market from midnight to the open, the after-hours from the close to the next midnight - every trade Polygon reports on a date belongs to it (prints at 03:59 and 20:00-20:12 exist: 39 of 9.9 million minutes)
                _XNYS.append(Calendar(rows))
            return _XNYS[0]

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

    def overlapping(self, t0, t1):
        """The indices of the sessions with market events in (t0, t1]: those that have not closed by t0 and have opened by t1."""
        k = bisect.bisect_right(self.closes, t0)
        out = []
        while k < len(self.dates) and self.opens[k] <= t1:
            out.append(k)
            k += 1
        return out

    def parts(self, date):
        """A trading day's four moments: (its start - the pre-market's -, the open, the close, its end - the after-hours' -), early closes included."""
        self.index(date)
        return self._parts[date]

    def part_arrays(self):
        """Every session day's parts at once (2026-10-08): numpy arrays of the pre-market's start, the open, the close and the after-hours'
        end - parts() for each date, in date order, kept."""
        if self._part_arrays is None:
            import numpy as np
            self._part_arrays = tuple(np.array(x, dtype=np.int64) for x in zip(*[self.parts(d) for d in self.dates]))
        return self._part_arrays

    def session_of(self, t):
        """THE TRADING DAY A MOMENT LIES IN (2026-10-30, the refresh's tail; 2026-10-31 with its label and the next one's start; 2026-11-11 by
        the one rule, _begun - a trading day is its whole date in New York time, 00:00 to the next 00:00: the last
        OPENED had put a moment between a day's 00:00 and its open in the day before, and the market's reach in a session's first half hour
        named two days): the day whose whole date holds t, or on a date that is none the last begun before it, as (its label - the archive's
        and a person's name for it -, its start, the next one's start, or this one's end past the calendar); None before the first. The
        calendar's own fact: a day becomes a moment here and nowhere else."""
        k = int(_begun(self, t))
        if k < 0:
            return None
        day = self.dates[k]
        return day, self.parts(day)[0], (self.parts(self.dates[k + 1])[0] if k + 1 < len(self.dates) else self.parts(day)[3])

    def last_closed(self, t):
        """The index of the last session whose close is at or before t, else None."""
        k = bisect.bisect_right(self.closes, t) - 1
        return k if k >= 0 else None

    def schedule(self, k0, k1):
        """Sessions k0 .. k1-1 as the page needs them (epoch milliseconds - the browser's clock): date, the pre-market's start, the open, the
        close and the after-hours' end - early closes included. The browser reads its sessions from this, never from a calendar of its own."""
        out = []
        for k in range(max(0, k0), min(len(self.dates), k1)):
            pre, op, cl, post = (x // 1_000_000 for x in self.parts(self.dates[k]))
            out.append({"date": self.dates[k], "pre": pre, "open": op, "close": cl, "post": post})
        return out


_SIZE_RX = None


class Unit:
    """ONE UNIT OF THE EXCHANGE'S TIME (a candle's size is only a parameter value - the units are defined here and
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


def words(size):
    """A size value as a person says it - its count and its unit's word: '15m' -> '15 minutes', '1D' -> '1 day', '1W' -> '1 week'."""
    n, word = named(size)
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _begun(cal, t):
    """THE ONE RULE FOR WHICH TRADING DAY A MOMENT FALLS IN (a trading day is its whole date in New York time, 00:00 to
    the next 00:00): the calendar index of the last trading day begun by each moment of `t` (nanoseconds) - the day holding it, or on a
    date that is none the last before it - -1 before the first; numpy. Every answer of which day a moment falls in is this one search
    (days_of, parts_at, closes_at, Calendar.session_of, reached_by); a reader outside the calendar asks one of those."""
    import numpy as np
    return np.searchsorted(_day_arrays(cal)[0], np.asarray(t, dtype=np.int64), side="right") - 1


def days_of(cal, t):
    """The calendar index of the trading day (a session's whole date in New York time) holding each moment of `t` (nanoseconds), -1 for none - numpy (_begun, the day's end past it)."""
    import numpy as np
    post = _day_arrays(cal)[3]
    k = _begun(cal, t)
    return np.where((k >= 0) & (np.asarray(t, dtype=np.int64) < post[np.clip(k, 0, None)]), k, -1)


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


def _day_arrays(cal):
    """Every trading day's parts (the pre-market's start, the open, the close, the after-hours' end), kept on the calendar."""
    if getattr(cal, "_ns", None) is None:
        cal._ns = cal.part_arrays()
        cal._ns_groups = {}
        cal._ns_shares = {}
    return cal._ns


def parts_ns(cal, date):
    """A trading day's parts as moments (nanoseconds): (the pre-market's start, the open, the close, the after-hours' end)."""
    k = cal.index(date)
    return tuple(int(a[k]) for a in _day_arrays(cal))


def day_parts(cal):
    """Every trading day's parts as numpy arrays of moments (nanoseconds), in calendar order: (the pre-market's start, the open, the
    close, the after-hours' end)."""
    return _day_arrays(cal)


def closes_at(cal, ts):
    """THE MOMENT THE SESSION HOLDING EACH MOMENT CLOSES (2026-10-26): for moments `ts` (nanoseconds, an array), the close of the trading
    day each lies in (days_of, the one rule) - the moment that day's facts are known; -1 where a moment lies in none. The world as of a
    moment holds the sessions closed by it (dataset_query)."""
    import numpy as _np
    k = days_of(cal, ts)
    return _np.where(k >= 0, _day_arrays(cal)[2][_np.clip(k, 0, None)], -1)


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


def stretches(cal, pairs):
    """THE ONE DOOR FOR MANY DATES AT ONCE: stretch() over a list of (first, last) ISO-date pairs - [(t0, t1)] - for the edges where
    an outside source speaks in dates by the thousand (the identity ledger's pieces, the index's change list, the filings' dates)."""
    import bisect as _b
    import numpy as np
    pre, _op, _cl, post = _day_arrays(cal)
    out = []
    for first, last in pairs:
        k = _b.bisect_left(cal.dates, first)
        t0 = int(pre[k]) if k < len(cal.dates) else int(post[-1])
        k = _b.bisect_right(cal.dates, last) - 1
        t1 = int(post[k]) if k >= 0 else int(pre[0])
        out.append((t0, t1))
    return out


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


# ---------------------------------------------------------------- the slots of a size: the cut's candles counted and walked -------------------
# THE WINDOW IS TWO MOMENTS (a period button counts the calendar's own units back from the window's end by the one
# cut; a drag keeps the candles on screen). A SLOT is a candle the cut lays, whether or not anything traded in it: a fixed length inside a
# part of the trading day (a pooled part one slot a day), or a stretch of whole trading days. Nothing here averages or guesses - a window
# of n slots is walked out slot by slot, and how many slots a stretch holds is counted exactly. A SLOT IS IN A STRETCH WHEN IT BEGINS
# IN IT (the candle a window's end cuts is in the window, as it stands at that end - the chart draws it as the
# measures stand on it, live or past) - a window laid here begins on a slot boundary and ends at the moment asked.
EVERY_PART = (True, True, True)


def _day_slots(cal, k, size, parts, pool):
    """The slots of a fixed-length size inside trading day k over the parts shown, in order (a pooled pre-market or after-hours one slot)."""
    n, unit = size_of(size)
    pre, op, cl, post = _day_arrays(cal)
    w = n * unit.length
    out = []
    for j, (on, a, b) in enumerate(zip(parts, (pre[k], op[k], cl[k]), (op[k], cl[k], post[k]))):
        if not on:
            continue
        a, b = int(a), int(b)
        if pool and j != 1:
            out.append((a, b))
            continue
        s = a
        while s < b:
            e = min(s + w, b)
            out.append((s, e))
            s = e
    return out


def slots(cal, t0, t1, size, parts=EVERY_PART, pool=False):
    """THE SLOTS OF A SIZE IN [t0, t1) - those begun in it: [(start, end)] in order - the cut's candles over the parts shown (a size made
    of trading days spans every part). The slot holding t1 is one of them whatever its middle; a slot begun before t0 is not."""
    import numpy as np
    n, unit = size_of(size)
    pre, _op, _cl, post = _day_arrays(cal)
    t0, t1 = int(t0), int(t1)
    if unit.length is None:
        return [(s, e) for s, e in spans(cal, t0, t1, size) if t0 <= s < t1]
    k0 = max(0, int(np.searchsorted(post, t0, side="right")))
    k1 = min(len(pre), int(np.searchsorted(pre, t1, side="left")))
    out = []
    for k in range(k0, k1):
        out.extend((s, e) for s, e in _day_slots(cal, k, size, parts, pool) if t0 <= s < t1)
    return out




def count(cal, t0, t1, size, parts=EVERY_PART, pool=False):
    """HOW MANY SLOTS OF A SIZE LIE IN [t0, t1) (begun in it) - slots() counted without listing them (the chart's automatic size reads it
    for every size of its menu over the window; a derive reply says how many candles its stretch holds)."""
    import numpy as np
    n, unit = size_of(size)
    pre, op, cl, post = _day_arrays(cal)
    t0, t1 = int(t0), int(t1)
    if t1 <= t0:
        return 0
    if unit.length is not None:
        w = int(n * unit.length)
        k0 = max(0, int(np.searchsorted(post, t0, side="right")))
        k1 = min(len(pre), int(np.searchsorted(pre, t1, side="left")))
        if k1 <= k0:
            return 0
        total = 0
        for j, (on, A, B) in enumerate(zip(parts, (pre, op, cl), (op, cl, post))):
            if not on:
                continue
            a, b = A[k0:k1].astype(np.int64), B[k0:k1].astype(np.int64)
            ok = b > a
            if pool and j != 1:
                total += int((ok & (a >= t0) & (a < t1)).sum())      # a pooled part: one slot, begun at the part's start
                continue
            J = -((-(b - a)) // w)                                   # slots in the part, the last cut short by its end
            jlo = np.maximum(0, -((-(t0 - a)) // w))                 # the first slot begun at or after t0 (slot j begins at a + j w)
            jhi = np.minimum(J - 1, (t1 - 1 - a) // w)               # the last slot begun before t1
            total += int(np.where(ok, np.clip(jhi - jlo + 1, 0, None), 0).sum())
        return total
    number, first, last = _groups(cal, unit, n)
    starts = pre[first].astype(np.int64)
    return int(np.searchsorted(starts, t1, side="left") - np.searchsorted(starts, t0, side="left"))


def slot_at(cal, t, size, parts=EVERY_PART, pool=False):
    """THE SLOT HOLDING A MOMENT, or the first one after it (a moment outside the parts shown, or after the calendar: None)."""
    import numpy as np
    n, unit = size_of(size)
    pre, _op, _cl, post = _day_arrays(cal)
    t = int(t)
    if unit.length is None:
        got = spans(cal, t, t + 1, size)
        if got:
            return got[0]
        k = int(np.searchsorted(post, t, side="right"))
        return spans(cal, int(pre[k]), int(pre[k]) + 1, size)[0] if k < len(pre) else None
    k = int(np.searchsorted(post, t, side="right"))
    while k < len(pre):
        for s, e in _day_slots(cal, k, size, parts, pool):
            if e > t:
                return (s, e)
        k += 1
    return None


def slot_floor(cal, t, size, parts=EVERY_PART, pool=False):
    """WHERE THE CANDLE HOLDING A MOMENT BEGINS: the start of the slot of this size holding t, or t itself when t begins a slot or lies
    between slots (outside the parts, after the calendar). The slots begun at or after it are exactly those ending after t - so a stretch
    cut at it keeps the slot holding t whole (world.begins: where a stretch begins in the world; world.final_cut and world.matrix: where the
    candles the store can still write begin)."""
    s = slot_at(cal, t, size, parts, pool)
    return int(s[0]) if s is not None and s[0] < int(t) else int(t)


def backs(cal, ends, n, size):
    """exchange_time.back of many ends, in order, at a size made of trading days: one read of the groups, however many candles ask (2026-11-04: a track of a fine chart asked it per candle per horizon)."""
    import numpy as np
    nn, unit = size_of(size)
    if unit.length is not None:
        return np.array([back(cal, int(e), n, size) for e in ends], dtype=np.int64)
    pre = _day_arrays(cal)[0]
    _number, first, _last = _groups(cal, unit, nn)
    starts = pre[first].astype(np.int64)
    g = np.searchsorted(starts, np.asarray(ends, dtype=np.int64), side="left") - 1
    return np.where(g < 0, int(pre[0]), pre[first[np.maximum(0, g - n + 1)]].astype(np.int64))


def back(cal, end, n, size, parts=EVERY_PART, pool=False):
    """THE START OF THE n-TH SLOT COUNTED BACK from `end` - the slots begun before it, the last of them the first counted: the start of
    the n candles ending at `end` - the one holding it (as it stands there) and n - 1 whole ones before; at a slot boundary the n whole
    slots ended by it. Before the calendar's first slot: that slot's start."""
    import numpy as np
    end = int(end)
    nn, unit = size_of(size)
    pre, _op, _cl, post = _day_arrays(cal)
    if unit.length is None:
        number, first, last = _groups(cal, unit, nn)
        starts = pre[first].astype(np.int64)
        g = int(np.searchsorted(starts, end, side="left")) - 1     # the last slot begun before `end`
        if g < 0:
            return int(pre[0])
        return int(pre[first[max(0, g - n + 1)]])
    k, need = min(len(pre) - 1, int(np.searchsorted(pre, end, side="left")) - 1), n
    while k >= 0:
        day = [s for s, _e in _day_slots(cal, k, size, parts, pool) if s < end]
        if len(day) >= need:
            return day[len(day) - need]
        need -= len(day)
        k -= 1
    first_day = _day_slots(cal, 0, size, parts, pool)
    return first_day[0][0] if first_day else int(pre[0])


def forward(cal, start, n, size, parts=EVERY_PART, pool=False):
    """THE END OF THE n-TH SLOT COUNTED FORWARD from `start` - the slots begun at or after it, the first of them the first counted: the
    end of the next n whole candles from `start` (a candle under way at `start` began before it: not one of them). Past the calendar's
    last slot: that slot's end."""
    import numpy as np
    start = int(start)
    nn, unit = size_of(size)
    pre, _op, _cl, post = _day_arrays(cal)
    if unit.length is None:
        number, first, last = _groups(cal, unit, nn)
        starts = pre[first].astype(np.int64)
        g = int(np.searchsorted(starts, start, side="left"))       # the first slot begun at or after `start`
        if g >= len(first):
            return int(post[-1])
        return int(post[last[min(len(first) - 1, g + n - 1)]])
    k, need = int(np.searchsorted(post, start, side="right")), n
    while k < len(pre):
        day = [e for s, e in _day_slots(cal, k, size, parts, pool) if s >= start]
        if len(day) >= need:
            return day[need - 1]
        need -= len(day)
        k += 1
    last_day = _day_slots(cal, len(pre) - 1, size, parts, pool)
    return last_day[-1][1] if last_day else int(post[-1])


def stride(cal, t, k, size, parts=EVERY_PART, pool=False):
    """A MOMENT MOVED BY k SLOTS OF A SIZE (k < 0: back) - the slot holding t, or when t lies in none (a weekend, a closed hour) the
    last slot ended by t with t standing at its end, moved k slots along the cut, t placed at the same elapsed time from the slot's
    start (clipped to the slot's end). A stride back and the same stride forward return to t: the place inside the slot is never lost
    (a stride laid as a window's own edge lost it, and a stride back from a live window could not be undone while the market traded)."""
    t = int(t)
    s = slot_at(cal, t, size, parts, pool)
    if s is not None and s[0] <= t < s[1]:
        off = t - s[0]
    else:
        s = ended_by(cal, t, size, parts, pool)
        if s is None:
            return t
        off = s[1] - s[0]
    if k == 0:
        return t
    if k < 0:
        tgt = slot_at(cal, back(cal, s[1], 1 - k, size, parts, pool), size, parts, pool)      # s counts as the first slot back (begun before its own end)
    else:
        tgt = slot_at(cal, forward(cal, s[0], k + 1, size, parts, pool) - 1, size, parts, pool)   # s counts as the first slot forward (begun at its own start)
    if tgt is None:
        return t
    return min(tgt[0] + off, tgt[1] - 1)






def window(cal, size, n, parts=EVERY_PART, pool=False, end=None, start=None, around=None):
    """A WINDOW OF n SLOTS OF A SIZE: ending at `end` (the slot holding it as it stands there and n - 1 whole ones: [a, end)), starting at
    `start` (the next n whole slots), or around a moment (the slot holding it the middle one) - [a, b) moments, the one cut's slots walked
    out. Exactly one anchor."""
    n = max(1, int(n))
    if end is not None:
        return back(cal, end, n, size, parts, pool), int(end)
    if start is not None:
        b = forward(cal, start, n, size, parts, pool)
        return back(cal, b, n, size, parts, pool), b
    s0 = slot_at(cal, around, size, parts, pool)
    if s0 is None:
        a = back(cal, around, n, size, parts, pool)
        return a, forward(cal, a, n, size, parts, pool)
    before = (n - 1) // 2
    return back(cal, s0[1], before + 1, size, parts, pool), forward(cal, s0[0], n - before, size, parts, pool)


def ended_by(cal, t, size, parts=EVERY_PART, pool=False):
    """THE LAST SLOT OF A SIZE ENDED BY THE MOMENT t: (start, end) with end <= t, or None before the first - what a fact as of t is
    chosen from (a candle is known once it has ended)."""
    t = int(t)
    s = slot_at(cal, t - 1, size, parts, pool)
    if s is not None and s[1] <= t:
        return s
    anchor = s[0] if s is not None else t
    st = back(cal, anchor, 1, size, parts, pool)
    s2 = slot_at(cal, st, size, parts, pool)
    return s2 if s2 is not None and s2[1] <= t else None


def reach(cal, t, size):
    """THE MOMENT THE DATA OF A SIZE REACHES AT t (2026-10-31, one definition for seven copies): the end of the slot under way at t when
    one is (the live row: asked whole, filled so far); when none is - a closed market - the end of the last slot ended by t, where the
    data stands. Never t itself: a moment that moves with every ask and lies past every kept slot."""
    s = span(cal, int(t), size)
    if s is not None:
        return max(int(t), int(s[1]))
    e = ended_by(cal, int(t), size)
    return int(e[1]) if e is not None else int(t)


def begun_from(cal, t, size, parts=EVERY_PART, pool=False):
    """THE FIRST SLOT OF A SIZE BEGINNING AT OR AFTER THE MOMENT t: (start, end), or None past the calendar - the first candle whose open
    lies ahead of t (a slot under way at t has opened already)."""
    t = int(t)
    s = slot_at(cal, t, size, parts, pool)
    if s is None or s[0] >= t:
        return s
    return slot_at(cal, s[1], size, parts, pool)


def reached_by(cal, seen, replies, t):
    """THE LATEST MOMENT UP TO t THAT DATA SEEN DAY BY DAY REACHES (2026-11-09, candles.known_by: the records' seen, the one fact; 2026-11-10,
    timeline.Source.reached: the engine's reach is the same walk over a name's records): `seen(k)` how far trading day k of the calendar is
    seen (epoch ns; below the day's start: never asked) - None: nothing seen; `replies()` -> [(the label of the session a reply is of, how far
    it reached, the moment it was asked)] - a session seen further by its reply than by the store - asked only when the store has not seen the
    day holding t through t (a reply is a read: 2026-11-10, 2.5 ms a call reading one for every moment). The day holding t (the last begun by
    it) seen through t - or through its end, t past it - and every day before it through its end; a day seen short of its end holds the
    reach at what it saw, back to the latest day seen whole (the walk goes back no further, asking `seen` of each day it passes); the day
    holding t never asked, at its start; a day never asked behind it holds nothing back. -> (the reach, the ask of the reply the day it lies
    in was seen by, else None). The calendar's own walk: a day's start and end are read here and nowhere else. ITS REACH IS A FIXED POINT
    (2026-11-11, the tree's 114 s at the open): asked at the reach it answered, it answers the same reach and the same reply - the day holding
    a moment is the one rule's (_begun), so a reply asked in a session's first half hour, reaching back before the open, is still that
    day's (the last OPENED had put its reach in the day before, seen whole by the archive: no reply, nothing kept, the set's matrix read
    once per territory)."""
    import numpy as np
    t = int(t)
    k = int(_begun(cal, t - 1))                                          # THE DAY HOLDING t IS THE ONE ITS LAST INSTANT LIES IN: at a day's end, that day - never the next one begun there, which no data reaches by t (a day ending at t, never asked, was a day behind that held nothing back)
    if k < 0:
        return t, None
    start, _op, _cl, end = _day_arrays(cal)
    low = np.iinfo(np.int64).min // 2
    store = (lambda j: low) if seen is None else (lambda j: max(int(seen(j)), low))
    if store(k) >= min(int(end[k]), t):
        return t, None                                                   # the store's own ask saw it through: the archive's candles, no reply read
    fed, by_reply = {}, {}
    for label, reach, asked_at in replies():
        if cal.has(label) and cal.index(label) <= k:
            j = cal.index(label)
            if reach > max(store(j), fed.get(j, low)):
                fed[j], by_reply[j] = reach, max(by_reply.get(j, asked_at), asked_at)
    s = lambda j: max(store(j), fed.get(j, low))
    if s(k) >= min(int(end[k]), t):
        return t, by_reply.get(k)
    if seen is None and not fed:
        return int(start[k]), None                                       # nothing ever seen: no day holds anything back, the day holding t at its start
    cand = [(max(int(start[k]), s(k)), k)]                               # the day holding t: what it saw, its start when nothing
    j = k - 1
    while j >= 0:                                                        # back to the latest day seen whole: nothing before it holds the reach back
        v = s(j)
        if v >= int(end[j]):
            break
        if v >= int(start[j]):
            cand.append((v, j))                                          # asked and seen short of its end (never asked: below its start, nothing held back)
        j -= 1
    x, jx = min(cand)
    return x, (by_reply.get(jx) if x == s(jx) else None)


def latest_traded(cal, now, parts=EVERY_PART):
    """THE LATEST MOMENT THE MARKET WAS TRADING, in the parts of the day shown, at or before `now`: now itself when it lies inside a shown
    part of a trading day, else the end of the last shown part before it (a Saturday: Friday's close with the session alone, Friday's
    midnight with every part; Monday 00:45 with the session alone: Friday's close - the week begun at midnight holds no trade yet)."""
    return _latest_traded(cal, now, parts)[0]


def latest_traded_label(cal, now, parts=EVERY_PART):
    """THE TRADING DAY THE MARKET LAST TRADED IN, in the parts shown, at or before `now` (2026-12-15, the calendar owns the day): the label
    of the day latest_traded's moment belongs to - the day traded in at now, or the day whose shown part ended there (a Saturday: Friday)."""
    return cal.dates[_latest_traded(cal, now, parts)[1]]


def _latest_traded(cal, now, parts):
    """latest_traded's walk: (the moment, the calendar index of the trading day it belongs to)."""
    import numpy as np
    pre, op, cl, post = _day_arrays(cal)
    now = int(now)
    k = int(np.searchsorted(pre, now, side="right")) - 1          # the last trading day begun by now
    while k >= 0:
        for on, a, b in zip(parts[::-1], (cl[k], op[k], pre[k]), (post[k], cl[k], op[k])):
            if not on:
                continue
            if int(a) <= now < int(b):
                return now, k
            if int(b) <= now:
                return int(b), k
        k -= 1
    return int(pre[0]), 0


def newest_window(cal, clock, n, size, parts=EVERY_PART, pool=False, whole=False):
    """THE WINDOW THROUGH THE NEWEST CANDLE at the clock's moment: THE SLOT UNDER WAY is the slot holding the latest traded moment whose
    end is still ahead of the clock (a candle is under way until its end passes - drawn with what is known so far); the window is n slots
    ending with it, or with the last whole slot when none is under way. `whole` (a period button): the slot under way
    plus n whole slots before it - 1W on a Monday morning is last week and this morning; on a weekend the last whole week. (a, b)."""
    edge = latest_traded(cal, clock, parts)
    s0 = slot_at(cal, edge, size, parts, pool)
    under = s0 is not None and s0[0] <= edge and s0[1] > int(clock)
    if under:
        return back(cal, s0[0] if whole else s0[1], n, size, parts, pool), s0[1]
    a = back(cal, edge, n, size, parts, pool)
    return a, forward(cal, a, n, size, parts, pool)


def pick(cal, t0, t1, sizes, most, parts=EVERY_PART, pool=False):
    """THE AUTOMATIC SIZE: of `sizes`, the one with the most slots over [t0, t1) that puts at most `most` there - else the one with the
    fewest. Returns (the size, {size: its count})."""
    counts = {sz: count(cal, t0, t1, sz, parts, pool) for sz in sizes}
    order = sorted(sizes, key=lambda sz: -counts[sz])
    return next((sz for sz in order if counts[sz] <= most), order[-1]), counts


def cadence_refused(cal, res, cad):
    """A CLUSTERING CANNOT BE RE-FORMED MORE OFTEN THAN ITS CANDLES ARRIVE: None when `cad` may re-form a clustering of candles of `res` -
    the clustering's own size or any size whose slots are not cut from its candles - else why, in words (a size whose candles lie inside
    the clustering's, nests)."""
    size_of(cad)
    if cad != res and nests(cal, cad, res):
        return "a clustering of %s candles cannot be re-formed every %s: more often than its candles arrive" % (words(res), words(cad))
    return None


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
    """The candle of `size` holding the moment t (nanoseconds): (start, end), or None in no trading day - span_many's arithmetic for one
    moment, on the calendar's own day lists (_day_lists): a reader asking at each step of a run asks no array of one (the rig holds the two
    forms equal at sampled moments of every unit)."""
    n, unit = size_of(size)
    pre, op, cl, post = _day_lists(cal)
    t = int(t)
    k = bisect.bisect_right(pre, t) - 1
    if k < 0 or t >= post[k]:
        return None
    if unit.length is not None:
        if t < op[k]:
            a, b = pre[k], op[k]
        elif t >= cl[k]:
            a, b = cl[k], post[k]
        else:
            a, b = op[k], cl[k]
        w = n * unit.length
        s = a + ((t - a) // w) * w
        return s, min(s + w, b)
    number, first, last = _group_lists(cal, unit, n)
    g = number[k]
    return pre[first[g]], post[last[g]]


def _day_lists(cal):
    """_day_arrays as Python lists of ints, kept on the calendar: the one-moment forms (span, day_of, price_end) read them without numpy."""
    if getattr(cal, "_ns_lists", None) is None:
        cal._ns_lists = tuple([int(x) for x in a] for a in _day_arrays(cal))
        cal._ns_group_lists = {}
    return cal._ns_lists


def _group_lists(cal, unit, n):
    """_groups as Python lists, kept on the calendar beside them."""
    _day_lists(cal)
    key = (unit.name, n)
    if key not in cal._ns_group_lists:
        cal._ns_group_lists[key] = tuple([int(x) for x in a] for a in _groups(cal, unit, n))
    return cal._ns_group_lists[key]


def day_of(cal, t):
    """days_of for one moment: the calendar index of the trading day holding t, -1 for none."""
    pre, _op, _cl, post = _day_lists(cal)
    t = int(t)
    k = bisect.bisect_right(pre, t) - 1
    return k if (k >= 0 and t < post[k]) else -1


def label_at(cal, t):
    """THE LABEL OF THE TRADING DAY HOLDING THE MOMENT t (2026-12-15, the calendar owns the day): the date a person and the archive name
    it by - day_of, the one rule - or None where t lies in no trading day. A reader naming the day of a moment asks this, never a clock's
    date of the moment (the day's start need not lie on its own date)."""
    k = day_of(cal, t)
    return cal.dates[k] if k >= 0 else None


def begun_by(cal, t):
    """THE LAST TRADING DAY BEGUN BY THE MOMENT t (2026-12-15): its calendar index (_begun for one moment, on the day lists) - the day
    under way at t, or between two days the one before - -1 before the first. "Today" is this at now: begun_by(cal, now_ns())."""
    return bisect.bisect_right(_day_lists(cal)[0], int(t)) - 1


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


def _begun_before(cal, t, size, parts):
    """HOW MANY SLOTS OF A SIZE OF FIXED LENGTH BEGAN BEFORE EACH MOMENT of `t` (an array), counted from the calendar's first day over the
    parts shown - count()'s running sum: count(cal, x, y, size, parts) == _begun_before(y) - _begun_before(x), for many moments at once."""
    import numpy as np
    n, unit = size_of(size)
    if unit.length is None:
        raise ValueError("the slots begun before a moment are counted for a size of fixed length: %r" % (size,))
    w = int(n * unit.length)
    pre, op, cl, post = _day_arrays(cal)
    t = np.asarray(t, dtype=np.int64)
    k = np.searchsorted(pre, t, side="right") - 1                      # the last trading day begun by each moment
    kk = np.clip(k, 0, None)
    total = np.zeros(t.shape, dtype=np.int64)
    for on, A, B in zip(parts, (pre, op, cl), (op, cl, post)):
        if not on:
            continue
        A, B = A.astype(np.int64), B.astype(np.int64)
        J = np.where(B > A, -((-(B - A)) // w), 0)                     # the part's slots each day, the last cut short by its end
        before = np.concatenate(([0], np.cumsum(J)))                  # the part's slots in the days before day k
        inside = np.clip(t - A[kk], 0, np.maximum(B[kk] - A[kk], 0))  # how far into the part of its own day the moment lies
        total += np.where(k >= 0, before[kk] + (-((-inside) // w)), 0)
    return total


def _slot_arrays(cal, d0, d1, size, parts):
    """THE CANDLES OF A SIZE HOLDING THE TRADING DAYS [d0, d1) as arrays (starts, ends), in order: a fixed length the slots of those days
    in the parts shown (span's cut, _day_slots'), a size made of trading days the candles holding them (whole)."""
    import numpy as np
    n, unit = size_of(size)
    pre, op, cl, post = _day_arrays(cal)
    if unit.length is None:
        number, first, last = _groups(cal, unit, n)
        g = np.arange(int(number[d0]), int(number[d1 - 1]) + 1)
        return pre[first[g]].astype(np.int64), post[last[g]].astype(np.int64)
    w = int(n * unit.length)
    S, E = [], []
    for on, A, B in zip(parts, (pre, op, cl), (op, cl, post)):
        if not on:
            continue
        a, b = A[d0:d1].astype(np.int64), B[d0:d1].astype(np.int64)
        J = np.where(b > a, -((-(b - a)) // w), 0)
        j = np.arange(int(J.sum()), dtype=np.int64) - np.repeat(np.cumsum(J) - J, J)   # each slot's place in its day's part
        s = np.repeat(a, J) + j * w
        S.append(s)
        E.append(np.minimum(s + w, np.repeat(b, J)))
    S, E = np.concatenate(S), np.concatenate(E)
    o = np.argsort(S, kind="stable")                                   # the parts never overlap: by their starts they are in time order
    return S[o], E[o]


def shares(cal, a, b, size, fine, parts):
    """A CANDLE'S SHARE OF THE CANDLES OF A SIZE (2026-10-18, rule_strategy's "a number per a candle size"; its one definition 2026-12-16):
    for candles [a, b) (arrays of moments), the slots of `fine` in `parts` (the trading minutes) each holds of every candle of `size` it
    overlaps (spans' cut, the parts shown), over that candle's own - added up in their order: a 4h candle its part of the 1-day candle
    holding it, a 1-week candle the 1-day candles it holds (5). A candle of `size` with none of them counts nothing. Many candles at once:
    the larger candles and their minutes are read once, in arrays."""
    import numpy as np
    a, b = np.asarray(a, dtype=np.int64), np.asarray(b, dtype=np.int64)
    out = np.zeros(len(a), dtype=np.float64)
    if not len(a):
        return out
    pre, _op, _cl, post = _day_arrays(cal)
    d0 = int(np.searchsorted(post, int(a.min()), side="right"))
    d1 = int(np.searchsorted(pre, int(b.max()), side="left"))
    if d1 <= d0:
        return out
    PS, PE = _slot_arrays(cal, d0, d1, size, parts)
    tot = _begun_before(cal, PE, fine, parts) - _begun_before(cal, PS, fine, parts)
    p0 = np.searchsorted(PE, a, side="right")                         # the first candle of `size` ending after the candle's start
    p1 = np.searchsorted(PS, b, side="left")                          # past the last one begun before its end
    for j in range(int((p1 - p0).max())):                             # in their order: the sum is the one a walk over them makes
        i = np.nonzero(p0 + j < p1)[0]
        q = p0[i] + j
        x, y = np.maximum(a[i], PS[q]), np.minimum(b[i], PE[q])
        m = _begun_before(cal, y, fine, parts) - _begun_before(cal, x, fine, parts)
        ok = tot[q] > 0
        out[i[ok]] += m[ok] / tot[q][ok]
    return out


SHARE_DAYS = 64                                                       # the trading days a table of shares is computed for at once
shares_made = [0]                                                     # the candles whose share the calendar has computed (the rule rig reads it)


def share(cal, t, res, size, fine, parts):
    """THE SHARE OF THE CANDLE OF `res` HOLDING THE MOMENT t (shares) - read from the calendar's own table: the first ask in a stretch of
    SHARE_DAYS trading days computes the share of every candle of `res` holding them at once, kept on the calendar beside its groups, so a
    run reading one candle at a time asks the calendar a lookup, and each candle's share is computed once in the process. None for a
    moment in no trading day."""
    import numpy as np
    k = day_of(cal, t)
    if k < 0:
        return None
    key = (res, size, fine, tuple(parts), k // SHARE_DAYS)
    got = cal._ns_shares.get(key)
    if got is None:
        d0 = (k // SHARE_DAYS) * SHARE_DAYS
        S, E = _slot_arrays(cal, d0, min(d0 + SHARE_DAYS, len(cal.dates)), res, EVERY_PART)
        got = cal._ns_shares[key] = (S, E, shares(cal, S, E, size, fine, parts))
        shares_made[0] += len(S)
    S, E, sh = got
    i = int(np.searchsorted(S, int(t), side="right")) - 1
    return float(sh[i]) if i >= 0 and int(t) < int(E[i]) else None


def window_asked(q):
    """A SERIES' WINDOW IS A STRETCH OF MOMENTS (2026-10-11, step 7): an ask's t0= / t1= (its parsed query, {name: [values]}) in epoch
    milliseconds - the browser's clock - as moments in nanoseconds (absent: open). The page asks in moments; no date names a window."""
    g = lambda k: (q.get(k) or [""])[0]
    return tuple(int(g(k)) * 1_000_000 if g(k) not in ("", "null") else None for k in ("t0", "t1"))


def now_ns():
    """Now, as a moment (a whole nanosecond since the epoch)."""
    return inst(now())


def by_now(t):
    """A MOMENT AS THIS INSTANCE CAN KNOW IT (THE INSTANCE'S MOMENT BOUNDS EVERY READ): t, or now when t lies after it - None, now. An
    instance stands at its now (the wall clock, or the moment ORCHARD_NOW pins): nothing after it exists for it, so a reach laid past it
    and a moment an ask names past it are both now. The one definition every layer that holds or reads data through a moment cuts by."""
    n = now_ns()
    return n if t is None else min(int(t), n)


def next_session(cal, t):
    """THE FIRST SESSION OPENING AFTER t: (open, close) - a market-on-open placed at t fills at that open. None past the calendar."""
    k = bisect.bisect_right(cal.opens, int(t))
    return (cal.opens[k], cal.closes[k]) if k < len(cal.opens) else None


def session_at(cal, t):
    """The session in progress at t (open <= t < close): (open, close), else None."""
    k = bisect.bisect_right(cal.opens, int(t)) - 1
    return (cal.opens[k], cal.closes[k]) if k >= 0 and int(t) < cal.closes[k] else None


def sessions_closed_by(cal, t):
    """THE SESSIONS CLOSED BY THE MOMENT t, NEWEST FIRST (2026-11-02, the last close of a life that ended): (k - the calendar's own index a
    record's day is read by -, open, close)."""
    k = bisect.bisect_right(cal.closes, int(t)) - 1
    while k >= 0:
        yield k, cal.opens[k], cal.closes[k]
        k -= 1


def session_for_close(cal, t):
    """The first session whose market-on-close cutoff is not yet past at t: (open, close) - a market-on-close placed at t fills at its
    closing auction. None past the calendar."""
    k = bisect.bisect_left(cal.closes, int(t) + MOC_CUTOFF)
    return (cal.opens[k], cal.closes[k]) if k < len(cal.opens) else None


def parts_at(cal, t):
    """The parts of the trading day holding t (days_of, the one rule): (the pre-market's start, the open, the close, the after-hours' end), else None."""
    pre, op, cl, post = _day_arrays(cal)
    k = int(days_of(cal, [int(t)])[0])
    return (int(pre[k]), int(op[k]), int(cl[k]), int(post[k])) if k >= 0 else None


def horizon(cal):
    """THE MOMENT THE CALENDAR REACHES: the end of its last trading day (2026-11-03: the universes' cube is laid through it)."""
    return int(_day_arrays(cal)[3][-1])


def newest_ended(cal, t):
    """THE NEWEST TRADING DAY ENDED BY THE MOMENT t (its end at or before t), as its date - None before the first: the day a book decides
    on is the calendar's fact, never a reading of the data (whether what the decision reads is known is the decision's own read)."""
    import numpy as np
    k = int(np.searchsorted(_day_arrays(cal)[3], int(t), side="right")) - 1
    return cal.dates[k] if k >= 0 else None


def last_closes(cal, ends):
    """THE CLOSE OF EACH CANDLE'S LAST TRADING DAY (numpy, nanoseconds): the session close of the trading day holding the last moment of a candle
    ending at each of `ends`, -1 where that moment lies in none."""
    import numpy as np
    ends = np.asarray(ends, dtype=np.int64)
    k = days_of(cal, ends - 1)
    return np.where(k >= 0, _day_arrays(cal)[2][np.clip(k, 0, None)], -1)


def price_ends(cal, ends):
    """The moment each candle ending at `ends` stops having prices (numpy): its own end, or - when it reaches past its last trading day's session -
    that session's close (the closing auction is the close's print; the engine reads the regular session)."""
    import numpy as np
    ends = np.asarray(ends, dtype=np.int64)
    cl = last_closes(cal, ends)
    return np.where(cl >= 0, np.minimum(ends, cl), ends)


def last_close(cal, end):
    """last_closes for one candle (day_of on the calendar's day lists)."""
    k = day_of(cal, int(end) - 1)
    return _day_lists(cal)[2][k] if k >= 0 else -1


def price_end(cal, end):
    """price_ends for one candle (last_close)."""
    end = int(end)
    cl = last_close(cal, end)
    return min(end, cl) if cl >= 0 else end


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


_PINNED = os.environ.get("ORCHARD_NOW") or None   # THE FROZEN WORLD (2026-10-31): a proving instance's clock, pinned at one moment (epoch ms)


def frozen():
    """Whether this instance's clock is pinned (ORCHARD_NOW): a proving instance reading the machine's data as it stood then."""
    return _PINNED is not None


def now():
    """Now, in exchange time: the pinned moment in a frozen instance, the wall clock otherwise."""
    if _PINNED is not None:
        return dt.datetime.fromtimestamp(int(_PINNED) / 1000.0, tz=dt.timezone.utc).astimezone(ET)
    return dt.datetime.now(ET)


def moment(t):
    """A moment (nanoseconds since the epoch) as an exchange-time datetime (to the microsecond, Python's finest)."""
    return (EPOCH + dt.timedelta(microseconds=t // 1000)).astimezone(ET)


def stamp(d):
    """An aware datetime as the exchange-time stamp IBKR stamps its executions with - YYYYMMDD-HH:MM:SS - the one form the ledger
    records a moment in (a fill's `at`, an orders record's `at`)."""
    return d.astimezone(ET).strftime("%Y%m%d-%H:%M:%S")


def stamped(s):
    """A ledger stamp (YYYYMMDD-HH:MM:SS, exchange time) as its moment: an order placed at 09:30:20 is after the 09:30 opening print."""
    return et("%s-%s-%s" % (s[0:4], s[4:6], s[6:8]), s[9:14], int(s[15:17]))


def today():
    """Today's date in exchange time (ISO) - a calendar date, not a session: on a holiday or a weekend it is that day."""
    return now().date().isoformat()


def _selftest():
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    import subprocess
    once = subprocess.run([sys.executable, "-c", "import sys, threading; sys.path.insert(0, %r)\n"
                           "import exchange_calendars as xc, exchange_time as XT\n"
                           "built, was = [], xc.get_calendar\n"
                           "xc.get_calendar = lambda *a, **k: (built.append(1), was(*a, **k))[1]\n"
                           "got = []\n"
                           "ths = [threading.Thread(target=lambda: got.append(XT.Calendar.xnys())) for _ in range(4)]\n"
                           "[t.start() for t in ths]; [t.join() for t in ths]\n"
                           "print(len(built), len(got), len({id(c) for c in got}))" % os.path.dirname(os.path.abspath(__file__))],
                          capture_output=True, text=True, timeout=300).stdout.split()
    chk("ONE CALENDAR PER PROCESS (2026-11-07): four threads asking a fresh process for it at once - one build, the same calendar for all four (a functools cache built it once per caller)",
        once == ["1", "4", "1"], once)
    n_ = now_ns()
    chk("A MOMENT AS THIS INSTANCE CAN KNOW IT: one before now is itself, one after now is now, none is now",
        by_now(n_ - 10 ** 9) == n_ - 10 ** 9 and by_now(n_ + 86_400 * 10 ** 9) <= now_ns() and by_now(None) >= n_)
    cal = Calendar.xnys()
    chk("the calendar: 2018-05-09 opens 09:30 and closes 16:00 exchange time; 2025-11-28 closes early at 13:00 and its market-on-close cutoff is 12:50; 2025-12-25 is no session",
        wall(cal.open("2018-05-09")) == "2018-05-09 09:30" and wall(cal.close("2018-05-09")) == "2018-05-09 16:00" and wall(cal.close("2025-11-28")) == "2025-11-28 13:00"
        and wall(session_for_close(cal, et("2025-11-28", "12:50"))[1] - MOC_CUTOFF) == "2025-11-28 12:50" and not cal.has("2025-12-25"))
    chk("THE SESSIONS AS MOMENTS (2026-10-12): after Friday 2024-03-01 17:00 the next session opens Monday 03-04 09:30; at 03-04 12:00 the session in progress closes 16:00, at 16:00 none is; "
        "a market-on-close placed 03-04 15:49 belongs to 03-04 (its 15:50 cutoff not past), placed 15:51 to 03-05; the parts at 03-04 02:00 are 00:00 / 09:30 / 16:00 / 03-05 00:00, on Saturday none",
        wall(next_session(cal, et("2024-03-01", "17:00"))[0]) == "2024-03-04 09:30" and wall(session_at(cal, et("2024-03-04", "12:00"))[1]) == "2024-03-04 16:00"
        and session_at(cal, et("2024-03-04", "16:00")) is None and wall(session_for_close(cal, et("2024-03-04", "15:49"))[1]) == "2024-03-04 16:00"
        and wall(session_for_close(cal, et("2024-03-04", "15:51"))[1]) == "2024-03-05 16:00"
        and [wall(x) for x in parts_at(cal, et("2024-03-04", "02:00"))] == ["2024-03-04 00:00", "2024-03-04 09:30", "2024-03-04 16:00", "2024-03-05 00:00"]
        and parts_at(cal, et("2024-03-02", "12:00")) is None)
    # THE ONE CUT BY HAND (in nanoseconds): a candle of fixed length counted from the start of its part of
    # the day, the part's end cutting the last
    d1 = "2024-03-04"
    op1, cl1 = cal.open(d1), cal.close(d1)
    hm = lambda ab: (wall(ab[0])[11:], wall(ab[1])[11:])
    M = size_of("1m")[1].length                                       # the rig steps through every minute of the stretches it lays out
    c60 = [hm(x) for x in sorted({span(cal, t, "1h") for t in range(op1, cl1, M)})]
    c120 = [hm(x) for x in sorted({span(cal, t, "2h") for t in range(op1, cl1, M)})]
    ope, cle = cal.open("2025-11-28"), cal.close("2025-11-28")
    e60 = [hm(x) for x in sorted({span(cal, t, "1h") for t in range(ope, cle, M)})]
    chk("THE ONE CUT BY HAND: an hour candle is counted from the open - 09:30-10:30 ... 14:30-15:30, then 15:30-16:00 cut by the close; two hours 09:30-11:30 ... 15:30-16:00; an early close ends 12:30-13:00; the pre-market is cut from midnight (its last 09:00-09:30), the after-hours from the close; a day with no session has none",
        c60 == [("09:30", "10:30"), ("10:30", "11:30"), ("11:30", "12:30"), ("12:30", "13:30"), ("13:30", "14:30"), ("14:30", "15:30"), ("15:30", "16:00")]
        and c120 == [("09:30", "11:30"), ("11:30", "13:30"), ("13:30", "15:30"), ("15:30", "16:00")] and e60[-1] == ("12:30", "13:00") and len(e60) == 4
        and hm(span(cal, op1 - M, "1h")) == ("09:00", "09:30") and hm(span(cal, et(d1, "04:00"), "1h")) == ("04:00", "05:00") and hm(span(cal, cl1 + 5 * M, "1h")) == ("16:00", "17:00")
        and hm(span(cal, cle + 5 * M, "1h")) == ("13:00", "14:00") and span(cal, et("2024-03-02", "10:00"), "1h") is None, str((c60, c120, e60)))
    import numpy as np
    # THE TIMESTAMP IN EXCHANGE TIME, DAYLIGHT SAVING BY THE RULES: 2026-03-06 15:00 UTC is 10:00 EST; 2026-03-09 14:00 UTC is 10:00 EDT
    a1 = at_ms(int(dt.datetime(2026, 3, 6, 15, 0, tzinfo=dt.timezone.utc).timestamp() * 1000))
    a2 = at_ms(int(dt.datetime(2026, 3, 9, 14, 0, tzinfo=dt.timezone.utc).timestamp() * 1000))
    a3 = at_ms(int(dt.datetime(2026, 11, 2, 15, 0, tzinfo=dt.timezone.utc).timestamp() * 1000))
    chk("a Polygon timestamp in exchange time, daylight saving by the zone's rules: 10:00 EST before 2026-03-08, 10:00 EDT after it, 10:00 EST again after 2026-11-01",
        a1.strftime("%Y-%m-%d %H:%M") == "2026-03-06 10:00" and a2.strftime("%Y-%m-%d %H:%M") == "2026-03-09 10:00" and a3.strftime("%Y-%m-%d %H:%M") == "2026-11-02 10:00",
        str((a1, a2, a3)))
    d28, thx = "2025-11-28", et("2025-11-27", "12:00")
    on28 = [et(d28, "00:00"), et(d28, "05:00"), et(d28, "09:30"), et(d28, "11:00")]
    chk("ONE RULE FOR THE DAY A MOMENT FALLS IN (its whole date in New York time): from its 00:00, before the open and after it, 2025-11-28 for session_of, days_of, parts_at and closes_at alike; on Thanksgiving the last begun (the 26th) for session_of, none for the others",
        all(cal.session_of(x)[0] == d28 for x in on28) and list(days_of(cal, on28)) == [cal.index(d28)] * 4 and all(parts_at(cal, x) == parts_ns(cal, d28) for x in on28)
        and list(closes_at(cal, on28)) == [cal.close(d28)] * 4 and cal.session_of(thx)[0] == "2025-11-26" and int(days_of(cal, [thx])[0]) == -1
        and parts_at(cal, thx) is None and int(closes_at(cal, [thx])[0]) == -1, [cal.session_of(x)[0] for x in on28])
    d1 = "2025-12-01"
    k1, (pre1, _o1, _c1, post1) = cal.index(d1), _day_arrays(cal)
    asked1 = et(d1, "09:35")
    reach1 = asked1 - 1_800 * NS                                                # the feed trails the market: its reach lies before the open
    seen1 = lambda j: int(post1[j]) if j < k1 else int(pre1[j]) - 1             # every day before seen whole by the store, the session under way never asked
    rep1 = lambda: [(d1, reach1, asked1)]
    r_t = reached_by(cal, seen1, rep1, asked1 + 30 * NS)
    chk("THE REACH IS A FIXED POINT (2026-11-11, the tree's 114 s at the open): a reply asked in a session's first half hour reaches back before the open; asked at that reach, reached_by says the same reach and the same reply - the moment is its own day's, never the day before's, seen whole with no reply",
        r_t == (reach1, asked1) and reached_by(cal, seen1, rep1, reach1) == r_t, (r_t, reached_by(cal, seen1, rep1, reach1)))
    k = cal.last_closed(et("2025-11-28", "13:00"))
    k2 = cal.last_closed(et("2025-11-28", "12:59"))
    chk("the last session closed by an instant: at 13:00 on the day after Thanksgiving it is that day (an early close); a minute earlier, the day before Thanksgiving",
        cal.dates[k] == "2025-11-28" and cal.dates[k2] == "2025-11-26", str((cal.dates[k], cal.dates[k2])))
    chk("today and now are exchange time", now().tzinfo is ET and today() == now().date().isoformat())
    # THE SLOTS OF A SIZE (2026-10-12): counted and walked by the cut, by hand
    SES = (False, True, False)
    sun = et("2026-10-11", "12:00")                                                            # a Sunday noon
    chk("two hours back from a Sunday noon, the session shown: Friday 14:30 - the last two hour slots the market traded; one week back: Monday 10-05 00:00; "
        "one trading day back: Friday 10-09 00:00; twelve months back: 2025-11-03 (October began before that Sunday: it is one of them, as it stands)",
        wall(back(cal, sun, 2, "1h", SES)) == "2026-10-09 14:30" and wall(back(cal, sun, 1, "1W")) == "2026-10-05 00:00"
        and wall(back(cal, sun, 1, "1D")) == "2026-10-09 00:00" and wall(back(cal, sun, 12, "1M")) == "2025-11-03 00:00",
        [wall(back(cal, sun, 2, "1h", SES)), wall(back(cal, sun, 1, "1W")), wall(back(cal, sun, 1, "1D")), wall(back(cal, sun, 12, "1M"))])
    chk("forward from Friday's close, the session shown: one hour slot ends Monday 10:30 (counted from the open); from Thursday 10-08 noon the next two whole days are Friday and Monday, ending Tuesday 00:00",
        wall(forward(cal, et("2026-10-09", "16:00"), 1, "1h", SES)) == "2026-10-12 10:30" and wall(forward(cal, et("2026-10-08", "12:00"), 2, "1D")) == "2026-10-13 00:00",
        [wall(forward(cal, et("2026-10-09", "16:00"), 1, "1h", SES)), wall(forward(cal, et("2026-10-08", "12:00"), 2, "1D"))])
    w5 = window(cal, "15m", 5, SES, around=et("2026-10-07", "12:05"))
    chk("five quarter-hours around 12:05: the slot 12:00 - 12:15 the middle - 11:30 to 12:45", (wall(w5[0]), wall(w5[1])) == ("2026-10-07 11:30", "2026-10-07 12:45"), w5)
    SESO = (False, True, False)
    chk("the latest moment the market was trading: Monday 00:45 with the session alone is Friday 16:00, Monday 10:00 is 10:00 itself, Saturday noon is Friday 16:00; "
        "with every part Saturday noon is Friday's midnight and Monday 00:45 is 00:45 (the pre-market part shown); two hours back from Monday 00:45 are Friday's last two",
        wall(latest_traded(cal, et("2026-10-12", "00:45"), SESO)) == "2026-10-09 16:00" and wall(latest_traded(cal, et("2026-10-12", "10:00"), SESO)) == "2026-10-12 10:00"
        and wall(latest_traded(cal, et("2026-10-10", "12:00"), SESO)) == "2026-10-09 16:00" and wall(latest_traded(cal, et("2026-10-10", "12:00"))) == "2026-10-10 00:00"
        and wall(latest_traded(cal, et("2026-10-12", "00:45"))) == "2026-10-12 00:45"
        and wall(back(cal, latest_traded(cal, et("2026-10-12", "00:45"), SESO), 2, "1h", SESO)) == "2026-10-09 14:30",
        [wall(latest_traded(cal, et("2026-10-12", "00:45"), SESO)), wall(latest_traded(cal, et("2026-10-12", "10:00"), SESO)), wall(latest_traded(cal, et("2026-10-10", "12:00"), SESO)),
         wall(latest_traded(cal, et("2026-10-10", "12:00"))), wall(latest_traded(cal, et("2026-10-12", "00:45")))])
    wk = window(cal, "1D", 3, end=et("2026-10-13", "00:00"))
    chk("three trading days ending at Tuesday 00:00: Thursday 10-08 00:00 on (the weekend no slot)", (wall(wk[0]), wall(wk[1])) == ("2026-10-08 00:00", "2026-10-13 00:00"), wk)
    mon = et("2026-10-12", "10:30")                                                            # a Monday morning, the market open
    nw = newest_window(cal, mon, 1, "1W", SESO, whole=True)
    nq = newest_window(cal, mon, 4, "15m", SESO)
    sat = newest_window(cal, et("2026-10-10", "12:00"), 1, "1W", SESO, whole=True)
    mid = newest_window(cal, et("2026-10-12", "00:45"), 1, "1D", SESO, whole=True)
    chk("THE SLOT UNDER WAY AND A PERIOD: at Monday 10:30, 1W whole = last week and the week under way (10-05 00:00 to 10-17 00:00); four quarter-hours "
        "through the newest = the one under way (10:30 - 10:45) and three before; on a Saturday 1W = the last whole week; at Monday 00:45 (nothing traded yet) 1D = Friday whole",
        (wall(nw[0]), wall(nw[1])) == ("2026-10-05 00:00", "2026-10-17 00:00") and (wall(nq[0]), wall(nq[1])) == ("2026-10-12 09:45", "2026-10-12 10:45")
        and (wall(sat[0]), wall(sat[1])) == ("2026-10-05 00:00", "2026-10-10 00:00") and (wall(mid[0]), wall(mid[1])) == ("2026-10-09 00:00", "2026-10-10 00:00"),
        [(wall(x[0]), wall(x[1])) for x in (nw, nq, sat, mid)])
    w3 = back(cal, et("2026-10-14", "11:00"), 3, "1D", SESO)
    w3b = back(cal, et("2026-10-14", "00:00"), 3, "1D", SESO)
    f2 = forward(cal, et("2026-10-14", "11:00"), 2, "1D", SESO)
    wk = back(cal, et("2026-10-14", "11:00"), 2, "1W", SESO)
    chk("A WINDOW IS n CANDLES OF A SIZE ENDING AT A MOMENT: three trading days ending Wednesday 11:00 begin Monday (the Wednesday candle as it stands at 11:00 and two whole "
        "ones); at Wednesday 00:00 the three whole days Friday to Tuesday; two weeks ending Wednesday 11:00 begin the Monday before; the next two whole trading days from "
        "Wednesday 11:00 end with Friday",
        wall(w3) == "2026-10-12 00:00" and wall(w3b) == "2026-10-09 00:00" and wall(wk) == "2026-10-05 00:00" and wall(f2) == "2026-10-17 00:00", [wall(x) for x in (w3, w3b, wk, f2)])
    b1 = slots(cal, et("2026-10-12", "00:00"), et("2026-10-13", "15:00"), "1W")
    b3 = slots(cal, et("2026-09-28", "00:00"), et("2026-10-13", "15:00"), "1W")
    b0 = slots(cal, et("2026-10-12", "00:00"), et("2026-10-12", "00:00"), "1W")
    bm = slots(cal, et("2026-10-13", "14:50"), et("2026-10-13", "15:00"), "1m", SES)
    bw = slots(cal, et("2026-09-14", "00:00"), et("2026-10-10", "00:00"), "1W")
    chk("A SLOT IS IN A STRETCH WHEN IT BEGINS IN IT: from Monday 00:00 to Tuesday 15:00 the week under way is the one slot (its middle still ahead); from 09-28 three "
        "weeks; an empty stretch none; ten minutes 14:50 - 15:00 (the one begun at 15:00 not); four whole weeks from 09-14 to 10-10, counted the same",
        [(wall(s), wall(e)) for s, e in b1] == [("2026-10-12 00:00", "2026-10-17 00:00")] and len(b3) == 3 and b0 == [] and len(bm) == 10
        and wall(bm[-1][0]) == "2026-10-13 14:59" and len(bw) == 4 and count(cal, et("2026-09-14", "00:00"), et("2026-10-10", "00:00"), "1W") == 4
        and count(cal, et("2026-09-28", "00:00"), et("2026-10-13", "15:00"), "1W") == 3 and count(cal, et("2026-10-13", "14:50"), et("2026-10-13", "15:00"), "1m", SES) == 10,
        (b1, len(b3), b0, len(bm)))
    s0 = et("2026-10-13", "10:50")
    chk("A STRIDE KEEPS ITS PLACE INSIDE THE SLOT: five trading days back from Tuesday 10:50 = the Tuesday before at 10:50, and five forward from there = the start; "
        "a month back = 09-13 10:50; two hours back inside the session = 15:50 the day before (the last hour cut short at the close); from 11:25, clipped to that hour's end; "
        "Saturday noon one trading day back = Thursday's end (Saturday lies in no slot: Friday's end stands for it)",
        wall(stride(cal, s0, -5, "1D", SESO)) == "2026-10-06 10:50" and stride(cal, stride(cal, s0, -5, "1D", SESO), 5, "1D", SESO) == s0
        and wall(stride(cal, s0, -1, "1M")) == "2026-09-13 10:50" and wall(stride(cal, s0, -2, "1h", SESO)) == "2026-10-12 15:50"
        and wall(stride(cal, et("2026-10-13", "11:25"), -2, "1h", SESO)) == "2026-10-12 15:59" and wall(stride(cal, et("2026-10-10", "12:00"), -1, "1D", SESO)) == "2026-10-08 23:59",
        [wall(stride(cal, s0, -5, "1D", SESO)), wall(stride(cal, stride(cal, s0, -5, "1D", SESO), 5, "1D", SESO)), wall(stride(cal, s0, -1, "1M")), wall(stride(cal, s0, -2, "1h", SESO)),
         wall(stride(cal, et("2026-10-13", "11:25"), -2, "1h", SESO)), wall(stride(cal, et("2026-10-10", "12:00"), -1, "1D", SESO))])
    chk("the one door for many dates: stretches() answers stretch() pair for pair (a session, a weekend's dates, a span across a holiday)",
        stretches(cal, [("2024-03-04", "2024-03-04"), ("2024-03-02", "2024-03-03"), ("2024-03-28", "2024-04-02")])
        == [stretch(cal, "2024-03-04", "2024-03-04"), stretch(cal, "2024-03-02", "2024-03-03"), stretch(cal, "2024-03-28", "2024-04-02")])
    cut_ = window(cal, "1M", 3, end=et("2026-10-05", "00:00"))
    chk("A WINDOW ENDING AT A MOMENT HOLDS THE CANDLE THE MOMENT IS IN (2026-10-14): three months ending at Monday 10-05 00:00 are August, September and "
        "October as it stands on that Monday - the window begins with August's first session and ends at the moment asked",
        (wall(cut_[0]), wall(cut_[1])) == ("2026-08-03 00:00", "2026-10-05 00:00"), cut_)
    s7 = window(cal, "1D", 3, start=et("2026-10-07", "12:01"))
    s8 = window(cal, "1D", 3, start=et("2026-10-07", "12:00"))
    chk("three trading days starting from Wednesday noon, or a minute past it: Wednesday began before either - Thursday, Friday, Monday, whole, ending Tuesday 00:00",
        (wall(s7[0]), wall(s7[1])) == ("2026-10-08 00:00", "2026-10-13 00:00") and (wall(s8[0]), wall(s8[1])) == ("2026-10-08 00:00", "2026-10-13 00:00"), (s7, s8))
    import random as _rnd
    rg = _rnd.Random(3)
    bad = []
    for _ in range(60):
        d0 = cal.dates[rg.randrange(cal.index("2024-01-02"), cal.index("2026-09-01"))]
        t0 = et(d0, "%02d:%02d" % (rg.randrange(0, 24), rg.choice((0, 7, 30, 59))))
        t1 = t0 + rg.choice((3600 * NS, 86400 * NS, 5 * 86400 * NS, 40 * 86400 * NS, 400 * 86400 * NS))
        for sz in ("1m", "15m", "1h", "4h", "1D", "1W", "1M"):
            for parts, pool in ((SES, False), (EVERY_PART, False), (EVERY_PART, True)):
                c, got = count(cal, t0, t1, sz, parts, pool), slots(cal, t0, t1, sz, parts, pool)
                if c != len(got):
                    bad.append((d0, sz, parts, pool, c, len(got)))
                if got and (back(cal, t1, len(got), sz, parts, pool) != got[0][0] or forward(cal, t0, len(got), sz, parts, pool) != got[-1][1]):
                    bad.append(("walk", d0, sz, parts, pool))
    chk("counted = listed, and walking back / forward over the listed slots lands on their ends: 60 random stretches x 7 sizes x 3 part settings", not bad, bad[:4])
    bad = []
    for _ in range(60):
        k0_ = rg.randrange(cal.index("2024-01-02"), cal.index("2026-09-01"))
        t0, t1 = (et(cal.dates[k_], "%02d:%02d" % (rg.randrange(0, 24), rg.choice((0, 7, 30, 59)))) for k_ in (k0_, k0_ + rg.choice((0, 0, 1, 30))))
        for sz in ("1m", "15m", "1h", "4h"):
            for parts in (SES, EVERY_PART, (True, False, True)):
                bb = _begun_before(cal, [t0, t1], sz, parts)
                if t1 > t0 and int(bb[1] - bb[0]) != count(cal, t0, t1, sz, parts):
                    bad.append((wall(t0), wall(t1), sz, parts, int(bb[1] - bb[0]), count(cal, t0, t1, sz, parts)))
    chk("THE COUNT'S RUNNING SUM: the slots begun before t1 less those begun before t0 are count()'s slots in [t0, t1) - 60 random stretches x 4 fixed lengths x 3 part settings", not bad, bad[:4])
    fine_, sizes_ = (size_named(1, "minute"),), [size_named(n_, u_) for n_, u_ in ((15, "minute"), (1, "hour"), (4, "hour"), (1, "day"), (1, "week"), (1, "month"), (30, "minute"))]
    walked = lambda a_, b_, z_, f_: sum([count(cal, max(a_, pa), min(b_, pb), f_, SES) / count(cal, pa, pb, f_, SES) for pa, pb in spans(cal, a_, b_, z_, SES) if count(cal, pa, pb, f_, SES)], 0.0)   # the definition walked by hand: each candle of z_ it overlaps, in order
    d_a, d_b = cal.index("2025-11-20"), cal.index("2025-12-10")          # Thanksgiving's early close and a month's end among them
    bad, n_sh = [], 0
    for res_ in sizes_[:6]:
        S_, E_ = _slot_arrays(cal, d_a, d_b, res_, EVERY_PART)
        for z_ in sizes_[1:]:
            for f_ in fine_:
                got_ = shares(cal, S_, E_, z_, f_, SES)
                for i_ in range(len(S_)):
                    one_ = share(cal, int(S_[i_]), res_, z_, f_, SES)
                    want_ = walked(int(S_[i_]), int(E_[i_]), z_, f_)
                    n_sh += 1
                    if not (got_[i_] == want_ == one_):
                        bad.append((res_, z_, wall(int(S_[i_])), float(got_[i_]), one_, want_))
    chk("A CANDLE'S SHARE OF THE CANDLES OF A SIZE: shares() and share() (the calendar's table) equal, to the last bit, the walk over each candle of the size it overlaps - "
        "every candle of 15m, 1h, 4h, 1D, 1W and 1M holding 2025-11-20 .. 12-10 (Thanksgiving's early close, a month's end), per 1h, 4h, 1D, 1W, 1M and 30m (%d shares)" % n_sh,
        not bad and n_sh > 2000, bad[:4])
    H_, D_, W_ = sizes_[1], sizes_[3], sizes_[4]
    sh_h, sh_w, sh_p, sh_s = (share(cal, et(d_, hm_), r_, D_, fine_[0], SES) for d_, hm_, r_ in (("2025-11-28", "12:40", H_), ("2025-11-25", "12:10", W_), ("2025-11-25", "08:10", H_), ("2025-11-29", "12:00", H_)))
    chk("...BY HAND: the 12:30 hour of the day after Thanksgiving (an early close at 13:00) is 30 of its 210 minutes; Thanksgiving week holds four 1-day candles (4.0); a pre-market hour none; a Saturday no candle",
        sh_h == 30 / 210 and sh_w == 4.0 and sh_p == 0.0 and sh_s is None, (sh_h, sh_w, sh_p, sh_s))
    menu = ["1D", "1W", "1h", "15m"]
    chosen, counts_ = pick(cal, et("2026-09-11", "00:00"), et("2026-10-10", "00:00"), menu, 300, SES)
    chk("the automatic size over a month of sessions: the hour (147 slots - the most under 300); the quarter-hour has 546; four weeks (the one begun before the stretch is not in it)",
        chosen == menu[2] and [counts_[m] for m in menu] == [21, 4, 147, 546], counts_)
    chk("a moment as the ledger stamps it: the close of 2026-03-06 is 20260306-16:00:00 (EST), of 2026-03-09 20260309-16:00:00 (EDT); a Polygon minute the same form",
        stamp(moment(cal.close("2026-03-06"))) == "20260306-16:00:00" and stamp(moment(cal.close("2026-03-09"))) == "20260309-16:00:00" and stamp(a2) == "20260309-10:00:00"
        and moment(et("2025-11-28", "12:50")).strftime("%H:%M") == "12:50")
    chk("a stamp read back is its moment: 20260309-09:30:20 is twenty seconds after the open (EDT), 20260306-16:00:00 the close (EST)",
        stamped("20260309-09:30:20") == cal.open("2026-03-09") + 20 * NS and stamped("20260306-16:00:00") == cal.close("2026-03-06") and stamped(stamp(moment(cal.open("2026-03-09")))) == cal.open("2026-03-09"))
    chk("the monthly options expiration: the third Friday (2026-01-16), or the session before it when the Friday is a holiday (2025-04-18 Good Friday -> 2025-04-17)",
        monthly_expiration(2026, 1, cal) == "2026-01-16" and monthly_expiration(2025, 4, cal) == "2025-04-17" and monthly_expiration(2024, 3, cal) == "2024-03-15",
        str((monthly_expiration(2026, 1, cal), monthly_expiration(2025, 4, cal), monthly_expiration(2024, 3, cal))))
    chk("the session on or before: a Saturday is its Friday, Thanksgiving is the Wednesday before, a session is itself",
        session_on_or_before("2025-11-29", cal) == "2025-11-28" and session_on_or_before("2025-11-27", cal) == "2025-11-26" and session_on_or_before("2025-11-26", cal) == "2025-11-26")
    sch = cal.schedule(cal.index("2025-11-26"), cal.index("2025-11-26") + 3)
    chk("the page's schedule: 2025-11-26, then 2025-11-28 closing early at 13:00 (Thanksgiving skipped), then 2025-12-01; instants in milliseconds",
        [x["date"] for x in sch] == ["2025-11-26", "2025-11-28", "2025-12-01"] and wall(sch[1]["close"] * 1_000_000) == "2025-11-28 13:00" and wall(sch[0]["pre"] * 1_000_000) == "2025-11-26 00:00",
        str([(x["date"], wall(x["close"] * 1_000_000)) for x in sch]))
    # THE ONE CUT IN NANOSECONDS (2026-10-11): one rule for every size
    hms = lambda ab: None if ab is None else (wall(ab[0], True), wall(ab[1], True))
    t_ = np.concatenate([np.arange(et(d, "04:00"), et(d, "20:00"), M, dtype=np.int64) for d in ("2024-03-08", "2024-03-11", "2025-11-28")])
    hours = all(np.array_equal(span_many(cal, t_, a)[0], span_many(cal, t_, b)[0]) and np.array_equal(span_many(cal, t_, a)[1], span_many(cal, t_, b)[1])
                for a, b in (("1h", "60m"), ("4h", "240m"), ("60s", "1m")))
    chk("an hour is 60 minutes, 4 hours 240, 60 seconds a minute - for every minute of three days 04:00-20:00 (an early close and a daylight-saving change among them)", hours)
    op_ = et("2024-03-04", "09:30")
    cl_ = et("2024-03-04", "16:00")
    chk("seconds by hand: a 10-second candle at 09:30:05 is 09:30:00-09:30:10; 7-second candles from the open, the close cutting the last: 23,400 seconds are 3,342 whole candles and 6 seconds, so 15:59:54-16:00:00 holds 15:59:59; the pre-market's first from 00:00:00",
        hms(span(cal, op_ + 5 * NS, "10s")) == ("2024-03-04 09:30:00", "2024-03-04 09:30:10")
        and hms(span(cal, cl_ - NS, "7s")) == ("2024-03-04 15:59:54", "2024-03-04 16:00:00")
        and hms(span(cal, et("2024-03-04", "00:00", 3), "7s")) == ("2024-03-04 00:00:00", "2024-03-04 00:00:07"),
        str((hms(span(cal, op_ + 5 * NS, "10s")), hms(span(cal, cl_ - NS, "7s")))))
    day = ("2024-03-04 00:00:00", "2024-03-05 00:00:00")
    chk("a trading day by hand - its whole date in New York time: 00:00, 03:59:59, 20:00 and 23:59:59 lie in 2024-03-04 00:00 - 03-05 00:00; the next midnight in the next day; a Saturday in none; the early close of 2025-11-28 still its whole date",
        all(hms(span(cal, et("2024-03-04", hh, ss), "1D")) == day for hh, ss in (("00:00", 0), ("03:59", 59), ("20:00", 0), ("23:59", 59)))
        and hms(span(cal, et("2024-03-05", "00:00"), "1D")) == ("2024-03-05 00:00:00", "2024-03-06 00:00:00")
        and span(cal, et("2024-03-02", "12:00"), "1D") is None
        and hms(span(cal, et("2025-11-28", "12:00"), "1D")) == ("2025-11-28 00:00:00", "2025-11-29 00:00:00"))
    chk("weeks and months by hand: Thanksgiving week 2025-11-24 00:00 - 11-29 00:00; a week across a month end 2024-01-29 - 02-03 00:00; an ISO week across a year end 2024-12-30 - 2025-01-04 00:00; February 2024 from 02-01 00:00 to 03-01 00:00",
        hms(span(cal, et("2025-11-26", "12:00"), "1W")) == ("2025-11-24 00:00:00", "2025-11-29 00:00:00")
        and hms(span(cal, et("2024-01-31", "12:00"), "1W")) == ("2024-01-29 00:00:00", "2024-02-03 00:00:00")
        and hms(span(cal, et("2024-12-31", "12:00"), "1W")) == ("2024-12-30 00:00:00", "2025-01-04 00:00:00")
        and hms(span(cal, et("2024-02-15", "12:00"), "1M")) == ("2024-02-01 00:00:00", "2024-03-01 00:00:00"))
    two = lambda d: hms(span(cal, et(d, "12:00"), "2D"))
    chk("two trading days counted from the week's start: Mon-Tue, Wed-Thu, then Fri alone; in Thanksgiving week (no Thursday) Mon-Tue, then Wed with Fri",
        two("2024-03-04") == two("2024-03-05") == ("2024-03-04 00:00:00", "2024-03-06 00:00:00") and two("2024-03-07") == ("2024-03-06 00:00:00", "2024-03-08 00:00:00")
        and two("2024-03-08") == ("2024-03-08 00:00:00", "2024-03-09 00:00:00") and two("2025-11-28") == ("2025-11-26 00:00:00", "2025-11-29 00:00:00"),
        str((two("2024-03-04"), two("2024-03-07"), two("2024-03-08"), two("2025-11-28"))))
    a0, a1 = et("2024-02-26", "04:00"), et("2024-03-16", "00:00")
    every = np.arange(a0, a1, M, dtype=np.int64)
    lay = True
    for sz in ("15m", "1h", "1D", "1W", "1M"):
        s_, e_ = span_many(cal, every, sz)
        want = sorted({(int(a), int(b)) for a, b in zip(s_, e_) if a >= 0})
        lay &= spans(cal, a0, a1, sz) == want
    s_, e_ = span_many(cal, every, "15m")
    reg = sorted({(int(a), int(b)) for a, b in zip(s_, e_) if a >= 0 and a >= cal.open(label_at(cal, int(a))) and b <= cal.close(label_at(cal, int(a)))})
    lay &= spans(cal, a0, a1, "15m", parts=(False, True, False)) == reg
    chk("the candles laid out over three weeks (spans) are exactly the ones holding each minute in them, at 15 minutes, an hour, a trading day, a week and a month; the session alone keeps the candles inside it", lay)
    one, off = True, []
    probe = np.concatenate([every, every + 1, every - 1])
    for sz in ("1m", "15m", "1h", "4h", "1D", "2D", "1W", "1M"):
        s_, e_ = span_many(cal, probe, sz)
        for t_, a_, b_ in zip(probe.tolist(), s_.tolist(), e_.tolist()):
            if span(cal, t_, sz) != (None if a_ < 0 else (a_, b_)):
                one = False
                off.append((sz, t_))
    k_, lc_, pe_ = days_of(cal, probe), last_closes(cal, probe), price_ends(cal, probe)
    for t_, k1, l1, p1 in zip(probe.tolist(), k_.tolist(), lc_.tolist(), pe_.tolist()):
        if (day_of(cal, t_), last_close(cal, t_), price_end(cal, t_)) != (k1, l1, p1):
            one = False
            off.append(("day", t_))
    chk("THE ONE-MOMENT FORMS ARE THE MANY-MOMENT FORMS (span = span_many, day_of = days_of, last_close = last_closes, price_end = price_ends): at every minute of three weeks, a nanosecond either side, at sizes of minutes, hours, trading days, weeks and months - a run asks one moment at a time, never a different answer",
        one, off[:5])
    refused = 0
    for bad in ("15x", "0m", "m", "1d", "", "1.5h"):
        try:
            size_of(bad)
        except ValueError:
            refused += 1
    chk("a size value that is not a count and a unit is refused, naming it", refused == 6)
    sat, mon = et("2024-03-02", "12:00"), et("2024-03-04", "11:10")
    h4, d1s = size_named(4, "hour"), size_named(1, "day")
    chk("THE MOMENT THE DATA REACHES (2026-10-31): inside a session the end of the slot under way (Monday 11:10 at four hours: 13:30, at a trading day: the next midnight); on a closed market the end of the last slot ended (Saturday noon, at four hours and at a trading day alike: Saturday 00:00 - Friday's trading day runs to midnight) - the same moment at every ask, never the clock",
        wall(reach(cal, mon, h4)) == "2024-03-04 13:30" and wall(reach(cal, mon, d1s)) == "2024-03-05 00:00"
        and wall(reach(cal, sat, h4)) == "2024-03-02 00:00" and wall(reach(cal, sat, d1s)) == "2024-03-02 00:00" and reach(cal, et("2024-03-02", "18:00"), h4) == reach(cal, sat, h4),
        str([wall(reach(cal, mon, h4)), wall(reach(cal, mon, d1s)), wall(reach(cal, sat, h4)), wall(reach(cal, sat, d1s))]))
    global _PINNED
    import time as _time
    was = _PINNED
    try:
        _PINNED = None
        free = not frozen() and abs(now_ns() - _time.time_ns()) < 5_000_000_000
        _PINNED = str(mon // 1_000_000)
        pinned = frozen() and now_ns() == mon and wall(now_ns()) == "2024-03-04 11:10" and today() == "2024-03-04"
    finally:
        _PINNED = was
    chk("THE FROZEN WORLD'S CLOCK (2026-10-31): pinned (ORCHARD_NOW, epoch ms) every face of now is the pinned moment - its nanoseconds, its wall time, its calendar date - and frozen() says so; unpinned, the wall clock", free and pinned)
    cal_o = Calendar.xnys()
    fri, mon = "2025-01-10", "2025-01-13"
    in_fri, sat = cal_o.open(fri) + 3_600 * NS, cal_o.parts(fri)[3] + 12 * 3_600 * NS
    chk("THE TRADING DAY A MOMENT LIES IN (session_of): inside Friday's session and on the Saturday after it, Friday - its label, its start, Monday's start; before the first day's start, none",
        cal_o.session_of(in_fri) == cal_o.session_of(sat) == (fri, cal_o.parts(fri)[0], cal_o.parts(mon)[0]) and cal_o.session_of(cal_o.parts(cal_o.dates[0])[0] - 1) is None,
        (cal_o.session_of(in_fri), cal_o.session_of(sat)))
    # THE CALENDAR OWNS THE DAY (2026-12-15): a day's four moments are the ones handed in, and every answer of a moment's day reads them -
    # a hand calendar shaped as the exchanges' days since 2026-12-06 (21:00 the evening before to 20:00), its Monday begun on the Sunday
    hand = Calendar([(d, et(e, "21:00"), et(d, "09:30"), et(d, "16:00"), et(d, "20:00")) for e, d in (("2026-12-10", "2026-12-11"), ("2026-12-13", "2026-12-14"), ("2026-12-14", "2026-12-15"))])
    sun, pause, sat_h = et("2026-12-13", "22:00"), et("2026-12-14", "20:30"), et("2026-12-12", "12:00")
    chk("THE CALENDAR OWNS THE DAY: a hand calendar's day is its four moments handed in (Monday from Sunday 21:00 to 20:00); Sunday 22:00 lies in Monday (label_at, begun_by, parts_at), "
        "the pause 20:00-21:00 and a Saturday in none, each begun by the day before; the market last traded on Saturday in Friday, on Sunday 22:00 in Monday",
        hand.parts("2026-12-14") == (et("2026-12-13", "21:00"), et("2026-12-14", "09:30"), et("2026-12-14", "16:00"), et("2026-12-14", "20:00"))
        and label_at(hand, sun) == "2026-12-14" and hand.dates[begun_by(hand, sun)] == "2026-12-14" and parts_at(hand, sun) == hand.parts("2026-12-14")
        and label_at(hand, pause) is None and hand.dates[begun_by(hand, pause)] == "2026-12-14" and label_at(hand, sat_h) is None and hand.dates[begun_by(hand, sat_h)] == "2026-12-11"
        and label_at(hand, et("2026-12-10", "20:59")) is None and begun_by(hand, et("2026-12-10", "20:59")) == -1
        and latest_traded_label(hand, sat_h) == "2026-12-11" and latest_traded_label(hand, sun) == "2026-12-14" and latest_traded_label(hand, pause) == "2026-12-14",
        (label_at(hand, sun), label_at(hand, pause), latest_traded_label(hand, sat_h)))
    chk("THE CALENDAR'S DAY IS THE NEW YORK DATE TODAY (step 1 changes no value): label_at is the clock's date of every minute of three weeks that lies in a day, and None on the others; "
        "begun_by is the last date at or before the clock's",
        all((label_at(cal_o, x) == (wall(x)[:10] if cal_o.has(wall(x)[:10]) else None))
            and cal_o.dates[begun_by(cal_o, x)] == cal_o.dates[bisect.bisect_right(cal_o.dates, wall(x)[:10]) - 1]
            for x in range(et("2025-11-20", "00:00"), et("2025-12-11", "00:00"), M)))
    # A CLUSTERING CANNOT BE RE-FORMED MORE OFTEN THAN ITS CANDLES ARRIVE (cadence_refused): its own size and any size whose slots are not cut
    # from its candles re-form it; a size whose candles lie inside the clustering's is refused, in words naming both; a cadence that is no size raises
    hr, dy, wk, mo, h4 = (size_named(n, u) for n, u in ((1, "hour"), (1, "day"), (1, "week"), (1, "month"), (4, "hour")))
    takes = [(r_, c_) for r_, c_ in ((dy, dy), (dy, wk), (dy, mo), (wk, mo), (hr, h4)) if cadence_refused(cal_o, r_, c_) is not None]
    refused = {(r_, c_): cadence_refused(cal_o, r_, c_) for r_, c_ in ((dy, hr), (wk, dy), (h4, hr))}
    try:
        cadence_refused(cal_o, dy, "1X")
        no_size = False
    except ValueError:
        no_size = True
    chk("A CLUSTERING CANNOT BE RE-FORMED MORE OFTEN THAN ITS CANDLES ARRIVE (cadence_refused): its own size, a coarser size and one whose candles do not lie inside its own (a month over weeks, 4 hours over hours) re-form it; an hour over days, a day over weeks, an hour over 4 hours are refused, the words naming both sizes; a cadence that is no size raises",
        not takes and all(w is not None and words(r_) in w and words(c_) in w for (r_, c_), w in refused.items()) and no_size, (takes, refused))
    # WHERE THE CANDLE HOLDING A MOMENT BEGINS (slot_floor): the slots begun at or after it are exactly those ending after the moment - at a
    # moment inside a slot, at a slot's start and between sessions, at every size
    wed = et("2024-03-06", "00:00")
    moments = [wed, wed + 13 * 3_600 * 10 ** 9 + 1, et("2024-03-06", "09:30"), et("2024-03-09", "12:00")]
    a_f, b_f = et("2024-02-26", "00:00"), et("2024-03-30", "00:00")
    agree = [(words(z), wall(t)) for z in (hr, h4, dy, wk, mo) for t in moments for parts_ in (EVERY_PART, (False, True, False))
             if slots(cal_o, max(a_f, slot_floor(cal_o, t, z, parts_)), b_f, z, parts_) != [s_ for s_ in slots(cal_o, a_f, b_f, z, parts_) if s_[1] > t]]
    straddle = slot_floor(cal_o, wed, wk) < wed and slot_floor(cal_o, wed, dy) == wed
    chk("WHERE THE CANDLE HOLDING A MOMENT BEGINS (slot_floor): the slots begun at or after it are exactly the slots ending after the moment - an hour, 4 hours, a day, a week, a month; inside a slot, at a slot's start, outside the session's parts, on a weekend; a week holding a Wednesday begins before it, a day at it",
        not agree and straddle, agree)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
