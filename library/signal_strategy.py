"""THE SIGNAL TEST ON THE ENGINE (2026-10-03, engine step 5): a chip's value, read one closed candle at a time, decides the position - long
while it is above zero, short while it is below, flat at zero or unknown, as the test's side says (long | short | both) - and the engine
fills it: at the next open, or at the close (decided a minute before it, on the candle so far). Nothing here prices a fill.

  ITS VALUE: the chip's own machine (rule_strategy.ValueWords - indicators.REGISTRY, one column of a chip that has several, a ratio of
  two), its derivative when the spec carries ~d (the same first differences the chart draws), a session-unit chip read on daily candles
  as the candle-unit chip it is there. A chip whose value is not a function of the candles so far is refused by name: window-relative
  (its value belongs to the window drawn), minute-flow (it reads the minutes' buy / sell split), events (the swings), a benchmark beside
  the stock (the door carries the stock alone).
  ITS EXECUTION (library/execution.py): entry and exit both at the next open, or both at the close - a value has no level to rest at.
  ITS SIDE: target(value, side) - +1, -1 or 0; a change of target is the exit of what is held, then the entry of the new side, at the
  same moment.

  target(v, side)                                          the position a value asks for
  Hold(name, spec, col, side, execution, res)              the strategy; run_hold(...) one run

Run: python signal_strategy.py"""
import copy as _copy
import sys

import candle_strategy as CS
import execution as E
import indicators as I
import rule_strategy as RS
import simulate as S
import exchange_time as XT
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

SIDES = ("long", "both", "short")


def target(v, side):
    """The position a zero-centred value asks for: long = long above zero, flat at or below; short = short below zero, flat at or above;
    both = long above, short below. Zero and an unknown value are flat on every side."""
    if side not in SIDES:
        raise ValueError("a signal's side is one of %s: %r" % (", ".join(SIDES), side))
    if v is None or v == 0:
        return 0
    if v > 0:
        return 1 if side in ("long", "both") else 0
    return -1 if side in ("short", "both") else 0


def _machine_spec(spec, res):
    """The base spec the machine reads and the number of differences."""
    base, nd = I.split_deriv(spec)
    name, ps = I.parse_spec(base)
    if name in I.WINDOWED:
        raise ValueError("%r belongs to the window drawn - it has no value one candle at a time" % base)
    if name in I.NEEDS_FLOW:
        raise ValueError("%r reads the minutes' buy and sell split - not written for the engine yet" % base)
    return base, nd


def _nth_diff(vals):
    """The nd-th first difference at the last of nd + 1 values (oldest first); None when any is unknown."""
    cur = list(vals)
    for _ in range(len(vals) - 1):
        cur = [None if (a is None or b is None) else b - a for a, b in zip(cur, cur[1:])]
    return cur[0] if cur else None


class Hold(CS.CandleStrategy):
    """The Signal test over one name (see the module head). `col` is the served column the test reads: the spec itself, or the spec
    and the chip's column after a colon."""

    def __init__(self, name, spec, col, side, execution, res="1D"):
        if execution is None:
            raise ValueError("a signal states its execution (execution.Execution)")
        if side not in SIDES:
            raise ValueError("a signal's side is one of %s: %r" % (", ".join(SIDES), side))
        ex = execution.check(trail=False, rest_entry=False, rest_exit=False)
        CS.CandleStrategy.__init__(self, name, res, ex)
        self.base, self.nd = _machine_spec(spec, res)
        tail = (col or spec)[len(spec):] if (col or spec).startswith(spec) else None
        if tail is None or (tail and not tail.startswith(":")):
            raise ValueError("the column %r is not one of %r's" % (col, spec))
        self.col = tail[1:] or None
        RS.ValueWords(self.base, self.col)                      # a chip the engine cannot read fails here, by name
        self.side = side

    def initial_state(self):
        self._begin()
        self._val = RS.ValueWords(self.base, self.col)
        self._hist = []
        return {}

    def _step(self, c):
        self._hist = (self._hist + [self._val.step(c)])[-(self.nd + 1):]
        return _nth_diff(self._hist) if len(self._hist) == self.nd + 1 else None

    def decide(self, door, book, state):
        self._open(door)
        v, bar = None, None
        for c in self._new_candles(door):
            v, bar = self._step(c), c
        if bar is None and not self.ex.before_close:
            return S.Decision(state=state)
        if self.ex.before_close:
            saved = (_copy.deepcopy(self._val), list(self._hist))
            bar = self._partial(door)
            v = self._step(bar)
            self._val, self._hist = saved
            ends = CS.ends_session(self._cal, bar["t_close"])     # its close is the session's: an order for after it goes at the next open
        else:
            ends = CS.ends_session(self._cal, XT.price_end(self._cal, bar["t_end"]))
        want, pos = target(v, self.side), round(book.pos)
        place = []
        if want != pos:
            if pos != 0:
                place.append(E.act(self.ex.exit, "SELL" if pos > 0 else "BUY", abs(pos), "signal", reached=True, ends_session=ends))
            if want != 0:
                place.append(E.act(self.ex.entry, "BUY" if want > 0 else "SELL", 1.0, "entry", reached=True, ends_session=ends))
        return S.Decision(place=tuple(place), cancel=True, state=state)


