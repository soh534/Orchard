"""A STRATEGY ON ENDED CANDLES (2026-10-03; one rule at every size 2026-10-11): what every strategy that decides on candles shares, in one
place - the swing strategies (library/swing_strategy.py), the strategy chip (library/rule_strategy.py) and the signal test
(library/signal_strategy.py). Its candle size (any size value: 15m, 1h, 1D, 1W ...), when it decides (at each candle's end, or a minute before
its close is set when its execution acts at the close: execution.decision_time - the run loop works the moments out), the candles that
ended since its last decision - read through the door, so only what has ended - and, before a close, the candle so far (the door's).

Run: python candle_strategy.py"""
import sys

import simulate as S
import exchange_time as XT
import timeline as TL
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


def ends_session(cal, t_close):
    """Does a candle whose prices end at t_close end with its session (its close is the closing auction)? An order for after it goes at
    the next open; inside a session a market order fills at the next print."""
    s = XT.session_at(cal, t_close - 1)
    return s is not None and t_close == s[1]


def finer_first(cal, sizes):
    """Candle sizes in the order the finer comes first: a size that lies inside another (exchange_time.nests) before it; sizes neither of
    which lies inside the other in their written order (the same order every run)."""
    sizes = sorted(sizes)
    return sorted(sizes, key=lambda r: sum(1 for q in sizes if q != r and XT.nests(cal, q, r)))


class Closed:
    """THE ENDED CANDLES OF ONE SERIES, ONCE EACH, IN ORDER (2026-10-07; one rule at every size 2026-10-11): `name` at `size` read through
    the door - so only what has ended - from the series' first candle, each with t (its start) and t_end (its end). The one reading of a series a candle at a time: a strategy's own candles (CandleStrategy) and an indicator on another
    source read by a rule (rule_strategy.Sourced). A traded day whose data is missing stops the run (the door's NoData). It holds no
    door: a strategy's state is copied."""

    def __init__(self, name, size):
        XT.size_of(size)                                  # a size value, or refused naming it
        self.name, self.size = name, size
        self.n = 0                                        # the candles handed over so far

    def upto(self, door, bound=None):
        """The candles ended by `bound` (a moment; None: now) not handed over before."""
        bound = door.now() if bound is None else bound
        v = door.candles(self.name, self.size)
        out = []
        while self.n < len(v):
            c = v[self.n]
            if c["t_end"] > bound:
                break
            self.n += 1
            out.append(c)
        return out


class CandleStrategy(S.Strategy):
    """The candle reading of a strategy over `name` at candle size `size`, its swings or values read from the series' first candle, its
    execution `ex` (an execution.Execution, checked by the strategy)."""

    def __init__(self, name, size, ex):
        XT.size_of(size)
        self.name, self.size, self.ex = name, size, ex
        self.before_close = bool(ex is not None and ex.before_close)

    def __getstate__(self):
        """A strategy kept (simulate.Run.dumps) without the data it reads: its door and calendar are the run's, given again."""
        d = dict(self.__dict__)
        d.pop("_door", None)
        d["_cal"] = None
        return d

    # ---- reading through the door
    def _begin(self):
        """At the run's start (initial_state): nothing read yet."""
        self._reader = Closed(self.name, self.size)
        self._cal = None

    def _open(self, door):
        """At the first decision: the calendar."""
        if self._cal is None:
            self._cal = door.calendar()

    def _new_candles(self, door):
        """The candles that ended since the last decision, each with t (its start) and t_end (its end)."""
        return self._reader.upto(door)

    def _in(self, f, b):
        """Does fill f belong to the ended candle b: inside it, or the closing auction at its end (a candle ending at the session's close)."""
        return b["t"] <= f["t"] < b["t_end"] or (f.get("res") == "close" and f["t"] == b["t_end"])

    def _at_candle_open(self, f):
        """Was fill f at the opening print of the strategy's candle that holds it (its first price: the session's open for a candle that
        begins before it)? All of that candle then comes after the fill."""
        sp = XT.span(self._cal, f["t"], self.size)
        if not f.get("at_open") or sp is None:
            return False
        return f["t"] == max(sp[0], XT.parts_at(self._cal, sp[0])[1])

    def _finest(self, door, t0, t1):
        """The finest candles there are (the door's: candles.FINEST) that begin at or after t0 and end by t1 - through the door."""
        return door.candles(self.name, door.finest(self.name), t0).between(t0, t1)   # read from t0: the stretch asked, nothing before it

    def _partial(self, door):
        """The candle so far at a decision before its close: its open, high, low and the last price, from the candles ended by now (the
        door's so_far) - t its start, t_end now, t_close the moment its close is set."""
        c = door.so_far(self.name, self.size)
        if c is None:
            raise TL.NoData("%s %s: no prices yet in the candle at its decision" % (self.name, XT.wall(door.now())))
        return c


