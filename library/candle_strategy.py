"""A STRATEGY ON CLOSED CANDLES (2026-10-03): what every strategy that decides on candles shares, in one place - the swing strategies
(library/swing_strategy.py) and the strategy chip (library/rule_strategy.py). Its candle size (1D, 1W, 1M or <n>m), the instants it
decides at (each candle's close, or a minute before it when its execution acts at the close: execution.decision_time), the candles that
closed since its last decision - read through the door, so only what has closed - and, a minute before a close, the candle so far (the
one reducer, the one cut, the one period assembler).

Run: python candle_strategy.py"""
import sys

import candles as _c
import simulate as S
import exchange_time as XT
import timeline as TL
import execution as E

PERIODS = ("1D", "1W", "1M")


def res_minutes(res):
    """An intraday candle size ('15m') in minutes; None for a session or longer."""
    if isinstance(res, str) and res.endswith("m") and res[:-1].isdigit() and int(res[:-1]) > 0:
        return int(res[:-1])
    return None


def ends(res, cal, date):
    """The closes of `res` candles in the session `date` (epoch minutes): a day's at the session's close; a week's or a month's at the
    close of its last session only; n-minute candles every n minutes from the open, the close ending the last one (the one cut)."""
    cl = cal.close(date)
    if res == "1D":
        return [cl]
    if res in ("1W", "1M"):
        return [cl] if cal.period_last(date, res) == date else []
    out, t, n = [], cal.open(date) + res_minutes(res), res_minutes(res)
    while t < cl:
        out.append(t)
        t += n
    return out + [cl]


def ends_at(res, cal, t):
    """Does a `res` candle close at the minute `t`? (ends, asked of one minute)"""
    k = cal.session_at(t - 1)
    if k is None:
        return False
    d = cal.dates[k]
    cl, n = cal.close(d), res_minutes(res)
    if t == cl:
        return res == "1D" or n is not None or cal.period_last(d, res) == d
    return n is not None and t < cl and (t - cal.open(d)) % n == 0


def rank(res):
    """A candle size's place from the finest: minutes first, then the day, the week, the month."""
    n = res_minutes(engine_res(res))
    return n if n is not None else {"1D": 10 ** 6, "1W": 2 * 10 ** 6, "1M": 3 * 10 ** 6}[engine_res(res)]


def engine_res(res):
    """A candle size as the engine names it: 1D, 1W, 1M or <n>m - the chart's 1h, 2h and 4h are 60m, 120m and 240m."""
    if res in PERIODS or res_minutes(res):
        return res
    if isinstance(res, str) and res.endswith("h") and res[:-1].isdigit() and int(res[:-1]) > 0:
        return "%dm" % (60 * int(res[:-1]))
    raise ValueError("a strategy's candles are 1D, 1W, 1M or minutes: %r" % res)


class Closed:
    """THE CANDLES OF ONE SERIES THAT CLOSED, ONCE EACH, IN ORDER (2026-10-07): `name` at `res` (1D, 1W, 1M or <n>m) read through the
    door - so only what has closed - each with t (its start) and t_end (its end: candles.candle_end, a week at the close of the
    calendar's last session of it). The one reading of a series a closed candle at a time: a strategy's own candles (CandleStrategy)
    and an indicator on another source read by a rule (rule_strategy.Sourced). A session or longer reads the series from its start and
    hands over those from `since` (None: all); intraday reads from the session `since` (None: the session under way) the sessions the
    name traded and the one under way - a traded session without minutes stops the run (the door's NoData). It holds no door: a
    strategy's state is copied."""

    def __init__(self, name, res, since=None):
        if res not in PERIODS and res_minutes(res) is None:
            raise ValueError("a candle size is 1D, 1W, 1M or <n>m: %r" % res)
        self.name, self.res, self.since, self.nmin = name, res, since, res_minutes(res)
        self.n = 0                                        # a session or longer: the candles of the series passed so far
        self.day, self.count, self.dk = None, 0, 0        # intraday: the session last read, its candles taken, the traded sessions passed

    def upto(self, door, bound=None):
        """The candles closed by `bound` (an instant; None: now) not handed over before."""
        cal = door.calendar()
        bound = door.now() if bound is None else bound
        out = []
        if not self.nmin:
            v = door.candles(self.name, self.res)
            while self.n < len(v):
                c = v[self.n]
                end = _c.candle_end(c, self.res, cal)
                if end > bound:
                    break
                self.n += 1
                if self.since is None or c["date"] >= self.since:
                    out.append(dict(c, t=_c.candle_start(c, self.res, cal), t_end=end))
            return out
        k = cal.last_opened(bound)
        if k is None:
            return out
        last = cal.dates[k]                               # the session under way at the bound, or the last that opened before it
        lo = self.day or (self.since if (self.since and self.since <= last) else last)
        days = [] if self.day is None else [self.day]
        dv = door.candles(self.name, "1D")                # the sessions it traded, closed by now
        while self.dk < len(dv) and dv[self.dk]["date"] <= last:
            d = dv[self.dk]["date"]
            self.dk += 1
            if d >= lo and d not in days:
                days.append(d)
        if bound < cal.close(last) and last not in days:
            days.append(last)                             # the session under way: its daily candle has not closed
        for d in days:
            v = door.candles(self.name, self.res, day=d)
            i = self.count if d == self.day else 0
            while i < len(v) and v[i]["t_end"] <= bound:
                out.append(dict(v[i], date=d))
                i += 1
            self.day, self.count = d, i
        return out