def hold_run(name, spec, col, side, cal=None, execution=None, res="1D", mode="auto"):
    """The Signal test's run over one name, not yet run (simulate.Run)."""
    stg = Hold(name, spec, col, side, execution, res)
    return S.Run(stg, [name], cal, mode, stg.ex.matcher_unclear)


def run_hold(name, spec, col, side, source, cal=None, execution=None, res="1D", end=None, mode="auto"):
    """The Signal test over one name: a simulate.Result."""
    stg = Hold(name, spec, col, side, execution, res)
    return S.run(stg, name, source, cal, end=end, mode=mode, unclear=stg.ex.matcher_unclear)


def _selftest():
    import timeline as TL
    fails = []

    def chk(nm, cond, note=""):
        if not cond:
            fails.append(nm)
        print(("PASS " if cond else "FAIL "), nm, note)

    def raises(f):
        try:
            f()
            return False
        except ValueError:
            return True
    chk("the side: long = long above zero and flat below, short = short below and flat above, both = long above and short below; zero and unknown flat",
        [[target(v, sd) for v in (2.5, -0.1, 0, None)] for sd in SIDES] == [[1, 0, 0, 0], [1, -1, 0, 0], [0, -1, 0, 0]])
    chk("the nth difference: none = the value, one = the change, two = the change of the change; unknown stays unknown",
        _nth_diff([5]) == 5 and _nth_diff([3, 5]) == 2 and _nth_diff([1, 3, 7]) == 2 and _nth_diff([None, 3]) is None)
    cal = XT.Calendar.xnys()
    days = cal.dates[cal.index("2025-03-03"):cal.index("2025-03-03") + 12]
    closes = [100, 102, 104, 103, 101, 99, 98, 100, 103, 104, 102, 100]
    tape = [{"date": d, "o": c - 0.5, "h": c + 1, "l": c - 1, "c": c} for d, c in zip(days, closes)]
    DAY, FINE = XT.size_named(1, "day"), XT.size_named(1, "minute")
    src = TL.TapeSource({"T": [(DAY, tape)]})
    NO = E.Execution("next_open", "next_open")
    # the derivative of the close: the change since the last close; long while it rises, out when it falls - at the next open
    r = run_hold("T", "close~d", "close~d", "long", src, cal, execution=NO)
    got = [(XT.label_at(cal, f["session"]), f["side"], f["price"], f["why"]) for f in r.fills]
    want = [(days[2], "BUY", 103.5, "entry"), (days[4], "SELL", 100.5, "signal"), (days[8], "BUY", 102.5, "entry"), (days[11], "SELL", 99.5, "signal")]
    chk("long while the close rises (its derivative above zero): in at the open after the first rise (day 1 -> day 2's open 103.5), out at the open after the first fall (day 3 -> day 4's 100.5); again from day 7's rise to day 10's fall",
        got == want, str(got))
    r2 = run_hold("T", "close~d", "close~d", "both", src, cal, execution=NO)
    got2 = [(XT.label_at(cal, f["session"]), f["side"], f["why"]) for f in r2.fills]
    chk("both sides: at the fall the long leaves and the short opens at the same open, two orders, the exit first; at the rise the reverse",
        got2[:4] == [(days[2], "BUY", "entry"), (days[4], "SELL", "signal"), (days[4], "SELL", "entry"), (days[8], "BUY", "signal")] and abs(r2.book.pos) <= 1, str(got2))
    mins = [r_ for b in tape for r_ in ({"t": cal.open(b["date"]), "o": b["o"], "h": b["o"], "l": b["o"], "c": b["o"]},
                                         {"t": XT.et(b["date"], "15:48"), "o": b["c"], "h": b["c"], "l": b["c"], "c": b["c"]})]   # the open's minute and the 15:48 minute, at the close's price
    r3 = run_hold("T", "close~d", "close~d", "long", TL.TapeSource({"T": [(DAY, tape), (FINE, mins)]}), cal, execution=E.Execution("at_close", "at_close"))
    got3 = [(XT.label_at(cal, f["session"]), f["side"], f["price"]) for f in r3.fills]
    chk("at the close: decided a minute before it on the candle so far (day 1's 102 against day 0's 100: rising), bought at that same close; out at day 3's close 103",
        got3 == [(days[1], "BUY", 102), (days[3], "SELL", 103), (days[7], "BUY", 100), (days[10], "SELL", 102)], str(got3))
    chk("refused by name: a window-relative chip, a period with a unit (an indicator is fed a count of candles - 'ema:20d' is no spec), a column the chip does not have, resting orders",
        raises(lambda: Hold("T", "rvwap", "rvwap", "long", NO)) and raises(lambda: Hold("T", "ema:20d", "ema:20d", "long", NO))
        and raises(lambda: Hold("T", "macd:12,26,9", "macd:12,26,9:nope", "long", NO)) and raises(lambda: Hold("T", "ema:3", "ema:3", "long", E.Execution("resting", "next_open"))))
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
