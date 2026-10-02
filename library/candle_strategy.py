"""A STRATEGY ON CLOSED CANDLES (2026-10-03): what every strategy that decides on candles shares, in one place - the swing strategies
(library/swing_strategy.py) and the strategy chip (library/rule_strategy.py). Its candle size (1D, 1W, 1M or <n>m), the instants it
decides at (each candle's close, or a minute before it when its execution acts at the close: execution.decision_time), the candles that
closed since its last decision - read through the door, so only what has closed - and, a minute before a close, the candle so far (the
one reducer, the one cut, the one period assembler).

Run: python candle_strategy.py"""
import sys

import candles as _c
import simulate as S
import stepwise as SW
import exchange_time as XT
import timeline as TL
import execution as E

PERIODS = ("1D", "1W", "1M")


def res_minutes(res):
    """An intraday candle size ('15m') in minutes; None for a session or longer."""
    if isinstance(res, str) and res.endswith("m") and res[:-1].isdigit() and int(res[:-1]) > 0:
        return int(res[:-1])
    return None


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
        cl = cal.close(date)
        if self.res == "1D":
            return [cl]
        if self.res in ("1W", "1M"):
            return [cl] if cal.period_last(date, self.res) == date else []
        out, t = [], cal.open(date) + self.nmin
        while t < cl:
            out.append(t)
            t += self.nmin
        return out + [cl]

    def times(self, cal, date):
        return [E.decision_time(cal, date, t, self.ex.before_close) for t in self._ends(cal, date)]

    # ---- reading through the door
    def _begin(self):
        """At the run's start (initial_state): nothing read yet."""
        self._feed = None
        self._cal = None
        self._iday = None
        self._icount = 0

    def _open(self, door):
        """At the first decision: the calendar, and the feed of closed candles of a session or longer."""
        if self._cal is None:
            self._cal = door.calendar()
            if not self.nmin:
                self._feed = SW.Feed(door, self.name, self.res)

    def _today(self, now):
        return self._cal.dates[self._cal.last_opened(now)]                    # the last session whose open is before now

    def _new_candles(self, door):
        """The candles that closed since the last decision, each with t (its start) and t_end (its end)."""
        if not self.nmin:
            return [dict(c, t=self._cal.open(c.get("dateStart", c["date"])), t_end=self._cal.close(c["date"])) for c in self._feed.new()
                    if self.since is None or c["date"] >= self.since]
        now, out = door.now(), []
        today = self._today(now)
        if self._iday is None:
            k0 = self._cal.index(self.since) if (self.since and self._cal.has(self.since) and self.since <= today) else self._cal.index(today)
            days = self._cal.dates[k0:self._cal.index(today) + 1]
        else:
            days = [today] if self._iday == today else [self._iday, today]
        for d in days:
            v = door.candles(self.name, self.res, day=d)
            start = self._icount if d == self._iday else 0
            out += [dict(b, date=d) for b in v[start:len(v)]]
            self._iday, self._icount = d, len(v)
        return out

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
    ex = E.Execution("next_open", "next_open").check(trail=False)
    cs = CandleStrategy("X", "1W", None, ex)
    wk = [d for d in cal.dates if "2026-09-21" <= d <= "2026-09-25"]
    if [len(cs.times(cal, d)) for d in wk] != [0, 0, 0, 0, 1]:
        fails.append("a weekly strategy decides once, at the week's last close: %s" % [cs.times(cal, d) for d in wk])
    cs15 = CandleStrategy("X", "60m", None, E.Execution("at_close", "at_close").check(trail=False))
    ts = cs15.times(cal, "2026-09-25")
    if len(ts) != 7 or ts[-1] != cal.moc_cutoff("2026-09-25") - E.MARGIN_MIN:
        fails.append("an hourly strategy at the close decides a minute before each candle's end, the last before the cutoff: %s" % ts)
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