class CandleStrategy(S.Strategy):
    """The candle reading of a strategy over `name` at candle size `res`, its swings or values read from `since` (None: the whole history;
    an intraday strategy: the run's first day), its execution `ex` (an execution.Execution, checked by the strategy)."""

    def __init__(self, name, res, since, ex):
        if res not in PERIODS and res_minutes(res) is None:
            raise ValueError("a candle size is 1D, 1W, 1M or <n>m: %r" % res)
        self.name, self.res, self.since, self.ex = name, res, since, ex
        self.nmin = res_minutes(res)

    # ---- when it decides
    def _ends(self, cal, date):
        return ends(self.res, cal, date)

    def times(self, cal, date):
        return [E.decision_time(cal, date, t, self.ex.before_close) for t in self._ends(cal, date)]

    # ---- reading through the door
    def _begin(self):
        """At the run's start (initial_state): nothing read yet."""
        self._reader = Closed(self.name, self.res, self.since)
        self._cal = None

    def _open(self, door):
        """At the first decision: the calendar."""
        if self._cal is None:
            self._cal = door.calendar()

    def _today(self, now):
        return self._cal.dates[self._cal.last_opened(now)]                    # the last session whose open is before now

    def _new_candles(self, door):
        """The candles that closed since the last decision, each with t (its start) and t_end (its end)."""
        return self._reader.upto(door)

    def _in(self, f, b):
        """Does fill f belong to closed candle b ({start, date, t, t_end}): inside it, or at its end when that is the session's close."""
        if self.nmin:
            return b["t"] <= f["t"] < b["t_end"] or (f["t"] == b["t_end"] and b["t_end"] == self._cal.close(b["date"]))
        return b["start"] <= f["session"] <= b["date"]

    def _minutes(self, door, date, t0, t1):
        """The minutes of `date` in [t0, t1) that have closed - through the door."""
        return [r for r in door.candles(self.name, "1m", day=date) if t0 <= r["t"] < t1]

    def _partial(self, door):
        """The candle so far at a decision a minute before its close: its open, high, low and the last price, from the minutes closed by now."""
        now = door.now()
        today = self._today(now)
        mins = list(door.candles(self.name, "1m", day=today))
        if self.nmin:
            t0, t_close = XT.cut(self._cal, now, self.nmin)                 # THE ONE CUT: the block under way at the decision
            rows = [r for r in mins if r["t"] >= t0]
        else:
            rows = mins
            t0 = self._cal.open(today)
            t_close = self._cal.close(today)
        so_far = _c.Running()
        for r in rows:
            so_far.add(r)
        cs = so_far.candle()                              # THE ONE REDUCER: the candle so far
        if cs is None:
            raise TL.NoData("%s %s: no prices yet in the candle at its decision" % (self.name, XT.wall(now)))
        if self.res in ("1W", "1M"):
            prior = [d for d in door.candles(self.name, "1D") if XT.period(d["date"], self.res) == XT.period(today, self.res) and d["date"] < today]
            if prior:
                cs = _c.period_candles(prior + [dict(cs, date=today)], self.res)[-1]   # THE ONE PERIOD ASSEMBLER: the week or month so far
                t0 = self._cal.open(prior[0]["date"])
        return {"date": today, "t": t0, "t_end": now, "t_close": t_close, "o": cs["o"], "h": cs["h"], "l": cs["l"], "c": cs["c"], "v": cs["v"], "vw": cs["vw"]}