def said(run, source=None, end=None):
    """What a candle strategy's run made, in the chart's words: {"side", "result", "fills", "cols", "strategy"} (simulate.Run) - EVERY FILL
    THE DATA REACHES (2026-11-07): each book carried past the last decision to `end` by the matcher alone (a next-open fill inside a candle
    not yet ended is a fact once its open is), on a copy - the run itself continuable."""
    stg = run.strategy
    return {"side": getattr(stg, "sgn", 1), "result": run.result(source, end), "fills": list(stg.fl), "cols": {k: list(v) for k, v in stg.cols.items()}, "strategy": stg}


def _selftest():
    import random
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    cal = XT.Calendar.xnys()
    DAY, FINE = XT.size_named(1, "day"), XT.size_named(1, "minute")
    try:
        CandleStrategy("X", "2x", None)
        chk("a candle size that is not a size value is refused", False)
    except ValueError:
        chk("a candle size that is not a size value is refused", True)
    chk("finer first: 1m, 15m, 1h, 1D, 1W - whatever order they come in", finer_first(cal, ["1W", "1h", "1D", "1m", "15m"]) == ["1m", "15m", "1h", "1D", "1W"])
    import execution as E

    class W(CandleStrategy):
        def decide(self, door, book, state):
            return S.Decision(state=state)
    k0 = cal.index("2026-09-21")
    days = [{"date": d, "o": 10.0, "h": 11.0, "l": 9.0, "c": 10.5, "v": 1000, "vw": 10.5} for d in cal.dates[k0:k0 + 5]]
    src = TL.TapeSource({"X": [(DAY, days)]})
    ex = E.Execution("next_open", "next_open").check(trail=False)
    door = TL.Door(TL.Clock(0), src, cal)
    mw = S._moments(W("X", "1W", ex), ["X"], door, src, cal)
    chk("a weekly strategy decides once a week, at the midnight after its last trading day", [XT.wall(t) for t in mw] == ["2026-09-26 00:00"], str([XT.wall(t) for t in mw]))
    exc = E.Execution("at_close", "at_close").check(trail=False)
    _w, fine = TL.synth_day(cal, "2026-09-25", 10.0, random.Random(2))
    src1 = TL.TapeSource({"X": [(FINE, fine)]})
    mh = S._moments(W("X", "1h", exc), ["X"], TL.Door(TL.Clock(0), src1, cal), src1, cal)
    chk("an hourly strategy acting at the close decides a minute before each hour's end, the last a minute before the market-on-close cutoff (15:49)",
        len(mh) == 7 and [XT.wall(t)[-5:] for t in mh] == ["10:29", "11:29", "12:29", "13:29", "14:29", "15:29", "15:49"], str([XT.wall(t)[-5:] for t in mh]))
    sched = lambda size_, ex_, src_, after=None: S._moments(W("X", size_, ex_), ["X"], TL.Door(TL.Clock(0), src_, cal), src_, cal, after=after)
    md = sched("1D", ex, src)
    chk("A RUN CONTINUED FROM A DECISION IS SCHEDULED FROM IT (2026-11-06): the moments after a decision are the whole schedule's past it - acting at the close inside each candle, or at its end; after the last, none",
        len(md) >= 3 and sched("1D", ex, src, md[1]) == md[2:] and sched("1D", ex, src, md[-1]) == [] and sched("1h", exc, src1, mh[2]) == mh[3:] and sched("1h", exc, src1, mh[0] - 1) == mh,
        (len(md), sched("1D", ex, src, md[1]), md))
    # THE ONE READING OF A SERIES: each ended candle once, in order, only once it has ended - by now, or by a bound
    k0 = cal.index("2024-01-02")
    ds = cal.dates[k0:k0 + 30]
    whole = [{"date": d, "o": 10.0 + i, "h": 11.0 + i, "l": 9.0 + i, "c": 10.5 + i, "v": 1000, "vw": 10.5 + i} for i, d in enumerate(ds)]
    midnight = lambda d: XT.stretch(cal, d, d)[1]
    clock = TL.Clock(0)
    door = TL.Door(clock, TL.TapeSource({"T": [(DAY, whole)]}), cal)
    rd, got = Closed("T", DAY), []
    for d in ds:
        clock.advance(midnight(d))
        got += [x["date"] for x in rd.upto(door)]
    chk("the reader hands each trading day's candle once, in order, only after it ended (the midnight after its day)", got == ds and rd.upto(door) == [], str(got[:5]))
    rw = Closed("T", "1W")
    w1, w2 = rw.upto(door, midnight("2024-01-10")), rw.upto(door, midnight("2024-01-12"))
    chk("a week is handed over at the midnight after its last trading day, never inside it (bound on Wednesday)",
        [(c["date"], c["t"], c["t_end"]) for c in w1] == [("2024-01-05", XT.stretch(cal, "2024-01-02", None)[0], midnight("2024-01-05"))] and [c["date"] for c in w2] == ["2024-01-12"], str((w1, w2)))
    hd = cal.dates[k0:k0 + 4]                              # T trades days 0, 1 and 3; day 2 it does not (no candle of any size)
    rows = []
    for i in (0, 1, 3):
        _x, fm = TL.synth_day(cal, hd[i], 10.0, random.Random(i))
        rows += fm
    door2 = TL.Door(TL.Clock(midnight(hd[3])), TL.TapeSource({"T": [(FINE, rows)]}), cal)
    rh = Closed("T", "1h")
    a = rh.upto(door2, cal.open(hd[1]) + (XT.et(hd[1], "12:00") - XT.et(hd[1], "09:30")))   # 12:00 on day 1
    b = rh.upto(door2)
    ends0 = [XT.span(cal, XT.et(hd[0], hh), "1h")[1] for hh in ("09:30", "10:30", "11:30", "12:30", "13:30", "14:30", "15:30")]
    chk("hours: by 12:00 on day 1, day 0's seven hours (the last ends at the close) and day 1's two ended hours",
        [c["date"] for c in a] == [hd[0]] * 7 + [hd[1]] * 2 and [c["t_end"] for c in a[:7]] == ends0 and XT.wall(a[8]["t_end"])[-5:] == "11:30", str([(c["date"], XT.wall(c["t_end"])) for c in a]))
    chk("hours: then day 1's other five and day 3's seven - day 2, not traded, passed over", [c["date"] for c in b] == [hd[1]] * 5 + [hd[3]] * 7 and rh.upto(door2) == [], str([c["date"] for c in b]))
    gap = TL.TapeSource({"T": [(DAY, whole[:3]), (FINE, rows[:10])]})          # day 1 traded (its trading-day candle) but its finest candles are absent
    door3 = TL.Door(TL.Clock(midnight(ds[2])), gap, cal)
    try:
        Closed("T", "1h").upto(door3)
        chk("NO DATA, NO RESULT: an hour asked of a day the name traded whose finest candles are absent stops the reading (NoData), naming it", False)
    except TL.NoData as ex_:
        chk("NO DATA, NO RESULT: an hour asked of a day the name traded whose finest candles are absent stops the reading (NoData), naming it", ds[1] in str(ex_), str(ex_))
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