def _selftest():
    fails = []
    ok = res_minutes("15m") == 15 and res_minutes("1D") is None and res_minutes("0m") is None and res_minutes("m") is None
    if not ok:
        fails.append("res_minutes")
    try:
        CandleStrategy("X", "2D", None, None)
        fails.append("a candle size outside 1D/1W/1M/<n>m accepted")
    except ValueError:
        pass
    cal = XT.Calendar.xnys()
    # A SIZE'S CLOSES, ASKED OF ONE MINUTE (2026-10-07): ends_at agrees with ends at every minute of a week holding Thanksgiving's early
    # close, for every size; the ranks run minutes, day, week, month
    wk_ = [d for d in cal.dates if "2025-11-24" <= d <= "2025-11-28"]
    agree = all((m in set(ends(r, cal, d))) == ends_at(r, cal, m) for r in ("1m", "5m", "15m", "60m", "120m", "240m", "1D", "1W", "1M")
                for d in wk_ for m in range(cal.open(d) + 1, cal.close(d) + 1))
    if not agree or not (rank("1m") < rank("15m") < rank("1h") < rank("4h") < rank("1D") < rank("1W") < rank("1M")) or ends_at("1D", cal, cal.open(wk_[0])):
        fails.append("ends_at asked of every minute of Thanksgiving's week agrees with ends at every size; the ranks")
    ex = E.Execution("next_open", "next_open").check(trail=False)
    cs = CandleStrategy("X", "1W", None, ex)
    wk = [d for d in cal.dates if "2026-09-21" <= d <= "2026-09-25"]
    if [len(cs.times(cal, d)) for d in wk] != [0, 0, 0, 0, 1]:
        fails.append("a weekly strategy decides once, at the week's last close: %s" % [cs.times(cal, d) for d in wk])
    cs15 = CandleStrategy("X", "60m", None, E.Execution("at_close", "at_close").check(trail=False))
    ts = cs15.times(cal, "2026-09-25")
    if len(ts) != 7 or ts[-1] != cal.moc_cutoff("2026-09-25") - E.MARGIN_MIN:
        fails.append("an hourly strategy at the close decides a minute before each candle's end, the last before the cutoff: %s" % ts)
    # THE ONE READING OF A SERIES (2026-10-07): each closed candle once, in order, only once it has closed - by now, or by a bound
    k0 = cal.index("2024-01-02")
    days = cal.dates[k0:k0 + 30]
    daily = [{"date": d, "o": 10.0 + i, "h": 11.0 + i, "l": 9.0 + i, "c": 10.5 + i, "v": 1000, "vw": 10.5 + i} for i, d in enumerate(days)]
    clock = TL.Clock(cal.close(days[0]) - 1)
    door = TL.Door(clock, TL.TapeSource({"T": daily}, {}), cal)
    rd, got = Closed("T", "1D"), []
    for d in days:
        clock.advance(cal.close(d))
        got += [x["date"] for x in rd.upto(door)]
    if got != days or rd.upto(door) != []:
        fails.append("the reader hands each closed day once, in order, only after its close: %s" % got[:5])
    rw = Closed("T", "1W")
    w1, w2 = rw.upto(door, cal.close("2024-01-10")), rw.upto(door, cal.close("2024-01-12"))
    if [(c["date"], c["t"], c["t_end"]) for c in w1] != [("2024-01-05", cal.open("2024-01-02"), cal.close("2024-01-05"))] or [c["date"] for c in w2] != ["2024-01-12"]:
        fails.append("a week is handed over at the close of its last session, never inside it (bound on Wednesday): %s %s" % (w1, w2))
    hd = cal.dates[k0:k0 + 4]                              # T trades days 0, 1 and 3; day 2 it does not (no daily candle, no minutes)
    bar = lambda t: {"t": t, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 10, "vw": 1.0}
    mins = {("T", d): [bar(cal.open(d) + 60 * b) for b in range(7)] for d in (hd[0], hd[1], hd[3])}
    door2 = TL.Door(TL.Clock(cal.close(hd[3])), TL.TapeSource({"T": [dict(daily[i], date=hd[i]) for i in (0, 1, 3)]}, mins), cal)
    rh = Closed("T", "60m", since=hd[0])
    a = rh.upto(door2, cal.open(hd[1]) + 150)              # 12:00 on day 1: day 0's seven hours, day 1's 09:30 and 10:30 hours
    b = rh.upto(door2)
    ends0 = [cal.open(hd[0]) + 60 * (k + 1) for k in range(6)] + [cal.close(hd[0])]
    if [c["date"] for c in a] != [hd[0]] * 7 + [hd[1]] * 2 or [c["t_end"] for c in a[:7]] != ends0 or a[8]["t_end"] != cal.open(hd[1]) + 120:
        fails.append("intraday: by 12:00 on day 1, day 0's seven hours (the last ends at the close) and day 1's two finished hours: %s" % [(c["date"], c["t_end"]) for c in a])
    if [c["date"] for c in b] != [hd[1]] * 5 + [hd[3]] * 7 or rh.upto(door2) != []:
        fails.append("intraday: then day 1's other five hours and day 3's seven - day 2, not traded, passed over: %s" % [c["date"] for c in b])
    if engine_res("1h") != "60m" or engine_res("4h") != "240m" or engine_res("15m") != "15m" or engine_res("1W") != "1W":
        fails.append("the chart's sizes as the engine names them")
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
